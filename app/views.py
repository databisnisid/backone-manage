import base64
import binascii
import hashlib
import json
import logging
import re
from ipaddress import ip_network
import urllib.error
import urllib.parse
import urllib.request

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.conf import settings
from django.views.decorators.cache import never_cache
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError, RestrictedError
from config.utils import feature_enabled
from django.utils.text import slugify

from members.models import Members, MemberPeers, members_online_map
from members.views import prepare_data, is_new
from members.utils import quantum_status
from members.permissions import member_write_denial
from networks.models import Networks, NetworkRoutes
from controllers.models import Controllers, to_dictionary
from controllers.backend import Zerotier
from connectors.redis_ipinfo import get_ip_loc
import subprocess
from networks.models import NetworkRules, run_rule_compiler
from networks.cheatsheet import load_cheatsheet
from networks.rules_template import (
    MAX_RULE_ENTRIES,
    generate_rules,
    validate_template_config,
)
from networks.permissions import (
    can_add_network,
    can_add_route,
    can_change_network,
    can_delete_network,
    can_delete_route,
    can_edit_rules,
)
from mqtt.models import Mqtt
from monitor.models import MonitorRules, MonitorItems, OperationalTime
from accounts.models import Features, Organizations, Devices, GroupOrganizations
from wagtail.images import get_image_model
from wagtail.models import Page, Site
from webfilters.models import WebFilters, WebFiltersOrg, WebFiltersMembers
from zabbix.models import ZabbixConfigs
from licenses.models import Licenses
from licenses.utils import check_license
from headscale.models import HS_Users, HS_Nodes, HS_Preauthkeys
from problems.models import MemberProblems
from axes.models import AccessLog, AccessFailureLog

User = get_user_model()

logger = logging.getLogger(__name__)

# A `.lic` file is a base64 blob of a few-KB JSON dict; anything larger is not
# a license (SPEC §V76).
MAX_LICENSE_UPLOAD = 256 * 1024


def _jitter(member_id, scale):
    """Deterministic offset per member_id (SPEC V14).

    Members without a geo location all fall back to GEO_WIDGET_DEFAULT_LOCATION,
    so they stack on one point and the clusterer can never split them. Spreading
    them by a stable per-member offset gives the dashboard's scattered look
    while staying identical across refreshes and clients (hash, not random()).
    """
    h = hashlib.sha256(str(member_id).encode()).digest()
    a = int.from_bytes(h[0:4], "big") / 2**32
    b = int.from_bytes(h[4:8], "big") / 2**32
    return (a * 2 - 1) * scale, (b * 2 - 1) * scale


_SERIAL_ID = re.compile(r"\(([0-9a-f]{6,})\)")


def _remote_id(serial):
    """rtty id from a serial field (V58).

    Backend parity with ``MembersButtonHelper.ssh_button``/``web_button``
    (``members/wagtail_hooks.py:117-150``) except for the id itself: the admin
    appends the raw serial, which is ``BackOne2026 (60beb40956f7)`` here - a URL
    path with spaces and parentheses the remote side cannot resolve. Peel the
    parenthesised hex when present; otherwise keep the raw value so a device
    reporting a bare id still gets a link.
    """
    serial = (serial or "").strip()
    m = _SERIAL_ID.search(serial)
    return m.group(1) if m else serial


def _remote_urls(user, is_online, serial):
    """`(ssh_url, web_url)` for one member (V58/V145).

    Callers pass a row's resolved `is_online` and MQTT `serialnumber`; the
    superuser bypass and the group-plus-feature gate live here so the list and
    the detail payload cannot answer differently.
    """
    if not is_online:
        return None, None
    if user.is_superuser:
        allow_ssh = allow_web = True
    else:
        features = user.organization.features if user.organization else None
        granted = bool(
            features
            and user.groups.filter(name=settings.REMOTE_ACCESS_GROUP_NAME).exists()
        )
        allow_ssh = bool(granted and features.ssh)
        allow_web = bool(granted and features.web)
    if not (allow_ssh or allow_web):
        return None, None
    rid = _remote_id(serial)
    if not rid:
        return None, None
    rtty = settings.RTTY_URI.rstrip("/")
    rid = urllib.parse.quote(rid, safe="")
    return (
        f"{rtty}/rtty/{rid}" if allow_ssh else None,
        f"{rtty}/web/{rid}/http/127.0.0.1:80/" if allow_web else None,
    )


def member_qs(request):
    """Org-scoped member queryset — mirrors Members.limit_choices_to_current_user."""
    if request.user.is_superuser:
        return Members.objects.all()
    if request.user.organization.is_no_org:
        return Members.objects.filter(user=request.user)
    return Members.objects.filter(organization=request.user.organization)


def network_qs(request):
    """Org-scoped network queryset — mirrors Networks.limit_choices_to_current_user."""
    if request.user.is_superuser:
        return Networks.objects.all()
    if request.user.organization.is_no_org:
        return Networks.objects.filter(user=request.user)
    return Networks.objects.filter(organization=request.user.organization)


def problem_qs(request):
    return MemberProblems.unsolved.all().filter(member__in=member_qs(request))


def _member_permissions(user):
    """Server-side capability block for the SPA (SPEC §C, V124).

    The SPA reads this instead of re-deriving rules in TypeScript; the write
    views still re-check, because hiding a button is not enforcement.
    """
    reasons = {
        action: member_write_denial(user, None, action)
        for action in ("add", "change", "delete")
    }
    return {
        "members_add": reasons["add"] is None,
        "members_change": reasons["change"] is None,
        "members_delete": reasons["delete"] is None,
        # V124: the same permission the Wagtail MQTT snippet menu requires.
        "mqtt_view": user.has_perm("mqtt.view_mqtt"),
        "reasons": reasons,
    }


def _can_edit_network_rules(user):
    """§C: superuser bypasses the org flag, mirroring the ssh/web precedent."""
    if user.is_superuser:
        return True
    org = user.organization
    features = org.features if org else None
    return bool(features and features.network_rules)


def _feature_forbidden(request, flag):
    """403 before any query for a caller whose org lacks the flag (V128-V130)."""
    if feature_enabled(request.user, flag):
        return None
    return JsonResponse({"error": "forbidden"}, status=403)


@login_required
@never_cache
def me(request):
    user = request.user
    org = user.organization
    data = {
        "user": {
            "id": user.id,
            "username": user.username,
            "name_or_email": user.email or user.username,
        },
        "organization": {
            "uuid": org.uuid if org else None,
            "name": org.name if org else None,
            "is_no_org": org.is_no_org if org else None,
        },
        "is_superuser": user.is_superuser,
        "features": {
            "is_2fa": getattr(settings, "IS_2FA_ENABLE", False),
            "is_mailauth_no_password": getattr(
                settings, "IS_MAILAUTH_NO_PASSWORD", False
            ),
            "network_rules": _can_edit_network_rules(user),
            "is_nms": feature_enabled(user, "is_nms"),
            "webfilter": feature_enabled(user, "is_webfilter"),
        },
        "permissions": _member_permissions(user),
        "networks": _network_permissions(user),
    }
    return JsonResponse(data)



def _network_permissions(user):
    """Server-side network capability block for the SPA (V106-V113)."""
    reasons = {
        "add": can_add_network(user)[1],
        "change": can_change_network(user)[1],
        "delete": can_delete_network(user)[1],
        "routes_add": can_add_route(user)[1],
        "routes_delete": can_delete_route(user)[1],
        "rules_edit": can_edit_rules(user)[1],
    }
    return {
        "add": reasons["add"] is None,
        "change": reasons["change"] is None,
        "routes_add": reasons["routes_add"] is None,
        "delete": reasons["delete"] is None,
        "routes_delete": reasons["routes_delete"] is None,
        # V111: the effective answer, never the raw org flag.
        "rules_edit": _can_edit_network_rules(user) and can_edit_rules(user)[0],
        # V114: the read side is the feature gate alone, so a superuser keeps the
        # entry point while `rules_edit` stays false.
        "rules_view": _can_edit_network_rules(user),
        "reasons": reasons,
    }

def _parse_lat_lng(location):
    """Parse `name;POINT(lng lat)` (Wagtail GeoWidget) -> (lat, lng) floats. Fallback to GEO_WIDGET_DEFAULT_LOCATION."""
    if not location:
        default = settings.GEO_WIDGET_DEFAULT_LOCATION
        return default["lat"], default["lng"]
    try:
        point = location.split(";")
        result = point[1].split(" ")
        lng = float(result[0].replace("POINT(", ""))
        lat = float(result[1].replace(")", ""))
    except (IndexError, ValueError, AttributeError):
        default = settings.GEO_WIDGET_DEFAULT_LOCATION
        return default["lat"], default["lng"]
    return lat, lng

def _mqtt_summary(m):
    return {
        "cpu_usage": m.cpu_usage,
        "memory_usage": m.memory_usage,
        "packet_loss": m.get_packet_loss(),
        "round_trip": m.get_round_trip(),
        "uptime": m.uptime,
        "rssi_signal": m.rssi_signal,
        "updated_at": m.updated_at.isoformat() if m.updated_at else None,
    }

@login_required
@never_cache
def members(request):
    if request.method == "POST":
        return _member_create(request)
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)

    # V147: rows and total come from one filtered queryset, so a filter can
    # never disagree with the count it reports.
    page, page_size = _page_number(request), _page_size(request)
    qs = _member_list_qs(request).order_by("name")
    total = qs.count()
    start = (page - 1) * page_size
    members = list(qs[start : start + page_size])

    problems = list(problem_qs(request).filter(member__in=members))
    data = prepare_data(members, problems)

    member_ids = [m.member_id for m in members]
    mqtt_by_member_id = {
        m.member_id: m for m in Mqtt.objects.filter(member_id__in=member_ids)
    }
    member_by_id = {m.id: m for m in members}

    for entry in data:
        member = member_by_id[entry["id"]]
        # V155: the name beside the id, read through the select_related the
        # page already pays for.
        entry["network_id"] = member.network.network_id
        entry["network_name"] = member.network.name
        entry["organization"] = (
            str(member.organization.uuid) if member.organization else None
        )
        # Overwrites prepare_data's random fallback: a refresh must not move a
        # marker (V14).
        entry["lat"], entry["lng"] = _member_geo(member)
        m = mqtt_by_member_id.get(member.member_id)
        if m:
            entry["mqtt"] = _mqtt_summary(m)

    # Remote access (V58): gates resolved once per request, not per row.
    # Serial comes from the live MQTT message (Redis first, DB fallback) via
    # the same `Members.serialnumber()` the admin button uses; the Mqtt DB
    # snapshot row can be absent while telemetry is live in Redis, so the
    # stored `Mqtt.serialnumber` column is only a fallback.
    for entry in data:
        member = member_by_id[entry["id"]]
        serial = member.serialnumber() or getattr(
            mqtt_by_member_id.get(entry["member_id"]), "serialnumber", ""
        )
        entry["ssh_url"], entry["web_url"] = _remote_urls(
            request.user,
            entry["is_online"],
            serial,
        )
    return JsonResponse(
        {"rows": data, "total": total, "page": page, "page_size": page_size}
    )


@login_required
@never_cache
def members_map(request):
    """V148/V153: the unpaged marker projection. Org-scoped and unpaged, so the
    per-row DB work is removed rather than bounded: `select_related` kills the
    network/organization/features lookups and one grouped query replaces the
    nested problem scan behind the 44-queries-for-9-rows baseline."""
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)
    # Only the columns this projection renders: the 1498-row tenant spent
    # ~0.4 s shipping Members columns (tags, quotas, ...) no marker reads.
    members = list(
        _member_list_qs(request)
        .only(
            "id",
            "member_id",
            "name",
            "ipaddress",
            "location",
            "created_at",
            "online_at",
            "configuration",
            "organization",
            "organization__features",
            "network__network_id",
            "peers",
        )
        .order_by("name")
    )
    online_by_pk = members_online_map(members)
    problems = {}
    for member_pk, problem_name in problem_qs(request).values_list(
        "member_id", "problem__name"
    ):
        problems.setdefault(member_pk, []).append(problem_name)

    rows = []
    for member in members:
        lat, lng = _member_geo(member)
        features = member.organization.features if member.organization else None
        is_nms = bool(features and features.is_nms)
        rows.append(
            {
                "id": member.id,
                "member_id": member.member_id,
                "network_id": member.network.network_id,
                "name": member.name,
                "ipaddress": member.ipaddress,
                "lat": lat,
                "lng": lng,
                "is_online": 1 if online_by_pk.get(member.id) else 0,
                "is_problem": 1 if is_nms and problems.get(member.id) else 0,
                "is_new": 1 if is_new(member) else 0,
                "quantum": quantum_status(member.configuration),
            }
        )
    return JsonResponse(rows, safe=False)


# V147/V152: paging bounds the per-row work a list request does — one Redis peer
# read and one problem scan per member — so the bounds live with the view paying
# them.
MEMBER_PAGE_SIZE = 50
MEMBER_PAGE_SIZE_MAX = 200


def _page_size(request):
    """V152: missing, non-numeric, zero and negative all read the default."""
    try:
        size = int(request.GET.get("page_size", ""))
    except (TypeError, ValueError):
        return MEMBER_PAGE_SIZE
    if size < 1:
        return MEMBER_PAGE_SIZE
    return min(size, MEMBER_PAGE_SIZE_MAX)


def _page_number(request):
    """V147: 1-based; a page below 1 reads as the first one."""
    try:
        return max(int(request.GET.get("page", "")), 1)
    except (TypeError, ValueError):
        return 1


def _member_list_qs(request):
    """V149: the one filtered queryset rows and total both come from."""
    qs = member_qs(request).select_related(
        "network", "organization__features", "peers"
    )
    # V185: one org-scoped network, applied before count() and the slice.
    network_id = (request.GET.get("network_id") or "").strip()
    if network_id:
        qs = qs.filter(network__network_id=network_id)
    needle = (request.GET.get("q") or "").strip()
    if needle:
        qs = qs.filter(
            Q(name__icontains=needle)
            | Q(member_id__icontains=needle)
            | Q(ipaddress__icontains=needle)
        )
    return qs


def _member_geo(member):
    """Stored point, else the default spread by a stable per-member offset so
    no-geo rows still separate and never move across refreshes (V14)."""
    lat, lng = _parse_lat_lng(member.location)
    if not member.location:
        dlat, dlng = _jitter(member.member_id, 0.0025)
        lat += dlat
        lng += dlng
    return lat, lng


def _member_for_request(request, member_id):
    """Resolve the member named by the URL, scoped to the caller (SPEC V183).

    `member_id` is unique per network, not per tenant, so a bare duplicate id
    must answer 409 instead of silently picking the wrong network's row; the
    optional `?network_id=` disambiguates."""
    qs = member_qs(request).filter(member_id=member_id)
    network_id = (request.GET.get("network_id") or "").strip()
    if network_id:
        qs = qs.filter(network__network_id=network_id)
    matches = list(qs[:2])
    if not matches:
        return None, JsonResponse({"error": "not found"}, status=404)
    if len(matches) > 1:
        return None, JsonResponse(
            {
                "error": {
                    "network_id": [
                        "required: member_id exists in multiple networks"
                    ]
                }
            },
            status=409,
        )
    return matches[0], None

@login_required
@never_cache
def member_telemetry(request, member_id):
    member, error = _member_for_request(request, member_id)
    if error:
        return error
    problems = MemberProblems.unsolved.filter(member=member)
    network = member.network
    data = {
        "member": {
            "member_id": member.member_id,
            "name": member.name,
            "member_code": member.member_code,
            "description": member.description,
            "address": member.address,
            "location": member.location,
            "ipaddress": member.ipaddress,
            "is_online": 1 if member.is_online() else 0,
            "is_authorized": 1 if member.is_authorized else 0,
            "is_bridge": member.is_bridge,
            "is_no_auto_ip": member.is_no_auto_ip,
            "is_dpi": member.is_dpi,
            "is_waf": member.is_waf,
            "tags": member.tags,
            "mobile_number_first": member.mobile_number_first,
            "online_at": member.online_at.isoformat() if member.online_at else None,
            "offline_at": (
                member.offline_at.isoformat() if member.offline_at else None
            ),
            "deauth_timer": member.deauth_timer,
            "deauth_timer_start": (
                member.deauth_timer_start.isoformat()
                if member.deauth_timer_start
                else None
            ),
            "created_at": member.created_at.isoformat() if member.created_at else None,
            "updated_at": member.updated_at.isoformat() if member.updated_at else None,
            "organization": member.organization.name if member.organization else None,
            "network": (
                {"network_id": network.network_id, "name": network.name}
                if network
                else None
            ),
            "is_problem": 1 if problems.exists() else 0,
            "is_new": 1 if is_new(member) else 0,
            "lat": _parse_lat_lng(member.location)[0],
            "lng": _parse_lat_lng(member.location)[1],
            # V100/V104: same helper as the list, never a second formula.
            "quantum": quantum_status(member.configuration),
        },
        "mqtt": None,
        "problems": [
            {
                "problem": p.problem.name if p.problem else None,
                "start_at": p.start_at.isoformat() if p.start_at else None,
                "duration": p.duration,
            }
            for p in problems
        ],
        # Last 10 solved problems, same card as the open list (SPEC V79, T53).
        "history": [
            {
                "problem": p.problem.name if p.problem else None,
                "start_at": p.start_at.isoformat() if p.start_at else None,
                "end_at": p.end_at.isoformat() if p.end_at else None,
                "duration": p.duration,
            }
            for p in MemberProblems.solved.filter(member=member)
            .select_related("problem")
            .order_by("-end_at")[:10]
        ],
    }
    m = Mqtt.objects.filter(member_id=member.member_id).first()
    if m:
        quota_current, quota_total, quota_day, quota_type = m.get_quota_first()
        quota_prev, quota_prev_total, quota_prev_day, _ = m.get_quota_first_prev()
        load_1, load_5, load_15 = m.get_cpu_usage()
        rx_usage, tx_usage, total_usage = m.get_quota_vnstat()
        data["mqtt"] = {
            **_mqtt_summary(m),
            "num_core": m.num_core,
            "hostname": m.hostname,
            "model": m.model,
            "board_name": m.board_name,
            "release_version": m.release_version,
            "release_target": m.release_target,
            "serialnumber": m.serialnumber,
            "switchport_up": m.switchport_up,
            "port_status": m.port_status,
            "ipaddress_ts": m.ipaddress_ts,
            "is_rcall": m.is_rcall,
            "is_waf": m.is_waf,
            "netify_uuid": m.netify_uuid,
            "quota_first": m.quota_first,
            "quota_first_raw": m.quota_first,
            "quota_first_current": quota_current,
            "quota_first_total": quota_total,
            "quota_first_day": quota_day,
            "quota_type": quota_type,
            "quota_prev": quota_prev,
            "quota_prev_total": quota_prev_total,
            "quota_prev_day": quota_prev_day,
            "quota_prev_raw": m.quota_first_prev,
            "quota_vnstat": m.quota_vnstat,
            "rx_usage": rx_usage,
            "tx_usage": tx_usage,
            "total_usage": total_usage,
            "load_1": load_1,
            "load_5": load_5,
            "load_15": load_15,
            "uptime_string": m.get_uptime_string(),
            "ipaddress": m.ipaddress,
            "created_at": m.created_at.isoformat() if m.created_at else None,
            "is_online": 1 if m.is_online() else 0,
        }
    # V145: same gate and builder as the list, resolved from the row's own
    # online answer and serial so the detail buttons cannot drift.
    serial = member.serialnumber() or (getattr(m, "serialnumber", "") if m else "")
    ssh_url, web_url = _remote_urls(
        request.user,
        data["member"]["is_online"],
        serial,
    )
    data["member"]["ssh_url"] = ssh_url
    data["member"]["web_url"] = web_url
    return JsonResponse(data)

@login_required
@never_cache
def networks(request):
    # V157: the controller's name and URI are infrastructure detail — superuser only.
    is_super = request.user.is_superuser
    qs = network_qs(request)
    if is_super:
        qs = qs.select_related("controller")
    data = []
    for net in qs:
        row = {
            "network_id": net.network_id,
            "name": net.name,
            "description": net.description,
            "ip_allocation": net.ip_allocation(),
            "member_count": Members.objects.filter(network=net).count(),
            "route_count": NetworkRoutes.objects.filter(network=net).count(),
            "is_public": net.is_public,
        }
        if is_super:
            row["controller"] = net.controller.name
            row["controller_uri"] = net.controller.uri
        data.append(row)
    return JsonResponse(data, safe=False)

@login_required
@never_cache
def summary(request):
    # Only the fields the online count needs: the rest of a Members row
    # (configuration, tags, quotas) is dead weight for a dashboard tile.
    members = list(
        member_qs(request).select_related("peers").only("id", "member_id", "peers")
    )
    total = len(members)
    online_count = sum(1 for v in members_online_map(members).values() if v)
    data = {
        "members": total,
        "online": online_count,
        "offline": total - online_count,
        "problems": problem_qs(request).count(),
        "networks": network_qs(request).count(),
    }
    return JsonResponse(data)

@login_required
@never_cache
def problems(request):
    data = []
    for p in problem_qs(request).select_related("member", "problem", "member__network"):
        data.append(
            {
                "member": {
                    "member_id": p.member.member_id,
                    "name": p.member.name,
                },
                "problem": p.problem.name if p.problem else None,
                "start_at": p.start_at.isoformat() if p.start_at else None,
                "duration": p.duration,
                "is_done": p.is_done,
                "network": (
                    p.member.network.network_id if p.member.network else None
                ),
            }
        )
    return JsonResponse(data, safe=False)


# ── Network Routes CRUD ──────────────────────────────────────────────────────

def _route_qs(request, network_id):
    """Org-scoped routes queryset for a given network."""
    net = network_qs(request).filter(network_id=network_id).first()
    if not net:
        return None, JsonResponse({"error": "network not found"}, status=404)
    return NetworkRoutes.objects.filter(network=net), None


@login_required
@never_cache
def network_routes_list_create(request, network_id):
    routes_qs, err = _route_qs(request, network_id)
    if err:
        return err

    if request.method == "GET":
        # Pre-fetch members for gateway name resolution — scoped to network
        net = network_qs(request).filter(network_id=network_id).first()
        if not net:
            return JsonResponse({"error": "network not found"}, status=404)
        member_map = {
            m.ipaddress: m.name
            for m in Members.objects.filter(network=net, ipaddress__isnull=False)
        }
        data = []
        for r in routes_qs.select_related("network"):
            gw = r.gateway
            if gw and gw in member_map:
                gw_name = member_map[gw]
            else:
                gw_name = gw  # raw IP or None
            data.append({
                "id": r.id,
                "ip_network": r.ip_network,
                "gateway": gw,
                "gateway_member_name": gw_name,
                "network_id": r.network.network_id,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            })
        return JsonResponse(data, safe=False)


    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)

        ip_network = body.get("ip_network", "").strip()
        gateway = body.get("gateway", "").strip() or None

        if not ip_network:
            return JsonResponse({"error": {"ip_network": ["This field is required."]}}, status=400)

        net = network_qs(request).filter(network_id=network_id).first()
        if not net:
            return JsonResponse({"error": "network not found"}, status=404)

        # V109: the network is resolved above, so scope decides before the gate.
        allowed, rule = can_add_route(request.user)
        if not allowed:
            return JsonResponse({"error": "not allowed", "rule": rule}, status=403)

        route = NetworkRoutes(ip_network=ip_network, gateway=gateway, network=net)
        # user/organization are required by full_clean but auto-set by save()
        route.user = request.user
        route.organization = request.user.organization
        try:
            route.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)

        route.save()
        return JsonResponse({
            "id": route.id,
            "ip_network": route.ip_network,
            "gateway": route.gateway,
            "network_id": route.network.network_id,
        }, status=201)

    return JsonResponse({"error": "method not allowed"}, status=405)


@login_required
@never_cache
def network_route_detail(request, network_id, ip_network):
    routes_qs, err = _route_qs(request, network_id)
    if err:
        return err

    route = routes_qs.filter(ip_network=ip_network).first()
    if not route:
        return JsonResponse({"error": "route not found"}, status=404)

    if request.method == "GET":
        return JsonResponse({
            "id": route.id,
            "ip_network": route.ip_network,
            "gateway": route.gateway,
            "network_id": route.network.network_id,
            "created_at": route.created_at.isoformat() if route.created_at else None,
            "updated_at": route.updated_at.isoformat() if route.updated_at else None,
        })

    if request.method == "PUT":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)

        new_ip_network = body.get("ip_network", route.ip_network).strip()
        new_gateway = body.get("gateway", route.gateway)
        if new_gateway is not None:
            new_gateway = new_gateway.strip() or None

        route.ip_network = new_ip_network
        route.gateway = new_gateway
        try:
            route.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)

        route.save()
        return JsonResponse({
            "id": route.id,
            "ip_network": route.ip_network,
            "gateway": route.gateway,
            "network_id": route.network.network_id,
        })

    if request.method == "DELETE":
        # V109: the route is already resolved above, so scope decides first.
        # V108: a gateway-less route is refused there too.
        allowed, rule = can_delete_route(request.user, route)
        if not allowed:
            return JsonResponse({"error": "not allowed", "rule": rule}, status=403)
        route.delete()
        return JsonResponse({"ok": True}, status=200)

    return JsonResponse({"error": "method not allowed"}, status=405)

@login_required
def ip_loc(request):
    """Return lat/lng for an IP from Redis IPInfo cache. Used by MapPanel polylines."""
    ip = request.GET.get("ip", "").strip()
    if not ip:
        return JsonResponse({"error": "ip parameter required"}, status=400)
    loc = get_ip_loc(ip)
    if loc:
        return JsonResponse({"lat": loc[0], "lng": loc[1]})
    return JsonResponse({"lat": None, "lng": None})

@login_required
@never_cache
def geocode(request):
    """Address -> {"lat", "lng"} for the edit modal's read-only pin (V52).

    Preview only: the write view still geocodes `address` itself (V50).
    """
    address = request.GET.get("address", "").strip()
    if not address:
        return JsonResponse({"error": "address parameter required"}, status=400)
    location, err = _geocode_address(address)
    if err:
        return JsonResponse({"error": err}, status=400)
    lat, lng = _parse_lat_lng(location)
    return JsonResponse({"lat": lat, "lng": lng})

@login_required
@never_cache
def network_detail(request, network_id):
    net = network_qs(request).filter(network_id=network_id).first()
    if not net:
        return JsonResponse({"error": "not found"}, status=404)
    if request.method == "DELETE":
        # V116: the view owns the controller step because `Networks.delete()`
        # drops `delete_network()`'s result, so a refusal decided inside the
        # model would already have destroyed the controller network.
        allowed, rule = can_delete_network(request.user, net)
        if not allowed:
            return JsonResponse({"error": "not allowed", "rule": rule}, status=403)
        members = Members.objects.filter(network=net).count()
        if members:
            return JsonResponse({"error": "network has members", "members": members}, status=400)
        filters = net.webfiltersorg_set.count()
        if filters:
            return JsonResponse(
                {
                    "error": "network has web filters",
                    "webfilters": filters,
                    "webfilter_names": list(
                        WebFilters.objects.filter(network=net)
                        .order_by("name")
                        .values_list("name", flat=True)
                    ),
                },
                status=400,
            )
        status, _payload = _zerotier(net).delete_network_ex(net.network_id)
        if status is None:
            return _controller_unreachable()
        if status >= 400:
            return JsonResponse(
                {"error": "controller refused delete", "rule": "controller_refused_delete"},
                status=409,
            )
        # V121: instance path with the controller step handled above; a queryset
        # delete would skip it and leak `RestrictedError`.
        net.delete(sync_controller=False)
        return JsonResponse({"deleted": network_id})
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)
    return JsonResponse({
        "network_id": net.network_id,
        "name": net.name,
        "description": net.description,
        "ip_allocation": net.ip_address_networks or "",
        "dns_domain": net.dns_domain or "",
        "dns_servers": net.dns_servers or "",
        "is_public": net.is_public,
        "member_count": Members.objects.filter(network=net).count(),
        "controller_name": net.controller.name if net.controller else None,
    })


@login_required
def network_create(request):
    if request.method != "POST":
        return JsonResponse({"error": "method not allowed"}, status=405)
    # V109: this endpoint names no row, so it denies before reading the body.
    allowed, rule = can_add_network(request.user)
    if not allowed:
        return JsonResponse({"error": "not allowed", "rule": rule}, status=403)
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "invalid JSON"}, status=400)

    name = body.get("name", "").strip()
    description = body.get("description", "").strip()
    ip_allocation = body.get("ip_allocation", "").strip().replace(" ", "")

    if not name:
        return JsonResponse({"error": {"name": ["This field is required."]}}, status=400)

    # network_id, user, organization and controller are filled in by Networks.save(),
    # so a full_clean() here always fails on those auto-filled fields. Validate the
    # user-supplied parts only.
    if ip_allocation:
        try:
            for cidr in ip_allocation.split(","):
                ip_network(cidr)
        except ValueError:
            return JsonResponse(
                {"error": {"ip_allocation": ["Invalid CIDR, e.g. 10.0.0.0/24"]}},
                status=400,
            )

    net = Networks(
        name=name,
        description=description,
        ip_address_networks=ip_allocation or None,
        is_public=bool(body.get("is_public")),
    )
    try:
        net.save()
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=400)

    return JsonResponse({
        "network_id": net.network_id,
        "name": net.name,
        "description": net.description,
        "ip_allocation": net.ip_address_networks or "",
        "is_public": net.is_public,
    }, status=201)


@login_required
def network_update(request, network_id):
    if request.method != "PUT":
        return JsonResponse({"error": "method not allowed"}, status=405)
    net = network_qs(request).filter(network_id=network_id).first()
    if not net:
        return JsonResponse({"error": "not found"}, status=404)
    allowed, rule = can_change_network(request.user, net)
    if not allowed:
        return JsonResponse({"error": "not allowed", "rule": rule}, status=403)

    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "invalid JSON"}, status=400)

    if "name" in body:
        net.name = body["name"].strip()
    if "description" in body:
        net.description = body["description"].strip()
    if "ip_allocation" in body:
        new_ip = body["ip_allocation"].strip() or None
        if new_ip != (net.ip_address_networks or None):
            return JsonResponse(
                {"error": {"ip_allocation": ["Cannot be changed after creation."]}},
                status=400,
            )
    if "dns_domain" in body:
        net.dns_domain = (body["dns_domain"] or "").strip()
    if "dns_servers" in body:
        net.dns_servers = (body["dns_servers"] or "").strip()

    try:
        net.full_clean()
    except ValidationError as e:
        return JsonResponse({"error": e.message_dict}, status=400)

    try:
        net.save()
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=400)

    return JsonResponse({
        "network_id": net.network_id,
        "name": net.name,
        "description": net.description,
        "ip_allocation": net.ip_address_networks or "",
        "dns_domain": net.dns_domain or "",
        "dns_servers": net.dns_servers or "",
    })


def _rules_gate(request):
    """SPEC V61: the flag is checked before any network lookup."""
    if not _can_edit_network_rules(request.user):
        return JsonResponse(
            {
                "error": "Network rules are not enabled for this organization.",
                "rule": "feature_network_rules",
            },
            status=403,
        )
    return None


def _rules_payload(nr):
    return {
        "id": nr.id,
        "name": nr.name,
        "rules_definition": nr.rules_definition,
        "is_block_rule": nr.is_block_rule,
        "mode": nr.mode,
        "template_config": nr.template_config or {},
        "network_id": nr.network.network_id,
    }


@login_required
@never_cache
def network_rules(request, network_id):
    """GET/PUT NetworkRules for a network (OneToOne — single rule set per network)."""
    denied = _rules_gate(request)
    if denied:
        return denied
    net = network_qs(request).filter(network_id=network_id).first()
    if not net:
        return JsonResponse({"error": "network not found"}, status=404)

    try:
        nr = NetworkRules.objects.get(network=net)
    except NetworkRules.DoesNotExist:
        nr = None

    if request.method == "GET":
        if not nr:
            return JsonResponse({"error": "no rules set"}, status=404)
        return JsonResponse(_rules_payload(nr))

    if request.method == "PUT":
        # V113: read stays on the feature flag; only the write asks for the
        # permission, and only after the network is scoped.
        allowed, rule = can_edit_rules(request.user)
        if not allowed:
            return JsonResponse({"error": "not allowed", "rule": rule}, status=403)
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)

        mode = body.get("mode", "custom")
        if mode not in ("templated", "custom"):
            return JsonResponse({"error": {"mode": ["Unknown mode."]}}, status=400)

        rules_definition = body.get("rules_definition", "").strip()
        is_block_rule = body.get("is_block_rule", False)
        # SPEC V62: switching to custom leaves the stored config untouched, so
        # only overwrite when the client actually sent one.
        template_config = body.get("template_config", nr.template_config if nr else {})

        # SPEC V65: reject a config the generator would silently ignore, before
        # any write. A templated PUT legitimately posts no rules_definition, so
        # the "Required." guard applies to custom mode only (T41).
        if mode == "templated":
            member_ids = set(
                member_qs(request).filter(network=net).values_list("member_id", flat=True)
            )
            try:
                validate_template_config(template_config, member_ids)
            except ValidationError as e:
                return JsonResponse({"error": e.message_dict}, status=400)
        elif not rules_definition and not is_block_rule:
            return JsonResponse({"error": {"rules_definition": ["Required."]}}, status=400)

        if nr:
            nr.rules_definition = rules_definition
            nr.is_block_rule = is_block_rule
            nr.mode = mode
            nr.template_config = template_config
        else:
            nr = NetworkRules(
                name="Default Rules",
                network=net,
                rules_definition=rules_definition,
                is_block_rule=is_block_rule,
                mode=mode,
                template_config=template_config,
            )

        # `clean()` validates `user`/`organization` before `save()` derives them
        # from the network (networks/models.py:627), so set them first.
        nr.user = net.user
        nr.organization = net.organization
        try:
            nr.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)

        try:
            nr.save()
        except FileNotFoundError:
            return JsonResponse({"error": "Node.js not installed on server"}, status=400)
        except subprocess.CalledProcessError as e:
            return JsonResponse({"error": f"Rule compilation failed: {e.output}"}, status=400)
        except Exception as e:
            logger.exception("network_rules save failed")
            return JsonResponse({"error": str(e)}, status=400)

        return JsonResponse(_rules_payload(nr))

    return JsonResponse({"error": "method not allowed"}, status=405)


@login_required
@never_cache
def rules_cheatsheet(request):
    """Grammar reference for the Rules subpage (SPEC V64).

    Rendered from `rule-compiler.js`'s own tables, never a second grammar.
    """
    return JsonResponse(load_cheatsheet())


@login_required
@never_cache
def network_rules_validate(request, network_id):
    """Compile-only dry run (SPEC V63, V67) — writes nothing, pushes nothing."""
    if request.method != "POST":
        return JsonResponse({"error": "method not allowed"}, status=405)

    denied = _rules_gate(request)
    if denied:
        return denied
    net = network_qs(request).filter(network_id=network_id).first()
    if not net:
        return JsonResponse({"error": "network not found"}, status=404)

    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "invalid JSON"}, status=400)

    if body.get("is_block_rule"):
        # save() compiles this literal and ignores the text (models.py:565).
        result = run_rule_compiler("drop;")
    elif body.get("mode") == "templated":
        template_config = body.get("template_config", {})
        member_ids = set(
            member_qs(request).filter(network=net).values_list("member_id", flat=True)
        )
        try:
            validate_template_config(template_config, member_ids)
        except ValidationError as e:
            return JsonResponse(
                {"ok": False, "error": str(e.message_dict), "line": None, "column": None}
            )
        text, entries = generate_rules(template_config)
        if entries > MAX_RULE_ENTRIES:
            return JsonResponse(
                {
                    "ok": False,
                    "error": (
                        f"Generated rule set is too large: "
                        f"{entries} of {MAX_RULE_ENTRIES} entries."
                    ),
                    "line": None,
                    "column": None,
                }
            )
        result = run_rule_compiler(text)
    else:
        result = run_rule_compiler(body.get("rules_definition", ""))

    if not result["ok"]:
        return JsonResponse(
            {
                "ok": False,
                "error": result["error"],
                "line": result["line"],
                "column": result["column"],
            }
        )
    return JsonResponse(
        {"ok": True, "rules": result["compiled"]["config"]["rules"], "count": result["count"]}
    )



@login_required
@never_cache
def member_peers(request, member_id):
    """Get peers for a member — org-scoped via Members join."""
    member = member_qs(request).filter(member_id=member_id).first()
    if not member:
        return JsonResponse({"error": "member not found"}, status=404)
    peer = MemberPeers.objects.filter(member_id=member_id, network=member.network).first()
    if not peer:
        return JsonResponse({"peers": []})
    try:
        peers_data = json.loads(peer.peers)
    except (json.JSONDecodeError, ValueError):
        peers_data = peer.peers
    return JsonResponse({"peers": peers_data})


@login_required
@never_cache
def monitor_rules(request):
    """Org-scoped MonitorRules CRUD."""
    denied = _feature_forbidden(request, "is_nms")
    if denied:
        return denied
    if request.method == "GET":
        rules = MonitorRules.objects.filter(organization=request.user.organization).select_related("item")
        data = [{
            "id": r.id,
            "name": r.name,
            "item_id": r.item.item_id if r.item else None,
            "item_name": r.item.name if r.item else None,
            "item_threshold": r.item_threshold,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        } for r in rules]
        return JsonResponse(data, safe=False)

    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        name = body.get("name", "").strip()
        item_id = body.get("item_id", "").strip()
        threshold = body.get("item_threshold", 0)
        if not name or not item_id:
            return JsonResponse({"error": {"name": ["Required."], "item_id": ["Required."]}}, status=400)
        item = MonitorItems.objects.filter(item_id=item_id).first()
        if not item:
            return JsonResponse({"error": {"item_id": ["Invalid item."]}}, status=400)
        rule = MonitorRules(
            name=name,
            item=item,
            item_threshold=threshold,
            user=request.user,
            organization=request.user.organization,
        )
        try:
            rule.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        rule.save()
        return JsonResponse({
            "id": rule.id,
            "name": rule.name,
            "item_id": rule.item.item_id if rule.item else None,
            "item_name": rule.item.name if rule.item else None,
            "item_threshold": rule.item_threshold,
        }, status=201)

    return JsonResponse({"error": "method not allowed"}, status=405)


@login_required
@never_cache
def monitor_rules_detail(request, rule_id):
    """Org-scoped MonitorRules detail/update/delete."""
    denied = _feature_forbidden(request, "is_nms")
    if denied:
        return denied
    rule = MonitorRules.objects.filter(id=rule_id, organization=request.user.organization).first()
    if not rule:
        return JsonResponse({"error": "not found"}, status=404)

    if request.method == "DELETE":
        rule.delete()
        return JsonResponse({"ok": True})

    if request.method == "PUT":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        if "name" in body:
            rule.name = body["name"].strip()
        if "item_id" in body:
            item = MonitorItems.objects.filter(item_id=body["item_id"].strip()).first()
            if not item:
                return JsonResponse({"error": {"item_id": ["Invalid item."]}}, status=400)
            rule.item = item
        if "item_threshold" in body:
            rule.item_threshold = body["item_threshold"]
        try:
            rule.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        rule.save()
        return JsonResponse({
            "id": rule.id,
            "name": rule.name,
            "item_id": rule.item.item_id if rule.item else None,
            "item_name": rule.item.name if rule.item else None,
            "item_threshold": rule.item_threshold,
        })

    return JsonResponse({
        "id": rule.id,
        "name": rule.name,
        "item_id": rule.item.item_id if rule.item else None,
        "item_name": rule.item.name if rule.item else None,
        "item_threshold": rule.item_threshold,
    })


def _monitor_item_payload(item):
    return {"id": item.id, "name": item.name, "item_id": item.item_id}


@login_required
@never_cache
def monitor_items(request):
    """Global MonitorItems — any logged-in user reads, superusers write (V78).

    `item_id` is a keyword every tenant's rules resolve against, so a write is
    a shared-namespace change and stays behind `is_superuser` (V75 precedent).
    """
    denied = _feature_forbidden(request, "is_nms")
    if denied:
        return denied
    if request.method == "GET":
        items = MonitorItems.objects.all().order_by("name")
        return JsonResponse([_monitor_item_payload(i) for i in items], safe=False)

    denied = _license_superuser_only(request)
    if denied:
        return denied
    if request.method != "POST":
        return JsonResponse({"error": "method not allowed"}, status=405)

    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "invalid JSON"}, status=400)
    item = MonitorItems(
        name=str(body.get("name", "")).strip(),
        item_id=str(body.get("item_id", "")).strip().lower(),
    )
    try:
        item.full_clean()
    except ValidationError as e:
        return JsonResponse({"error": e.message_dict}, status=400)
    item.save()
    return JsonResponse(_monitor_item_payload(item), status=201)


@login_required
@never_cache
def monitor_items_detail(request, item_id):
    """Single MonitorItems row — superuser-only writes (V78)."""
    denied = _feature_forbidden(request, "is_nms")
    if denied:
        return denied
    denied = _license_superuser_only(request)
    if denied:
        return denied
    item = MonitorItems.objects.filter(id=item_id).first()
    if item is None:
        return JsonResponse({"error": "not found"}, status=404)

    if request.method == "GET":
        return JsonResponse(_monitor_item_payload(item))

    if request.method == "DELETE":
        # MonitorRules.item is SET_NULL, so deleting a referenced keyword would
        # silently blank every rule watching it. Refuse and name the count.
        referencing = MonitorRules.objects.filter(item=item).count()
        if referencing:
            return JsonResponse(
                {"error": "%d rule(s) still use this item" % referencing},
                status=400,
            )
        item.delete()
        return JsonResponse({"ok": True})

    if request.method == "PUT":
        body = _json_body(request)
        if body is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        if "name" in body:
            item.name = str(body["name"]).strip()
        if "item_id" in body:
            item.item_id = str(body["item_id"]).strip().lower()
        try:
            item.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        item.save()
        return JsonResponse(_monitor_item_payload(item))

    return JsonResponse({"error": "method not allowed"}, status=405)


def _monitor_history_row(problem):
    member = problem.member
    return {
        "id": problem.id,
        "member": {
            "member_id": member.member_id if member else None,
            "name": member.name if member else None,
        },
        "network": member.network.name if member else None,
        "problem": problem.problem.name if problem.problem else None,
        "start_at": problem.start_at.isoformat() if problem.start_at else None,
        "end_at": problem.end_at.isoformat() if problem.end_at else None,
        "duration": problem.duration,
    }


@login_required
@never_cache
def monitor_history(request):
    """Solved problems only, org-scoped through `member_qs()` (V79).

    Read-only: the Wagtail admin stays the place problem history is written.
    """
    denied = _feature_forbidden(request, "is_nms")
    if denied:
        return denied
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)
    problems = (
        MemberProblems.solved.filter(member__in=member_qs(request))
        # V79: `Members.configuration`/`description` are longtext (peers JSON);
        # fetching them for 500 rows took 44 s -> gunicorn 30 s worker timeout.
        .select_related("member", "member__network", "problem")
        .only(
            "id",
            "member_id",
            "problem_id",
            "start_at",
            "end_at",
            "duration",
            "member__member_id",
            "member__name",
            "member__network_id",
            "member__network__name",
            "problem__name",
        )
        .order_by("-end_at")[: settings.MONITOR_HISTORY_LIMIT]
    )
    return JsonResponse([_monitor_history_row(p) for p in problems], safe=False)


@login_required
@never_cache
def webfilters_list(request):
    """Org-scoped WebFilters list."""
    denied = _feature_forbidden(request, "is_webfilter")
    if denied:
        return denied
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)
    filters = WebFilters.objects.filter(organization=request.user.organization)
    data = [{
        "id": wf.id,
        "name": wf.name,
        "description": wf.description,
        "uuid": str(wf.uuid),
        "is_default_block": wf.is_default_block,
        "network_id": wf.network.network_id if wf.network else None,
    } for wf in filters]
    return JsonResponse(data, safe=False)


@login_required
@never_cache
def webfilters_org(request):
    """WebFiltersOrg — get org-to-network mapping, or create."""
    denied = _feature_forbidden(request, "is_webfilter")
    if denied:
        return denied
    if request.method == "GET":
        if request.user.is_superuser:
            rows = WebFiltersOrg.objects.select_related(
                "organization", "network"
            ).order_by("organization__name", "id")
            return JsonResponse(
                [
                    {
                        "id": r.id,
                        "organization_id": r.organization_id,
                        "organization_name": r.organization.name,
                        "network_id": r.network.network_id,
                        "network_name": r.network.name,
                        "webfilter_names": list(
                            WebFilters.objects.filter(network=r.network)
                            .order_by("name")
                            .values_list("name", flat=True)
                        ),
                    }
                    for r in rows
                ],
                safe=False,
            )
        org = WebFiltersOrg.objects.filter(organization=request.user.organization).first()
        if not org:
            return JsonResponse({"error": "no mapping set"}, status=404)
        return JsonResponse({
            "id": org.id,
            "organization_id": org.organization.id,
            "network_id": org.network.network_id,
        })
    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        network_id = body.get("network_id", "").strip()
        if not network_id:
            return JsonResponse({"error": {"network_id": ["Required."]}}, status=400)
        net = network_qs(request).filter(network_id=network_id).first()
        if not net:
            return JsonResponse({"error": "network not found"}, status=404)
        org_obj, _ = WebFiltersOrg.objects.update_or_create(
            organization=request.user.organization,
            defaults={"network": net},
        )
        return JsonResponse({
            "id": org_obj.id,
            "organization_id": org_obj.organization.id,
            "network_id": org_obj.network.network_id,
        }, status=201)
    return JsonResponse({"error": "method not allowed"}, status=405)

@login_required
@never_cache
def webfilters_org_detail(request, binding_id):
    """Superuser-only unbind of one org-to-network WebFiltersOrg mapping (V179)."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    if request.method != "DELETE":
        return JsonResponse({"error": "method not allowed"}, status=405)
    binding = WebFiltersOrg.objects.filter(id=binding_id).first()
    if not binding:
        return JsonResponse({"error": "not found"}, status=404)
    binding.delete()
    return JsonResponse({"ok": True})

@login_required
@never_cache
def webfilters_detail(request, wf_id):
    """WebFilters detail/update/delete — org-scoped."""
    denied = _feature_forbidden(request, "is_webfilter")
    if denied:
        return denied
    wf = WebFilters.objects.filter(id=wf_id, organization=request.user.organization).first()
    if not wf:
        return JsonResponse({"error": "not found"}, status=404)

    if request.method == "DELETE":
        wf.delete()
        return JsonResponse({"ok": True})

    if request.method == "PUT":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        if "name" in body:
            wf.name = body["name"].strip()
        if "description" in body:
            wf.description = body["description"].strip()
        if "domains" in body:
            wf.domains = body["domains"].strip()
        if "domains_white" in body:
            wf.domains_white = body["domains_white"].strip()
        if "is_default_block" in body:
            wf.is_default_block = body["is_default_block"]
        try:
            wf.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        try:
            wf.save()
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)
        return JsonResponse({
            "id": wf.id,
            "name": wf.name,
            "description": wf.description,
            "uuid": str(wf.uuid),
            "domains": wf.domains,
            "domains_white": wf.domains_white,
            "is_default_block": wf.is_default_block,
        })

    return JsonResponse({
        "id": wf.id,
        "name": wf.name,
        "description": wf.description,
        "uuid": str(wf.uuid),
        "domains": wf.domains,
        "domains_white": wf.domains_white,
        "is_default_block": wf.is_default_block,
    })

@login_required
@never_cache
def webfilters_members_list(request, wf_id):
    """List members assigned to webfilter — org-scoped via webfilter FK."""
    denied = _feature_forbidden(request, "is_webfilter")
    if denied:
        return denied
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)
    wf = WebFilters.objects.filter(id=wf_id, organization=request.user.organization).first()
    if not wf:
        return JsonResponse({"error": "not found"}, status=404)
    wfm_qs = WebFiltersMembers.objects.filter(webfilter=wf).select_related("member")
    data = [{
        "id": wfm.id,
        "webfilter_id": wf.id,
        "member_id": wfm.member.id,
        "member_name": wfm.member.name,
        "member_member_id": wfm.member.member_id,
    } for wfm in wfm_qs]
    return JsonResponse(data, safe=False)

@login_required
@never_cache
def webfilters_members_add(request, wf_id):
    """Add member to webfilter — org-scoped via webfilter FK."""
    denied = _feature_forbidden(request, "is_webfilter")
    if denied:
        return denied
    if request.method != "POST":
        return JsonResponse({"error": "method not allowed"}, status=405)
    wf = WebFilters.objects.filter(id=wf_id, organization=request.user.organization).first()
    if not wf:
        return JsonResponse({"error": "not found"}, status=404)
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "invalid JSON"}, status=400)
    member_id = body.get("member_id")
    if not member_id:
        return JsonResponse({"error": {"member_id": ["Required."]}}, status=400)
    from members.models import Members
    member = Members.objects.filter(id=member_id, organization=request.user.organization).first()
    if not member:
        return JsonResponse({"error": "member not found"}, status=404)
    if WebFiltersMembers.objects.filter(member=member).exists():
        return JsonResponse({"error": "member already assigned to a webfilter"}, status=400)
    wfm = WebFiltersMembers(member=member, webfilter=wf)
    try:
        wfm.save()
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=400)
    return JsonResponse({"ok": True, "member_id": member.id, "webfilter_id": wf.id}, status=201)


@login_required
@never_cache
def webfilters_members_remove(request, wf_id, member_id):
    """Remove member from webfilter — org-scoped via webfilter FK."""
    denied = _feature_forbidden(request, "is_webfilter")
    if denied:
        return denied
    if request.method != "DELETE":
        return JsonResponse({"error": "method not allowed"}, status=405)
    wf = WebFilters.objects.filter(id=wf_id, organization=request.user.organization).first()
    if not wf:
        return JsonResponse({"error": "not found"}, status=404)
    from members.models import Members
    member = Members.objects.filter(id=member_id, organization=request.user.organization).first()
    if not member:
        return JsonResponse({"error": "member not found"}, status=404)
    wfm = WebFiltersMembers.objects.filter(member=member, webfilter=wf).first()
    if not wfm:
        return JsonResponse({"error": "not found"}, status=404)
    wfm.delete()
    return JsonResponse({"ok": True})

from zabbix.models import ZabbixConfigs


@login_required
@never_cache
def zabbix_configs_list(request):
    """Superuser-only ZabbixConfigs list + create."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        name = body.get("name", "").strip()
        url = body.get("url", "").strip()
        token = body.get("token", "").strip()
        if not name or not url or not token:
            return JsonResponse({"error": {"name": ["Required."], "url": ["Required."], "token": ["Required."]}}, status=400)
        zc = ZabbixConfigs(name=name, url=url, token=token)
        try:
            zc.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        zc.save()
        return JsonResponse({"id": zc.id, "name": zc.name, "url": zc.url, "token": "****"}, status=201)
    data = [{"id": z.id, "name": z.name, "url": z.url, "token": "****"} for z in ZabbixConfigs.objects.all().order_by("-id")]
    return JsonResponse(data, safe=False)


@login_required
@never_cache
def zabbix_configs_detail(request, zc_id):
    """Superuser-only ZabbixConfigs detail/update/delete — token masked, full value on GET."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    try:
        zc = ZabbixConfigs.objects.get(id=zc_id)
    except ZabbixConfigs.DoesNotExist:
        return JsonResponse({"error": "not found"}, status=404)

    if request.method == "DELETE":
        zc.delete()
        return JsonResponse({"ok": True})

    if request.method == "PUT":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        if "name" in body:
            zc.name = body["name"].strip()
        if "url" in body:
            zc.url = body["url"].strip()
        if "token" in body:
            new_token = body["token"].strip()
            if new_token and new_token != "****":
                zc.token = new_token
        try:
            zc.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        zc.save()
        return JsonResponse({"id": zc.id, "name": zc.name, "url": zc.url, "token": "****"})

    # GET — return full token on detail
    return JsonResponse({"id": zc.id, "name": zc.name, "url": zc.url, "token": zc.token})


def _license_superuser_only(request):
    """`None` when the caller may touch licenses, else the 403 response."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    return None


@login_required
@never_cache
def license_detail(request, lic_id):
    """Superuser-only single License delete (SPEC §V75)."""
    denied = _license_superuser_only(request)
    if denied:
        return denied
    license_obj = Licenses.objects.filter(id=lic_id).first()
    if license_obj is None:
        return JsonResponse({"error": "not found"}, status=404)
    if request.method != "DELETE":
        return JsonResponse({"error": "method not allowed"}, status=405)
    license_obj.delete()
    return JsonResponse({"deleted": lic_id})


@login_required
@never_cache
def license_upload(request):
    """Superuser-only license-file upload (SPEC §V76).

    The dashboard tile posts the raw base64 `.lic` body to `licenses/views.py`
    `license_handler`, which has no auth of its own. This endpoint keeps the
    same validator (`check_license`, the only authority on whether a license is
    acceptable) but behind `is_superuser`, and reports its verdict verbatim.
    """
    denied = _license_superuser_only(request)
    if denied:
        return denied
    if request.method != "POST":
        return JsonResponse({"error": "method not allowed"}, status=405)

    upload = request.FILES.get("file")
    if upload is None:
        return JsonResponse({"error": "file required"}, status=400)
    if upload.size > MAX_LICENSE_UPLOAD:
        return JsonResponse({"error": "file too large"}, status=400)

    try:
        payload = base64.b64decode(upload.read(), validate=True).decode()
        lic_json = json.loads(payload)
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return JsonResponse({"error": "License Decode Error"}, status=400)
    if not isinstance(lic_json, dict):
        return JsonResponse({"error": "License Code Error"}, status=400)

    result = check_license(lic_json)
    return JsonResponse(result, status=200 if result.get("status") else 400)


@login_required
@never_cache
def license_download(request, lic_id):
    """Superuser-only `.lic` download — same payload the Wagtail button emits.

    Informational only (SPEC §V76): the file is not re-uploadable here, the
    vendor's own file is what `license_upload` accepts.
    """
    denied = _license_superuser_only(request)
    if denied:
        return denied
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)
    license_obj = Licenses.objects.filter(id=lic_id).select_related(
        "organization__controller"
    ).first()
    if license_obj is None:
        return JsonResponse({"error": "not found"}, status=404)
    org = license_obj.organization
    payload = {
        "name": str(org.name) if org else None,
        "node_id": str(license_obj.node_id),
        "uuid": str(org.uuid) if org else None,
        "token": (
            base64.b64encode(org.controller.token.encode()).decode()
            if org and org.controller
            else None
        ),
        "license_code": str(license_obj.license_string),
        "is_block_rule": 1 if license_obj.is_block_rule else 0,
    }
    body = base64.b64encode(json.dumps(payload).encode()).decode()
    response = HttpResponse(body, content_type="application/octet-stream")
    response["Content-Disposition"] = (
        f'attachment; filename="{payload["uuid"] or "license"}.lic"'
    )
    return response


@login_required
@never_cache
def licenses_list(request):
    """Superuser-only Licenses list — license_string masked."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)
    licenses = Licenses.objects.all().select_related("organization")

    def row(l):
        # V77: the verdict comes from the model's one validator, never re-derived.
        # `valid_until` lives only inside the encrypted license_string, so a failed
        # decrypt is legitimately null with the reason in `status_msg`.
        valid, valid_until, status_msg = l.check_license()
        org_uuid = str(l.organization.uuid) if l.organization else None
        try:
            features = l.features_name() or ""
        except (json.JSONDecodeError, TypeError):
            features = ""
        # `update_features()` writes "<name>/<org uuid>"; the uuid column already says it.
        if org_uuid and features.endswith("/" + org_uuid):
            features = features[: -len(org_uuid) - 1]
        return {
            "id": l.id,
            "node_id": l.node_id,
            "organization_uuid": org_uuid,
            "organization_name": l.organization.name if l.organization else None,
            "features_name": features,
            "license_features": l.license_features,
            "valid": bool(valid),
            "valid_until": valid_until.isoformat() if valid_until else None,
            "status_msg": status_msg,
            "is_block_rule": l.is_block_rule,
            "license_string": "****",
            "created_at": l.created_at.isoformat() if l.created_at else None,
        }

    return JsonResponse([row(l) for l in licenses], safe=False)


@login_required
@never_cache
def headscale_users(request):
    """Org-scoped HS_Users list + create."""
    if request.method == "GET":
        users = HS_Users.objects.filter(organization=request.user.organization)
        data = [{
            "id": u.id,
            "name": u.name,
            "description": u.description,
            "created_at": u.created_at.isoformat() if u.created_at else None,
        } for u in users]
        return JsonResponse(data, safe=False)

    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        name = body.get("name", "").strip()
        org_id = body.get("organization")
        if not name or not org_id:
            return JsonResponse({"error": {"name": ["Required."], "organization": ["Required."]}}, status=400)
        hs = HS_Users(name=name, description=body.get("description", "").strip(), organization_id=org_id)
        try:
            hs.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        try:
            hs.save()
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)
        return JsonResponse({"id": hs.id, "name": hs.name, "description": hs.description}, status=201)

    return JsonResponse({"error": "method not allowed"}, status=405)


@login_required
@never_cache
def headscale_users_detail(request, user_id):
    """Org-scoped HS_Users detail/update/delete."""
    hs = HS_Users.objects.filter(id=user_id, organization=request.user.organization).first()
    if not hs:
        return JsonResponse({"error": "not found"}, status=404)

    if request.method == "DELETE":
        hs.delete()
        return JsonResponse({"ok": True})

    if request.method == "PUT":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        if "name" in body:
            hs.name = body["name"].strip()
        if "description" in body:
            hs.description = body["description"].strip()
        try:
            hs.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        try:
            hs.save()
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)
        return JsonResponse({"id": hs.id, "name": hs.name, "description": hs.description})

    return JsonResponse({"id": hs.id, "name": hs.name, "description": hs.description})


@login_required
@never_cache
def headscale_nodes(request):
    """Org-scoped HS_Nodes list — org auto-set in save()."""
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)
    nodes = HS_Nodes.objects.filter(organization=request.user.organization)
    data = [{
        "id": n.id,
        "name": n.name,
        "machine_key": n.machine_key,
        "node_key": n.node_key,
        "addresses": n.addresses,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    } for n in nodes]
    return JsonResponse(data, safe=False)


@login_required
@never_cache
def headscale_preauthkeys(request):
    """Org-scoped HS_Preauthkeys list + create."""
    if request.method == "GET":
        keys = HS_Preauthkeys.objects.filter(organization=request.user.organization)
        data = [{
            "id": k.id,
            "key": k.key,
            "is_reusable": k.is_reusable,
            "is_ephemeral": k.is_ephemeral,
            "is_used": k.is_used,
            "hs_user_id": k.hs_user_id,
            "expiration": k.expiration.isoformat() if k.expiration else None,
            "created_at": k.created_at.isoformat() if k.created_at else None,
        } for k in keys]
        return JsonResponse(data, safe=False)

    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        hs_user_id = body.get("hs_user_id")
        if not hs_user_id:
            return JsonResponse({"error": {"hs_user_id": ["Required."]}}, status=400)
        hs_user = HS_Users.objects.filter(id=hs_user_id, organization=request.user.organization).first()
        if not hs_user:
            return JsonResponse({"error": "HS user not found"}, status=404)
        pk_obj = HS_Preauthkeys(
            hs_user=hs_user,
            is_reusable=body.get("is_reusable", False),
            is_ephemeral=body.get("is_ephemeral", False),
        )
        try:
            pk_obj.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        try:
            pk_obj.save()
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)
        return JsonResponse({
            "id": pk_obj.id,
            "key": pk_obj.key,
            "is_reusable": pk_obj.is_reusable,
            "is_ephemeral": pk_obj.is_ephemeral,
            "expiration": pk_obj.expiration.isoformat() if pk_obj.expiration else None,
        }, status=201)

    return JsonResponse({"error": "method not allowed"}, status=405)


@login_required
@never_cache
def headscale_preauthkeys_detail(request, key_id):
    """Org-scoped HS_Preauthkeys detail/delete."""
    pk_obj = HS_Preauthkeys.objects.filter(id=key_id, organization=request.user.organization).first()
    if not pk_obj:
        return JsonResponse({"error": "not found"}, status=404)

    if request.method == "DELETE":
        pk_obj.delete()
        return JsonResponse({"ok": True})

    return JsonResponse({
        "id": pk_obj.id,
        "key": pk_obj.key,
        "is_reusable": pk_obj.is_reusable,
        "is_ephemeral": pk_obj.is_ephemeral,
        "is_used": pk_obj.is_used,
        "expiration": pk_obj.expiration.isoformat() if pk_obj.expiration else None,
    })

def _controller_json(c, mask_token=True):
    """Serialize controller. mask_token=True for list, False for detail GET."""
    config = to_dictionary(c.configuration)
    return {
        "id": c.id,
        "name": c.name,
        "description": c.description,
        "uri": c.uri,
        "token": "****" if mask_token else c.token,
        "is_online": c.is_online,
        # V156: stored facts, always strings. The model's node_id()/version()
        # are methods (not serializable) and a raw get() leaks None or a number.
        "node_id": str(config.get("address") or ""),
        "version": str(config.get("version") or ""),
    }


@login_required
@never_cache
def controllers_list(request):
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    if request.method == "POST":
        return controllers_create(request)
    data = [_controller_json(c) for c in Controllers.objects.all().order_by("-id")]
    return JsonResponse(data, safe=False)


def controllers_create(request):
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "invalid JSON"}, status=400)
    name = body.get("name", "").strip()
    uri = body.get("uri", "").strip()
    token = body.get("token", "").strip()
    if not name or not uri or not token:
        return JsonResponse({"error": {"name": ["Required."], "uri": ["Required."], "token": ["Required."]}}, status=400)
    # Validate ZT connection before save
    try:
        zt = Zerotier(uri, token)
        zt.status()
    except Exception as e:
        return JsonResponse({"error": f"Cannot connect to BackOne controller: {e}"}, status=400)
    c = Controllers(name=name, description=body.get("description", "").strip(), uri=uri, token=token)
    try:
        c.full_clean()
    except ValidationError as e:
        return JsonResponse({"error": e.message_dict}, status=400)
    try:
        c.save()
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=400)
    return JsonResponse(_controller_json(c), status=201)


@login_required
@never_cache
def controllers_detail(request, controller_id):
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    try:
        c = Controllers.objects.get(id=controller_id)
    except Controllers.DoesNotExist:
        return JsonResponse({"error": "not found"}, status=404)

    if request.method == "DELETE":
        c.delete()
        return JsonResponse({"ok": True})

    if request.method == "PUT":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        if "name" in body:
            c.name = body["name"].strip()
        if "description" in body:
            c.description = body["description"].strip()
        if "uri" in body:
            c.uri = body["uri"].strip()
        if "token" in body:
            new_token = body["token"].strip()
            if new_token and new_token != "****":
                c.token = new_token
        # Validate ZT if uri or token changed
        if "uri" in body or ("token" in body and body.get("token", "").strip() != "****"):
            try:
                zt = Zerotier(c.uri, c.token)
                zt.status()
            except Exception as e:
                return JsonResponse({"error": f"Cannot connect to BackOne controller: {e}"}, status=400)
        try:
            c.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        try:
            c.save()
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    return JsonResponse(_controller_json(c, mask_token=(request.method != "GET")))

def _ot_qs(request):
    """Org-scoped OperationalTime queryset."""
    if request.user.is_superuser:
        return OperationalTime.objects.all()
    return OperationalTime.objects.filter(organization=request.user.organization)


DAY_ENABLED_FIELDS = [
    "is_mon", "is_tue", "is_wed", "is_thu", "is_fri", "is_sat", "is_sun",
]
DAY_TIME_FIELDS = [
    "mon_start", "mon_end", "tue_start", "tue_end", "wed_start", "wed_end",
    "thu_start", "thu_end", "fri_start", "fri_end", "sat_start", "sat_end",
    "sun_start", "sun_end",
]


def _operational_time_json(ot):
    data = {
        "id": ot.id,
        "network_id": ot.network_id,
        "network_name": ot.network.name if ot.network else None,
        "created_at": ot.created_at.isoformat() if ot.created_at else None,
        "updated_at": ot.updated_at.isoformat() if ot.updated_at else None,
    }
    for f in DAY_ENABLED_FIELDS + DAY_TIME_FIELDS:
        data[f] = getattr(ot, f)
    return data


def _apply_ot_body(ot, body):
    """Set day fields from JSON body with type checks. Returns error dict or None."""
    err = {}
    for f in DAY_ENABLED_FIELDS:
        if f in body:
            if not isinstance(body[f], bool):
                err[f] = ["Must be boolean."]
            else:
                setattr(ot, f, body[f])
    for f in DAY_TIME_FIELDS:
        if f in body:
            v = body[f]
            if isinstance(v, bool) or not isinstance(v, int):
                err[f] = ["Must be an integer hour (1-24)."]
            else:
                setattr(ot, f, v)
    return err or None


def _resolve_ot_network(request, body):
    """Resolve + org-scope network_id from body. Returns (network, error)."""
    network_id = str(body.get("network_id", "")).strip()
    if not network_id:
        return None, {"network_id": ["Required."]}
    net = network_qs(request).filter(network_id=network_id).first()
    if net is None:
        return None, {"network_id": ["Not found."]}
    return net, None


@login_required
@never_cache
def operational_times(request):
    """Org-scoped OperationalTime list + create (spec §I /api/app/operational-times/)."""
    denied = _feature_forbidden(request, "is_nms")
    if denied:
        return denied
    if request.method == "GET":
        rows = _ot_qs(request).select_related("network").order_by("id")
        return JsonResponse([_operational_time_json(ot) for ot in rows], safe=False)

    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        net, err = _resolve_ot_network(request, body)
        if err:
            return JsonResponse({"error": err}, status=400)
        ot = OperationalTime(
            network=net, user=request.user, organization=request.user.organization
        )
        err = _apply_ot_body(ot, body)
        if err:
            return JsonResponse({"error": err}, status=400)
        try:
            ot.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        ot.save()
        return JsonResponse(_operational_time_json(ot), status=201)

    return JsonResponse({"error": "method not allowed"}, status=405)


@login_required
@never_cache
def operational_time_detail(request, ot_id):
    """Org-scoped OperationalTime detail/update/delete."""
    denied = _feature_forbidden(request, "is_nms")
    if denied:
        return denied
    ot = _ot_qs(request).filter(id=ot_id).first()
    if ot is None:
        return JsonResponse({"error": "not found"}, status=404)

    if request.method == "GET":
        return JsonResponse(_operational_time_json(ot))

    if request.method == "DELETE":
        ot.delete()
        return JsonResponse({"ok": True})

    if request.method == "PUT":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        if "network_id" in body:
            net, err = _resolve_ot_network(request, body)
            if err:
                return JsonResponse({"error": err}, status=400)
            ot.network = net
        err = _apply_ot_body(ot, body)
        if err:
            return JsonResponse({"error": err}, status=400)
        try:
            ot.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        ot.save()
        return JsonResponse(_operational_time_json(ot))

    return JsonResponse({"error": "method not allowed"}, status=405)


FEATURES_INT_FIELDS = ["number_of_network", "number_of_member"]
FEATURES_BOOL_FIELDS = [
    "network_multi_ip", "network_rules", "member_multi_ip", "authorize",
    "bridge", "tags", "web", "ssh", "synchronize", "geolocation",
    "online_offline", "is_export", "mobile_connect", "map_dashboard",
    "is_nms", "is_webfilter", "is_webfilter_multinet", "is_dpi",
    "is_telkomsel", "is_deauth_timer", "is_simple_list", "is_lte_signal",
]


def _features_json(f):
    data = {
        "id": f.id,
        "name": f.name,
        "description": f.description,
        "uuid": str(f.uuid),
        "created_at": f.created_at.isoformat() if f.created_at else None,
        "updated_at": f.updated_at.isoformat() if f.updated_at else None,
    }
    for fld in FEATURES_INT_FIELDS + FEATURES_BOOL_FIELDS:
        data[fld] = getattr(f, fld)
    return data


def _apply_features_body(f, body):
    """Set Features fields from JSON body with type checks. Returns error dict or None."""
    err = {}
    for fld in ("name", "description"):
        if fld in body:
            if not isinstance(body[fld], str):
                err[fld] = ["Must be a string."]
            else:
                setattr(f, fld, body[fld].strip())
    for fld in FEATURES_INT_FIELDS:
        if fld in body:
            v = body[fld]
            if isinstance(v, bool) or not isinstance(v, int):
                err[fld] = ["Must be an integer."]
            else:
                setattr(f, fld, v)
    for fld in FEATURES_BOOL_FIELDS:
        if fld in body:
            if not isinstance(body[fld], bool):
                err[fld] = ["Must be boolean."]
            else:
                setattr(f, fld, body[fld])
    return err or None


@login_required
@never_cache
def features_list(request):
    """Superuser-only Features list + create (global license-tier table)."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    if request.method == "GET":
        rows = Features.objects.all().order_by("id")
        return JsonResponse([_features_json(f) for f in rows], safe=False)

    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        f = Features()
        err = _apply_features_body(f, body)
        if err:
            return JsonResponse({"error": err}, status=400)
        try:
            f.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        f.save()
        return JsonResponse(_features_json(f), status=201)

    return JsonResponse({"error": "method not allowed"}, status=405)


@login_required
@never_cache
def features_detail(request, feature_id):
    """Superuser-only Features detail/update/delete."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    try:
        f = Features.objects.get(id=feature_id)
    except Features.DoesNotExist:
        return JsonResponse({"error": "not found"}, status=404)

    if request.method == "GET":
        return JsonResponse(_features_json(f))

    if request.method == "DELETE":
        f.delete()  # Organizations.features is SET_NULL — safe
        return JsonResponse({"ok": True})

    if request.method == "PUT":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "invalid JSON"}, status=400)
        err = _apply_features_body(f, body)
        if err:
            return JsonResponse({"error": err}, status=400)
        try:
            f.full_clean()
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)
        f.save()
        return JsonResponse(_features_json(f))

    return JsonResponse({"error": "method not allowed"}, status=405)


ORG_IMAGE_FIELDS = ("logo", "logo_dashboard", "favicon")
ORG_IMAGE_EXTENSIONS = ("png", "jpg", "jpeg", "gif", "webp", "ico")
MAX_ORG_IMAGE_UPLOAD = 2 * 1024 * 1024


def _org_image_json(img, request):
    # Absolute: the SPA is a separate origin, a relative /media/ path would
    # resolve against it and 404 (§T73 image slots).
    if img is None:
        return None
    return {"id": img.id, "url": request.build_absolute_uri(img.file.url)}


def _org_json(o, request):
    return {
        "id": o.id,
        "name": o.name,
        "uuid": str(o.uuid),
        "is_no_org": o.is_no_org,
        "controller": (
            {"id": o.controller_id, "name": o.controller.name}
            if o.controller_id else None
        ),
        "features": (
            {"id": o.features_id, "name": o.features.name}
            if o.features_id else None
        ),
        "site": (
            {"id": o.site_id, "hostname": o.site.hostname, "port": o.site.port,
             "site_name": o.site.site_name}
            if o.site_id else None
        ),
        "logo": _org_image_json(o.logo, request),
        "logo_dashboard": _org_image_json(o.logo_dashboard, request),
        "favicon": _org_image_json(o.favicon, request),
        "devices": [{
            "id": d.id,
            "name": d.name,
            "device_id": d.device_id,
            "username": d.username,
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "updated_at": d.updated_at.isoformat() if d.updated_at else None,
        } for d in o.devices.all()],
    }


def _org_qs():
    return Organizations.objects.select_related(
        "controller", "features", "site", "logo", "logo_dashboard", "favicon",
    ).prefetch_related("devices").order_by("name")


def _org_reference_counts(o):
    """Every relation pointing at `o`, counted (SPEC §V81).

    Walked from `_meta.related_objects`, never a hand list: a new FK added to
    Organizations must start blocking deletes without anyone remembering this.
    """
    counts = {}
    for rel in o._meta.related_objects:
        if rel.many_to_many:
            n = getattr(o, rel.get_accessor_name()).count()
        else:
            n = rel.related_model._default_manager.filter(
                **{rel.field.name: o},
            ).count()
        if n:
            counts[f"{rel.related_model._meta.label}.{rel.field.name}"] = n
    return counts


def _branding_site(request):
    """Request host -> `Site`, then the default fallback (§V97).

    Never `.get()`: `Organizations.site` is `OneToOne` today, but a relaxed
    constraint must degrade to `None`, not to `MultipleObjectsReturned` -> 500.
    """
    host = request.get_host().split(":")[0].lower()
    return (
        Site.objects.filter(hostname=host).first()
        or Site.objects.filter(is_default_site=True).first()
    )


@never_cache
def branding(request):
    """Unauthenticated white-label payload (§V97, §V98).

    No `@login_required`: the SPA renders its login screen from this. Display
    fields only - an org id/uuid/controller here is tenant enumeration.
    """
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)
    site = _branding_site(request)
    org = Organizations.objects.filter(site=site).first() if site else None
    payload = {"title": (site.site_name or None) if site else None}
    for field in ORG_IMAGE_FIELDS:
        image = getattr(org, field) if org else None
        # Absolute: the SPA would resolve a relative path against its own origin.
        payload[f"{field}_url"] = (
            request.build_absolute_uri(image.file.url) if image else None
        )
    response = JsonResponse(payload)
    response["Cache-Control"] = "no-store"
    return response


def _apply_org_body(o, body, creating):
    """Set editable Organizations fields. Returns error dict or None."""
    err = {}
    if "name" in body or creating:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            err["name"] = ["Required."]
        else:
            o.name = name.strip()
    if "is_no_org" in body:
        if not isinstance(body["is_no_org"], bool):
            err["is_no_org"] = ["Must be boolean."]
        else:
            o.is_no_org = body["is_no_org"]
    # V81-hardening: `Organizations.save()` silently falls back to Features id 1,
    # so an absent/unknown tier would hand out an entitlement nobody picked.
    if "features" in body or creating:
        v = body.get("features")
        if isinstance(v, bool) or not isinstance(v, int):
            err["features"] = ["Required integer."]
        elif not Features.objects.filter(id=v).exists():
            err["features"] = ["Unknown features."]
        else:
            o.features_id = v
    if "controller" in body:
        v = body["controller"]
        if v is None:
            o.controller_id = None
        elif isinstance(v, bool) or not isinstance(v, int):
            err["controller"] = ["Must be an integer or null."]
        elif not Controllers.objects.filter(id=v).exists():
            err["controller"] = ["Unknown controller."]
        else:
            o.controller_id = v
    if "site" in body:
        v = body["site"]
        if v is None:
            o.site_id = None
        elif isinstance(v, bool) or not isinstance(v, int):
            err["site"] = ["Must be an integer or null."]
        else:
            site = Site.objects.filter(id=v).first()
            if site is None:
                err["site"] = ["Unknown site."]
            elif site.is_default_site:
                err["site"] = ["Default site cannot be bound."]
            elif Organizations.objects.filter(site=site).exclude(pk=o.pk).exists():
                err["site"] = ["Site already bound to another organization."]
            else:
                o.site_id = v
    # §T71: `site_name` rides on the organization body but lands on the bound
    # `Site`; validated here so a bad value never reaches the write below.
    if "site_name" in body:
        name = body["site_name"]
        if not isinstance(name, str) or not name.strip():
            err["site_name"] = ["Required."]
        elif len(name.strip()) > 255:
            err["site_name"] = ["Must be 255 characters or fewer."]
        elif o.site_id is None:
            err["site_name"] = ["Organization has no site."]
    return err or None


def _save_org(o, body):
    """Persist the organization plus any `site_name` in one transaction (§T71)."""
    with transaction.atomic():  # savepoint: a duplicate name must not poison the tx
        o.save()
        if "site_name" in body:
            Site.objects.filter(pk=o.site_id).update(site_name=body["site_name"].strip())

@login_required
@never_cache
def organizations_devices(request):
    """Superuser-only organizations list (with devices) and create (§V80)."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    if request.method == "GET":
        return JsonResponse([_org_json(o, request) for o in _org_qs()], safe=False)
    if request.method != "POST":
        return JsonResponse({"error": "method not allowed"}, status=405)
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "invalid JSON"}, status=400)
    o = Organizations()
    err = _apply_org_body(o, body, creating=True)
    if err:
        return JsonResponse({"error": err}, status=400)
    try:
        _save_org(o, body)
    except IntegrityError:
        return JsonResponse({"error": {"name": ["Already exists."]}}, status=400)
    return JsonResponse(_org_json(_org_qs().get(pk=o.pk), request), status=201)


@login_required
@never_cache
def organizations_detail(request, org_id):
    """Superuser-only organization detail/update/delete (§V80, §V81)."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    o = Organizations.objects.filter(id=org_id).first()
    if o is None:
        return JsonResponse({"error": "not found"}, status=404)
    if request.method == "GET":
        return JsonResponse(_org_json(_org_qs().get(pk=o.pk), request))
    if request.method == "DELETE":
        counts = _org_reference_counts(o)
        if counts:
            return JsonResponse({"error": "referenced", "references": counts}, status=400)
        try:
            o.delete()
        except (ProtectedError, RestrictedError):
            return JsonResponse({"error": "referenced"}, status=400)
        return JsonResponse({"deleted": org_id})
    if request.method in ("PATCH", "PUT"):
        body = _json_body(request)
        if body is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        err = _apply_org_body(o, body, creating=False)
        if err:
            return JsonResponse({"error": err}, status=400)
        try:
            _save_org(o, body)
        except IntegrityError:
            return JsonResponse({"error": {"name": ["Already exists."]}}, status=400)
        return JsonResponse(_org_json(_org_qs().get(pk=o.pk), request))
    return JsonResponse({"error": "method not allowed"}, status=405)


@login_required
@never_cache
def organizations_image(request, org_id, field):
    """Superuser-only brand-image set/clear (§V84).

    Extension whitelist lives here, not in Wagtail: `Image.file` carries no
    validator, so `full_clean()` accepts an `<svg><script>` payload, and
    `/media/` is same-origin.
    """
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    if field not in ORG_IMAGE_FIELDS:
        return JsonResponse({"error": "not found"}, status=404)
    o = Organizations.objects.filter(id=org_id).first()
    if o is None:
        return JsonResponse({"error": "not found"}, status=404)
    if request.method == "DELETE":
        setattr(o, field, None)
        o.save()
        return JsonResponse({"ok": True})
    if request.method != "POST":
        return JsonResponse({"error": "method not allowed"}, status=405)
    upload = request.FILES.get("file")
    if upload is None:
        return JsonResponse({"error": {"file": ["Required."]}}, status=400)
    ext = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
    if ext not in ORG_IMAGE_EXTENSIONS:
        return JsonResponse(
            {"error": {"file": [f"Extension must be one of {', '.join(ORG_IMAGE_EXTENSIONS)}."]}},
            status=400,
        )
    if upload.size > MAX_ORG_IMAGE_UPLOAD:
        return JsonResponse({"error": {"file": ["Must be 2 MB or smaller."]}}, status=400)
    image = get_image_model()(
        title=f"{o.name} {field}"[:255], file=upload, uploaded_by_user=request.user,
    )
    image.save()
    setattr(o, field, image)
    o.save()
    return JsonResponse(_org_image_json(image, request), status=201)


def _group_save(g, members):
    """Persist `g` plus any requested `member_org` change.

    `ParentalManyToManyField` flushes its M2M rows on `save()`, not on `set()`:
    `set()` alone writes nothing to the through table.
    """
    g.save()
    if members is not None:
        g.member_org.set(members)
        g.save()


def _group_org_json(g):
    return {
        "id": g.id,
        "name": g.name,
        "main_org": {"id": g.main_org_id, "name": g.main_org.name},
        "member_org": [{"id": m.id, "name": m.name} for m in g.member_org.all()],
    }


def _apply_group_body(g, body, creating):
    """Validate a group write. Returns `(error dict or None, member orgs or None)`.

    `limit_choices_to` on `main_org`/`member_org` only filters admin forms, so
    `is_no_org` and self-membership are re-checked here (§V83).
    """
    err = {}
    if "name" in body or creating:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            err["name"] = ["Required."]
        else:
            g.name = name.strip()
    main_id = body.get("main_org")
    if "main_org" in body or creating:
        if isinstance(main_id, bool) or not isinstance(main_id, int):
            err["main_org"] = ["Required integer."]
        else:
            org = Organizations.objects.filter(id=main_id).first()
            if org is None:
                err["main_org"] = ["Unknown organization."]
            elif org.is_no_org:
                err["main_org"] = ["Organization is not selectable."]
            elif GroupOrganizations.objects.filter(main_org_id=main_id).exclude(pk=g.pk).exists():
                err["main_org"] = ["Organization already has a group."]
            else:
                g.main_org_id = main_id
    members = None
    if "member_org" in body:
        raw = body["member_org"]
        if not isinstance(raw, list) or any(
            isinstance(x, bool) or not isinstance(x, int) for x in raw
        ):
            err["member_org"] = ["Must be a list of integers."]
        else:
            orgs = list(Organizations.objects.filter(id__in=raw))
            missing = set(raw) - {m.id for m in orgs}
            if missing:
                err["member_org"] = [f"Unknown organizations: {sorted(missing)}."]
            elif any(m.is_no_org for m in orgs):
                err["member_org"] = ["Organization is not selectable."]
            elif isinstance(main_id, int) and main_id in raw:
                err["member_org"] = ["Main organization cannot also be a member."]
            else:
                members = orgs
    return err or None, members


@login_required
@never_cache
def group_organizations(request):
    """Superuser-only Group Organization list + create (§V80, §V82, §V83)."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    if request.method == "GET":
        rows = GroupOrganizations.objects.select_related("main_org").prefetch_related(
            "member_org",
        ).order_by("name")
        return JsonResponse([_group_org_json(g) for g in rows], safe=False)
    if request.method != "POST":
        return JsonResponse({"error": "method not allowed"}, status=405)
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "invalid JSON"}, status=400)
    g = GroupOrganizations()
    err, members = _apply_group_body(g, body, creating=True)
    if err:
        return JsonResponse({"error": err}, status=400)
    try:
        with transaction.atomic():
            _group_save(g, members)
    except IntegrityError:
        return JsonResponse(
            {"error": {"name": ["Already exists."], "main_org": ["Organization already has a group."]}},
            status=400,
        )
    g.refresh_from_db()
    return JsonResponse(_group_org_json(g), status=201)


@login_required
@never_cache
def group_organizations_detail(request, group_id):
    """Superuser-only Group Organization detail/update/delete (§V80)."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    g = GroupOrganizations.objects.filter(id=group_id).first()
    if g is None:
        return JsonResponse({"error": "not found"}, status=404)
    if request.method == "GET":
        return JsonResponse(_group_org_json(g))
    if request.method == "DELETE":
        g.delete()
        return JsonResponse({"deleted": group_id})
    if request.method in ("PATCH", "PUT"):
        # PUT and PATCH both partial: the SPA sends only what it changed.
        body = _json_body(request)
        if body is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        err, members = _apply_group_body(g, body, creating=False)
        if err:
            return JsonResponse({"error": err}, status=400)
        try:
            with transaction.atomic():
                _group_save(g, members)
        except IntegrityError:
            return JsonResponse(
                {"error": {"name": ["Already exists."], "main_org": ["Organization already has a group."]}},
                status=400,
            )
        g.refresh_from_db()
        return JsonResponse(_group_org_json(g))
    return JsonResponse({"error": "method not allowed"}, status=405)


def _site_json(s):
    return {
        "id": s.id,
        "hostname": s.hostname,
        "port": s.port,
        "site_name": s.site_name,
        "is_default_site": s.is_default_site,
        "bound_org": Organizations.objects.filter(site=s).values_list("id", flat=True).first(),
    }


@login_required
@never_cache
def sites(request):
    """Superuser-only Site picker list + create (§V85)."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "forbidden"}, status=403)
    if request.method == "GET":
        return JsonResponse(
            [_site_json(s) for s in Site.objects.order_by("hostname", "port")],
            safe=False,
        )
    if request.method != "POST":
        return JsonResponse({"error": "method not allowed"}, status=405)
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "invalid JSON"}, status=400)
    hostname = body.get("hostname")
    port = body.get("port", 80)
    site_name = body.get("site_name")
    err = {}
    if not isinstance(hostname, str) or not hostname.strip():
        err["hostname"] = ["Required."]
    if isinstance(port, bool) or not isinstance(port, int) or port < 1:
        err["port"] = ["Must be a positive integer."]
    if not isinstance(site_name, str) or not site_name.strip():
        err["site_name"] = ["Required."]
    if err:
        return JsonResponse({"error": err}, status=400)
    hostname = hostname.strip().lower()
    if Site.objects.filter(hostname=hostname, port=port).exists():
        return JsonResponse({"error": {"hostname": ["Already exists."]}}, status=400)
    site_name = site_name.strip()
    try:
        with transaction.atomic():
            page = Page(
                title=site_name, slug=slugify(f"{hostname}-{port}")[:255], live=True,
            )
            Page.get_first_root_node().add_child(instance=page)
            page.save_revision().publish()
            site = Site.objects.create(
                hostname=hostname, port=port, site_name=site_name,
                root_page=page, is_default_site=False,
            )
    except IntegrityError:
        return JsonResponse({"error": {"hostname": ["Already exists."]}}, status=400)
    return JsonResponse(_site_json(site), status=201)

ACCESS_LOG_LIMIT = 200  # ponytail: no server pagination; add paging when >200 matters.

# V30: path_info holds passwordless login tokens, session_hash/http_accept are
# credentials-adjacent — never in the payload.
ACCESS_LOG_FIELDS = ("id", "username", "ip_address", "user_agent", "attempt_time")


def _access_log_usernames(request):
    """V31: usernames whose access rows this caller may see, or None = all.

    Never filter by organization=None — that would match every NULL-org user.
    """
    if request.user.is_superuser:
        return None
    org = request.user.organization
    if org is None or org.is_no_org:
        return [request.user.get_username()]
    return list(
        User.objects.filter(organization=org).values_list("username", flat=True)
    )


@login_required
@never_cache
def access_logs(request):
    """Read-only axes login history (SPEC V26, V27, V29, V31)."""
    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)

    usernames = _access_log_usernames(request)

    # V29: axes models declare no Meta.ordering, so state it explicitly.
    def rows(qs, extra):
        if usernames is not None:
            qs = qs.filter(username__in=usernames)
        return [
            {
                **{f: getattr(r, f) for f in ACCESS_LOG_FIELDS},
                "attempt_time": r.attempt_time.isoformat() if r.attempt_time else None,
                **extra(r),
            }
            for r in qs.order_by("-attempt_time", "-id")[:ACCESS_LOG_LIMIT]
        ]

    return JsonResponse({
        "logs": rows(
            AccessLog.objects.all(),
            lambda r: {"logout_time": r.logout_time.isoformat() if r.logout_time else None},
        ),
        "failures": rows(AccessFailureLog.objects.all(), lambda r: {"locked_out": r.locked_out}),
    })


# ---------------------------------------------------------------------------
# Member writes (SPEC §C). Every mutation goes through Members.save()/delete()
# so the controller and the DB cannot drift; the only carve-out is
# `?force=true`, which drops a row whose controller member is already gone.
# ---------------------------------------------------------------------------

MEMBER_EDITABLE = (
    "name",
    "member_code",
    "description",
    "ipaddress",
    "tags",
    "is_authorized",
    "is_bridge",
    "is_no_auto_ip",
    "address",
)
MEMBER_IMMUTABLE = ("network_id", "member_id")


def _zerotier(network):
    return Zerotier(network.controller.uri, network.controller.token)


def _controller_unreachable():
    return JsonResponse(
        {"error": "controller unreachable", "rule": "controller_unreachable"},
        status=502,
    )


def _member_payload(member):
    # `_parse_lat_lng` is the only reader of the Wagtail `name;POINT(lng lat)`
    # string, so clients get numbers instead of re-learning that format.
    lat, lng = _parse_lat_lng(member.location) if member.location else (None, None)
    return {
        "id": member.id,
        "member_id": member.member_id,
        "network_id": member.network.network_id,
        "name": member.name,
        "member_code": member.member_code,
        "description": member.description,
        "ipaddress": member.ipaddress,
        "tags": member.tags,
        "is_authorized": 1 if member.is_authorized else 0,
        "is_bridge": member.is_bridge,
        "is_no_auto_ip": member.is_no_auto_ip,
        "address": member.address,
        "lat": lat,
        "lng": lng,
    }


def _validate_member(member):
    """`full_clean()` minus the fields the controller/save() own (SPEC §C).

    The admin's ModelForm never validates `user`, `organization`, `peers`,
    `mqtt` or `configuration` — they are derived in `save()` — so validating
    raw model instances has to exclude them or every write fails on blanks.
    """
    member.user = member.network.user
    member.organization = member.network.organization
    member.full_clean(exclude=["peers", "mqtt", "configuration"])


def _json_body(request):
    try:
        body = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def _geocode_address(address):
    """Address -> Wagtail `name;POINT(lng lat)`, or `(None, error)`.

    Server-side only: `GOOGLE_MAPS_V3_APIKEY` is referrer-restricted and
    answers server calls with REQUEST_DENIED, so this needs its own
    IP-restricted key.
    """
    key = settings.GOOGLE_MAPS_GEOCODE_API_KEY
    if not key:
        return None, "geocoder not configured (set GOOGLE_MAPS_GEOCODE_API_KEY)"
    url = "https://maps.googleapis.com/maps/api/geocode/json?address=%s&key=%s" % (
        urllib.parse.quote(address),
        urllib.parse.quote(key),
    )
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return None, "geocoder unreachable: %s" % exc

    results = data.get("results") or []
    if data.get("status") != "OK" or not results:
        return None, "address not found (%s)" % (
            data.get("error_message") or data.get("status")
        )
    loc = results[0].get("geometry", {}).get("location", {})
    if "lat" not in loc or "lng" not in loc:
        return None, "address not found"
    point = "POINT(%s %s)" % (loc["lng"], loc["lat"])
    # Every reader splits the stored string on ";" and " ", so the label must
    # carry neither, and it must leave room for the point within max_length.
    label = str(results[0].get("formatted_address") or address)
    label = label.replace(";", ",").strip()[: 250 - len(point) - 1].strip()
    return "%s;%s" % (label, point), None


def _apply_address(user, member, body):
    """Gate + geocode `body["address"]` before the row is written.

    Write-or-reject: an address that does not resolve never reaches the row,
    and an org without the GeoLocation feature never reaches the geocoder.
    Normalizes `body["address"]` so the MEMBER_EDITABLE loop below writes the
    same value that was geocoded. Returns an error `JsonResponse` or `None`.
    """
    if "address" not in body:
        return None
    address = (body.get("address") or "").strip()
    if not address:
        body["address"] = None
        member.location = None
        return None

    features = getattr(getattr(user, "organization", None), "features", None)
    if features is None or not features.geolocation:
        return JsonResponse(
            {
                "error": {
                    "address": [
                        "GeoLocation feature is not enabled for this organization."
                    ]
                }
            },
            status=403,
        )

    location, err = _geocode_address(address)
    if err:
        return JsonResponse({"error": {"address": [err]}}, status=400)

    body["address"] = address
    member.location = location
    return None


def _member_from_controller(network, member_id, body):
    """Build the row from the controller's view of member_id (SPEC V41).

    Adopting a pending member must leave it pending: the controller's
    `authorized`/`activeBridge`/`noAutoAssignIps`/`ipAssignments` seed the row,
    and only keys the caller actually sent override them.
    """
    status, info = _zerotier(network).get_member_info_ex(network.network_id, member_id)
    if status is None:
        return None, _controller_unreachable()
    if status != 200 or not isinstance(info, dict):
        return None, JsonResponse(
            {"error": "member not found on controller", "rule": "controller_unknown_member"},
            status=400,
        )

    member = Members(
        network=network,
        member_id=member_id,
        name=body.get("name") or "NET-%s MEMBER-%s" % (network.network_id, member_id),
    )
    member.is_authorized = bool(info.get("authorized", False))
    member.is_bridge = bool(info.get("activeBridge", False))
    member.is_no_auto_ip = bool(info.get("noAutoAssignIps", False))
    ips = info.get("ipAssignments") or []
    member.ipaddress = ",".join(str(ip) for ip in ips) if ips else None
    for field in ("member_code", "description", "tags"):
        if field in body:
            member.__setattr__(field, body[field])
    return member, None


def _member_create(request):
    # SPEC §C: a denial is reported before the controller is asked anything.
    rule = member_write_denial(request.user, None, "add")
    if rule:
        return JsonResponse({"error": "not allowed", "rule": rule}, status=403)

    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "invalid JSON"}, status=400)

    network_id = body.get("network_id")
    member_id = str(body.get("member_id") or "").strip()
    if not network_id or not member_id:
        return JsonResponse(
            {"error": {"network_id": ["Required"], "member_id": ["Required"]}},
            status=400,
        )

    network = network_qs(request).filter(network_id=network_id).first()
    if network is None:
        return JsonResponse({"error": "network not found"}, status=404)

    if Members.objects.filter(network=network, member_id=member_id).exists():
        return JsonResponse(
            {"error": {"member_id": ["Member ID already exist in this network!"]}},
            status=400,
        )

    member, err = _member_from_controller(network, member_id, body)
    if err:
        return err

    denial = _apply_address(request.user, member, body)
    if denial:
        return denial

    for field in MEMBER_EDITABLE:
        if field in body:
            member.__setattr__(field, body[field])

    try:
        _validate_member(member)
    except ValidationError as e:
        return JsonResponse({"error": e.message_dict}, status=400)

    try:
        member.save()
    except ValidationError as e:
        return JsonResponse({"error": " ".join(e.messages)}, status=502)
    except IntegrityError:
        return JsonResponse(
            {"error": {"member_id": ["Member ID already exist in this network!"]}},
            status=400,
        )

    return JsonResponse(_member_payload(member), status=201)


@login_required
@never_cache
def member_detail(request, member_id):
    # Scope first, then permission: a foreign member must be indistinguishable
    # from a missing one (SPEC V3), so a 404 wins over a 403 here.
    member, error = _member_for_request(request, member_id)
    if error:
        return error

    if request.method == "GET":
        return JsonResponse(_member_payload(member))

    if request.method == "PATCH":
        rule = member_write_denial(request.user, member, "change")
        if rule:
            return JsonResponse({"error": "not allowed", "rule": rule}, status=403)

        body = _json_body(request)
        if body is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        immutable = [f for f in MEMBER_IMMUTABLE if f in body]
        if immutable:
            return JsonResponse(
                {"error": {f: ["Cannot be changed after creation."] for f in immutable}},
                status=400,
            )

        denial = _apply_address(request.user, member, body)
        if denial:
            return denial

        for field in MEMBER_EDITABLE:
            if field in body:
                member.__setattr__(field, body[field])

        try:
            _validate_member(member)
        except ValidationError as e:
            return JsonResponse({"error": e.message_dict}, status=400)

        try:
            member.save()
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages)}, status=502)

        return JsonResponse(_member_payload(member))

    if request.method == "DELETE":
        rule = member_write_denial(request.user, member, "delete")
        if rule:
            return JsonResponse({"error": "not allowed", "rule": rule}, status=403)

        if request.GET.get("force") == "true":
            # SPEC V42 carve-out: the controller member is already gone, so the
            # row can only be dropped locally. Reachable only after the plain
            # DELETE answered 409 with the controller's refusal.
            logger.warning(
                "Force-dropping member row %s (%s) without controller call, by %s",
                member.member_id,
                member.network.network_id,
                request.user.username,
            )
            Members.objects.filter(pk=member.pk).delete()
            return JsonResponse({"ok": True, "forced": True})

        try:
            member.delete()
        except ValidationError as e:
            return JsonResponse(
                {
                    "error": " ".join(e.messages),
                    "rule": "controller_refused_delete",
                    "force_available": True,
                },
                status=409,
            )
        return JsonResponse({"ok": True})

    return JsonResponse({"error": "method not allowed"}, status=405)


@login_required
@never_cache
def network_controller_members(request, network_id):
    """Read-only picker: controller members with no Members row yet (V39)."""
    network = network_qs(request).filter(network_id=network_id).first()
    if network is None:
        return JsonResponse({"error": "not found"}, status=404)

    zt = _zerotier(network)
    status, payload = zt.list_members_ex(network.network_id)
    # A failure dict is `{'status': 0}` and nothing else; iterating it naively
    # would offer a member called "status" (V44). Never swallow into [].
    if status is None or not isinstance(payload, dict) or set(payload) == {"status"}:
        return _controller_unreachable()

    known = set(
        Members.objects.filter(network=network).values_list("member_id", flat=True)
    )
    data = []
    for member_id in payload:
        if member_id in known:
            continue
        info_status, info = zt.get_member_info_ex(network.network_id, member_id)
        if info_status != 200 or not isinstance(info, dict):
            continue
        data.append(
            {
                "member_id": member_id,
                "authorized": bool(info.get("authorized", False)),
                "ipaddress": ",".join(str(ip) for ip in info.get("ipAssignments") or []),
                # V136: the seed must cover every field adoption writes, or an
                # operator cannot see the bridge value that will be applied.
                "is_bridge": bool(info.get("activeBridge", False)),
            }
        )
    return JsonResponse(data, safe=False)


@login_required
@never_cache
def mqtt_list(request):
    """Read-only telemetry list for the SPA /mqtt page (SPEC V59, V60, V124,
    V172-V174). `Mqtt.member_id` is a plain CharField with no FK and no org
    column, so the scope is resolved through this caller's member set. Paged
    and searched in SQL so a 2000-member tenant reaches every row; newest
    snapshot first, `-id` breaking ties so no row can land on two pages.
    """

    # V124: the same permission the Wagtail MQTT snippet menu requires, so the
    # SPA is never the laxer door. Checked before any query.
    if not request.user.has_perm("mqtt.view_mqtt"):
        return JsonResponse({"error": "forbidden"}, status=403)

    if request.method != "GET":
        return JsonResponse({"error": "method not allowed"}, status=405)

    page, page_size = _page_number(request), _page_size(request)

    names = {}
    network_ids = {}
    ambiguous = set()
    for member_id, name, network_id in member_qs(request).order_by(
        "id"
    ).values_list("member_id", "name", "network__network_id"):
        names.setdefault(member_id, name)
        if member_id in network_ids and network_ids[member_id] != network_id:
            ambiguous.add(member_id)
        else:
            network_ids[member_id] = network_id

    qs = Mqtt.objects.filter(member_id__in=names.keys())
    # V174: absent, empty and whitespace-only all read as "no filter".
    needle = (request.GET.get("q") or "").strip()
    if needle:
        # `name` lives on Members, the other three columns on Mqtt; the
        # subquery keeps the name match inside the caller's own org scope.
        name_hits = member_qs(request).filter(name__icontains=needle).values(
            "member_id"
        )
        qs = qs.filter(
            Q(member_id__icontains=needle)
            | Q(hostname__icontains=needle)
            | Q(ipaddress__icontains=needle)
            | Q(member_id__in=name_hits)
        )
    # V149/V172: total counts the same filtered set the rows came from.
    total = qs.count()
    start = (page - 1) * page_size

    now = timezone.now()
    delay = settings.ONLINE_STATUS_DELAY
    data = [
        {
            "member_id": m.member_id,
            "name": names.get(m.member_id),
            # V183: the row's own network when unambiguous, so a click lands
            # on the right row even when the id exists on several networks.
            "network_id": (
                None if m.member_id in ambiguous else network_ids.get(m.member_id)
            ),
            "hostname": m.hostname,
            "ipaddress": m.ipaddress,
            "release_version": m.release_version,
            "uptime": m.get_uptime_string(),
            "updated_at": m.updated_at.isoformat() if m.updated_at else None,
            # V60: freshness of the DB snapshot, never member presence.
            "is_fresh": bool(
                m.updated_at and (now - m.updated_at).total_seconds() < delay
            ),
        }
        for m in qs.order_by("-updated_at", "-id")[start : start + page_size]
    ]
    return JsonResponse(
        {"rows": data, "total": total, "page": page, "page_size": page_size}
    )
