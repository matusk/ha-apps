import sys
from datetime import datetime, time
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "zsdis_diportal_client"))

from hdo_parser import HDOParser

SAMPLE_HTML = """
<script>
var schedules = [
  {code: '259', intervals: [{t_from: '00:30', t_to: '08:30'}, {t_from: '11:30', t_to: '21:30'}]},
  {code: '246', intervals: [{t_from: '22:00', t_to: '06:00'}]}
];
</script>
"""


def test_parse_schedule_normal_and_overnight():
    parser = HDOParser(primary_code="259", water_heater_code="246")
    assert parser._parse_schedule(SAMPLE_HTML, "259") == [
        (time(0, 30), time(8, 30)),
        (time(11, 30), time(21, 30)),
    ]
    assert parser._parse_schedule(SAMPLE_HTML, "246") == [
        (time(22, 0), time(6, 0)),
    ]


def test_parse_schedule_empty_and_regex_escape():
    parser = HDOParser()
    assert parser._parse_schedule(SAMPLE_HTML, "") == []
    # Regex metacharacters in code must be escaped and not match arbitrary codes
    assert parser._parse_schedule(SAMPLE_HTML, ".*") == []


def test_is_tariff_active_and_next_switch():
    parser = HDOParser(primary_code="259", water_heater_code="246")
    tz = ZoneInfo("Europe/Bratislava")

    # Active NT window
    active, next_sw = parser._is_tariff_active(
        [(time(0, 30), time(8, 30)), (time(11, 30), time(21, 30))],
        check_time=datetime(2026, 6, 15, 13, 0, tzinfo=tz),
    )
    assert active is True
    assert next_sw == "21:30"

    # Inactive (VT) window -> next switch is 11:30
    active, next_sw = parser._is_tariff_active(
        [(time(0, 30), time(8, 30)), (time(11, 30), time(21, 30))],
        check_time=datetime(2026, 6, 15, 9, 45, tzinfo=tz),
    )
    assert active is False
    assert next_sw == "11:30"

    # Overnight interval active at 23:15 and at 02:00, inactive at 10:00
    overnight = [(time(22, 0), time(6, 0))]
    assert parser._is_tariff_active(overnight, datetime(2026, 6, 15, 23, 15, tzinfo=tz)) == (True, "06:00")
    assert parser._is_tariff_active(overnight, datetime(2026, 6, 15, 2, 0, tzinfo=tz)) == (True, "06:00")
    assert parser._is_tariff_active(overnight, datetime(2026, 6, 15, 10, 0, tzinfo=tz)) == (False, "22:00")


def test_get_status_from_cache():
    parser = HDOParser(primary_code="259", water_heater_code="246")
    parser._schedule_cache = {
        "259": [(time(12, 0), time(14, 0))],
        "246": [(time(22, 0), time(6, 0))],
    }
    parser._schedule_source = "web"

    tz = ZoneInfo("Europe/Bratislava")
    status = parser.get_status_from_cache(datetime(2026, 6, 15, 12, 30, tzinfo=tz))
    assert status["primary_tariff"] == "low"
    assert status["next_switch"] == "14:00"
    assert status["hdo_primary_active"] is True
    assert status["water_heater_on"] is False
    assert status["schedule_source"] == "web"


@pytest.mark.asyncio
async def test_hdo_disk_cache_save_and_fallback(tmp_path):
    cache_file = tmp_path / "hdo_cache.json"
    parser = HDOParser(primary_code="259", water_heater_code="246", cache_file=cache_file)
    parser._fetch_schedule_page = AsyncMock(return_value=SAMPLE_HTML)

    status = await parser.get_current_status()
    assert status["schedule_source"] == "web"
    assert cache_file.exists()
    assert parser.get_cached_intervals("259") == [
        (time(0, 30), time(8, 30)),
        (time(11, 30), time(21, 30)),
    ]

    # New instance when zsdis.sk is down -> should fall back to disk_cache
    parser2 = HDOParser(primary_code="259", water_heater_code="246", cache_file=cache_file)
    parser2._fetch_schedule_page = AsyncMock(return_value=None)
    status2 = await parser2.get_current_status()
    assert status2["schedule_source"] == "disk_cache"
    assert parser2.get_cached_intervals("259") == [
        (time(0, 30), time(8, 30)),
        (time(11, 30), time(21, 30)),
    ]
    assert parser2.get_cached_intervals("246") == [(time(22, 0), time(6, 0))]


@pytest.mark.asyncio
async def test_hdo_unavailable_without_web_or_disk_cache(tmp_path):
    cache_file = tmp_path / "missing_cache.json"

    parser = HDOParser(primary_code="259", cache_file=cache_file)
    parser._fetch_schedule_page = AsyncMock(return_value=None)
    status = await parser.get_current_status()
    assert status["schedule_source"] == "unavailable"
    assert status["primary_tariff"] == "high"
    assert parser.get_cached_intervals("259") == []


def test_hdo_per_date_history_lookup_and_fallback(tmp_path):
    from datetime import date

    cache_file = tmp_path / "hdo_cache.json"
    parser = HDOParser(primary_code="259", cache_file=cache_file)

    day1_sched = {"259": [(time(0, 30), time(8, 30))]}
    day2_sched = {"259": [(time(1, 0), time(9, 0))]}
    parser._save_disk_cache(day1_sched, cache_date=date(2026, 12, 20))
    parser._save_disk_cache(day2_sched, cache_date=date(2026, 12, 21))

    # Reload in a fresh parser instance
    parser2 = HDOParser(primary_code="259", cache_file=cache_file)
    parser2._schedule_cache = day2_sched

    assert parser2.get_intervals_for_date("259", date(2026, 12, 20)) == [
        (time(0, 30), time(8, 30))
    ]
    assert parser2.get_intervals_for_date("259", date(2026, 12, 21)) == [
        (time(1, 0), time(9, 0))
    ]
    # Unrecorded date falls back to current cached schedule
    assert parser2.get_intervals_for_date("259", date(2026, 12, 19)) == [
        (time(1, 0), time(9, 0))
    ]
