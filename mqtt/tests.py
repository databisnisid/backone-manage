from unittest import mock

from django.test import TestCase
from mqtt.models import Mqtt
from mqtt.redis_to_db import link_members_to_mqtt
from members.models import Members


class MqttSaveGuardTests(TestCase):
    """V7 / V4: Mqtt.save() must not raise IndexError on malformed telemetry strings."""

    def test_malformed_packet_loss_no_crash(self):
        m = Mqtt(
            member_id="abcdefghij",
            packet_loss_string="10",  # only 1 comma-part, was [2] -> IndexError
        )
        m.save()  # must not raise
        m.refresh_from_db()
        self.assertEqual(m.packet_loss, 0)

    def test_malformed_round_trip_no_crash(self):
        m = Mqtt(
            member_id="abcdefghij",
            round_trip_string="nodash",  # split('=') -> 1 part, was [1] -> IndexError
        )
        m.save()
        m.refresh_from_db()
        self.assertEqual(m.round_trip, 0)

    def test_wellformed_values_populated(self):
        m = Mqtt(
            member_id="abcdefghij",
            packet_loss_string="1,2,3%,4",
            round_trip_string="abc=5/6",
        )
        m.save()
        m.refresh_from_db()
        self.assertEqual(m.packet_loss, 3.0)
        self.assertEqual(m.round_trip, 6.0)


class TelemetryIngestTests(TestCase):
    """V175 / B25: telemetry ingest links members without touching ZeroTier."""

    def test_link_uses_update_not_member_save(self):
        from accounts.models import Features, Organizations
        from controllers.models import Controllers
        from networks.models import Networks

        features = Features.objects.create(name="Telemetry", number_of_member=10)
        org = Organizations(name="TelemetryIngestOrg", features=features)
        org.save()
        with mock.patch(
            "controllers.models.Zerotier.status", return_value={"online": False}
        ):
            ctrl = Controllers(name="c", uri="http://c:9993", token="t")
            ctrl.save()
        from django.contrib.auth import get_user_model

        owner = get_user_model().objects.create_user(
            username="towner", password="x", organization=org
        )
        with mock.patch("networks.models.Zerotier") as zt_cls:
            zt_cls.return_value.list_networks.return_value = []
            ids = iter(["nwid_t1", "nwid_t2", "nwid_t3", "nwid_t4", "nwid_t5"])
            zt_cls.return_value.add_network.side_effect = lambda: {
                "nwid": next(ids),
                "name": "",
                "routes": [],
            }
            zt_cls.return_value.get_network_info.side_effect = lambda nwid: {
                "nwid": nwid,
                "name": "",
                "routes": [],
            }
            zt_cls.return_value.set_network.side_effect = lambda nwid, data: {
                "nwid": nwid,
                "name": data.get("name", ""),
                "routes": [],
            }
            # Omit network_id: Networks.save() then calls add_network() and
            # takes the id from the controller, as a real create does.
            net = Networks(name="N", controller=ctrl, organization=org, user=owner)
            net.save()
            # Two networks carry the same member_id, as in prod (B25);
            # bulk insert so Members.save() (controller POST) never runs.
            net2 = Networks(name="N2", controller=ctrl, organization=org, user=owner)
            net2.save()
        Members.objects.bulk_create(
            [
                Members(name="M1", member_id="nodewrap1", network=net),
                Members(name="M2", member_id="nodewrap1", network=net2),
            ]
        )
        mqtt = Mqtt(member_id="nodewrap1", hostname="h", is_waf=True)
        mqtt.save()

        with mock.patch.object(Members, "save") as member_save, mock.patch(
            "members.models.Zerotier"
        ) as zt_cls:
            link_members_to_mqtt("nodewrap1", mqtt)
            zt_cls.assert_not_called()
            member_save.assert_not_called()

        rows = Members.objects.filter(member_id="nodewrap1")
        self.assertEqual(rows.count(), 2)
        for row in rows:
            self.assertEqual(row.mqtt_id, mqtt.id)
            self.assertTrue(row.is_waf)
            self.assertIsNotNone(row.updated_at)
