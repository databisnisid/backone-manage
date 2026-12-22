from django.db import models

# from wagtail.admin.panels import FieldRowPanel
from accounts.models import User, Organizations
from controllers.models import Controllers
from crum import get_current_user
from config.utils import to_json, to_dictionary
from django.utils.translation import gettext as _
from django.utils.html import format_html
from controllers.backend import Zerotier
from networks.rules_template import (
    MAX_RULE_ENTRIES,
    generate_rules,
    validate_template_config,
)
from django.core.exceptions import ObjectDoesNotExist
from ipaddress import ip_address, ip_network
from django.core.exceptions import ValidationError
from django.conf import settings
import json
import os
import subprocess
import re
import tempfile

# from config import settings

""" Sample of Validator"""
"""
def validate_even(value):
    if value % 2 != 0:
        raise ValidationError(
            _('%(value)s is not an even number'),
            params={'value': value},
        )
even_field = models.IntegerField(validators=[validate_even])
"""


class Networks(models.Model):
    """
    "ipAssignmentPools": [
    {
        "ipRangeEnd": "192.168.64.200",
        "ipRangeStart": "192.168.64.10"
    }
    ],
    "v4AssignMode": {
        "zt": true
    },
    """

    name = models.CharField(_("Name"), max_length=50)
    description = models.TextField(_("Description"), blank=True)
    network_id = models.CharField(_("Network ID"), max_length=50, unique=True)

    user = models.ForeignKey(
        User, on_delete=models.SET_NULL, verbose_name=_("Owner"), null=True
    )

    organization = models.ForeignKey(
        Organizations,
        on_delete=models.SET_NULL,
        verbose_name=_("Organization"),
        null=True,
    )

    controller = models.ForeignKey(
        Controllers,
        on_delete=models.CASCADE,
    )

    # NOTE: This will be improvement in the future, to support many ip assigment in Network
    ip_address_networks = models.CharField(
        _("IP Networks"),
        max_length=100,
        blank=True,
        null=True,
        help_text="Example: 192.168.0.0/24, 10.0.0.0/24",
    )
    dns_domain = models.CharField(
        _("DNS Domain"),
        max_length=127,
        blank=True,
        help_text=_("Search domain pushed to members, e.g. corp.example.com"),
    )
    dns_servers = models.CharField(
        _("DNS Servers"),
        max_length=200,
        blank=True,
        help_text=_("Comma separated, max 4, IPv4 or IPv6"),
    )
    is_public = models.BooleanField(
        _("Public network"),
        default=False,
        help_text=_("Anyone holding the network ID can join"),
    )

    """
    This auto assign is can be done later.
    """
    """
    is_auto_assign = models.BooleanField(_('Auto Assign IP'), default=False)
    ip_pools = models.CharField(_('IP Pools'), blank=True, null=True,
                                help_text=_('Example: 192.168.0.10-192.168.0.200'))
    """
    configuration = models.TextField(_("Configuration"), blank=True)
    route = models.TextField(_("Route"), blank=True)

    created_at = models.DateTimeField(auto_now=False, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, auto_now_add=False)

    class Meta:
        db_table = "networks"
        verbose_name = "network"
        verbose_name_plural = "networks"

    def __str__(self):
        return "%s" % self.name

    def delete(self, using=None, keep_parents=False, sync_controller=True):
        # V116/V121: the SPA delete view performs the controller call itself (it
        # must read the status and refuse before touching the row), so it passes
        # `sync_controller=False`. The Wagtail admin keeps the default.
        if sync_controller:
            # V178: read the controller's status before touching the row.
            zt = Zerotier(self.controller.uri, self.controller.token)
            status, _payload = zt.delete_network_ex(self.network_id)
            if status is None:
                raise ValidationError(_("ZeroTier: controller unreachable"))
            if status >= 400 and status != 404:
                raise ValidationError(_("ZeroTier: controller refused delete"))

        try:
            return super(Networks, self).delete(using=using, keep_parents=keep_parents)
        except models.RestrictedError as e:
            raise ValidationError(_(str(e)))

    def save(self):
        """
        try:
            self.user
            if self.user is None:
                #self.user = get_user()
                self.user = get_current_user()
        except ObjectDoesNotExist:
            self.user = get_user()
        """

        if self.user is None:
            self.user = get_current_user()

        print("Network Model", self.user)

        # if self.organization is None:
        self.organization = self.user.organization

        try:
            self.controller
            if self.controller is None:
                self.controller = self.user.organization.controller
        except ObjectDoesNotExist:
            self.controller = self.user.organization.controller

        zt = Zerotier(self.controller.uri, self.controller.token)
        result = zt.list_networks()

        if self.network_id is not None and self.network_id not in result:
            result = zt.add_network()
            # print(result)
            # print(self.network_id)
        else:
            result = zt.get_network_info(self.network_id)
            # print(result)
            # print(self.network_id)

        if "nwid" in result:
            self.network_id = result["nwid"]
            if not self.name:
                if not result["name"]:
                    self.name = self.network_id + " Network"
                else:
                    self.name = result["name"]

            result["name"] = self.name
            # V180: the column is the only source; the POST carries it on every
            # write so create, edit and the rules post_save re-entry agree.
            data = {"name": self.name, "private": not self.is_public}

            # Working on IP Network array
            if self.ip_address_networks is not None:
                self.ip_address_networks = self.ip_address_networks.replace(" ", "")
                ip_network_lists = self.ip_address_networks.split(",")
                # if len(ip_network_lists) >= 0:
                try:
                    for ip_network_list in ip_network_lists:
                        ip_network(ip_network_list)
                    is_ip_networks = True
                except ValueError:
                    is_ip_networks = False

                if is_ip_networks:
                    if "routes" in result:
                        routes = result["routes"]

                        """ Delete all default route"""
                        j = 0
                        for i in range(len(routes)):
                            if routes[i - j]["via"] is None:
                                routes.pop(i - j)
                                j += 1

                        for i in range(len(ip_network_lists)):
                            route = {"target": ip_network_lists[i], "via": ""}
                            routes.insert(i, route)

                        data["routes"] = routes
            else:
                # If no route
                routes = result["routes"]
                j = 0
                for i in range(len(routes)):
                    if routes[i - j]["via"] is None:
                        routes.pop(i - j)
                        j += 1
                data["routes"] = routes

            # DNS: the controller merges the POST body over the stored config,
            # so an omitted key keeps the old resolver. Send it when set, and
            # send the explicit empty object only when the row had DNS before —
            # a blank new row (import, re-entrant save from a post_save signal)
            # must never wipe a resolver the controller already carries.
            servers = self.dns_servers_list()
            if self.dns_domain or servers:
                data["dns"] = {"domain": self.dns_domain or "", "servers": servers}
            elif self.pk:
                previous = (
                    Networks.objects.filter(pk=self.pk)
                    .values_list("dns_domain", "dns_servers")
                    .first()
                )
                if previous and (previous[0] or previous[1]):
                    data["dns"] = {"domain": "", "servers": []}

            print("Network", self.network_id, data)
            result = zt.set_network(self.network_id, data)
            self.configuration = result
            self.route = result["routes"]

        return super(Networks, self).save()

    def clean(self):
        # if self.user is None:
        #    self.user = get_current_user()
        if self.ip_address_networks is not None:
            self.ip_address_networks = self.ip_address_networks.replace(" ", "")

            ip_network_lists = self.ip_address_networks.split(",")

            try:
                for ip_network_list in ip_network_lists:
                    ip_network(ip_network_list)
            except ValueError:
                raise ValidationError(
                    {"ip_address_networks": _("IP Format is not correct!")}
                )

        servers = self.dns_servers_list()
        if len(servers) > 4:
            raise ValidationError(
                {"dns_servers": _("At most 4 DNS servers are supported.")}
            )
        if len(self.dns_domain or "") > 127:
            raise ValidationError(
                {"dns_domain": _("DNS domain must be 127 characters or less.")}
            )
        for server in servers:
            try:
                ip_address(server)
            except ValueError:
                raise ValidationError(
                    {"dns_servers": _("%(server)s is not a valid IP address.") % {"server": server}}
                )

        if self.id:
            ctl_id = self.network_id[:10]
            ctl_config = to_dictionary(self.user.organization.controller.configuration)
            if ctl_id != ctl_config["address"]:
                raise ValidationError(
                    _("Controller Miss Match! Network should be in same controllers")
                )

    def dns_servers_list(self):
        """Configured resolvers, trimmed and without blanks."""
        return [s.strip() for s in (self.dns_servers or "").split(",") if s.strip()]

    def ip_allocation(self):
        text = ""
        if self.ip_address_networks is not None:
            ip_network_lists = self.ip_address_networks.split(",")
            text = format_html("<br />".join([str(p) for p in ip_network_lists]))
        return text

    ip_allocation.short_description = "IP Allocations"

    def qr_network_id(self):
        text = format_html(
            '<a href="../qr_code/'
            + self.network_id
            + '/" target="_blank"><img src="../../static/networks/qr.png"></a>'
        )
        return text

    qr_network_id.short_description = "QR Code"


class NetworkRoutes(models.Model):
    def limit_choices_to_current_user():
        """
        limit the choice of foreignkey to current user
        :return:
        """
        user = get_current_user()
        print("Network User", user)
        if not user.is_superuser:
            if user.organization.is_no_org:
                return {"user": user}
            else:
                return {"organization": user.organization}
        else:
            return {}

    ip_network = models.CharField(
        _("IP Network"), max_length=50, help_text=_("Example: 192.168.0.0/24")
    )
    gateway = models.GenericIPAddressField(_("Gateway"), null=True)
    network = models.ForeignKey(
        Networks,
        on_delete=models.CASCADE,
        limit_choices_to=limit_choices_to_current_user,
        verbose_name=_("Network"),
    )
    user = models.ForeignKey(
        User, on_delete=models.SET_NULL, verbose_name=_("Owner"), null=True
    )

    organization = models.ForeignKey(
        Organizations,
        on_delete=models.SET_NULL,
        verbose_name=_("Organization"),
        null=True,
    )

    created_at = models.DateTimeField(auto_now=False, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, auto_now_add=False)

    class Meta:
        db_table = "network_routes"
        verbose_name = "network route"
        verbose_name_plural = "network routes"

    def __str__(self):
        return "%s" % self.ip_network

    def save(self):
        self.user = self.network.user
        self.organization = self.network.organization

        if self.ip_network:
            self.ip_network = self.ip_network.replace(" ", "")
        if self.gateway:
            self.gateway = self.gateway.replace(" ", "")

        zt = Zerotier(self.network.controller.uri, self.network.controller.token)
        result = zt.get_network_info(self.network.network_id)
        routes = result["routes"]

        is_already_there = False
        for i in range(len(routes)):
            if routes[i]["target"] == self.ip_network:
                is_already_there = True
                break

        if not is_already_there:
            route_add = {"target": self.ip_network, "via": self.gateway}
            routes.append(route_add)
            routes_new = {"routes": routes}
            print(routes_new)
            zt.set_network(self.network.network_id, routes_new)

            if self.gateway is not None:
                network = Networks.objects.get(id=self.network.id)
                network.save()

        return super(NetworkRoutes, self).save()

    def delete(self, using=None, keep_parents=False):
        zt = Zerotier(self.network.controller.uri, self.network.controller.token)
        result = zt.get_network_info(self.network.network_id)
        try:
            routes = result["routes"]

            j = 0
            for i in range(len(routes)):
                if (
                    routes[i - j]["via"] == self.gateway
                    and routes[i - j]["target"] == self.ip_network
                ):
                    routes.pop(i - j)
                    j += 1

            routes_new = {"routes": routes}
            zt.set_network(self.network.network_id, routes_new)
            network = Networks.objects.get(id=self.network.id)
            network.save()

            return super(NetworkRoutes, self).delete()

        except KeyError:
            # pass
            return super(NetworkRoutes, self).delete()
            """
            raise ValidationError(
                _(
                    "Route not found in Controller (ERR-3001)! Please contact your administrator!"
                )
            )
            """

    def clean(self):
        if self.ip_network is not None:
            try:
                ip_network(self.ip_network)
                try:
                    NetworkRoutes.objects.exclude(id=self.id).get(
                        ip_network=self.ip_network, network=self.network
                    )
                    raise ValidationError(
                        {"ip_network": _("IP Network is already used!")}
                    )
                except ObjectDoesNotExist:
                    pass

                num_routes = NetworkRoutes.objects.filter(network=self.network).count()
                if num_routes == 128:
                    raise ValidationError(_("Maximum routes is reached!"))

            except ValueError:
                raise ValidationError(_("Wrong IP Format!"))

    def get_member(self):
        member = None
        if self.gateway:
            import members

            try:
                member = members.models.Members.objects.get(
                    ipaddress=self.gateway, network=self.network
                )
            except ObjectDoesNotExist:
                member = None
        # gateway_html = self.gateway
        if member:
            # gateway_html = format_html("{}<br /><a href='members/members/?q={}'>{}</a>", self.gateway, member.member_id, member)
            gateway_html = format_html(
                "{}<br /><a href='/members/members/?q={}'>{}</a>",
                self.gateway,
                member.ipaddress,
                member,
            )
        else:
            gateway_html = format_html("{}", self.gateway)

        return gateway_html

    get_member.short_description = "Gateway"


DEFAULT_RULE_DEFINITION = """
# This is a default rule set that allows IPv4 and IPv6 traffic.
# You can edit as needed. If your rule set gets large we recommend
# cutting and pasting it somewhere to keep a backup.

# Drop all Ethernet frame types that are not IPv4 or IPv6
drop
	not ethertype 0x0800 # IPv4
	not ethertype 0x0806 # IPv4 ARP
	#not ethertype 0x86dd # IPv6
;

# Capability: outgoing SSH
#cap ssh
#	id 1000
#	accept
#		ipprotocol tcp
#		dport 22
#	;
#;

# A tag indicating which department people belong to
#tag department
#	id 1000
#	enum 100 sales
#	enum 200 marketing
#	enum 300 accounting
#	enum 400 engineering
#;

# Accept all traffic between members of the same department
#accept
#	tdiff department 0
#;

# You can insert other drop, tee, etc. rules here. This rule
# set ends with a blanket accept, making it permissive by
# default.

accept;
"""

DEFAULT_RULE = """
[
   {
    "type": "MATCH_ETHERTYPE",
    "not": true,
    "or": false,
    "etherType": 2048
   },
   {
    "type": "MATCH_ETHERTYPE",
    "not": true,
    "or": false,
    "etherType": 2054
   },
   {
    "type": "MATCH_ETHERTYPE",
    "not": true,
    "or": false,
    "etherType": 34525
   },
   {
    "type": "ACTION_DROP"
   },
   {
    "type": "ACTION_ACCEPT"
   }
]
"""


_COMPILER_ERROR = re.compile(r"line (\d+) column (\d+): (.*)")


def run_rule_compiler(text):
    """Compile a rule definition through the Node CLI (SPEC V63, V67).

    Returns `{"ok", "compiled", "error", "line", "column", "count"}`. Every call
    gets its own temp file — the old fixed `/tmp/net-rule-<network_id>.rules`
    let two admins validating the same network read each other's script.
    """
    fd, path = tempfile.mkstemp(suffix=".ztrules")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        output = subprocess.run(
            [settings.NODEJS, settings.CLIJS, path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            shell=False,
        ).stdout.decode("utf-8")
    finally:
        os.unlink(path)

    if "ERROR" in output:
        # `ERROR parsing <file> line N column M: <msg>` — keep the position.
        match = _COMPILER_ERROR.search(output)
        if match:
            return {
                "ok": False,
                "error": match.group(3).strip(),
                "line": int(match.group(1)),
                "column": int(match.group(2)),
            }
        return {"ok": False, "error": output.strip(), "line": None, "column": None}

    try:
        compiled = json.loads(output)
        count = len(compiled["config"]["rules"])
    except (ValueError, KeyError, TypeError):
        return {"ok": False, "error": output.strip(), "line": None, "column": None}
    return {"ok": True, "compiled": compiled, "count": count, "error": None,
            "line": None, "column": None}


class NetworkRules(models.Model):
    def limit_choices_to_current_user():
        """
        limit the choice of foreignkey to current user
        :return:
        """
        user = get_current_user()
        print("Network User", user)
        if not user.is_superuser:
            if user.organization.is_no_org:
                return {"user": user}
            else:
                return {"organization": user.organization}
        else:
            return {}

    name = models.CharField(_("Name"), max_length=50)
    network = models.OneToOneField(
        Networks,
        on_delete=models.CASCADE,
        limit_choices_to=limit_choices_to_current_user,
        verbose_name=_("Network"),
    )
    rules_definition = models.TextField(
        _("Network Rule Definition"), blank=True, default=DEFAULT_RULE_DEFINITION
    )
    rules = models.TextField(_("Network Rules"), blank=True, default=DEFAULT_RULE)

    is_block_rule = models.BooleanField(_("Block Traffic"), default=False)

    # SPEC V62: exactly one authority per mode. In "templated" the definition
    # below is regenerated from `template_config` on every save; switching to
    # "custom" leaves the config untouched, so a round trip loses nothing.
    mode = models.CharField(
        _("Mode"),
        max_length=16,
        choices=[("templated", "Templated"), ("custom", "Custom")],
        default="custom",
    )
    template_config = models.JSONField(_("Template Configuration"), default=dict, blank=True)

    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_("Owner"))

    organization = models.ForeignKey(
        Organizations,
        on_delete=models.SET_NULL,
        verbose_name=_("Organization"),
        null=True,
    )

    created_at = models.DateTimeField(auto_now=False, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, auto_now_add=False)

    class Meta:
        db_table = "network_rules"
        verbose_name = "network rule"
        verbose_name_plural = "network rules"

    def __str__(self):
        return "%s" % self.network

    def _apply_template(self):
        """SPEC V62/V65: in templated mode the config is the only authority.

        Runs before both `clean()` and `save()` so `full_clean()` validates the
        text that will actually be stored, never whatever the client posted.
        """
        if self.mode != "templated":
            return
        # Imported here: members.models imports this module at top level.
        from members.models import Members

        member_ids = set(
            Members.objects.filter(network=self.network).values_list("member_id", flat=True)
        )
        validate_template_config(self.template_config or {}, member_ids)
        self.rules_definition, entries = generate_rules(self.template_config or {})
        if entries > MAX_RULE_ENTRIES:
            raise ValidationError(
                {
                    "rules_definition": _(
                        "Generated rule set is too large: %(n)d of %(max)d entries."
                    )
                    % {"n": entries, "max": MAX_RULE_ENTRIES}
                }
            )

    def clean(self):
        self._apply_template()
        text = "drop;" if self.is_block_rule else self.rules_definition
        # SPEC V67: one compiler path, one temp file per call, always removed.
        result = run_rule_compiler(text)
        if not result["ok"]:
            raise ValidationError({"rules_definition": _("Syntax Error: " + result["error"])})

    def save(self):
        self.user = self.network.user
        self.organization = self.network.organization

        if self.rules_definition is not None:
            self._apply_template()
            text = "drop;" if self.is_block_rule else self.rules_definition

            result = run_rule_compiler(text)
            if not result["ok"]:
                raise ValidationError({"rules_definition": _("Syntax Error: " + result["error"])})

            self.rules = json.dumps(result["compiled"])
            zt = Zerotier(self.network.controller.uri, self.network.controller.token)
            zt.set_network(self.network.network_id, result["compiled"]["config"])
        return super(NetworkRules, self).save()
