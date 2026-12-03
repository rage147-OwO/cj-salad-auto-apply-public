from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
DEFAULT_SETTINGS = {"enabled": False, "hour": 9, "minute": 0, "weekdays": [0, 1, 2, 3, 4]}


def now_kst():
    return datetime.now(KST)


def validate_settings(value):
    if not isinstance(value, dict) or set(value) != set(DEFAULT_SETTINGS):
        raise ValueError("설정 항목을 확인해 주세요.")
    if type(value["enabled"]) is not bool:
        raise ValueError("정기 실행 설정이 올바르지 않아요.")
    if type(value["hour"]) is not int or not 0 <= value["hour"] < 16:
        raise ValueError("실행 시간은 월요일 00~15시로 설정해 주세요.")
    if type(value["minute"]) is not int or not 0 <= value["minute"] < 60:
        raise ValueError("분은 0~59 사이로 설정해 주세요.")
    days = value["weekdays"]
    if (not isinstance(days, list) or not days or
            any(type(day) is not int or not 0 <= day <= 4 for day in days) or
            len(set(days)) != len(days)):
        raise ValueError("월~금 중 신청할 요일을 선택해 주세요.")
    return {**value, "weekdays": sorted(days)}


def next_week_dates(now, weekdays):
    today = now.astimezone(KST).date()
    monday = today - timedelta(days=today.weekday()) + timedelta(days=7)
    return [(monday + timedelta(days=day)).isoformat() for day in sorted(weekdays)]


def assert_booking_open(now):
    now = now.astimezone(KST)
    if now.weekday() > 4 or (now.weekday() == 4 and now.hour >= 16):
        raise ValueError("이번 주 신청 마감이 지났어요. 다음 주에 다시 실행해 주세요.")


def schedule_due(now, settings):
    now = now.astimezone(KST)
    return (settings["enabled"] and now.weekday() <= 4 and
            not (now.weekday() == 4 and now.hour >= 16) and
            (now.weekday() != 0 or
             (now.hour, now.minute) >= (settings["hour"], settings["minute"])))


def next_execution(now, settings):
    if not settings["enabled"]:
        return None
    now = now.astimezone(KST)
    monday = (now + timedelta(days=-now.weekday())).replace(
        hour=settings["hour"], minute=settings["minute"], second=0, microsecond=0)
    if monday < now:
        monday += timedelta(days=7)
    return monday
