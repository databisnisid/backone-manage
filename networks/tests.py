from django.core.exceptions import ValidationError
from django.test import TestCase

from networks.rules_template import (
    DEFAULT_RULE_ENTRIES,
    MAX_RULE_ENTRIES,
    generate_rules,
    validate_template_config,
)

MEMBER = "0f1aacfd68"
OTHER_MEMBER = "aabbccddee"


def config(**overrides):
    base = {
        "enabled": True,
        "layer2": ["ipv4", "arp", "ipv6"],
        "protocols": [],
        "ports": [],
        "excluded_members": [],
    }
    base.update(overrides)
    return base


class GenerateRulesTests(TestCase):
    """SPEC V62, V66, V68: generation is deterministic and bounded."""

    def test_disabled_returns_the_stored_default(self):
        from networks.models import DEFAULT_RULE_DEFINITION

        text, entries = generate_rules(config(enabled=False))
        self.assertEqual(text, DEFAULT_RULE_DEFINITION)
        self.assertEqual(entries, DEFAULT_RULE_ENTRIES)

    def test_enabled_with_nothing_selected_drops_all(self):
        text, entries = generate_rules(config(layer2=[]))
        self.assertEqual(text, "drop;")
        self.assertEqual(entries, 1)

    def test_all_three_families_selected_emits_no_layer2_block(self):
        text, _ = generate_rules(config(protocols=["http"]))
        self.assertNotIn("ethertype", text)

    def test_layer2_block_drops_only_the_unselected_families(self):
        text, _ = generate_rules(config(layer2=["ipv4", "arp"]))
        self.assertIn("not ethertype 0x86dd", text)
        self.assertNotIn("not ethertype 0x0800", text)
        self.assertNotIn("not ethertype 0x0806", text)

    def test_every_port_row_emits_both_directions(self):
        # The engine is stateless: a dport-only rule silently breaks replies.
        text, entries = generate_rules(config(layer2=[], protocols=["http"]))
        self.assertIn("\tdport 80\n", text)
        self.assertIn("\tsport 80\n", text)
        self.assertEqual(entries, 2 * 3 + 1)  # two 3-entry accepts + terminal

    def test_ping_uses_protocol_numbers_not_the_reserved_word(self):
        # `ipprotocol icmp` is rejected by the compiler; `icmp` is reserved.
        text, _ = generate_rules(config(layer2=[], protocols=["ping"]))
        self.assertIn("ipprotocol 1\n", text)
        self.assertIn("ipprotocol icmp6\n", text)
        self.assertNotIn("ipprotocol icmp\n", text)

    def test_excluded_devices_precede_the_layer2_drop(self):
        # ACTION_DROP terminates evaluation, so a later accept never fires.
        text, _ = generate_rules(config(layer2=["ipv4"], excluded_members=[MEMBER]))
        self.assertLess(text.index("ztsrc"), text.index("not ethertype"))
        self.assertLess(text.index("ztdest"), text.index("not ethertype"))

    def test_dns_opens_both_transports(self):
        text, _ = generate_rules(config(layer2=[], protocols=["dns"]))
        self.assertIn("\tipprotocol udp\n\tdport 53", text)
        self.assertIn("\tipprotocol tcp\n\tdport 53", text)

    def test_entry_count_matches_the_compiler(self):
        """V68: the budget is counted, not estimated."""
        text, entries = generate_rules(
            config(protocols=["ping", "http", "https", "ssh", "dns"], excluded_members=[MEMBER])
        )
        compiled = _compile(text)
        self.assertEqual(entries, len(compiled["config"]["rules"]))

    def test_entry_count_stays_under_the_controller_limit(self):
        _, entries = generate_rules(
            config(layer2=["ipv4"], protocols=["ping", "dns"], excluded_members=[MEMBER])
        )
        self.assertLess(entries, MAX_RULE_ENTRIES)


class ValidateTemplateConfigTests(TestCase):
    """SPEC V65: nothing the generator would silently drop reaches generation."""

    def assertRejected(self, cfg, fragment, member_ids=(MEMBER,)):
        with self.assertRaises(ValidationError) as ctx:
            validate_template_config(cfg, set(member_ids))
        self.assertIn(fragment, str(ctx.exception))

    def test_accepts_a_complete_config(self):
        validate_template_config(
            config(protocols=["ping"], ports=[{"protocol": "udp", "port": 25565}],
                   excluded_members=[MEMBER]),
            {MEMBER},
        )

    def test_rejects_unknown_key(self):
        self.assertRejected(config(nonsense=1), "Unknown key")

    def test_rejects_unknown_layer2_family(self):
        self.assertRejected(config(layer2=["ipv5"]), "unknown protocol")

    def test_rejects_unknown_named_protocol(self):
        self.assertRejected(config(protocols=["telnet"]), "unknown protocol")

    def test_rejects_port_out_of_range(self):
        self.assertRejected(config(ports=[{"protocol": "tcp", "port": 70000}]), "1-65535")

    def test_rejects_non_hex_member_id(self):
        # Prod row 734 is member_id='xxxxxxxxxx' — length 10, not hex.
        self.assertRejected(
            config(excluded_members=["xxxxxxxxxx"]), "not a 10-character", {MEMBER, "xxxxxxxxxx"}
        )

    def test_rejects_member_from_another_network(self):
        self.assertRejected(config(excluded_members=[OTHER_MEMBER]), "not a member of this network")

    def test_rejects_non_dict(self):
        with self.assertRaises(ValidationError):
            validate_template_config([], set())


def _compile(text):
    import json
    import os
    import subprocess
    import tempfile

    from django.conf import settings

    fd, path = tempfile.mkstemp(suffix=".ztrules")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        out = subprocess.run(
            [settings.NODEJS, settings.CLIJS, path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            shell=False,
        ).stdout.decode("utf-8")
    finally:
        os.unlink(path)
    return json.loads(out)
