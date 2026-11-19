"""Templated rule-set generation (SPEC V62, V65, V66, V68).

Pure functions: no DB access, no subprocess. `generate_rules` renders a
`template_config` into ZeroTier rule-definition text and counts the compiled
entries in the same pass, so the budget check of V68 can never drift from what
the generator actually emitted.
"""

from django.core.exceptions import ValidationError

# Layer 2 families the picker offers, with the ethertype the compiler expects.
L2_ETHERTYPES = {"ipv4": 0x0800, "arp": 0x0806, "ipv6": 0x86DD}

# Named rows are fixed port constants, never user input (V62).
PROTOCOL_PORTS = {
    "http": [("tcp", 80)],
    "https": [("tcp", 443)],
    "ssh": [("tcp", 22)],
    "dns": [("udp", 53), ("tcp", 53)],
}

# ZeroTier caps a network's base rule set at 1024 entries (docs, Rules Engine).
MAX_RULE_ENTRIES = 1024

# `DEFAULT_RULE_DEFINITION` compiles to two `not ethertype` matches, a drop and
# an accept — the 0x86dd line is commented out at networks/models.py:415.
DEFAULT_RULE_ENTRIES = 4

CONFIG_KEYS = {"enabled", "layer2", "protocols", "ports", "excluded_members"}

MEMBER_ID_HEX = 10


class TemplateConfigError(ValidationError):
    """A `template_config` the generator refuses (V65)."""


def validate_template_config(config, network_member_ids):
    """Reject anything the generator would silently drop (V65).

    `network_member_ids` is the set of `member_id`s on *this* network; an
    excluded device from another network would exempt nobody, so it is an error
    rather than a no-op.
    """
    if not isinstance(config, dict):
        raise TemplateConfigError({"template_config": ["Must be an object."]})

    unknown = set(config) - CONFIG_KEYS
    if unknown:
        raise TemplateConfigError(
            {"template_config": [f"Unknown key(s): {', '.join(sorted(unknown))}."]}
        )

    if not isinstance(config.get("enabled", False), bool):
        raise TemplateConfigError({"template_config": ["enabled must be a boolean."]})

    layer2 = config.get("layer2", [])
    if not isinstance(layer2, list):
        raise TemplateConfigError({"template_config": ["layer2 must be a list."]})
    for family in layer2:
        if family not in L2_ETHERTYPES:
            raise TemplateConfigError(
                {"template_config": [f"layer2: unknown protocol {family!r}."]}
            )

    protocols = config.get("protocols", [])
    if not isinstance(protocols, list):
        raise TemplateConfigError({"template_config": ["protocols must be a list."]})
    for name in protocols:
        if name not in PROTOCOL_PORTS and name != "ping":
            raise TemplateConfigError(
                {"template_config": [f"protocols: unknown protocol {name!r}."]}
            )

    ports = config.get("ports", [])
    if not isinstance(ports, list):
        raise TemplateConfigError({"template_config": ["ports must be a list."]})
    for row in ports:
        if not isinstance(row, dict) or row.get("protocol") not in ("tcp", "udp"):
            raise TemplateConfigError(
                {"template_config": ["ports: each row needs protocol tcp or udp."]}
            )
        port = row.get("port")
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise TemplateConfigError(
                {"template_config": ["ports: port must be an integer 1-65535."]}
            )

    excluded = config.get("excluded_members", [])
    if not isinstance(excluded, list):
        raise TemplateConfigError(
            {"template_config": ["excluded_members must be a list."]}
        )
    for member_id in excluded:
        if (
            not isinstance(member_id, str)
            or len(member_id) != MEMBER_ID_HEX
            or any(c not in "0123456789abcdef" for c in member_id)
        ):
            # The compiler rejects a non-hex address outright ("Invalid
            # ZeroTier address"), so refuse it while it still has a field name.
            raise TemplateConfigError(
                {
                    "template_config": [
                        f"excluded_members: {member_id!r} is not a 10-character "
                        "hexadecimal ZeroTier address."
                    ]
                }
            )
        if member_id not in network_member_ids:
            raise TemplateConfigError(
                {
                    "template_config": [
                        f"excluded_members: {member_id!r} is not a member of this network."
                    ]
                }
            )


def _accept_port(protocol, port, direction):
    return (
        f"accept\n\tipprotocol {protocol}\n\t{direction} {port}\n;\n",
        3,  # protocol match + port match + ACTION_ACCEPT
    )


def generate_rules(config):
    """Render `template_config` into (rule definition, compiled entry count)."""
    if not config.get("enabled", False):
        # Imported here: networks/models.py imports this module, and its
        # DEFAULT_RULE_DEFINITION sits above the NetworkRules class.
        from networks.models import DEFAULT_RULE_DEFINITION

        return DEFAULT_RULE_DEFINITION, DEFAULT_RULE_ENTRIES

    layer2 = config.get("layer2") or []
    protocols = config.get("protocols") or []
    ports = config.get("ports") or []
    excluded = config.get("excluded_members") or []

    if not layer2 and not protocols and not ports:
        # Enabled with nothing selected blocks the network (V66); gated behind a
        # deliberate tick so a plain mode switch never does this.
        return "drop;", 1

    chunks = []
    entries = 0

    # Excluded devices go first: ACTION_DROP terminates evaluation, so an
    # accept emitted after the layer 2 drop would never fire (V62, docs).
    for member_id in excluded:
        for direction in ("ztsrc", "ztdest"):
            chunks.append(f"accept\n\t{direction} {member_id}\n;\n")
            entries += 2  # address match + ACTION_ACCEPT

    # The layer 2 block drops only the families *not* selected, so a device
    # exempted above still passes and nothing else is silently blocked (V66).
    unselected = [f for f in L2_ETHERTYPES if f not in layer2]
    if unselected and len(unselected) < len(L2_ETHERTYPES):
        block = "drop\n" + "".join(
            f"\tnot ethertype 0x{L2_ETHERTYPES[f]:04x}\n" for f in unselected
        )
        chunks.append(block + ";\n")
        entries += 1 + len(unselected)

    if "ping" in protocols:
        # `icmp` is a reserved word in the compiler, so the protocol number and
        # the v6 keyword are emitted directly (V62).
        chunks.append("accept\n\tipprotocol 1\n;\n")
        chunks.append("accept\n\tipprotocol icmp6\n;\n")
        entries += 4

    rows = []
    for name in protocols:
        rows.extend(PROTOCOL_PORTS.get(name, []))
    rows.extend((row["protocol"], row["port"]) for row in ports)

    for protocol, port in rows:
        # The engine is stateless, so both directions need their own accept.
        for direction in ("dport", "sport"):
            chunk, cost = _accept_port(protocol, port, direction)
            chunks.append(chunk)
            entries += cost

    chunks.append("accept;\n")
    entries += 1

    return "".join(chunks), entries


def generate_rules_definition(config):
    return generate_rules(config)[0]
