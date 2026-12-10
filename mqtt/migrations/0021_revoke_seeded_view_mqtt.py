"""Undo the blanket grant from `0020_grant_view_mqtt` (SPEC V124/V125).

0020 copied `mqtt.view_mqtt` onto every holder of `members.view_members`, so the
gate it shipped with became a no-op: every user kept the menu the backend had
never granted them. `mqtt.*` was seeded by nothing and granted to nobody, so the
parity rule is the bare permission - superuser bypasses through `has_perm()` and
everyone else gets the menu only when an admin grants it, exactly as in Wagtail.

Forward revokes the seeded grant. Grants an admin made after 0020 are revoked
too - re-grant from the Wagtail admin or a group.
"""

from django.db import migrations


def revoke_seeded_view_mqtt(apps, schema_editor):
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("accounts", "User")

    perm = Permission.objects.filter(
        content_type__app_label="mqtt", codename="view_mqtt"
    ).first()
    if perm is None:
        return
    for group in Group.objects.filter(permissions=perm):
        group.permissions.remove(perm)
    for user in User.objects.filter(user_permissions=perm):
        user.user_permissions.remove(perm)


class Migration(migrations.Migration):

    dependencies = [
        ("mqtt", "0020_grant_view_mqtt"),
    ]

    operations = [
        migrations.RunPython(revoke_seeded_view_mqtt, migrations.RunPython.noop),
    ]
