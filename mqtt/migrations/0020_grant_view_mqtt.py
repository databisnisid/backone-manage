"""Grant `mqtt.view_mqtt` to whoever can already see members (SPEC V125).

`mqtt` permissions exist in every install but are granted nowhere, so the SPA
menu gate (V124) would delete a menu the SPA offers today. MQTT is a read-only
projection of member telemetry, so the holder set of `members.view_members` is
the right seed.

The `Permission` row is created here with `get_or_create` rather than assumed:
Django creates permissions in `post_migrate`, which fires after every migration
(`django/contrib/auth/apps.py:19`, `django/core/management/commands/migrate.py:380`),
so on a fresh or test database it does not exist yet at this point.
"""

from django.db import migrations
from django.db.models import Q


def grant_view_mqtt(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("accounts", "User")
    Mqtt = apps.get_model("mqtt", "Mqtt")
    Members = apps.get_model("members", "Members")

    ctype, _ = ContentType.objects.get_or_create(
        app_label="mqtt", model="mqtt",
    )
    view_mqtt, _ = Permission.objects.get_or_create(
        content_type=ctype,
        codename="view_mqtt",
        defaults={"name": "Can view MQTT"},
    )
    members_ctype, _ = ContentType.objects.get_or_create(
        app_label="members", model="members",
    )
    view_members = Permission.objects.filter(
        content_type=members_ctype, codename="view_members"
    ).first()
    if view_members is None:
        return

    for group in Group.objects.filter(permissions=view_members).distinct():
        group.permissions.add(view_mqtt)
    for user in User.objects.filter(
        Q(user_permissions=view_members) | Q(groups__permissions=view_members)
    ).distinct():
        user.user_permissions.add(view_mqtt)


class Migration(migrations.Migration):

    dependencies = [
        ("mqtt", "0019_delete_mqttredis"),
        ("accounts", "0044_grouporganizations_accounts_group_org_main_org_uniq"),
        ("members", "0020_members_unique_network_member_id"),
    ]

    operations = [
        migrations.RunPython(grant_view_mqtt, migrations.RunPython.noop),
    ]
