import base64
import json
import logging
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import Features, Organizations
from controllers.models import Controllers
from licenses.models import Licenses
from members.models import Members
from networks.models import Networks
from problems.models import MemberProblems
from monitor.models import MonitorItems, MonitorRules, OperationalTime
User = get_user_model()

FAKE_STATUS = {"address": "fake00000000"}
FAKE_MEMBER = {"status": 1, "authorized": True}
FAKE_PEERS = {"address": "peer1", "paths": [{"address": "10.0.0.1"}]}
FAKE_NETWORK = {
    "nwid": "nwid_1",
    "name": "net",
    "routes": [{"target": "10.0.0.0/24", "via": None}],
}


class AppApiMultiTenancyTests(TestCase):
    """T20: non-superuser sees own org only; superuser sees union."""

    @classmethod
    def setUpTestData(cls):
        cls.features = Features.objects.create(name="Default", number_of_member=100)

        def make_org(name):
            with mock.patch.object(Controllers, "save", autospec=True):
                org = Organizations(name=name, features=cls.features)
                org.save()
            return org

        cls.org_a = make_org("OrgA")
        cls.org_b = make_org("OrgB")
        # is_no_org org for user-scoped branch
        cls.org_no = make_org("OrgNo")
        cls.org_no.is_no_org = True
        cls.org_no.save()

        with mock.patch("controllers.backend.Zerotier.status", return_value=FAKE_STATUS):
            cls.controller = Controllers(
                name="ctl", uri="http://controller:9993", token="tok"
            )
            cls.controller.save()

        cls.admin = User.objects.create_superuser(
            username="admin", email="admin@t.co", password="x"
        )
        cls.u_a = User.objects.create_user(
            username="ua", email="ua@t.co", password="x", organization=cls.org_a
        )

        from django.contrib.auth.models import Permission

        # V106-V113: the SPA write views ask the admin's questions too.
        cls.u_a.user_permissions.add(
            *Permission.objects.filter(
                codename__in=[
                    "add_networks",
                    "change_networks",
                    "add_networkroutes",
                    "delete_networkroutes",
                    "change_networkrules",
                ]
            )
        )
        cls.u_b = User.objects.create_user(
            username="ub", email="ub@t.co", password="x", organization=cls.org_b
        )
        cls.u_no = User.objects.create_user(
            username="uno", email="uno@t.co", password="x", organization=cls.org_no
        )
        cls.u_out = User.objects.create_user(
            username="out", email="out@t.co", password="x"
        )  # no org

    def setUp(self):
        # The network write gates now ask the admin's license question too.
        p = mock.patch(
            "networks.permissions.is_license_valid", return_value=True
        )
        p.start()
        self.addCleanup(p.stop)

    def make_net(self, name, org, owner, count):
        with mock.patch.object(
            Controllers, "save", autospec=True
        ), mock.patch(
            "networks.models.Zerotier"
        ) as zt_cls:
            zt = zt_cls.return_value
            zt.list_networks.return_value = []
            zt.add_network.return_value = dict(FAKE_NETWORK, nwid=f"nwid_{name}")
            zt.get_network_info.return_value = FAKE_NETWORK
            zt.set_network.return_value = FAKE_NETWORK
            net = Networks(
                name=name,
                controller=self.controller,
                organization=org,
                user=owner,
                network_id=f"nwid_{name}",
            )
            net.save()
            return net

    def make_member(self, member_id, name, net, count):
        with mock.patch.object(
            Controllers, "save", autospec=True
        ), mock.patch("members.models.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.set_member.return_value = FAKE_MEMBER
            zt.get_member_peers.return_value = FAKE_PEERS
            member = Members(
                name=name,
                member_id=member_id,
                network=net,
                ipaddress="10.0.0.1",
            )
            member.save()
            member.mqtt = None
            member.save_base(raw=False)
            return member

    def test_org_scope(self):
        net_a = self.make_net("A", self.org_a, self.u_a, 2)
        net_b = self.make_net("B", self.org_b, self.u_b, 2)
        self.make_member("node-a1", "Node A1", net_a, 1)
        self.make_member("node-a2", "Node A2", net_a, 2)
        self.make_member("node-b1", "Node B1", net_b, 1)

        self.client.force_login(self.u_a)
        r = self.client.get(reverse("app_members"))
        self.assertEqual(r.status_code, 200)
        ids_a = {m["member_id"] for m in r.json()["rows"]}
        self.assertEqual(ids_a, {"node-a1", "node-a2"})

        self.client.force_login(self.u_b)
        r = self.client.get(reverse("app_members"))
        ids_b = {m["member_id"] for m in r.json()["rows"]}
        self.assertEqual(ids_b, {"node-b1"})

        # Disjoint
        self.assertTrue(ids_a.isdisjoint(ids_b))

    def test_superuser_sees_union(self):
        net_a = self.make_net("A", self.org_a, self.u_a, 2)
        net_b = self.make_net("B", self.org_b, self.u_b, 2)
        self.make_member("node-a1", "Node A1", net_a, 1)
        self.make_member("node-b1", "Node B1", net_b, 1)

        self.client.force_login(self.u_a)
        r = self.client.get(reverse("app_members"))
        ids_a = {m["member_id"] for m in r.json()["rows"]}

        self.client.force_login(self.admin)
        r = self.client.get(reverse("app_members"))
        ids_super = {m["member_id"] for m in r.json()["rows"]}
        self.assertEqual(ids_super, {"node-a1", "node-b1"})
        self.assertTrue(ids_a.issubset(ids_super))

    def test_no_org_user_scoped(self):
        net_a = self.make_net("A", self.org_a, self.u_a, 2)
        self.make_member("node-a1", "Node A1", net_a, 1)

        self.client.force_login(self.u_no)
        r = self.client.get(reverse("app_members"))
        self.assertEqual(r.json()["rows"], [])

    def test_telemetry_404_for_other_org(self):
        net_a = self.make_net("A", self.org_a, self.u_a, 2)
        self.make_member("node-a1", "Node A1", net_a, 1)

        self.client.force_login(self.u_b)
        r = self.client.get(
            reverse("app_member_telemetry", args=["node-a1"])
        )
        self.assertEqual(r.status_code, 404)

    def test_summary_networks_scoped(self):
        self.make_net("A", self.org_a, self.u_a, 2)
        self.make_net("B", self.org_b, self.u_b, 2)

        self.client.force_login(self.u_a)
        r = self.client.get(reverse("app_summary"))
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["networks"], 1)
        self.assertEqual(data["members"], 0)

    def test_network_list_controller_is_superuser_only(self):
        self.make_net("A", self.org_a, self.u_a, 2)
        self.make_net("B", self.org_b, self.u_b, 2)

        # V157: a non-superuser gets no controller name or URI at all.
        self.client.force_login(self.u_a)
        r = self.client.get(reverse("app_networks"))
        self.assertEqual(r.status_code, 200)
        (row,) = r.json()
        self.assertNotIn("controller", row)
        self.assertNotIn("controller_uri", row)

        self.client.force_login(self.admin)
        rows = {
            row["name"]: row
            for row in self.client.get(reverse("app_networks")).json()
        }
        self.assertEqual(rows["A"]["controller"], "ctl")
        self.assertEqual(rows["A"]["controller_uri"], "http://controller:9993")

    def test_me_requires_login(self):
        r = self.client.get(reverse("app_me"))
        self.assertEqual(r.status_code, 302)  # redirect to login

    def test_problems_scoped(self):
        net_a = self.make_net("A", self.org_a, self.u_a, 2)
        member = self.make_member("node-a1", "Node A1", net_a, 1)
        rule = MonitorRules(name="High CPU", organization=self.org_a, user=self.u_a)
        rule.save()
        MemberProblems(member=member, problem=rule).save()

        self.client.force_login(self.u_a)
        r = self.client.get(reverse("app_problems"))
        data = r.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["member"]["member_id"], "node-a1")

        self.client.force_login(self.u_b)
        r = self.client.get(reverse("app_problems"))
        self.assertEqual(r.json(), [])
 
    def _put_net(self, net, payload):
        url = reverse("app_network_update", args=[net.network_id])
        return self.client.put(
            url, data=json.dumps(payload), content_type="application/json"
        )

    def test_ip_allocation_change_rejected(self):
        """PUT with a different ip_allocation -> 400, DB value untouched."""
        net = self.make_net("C", self.org_a, self.u_a, 1)
        Networks.objects.filter(pk=net.pk).update(
            ip_address_networks="10.0.0.0/24"
        )
        self.client.force_login(self.u_a)

        r = self._put_net(
            net, {"name": "C", "ip_allocation": "192.168.1.0/24"}
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("ip_allocation", r.json()["error"])
        net.refresh_from_db()
        self.assertEqual(net.ip_address_networks, "10.0.0.0/24")

    def test_ip_allocation_unchanged_accepted(self):
        """PUT echoing the current ip_allocation passes the immutability guard."""
        net = self.make_net("D", self.org_a, self.u_a, 1)
        Networks.objects.filter(pk=net.pk).update(
            ip_address_networks="10.0.0.0/24"
        )
        # mirror production data: org linked to controller, and
        # Networks.clean() requires controller.configuration["address"]
        # to equal network_id[:10]
        Organizations.objects.filter(pk=self.org_a.pk).update(
            controller=self.controller
        )
        Controllers.objects.filter(pk=self.controller.pk).update(
            configuration='{"address": "%s"}' % net.network_id[:10]
        )

        self.client.force_login(self.u_a)

        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt_cls.return_value.list_networks.return_value = []
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            r = self._put_net(net, {"name": "D", "ip_allocation": "10.0.0.0/24"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["ip_allocation"], "10.0.0.0/24")

    def test_dns_round_trip_through_the_spa_api(self):
        """Detail exposes the row, PUT writes it, detail reads it back."""
        net = self.make_net("E", self.org_a, self.u_a, 1)
        Organizations.objects.filter(pk=self.org_a.pk).update(
            controller=self.controller
        )
        Controllers.objects.filter(pk=self.controller.pk).update(
            configuration='{"address": "%s"}' % net.network_id[:10]
        )
        self.client.force_login(self.u_a)

        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt_cls.return_value.list_networks.return_value = []
            zt_cls.return_value.add_network.return_value = FAKE_NETWORK
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            r = self._put_net(
                net,
                {"name": "E", "dns_domain": "corp.example.com", "dns_servers": "1.1.1.1, 8.8.8.8"},
            )
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["dns_domain"], "corp.example.com")
            self.assertEqual(r.json()["dns_servers"], "1.1.1.1, 8.8.8.8")

            # the push is the reason the view exists: MySQL-less assert on the POST body
            self.assertEqual(
                zt_cls.return_value.set_network.call_args.args[1]["dns"],
                {"domain": "corp.example.com", "servers": ["1.1.1.1", "8.8.8.8"]},
            )

        net.refresh_from_db()  # the view's save() re-derives network_id from the controller
        r = self.client.get(reverse("app_network_detail", args=[net.network_id]))
        self.assertEqual(r.json()["dns_domain"], "corp.example.com")
        self.assertEqual(r.json()["dns_servers"], "1.1.1.1, 8.8.8.8")

    def test_is_public_round_trip_write_once(self):
        """V180: stored column in list/detail/create; PUT ignores the key."""
        Features.objects.filter(pk=self.features.pk).update(number_of_network=10)
        net = self.make_net("G", self.org_a, self.u_a, 1)
        Organizations.objects.filter(pk=self.org_a.pk).update(
            controller=self.controller
        )
        Controllers.objects.filter(pk=self.controller.pk).update(
            configuration='{"address": "%s"}' % net.network_id[:10]
        )
        self.client.force_login(self.u_a)

        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt_cls.return_value.list_networks.return_value = []
            zt_cls.return_value.add_network.return_value = dict(
                FAKE_NETWORK, nwid=net.network_id
            )
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            # PUT drops the key: a private row stays private.
            r = self._put_net(net, {"name": "G", "is_public": True})
            self.assertEqual(r.status_code, 200, r.content)
            net.refresh_from_db()
            self.assertIs(net.is_public, False)

            # POST create: no network_id yet, so save() calls add_network.
            zt_cls.return_value.add_network.return_value = dict(
                FAKE_NETWORK, nwid="nwid_pub"
            )
            r = self.client.post(
                reverse("app_network_create"),
                data=json.dumps({"name": "PubNet", "is_public": True}),
                content_type="application/json",
            )
            self.assertEqual(r.status_code, 201, r.content)
            self.assertIs(r.json()["is_public"], True)
            created = Networks.objects.get(name="PubNet")
            self.assertIs(created.is_public, True)
            self.assertIs(zt_cls.return_value.set_network.call_args.args[1]["private"], False)

        rows = {row["name"]: row for row in self.client.get(reverse("app_networks")).json()}
        self.assertIs(rows["PubNet"]["is_public"], True)
        self.assertIs(rows["G"]["is_public"], False)
        detail = self.client.get(reverse("app_network_detail", args=[created.network_id])).json()
        self.assertIs(detail["is_public"], True)

    def test_dns_validation_error_keeps_the_controller_config(self):
        """V93 through the SPA API: a bad resolver is a 400 and no set_network."""
        net = self.make_net("F", self.org_a, self.u_a, 1)
        Organizations.objects.filter(pk=self.org_a.pk).update(
            controller=self.controller
        )
        Controllers.objects.filter(pk=self.controller.pk).update(
            configuration='{"address": "%s"}' % net.network_id[:10]
        )
        self.client.force_login(self.u_a)

        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt_cls.return_value.list_networks.return_value = []
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            r = self._put_net(
                net, {"name": "F", "dns_servers": "1.1.1.1, 2.2.2.2, 3.3.3.3, 4.4.4.4, 5.5.5.5"}
            )
            self.assertEqual(r.status_code, 400)
            self.assertIn("dns_servers", r.json()["error"])
            zt_cls.return_value.set_network.assert_not_called()

        net.refresh_from_db()
        self.assertEqual(net.dns_servers, "")

    def test_create_network_succeeds_without_prefilled_auto_fields(self):
        """POST create must not full_clean() fields that save() fills in."""
        Organizations.objects.filter(pk=self.org_a.pk).update(
            controller=self.controller
        )
        self.client.force_login(self.u_a)
        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt_cls.return_value.list_networks.return_value = []
            zt_cls.return_value.add_network.return_value = dict(FAKE_NETWORK, nwid="nwid_new")
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            r = self.client.post(
                reverse("app_network_create"),
                data=json.dumps({"name": "New", "ip_allocation": "10.9.0.0/24"}),
                content_type="application/json",
            )
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["network_id"], "nwid_new")
        net = Networks.objects.get(network_id="nwid_new")
        self.assertEqual(net.organization, self.org_a)
        self.assertEqual(net.ip_address_networks, "10.9.0.0/24")

    def test_create_network_rejects_bad_cidr(self):
        """Bad ip_allocation is a 400 before any controller call."""
        Organizations.objects.filter(pk=self.org_a.pk).update(
            controller=self.controller
        )
        self.client.force_login(self.u_a)
        with mock.patch("networks.models.Zerotier") as zt_cls:
            r = self.client.post(
                reverse("app_network_create"),
                data=json.dumps({"name": "Bad", "ip_allocation": "10.0.0.0/99"}),
                content_type="application/json",
            )
            self.assertEqual(r.status_code, 400)
            self.assertIn("ip_allocation", r.json()["error"])
            zt_cls.return_value.add_network.assert_not_called()


class NetworkWritePermissionTests(TestCase):
    """SPEC T80 / V106-V113: the SPA never becomes a laxer door than the admin."""

    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth.models import Permission

        cls.features = Features.objects.create(
            name="WriteNet", number_of_network=10, network_rules=True
        )
        with mock.patch.object(Controllers, "save", autospec=True):
            cls.org = Organizations(name="NetWriteOrg", features=cls.features)
            cls.org.save()
        with mock.patch(
            "controllers.backend.Zerotier.status", return_value=FAKE_STATUS
        ):
            cls.controller = Controllers(
                name="ctl", uri="http://controller:9993", token="tok"
            )
            cls.controller.save()
        Organizations.objects.filter(pk=cls.org.pk).update(controller=cls.controller)

        cls.writer = User.objects.create_user(
            username="netwriter", email="nw@t.co", password="x", organization=cls.org
        )
        cls.writer.user_permissions.add(
            *Permission.objects.filter(
                codename__in=[
                    "add_networks",
                    "change_networks",
                    "delete_networks",
                    "add_networkroutes",
                    "delete_networkroutes",
                    "change_networkrules",
                ]
            )
        )
        cls.reader = User.objects.create_user(
            username="netreader", email="nr@t.co", password="x", organization=cls.org
        )
        cls.admin = User.objects.create_superuser(
            username="netroot", email="nr2@t.co", password="x", organization=cls.org
        )
        cls.net = cls.make_net("WriteNet")

    @classmethod
    def make_net(cls, name):
        nwid = f"nwid_{name}"
        with mock.patch.object(
            Controllers, "save", autospec=True
        ), mock.patch("networks.models.Zerotier") as zt_cls, mock.patch(
            "networks.models.subprocess.run"
        ) as run:
            zt_cls.return_value.list_networks.return_value = []
            zt_cls.return_value.add_network.return_value = dict(
                FAKE_NETWORK, nwid=nwid
            )
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            run.return_value = mock.Mock(stdout=b'{"config": {"rules": []}}')
            net = Networks(
                name=name,
                controller=cls.controller,
                organization=cls.org,
                user=cls.writer,
                network_id=nwid,
            )
            net.save()
        return net

    def setUp(self):
        for target in (
            "networks.permissions.is_license_valid",
            "networks.wagtail_hooks.is_license_valid",
        ):
            p = mock.patch(target, return_value=True)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("networks.models.Zerotier")
        zt = p.start()
        self.addCleanup(p.stop)
        zt.return_value.list_networks.return_value = [self.net.network_id]
        # Networks.clean() insists the row's id prefix matches the controller's
        # own address, so every fake id shares this net's prefix.
        prefix = self.net.network_id[:10]
        Controllers.objects.filter(pk=self.controller.pk).update(
            configuration=f'{{"address": "{prefix}"}}'
        )
        zt.return_value.add_network.return_value = dict(
            FAKE_NETWORK, nwid=f"{prefix}new"
        )
        zt.return_value.get_network_info.return_value = dict(
            FAKE_NETWORK, nwid=self.net.network_id
        )
        zt.return_value.set_network.return_value = dict(
            FAKE_NETWORK, nwid=self.net.network_id
        )
        p = mock.patch("networks.models.subprocess.run")
        run = p.start()
        self.addCleanup(p.stop)
        run.return_value = mock.Mock(stdout=b'{"config": {"rules": []}}')

    def _route(self, gateway=None):
        from networks.models import NetworkRoutes

        route = NetworkRoutes(
            network=self.net,
            ip_network="10.5.0.0/24",
            gateway=gateway,
            user=self.writer,
            organization=self.org,
        )
        route.save()
        return route

    def test_superuser_denied_create_and_edit(self):
        """V107: the SPA answers as the Wagtail modeladmin does — no operator write."""
        self.client.force_login(self.admin)
        r = self.client.post(
            reverse("app_network_create"),
            data=json.dumps({"name": "RootNet"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403, r.content)
        self.assertEqual(r.json()["rule"], "superuser_no_network_write")
        r = self.client.put(
            reverse("app_network_update", args=[self.net.network_id]),
            data=json.dumps({"name": "RootNet2"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403, r.content)
        self.assertEqual(r.json()["rule"], "superuser_no_network_write")

    def test_superuser_rules_denied_read_still_allowed(self):
        self.client.force_login(self.admin)
        r = self.client.put(
            reverse("app_network_rules", args=[self.net.network_id]),
            data=json.dumps({"mode": "custom", "rules_definition": "accept;"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403, r.content)
        self.assertEqual(r.json()["rule"], "superuser_no_network_write")
        # V113: the read keeps answering, so the panel still renders.
        r = self.client.get(reverse("app_network_rules", args=[self.net.network_id]))
        self.assertEqual(r.status_code, 200, r.content)

    def test_superuser_routes_denied(self):
        self.client.force_login(self.admin)
        r = self.client.post(
            reverse("app_network_routes", args=[self.net.network_id]),
            data=json.dumps({"ip_network": "10.6.0.0/24"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "superuser_no_route_write")

        route = self._route(gateway="10.0.0.1")
        r = self.client.delete(
            reverse(
                "app_network_route_detail",
                args=[self.net.network_id, route.ip_network],
            )
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "superuser_no_route_write")

    def test_non_superuser_without_perms_is_denied_perm_missing(self):
        self.client.force_login(self.reader)
        r = self.client.post(
            reverse("app_network_create"),
            data=json.dumps({"name": "Nope"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "perm_missing")

    def test_writer_passes_every_gate(self):
        self.client.force_login(self.writer)
        r = self.client.post(
            reverse("app_network_create"),
            data=json.dumps({"name": "Second"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        r = self.client.post(
            reverse("app_network_routes", args=[self.net.network_id]),
            data=json.dumps({"ip_network": "10.7.0.0/24", "gateway": "10.0.0.1"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        r = self.client.delete(
            reverse(
                "app_network_route_detail",
                args=[self.net.network_id, "10.7.0.0/24"],
            )
        )
        self.assertEqual(r.status_code, 200, r.content)

    def test_gateway_less_route_is_undeletable(self):
        self.client.force_login(self.writer)
        route = self._route(gateway=None)
        r = self.client.delete(
            reverse(
                "app_network_route_detail",
                args=[self.net.network_id, route.ip_network],
            )
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "route_without_gateway")

    def test_quota_boundary_is_strict_less_than(self):
        from networks.models import Networks

        self.client.force_login(self.writer)
        count = Networks.objects.filter(organization=self.org).count()
        Features.objects.filter(pk=self.features.pk).update(
            number_of_network=count + 1
        )
        r = self.client.post(
            reverse("app_network_create"),
            data=json.dumps({"name": "UnderQuota"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201, r.content)

        # Now exactly at the limit: the boundary is `<`, not `<=` (V112).
        Features.objects.filter(pk=self.features.pk).update(
            number_of_network=Networks.objects.filter(
                organization=self.org
            ).count()
        )
        r = self.client.post(
            reverse("app_network_create"),
            data=json.dumps({"name": "AtQuota"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "quota_exceeded")

    def test_rules_put_denied_but_get_allowed(self):
        self.client.force_login(self.reader)
        url = reverse("app_network_rules", args=[self.net.network_id])
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200, r.content)
        r = self.client.put(
            url,
            data=json.dumps({"mode": "custom", "rules_definition": "accept;"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "perm_missing")

    def test_foreign_network_is_404_before_the_gate(self):
        self.client.force_login(self.reader)
        r = self.client.put(
            reverse("app_network_update", args=["nwid_not_mine"]),
            data=json.dumps({"name": "Hijack"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 404)

    def test_me_carries_the_effective_network_block(self):
        self.client.force_login(self.reader)
        body = self.client.get(reverse("app_me")).json()
        self.assertFalse(body["networks"]["add"])
        self.assertEqual(body["networks"]["reasons"]["add"], "perm_missing")
        self.assertFalse(body["networks"]["rules_edit"])

        self.client.force_login(self.writer)
        body = self.client.get(reverse("app_me")).json()
        self.assertTrue(body["networks"]["add"])
        self.assertTrue(body["networks"]["rules_edit"])
        self.assertIsNone(body["networks"]["reasons"]["add"])

    def test_me_denies_the_operator_every_network_write(self):
        """V107: no operator carve-out left for the SPA buttons to read."""
        self.client.force_login(self.admin)
        networks = self.client.get(reverse("app_me")).json()["networks"]
        self.assertFalse(networks["add"])
        self.assertFalse(networks["change"])
        self.assertFalse(networks["rules_edit"])
        self.assertFalse(networks["routes_add"])
        self.assertFalse(networks["routes_delete"])
        self.assertEqual(networks["reasons"]["add"], "superuser_no_network_write")

    def test_me_carries_the_read_side_of_the_rule_set(self):
        """V114: reading the rules is the feature gate, not the write permission."""
        self.client.force_login(self.reader)
        networks = self.client.get(reverse("app_me")).json()["networks"]
        self.assertTrue(networks["rules_view"])
        self.assertFalse(networks["rules_edit"])

        self.client.force_login(self.admin)
        networks = self.client.get(reverse("app_me")).json()["networks"]
        self.assertTrue(networks["rules_view"])
        self.assertFalse(networks["rules_edit"])

        # the feature flag closes the read side for a tenant user; the operator
        # bypasses it, exactly as it bypasses the rules feature gate (V61)
        Features.objects.filter(pk=self.features.pk).update(network_rules=False)
        self.client.force_login(self.reader)
        self.assertFalse(
            self.client.get(reverse("app_me")).json()["networks"]["rules_view"]
        )
        self.client.force_login(self.admin)
        self.assertTrue(
            self.client.get(reverse("app_me")).json()["networks"]["rules_view"]
        )

    def test_perm_present_but_license_invalid_is_denied(self):
        with mock.patch(
            "networks.permissions.is_license_valid", return_value=False
        ):
            self.client.force_login(self.writer)
            r = self.client.post(
                reverse("app_network_create"),
                data=json.dumps({"name": "NoLicenseNet"}),
                content_type="application/json",
            )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "license_invalid")

    def _delete(self, network_id):
        return self.client.delete(reverse("app_network_detail", args=[network_id]))

    def test_delete_superuser_on_empty_network_succeeds(self):
        """V177: superuser may delete an empty network from the SPA."""
        self.client.force_login(self.admin)
        with mock.patch(
            "controllers.backend.Zerotier.delete_network_ex",
            return_value=(200, None),
        ):
            r = self._delete(self.net.network_id)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["deleted"], self.net.network_id)
        self.assertFalse(Networks.objects.filter(pk=self.net.pk).exists())

    def test_delete_superuser_with_members_is_superuser_network_not_empty(self):
        """V177: superuser still cannot delete a member-bearing network."""
        Members.objects.bulk_create(
            [Members(name="m1", member_id="m1", network=self.net)]
        )
        self.client.force_login(self.admin)
        with mock.patch(
            "controllers.backend.Zerotier.delete_network_ex"
        ) as zt_delete:
            r = self._delete(self.net.network_id)
        self.assertEqual(r.status_code, 403, r.content)
        self.assertEqual(r.json()["rule"], "superuser_network_not_empty")
        self.assertFalse(zt_delete.called)
        self.assertTrue(Networks.objects.filter(pk=self.net.pk).exists())

    def test_delete_permless_reader_is_denied(self):
        """V116: non-superusers still need networks.delete_networks."""
        self.client.force_login(self.reader)
        r = self._delete(self.net.network_id)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "perm_missing")
        self.assertTrue(Networks.objects.filter(pk=self.net.pk).exists())

    def test_admin_delete_unreachable_controller_keeps_row(self):
        """V178: Wagtail path reads delete_network_ex status before dropping row."""
        from django.core.exceptions import ValidationError

        with mock.patch("networks.models.Zerotier") as zt:
            zt.return_value.delete_network_ex.return_value = (None, None)
            with self.assertRaises(ValidationError):
                self.net.delete()
        self.assertTrue(Networks.objects.filter(pk=self.net.pk).exists())

    def test_admin_delete_controller_404_drops_row(self):
        """V178: controller 404 means already gone; row delete proceeds."""
        with mock.patch("networks.models.Zerotier") as zt:
            zt.return_value.delete_network_ex.return_value = (404, None)
            self.net.delete()
        self.assertFalse(Networks.objects.filter(pk=self.net.pk).exists())

    def test_delete_foreign_network_is_404_before_the_gate(self):
        self.client.force_login(self.writer)
        r = self._delete("nwid_not_mine")
        self.assertEqual(r.status_code, 404)

    def test_delete_refused_while_members_remain(self):
        """V116/V117: the member count is read before the controller is asked."""
        Members.objects.bulk_create(
            [Members(name="m1", member_id="m1", network=self.net)]
        )
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.delete_network_ex"
        ) as zt_delete:
            r = self._delete(self.net.network_id)
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(r.json()["members"], 1)
        self.assertFalse(zt_delete.called)
        self.assertTrue(Networks.objects.filter(pk=self.net.pk).exists())

    def test_delete_refused_while_a_webfilter_binds_the_network(self):
        from webfilters.models import WebFilters, WebFiltersOrg

        WebFiltersOrg.objects.create(organization=self.org, network=self.net)
        wf = WebFilters(name="BindFilter", network=self.net, organization=self.org)
        wf.save()
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.delete_network_ex"
        ) as zt_delete:
            r = self._delete(self.net.network_id)
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(r.json()["webfilters"], 1)
        self.assertEqual(r.json()["webfilter_names"], ["BindFilter"])
        self.assertFalse(zt_delete.called)
        self.assertTrue(Networks.objects.filter(pk=self.net.pk).exists())

    def test_superuser_lists_and_unbinds_webfilters_org(self):
        """V179: superuser sees every binding and can unbind it; others 403."""
        from webfilters.models import WebFiltersOrg

        binding = WebFiltersOrg.objects.create(organization=self.org, network=self.net)
        self.client.force_login(self.admin)
        r = self.client.get(reverse("app_webfilters_org"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(
            [(b["organization_id"], b["network_id"]) for b in r.json()],
            [(self.org.id, self.net.network_id)],
        )
        self.client.force_login(self.writer)
        self.assertEqual(
            self.client.delete(
                reverse("app_webfilters_org_detail", args=[binding.id])
            ).status_code,
            403,
        )
        self.assertTrue(WebFiltersOrg.objects.filter(pk=binding.pk).exists())
        self.client.force_login(self.admin)
        r = self.client.delete(reverse("app_webfilters_org_detail", args=[binding.id]))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(WebFiltersOrg.objects.filter(pk=binding.pk).exists())

    def test_delete_controller_refusal_keeps_the_row(self):
        """V116/V120: a controller that answered 500 refuses the delete."""
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.delete_network_ex",
            return_value=(500, {"error": "boom"}),
        ):
            r = self._delete(self.net.network_id)
        self.assertEqual(r.status_code, 409, r.content)
        self.assertEqual(r.json()["rule"], "controller_refused_delete")
        self.assertTrue(Networks.objects.filter(pk=self.net.pk).exists())

    def test_delete_unreachable_controller_keeps_the_row(self):
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.delete_network_ex",
            return_value=(None, None),
        ):
            r = self._delete(self.net.network_id)
        self.assertEqual(r.status_code, 502, r.content)
        self.assertTrue(Networks.objects.filter(pk=self.net.pk).exists())

    def test_delete_happy_path_drops_row_routes_and_rules(self):
        route = self._route(gateway="10.0.0.1")
        self.client.force_login(self.writer)
        # V120: a body-less 200 is a successful delete, not "unreachable".
        with mock.patch(
            "controllers.backend.Zerotier.delete_network_ex",
            return_value=(200, None),
        ) as zt_delete:
            r = self._delete(self.net.network_id)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["deleted"], self.net.network_id)
        zt_delete.assert_called_once_with(self.net.network_id)
        self.assertFalse(Networks.objects.filter(pk=self.net.pk).exists())
        from networks.models import NetworkRoutes

        self.assertFalse(NetworkRoutes.objects.filter(pk=route.pk).exists())

    def test_query_ex_keeps_the_status_of_a_bodyless_answer(self):
        """V120: `DELETE` and 404 answer without JSON; the code must survive."""
        from controllers.backend import Zerotier

        zt = Zerotier("http://controller:9993", "tok")
        for code in (200, 404):
            with mock.patch("controllers.backend.requests.delete") as req:
                req.return_value = mock.Mock(
                    status_code=code, json=mock.Mock(side_effect=ValueError)
                )
                self.assertEqual(
                    zt.query_ex("DELETE", "/controller/network/x"), (code, None)
                )


class AccessLogApiTests(TestCase):
    """T16: axes access history endpoint — V26, V27, V29, V30, V31."""

    @classmethod
    def setUpTestData(cls):
        from axes.models import AccessLog, AccessFailureLog

        cls.features = Features.objects.create(name="F", number_of_member=10)

        def make_org(name, no_org=False):
            org = Organizations(name=name, features=cls.features, is_no_org=no_org)
            org.save()
            return org

        cls.org_a = make_org("A")
        cls.org_b = make_org("B")
        cls.org_no = make_org("NoOrgA", no_org=True)

        # accounts/signals.py:9 assigns org id=1 to any user created without an org,
        # so a NULL-org user cannot be fabricated here — the "no org" branch is
        # covered by the is_no_org user instead.
        cls.admin = User.objects.create_superuser("root", "r@t.co", "x")
        cls.u_a = User.objects.create_user("ua", "a@t.co", "x", organization=cls.org_a)
        cls.u_a2 = User.objects.create_user("ua2", "a2@t.co", "x", organization=cls.org_a)
        cls.u_b = User.objects.create_user("ub", "b@t.co", "x", organization=cls.org_b)
        cls.u_no = User.objects.create_user("uno", "n@t.co", "x", organization=cls.org_no)

        # Out-of-order insert order: ordering must come from attempt_time, not PK.
        for username in ("ub", "ua", "uno"):
            AccessLog.objects.create(
                username=username, ip_address="10.0.0.1", user_agent="ua",
                http_accept="*", path_info="/accounts/login/1:abc:def:secret-token",
            )
        AccessFailureLog.objects.create(
            username="ua", ip_address="10.0.0.2", user_agent="ua",
            http_accept="*", path_info="/login/", locked_out=True,
        )
        AccessFailureLog.objects.create(
            username="ghost", ip_address="10.0.0.3", user_agent="ua",
            http_accept="*", path_info="/login/", locked_out=False,
        )

    def get(self, user):
        # force_login fires axes user_logged_in, which writes an AccessLog row for
        # the actor — snapshot after login so assertions see only fixture rows.
        self.client.force_login(user)
        return self.client.get(reverse("app_access_logs"))

    def test_flag_enabled(self):
        """V28: the failure log must actually be written."""
        from django.conf import settings

        self.assertTrue(settings.AXES_ENABLE_ACCESS_FAILURE_LOG)

    def test_superuser_sees_all(self):
        """V31: superuser → all rows, including unattributable ones."""
        body = self.get(self.admin).json()
        # root's own login row is legitimately in the history.
        self.assertEqual({r["username"] for r in body["logs"]},
                         {"root", "ua", "ub", "uno"})
        self.assertEqual({r["username"] for r in body["failures"]}, {"ua", "ghost"})

    def test_org_user_sees_own_org_only(self):
        """V31: org admin → that org's usernames, never other tenants."""
        body = self.get(self.u_a).json()
        # ua2 has no fixture row; ua's own login row is legitimate.
        self.assertEqual({r["username"] for r in body["logs"]}, {"ua"})
        self.assertEqual({r["username"] for r in body["failures"]}, {"ua"})

    def test_org_b_admin_isolated(self):
        """V31: a second tenant sees only its own rows."""
        body = self.get(self.u_b).json()
        self.assertEqual({r["username"] for r in body["logs"]}, {"ub"})
        self.assertEqual(body["failures"], [])

    def test_no_org_user_sees_self_only(self):
        """V31: is_no_org → own username only."""
        body = self.get(self.u_no).json()
        self.assertEqual({r["username"] for r in body["logs"]}, {"uno"})
        self.assertEqual(body["failures"], [])

    def test_newest_first(self):
        """V29: explicit ordering — axes fields carry no Meta.ordering."""
        logs = self.get(self.admin).json()["logs"]
        times = [r["attempt_time"] for r in logs]
        self.assertEqual(times, sorted(times, reverse=True))
        self.assertGreater(len(times), 1)

    def test_payload_excludes_credentials(self):
        """V30: no path_info/session_hash/http_accept leaves the server."""
        body = self.get(self.admin).json()
        for row in body["logs"] + body["failures"]:
            self.assertNotIn("path_info", row)
            self.assertNotIn("session_hash", row)
            self.assertNotIn("http_accept", row)
        self.assertNotIn("secret-token", json.dumps(body))

    def test_readonly_does_not_mutate_axes(self):
        """V27: a read never resets or deletes axes state."""
        from axes.models import AccessFailureLog

        before = AccessFailureLog.objects.count()
        self.get(self.admin)
        self.assertEqual(AccessFailureLog.objects.count(), before)

class MemberWriteApiTests(TestCase):
    """SPEC §C/V41-V45: adopt/edit/delete mirror the admin, never drift."""

    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth.models import Permission

        cls.features = Features.objects.create(name="W", number_of_member=10)
        with mock.patch.object(Controllers, "save", autospec=True):
            cls.org = Organizations(name="WriteOrg", features=cls.features)
            cls.org.save()
        with mock.patch(
            "controllers.backend.Zerotier.status", return_value=FAKE_STATUS
        ):
            cls.controller = Controllers(
                name="ctl", uri="http://controller:9993", token="tok"
            )
            cls.controller.save()

        cls.writer = User.objects.create_user(
            username="writer", email="w@t.co", password="x", organization=cls.org
        )
        cls.writer.user_permissions.add(
            *Permission.objects.filter(
                codename__in=["add_members", "change_members", "delete_members"]
            )
        )
        cls.admin = User.objects.create_superuser(
            username="root", email="r@t.co", password="x", organization=cls.org
        )

    def setUp(self):
        self.license = mock.patch(
            "members.permissions.is_license_valid", return_value=True
        )
        self.license.start()
        self.addCleanup(self.license.stop)

        with mock.patch.object(
            Controllers, "save", autospec=True
        ), mock.patch("networks.models.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.list_networks.return_value = []
            zt.add_network.return_value = dict(FAKE_NETWORK, nwid="nwid_w")
            zt.get_network_info.return_value = FAKE_NETWORK
            zt.set_network.return_value = FAKE_NETWORK
            self.net = Networks(
                name="WriteNet",
                controller=self.controller,
                organization=self.org,
                user=self.writer,
                network_id="nwid_w",
            )
            self.net.save()
        Networks.objects.filter(pk=self.net.pk).update(
            ip_address_networks="10.0.0.0/24"
        )
        self.net.refresh_from_db()

    def _post(self, user, body):
        self.client.force_login(user)
        return self.client.post(
            reverse("app_members"), json.dumps(body), content_type="application/json"
        )

    def _adopt(self, user, member_id="nodewrite1", **extra):
        info = {
            "id": member_id,
            "authorized": False,
            "activeBridge": False,
            "noAutoAssignIps": False,
            "ipAssignments": ["10.0.0.7"],
        }
        with mock.patch(
            "controllers.backend.Zerotier.get_member_info_ex",
            return_value=(200, info),
        ), mock.patch("members.models.Zerotier") as zt_cls, mock.patch.object(
            Members, "save", autospec=True
        ) as save:
            save.side_effect = lambda obj, *a, **k: None
            r = self._post(
                user,
                {"network_id": "nwid_w", "member_id": member_id, **extra},
            )
        return r, save

    def test_adopt_seeds_from_controller_not_defaults(self):
        """V41: a pending controller member is not authorized by adopting it."""
        r, save = self._adopt(self.writer, name="N1")
        self.assertEqual(r.status_code, 201)
        row = save.call_args.args[0]
        self.assertFalse(row.is_authorized)
        self.assertEqual(row.ipaddress, "10.0.0.7")
        self.assertEqual(row.name, "N1")

    def test_adopt_controller_unreachable_is_502(self):
        with mock.patch(
            "controllers.backend.Zerotier.get_member_info_ex",
            return_value=(None, None),
        ):
            r = self._post(
                self.writer, {"network_id": "nwid_w", "member_id": "nodewrite1"}
            )
        self.assertEqual(r.status_code, 502)

    def test_adopt_controller_absent_is_400(self):
        with mock.patch(
            "controllers.backend.Zerotier.get_member_info_ex",
            return_value=(404, None),
        ):
            r = self._post(
                self.writer, {"network_id": "nwid_w", "member_id": "nodewrite1"}
            )
        self.assertEqual(r.status_code, 400)

    def test_superuser_denied_before_controller(self):
        """§C: the rule check precedes any controller call."""
        with mock.patch(
            "controllers.backend.Zerotier.get_member_info_ex"
        ) as info:
            r = self._post(
                self.admin, {"network_id": "nwid_w", "member_id": "nodewrite1"}
            )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "superuser_no_member_write")
        info.assert_not_called()

    def test_duplicate_adopt_is_400(self):
        with mock.patch("members.models.Zerotier") as zt_cls:
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
            Members(name="Dup", member_id="nodewrite1", network=self.net).save()
        r = self._post(
            self.writer, {"network_id": "nwid_w", "member_id": "nodewrite1"}
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("member_id", r.json()["error"])

    def test_db_unique_constraint(self):
        """V45: a concurrent adopt cannot slip a second row in."""
        from django.db import IntegrityError, transaction

        with mock.patch("members.models.Zerotier") as zt_cls:
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
            Members(name="One", member_id="nodewrite1", network=self.net).save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Members.objects.bulk_create(
                [Members(name="Two", member_id="nodewrite1", network=self.net)]
            )

    def test_member_save_log_record_formats(self):
        """B9: `Members.save()` logged 3 args with no %s, so every write raised
        TypeError inside the handler and mqtt_presence_redis_to_db died."""
        records = []

        class Collect(logging.Handler):
            def emit(self, record):
                records.append(record)

        logger = logging.getLogger("members.models")
        handler = Collect()
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)

        with mock.patch("members.models.Zerotier") as zt_cls:
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
            Members(name="Logged", member_id="nodelog1", network=self.net).save()

        self.assertTrue(records, "Members.save() emitted no log record")
        for record in records:
            record.getMessage()  # raises TypeError on an arity mismatch

    def test_foreign_member_is_404_not_403(self):
        """V3: scoping wins over permission, so tenants cannot probe IDs."""
        with mock.patch.object(Controllers, "save", autospec=True):
            other_org = Organizations(name="Other", features=self.features)
            other_org.save()
        with mock.patch("members.models.Zerotier") as zt_cls:
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
            foreign = Members(
                name="Foreign",
                member_id="foreign001",
                network=self.net,
                organization=other_org,
            )
            foreign.save()
        Members.objects.filter(pk=foreign.pk).update(organization=other_org)
        self.client.force_login(self.writer)
        r = self.client.get(reverse("app_member_detail", args=[foreign.member_id]))
        self.assertEqual(r.status_code, 404)

    def _member(self):
        with mock.patch("members.models.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.set_member.return_value = FAKE_MEMBER
            zt.get_member_peers.return_value = FAKE_PEERS
            m = Members(
                name="Editable",
                member_id="editme0001",
                network=self.net,
                ipaddress="10.0.0.9",
            )
            m.save()
        return m

    def test_patch_immutable_member_id_is_400(self):
        m = self._member()
        self.client.force_login(self.writer)
        r = self.client.patch(
            reverse("app_member_detail", args=[m.member_id]),
            json.dumps({"member_id": "other00001"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 400)
        m.refresh_from_db()
        self.assertEqual(m.member_id, "editme0001")

    def test_patch_saves_editable_field(self):
        m = self._member()
        self.client.force_login(self.writer)
        with mock.patch("members.models.Zerotier") as zt_cls:
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
            r = self.client.patch(
                reverse("app_member_detail", args=[m.member_id]),
                json.dumps({"name": "Renamed"}),
                content_type="application/json",
            )
        self.assertEqual(r.status_code, 200)
        m.refresh_from_db()
        self.assertEqual(m.name, "Renamed")

    def test_patch_blank_ipaddress_clears_without_wrong_format(self):
        """Blank IP from the edit form means no IP, not `[""]` (B28)."""
        m = self._member()
        self.client.force_login(self.writer)
        with mock.patch("members.models.Zerotier") as zt_cls:
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
            r = self.client.patch(
                reverse("app_member_detail", args=[m.member_id]),
                json.dumps({"ipaddress": ""}),
                content_type="application/json",
            )
            payload = zt_cls.return_value.set_member.call_args.args[2]
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("ipAssignments", payload)
        m.refresh_from_db()
        self.assertIsNone(m.ipaddress)

    def test_delete_controller_refusal_is_409_then_force_drops(self):
        """V42: force is only meaningful after the refusal, and logs it."""
        m = self._member()
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.delete_member_ex",
            return_value=(500, None),
        ):
            r = self.client.delete(reverse("app_member_detail", args=[m.member_id]))
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.json()["force_available"])
        self.assertTrue(Members.objects.filter(pk=m.pk).exists())

        with self.assertLogs("app.views", level="WARNING"):
            r = self.client.delete(
                reverse("app_member_detail", args=[m.member_id]) + "?force=true"
            )
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Members.objects.filter(pk=m.pk).exists())

    def test_delete_controller_404_is_success(self):
        """V176: a member the controller no longer has is deletable."""
        m = self._member()
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.delete_member_ex",
            return_value=(404, None),
        ):
            r = self.client.delete(reverse("app_member_detail", args=[m.member_id]))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Members.objects.filter(pk=m.pk).exists())

    def test_delete_controller_unreachable_keeps_row(self):
        """V176: a dead controller is not a 404; the row survives."""
        m = self._member()
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.delete_member_ex",
            return_value=(None, None),
        ):
            r = self.client.delete(reverse("app_member_detail", args=[m.member_id]))
        self.assertEqual(r.status_code, 409)
        self.assertTrue(Members.objects.filter(pk=m.pk).exists())

    def test_picker_rejects_failure_dict(self):
        """V44: {'status': 0} must not become a member named 'status'."""
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.list_members_ex",
            return_value=(None, {"status": 0}),
        ):
            r = self.client.get(
                reverse("app_network_controller_members", args=["nwid_w"])
            )
        self.assertEqual(r.status_code, 502)

    def test_picker_lists_only_unadopted(self):
        with mock.patch("members.models.Zerotier") as zt_cls:
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
            Members(name="Known", member_id="known00001", network=self.net).save()
        info = {
            "authorized": True,
            "activeBridge": False,
            "noAutoAssignIps": False,
            "ipAssignments": ["10.0.0.8"],
        }
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.list_members_ex",
            return_value=(200, {"known00001": 1, "fresh00001": 1}),
        ), mock.patch(
            "controllers.backend.Zerotier.get_member_info_ex",
            return_value=(200, info),
        ):
            r = self.client.get(
                reverse("app_network_controller_members", args=["nwid_w"])
            )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(
            r.json(),
            [
                {
                    "member_id": "fresh00001",
                    "authorized": True,
                    "ipaddress": "10.0.0.8",
                    "is_bridge": False,
                }
            ],
        )

    def test_me_permissions_block(self):
        """§C: capability comes from the server, superuser add/edit denied."""
        self.client.force_login(self.admin)
        perms = self.client.get(reverse("app_me")).json()["permissions"]
        self.assertFalse(perms["members_add"])
        self.assertFalse(perms["members_change"])
        self.assertTrue(perms["members_delete"])
        self.assertEqual(perms["reasons"]["add"], "superuser_no_member_write")

        self.client.force_login(self.writer)
        perms = self.client.get(reverse("app_me")).json()["permissions"]
        self.assertTrue(perms["members_add"])
        self.assertTrue(perms["members_change"])
        self.assertTrue(perms["members_delete"])

    # -- Address geocoding (SPEC V48) --

    def _patch_address(self, member, address, geocode=None, geolocation=True):
        """PATCH `{"address": ...}` with the geocoder stubbed out."""
        self.features.geolocation = geolocation
        self.features.save()
        self.client.force_login(self.writer)
        with mock.patch("members.models.Zerotier") as zt_cls, mock.patch(
            "app.views._geocode_address",
            side_effect=geocode or (lambda a: ("Point;POINT(1 2)", None)),
        ) as geo:
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
            r = self.client.patch(
                reverse("app_member_detail", args=[member.member_id]),
                json.dumps({"address": address}),
                content_type="application/json",
            )
        return r, geo

    def test_patch_address_geocodes_before_write(self):
        m = self._member()
        r, geo = self._patch_address(
            m, "Jl. Sudirman", lambda a: ("Sudirman;POINT(106.82 -6.22)", None)
        )
        self.assertEqual(r.status_code, 200)
        geo.assert_called_once_with("Jl. Sudirman")
        m.refresh_from_db()
        self.assertEqual(m.address, "Jl. Sudirman")
        self.assertEqual(m.location, "Sudirman;POINT(106.82 -6.22)")
        self.assertEqual(r.json()["lat"], -6.22)
        self.assertEqual(r.json()["lng"], 106.82)

    def test_patch_address_write_or_reject(self):
        """A geocode failure leaves the stored address and point untouched."""
        m = self._member()
        Members.objects.filter(pk=m.pk).update(
            address="Old", location="Old;POINT(1.0 2.0)"
        )
        r, _geo = self._patch_address(
            m, "Nowhere", lambda a: (None, "address not found (ZERO_RESULTS)")
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(
            r.json()["error"]["address"], ["address not found (ZERO_RESULTS)"]
        )
        m.refresh_from_db()
        self.assertEqual(m.address, "Old")
        self.assertEqual(m.location, "Old;POINT(1.0 2.0)")

    def test_patch_address_denied_without_geolocation_feature(self):
        m = self._member()
        r, geo = self._patch_address(m, "Anywhere", geolocation=False)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(geo.call_count, 0)
        m.refresh_from_db()
        self.assertIsNone(m.address)

    def test_patch_blank_address_clears_location(self):
        m = self._member()
        Members.objects.filter(pk=m.pk).update(
            address="Old", location="Old;POINT(1.0 2.0)"
        )
        r, geo = self._patch_address(m, "   ")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(geo.call_count, 0)
        m.refresh_from_db()
        self.assertIsNone(m.address)
        self.assertIsNone(m.location)

    def test_geocode_without_key_is_rejected(self):
        from app.views import _geocode_address

        with override_settings(GOOGLE_MAPS_GEOCODE_API_KEY=""):
            location, err = _geocode_address("Anywhere")
        self.assertIsNone(location)
        self.assertIn("geocoder not configured", err)

    def test_geocode_preview_returns_numbers(self):
        """V52: the preview endpoint answers with floats, never a POINT string."""
        self.client.force_login(self.writer)
        with mock.patch(
            "app.views._geocode_address",
            return_value=("Monas;POINT(106.82 -6.22)", None),
        ):
            r = self.client.get(reverse("app_geocode"), {"address": "Monas"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"lat": -6.22, "lng": 106.82})

    def test_geocode_preview_rejects_unknown_address(self):
        self.client.force_login(self.writer)
        with mock.patch(
            "app.views._geocode_address",
            return_value=(None, "address not found (ZERO_RESULTS)"),
        ):
            r = self.client.get(reverse("app_geocode"), {"address": "Nowhere"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"], "address not found (ZERO_RESULTS)")

    def test_geocode_preview_requires_login(self):
        r = self.client.get(reverse("app_geocode"), {"address": "Monas"})
        self.assertEqual(r.status_code, 302)

    def test_geocode_preview_requires_address(self):
        self.client.force_login(self.writer)
        r = self.client.get(reverse("app_geocode"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("address", r.json()["error"])

    def test_adopt_honors_ip_and_toggles(self):
        """V134: the four Add-modal fields reach the row unchanged."""
        r, save = self._adopt(
            self.writer, ipaddress="10.0.0.9", is_authorized=True, is_bridge=True
        )
        self.assertEqual(r.status_code, 201)
        row = save.call_args.args[0]
        self.assertEqual(row.ipaddress, "10.0.0.9")
        self.assertTrue(row.is_authorized)
        self.assertTrue(row.is_bridge)

    def test_adopt_ip_outside_cidr_is_400(self):
        r, save = self._adopt(self.writer, ipaddress="10.9.9.9")
        self.assertEqual(r.status_code, 400)
        self.assertIn("ipaddress", r.json()["error"])
        save.assert_not_called()

    def test_adopt_unresolvable_address_creates_nothing(self):
        """V137: write-or-reject - no row for an address that does not resolve."""
        Features.objects.filter(pk=self.features.pk).update(geolocation=True)
        with mock.patch(
            "app.views._geocode_address",
            return_value=(None, "address not found (ZERO_RESULTS)"),
        ):
            r, save = self._adopt(self.writer, address="Nowhere at all")
        self.assertEqual(r.status_code, 400)
        self.assertIn("address not found", r.json()["error"]["address"][0])
        save.assert_not_called()

    def test_adopt_address_without_geolocation_is_403(self):
        """V137: the gate is the server's answer, never a hidden field."""
        with mock.patch("app.views._geocode_address") as geo:
            r, save = self._adopt(self.writer, address="Jl. Sudirman")
        self.assertEqual(r.status_code, 403)
        self.assertIn("GeoLocation", r.json()["error"]["address"][0])
        geo.assert_not_called()
        save.assert_not_called()

    def test_picker_reports_active_bridge(self):
        """V136: the seed must carry the bridge value adoption will apply."""
        info = {
            "authorized": True,
            "activeBridge": True,
            "noAutoAssignIps": False,
            "ipAssignments": ["10.0.0.8"],
        }
        self.client.force_login(self.writer)
        with mock.patch(
            "controllers.backend.Zerotier.list_members_ex",
            return_value=(200, {"fresh00001": 1}),
        ), mock.patch(
            "controllers.backend.Zerotier.get_member_info_ex",
            return_value=(200, info),
        ):
            r = self.client.get(
                reverse("app_network_controller_members", args=["nwid_w"])
            )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()[0]["is_bridge"])


    def test_duplicate_member_id_requires_network_id(self):
        """SPEC V183: a shared member_id is ambiguous until network_id narrows it."""
        second = Networks(
            name="SecondNet",
            controller=self.controller,
            organization=self.org,
            user=self.writer,
            network_id="nwid_w2",
        )
        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt_cls.return_value.add_network.return_value = dict(
                FAKE_NETWORK, nwid="nwid_w2"
            )
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            second.save()
        Networks.objects.filter(pk=second.pk).update(
            ip_address_networks="10.0.1.0/24"
        )
        with mock.patch("members.models.Zerotier") as zt_cls:
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
            first = Members(
                name="Same A",
                member_id="dup0000001",
                network=self.net,
                ipaddress="10.0.0.55",
            )
            first.save()
            twin = Members(
                name="Same B",
                member_id="dup0000001",
                network=second,
                ipaddress="10.0.1.55",
            )
            twin.save()
        self.client.force_login(self.writer)
        r = self.client.get(reverse("app_member_detail", args=["dup0000001"]))
        self.assertEqual(r.status_code, 409)
        self.assertIn("network_id", r.json()["error"])
        r = self.client.get(reverse("app_member_telemetry", args=["dup0000001"]))
        self.assertEqual(r.status_code, 409)

        r = self.client.get(
            reverse("app_member_detail", args=["dup0000001"]),
            {"network_id": "nwid_w2"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["name"], "Same B")
        r = self.client.get(
            reverse("app_member_telemetry", args=["dup0000001"]),
            {"network_id": "nwid_w2"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["member"]["network"]["network_id"], "nwid_w2")


class RemoteAccessTests(TestCase):
    """V58: SPA member list SSH/WEB parity with the admin button helper."""

    @classmethod
    def setUpTestData(cls):
        cls.feat_both = Features.objects.create(
            name="Both", number_of_member=100, ssh=True, web=True
        )
        cls.feat_ssh = Features.objects.create(
            name="SshOnly", number_of_member=100, ssh=True
        )
        with mock.patch.object(Controllers, "save", autospec=True):
            cls.org = Organizations(name="RemoteOrg", features=cls.feat_both)
            cls.org.save()
        with mock.patch(
            "controllers.backend.Zerotier.status", return_value=FAKE_STATUS
        ):
            cls.controller = Controllers(
                name="ctl", uri="http://controller:9993", token="tok"
            )
            cls.controller.save()
        cls.admin = User.objects.create_superuser(
            username="ra-admin", email="a@t.co", password="x", organization=cls.org
        )
        cls.user = User.objects.create_user(
            username="ra-user", email="u@t.co", password="x", organization=cls.org
        )

    def setUp(self):
        self.online = mock.patch.object(
            Members, "is_online", autospec=True, return_value=True
        )
        self.online.start()
        self.addCleanup(self.online.stop)
        with mock.patch.object(
            Controllers, "save", autospec=True
        ), mock.patch("networks.models.Zerotier") as zt_cls, mock.patch(
            "members.models.Zerotier"
        ) as zt_member:
            zt_cls.return_value.list_networks.return_value = []
            zt_cls.return_value.add_network.return_value = dict(
                FAKE_NETWORK, nwid="nwid_r"
            )
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            zt_member.return_value.set_member.return_value = FAKE_MEMBER
            zt_member.return_value.get_member_peers.return_value = FAKE_PEERS
            self.net = Networks(
                name="RemoteNet",
                controller=self.controller,
                organization=self.org,
                user=self.user,
                network_id="nwid_r",
            )
            self.net.save()
            self.member = Members(
                name="Node", member_id="node0001", network=self.net
            )
            self.member.save()
        from mqtt.models import Mqtt

        Mqtt(member_id="node0001", serialnumber="BackOne2026 (60beb40956f7)").save()


    def _rows(self, user):
        self.client.force_login(user)
        return self.client.get(reverse("app_members")).json()["rows"]

    def _join_group(self):
        from django.contrib.auth.models import Group

        self.user.groups.add(Group.objects.create(name="RemoteAccess"))

    def test_denied_user_gets_no_urls(self):
        """No RemoteAccess group: absent, not disabled."""
        row = self._rows(self.user)[0]
        self.assertIsNone(row["ssh_url"])
        self.assertIsNone(row["web_url"])

    def test_group_member_gets_both_urls(self):
        self._join_group()
        row = self._rows(self.user)[0]
        self.assertEqual(
            row["ssh_url"], "https://remote.manage.backone.cloud/rtty/60beb40956f7"
        )
        self.assertEqual(
            row["web_url"],
            "https://remote.manage.backone.cloud/web/60beb40956f7/http/127.0.0.1:80/",
        )

    def test_feature_flag_gates_each_button(self):
        self.org.features = self.feat_ssh
        self.org.save()
        self._join_group()
        row = self._rows(self.user)[0]
        self.assertTrue(row["ssh_url"])
        self.assertIsNone(row["web_url"])

    def test_superuser_bypasses_feature_flags(self):
        self.org.features = Features.objects.create(name="None", number_of_member=100)
        self.org.save()
        row = self._rows(self.admin)[0]
        self.assertTrue(row["ssh_url"])
        self.assertTrue(row["web_url"])

    def test_offline_member_gets_no_urls(self):
        self._join_group()
        self.online.stop()
        with mock.patch.object(Members, "is_online", return_value=False):
            row = self._rows(self.user)[0]
        self.assertIsNone(row["ssh_url"])
        self.assertIsNone(row["web_url"])

    def _detail(self, user):
        self.client.force_login(user)
        return self.client.get(
            reverse("app_member_telemetry", args=["node0001"])
        ).json()["member"]

    def test_detail_urls_match_the_list_for_every_gate(self):
        """V145: the detail buttons answer exactly where the list row does."""
        self._join_group()
        row = self._rows(self.user)[0]
        detail = self._detail(self.user)
        self.assertEqual(detail["ssh_url"], row["ssh_url"])
        self.assertEqual(detail["web_url"], row["web_url"])

    def test_detail_urls_absent_without_the_group(self):
        detail = self._detail(self.user)
        self.assertIsNone(detail["ssh_url"])
        self.assertIsNone(detail["web_url"])

    def test_remote_urls_read_live_serial_when_mqtt_row_missing(self):
        """V58: serial comes from live message (Redis), not only Mqtt row."""
        from mqtt.models import Mqtt

        Mqtt.objects.all().delete()
        self._join_group()
        with mock.patch(
            "members.models.get_msg_by_index",
            return_value="BackOne2026 (60beb40956f7)",
        ):
            row = self._rows(self.user)[0]
        self.assertEqual(
            row["ssh_url"], "https://remote.manage.backone.cloud/rtty/60beb40956f7"
        )
        self.assertEqual(
            row["web_url"],
            "https://remote.manage.backone.cloud/web/60beb40956f7/http/127.0.0.1:80/",
        )

    def test_remote_id_extracts_parenthesised_hex_and_keeps_bare_ids(self):
        from app.views import _remote_id

        self.assertEqual(_remote_id("BackOne2026 (60beb40956f7)"), "60beb40956f7")
        self.assertEqual(_remote_id(" 60beb40956f7 "), "60beb40956f7")
        self.assertEqual(_remote_id("BackOne-60beb429c2d6"), "BackOne-60beb429c2d6")
        self.assertEqual(_remote_id(""), "")
        self.assertEqual(_remote_id(None), "")


class MqttListApiTests(TestCase):
    """SPEC V59, V60: read-only telemetry list, scoped, freshness not presence."""

    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth.models import Permission

        cls.features = Features.objects.create(name="Telemetry", number_of_member=10)
        with mock.patch.object(Controllers, "save", autospec=True):
            cls.org = Organizations(name="TelemetryOrg", features=cls.features)
            cls.org.save()
            cls.other = Organizations(name="OtherOrg", features=cls.features)
            cls.other.save()
        with mock.patch(
            "controllers.backend.Zerotier.status", return_value=FAKE_STATUS
        ):
            cls.controller = Controllers(
                name="ctl", uri="http://controller:9993", token="tok"
            )
            cls.controller.save()
        cls.user = User.objects.create_user(
            username="mq-user", email="m@t.co", password="x", organization=cls.org
        )
        # V124: the list is gated on mqtt.view_mqtt.
        cls.user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="mqtt", codename="view_mqtt"
            )
        )
        cls.viewer_only = User.objects.create_user(
            username="mq-viewer", email="v@t.co", password="x", organization=cls.org
        )

    def setUp(self):
        from mqtt.models import Mqtt

        with mock.patch.object(
            Controllers, "save", autospec=True
        ), mock.patch("networks.models.Zerotier") as zt_cls, mock.patch(
            "members.models.Zerotier"
        ) as zt_member:
            zt = zt_cls.return_value
            zt.list_networks.return_value = []
            zt.add_network.return_value = dict(FAKE_NETWORK, nwid="nwid_m")
            zt.get_network_info.return_value = FAKE_NETWORK
            zt.set_network.return_value = FAKE_NETWORK
            zt_member.return_value.set_member.return_value = FAKE_MEMBER
            zt_member.return_value.get_member_peers.return_value = FAKE_PEERS
            self.net = Networks(
                name="TelemetryNet",
                controller=self.controller,
                organization=self.org,
                user=self.user,
                network_id="nwid_m",
            )
            self.net.save()
            self.member = Members(name="Node A", member_id="node-a", network=self.net)
            self.member.save()

        # Mqtt.save() takes no kwargs, so build each row before saving.
        Mqtt(member_id="node-a", hostname="host-a", ipaddress="10.0.0.5").save()
        # Orphan: no Members row anywhere, so the scope must drop it.
        Mqtt(member_id="node-orphan", hostname="host-x").save()

    def _body(self, user=None, **params):
        self.client.force_login(user or self.user)
        return self.client.get(reverse("app_mqtt"), params).json()

    def _rows(self, user=None, **params):
        return self._body(user, **params)["rows"]

    def test_row_carries_network_id_and_drops_it_when_ambiguous(self):
        """SPEC V183: the MQTT row names its network, or null when shared."""
        rows = self._rows()
        row = next(r for r in rows if r["member_id"] == "node-a")
        self.assertEqual(row["network_id"], "nwid_m")

        with mock.patch("members.models.Zerotier") as zt_member:
            zt_member.return_value.set_member.return_value = FAKE_MEMBER
            zt_member.return_value.get_member_peers.return_value = FAKE_PEERS
            other = Networks(
                name="OtherTelemetryNet",
                controller=self.controller,
                organization=self.org,
                user=self.user,
                network_id="nwid_m2",
            )
            with mock.patch("networks.models.Zerotier") as zt_cls:
                zt_cls.return_value.add_network.return_value = dict(
                    FAKE_NETWORK, nwid="nwid_m2"
                )
                zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
                zt_cls.return_value.set_network.return_value = FAKE_NETWORK
                other.save()
            twin = Members(
                name="Node A twin",
                member_id="node-a",
                network=other,
                ipaddress="10.0.0.6",
            )
            twin.save()
        rows = self._rows()
        row = next(r for r in rows if r["member_id"] == "node-a")
        self.assertIsNone(row["network_id"])

    def test_requires_login(self):
        res = self.client.get(reverse("app_mqtt"))
        self.assertEqual(res.status_code, 302)

    def test_denied_without_view_mqtt(self):
        """V124: a member viewer without mqtt.view_mqtt gets 403, not rows."""
        self.client.force_login(self.viewer_only)
        res = self.client.get(reverse("app_mqtt"))
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json(), {"error": "forbidden"})

    def test_foreign_org_and_orphan_rows_are_absent(self):
        from mqtt.models import Mqtt

        with mock.patch.object(
            Members, "is_online", autospec=True, return_value=True
        ), mock.patch("members.models.Zerotier") as zt_member:
            zt_member.return_value.set_member.return_value = FAKE_MEMBER
            zt_member.return_value.get_member_peers.return_value = FAKE_PEERS
            foreign = Members(
                name="Foreign", member_id="node-foreign", network=self.net
            )
            foreign.save()
            # Members.save() derives organization from the network, so move the
            # row with .update() to keep save() side effects out of the fixture.
            Members.objects.filter(pk=foreign.pk).update(organization=self.other)
            Mqtt(member_id="node-foreign", hostname="host-f").save()
        self.assertEqual([r["member_id"] for r in self._rows()], ["node-a"])

    def test_admin_listing_matches_endpoint_scope(self):
        """V127: Wagtail MQTT snippet listing uses the same member scope."""
        from types import SimpleNamespace

        from mqtt.models import Mqtt
        from mqtt.wagtail_hooks import MqttAdmin

        self.assertEqual(Mqtt.objects.count(), 2)
        request = SimpleNamespace(user=self.user)
        self.assertEqual(
            [m.member_id for m in MqttAdmin().get_queryset(request)],
            ["node-a"],
        )
        superuser = User.objects.create_superuser(username="root", password="x")
        self.assertEqual(
            MqttAdmin().get_queryset(SimpleNamespace(user=superuser)).count(), 2
        )

    def test_freshness_uses_elapsed_time_and_has_no_presence_key(self):
        from datetime import timedelta

        from django.utils import timezone

        from mqtt.models import Mqtt

        row = self._rows()[0]
        self.assertTrue(row["is_fresh"])
        self.assertEqual(row["name"], "Node A")
        self.assertNotIn("is_online", row)

        # auto_now rewrites updated_at on save(), so staleness needs .update().
        Mqtt.objects.filter(member_id="node-a").update(
            updated_at=timezone.now() - timedelta(days=3)
        )
        self.assertFalse(self._rows()[0]["is_fresh"])

    def test_whole_day_stale_row_is_not_fresh(self):
        """V60: elapsed time, never `timedelta.seconds` modulo a day."""
        from datetime import timedelta

        from django.utils import timezone

        from mqtt.models import Mqtt

        Mqtt.objects.filter(member_id="node-a").update(
            updated_at=timezone.now() - timedelta(days=1, seconds=60)
        )
        self.assertFalse(self._rows()[0]["is_fresh"])

    def test_payload_is_one_shape_with_page_keys(self):
        """V174: never a bare array; the four keys are always present."""
        body = self._body()
        self.assertEqual(sorted(body), ["page", "page_size", "rows", "total"])
        self.assertEqual(body["page"], 1)
        self.assertEqual(body["page_size"], 50)
        self.assertEqual(body["total"], 1)

    def test_page_size_bounds_and_out_of_range_page(self):
        """V152/V172: junk reads the default, above 200 clips, past-end page is
        an empty row list with the true total rather than a 404."""
        self.assertEqual(self._body(page_size="junk")["page_size"], 50)
        self.assertEqual(self._body(page_size="0")["page_size"], 50)
        self.assertEqual(self._body(page_size="-4")["page_size"], 50)
        self.assertEqual(self._body(page_size="9999")["page_size"], 200)
        self.assertEqual(self._body(page="0")["page"], 1)
        past_end = self._body(page="9")
        self.assertEqual(past_end["rows"], [])
        self.assertEqual(past_end["total"], 1)

    def test_search_filters_total_and_rows_together(self):
        """V172: `q` runs in SQL over member name plus the Mqtt columns, and
        `total` counts the same filtered set (V149)."""
        self.assertEqual(len(self._rows(q="Node A")), 1)  # Members.name
        self.assertEqual(len(self._rows(q="node-a")), 1)  # Mqtt.member_id
        self.assertEqual(len(self._rows(q="host-a")), 1)  # Mqtt.hostname
        self.assertEqual(len(self._rows(q="10.0.0")), 1)  # Mqtt.ipaddress
        miss = self._body(q="nothing-matches")
        self.assertEqual(miss["rows"], [])
        self.assertEqual(miss["total"], 0)

    def test_blank_search_reads_as_no_filter(self):
        """V174: whitespace-only `q` is not a match against nothing."""
        for blank in ("", "   "):
            self.assertEqual(self._body(q=blank)["total"], 1)

    def test_paging_visits_every_row_once(self):
        """V172/V173: paging reaches every snapshot, no duplicate and no gap."""
        from mqtt.models import Mqtt

        with mock.patch.object(
            Members, "is_online", autospec=True, return_value=True
        ), mock.patch("members.models.Zerotier") as zt_member:
            zt_member.return_value.set_member.return_value = FAKE_MEMBER
            zt_member.return_value.get_member_peers.return_value = FAKE_PEERS
            Members(
                name="Older Node", member_id="node-b", network=self.net
            ).save()
            Mqtt(member_id="node-b", hostname="host-b").save()

        seen = []
        page = 1
        while True:
            body = self._body(page=str(page), page_size="1")
            if not body["rows"]:
                break
            seen.extend(r["member_id"] for r in body["rows"])
            page += 1
        self.assertEqual(sorted(seen), ["node-a", "node-b"])
        self.assertEqual(len(seen), len(set(seen)))


class NetworkRulesFeatureGateTests(TestCase):
    """§C: `Features.network_rules` gates the rule set; superuser bypasses it."""

    @classmethod
    def setUpTestData(cls):
        cls.off = Features.objects.create(name="Off", network_rules=False)
        cls.on = Features.objects.create(name="On", network_rules=True)

        def make_org(name, features):
            with mock.patch.object(Controllers, "save", autospec=True):
                org = Organizations(name=name, features=features)
                org.save()
            return org

        cls.org_off = make_org("OrgOff", cls.off)
        cls.org_on = make_org("OrgOn", cls.on)

        with mock.patch(
            "controllers.backend.Zerotier.status", return_value=FAKE_STATUS
        ):
            cls.controller = Controllers(
                name="ctl", uri="http://controller:9993", token="tok"
            )
            cls.controller.save()

        cls.u_off = User.objects.create_user(
            username="uoff", email="off@t.co", password="x", organization=cls.org_off
        )
        cls.u_on = User.objects.create_user(
            username="uon", email="on@t.co", password="x", organization=cls.org_on
        )
        cls.root = User.objects.create_superuser(
            username="root2", email="root2@t.co", password="x", organization=cls.org_off
        )

    def make_net(self, name, org, owner):
        """Create a network; the post_save signal makes its rule set, so stub the
        Node compile + controller push the rule set's save() would perform."""
        with mock.patch.object(
            Controllers, "save", autospec=True
        ), mock.patch(
            "networks.models.Zerotier"
        ) as zt_cls, mock.patch(
            "networks.models.subprocess.run"
        ) as run:
            zt = zt_cls.return_value
            zt.list_networks.return_value = []
            zt.add_network.return_value = dict(FAKE_NETWORK, nwid=f"nwid_{name}")
            zt.get_network_info.return_value = FAKE_NETWORK
            zt.set_network.return_value = FAKE_NETWORK
            run.return_value = mock.Mock(stdout=b'{"config": {"rules": []}}')
            net = Networks(
                name=name,
                controller=self.controller,
                organization=org,
                user=owner,
                network_id=f"nwid_{name}",
            )
            net.save()
            return net

    def test_feature_off_returns_403_without_leaking_existence(self):
        self.make_net("Off", self.org_off, self.u_off)
        self.client.force_login(self.u_off)
        r = self.client.get(reverse("app_network_rules", args=["nwid_Off"]))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["rule"], "feature_network_rules")
        # Same answer for a network_id that does not exist: no existence leak.
        r = self.client.get(reverse("app_network_rules", args=["nwid_missing"]))
        self.assertEqual(r.status_code, 403)

    def test_feature_on_returns_rule_set(self):
        self.make_net("On", self.org_on, self.u_on)
        self.client.force_login(self.u_on)
        r = self.client.get(reverse("app_network_rules", args=["nwid_On"]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["network_id"], "nwid_On")

    def test_superuser_bypasses_the_feature_flag(self):
        self.make_net("Off", self.org_off, self.u_off)
        self.client.force_login(self.root)
        r = self.client.get(reverse("app_network_rules", args=["nwid_Off"]))
        self.assertEqual(r.status_code, 200)

    def test_me_reports_effective_network_rules(self):
        self.client.force_login(self.u_off)
        self.assertFalse(self.client.get(reverse("app_me")).json()["features"]["network_rules"])
        self.client.force_login(self.u_on)
        self.assertTrue(self.client.get(reverse("app_me")).json()["features"]["network_rules"])
        self.client.force_login(self.root)
        self.assertTrue(self.client.get(reverse("app_me")).json()["features"]["network_rules"])


class NetworkRulesModeTests(TestCase):
    """SPEC T41/T42/T43: templated regeneration, validate endpoint, V65 guard."""

    @classmethod
    def setUpTestData(cls):
        cls.features = Features.objects.create(name="RulesOn", network_rules=True)
        with mock.patch.object(Controllers, "save", autospec=True):
            cls.org = Organizations(name="RulesOrg", features=cls.features)
            cls.org.save()
        with mock.patch("controllers.backend.Zerotier.status", return_value=FAKE_STATUS):
            cls.controller = Controllers(name="ctl", uri="http://c:9993", token="tok")
            cls.controller.save()
        cls.user = User.objects.create_user(
            username="rules", email="rules@t.co", password="x", organization=cls.org
        )
        from django.contrib.auth.models import Permission

        cls.user.user_permissions.add(
            *Permission.objects.filter(
                codename__in=["change_networkrules", "add_networks"]
            )
        )
        cls.net = cls.make_net("Net")

    @classmethod
    def make_net(cls, name):
        nwid = f"nwid_{name}"
        with mock.patch("controllers.backend.Zerotier.status", return_value=FAKE_STATUS), \
             mock.patch("controllers.backend.Zerotier.add_network",
                        return_value=dict(FAKE_NETWORK, nwid=nwid)), \
             mock.patch("controllers.backend.Zerotier.get_network_info",
                        return_value=dict(FAKE_NETWORK, nwid=nwid)), \
             mock.patch("controllers.backend.Zerotier.set_network",
                        return_value=FAKE_NETWORK), \
             mock.patch("controllers.backend.Zerotier.get_member_info",
                        return_value=dict(FAKE_MEMBER, ipAssignments=[])), \
             mock.patch("controllers.backend.Zerotier.set_member",
                        return_value=dict(FAKE_MEMBER)):
            net = Networks(
                name=name,
                controller=cls.controller,
                organization=cls.org,
                user=cls.user,
                network_id=nwid,
            )
            net.save()
            return net

    def _member(self, member_id):
        with mock.patch("members.models.Zerotier") as zt:
            zt.return_value.set_member.return_value = FAKE_MEMBER
            zt.return_value.get_member_peers.return_value = FAKE_PEERS
            m = Members(
                network=self.net, member_id=member_id, name=member_id,
                user=self.user, organization=self.org,
            )
            m.save()
        return m

    def setUp(self):
        self.client.force_login(self.user)
        self.url = reverse("app_network_rules", args=[self.net.network_id])
        self.validate_url = reverse("app_network_rules_validate", args=[self.net.network_id])
        patchers = [
            mock.patch("controllers.backend.Zerotier"),
            mock.patch("networks.models.Zerotier"),
            mock.patch("members.models.Zerotier"),
        ]
        mocks = []
        for p in patchers:
            mocks.append(p.start())
            self.addCleanup(p.stop)
        for zt_cls in mocks:
            zt_cls.return_value.status.return_value = FAKE_STATUS
            zt_cls.return_value.get_node_id.return_value = FAKE_STATUS["address"]
            zt_cls.return_value.add_network.return_value = dict(
                FAKE_NETWORK, nwid=self.net.network_id
            )
            zt_cls.return_value.get_network_info.return_value = dict(
                FAKE_NETWORK, nwid=self.net.network_id, routes=[]
            )
            zt_cls.return_value.list_networks.return_value = [self.net.network_id]
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            zt_cls.return_value.get_member_info.return_value = dict(
                FAKE_MEMBER, ipAssignments=[]
            )
            zt_cls.return_value.set_member.return_value = FAKE_MEMBER
            zt_cls.return_value.get_member_peers.return_value = FAKE_PEERS
        self.set_network = mocks[1].return_value.set_network
        p = mock.patch("networks.permissions.is_license_valid", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def put(self, **body):
        r = self.client.put(
            self.url, data=json.dumps(body), content_type="application/json"
        )
        return r, self.set_network

    def test_templated_put_regenerates_and_ignores_submitted_text(self):
        r, _ = self.put(mode="templated", rules_definition="accept;",
                        template_config={"enabled": True, "protocols": ["http"]})
        self.assertEqual(r.status_code, 200, r.content.decode())
        body = r.json()
        self.assertIn("dport 80", body["rules_definition"])
        self.assertIn("sport 80", body["rules_definition"])
        self.assertEqual(body["mode"], "templated")

    def test_templated_put_with_no_text_is_accepted(self):
        """The `Required.` guard is custom-mode only (T41)."""
        r, _ = self.put(mode="templated", template_config={"enabled": True, "protocols": ["ssh"]})
        self.assertEqual(r.status_code, 200, r.content.decode())

    def test_enabled_false_stores_the_default(self):
        r, _ = self.put(mode="templated", template_config={"enabled": False})
        self.assertEqual(r.status_code, 200)
        self.assertIn("not ethertype 0x0800", r.json()["rules_definition"])

    def test_mode_round_trip_preserves_template_config(self):
        cfg = {"enabled": True, "protocols": ["http"]}
        self.put(mode="templated", template_config=cfg)
        r, _ = self.put(mode="custom", rules_definition="accept;")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["template_config"], cfg)
        self.assertEqual(r.json()["rules_definition"], "accept;")

    def test_rejects_member_from_another_network(self):
        r, set_network = self.put(
            mode="templated",
            template_config={"enabled": True, "protocols": ["http"],
                             "excluded_members": ["aabbccddee"]},
        )
        self.assertEqual(r.status_code, 400)
        set_network.assert_not_called()

    def test_rejects_non_hex_member_id(self):
        r, _ = self.put(
            mode="templated",
            template_config={"enabled": True, "protocols": ["http"],
                             "excluded_members": ["xxxxxxxxxx"]},
        )
        self.assertEqual(r.status_code, 400)

    def test_validate_reports_line_and_column(self):
        r = self.client.post(
            self.validate_url,
            data=json.dumps({"mode": "custom", "rules_definition": "accept\n\tztsrc abc\n;\n"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["line"], 2)
        self.assertIsNotNone(body["column"])

    def test_validate_never_writes_or_pushes(self):
        self.set_network.reset_mock()
        r = self.client.post(
            self.validate_url,
            data=json.dumps({"mode": "custom", "rules_definition": "accept;"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        self.set_network.assert_not_called()

    def test_validate_compiles_the_regenerated_templated_script(self):
        member = self._member("0f1aacfd68")
        r = self.client.post(
            self.validate_url,
            data=json.dumps({
                "mode": "templated",
                "template_config": {"enabled": True, "protocols": ["http"],
                                    "excluded_members": [member.member_id]},
            }),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertGreater(body["count"], 0)

    def test_validate_403_before_lookup_when_flag_off(self):
        off = Features.objects.create(name="RulesOff", network_rules=False)
        with mock.patch.object(Controllers, "save", autospec=True):
            org_off = Organizations(name="RulesOrgOff", features=off)
            org_off.save()
        u = User.objects.create_user(
            username="roff", email="roff@t.co", password="x", organization=org_off
        )
        self.client.force_login(u)
        r = self.client.post(
            reverse("app_network_rules_validate", args=["nwid_missing"]),
            data="{}", content_type="application/json",
        )
        self.assertEqual(r.status_code, 403)

    def test_cheatsheet_comes_from_the_compiler_tables(self):
        body = self.client.get(reverse("app_rules_cheatsheet")).json()
        self.assertIn("accept", body["actions"])
        self.assertIn("drop", body["actions"])
        keywords = {row["keyword"]: row["args"] for row in body["matches"]}
        # Counts are the compiler's, not a re-listed grammar.
        self.assertEqual(keywords["iptos"], 2)
        self.assertEqual(keywords["ztsrc"], 1)
        self.assertIn("ipv6", body["ethertypes"])
        self.assertIn("icmp6", body["ip_protocols"])
        self.assertEqual(body["clauses"], ["and", "not", "or", "xor"])


class LicenseApiTests(TestCase):
    """SPEC §V75/§V76: license writes are superuser-only, validation is `check_license`'s."""

    @classmethod
    def setUpTestData(cls):
        cls.org = Organizations(name="LicOrg")
        cls.org.save()
        # `Licenses.save()` takes no kwargs, so `.objects.create()` is unusable.
        cls.lic = Licenses(
            organization=cls.org,
            node_id="abcdef1234567890",
            license_string="LICENSE-CODE",
            is_block_rule=True,
        )
        cls.lic.save()
        cls.root = User.objects.create_superuser(
            username="licroot", email="lr@t.co", password="x"
        )
        cls.plain = User.objects.create_user(
            username="licplain", email="lp@t.co", password="x"
        )

    def _upload(self, payload: dict | str):
        body = (
            payload
            if isinstance(payload, str)
            else base64.b64encode(json.dumps(payload).encode()).decode()
        )
        f = SimpleUploadedFile("l.lic", body.encode(), content_type="application/octet-stream")
        return self.client.post(reverse("app_license_upload"), {"file": f})

    def test_upload_rejects_non_superuser(self):
        self.client.force_login(self.plain)
        r = self._upload({"node_id": "x"})
        self.assertEqual(r.status_code, 403)

    def test_upload_rejects_undecodable_file(self):
        self.client.force_login(self.root)
        self.assertEqual(self._upload("!!!not base64!!!").status_code, 400)

    def test_upload_reports_validator_verdict(self):
        self.client.force_login(self.root)
        with mock.patch("app.views.check_license", return_value={"status": 0, "msg": "License is NOT VALID"}) as cl:
            r = self._upload({"node_id": "abc", "uuid": "u", "token": "dA==", "license_code": "c", "is_block_rule": 1, "features": {}})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json(), {"status": 0, "msg": "License is NOT VALID"})
        # The validator receives the decoded JSON verbatim - no re-shaping here.
        self.assertEqual(cl.call_args.args[0]["license_code"], "c")

    def test_upload_rejects_missing_file(self):
        self.client.force_login(self.root)
        self.assertEqual(self.client.post(reverse("app_license_upload")).status_code, 400)

    def test_delete_removes_license_and_is_superuser_only(self):
        self.client.force_login(self.plain)
        self.assertEqual(
            self.client.delete(reverse("app_license_detail", args=[self.lic.id])).status_code, 403
        )
        self.client.force_login(self.root)
        r = self.client.delete(reverse("app_license_detail", args=[self.lic.id]))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Licenses.objects.filter(id=self.lic.id).exists())

    def test_delete_unknown_is_404(self):
        self.client.force_login(self.root)
        self.assertEqual(
            self.client.delete(reverse("app_license_detail", args=[999999])).status_code, 404
        )

    def test_download_emits_decodable_lic(self):
        self.client.force_login(self.root)
        r = self.client.get(reverse("app_license_download", args=[self.lic.id]))
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r["Content-Disposition"])
        payload = json.loads(base64.b64decode(r.content).decode())
        self.assertEqual(payload["node_id"], self.lic.node_id)
        self.assertEqual(payload["license_code"], "LICENSE-CODE")
        self.assertEqual(payload["uuid"], str(self.org.uuid))
        # The RSA private key never leaves the server.
        self.assertNotIn("license_key", payload)

    def test_list_reports_verdict_per_row(self):
        """V77: the row carries `check_license()`'s own verdict, not a re-derivation."""
        import rsa
        from datetime import datetime, timedelta
        from django.utils import timezone

        pub, priv = rsa.newkeys(2048)
        valid_until = timezone.now() + timedelta(days=30)
        payload = {
            "node_id": self.lic.node_id,
            "organization_uuid": str(self.org.uuid),
            "controller_token": self.lic.get_controller_token(),
            "valid_until": valid_until.strftime("%Y-%m-%d %H:%M:%S%z"),
        }
        self.lic.license_key = base64.b64encode(priv.save_pkcs1()).decode()
        self.lic.license_string = base64.b64encode(
            rsa.encrypt(json.dumps(payload).encode(), pub)
        ).decode()
        self.lic.license_features = json.dumps(
            {"name": f"Enterprise/{self.org.uuid}", "uuid": str(self.org.uuid)}
        )
        self.lic.save()

        self.client.force_login(self.root)
        rows = {r["id"]: r for r in self.client.get(reverse("app_licenses")).json()}

        valid, until, msg = self.lic.check_license()
        row = rows[self.lic.id]
        self.assertTrue(valid)
        self.assertEqual(row["valid"], valid)
        self.assertEqual(row["status_msg"], msg)
        self.assertEqual(datetime.fromisoformat(row["valid_until"]), until)
        self.assertEqual(row["organization_name"], self.org.name)
        # The uuid column already says it; the raw string stays in the tooltip field.
        self.assertEqual(row["features_name"], "Enterprise")
        self.assertIn(str(self.org.uuid), row["license_features"])

    def test_list_verdict_null_when_undecryptable(self):
        """V77: an undecryptable row reports null `valid_until` plus the reason."""
        self.client.force_login(self.root)
        rows = {r["id"]: r for r in self.client.get(reverse("app_licenses")).json()}
        row = rows[self.lic.id]
        self.assertFalse(row["valid"])
        self.assertIsNone(row["valid_until"])
        self.assertTrue(row["status_msg"])


class MonitorMenuApiTests(TestCase):
    """SPEC V78/V79: shared item vocabulary behind superuser writes, solved-only history."""

    @classmethod
    def setUpTestData(cls):
        cls.features = Features.objects.create(
            name="Mon", number_of_member=10, is_nms=True
        )

        def make_org(name, no_org=False):
            org = Organizations(name=name, features=cls.features, is_no_org=no_org)
            org.save()
            return org

        cls.org_a = make_org("MonA")
        cls.org_b = make_org("MonB")
        cls.org_no = make_org("MonNo", no_org=True)
        with mock.patch("controllers.backend.Zerotier.status", return_value=FAKE_STATUS):
            cls.controller = Controllers(
                name="monctl", uri="http://controller:9993", token="tok"
            )
            cls.controller.save()
        cls.root = User.objects.create_superuser(
            username="monroot", email="mr@t.co", password="x"
        )
        cls.u_a = User.objects.create_user(
            username="mon-a", email="ma@t.co", password="x", organization=cls.org_a
        )
        cls.u_b = User.objects.create_user(
            username="mon-b", email="mb@t.co", password="x", organization=cls.org_b
        )
        cls.u_no = User.objects.create_user(
            username="mon-no", email="mn@t.co", password="x", organization=cls.org_no
        )
        cls.item = MonitorItems(name="CPU", item_id="cpu_usage")
        cls.item.save()

    def make_net(self, name, org, owner):
        with mock.patch.object(
            Controllers, "save", autospec=True
        ), mock.patch("networks.models.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.list_networks.return_value = []
            zt.add_network.return_value = dict(FAKE_NETWORK, nwid=f"nwid_{name}")
            zt.get_network_info.return_value = FAKE_NETWORK
            zt.set_network.return_value = FAKE_NETWORK
            net = Networks(
                name=name,
                controller=self.controller,
                organization=org,
                user=owner,
                network_id=f"nwid_{name}",
            )
            net.save()
            return net

    def make_member(self, member_id, name, net):
        with mock.patch.object(
            Controllers, "save", autospec=True
        ), mock.patch("members.models.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.set_member.return_value = FAKE_MEMBER
            zt.get_member_peers.return_value = FAKE_PEERS
            member = Members(name=name, member_id=member_id, network=net)
            member.save()
            return member

    def make_rule(self, name, org, user, item=None):
        rule = MonitorRules(name=name, item=item or self.item, organization=org, user=user)
        rule.save()
        return rule

    def make_problem(self, member, rule, is_done):
        problem = MemberProblems(member=member, problem=rule, is_done=is_done)
        problem.save()
        return problem

    # ── items: global read, superuser-only write ──

    def test_items_readable_by_plain_user(self):
        """V78: the keyword vocabulary must resolve for every tenant."""
        self.client.force_login(self.u_b)
        r = self.client.get(reverse("app_monitor_items"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("cpu_usage", [i["item_id"] for i in r.json()])

    def test_items_create_requires_superuser(self):
        self.client.force_login(self.u_a)
        r = self.client.post(
            reverse("app_monitor_items"),
            data=json.dumps({"name": "Memory", "item_id": "memory_usage"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403)
        self.assertFalse(MonitorItems.objects.filter(item_id="memory_usage").exists())

    def test_items_create_rejects_duplicate_keyword(self):
        self.client.force_login(self.root)
        r = self.client.post(
            reverse("app_monitor_items"),
            data=json.dumps({"name": "Dup", "item_id": "CPU_Usage"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("item_id", r.json()["error"])

    def test_items_create_lowercases_keyword(self):
        self.client.force_login(self.root)
        r = self.client.post(
            reverse("app_monitor_items"),
            data=json.dumps({"name": "Memory", "item_id": " Memory_Usage "}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["item_id"], "memory_usage")

    def test_items_delete_blocked_while_referenced(self):
        """V78: `MonitorRules.item` is SET_NULL, so a referenced delete is refused."""
        self.make_rule("High CPU", self.org_a, self.u_a)
        self.client.force_login(self.root)
        r = self.client.delete(reverse("app_monitor_items_detail", args=[self.item.id]))
        self.assertEqual(r.status_code, 400)
        self.assertIn("rule", r.json()["error"])
        self.assertTrue(MonitorItems.objects.filter(id=self.item.id).exists())

    def test_items_delete_allowed_once_unreferenced(self):
        self.client.force_login(self.root)
        r = self.client.delete(reverse("app_monitor_items_detail", args=[self.item.id]))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(MonitorItems.objects.filter(id=self.item.id).exists())

    def test_items_write_denied_for_plain_user(self):
        self.client.force_login(self.u_a)
        r = self.client.delete(reverse("app_monitor_items_detail", args=[self.item.id]))
        self.assertEqual(r.status_code, 403)
        self.assertTrue(MonitorItems.objects.filter(id=self.item.id).exists())

    # ── creates carry the session owner + org before full_clean() ──

    def test_rule_create_sets_owner_and_org(self):
        """`user`/`organization` are blank=null but full_clean() rejects None."""
        self.client.force_login(self.u_a)
        r = self.client.post(
            reverse("app_monitor_rules"),
            data=json.dumps(
                {"name": "Disk", "item_id": "cpu_usage", "item_threshold": 90}
            ),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        rule = MonitorRules.objects.get(name="Disk")
        self.assertEqual(rule.organization, self.org_a)
        self.assertEqual(rule.user, self.u_a)
        self.assertEqual(r.json()["item_threshold"], 90)

    def test_operational_time_create_sets_owner_and_org(self):
        net = self.make_net("ot", self.org_a, self.u_a)
        self.client.force_login(self.u_a)
        r = self.client.post(
            reverse("app_operational_times"),
            data=json.dumps({"network_id": net.network_id}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        ot = OperationalTime.objects.get(network=net)
        self.assertEqual(ot.organization, self.org_a)
        self.assertEqual(ot.user, self.u_a)
    # ── history: solved only, org-scoped ──

    def test_history_returns_only_solved_problems(self):
        net = self.make_net("hist", self.org_a, self.u_a)
        member = self.make_member("node-h1", "Node H1", net)
        rule = self.make_rule("High CPU", self.org_a, self.u_a)
        self.make_problem(member, rule, is_done=False)
        self.make_problem(member, rule, is_done=True)

        self.client.force_login(self.u_a)
        data = self.client.get(reverse("app_monitor_history")).json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["problem"], "High CPU")
        self.assertEqual(data[0]["member"]["member_id"], "node-h1")
        self.assertIsNotNone(data[0]["end_at"])

    def test_history_isolated_between_orgs(self):
        net_a = self.make_net("ha", self.org_a, self.u_a)
        net_b = self.make_net("hb", self.org_b, self.u_b)
        rule_a = self.make_rule("Rule A", self.org_a, self.u_a)
        rule_b = self.make_rule("Rule B", self.org_b, self.u_b)
        self.make_problem(self.make_member("node-ha", "Node HA", net_a), rule_a, True)
        self.make_problem(self.make_member("node-hb", "Node HB", net_b), rule_b, True)

        self.client.force_login(self.u_a)
        data = self.client.get(reverse("app_monitor_history")).json()
        self.assertEqual([p["problem"] for p in data], ["Rule A"])

        self.client.force_login(self.root)
        data = self.client.get(reverse("app_monitor_history")).json()
        self.assertEqual(sorted(p["problem"] for p in data), ["Rule A", "Rule B"])

    def test_history_is_user_scoped_for_no_org(self):
        net_a = self.make_net("hn", self.org_a, self.u_a)
        rule_a = self.make_rule("Rule A", self.org_a, self.u_a)
        self.make_problem(self.make_member("node-hn", "Node HN", net_a), rule_a, True)

        self.client.force_login(self.u_no)
        self.assertEqual(self.client.get(reverse("app_monitor_history")).json(), [])

    def test_history_read_only(self):
        self.client.force_login(self.root)
        r = self.client.post(reverse("app_monitor_history"))
        self.assertEqual(r.status_code, 405)

    # ── member page history ──

    def test_member_telemetry_carries_solved_history_only(self):
        net = self.make_net("mh", self.org_a, self.u_a)
        member = self.make_member("node-mh", "Node MH", net)
        rule = self.make_rule("High CPU", self.org_a, self.u_a)
        self.make_problem(member, rule, is_done=False)
        solved = self.make_problem(member, rule, is_done=True)

        self.client.force_login(self.u_a)
        data = self.client.get(reverse("app_member_telemetry", args=["node-mh"])).json()
        self.assertEqual(len(data["problems"]), 1)
        self.assertEqual(len(data["history"]), 1)
        self.assertEqual(data["history"][0]["problem"], "High CPU")
        self.assertEqual(
            data["history"][0]["end_at"][:10], solved.end_at.date().isoformat()
        )


PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAIAAAASFvFNAAAAEElEQVR4nGP8zwAFTDAGAwATKQED8NgHhAAAAABJRU5ErkJggg=="
)
ICO_BYTES = base64.b64decode(
    "AAABAAEAEBAAAAAAIABRAAAAFgAAAIlQTkcNChoKAAAADUlIRFIAAAAQAAAAEAgCAAAAkJFoNgAAABhJREFUeJxjZPjPQBJgIk35qIZRDUNJAwA/LwEfcw0WywAAAABJRU5ErkJggg=="
)


class OrganizationApiTests(TestCase):
    """§V80-V85: superuser-only org / group-org / site writes."""

    @classmethod
    def setUpTestData(cls):
        cls.features = Features.objects.create(name="Tier", number_of_member=10)
        cls.org = cls.make_org("Org A")
        cls.org_no = cls.make_org("No Org", is_no_org=True)
        cls.admin = User.objects.create_superuser("root", "r@t.co", "x")
        cls.user = User.objects.create_user(
            "plain", "p@t.co", "x", organization=cls.org,
        )

    @classmethod
    def make_org(cls, name, **kwargs):
        # `Organizations.save()` takes no `force_insert`, so `objects.create()` raises.
        org = Organizations(name=name, features=cls.features, **kwargs)
        org.save()
        return org

    def _json(self, method, url, body=None, user=None):
        self.client.force_login(user or self.admin)
        return getattr(self.client, method)(
            url, json.dumps(body or {}), content_type="application/json",
        )

    def test_non_superuser_forbidden_every_method(self):
        urls = [
            ("get", reverse("app_organizations_devices")),
            ("post", reverse("app_organizations_devices")),
            ("get", reverse("app_organizations_detail", args=[self.org.id])),
            ("patch", reverse("app_organizations_detail", args=[self.org.id])),
            ("delete", reverse("app_organizations_detail", args=[self.org.id])),
            ("post", reverse("app_organizations_image", args=[self.org.id, "logo"])),
            ("delete", reverse("app_organizations_image", args=[self.org.id, "logo"])),
            ("get", reverse("app_group_organizations")),
            ("post", reverse("app_group_organizations")),
            ("get", reverse("app_group_organizations_detail", args=[1])),
            ("delete", reverse("app_group_organizations_detail", args=[1])),
            ("get", reverse("app_sites")),
            ("post", reverse("app_sites")),
        ]
        for method, url in urls:
            with self.subTest(method=method, url=url):
                self.client.force_login(self.user)
                self.assertEqual(getattr(self.client, method)(url).status_code, 403)

    def test_list_payload_shape(self):
        self.client.force_login(self.admin)
        row = self.client.get(reverse("app_organizations_devices")).json()[0]
        self.assertEqual(
            set(row),
            {"id", "name", "uuid", "is_no_org", "controller", "features", "site",
             "logo", "logo_dashboard", "favicon", "devices"},
        )
        self.assertEqual(row["features"]["id"], self.features.id)

    def test_create_requires_features_and_unique_name(self):
        url = reverse("app_organizations_devices")
        self.assertEqual(self._json("post", url, {"name": "X"}).status_code, 400)
        self.assertEqual(
            self._json("post", url, {"name": "X", "features": 999}).status_code, 400,
        )
        self.assertEqual(
            self._json("post", url, {"name": "Org A", "features": self.features.id}).status_code,
            400,
        )
        r = self._json("post", url, {"name": "Org B", "features": self.features.id})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["features"]["id"], self.features.id)

    def test_patch_ignores_unknown_keys(self):
        url = reverse("app_organizations_detail", args=[self.org.id])
        r = self._json("patch", url, {"uuid": "00000000-0000-0000-0000-000000000000",
                                      "created_at": "1999-01-01T00:00:00Z"})
        self.assertEqual(r.status_code, 200)
        self.org.refresh_from_db()
        self.assertNotEqual(str(self.org.uuid), "00000000-0000-0000-0000-000000000000")
        self.assertNotEqual(self.org.created_at.year, 1999)

    def test_delete_blocked_by_reference_then_allowed(self):
        from accounts.models import Devices

        org = self.make_org("Solo")
        Devices.objects.create(organization=org, name="d", device_id="dev-1")
        url = reverse("app_organizations_detail", args=[org.id])
        r = self._json("delete", url)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["references"], {"accounts.Devices.organization": 1})
        Devices.objects.all().delete()
        self.assertEqual(self._json("delete", url).status_code, 200)
        self.assertFalse(Organizations.objects.filter(id=org.id).exists())

    def test_delete_blocked_by_group_membership(self):
        from accounts.models import GroupOrganizations

        org = self.make_org("Member")
        group = GroupOrganizations.objects.create(name="G", main_org=self.org_no)
        group.member_org.add(org)
        group.save()  # ParentalManyToManyField flushes the through table on save()
        r = self._json("delete", reverse("app_organizations_detail", args=[org.id]))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["references"], {"accounts.GroupOrganizations.member_org": 1})

    @override_settings(MEDIA_ROOT="/tmp/opencode/org-media-test")
    def test_image_upload_rules(self):
        from wagtail.images import get_image_model

        url = reverse("app_organizations_image", args=[self.org.id, "logo"])
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.post(url, {"file": SimpleUploadedFile("x.svg", b"<svg/>")}).status_code,
            400,
        )
        big = SimpleUploadedFile("x.png", b"0" * (2 * 1024 * 1024 + 1))
        self.assertEqual(self.client.post(url, {"file": big}).status_code, 400)
        self.assertEqual(
            self.client.post(
                reverse("app_organizations_image", args=[self.org.id, "bogus"]),
                {"file": SimpleUploadedFile("x.png", PNG_BYTES)},
            ).status_code,
            404,
        )
        r = self.client.post(url, {"file": SimpleUploadedFile("x.png", PNG_BYTES)})
        self.assertEqual(r.status_code, 201)
        image_id = r.json()["id"]
        self.org.refresh_from_db()
        self.assertEqual(self.org.logo_id, image_id)

        self.assertEqual(self.client.delete(url).status_code, 200)
        self.org.refresh_from_db()
        self.assertIsNone(self.org.logo_id)
        self.assertTrue(get_image_model().objects.filter(id=image_id).exists())

    def test_ico_accepted(self):
        url = reverse("app_organizations_image", args=[self.org.id, "favicon"])
        self.client.force_login(self.admin)
        r = self.client.post(url, {"file": SimpleUploadedFile("f.ico", ICO_BYTES)})
        self.assertEqual(r.status_code, 201)

    def test_group_org_validation(self):
        from accounts.models import GroupOrganizations

        url = reverse("app_group_organizations")
        ok = {"name": "G", "main_org": self.org.id, "member_org": []}
        self.assertEqual(
            self._json("post", url, {**ok, "main_org": self.org_no.id}).status_code, 400,
        )
        self.assertEqual(self._json("post", url, ok).status_code, 201)
        # duplicate main_org
        self.assertEqual(
            self._json("post", url, {**ok, "name": "G2"}).status_code, 400,
        )
        # member_org containing its own main_org
        other = self.make_org("Other")
        r = self._json("post", url, {
            "name": "G3", "main_org": other.id, "member_org": [other.id],
        })
        self.assertEqual(r.status_code, 400)
        # is_no_org member rejected
        r = self._json("post", url, {
            "name": "G4", "main_org": other.id, "member_org": [self.org_no.id],
        })
        self.assertEqual(r.status_code, 400)
        group = GroupOrganizations.objects.get(name="G")
        self.assertEqual(group.main_org_id, self.org.id)

    def test_group_org_members_round_trip(self):
        other = self.make_org("Other")
        r = self._json("post", reverse("app_group_organizations"), {
            "name": "G", "main_org": self.org.id, "member_org": [other.id],
        })
        self.assertEqual(r.status_code, 201)
        self.assertEqual([m["id"] for m in r.json()["member_org"]], [other.id])
        detail = reverse("app_group_organizations_detail", args=[r.json()["id"]])
        r = self._json("patch", detail, {"member_org": []})
        self.assertEqual(r.json()["member_org"], [])

    def test_site_create_uniqueness_and_page(self):
        from wagtail.models import Page, Site

        url = reverse("app_sites")
        body = {"hostname": "Example.COM", "port": 80, "site_name": "Example"}
        r = self._json("post", url, body)
        self.assertEqual(r.status_code, 201)
        site = Site.objects.get(id=r.json()["id"])
        self.assertEqual(site.hostname, "example.com")
        self.assertFalse(site.is_default_site)
        self.assertEqual(site.root_page.get_parent(), Page.get_first_root_node())

        self.assertEqual(self._json("post", url, body).status_code, 400)
        self.assertEqual(
            self._json("post", url, {**body, "hostname": "example.com"}).status_code, 400,
        )
        self.assertEqual(self._json("post", url, {**body, "port": 8080}).status_code, 201)


class BrandingApiTests(TestCase):
    """§V97-V99: host-resolved, unauthenticated, display-only branding."""

    @classmethod
    def setUpTestData(cls):
        from wagtail.models import Site

        cls.features = Features.objects.create(name="Tier", number_of_member=10)
        cls.org = Organizations(name="Acme", features=cls.features)
        cls.org.save()
        cls.default = Site.objects.get(is_default_site=True)
        cls.site = Site.objects.create(
            hostname="brand.test", port=80, site_name="Acme Cloud",
            root_page=cls.default.root_page,
        )
        cls.org.site = cls.site
        cls.org.save()

    def test_unauthenticated_host_resolution(self):
        r = self.client.get(reverse("app_branding"), HTTP_HOST="brand.test")
        self.assertEqual(r.status_code, 200)
        self.assertIn("no-store", r["Cache-Control"])
        self.assertEqual(
            set(r.json()), {"title", "logo_url", "logo_dashboard_url", "favicon_url"},
        )
        self.assertEqual(r.json()["title"], "Acme Cloud")
        self.assertIsNone(r.json()["logo_url"])

    def test_port_stripped_and_case_insensitive(self):
        r = self.client.get(reverse("app_branding"), HTTP_HOST="BRAND.TEST:8443")
        self.assertEqual(r.json()["title"], "Acme Cloud")

    def test_unknown_host_falls_back_to_default_site(self):
        r = self.client.get(reverse("app_branding"), HTTP_HOST="unknown.test")
        self.assertEqual(r.status_code, 200)
        # Default site carries no site_name and no bound org: all null, no leak.
        self.assertEqual(r.json()["title"], None)
        self.assertIsNone(r.json()["logo_url"])

    def test_no_reference_or_hostname_leak(self):
        body = self.client.get(reverse("app_branding"), HTTP_HOST="brand.test").json()
        self.assertNotIn("id", body)
        self.assertNotIn("uuid", body)
        self.assertNotIn("hostname", body)

    @override_settings(MEDIA_ROOT="/tmp/opencode/brand-media-test")
    def test_image_urls_absolute(self):
        self.client.force_login(User.objects.create_superuser("root", "r@t.co", "x"))
        self.client.post(
            reverse("app_organizations_image", args=[self.org.id, "logo"]),
            {"file": SimpleUploadedFile("logo.png", PNG_BYTES)},
        )
        r = self.client.get(reverse("app_branding"), HTTP_HOST="brand.test")
        self.assertTrue(r.json()["logo_url"].startswith("http://brand.test/"))

    def test_post_method_not_allowed(self):
        r = self.client.post(reverse("app_branding"))
        self.assertEqual(r.status_code, 405)

    def test_patch_org_site_name(self):
        admin = User.objects.create_superuser("root2", "r2@t.co", "x")
        self.client.force_login(admin)
        url = reverse("app_organizations_detail", args=[self.org.id])
        body = {"site_name": "Renamed Brand"}
        r = self.client.patch(url, json.dumps(body), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.site.refresh_from_db()
        self.assertEqual(self.site.site_name, "Renamed Brand")

        # Length cap and no-site rejection.
        bad = {"site_name": "x" * 256}
        r = self.client.patch(url, json.dumps(bad), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("site_name", r.json()["error"])

        self.org.site = None
        self.org.save()
        r = self.client.patch(url, json.dumps(body), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("site_name", r.json()["error"])

# ---------------------------------------------------------------------------
# §V100-V105: quantum badge derived from the cached controller record.
# ---------------------------------------------------------------------------
from controllers.workers import zt_synchronize_member_peers
from members.models import MemberPeers
from members.utils import quantum_status

FAKE_STATUS_QUANTUM = {"address": "fake00000000"}
FAKE_PEERS_QUANTUM = {"address": "peer1", "paths": [{"address": "10.0.0.1"}]}
FAKE_NETWORK_QUANTUM = {"nwid": "nwid", "name": "net", "routes": []}


class QuantumStatusTests(TestCase):
    def test_two_part_major_ready(self):
        self.assertEqual(
            quantum_status("{'vMajor': 2, 'vMinor': 4}"),
            {"ready": True, "version": "2.4"},
        )

    def test_full_triple_ready(self):
        self.assertEqual(
            quantum_status("{'vMajor': 2, 'vMinor': 0, 'vRev': 4}"),
            {"ready": True, "version": "2.0.4"},
        )

    def test_json_double_quoted_record(self):
        self.assertEqual(
            quantum_status('{"vMajor": 1, "vMinor": 14, "vRev": 1}'),
            {"ready": False, "version": "1.14.1"},
        )

    def test_major_one_is_classic(self):
        self.assertEqual(
            quantum_status("{'vMajor': 1, 'vMinor': 14, 'vRev': 1}"),
            {"ready": False, "version": "1.14.1"},
        )

    def test_no_usable_version_answers_none(self):
        for record in (
            "{'vMajor': -1, 'vMinor': -1, 'vRev': -1}",
            "{'vMinor': 14, 'vRev': 1}",
            "{'vMajor': 'two'}",
            "{'vMajor': True}",
            "",
            None,
            "{bad",
            "[]",
            "'just a string'",
        ):
            self.assertIsNone(quantum_status(record), record)

    def test_non_int_minor_stops_the_triple(self):
        # A -1/None minor is "never reported", not part of the version string.
        for record in (
            "{'vMajor': 2, 'vMinor': -1, 'vRev': 3}",
            "{'vMajor': 2, 'vMinor': None}",
        ):
            self.assertEqual(
                quantum_status(record), {"ready": True, "version": "2"}, record
            )


class _Seeded(TestCase):
    """Base: org + controller + superuser + network, controller fully mocked."""

    @classmethod
    def setUpTestData(cls):
        cls.features = Features.objects.create(name="Q", number_of_member=100)
        with mock.patch.object(Controllers, "save", autospec=True):
            cls.org = Organizations(name="QOrg", features=cls.features)
            cls.org.save()
        with mock.patch(
            "controllers.backend.Zerotier.status", return_value=FAKE_STATUS_QUANTUM
        ):
            cls.controller = Controllers(
                name="ctl", uri="http://controller:9993", token="tok"
            )
            cls.controller.save()
        cls.admin = User.objects.create_superuser(
            username="qadmin", email="q@t.co", password="x", organization=cls.org
        )
        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.list_networks.return_value = []
            zt.add_network.return_value = dict(FAKE_NETWORK_QUANTUM, nwid="nwid_q")
            zt.get_network_info.return_value = FAKE_NETWORK_QUANTUM
            zt.set_network.return_value = FAKE_NETWORK_QUANTUM
            cls.net = Networks(
                name="q",
                controller=cls.controller,
                organization=cls.org,
                user=cls.admin,
                network_id="nwid_q",
            )
            cls.net.save()

    def make_member(self, member_id, configuration):
        with mock.patch("members.models.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.set_member.return_value = {"status": 1, "authorized": True}
            zt.get_member_peers.return_value = FAKE_PEERS_QUANTUM
            member = Members(
                name=member_id,
                member_id=member_id,
                network=self.net,
                ipaddress="10.0.0.1",
            )
            member.save()
        Members.objects.filter(pk=member.pk).update(configuration=configuration)
        member.refresh_from_db()
        return member


class QuantumPayloadTests(_Seeded):
    """The list and telemetry payloads carry quantum without renaming keys."""

    def test_list_carries_quantum_and_keeps_legacy_keys(self):
        self.make_member("qn-a", "{'vMajor': 2, 'vMinor': 0, 'vRev': 4}")
        self.make_member("qn-b", "{'vMajor': 1, 'vMinor': 14, 'vRev': 1}")
        self.client.force_login(self.admin)
        with mock.patch.object(Members, "is_online", autospec=True, return_value=True):
            r = self.client.get(reverse("app_members"))
        self.assertEqual(r.status_code, 200)
        rows = {m["member_id"]: m for m in r.json()["rows"]}
        self.assertEqual(rows["qn-a"]["quantum"], {"ready": True, "version": "2.0.4"})
        self.assertEqual(rows["qn-b"]["quantum"], {"ready": False, "version": "1.14.1"})
        # V105: the old keys the legacy /api/members/* consumer reads are intact.
        for key in (
            "id",
            "name",
            "member_id",
            "address",
            "ipaddress",
            "lat",
            "lng",
            "is_online",
            "is_problem",
            "problem_string",
            "is_new",
            "is_authorized",
        ):
            self.assertIn(key, rows["qn-a"])

    def test_telemetry_carries_quantum_without_controller_call(self):
        member = self.make_member("qn-c", "{'vMajor': 2, 'vMinor': 1, 'vRev': 0}")
        self.client.force_login(self.admin)
        with mock.patch.object(
            Members, "is_online", autospec=True, return_value=True
        ), mock.patch("controllers.backend.Zerotier.get_member_info") as info:
            r = self.client.get(reverse("app_member_telemetry", args=[member.member_id]))
            info.assert_not_called()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(
            r.json()["member"]["quantum"], {"ready": True, "version": "2.1.0"}
        )
        # Detail map pin color follows status precedence (NEW > PROBLEM > ONLINE > OFFLINE).
        self.assertEqual(r.json()["member"]["is_new"], 1)

    def test_unreadable_record_is_null_not_an_error(self):
        self.make_member("qn-d", "{bad")
        self.client.force_login(self.admin)
        with mock.patch.object(Members, "is_online", autospec=True, return_value=True):
            r = self.client.get(reverse("app_members"))
        self.assertEqual(r.status_code, 200)
        rows = {m["member_id"]: m for m in r.json()["rows"]}
        self.assertIsNone(rows["qn-d"]["quantum"])


class QuantumWorkerTests(_Seeded):
    """V103: the peer sync pass refreshes configuration from the controller."""

    def test_stale_record_is_corrected_to_the_controller_triple(self):
        member = self.make_member("qw-a", "{'vMajor': -1, 'vMinor': -1, 'vRev': -1}")
        with mock.patch("controllers.workers.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.get_member_peers.return_value = FAKE_PEERS_QUANTUM
            zt.get_member_info.return_value = {
                "id": "qw-a",
                "vMajor": 2,
                "vMinor": 0,
                "vRev": 4,
            }
            zt_synchronize_member_peers()
        member.refresh_from_db()
        self.assertEqual(
            quantum_status(member.configuration), {"ready": True, "version": "2.0.4"}
        )

    def test_failed_fetch_leaves_the_previous_record_untouched(self):
        member = self.make_member("qw-b", "{'vMajor': 1, 'vMinor': 14, 'vRev': 1}")
        with mock.patch("controllers.workers.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.get_member_peers.return_value = FAKE_PEERS_QUANTUM
            zt.get_member_info.return_value = {"status": 0}
            zt_synchronize_member_peers()
        member.refresh_from_db()
        self.assertEqual(
            quantum_status(member.configuration),
            {"ready": False, "version": "1.14.1"},
        )

    def test_failed_peer_fetch_skips_the_record_and_the_row(self):
        member = self.make_member("qw-c", "{'vMajor': 1}")
        before = MemberPeers.objects.get(member_id="qw-c").peers
        with mock.patch("controllers.workers.Zerotier") as zt_cls:
            zt = zt_cls.return_value
            zt.get_member_peers.return_value = {"status": 0}
            zt_synchronize_member_peers()
            zt.get_member_info.assert_not_called()
        member.refresh_from_db()
        self.assertEqual(
            quantum_status(member.configuration), {"ready": False, "version": "1"}
        )
        # The rejected fetch wrote nothing: the row Members.save() seeded stands.
        self.assertEqual(MemberPeers.objects.get(member_id="qw-c").peers, before)


class FeatureGateTests(TestCase):
    """T98/T101: `is_nms` / `is_webfilter` gate both surfaces (V128-V131)."""

    # `app_monitor_items_detail` is left out: it is superuser-only by V78, so a
    # tenant's 403 there says nothing about the flag.
    MONITOR_ROUTES = [
        ("get", "app_monitor_rules", []),
        ("get", "app_monitor_rules_detail", [1]),
        ("get", "app_monitor_items", []),
        ("get", "app_monitor_history", []),
        ("get", "app_operational_times", []),
        ("get", "app_operational_time_detail", [1]),
    ]
    WEBFILTER_ROUTES = [
        ("get", "app_webfilters", []),
        ("get", "app_webfilters_org", []),
        ("get", "app_webfilters_detail", [1]),
        ("get", "app_webfilters_members_list", [1]),
        ("post", "app_webfilters_members_add", [1]),
        ("delete", "app_webfilters_members_remove", [1, 1]),
    ]

    @classmethod
    def setUpTestData(cls):
        cls.features_off = Features.objects.create(name="GateOff")
        cls.features_on = Features.objects.create(
            name="GateOn", is_nms=True, is_webfilter=True
        )

        def make_org(name, features):
            with mock.patch.object(Controllers, "save", autospec=True):
                org = Organizations(name=name, features=features)
                org.save()
            return org

        cls.org_off = make_org("GateOrgOff", cls.features_off)
        cls.org_on = make_org("GateOrgOn", cls.features_on)
        # V132: `save()` backfills row 1, so a null `features` is only reachable
        # through a raw update - exactly the state the helper must not crash on.
        org_null = make_org("GateOrgNull", cls.features_off)
        Organizations.objects.filter(pk=org_null.pk).update(features=None)
        cls.org_null = Organizations.objects.get(pk=org_null.pk)

        cls.u_off = User.objects.create_user(
            username="gate-off", email="go@t.co", password="x", organization=cls.org_off
        )
        cls.u_on = User.objects.create_user(
            username="gate-on", email="gn@t.co", password="x", organization=cls.org_on
        )
        cls.u_null = User.objects.create_user(
            username="gate-null", email="gl@t.co", password="x", organization=cls.org_null
        )
        cls.admin = User.objects.create_superuser(
            username="gate-admin", email="ga@t.co", password="x"
        )

    def _call(self, user, method, name, args):
        self.client.force_login(user)
        return getattr(self.client, method)(reverse(name, args=args))

    def test_flag_off_tenant_is_403_on_every_monitor_route(self):
        for method, name, args in self.MONITOR_ROUTES:
            with self.subTest(route=name):
                r = self._call(self.u_off, method, name, args)
                self.assertEqual(r.status_code, 403)
                self.assertEqual(r.json(), {"error": "forbidden"})

    def test_flag_off_tenant_is_403_on_every_webfilter_route(self):
        for method, name, args in self.WEBFILTER_ROUTES:
            with self.subTest(route=name):
                r = self._call(self.u_off, method, name, args)
                self.assertEqual(r.status_code, 403)
                self.assertEqual(r.json(), {"error": "forbidden"})

    def test_featureless_org_is_403_not_500(self):
        for method, name, args in self.MONITOR_ROUTES + self.WEBFILTER_ROUTES:
            with self.subTest(route=name):
                self.assertEqual(
                    self._call(self.u_null, method, name, args).status_code, 403
                )

    def test_flag_on_tenant_passes_the_gate(self):
        for method, name, args in self.MONITOR_ROUTES + self.WEBFILTER_ROUTES:
            with self.subTest(route=name):
                self.assertNotEqual(
                    self._call(self.u_on, method, name, args).status_code, 403
                )

    def test_superuser_passes_the_gate(self):
        for method, name, args in self.MONITOR_ROUTES + self.WEBFILTER_ROUTES:
            with self.subTest(route=name):
                self.assertNotEqual(
                    self._call(self.admin, method, name, args).status_code, 403
                )

    def test_me_exposes_both_flags(self):
        self.client.force_login(self.u_off)
        features = self.client.get(reverse("app_me")).json()["features"]
        self.assertIs(features["is_nms"], False)
        self.assertIs(features["webfilter"], False)
        self.client.force_login(self.u_on)
        features = self.client.get(reverse("app_me")).json()["features"]
        self.assertIs(features["is_nms"], True)
        self.assertIs(features["webfilter"], True)

    def _admin_qs(self, module, admin_cls, user):
        request = mock.Mock()
        request.user = user
        with mock.patch(f"{module}.get_current_user", return_value=user):
            return admin_cls().get_queryset(request)

    def test_admin_querysets_return_empty_not_none(self):
        from monitor.wagtail_hooks import (
            MemberProblemsHistoryAdmin,
            MonitorItemsAdmin,
            MonitorRulesAdmin,
            OperationalTimeAdmin,
        )
        from webfilters.wagtail_hooks import (
            WebFiltersMembersAdmin,
            WebFiltersMembersListAdmin,
            WebfiltersAdmin,
        )

        cases = [
            ("monitor.wagtail_hooks", MonitorItemsAdmin),
            ("monitor.wagtail_hooks", MonitorRulesAdmin),
            ("monitor.wagtail_hooks", OperationalTimeAdmin),
            ("monitor.wagtail_hooks", MemberProblemsHistoryAdmin),
            ("webfilters.wagtail_hooks", WebfiltersAdmin),
            ("webfilters.wagtail_hooks", WebFiltersMembersListAdmin),
            ("webfilters.wagtail_hooks", WebFiltersMembersAdmin),
        ]
        for module, admin_cls in cases:
            for user in (self.u_off, self.u_null):
                with self.subTest(admin=admin_cls.__name__, user=user.username):
                    qs = self._admin_qs(module, admin_cls, user)
                    self.assertIsNotNone(qs)
                    self.assertTrue(qs.query.is_empty())
            # Flag on: the branch falls through to its pre-existing scope. An
            # empty result there is data-dependent (no `WebFiltersOrg` mapping),
            # so only the type is asserted.
            with self.subTest(admin=admin_cls.__name__, user="flag-on"):
                from django.db.models import QuerySet

                self.assertIsInstance(self._admin_qs(module, admin_cls, self.u_on), QuerySet)



class MemberListPagingTests(TestCase):
    """V147/V149/V152/V153: the member list is paged server-side and the marker
    endpoint is a separate, constant-query projection."""

    @classmethod
    def setUpTestData(cls):
        cls.features = Features.objects.create(
            name="Pager", number_of_member=500, is_nms=True
        )
        with mock.patch(
            "controllers.backend.Zerotier.status", return_value=FAKE_STATUS
        ):
            cls.controller = Controllers(
                name="pctl", uri="http://controller:9993", token="tok"
            )
            cls.controller.save()
        cls.org = Organizations(name="Paged Org", features=cls.features)
        cls.org.save()
        cls.admin = User.objects.create_superuser("pager", "pg@t.co", "x")
        cls.user = User.objects.create_user(
            "pager_u", "pgu@t.co", "x", organization=cls.org
        )
        with mock.patch.object(Controllers, "save", autospec=True), mock.patch(
            "networks.models.Zerotier"
        ) as zt_cls:
            zt_cls.return_value.list_networks.return_value = []
            zt_cls.return_value.add_network.return_value = dict(
                FAKE_NETWORK, nwid="nwid_paged"
            )
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            cls.net = Networks(
                name="Paged Net",
                controller=cls.controller,
                organization=cls.org,
                user=cls.user,
                network_id="nwid_paged",
            )
            cls.net.save()
        rows = [
            Members(
                name=f"Node {i:03d}",
                member_id=f"pnode{i:03d}",
                network=cls.net,
                ipaddress=f"10.1.0.{i % 250}",
            )
            for i in range(120)
        ]
        Members.objects.bulk_create(rows)
        Members.objects.filter(network=cls.net).update(organization=cls.org)

    def _rows(self, **params):
        self.client.force_login(self.user)
        return self.client.get(reverse("app_members"), params)

    def _make_net(self, name, nwid, org):
        with mock.patch.object(Controllers, "save", autospec=True), mock.patch(
            "networks.models.Zerotier"
        ) as zt_cls:
            zt_cls.return_value.list_networks.return_value = []
            zt_cls.return_value.add_network.return_value = dict(
                FAKE_NETWORK, nwid=nwid
            )
            zt_cls.return_value.get_network_info.return_value = FAKE_NETWORK
            zt_cls.return_value.set_network.return_value = FAKE_NETWORK
            net = Networks(
                name=name,
                controller=self.controller,
                organization=org,
                user=self.user,
                network_id=nwid,
            )
            net.save()
        return net

    def test_network_filter_narrows_total_and_rows(self):
        """V185: filter applied before count() and the slice."""
        other = self._make_net("Other Net", "nwid_other", self.org)
        Members.objects.bulk_create(
            [
                Members(
                    name=f"Other {i}",
                    member_id=f"onode{i}",
                    network=other,
                    ipaddress=f"10.2.0.{i}",
                )
                for i in range(3)
            ]
        )
        Members.objects.filter(network=other).update(organization=self.org)
        body = self._rows(network_id="nwid_other").json()
        self.assertEqual(body["total"], 3)
        self.assertEqual(len(body["rows"]), 3)
        self.assertEqual({r["network_id"] for r in body["rows"]}, {"nwid_other"})
        self.assertEqual(self._rows().json()["total"], 123)

    def test_network_filter_combines_with_search(self):
        other = self._make_net("Other Net", "nwid_other", self.org)
        Members.objects.bulk_create(
            [Members(name="Target Node", member_id="tnode0001", network=other)]
        )
        Members.objects.filter(network=other).update(organization=self.org)
        self.assertEqual(self._rows(network_id="nwid_other", q="Target").json()["total"], 1)
        self.assertEqual(self._rows(network_id="nwid_paged", q="Target").json()["total"], 0)

    def test_network_filter_unknown_or_foreign_network_is_empty(self):
        foreign_org = Organizations(name="Other Org", features=self.features)
        foreign_org.save()
        foreign_net = self._make_net("Foreign Net", "nwid_foreign", foreign_org)
        Members.objects.bulk_create(
            [Members(name="Foreign Node", member_id="fnode00001", network=foreign_net)]
        )
        Members.objects.filter(network=foreign_net).update(organization=foreign_org)
        for nwid in ("nwid_foreign", "does-not-exist"):
            res = self._rows(network_id=nwid)
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertEqual(body["rows"], [])
            self.assertEqual(body["total"], 0)

    def test_first_page_is_fifty_and_totals_all(self):
        body = self._rows().json()
        self.assertEqual(body["total"], 120)
        self.assertEqual(body["page"], 1)
        self.assertEqual(body["page_size"], 50)
        self.assertEqual(len(body["rows"]), 50)

    def test_row_carries_its_own_network_name(self):
        """V155: name beside id, from that row's own FK."""
        body = self._rows().json()
        self.assertEqual(body["rows"][0]["network_name"], "Paged Net")
        self.assertEqual({r["network_name"] for r in body["rows"]}, {"Paged Net"})

    def test_page_size_clips_to_max(self):
        body = self._rows(page_size=999).json()
        self.assertEqual(body["page_size"], 200)
        self.assertEqual(len(body["rows"]), 120)

    def test_page_size_zero_reads_default(self):
        body = self._rows(page_size=0).json()
        self.assertEqual(body["page_size"], 50)
        self.assertEqual(len(body["rows"]), 50)

    def test_page_past_end_is_empty_not_an_error(self):
        res = self._rows(page=99)
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["rows"], [])
        self.assertEqual(body["total"], 120)

    def test_page_zero_reads_first(self):
        self.assertEqual(self._rows(page=0).json()["page"], 1)

    def test_search_filters_and_recounts(self):
        target = Members.objects.filter(network=self.net).order_by("name").last()
        needle = target.name
        body = self._rows(q=needle).json()
        self.assertEqual(body["total"], 1)
        self.assertEqual([r["member_id"] for r in body["rows"]], [target.member_id])

    def test_search_matches_member_id_and_ipaddress(self):
        self.assertEqual(self._rows(q="pnode042").json()["total"], 1)
        self.assertEqual(self._rows(q="10.1.0.42").json()["total"], 1)

    def test_map_is_unpaged_with_slim_keys(self):
        self.client.force_login(self.user)
        res = self.client.get(reverse("app_members_map"))
        self.assertEqual(res.status_code, 200)
        rows = res.json()
        self.assertEqual(len(rows), 120)
        self.assertEqual(
            set(rows[0]),
            {
                "id",
                "member_id",
                "network_id",
                "name",
                "ipaddress",
                "lat",
                "lng",
                "is_online",
                "is_problem",
                "is_new",
                "quantum",
            },
        )
        self.assertNotIn("mqtt", rows[0])

    def test_map_query_count_does_not_grow_with_rows(self):
        """V153: the 44-queries-for-9-rows baseline must be flat."""
        self.client.force_login(self.user)
        with CaptureQueriesContext(connection) as small:
            self.client.get(reverse("app_members_map"))
        Members.objects.filter(network=self.net).delete()
        Members.objects.bulk_create(
            [
                Members(
                    name=f"Node {i:03d}",
                    member_id=f"qnode{i:03d}",
                    network=self.net,
                )
                for i in range(300)
            ]
        )
        Members.objects.filter(network=self.net).update(organization=self.org)
        with CaptureQueriesContext(connection) as large:
            self.client.get(reverse("app_members_map"))
        self.assertLessEqual(len(large), len(small))

    def test_map_scope_excludes_other_org(self):
        other = Organizations(name="Other Org", features=self.features)
        other.save()
        Members.objects.bulk_create(
            [Members(name="Foreign", member_id="pnode-foreign", network=self.net)]
        )
        Members.objects.filter(member_id="pnode-foreign").update(organization=other)
        self.client.force_login(self.user)
        ids = {r["member_id"] for r in self.client.get(reverse("app_members_map")).json()}
        self.assertNotIn("pnode-foreign", ids)


class ControllerStoredStateTests(_Seeded):
    """V156: node_id/version are stored strings, never a live probe."""

    def _row(self, configuration):
        Controllers.objects.filter(pk=self.controller.pk).update(
            configuration=configuration
        )
        self.client.force_login(self.admin)
        with mock.patch("controllers.backend.Zerotier.status") as zt_status:
            rows = self.client.get(reverse("app_controllers")).json()
            zt_status.assert_not_called()
        return next(r for r in rows if r["id"] == self.controller.pk)

    def test_row_carries_blob_address_and_version(self):
        row = self._row("{'address': 'abc123def4', 'version': '2.0.4'}")
        self.assertEqual(row["node_id"], "abc123def4")
        self.assertEqual(row["version"], "2.0.4")

    def test_absent_and_null_answer_empty_string(self):
        for configuration, broken in (
            ("{}", ("node_id", "version")),
            ("{'address': None}", ("node_id",)),
        ):
            row = self._row(configuration)
            for key in broken:
                self.assertEqual(row[key], "", f"{configuration} -> {key}")

    def test_non_string_value_is_stringified(self):
        # V156: the SPA calls .toLowerCase() on both, so a number must not leak.
        row = self._row("{'version': 2}")
        self.assertEqual(row["version"], "2")
