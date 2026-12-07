from config.utils import to_dictionary
from .models import Members
from time import mktime
from django.utils import timezone
from django.conf import settings
from datetime import timedelta


def quantum_status(configuration):
    """Post-quantum capability from the controller's cached member record (V100).

    Pure: no controller call, no DB. `vMajor` is the node's own ZeroTier build
    as the controller last reported it, so 2.x means PQC-capable and 1.x does
    not. Anything unreadable answers None -- a bad row renders no badge rather
    than asserting "classic" on no evidence (V102), and never a 500 (V105).
    """
    try:
        record = to_dictionary(configuration) if configuration else None
    except Exception:
        return None
    if not isinstance(record, dict):
        return None
    major = record.get("vMajor")
    # -1 is the controller's "never reported", not a version (V102).
    if not isinstance(major, int) or isinstance(major, bool) or major < 1:
        return None
    parts = [major]
    for key in ("vMinor", "vRev"):
        value = record.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            break
        parts.append(value)
    return {"ready": major >= 2, "version": ".".join(str(p) for p in parts)}


def get_unique_members(members):
    members_unique = []
    member_id_list = []

    for member in members:
        if member.member_id not in member_id_list:
            members_unique.append(member)
            member_id_list.append(member.member_id)

    return members_unique


def deauthorize_member_offline_at():
    """
    Deauthorize member which offline_at fields is set
    and less than current time
    Run every hour at cronjob
    """

    print(timezone.localtime(), "START - deauthorize_member_offline_at() function")
    members = Members.objects.exclude(offline_at__isnull=True)

    for member in members:
        current_time = timezone.now()
        time_delta = mktime(current_time.timetuple()) - mktime(
            member.offline_at.timetuple()
        )

        # if time_delta > 0:
        if time_delta > 0 and member.is_authorized:
            print(
                "Deauthorize member {} - {} - {} - {}".format(
                    member.name, member.member_id, member.offline_at, time_delta
                )
            )
            member.is_authorized = False
            member.save()

        """
        Delete member base on MEMBER_DELETE_PERIOD
        """
        if time_delta > (settings.MEMBER_DELETE_PERIOD * 24 * 3600):
            print(
                "Delete member {} - {} - {} - {}".format(
                    member.name, member.member_id, member.offline_at, time_delta
                )
            )
            member.delete()

    print(timezone.localtime(), "DONE - deauthorize_member_offline_at() function")


def deauthorize_member_by_timer():
    print(timezone.localtime(), "START - deauthorize_member_by_timer() function")
    members = Members.objects.filter(is_authorized=True).exclude(deauth_timer=0)
    for member in members:
        deauth_hours = timedelta(hours=member.deauth_timer)

        if member.deauth_timer_start + deauth_hours < timezone.now():
            member.is_authorized = False
            member.save()
            print("Deauthorize member {} - {}".format(member.name, member.member_id))
    print(timezone.localtime(), "END - deauthorize_member_by_timer() function")
