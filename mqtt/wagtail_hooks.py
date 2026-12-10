from wagtail import hooks
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet
from .models import Mqtt
from wagtail.admin.panels import FieldPanel, MultiFieldPanel, ObjectList
from django.utils.translation import gettext as _
from crum import get_current_user
from django.core.exceptions import ObjectDoesNotExist

from accounts.models import GroupOrganizations
from members.models import Members




@hooks.register("construct_snippet_listing_buttons")
def remove_snippet_edit_button_mqtt(buttons, snippet, user, context=None):
    for button in buttons:
        index = buttons.index(button)

        if "edit" in button.label.lower():
            if "mqtt/mqtt/" in button.url:
                buttons.pop(index)
                break


# class MqttAdmin(ModelAdmin):
class MqttAdmin(SnippetViewSet):
    model = Mqtt
    inspect_view_enabled = True
    # index_template_name = 'mqtt/snippets/index.html'
    menu_label = "MQTT"  # ditch this to use verbose_name_plural from model
    # add_to_settings_menu = False  # or True to add your model to the Settings sub-menu
    exclude_from_explorer = (
        False  # or True to exclude pages of this type from Wagtail's explorer view
    )
    list_display = ("member_id", "message", "updated_at")
    search_fields = ("member_id",)

    # Wagtail 5.1.1
    add_to_admin_menu = True
    menu_order = 999
    list_per_page = 50
    icon = "doc-full"  # change as required
    # menu_icon = 'doc-full'  # change as required

    def get_queryset(self, request):
        """SPEC V127: `Mqtt` has no org column, so scope through Members.

        Mirrors the admin Members list (`members/wagtail_hooks.py:527`) except
        for the superuser, who keeps everything.
        """
        user = request.user
        if user.is_superuser:
            return Mqtt.objects.all()
        if user.organization.is_no_org:
            members = Members.objects.filter(user=user)
        else:
            try:
                group_org = GroupOrganizations.objects.get(
                    main_org=user.organization
                )
                members = Members.objects.filter(
                    organization__in=group_org.member_org.all()
                )
            except ObjectDoesNotExist:
                members = Members.objects.filter(
                    organization=user.organization
                )
        return Mqtt.objects.filter(member_id__in=members.values("member_id"))


"""
class MqttRedisAdmin(SnippetViewSet):
    model = MqttRedis
    inspect_view_enabled = True
    menu_label = "MQTT Redis"  # ditch this to use verbose_name_plural from model
    exclude_from_explorer = (
        False  # or True to exclude pages of this type from Wagtail's explorer view
    )
    list_display = ("member_id", "message", "updated_at")
    search_fields = ("member_id",)
    add_to_admin_menu = True
    menu_order = 999
    list_per_page = 50
    icon = "doc-full"  # change as required

"""

# modeladmin_register(MqttAdmin)
register_snippet(MqttAdmin)
# register_snippet(MqttRedisAdmin)
