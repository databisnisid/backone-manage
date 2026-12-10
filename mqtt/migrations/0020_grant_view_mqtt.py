"""No-op placeholder (SPEC V125).

An earlier revision of this migration seeded `mqtt.view_mqtt` onto every holder
of `members.view_members`. That granted the menu to every existing user and made
the gate it shipped with a no-op, so the seeding is gone: `mqtt.*` permissions
are created by `post_migrate` (`django/contrib/auth/apps.py:19`) and granted to
nobody, which is the rule the Wagtail admin already enforces.

Installations that ran the old body are cleaned up by
`0021_revoke_seeded_view_mqtt`. The dependency list is kept so those
installations still order 0021 after the accounts/members migrations it needs.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("mqtt", "0019_delete_mqttredis"),
        ("accounts", "0044_grouporganizations_accounts_group_org_main_org_uniq"),
        ("members", "0020_members_unique_network_member_id"),
    ]

    operations = []
