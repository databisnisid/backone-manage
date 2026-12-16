from django.core.exceptions import ObjectDoesNotExist, MultipleObjectsReturned
from django.utils import timezone
from config.utils import get_cpu_usage
from .models import MonitorRules, OperationalTime
#from mqtt.models import Mqtt
#from monitor.models import MonitorRules, OperationalTime
#from connectors.drivers import ping, ssh, mqtt


def compare_values(val1, val2):
    return True if val1 > val2 else False

def is_problem_quota_first_high_gb(mqtt, threshold):
    quota_current, quota_total, quota_day, quota_type = mqtt.get_quota_first()
    quota_current_prev, quota_total_prev, quota_day_prev, quota_type_prev = mqtt.get_quota_first_prev()

    if quota_day_prev - quota_day < 0:
        return False

    if quota_current_prev - quota_current > 20000: # If difference to big 20GB
        return False

    else:
        quota_delta = 0
        if quota_current and quota_current_prev:
            quota_delta = quota_current_prev - quota_current

        if quota_delta:
            return compare_values(quota_delta, threshold)
        else:
            return False

def is_problem_quota_first_gb(mqtt, threshold):
    quota_current, quota_total, quota_day, quota_type = mqtt.get_quota_first()
    if quota_total:
        return compare_values(threshold, quota_current)
    else:
        return False

def is_problem_quota_first_day(mqtt, threshold):
    quota_current, quota_total, quota_day, quota_type = mqtt.get_quota_first()
    if quota_total:
        return compare_values(threshold, quota_day)
    else:
        return False

def is_problem_cpu(mqtt, threshold):
    load_1, load_5, load_15 = mqtt.get_cpu_usage()
    return compare_values(load_5, threshold)

def is_problem_memory(mqtt, threshold):
    value = mqtt.memory_usage
    return compare_values(value, threshold)

def is_problem_packet_loss(mqtt, threshold):
    value = mqtt.get_packet_loss()
    return compare_values(value, threshold)

def is_problem_round_trip(mqtt, threshold):
    value = mqtt.get_round_trip()
    return compare_values(value, threshold)

check_functions = {
        'cpu_usage': is_problem_cpu,
        'memory_usage': is_problem_memory,
        'packet_loss': is_problem_packet_loss,
        'round_trip': is_problem_round_trip,
        'quota_first_gb': is_problem_quota_first_gb,
        'quota_first_day': is_problem_quota_first_day,
        'quota_first_high_gb': is_problem_quota_first_high_gb,
        }

item_id_list = [
        'cpu_usage', 
        'memory_usage', 
        'packet_loss', 
        'round_trip',
        'quota_first_gb',
        'quota_first_day',
        'quota_first_day',
        'quota_first_high_gb',
        ]

def is_problem(member, rule, is_online):
    result = False

    mqtt = None
    if member.mqtt:
        mqtt = member.mqtt

    if is_online:
        if mqtt is not None:
            if rule.item.item_id in item_id_list:
                result = check_functions[rule.item.item_id](mqtt, rule.item_threshold)

    else:
        if rule.item.item_id == 'online_status':
            if member.online_at:
                if timezone.now().date() > member.online_at:
                    result = True
            if member.offline_at:
                if timezone.now() > member.offline_at:
                    result = False


    return result


def is_operationaltime(member):
    result = False
    try:
        optime = OperationalTime.objects.get(network=member.network)
        currtime = timezone.localtime()
        dayname = currtime.strftime('%a')

        #print(dayname)

        if dayname.lower() == 'mon' and optime.is_mon:
            if currtime.hour > optime.mon_start and currtime.hour < optime.mon_end:
                result = True
        if dayname.lower() == 'tue' and optime.is_tue:
            if currtime.hour > optime.tue_start and currtime.hour < optime.tue_end:
                result = True
        if dayname.lower() == 'wed' and optime.is_wed:
            if currtime.hour > optime.wed_start and currtime.hour < optime.wed_end:
                result = True
        if dayname.lower() == 'thu' and optime.is_thu:
            if currtime.hour > optime.thu_start and currtime.hour < optime.thu_end:
                result = True
        if dayname.lower() == 'fri' and optime.is_fri:
            if currtime.hour > optime.fri_start and currtime.hour < optime.fri_end:
                result = True
        if dayname.lower() == 'sat' and optime.is_sat:
            if currtime.hour > optime.sat_start and currtime.hour < optime.sat_end:
                result = True
        if dayname.lower() == 'sun' and optime.is_sun:
            if currtime.hour > optime.sun_start and currtime.hour < optime.sun_end:
                result = True

    except ObjectDoesNotExist:
        result = True
    
    return result


def check_members_vs_rules(member, is_online):
    result = []
    #rules = MonitorRules.objects.all()
    organization_id = member.organization_id
    if organization_id is None and member.user_id is not None:
        organization_id = member.user.organization_id
    if organization_id is None:
        return result
    rules = MonitorRules.objects.filter(organization_id=organization_id)
    for rule in rules:
        if is_problem(member, rule, is_online):
            result.append(rule)

    return result

