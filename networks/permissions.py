"""Single source of network write rules (SPEC V106).

`NetworksPermissionHelper` / `NetworkRulesPermissionHelper` /
`NetworkRoutesPermissionHelper` (Wagtail modeladmin) and the
`/api/app/networks/*` write views both call this module, so the SPA can never
become a second, laxer door into the same writes.

The admin is deliberately odd: a superuser is denied creating and editing a
tenant network, and denied the route writes, because it is a platform operator,
not a tenant. The SPA answers the same way (V107) - the operator grant it used
to carry is gone, so the two surfaces cannot disagree again.

Every `can_*` returns `(allowed, rule)`; `rule` is the machine-readable code
the 403 body carries (`{"error": ..., "rule": ...}`), `None` when allowed.
"""

from licenses.utils import is_license_valid

PERM_MISSING = "perm_missing"
LICENSE_INVALID = "license_invalid"
QUOTA_EXCEEDED = "quota_exceeded"
NO_ORGANIZATION = "no_organization"
NO_FEATURES = "no_features"
SUPERUSER_NO_ROUTE_WRITE = "superuser_no_route_write"
SUPERUSER_NO_NETWORK_WRITE = "superuser_no_network_write"
SUPERUSER_NETWORK_NOT_EMPTY = "superuser_network_not_empty"
ROUTE_WITHOUT_GATEWAY = "route_without_gateway"


def _org_missing(user):
    return getattr(user, "organization", None) is None


def _network_quota_ok(user):
    """SPEC V112: allowed while the org's count is strictly below the limit.

    That is the inverse of `members.permissions._quota_ok` on purpose; do not
    copy that comparison here.
    """
    from .models import Networks

    features = user.organization.features
    if features is None:
        return False
    return features.number_of_network > Networks.objects.filter(
        organization=user.organization
    ).count()


def can_add_network(user):
    if _org_missing(user):
        return False, NO_ORGANIZATION
    # V107: the operator org is `is_no_org`, so its license never validates and
    # its quota may read as exhausted; answer the role before either, or the
    # operator reads a rule about the license when the denial is about the role.
    if user.is_superuser:
        return False, SUPERUSER_NO_NETWORK_WRITE
    if not _network_quota_ok(user):
        return False, (
            NO_FEATURES if user.organization.features is None else QUOTA_EXCEEDED
        )
    if not user.has_perm("networks.add_networks"):
        return False, PERM_MISSING
    if not is_license_valid(user):
        return False, LICENSE_INVALID
    return True, None


def can_change_network(user, obj=None):
    if _org_missing(user):
        return False, NO_ORGANIZATION
    if user.is_superuser:
        return False, SUPERUSER_NO_NETWORK_WRITE
    if not user.has_perm("networks.change_networks"):
        return False, PERM_MISSING
    if not is_license_valid(user):
        return False, LICENSE_INVALID
    return True, None


def can_add_route(user):
    if user.is_superuser:
        return False, SUPERUSER_NO_ROUTE_WRITE
    if _org_missing(user):
        return False, NO_ORGANIZATION
    if not user.has_perm("networks.add_networkroutes"):
        return False, PERM_MISSING
    if not is_license_valid(user):
        return False, LICENSE_INVALID
    return True, None


def can_delete_route(user, obj=None):
    # V108: a gateway-less route is undeletable on every surface. The check is
    # about the row, so it comes before the role.
    if obj is not None and obj.gateway is None:
        return False, ROUTE_WITHOUT_GATEWAY
    if user.is_superuser:
        return False, SUPERUSER_NO_ROUTE_WRITE
    if _org_missing(user):
        return False, NO_ORGANIZATION
    if not user.has_perm("networks.delete_networkroutes"):
        return False, PERM_MISSING
    if not is_license_valid(user):
        return False, LICENSE_INVALID
    return True, None


def can_edit_rules(user):
    if _org_missing(user):
        return False, NO_ORGANIZATION
    if user.is_superuser:
        return False, SUPERUSER_NO_NETWORK_WRITE
    if not user.has_perm("networks.change_networkrules"):
        return False, PERM_MISSING
    if not is_license_valid(user):
        return False, LICENSE_INVALID
    return True, None

def can_delete_network(user, obj=None):
    """SPEC V116: the only network delete rule; the admin's `networks.delete_networks` + license, minus the operator (V107).
    V177: SPA-only carve-out - a superuser may delete a network with no members."""
    if _org_missing(user):
        return False, NO_ORGANIZATION
    if user.is_superuser:
        if obj is None:
            return True, None
        from members.models import Members

        if Members.objects.filter(network=obj).exists():
            return False, SUPERUSER_NETWORK_NOT_EMPTY
        return True, None
    if not user.has_perm("networks.delete_networks"):
        return False, PERM_MISSING
    if not is_license_valid(user):
        return False, LICENSE_INVALID
    return True, None
