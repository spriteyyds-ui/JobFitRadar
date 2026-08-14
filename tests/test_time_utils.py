from datetime import datetime, timezone

from time_utils import BEIJING_TIMEZONE, as_beijing, beijing_iso, format_beijing


def test_beijing_time_converts_utc_and_marks_offset():
    source = datetime(2026, 8, 14, 1, 2, 3, tzinfo=timezone.utc)

    converted = as_beijing(source)

    assert converted.tzinfo == BEIJING_TIMEZONE
    assert beijing_iso(source) == "2026-08-14T09:02:03+08:00"
    assert format_beijing(source) == "2026-08-14 09:02:03 北京时间"


def test_beijing_time_treats_naive_values_as_beijing():
    source = datetime(2026, 8, 14, 9, 2, 3)

    assert beijing_iso(source) == "2026-08-14T09:02:03+08:00"
    assert format_beijing("2026-08-14T01:02:03Z") == "2026-08-14 09:02:03 北京时间"
    assert format_beijing("invalid") == "时间未知"
