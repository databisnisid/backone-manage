from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from accounts.models import Features, Organizations
from controllers.models import Controllers
from networks.models import Networks
from networks.rules_template import (
    DEFAULT_RULE_ENTRIES,
    MAX_RULE_ENTRIES,
    generate_rules,
    validate_template_config,
)

MEMBER = "0f1aacfd68"
OTHER_MEMBER = "aabbccddee"

FAKE_NETWORK = {
    "nwid": "nwid_1",
    "name": "net",
    "routes": [{"target": "10.0.0.0/24", "via": None}],
}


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


class NetworksDNSTests(TestCase):
    """T28/T30: DNS fields validate hard and reach the controller only when set."""

    @classmethod
    def setUpTestData(cls):
        features = Features.objects.create(name="Default", number_of_member=100)
        with mock.patch.object(Controllers, "save", autospec=True):
            org = Organizations(name="Org", features=features)
            org.save()
        with mock.patch(
            "controllers.backend.Zerotier.status", return_value={"address": "a"}
        ):
            cls.controller = Controllers(name="ctl", uri="http://c:9993", token="t")
            cls.controller.save()
        cls.org = org
        cls.user = get_user_model().objects.create_user(
            username="owner", email="o@t.co", password="x", organization=org
        )

    def make_net(self, net=None, controller_config=None, **kwargs):
        info = dict(FAKE_NETWORK, **(controller_config or {}))
        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.list_networks.return_value = ["nwid_1"]
            zt.get_network_info.return_value = info
            zt.set_network.return_value = info
            if net is None:
                net = Networks(
                    name="net",
                    controller=self.controller,
                    organization=self.org,
                    user=self.user,
                    network_id="nwid_1",
                    **kwargs,
                )
            net.save()
            return net, zt.set_network.call_args

    def assert_invalid(self, field, **kwargs):
        net = Networks(controller=self.controller, organization=self.org, **kwargs)
        with self.assertRaises(ValidationError) as ctx:
            net.clean()
        self.assertIn(field, ctx.exception.message_dict)

    def test_rejects_more_than_four_servers(self):
        self.assert_invalid(
            "dns_servers", dns_servers="1.1.1.1,8.8.8.8,9.9.9.9,8.8.4.4,1.0.0.1"
        )

    def test_rejects_port_suffix(self):
        self.assert_invalid("dns_servers", dns_servers="1.1.1.1:53")

    def test_rejects_out_of_range_ip(self):
        self.assert_invalid("dns_servers", dns_servers="999.1.1.1")

    def test_rejects_domain_over_127(self):
        self.assert_invalid("dns_domain", dns_domain="a" * 128)

    def test_accepts_four_servers_and_127_char_domain(self):
        net = Networks(
            controller=self.controller,
            organization=self.org,
            dns_domain="a" * 127,
            dns_servers="1.1.1.1, 8.8.8.8 ,2606:4700:4700::1111,9.9.9.9",
        )
        net.clean()
        self.assertEqual(len(net.dns_servers_list()), 4)

    def test_save_pushes_dns_when_set(self):
        _, call = self.make_net(
            dns_domain="corp.example.com", dns_servers="1.1.1.1, 8.8.8.8"
        )
        self.assertEqual(
            call.args[1]["dns"],
            {"domain": "corp.example.com", "servers": ["1.1.1.1", "8.8.8.8"]},
        )

    def test_save_clears_existing_dns(self):
        # Form flow: the row still holds DNS in the DB while the instance is blank.
        net, _ = self.make_net(dns_domain="old.example.com", dns_servers="9.9.9.9")
        net.dns_domain = ""
        net.dns_servers = ""
        _, call = self.make_net(
            net=net,
            controller_config={
                "dns": {"domain": "old.example.com", "servers": ["9.9.9.9"]}
            },
        )
        self.assertEqual(call.args[1]["dns"], {"domain": "", "servers": []})

    def test_save_omits_dns_for_blank_row(self):
        # A new/blank row must never wipe a resolver the controller already has.
        _, call = self.make_net(
            controller_config={
                "dns": {"domain": "existing.example.com", "servers": ["9.9.9.9"]}
            }
        )
        self.assertNotIn("dns", call.args[1])


class NetworksEditFormTests(TestCase):
    """V96: `ip_address_networks` is settable on create, read-only on edit."""

    def form_fields(self, **kwargs):
        from types import SimpleNamespace

        from networks.models import Networks
        from networks.wagtail_hooks import NetworksAdmin

        user = SimpleNamespace(
            is_superuser=False, organization=SimpleNamespace(is_no_org=True)
        )
        admin = NetworksAdmin()
        with mock.patch("networks.wagtail_hooks.get_current_user", return_value=user):
            handler = admin.get_edit_handler(**kwargs)
        return handler.bind_to_model(Networks).get_form_class().base_fields

    def test_edit_form_excludes_ip_networks(self):
        fields = self.form_fields(read_only_ip=True)
        self.assertNotIn("ip_address_networks", fields)
        self.assertIn("dns_servers", fields)

    def test_create_form_keeps_ip_networks(self):
        self.assertIn("ip_address_networks", self.form_fields())

class NetworksPublicTests(TestCase):
    """V180/V181: access control is a stored column seeded from the controller."""

    @classmethod
    def setUpTestData(cls):
        features = Features.objects.create(name="Default", number_of_member=100)
        with mock.patch.object(Controllers, "save", autospec=True):
            org = Organizations(name="Org", features=features)
            org.save()
        with mock.patch(
            "controllers.backend.Zerotier.status", return_value={"address": "a"}
        ):
            cls.controller = Controllers(name="ctl", uri="http://c:9993", token="t")
            cls.controller.save()
        org.controller = cls.controller
        org.save()
        cls.org = org
        cls.user = get_user_model().objects.create_user(
            username="owner", email="o@t.co", password="x", organization=org
        )

    def make_net(self, is_public=None, info=None, net=None):
        info = dict(FAKE_NETWORK, **(info or {}))
        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.list_networks.return_value = ["nwid_1"]
            zt.get_network_info.return_value = info
            zt.set_network.return_value = info
            if net is None:
                kwargs = {} if is_public is None else {"is_public": is_public}
                net = Networks(
                    name="net",
                    controller=self.controller,
                    organization=self.org,
                    user=self.user,
                    network_id="nwid_1",
                    **kwargs,
                )
            net.save()
            return net, zt.set_network.call_args

    def test_public_row_pushes_private_false(self):
        _, call = self.make_net(is_public=True)
        self.assertIs(call.args[1]["private"], False)

    def test_default_row_pushes_private_true(self):
        _, call = self.make_net()
        self.assertIs(call.args[1]["private"], True)

    def import_networks(self, info):
        # `Networks.save()` builds its own client from `networks.models`, so
        # both module names must resolve to the same fake.
        with mock.patch("networks.models.Zerotier") as zt_cls, mock.patch(
            "controllers.workers.Zerotier", zt_cls
        ):
            zt = zt_cls.return_value
            zt.list_networks.return_value = ["nwid_1"]
            zt.get_network_info.return_value = info
            zt.set_network.return_value = info
            zt.list_members.return_value = []
            from controllers.workers import zt_import_networks

            with mock.patch("controllers.workers.get_user", return_value=self.user):
                zt_import_networks(self.controller)
            return Networks.objects.get(network_id="nwid_1"), zt.set_network.call_args

    def test_import_seeds_public_from_controller(self):
        net, call = self.import_networks(dict(FAKE_NETWORK, routes=[], private=False))
        self.assertIs(net.is_public, True)
        self.assertIs(call.args[1]["private"], False)

    def test_import_keeps_private_when_controller_omits_key(self):
        net, call = self.import_networks(dict(FAKE_NETWORK, routes=[]))
        self.assertIs(net.is_public, False)
        self.assertIs(call.args[1]["private"], True)
