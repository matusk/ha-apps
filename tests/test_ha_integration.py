import asyncio
import sys
from datetime import UTC, date, datetime, time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "zsdis_diportal_client"))

from ha_integration import (
    STATISTIC_CONFIG,
    HomeAssistantIntegration,
    _build_hourly_stats,
    _format_schedule_intervals,
    _parse_schedule_blocks,
    _parse_stat_start_utc,
    parse_tariff_history,
    resolve_tariff_rates,
)


def test_format_schedule_intervals_splits_overnight():
    formatted = _format_schedule_intervals([
        (time(13, 0), time(15, 0)),
        (time(22, 0), time(6, 0)),
        (time(23, 0), time(0, 0)),
    ])
    assert formatted == [
        {"from": "13:00:00", "to": "15:00:00"},
        {"from": "22:00:00", "to": "24:00:00"},
        {"from": "00:00:00", "to": "06:00:00"},
        {"from": "23:00:00", "to": "24:00:00"},
    ]


def test_build_metadata_uses_external_stats_and_ha_2026_11_fields():
    ha = HomeAssistantIntegration()
    meta = ha._build_metadata("total_kwh")
    assert meta["statistic_id"] == "zsdis_diportal:consumption_total"
    assert meta["source"] == "zsdis_diportal"
    assert meta["unit_of_measurement"] == "kWh"
    assert meta["unit_class"] == "energy"
    assert meta["mean_type"] == 0
    assert meta["has_sum"] is True
    assert "has_mean" not in meta

    cost_meta = ha._build_metadata("cost_vt")
    assert cost_meta["statistic_id"] == "zsdis_diportal:cost_vt"
    assert cost_meta["source"] == "zsdis_diportal"
    assert cost_meta["unit_of_measurement"] == "EUR"
    assert cost_meta["unit_class"] is None
    assert cost_meta["mean_type"] == 0
    assert cost_meta["has_sum"] is True


def test_build_hourly_stats_cost_calculation():
    record = {
        "date": "2026-06-24",
        "total_kwh": 3.0,
        "vt_kwh": 2.0,
        "nt_kwh": 1.0,
        "intervals": [
            {"measuredAt": "00:00:00", "kwh": 1.0, "is_nt": True},
            {"measuredAt": "09:00:00", "kwh": 2.0, "is_nt": False},
        ],
    }
    cost_vt = _build_hourly_stats(
        [record], "cost_vt", base_sum=0.5, tariff_high_rate=0.18, tariff_low_rate=0.12
    )
    assert cost_vt == [
        {"start": "2026-06-23T22:00:00+00:00", "sum": 0.5, "state": 0.0},
        {"start": "2026-06-24T07:00:00+00:00", "sum": 0.86, "state": 0.36},
    ]

    cost_nt = _build_hourly_stats(
        [record], "cost_nt", base_sum=0.0, tariff_high_rate=0.18, tariff_low_rate=0.12
    )
    assert cost_nt == [
        {"start": "2026-06-23T22:00:00+00:00", "sum": 0.12, "state": 0.12},
        {"start": "2026-06-24T07:00:00+00:00", "sum": 0.12, "state": 0.0},
    ]

    cost_total = _build_hourly_stats(
        [record], "cost_total", base_sum=1.0, tariff_high_rate=0.18, tariff_low_rate=0.12
    )
    assert cost_total == [
        {"start": "2026-06-23T22:00:00+00:00", "sum": 1.12, "state": 0.12},
        {"start": "2026-06-24T07:00:00+00:00", "sum": 1.48, "state": 0.36},
    ]


def test_build_hourly_stats_bratislava_to_utc_and_cumulative_sum():
    # June in Bratislava is CEST (UTC+2), so 00:00 local = 22:00 UTC previous day
    record = {
        "date": "2026-06-24",
        "total_kwh": 2.5,
        "vt_kwh": 1.5,
        "nt_kwh": 1.0,
        "intervals": [
            {"measuredAt": "00:00:00", "kwh": 0.5, "is_nt": True},
            {"measuredAt": "00:15:00", "kwh": 0.5, "is_nt": True},
            {"measuredAt": "09:00:00", "kwh": 1.5, "is_nt": False},
        ],
    }
    stats_total = _build_hourly_stats([record], "total_kwh", base_sum=10.0)
    assert stats_total == [
        {"start": "2026-06-23T22:00:00+00:00", "sum": 11.0, "state": 1.0},
        {"start": "2026-06-24T07:00:00+00:00", "sum": 12.5, "state": 1.5},
    ]

    stats_nt = _build_hourly_stats([record], "nt_kwh", base_sum=5.0)
    assert stats_nt == [
        {"start": "2026-06-23T22:00:00+00:00", "sum": 6.0, "state": 1.0},
        {"start": "2026-06-24T07:00:00+00:00", "sum": 6.0, "state": 0.0},
    ]


@pytest.mark.asyncio
async def test_publish_energy_sensors_omits_state_class_total():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"
    ha.set_state = AsyncMock(return_value=True)

    ok = await ha.publish_energy_sensors(
        date_str="2026-12-05",
        total_kwh=12.345,
        vt_kwh=4.0,
        nt_kwh=8.345,
        cost_eur=1.7214,
        monthly_kwh=400.0,
        tariff_high_rate=0.18,
        tariff_low_rate=0.12,
    )
    assert ok is True
    for call in ha.set_state.call_args_list:
        attrs = call.args[2]
        assert "state_class" not in attrs


@pytest.mark.asyncio
async def test_send_stats_chunked_splits_large_batches():
    ha = HomeAssistantIntegration()
    ws = MagicMock()
    ws.send_json = AsyncMock()
    ws.receive_json = AsyncMock(return_value={"success": True})

    stats = [
        {"start": "2026-01-01T00:00:00+00:00", "sum": float(i), "state": 1.0}
        for i in range(4500)
    ]
    ok, next_id = await ha._send_stats_chunked(
        ws,
        ha._build_metadata("total_kwh"),
        stats,
        msg_id_start=10,
    )
    assert ok is True
    assert next_id == 13
    assert ws.send_json.call_count == 3
    assert len(ws.send_json.call_args_list[0].args[0]["stats"]) == 2000
    assert len(ws.send_json.call_args_list[1].args[0]["stats"]) == 2000
    assert len(ws.send_json.call_args_list[2].args[0]["stats"]) == 500


@pytest.mark.asyncio
async def test_persistent_notifications_and_balance_sensor():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"
    ha._post = AsyncMock(return_value=True)

    ok_create = await ha.send_persistent_notification(
        "zsdis_diportal_auth", "Auth Title", "Auth Message"
    )
    assert ok_create is True
    ha._post.assert_called_with(
        "/api/services/persistent_notification/create",
        {
            "notification_id": "zsdis_diportal_auth",
            "title": "Auth Title",
            "message": "Auth Message",
        },
    )

    ok_dismiss = await ha.dismiss_persistent_notification("zsdis_diportal_auth")
    assert ok_dismiss is True
    ha._post.assert_called_with(
        "/api/services/persistent_notification/dismiss",
        {"notification_id": "zsdis_diportal_auth"},
    )

    ha.set_state = AsyncMock(return_value=True)
    ok_bal = await ha.publish_twocaptcha_balance(2.3456)
    assert ok_bal is True
    eid, state_val, attrs = ha.set_state.call_args.args
    assert eid == "sensor.zsdis_twocaptcha_balance"
    assert state_val == 2.35
    assert attrs["unit_of_measurement"] == "USD"
    assert attrs["device_class"] == "monetary"


@pytest.mark.asyncio
async def test_listen_for_sync_events_sets_sync_event():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"

    sync_event = asyncio.Event()
    stop_event = asyncio.Event()

    event_msg = MagicMock()
    event_msg.type = aiohttp.WSMsgType.TEXT
    event_msg.json = MagicMock(
        return_value={
            "id": 1,
            "type": "event",
            "event": {"event_type": "zsdis_diportal_sync"},
        }
    )

    ws = MagicMock()
    ws.send_json = AsyncMock()
    ws.receive_json = AsyncMock(
        side_effect=[
            {"type": "auth_required"},
            {"type": "auth_ok"},
            {"id": 1, "type": "result", "success": True},
        ]
    )

    async def fake_receive():
        stop_event.set()
        return event_msg

    ws.receive = fake_receive
    ws_ctx = MagicMock()
    ws_ctx.__aenter__ = AsyncMock(return_value=ws)
    ws_ctx.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.ws_connect = MagicMock(return_value=ws_ctx)
    ha._session = mock_session

    await ha.listen_for_sync_events(sync_event, stop_event, reconnect_delay=0.01)

    assert sync_event.is_set() is True
    assert ws.send_json.call_args_list[1].args[0] == {
        "id": 1,
        "type": "subscribe_events",
        "event_type": "zsdis_diportal_sync",
    }


def test_build_hourly_stats_autumn_dst_fallback_separates_fold_hours():
    # 2026-10-25 is the autumn DST transition day in Europe/Bratislava (02:00 occurs twice)
    record = {
        "date": "2026-10-25",
        "total_kwh": 3.0,
        "vt_kwh": 3.0,
        "nt_kwh": 0.0,
        "intervals": [
            {"measuredAt": "01:00:00", "kwh": 0.5, "is_nt": False},  # 23:00 UTC (Oct 24)
            {"measuredAt": "02:00:00", "kwh": 1.0, "is_nt": False},  # 00:00 UTC (fold=0, CEST)
            {"measuredAt": "02:00:00", "kwh": 1.5, "is_nt": False},  # 01:00 UTC (fold=1, CET)
        ],
    }
    stats = _build_hourly_stats([record], "total_kwh", base_sum=0.0)
    assert stats == [
        {"start": "2026-10-24T23:00:00+00:00", "sum": 0.5, "state": 0.5},
        {"start": "2026-10-25T00:00:00+00:00", "sum": 1.5, "state": 1.0},
        {"start": "2026-10-25T01:00:00+00:00", "sum": 3.0, "state": 1.5},
    ]


@pytest.mark.asyncio
async def test_fetch_base_sums_before_does_not_re_query_zero_sums():
    ha = HomeAssistantIntegration()
    ws = MagicMock()
    ws.send_json = AsyncMock()
    # Every stat_id has a row (NT legitimately 0.0 for single-tariff user)
    ws.receive_json = AsyncMock(
        return_value={
            "result": {
                cfg["statistic_id"]: [
                    {"start": "2026-12-23T00:00:00+00:00", "sum": 0.0 if "nt" in field else 100.0}
                ]
                for field, cfg in STATISTIC_CONFIG.items()
            }
        }
    )

    sums, next_id = await ha._fetch_base_sums_before(
        ws, datetime(2026, 12, 24, 0, 0, tzinfo=UTC), msg_id_start=1
    )

    # Only 1 WS query (30-day window); must NOT run the 3650-day fallback for 0.0 sums
    assert ws.send_json.call_count == 1
    assert next_id == 2
    assert sums["zsdis_diportal:consumption_total"] == 100.0
    assert sums["zsdis_diportal:consumption_nt"] == 0.0


def test_parse_schedule_blocks_merges_split_overnight():
    blocks = [
        {"from": "13:00:00", "to": "15:00:00"},
        {"from": "22:00:00", "to": "24:00:00"},
        {"from": "00:00:00", "to": "06:00:00"},
    ]
    assert _parse_schedule_blocks(blocks) == [
        (time(13, 0), time(15, 0)),
        (time(22, 0), time(6, 0)),
    ]


@pytest.mark.asyncio
async def test_publish_tariff_sensors_publishes_current_price():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"
    ha.set_state = AsyncMock(return_value=True)

    ok = await ha.publish_tariff_sensors(
        current_tariff="low",
        next_switch="21:30",
        hdo_primary_active=True,
        primary_code="259",
        tariff_high_rate=0.18,
        tariff_low_rate=0.12,
    )
    assert ok is True
    calls = {c.args[0]: (c.args[1], c.args[2]) for c in ha.set_state.call_args_list}
    assert "sensor.zsdis_current_tariff" in calls
    assert calls["sensor.zsdis_current_price"][0] == 0.12
    assert calls["sensor.zsdis_current_price"][1]["unit_of_measurement"] == "EUR/kWh"
    assert calls["sensor.zsdis_current_price"][1]["tariff"] == "low"


@pytest.mark.asyncio
async def test_publish_energy_sensors_includes_monthly_meta_and_current_month():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"
    ha.set_state = AsyncMock(return_value=True)

    ok = await ha.publish_energy_sensors(
        date_str="2026-12-23",
        total_kwh=35.0,
        vt_kwh=5.0,
        nt_kwh=30.0,
        cost_eur=4.5,
        monthly_kwh=831.0,
        tariff_high_rate=0.18,
        tariff_low_rate=0.12,
        monthly_meta={"billing_period": "2026-11", "period_from": "2026-11-01"},
        current_month_kwh=712.45,
        current_month_label="2026-12",
    )
    assert ok is True
    calls = {c.args[0]: (c.args[1], c.args[2]) for c in ha.set_state.call_args_list}
    assert calls["sensor.zsdis_monthly_consumption"][1]["billing_period"] == "2026-11"
    assert calls["sensor.zsdis_monthly_consumption"][1]["period_from"] == "2026-11-01"
    assert calls["sensor.zsdis_current_month_consumption"][0] == 712.45
    assert calls["sensor.zsdis_current_month_consumption"][1]["month"] == "2026-12"


def test_parse_and_resolve_tariff_history():
    parsed = parse_tariff_history([
        "2026-01-01:0.18:0.12",
        "2024-01-01:0.20:0.14",
        "invalid-entry",
        "2025-07-01:-1:0.10",
    ])
    assert parsed == [
        (date(2024, 1, 1), 0.20, 0.14),
        (date(2026, 1, 1), 0.18, 0.12),
    ]

    # Before first entry -> fallback to default rates
    assert resolve_tariff_rates(date(2023, 12, 31), 0.17, 0.11, parsed) == (0.17, 0.11)
    # Within first period
    assert resolve_tariff_rates(date(2025, 5, 10), 0.17, 0.11, parsed) == (0.20, 0.14)
    # On and after second period
    assert resolve_tariff_rates(date(2026, 1, 1), 0.17, 0.11, parsed) == (0.18, 0.12)
    assert resolve_tariff_rates(date(2026, 12, 26), 0.17, 0.11, parsed) == (0.18, 0.12)


@pytest.mark.asyncio
async def test_recalculate_cost_statistics_offline_multi_period():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"

    ws = MagicMock()
    ws.send_json = AsyncMock()
    ws.receive_json = AsyncMock(
        side_effect=[
            {"type": "auth_required"},
            {"type": "auth_ok"},
            {
                "id": 1,
                "result": {
                    "zsdis_diportal:consumption_vt": [
                        {"start": "2025-12-31T21:00:00+00:00", "change": 2.0},  # local 2025-12-31 22:00 (0.20)
                        {"start": "2026-01-01T08:00:00+00:00", "change": 1.0},  # local 2026-01-01 09:00 (0.18)
                    ],
                    "zsdis_diportal:consumption_nt": [
                        {"start": "2025-12-31T21:00:00+00:00", "change": 1.0},  # local 2025-12-31 22:00 (0.14)
                        {"start": "2026-01-01T08:00:00+00:00", "change": 3.0},  # local 2026-01-01 09:00 (0.12)
                    ],
                },
            },
            {"id": 2, "success": True},
            {"id": 3, "success": True},
            {"id": 4, "success": True},
        ]
    )

    ws_ctx = MagicMock()
    ws_ctx.__aenter__ = AsyncMock(return_value=ws)
    ws_ctx.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.ws_connect = MagicMock(return_value=ws_ctx)
    ha._session = mock_session

    history = parse_tariff_history([
        "2025-01-01:0.20:0.14",
        "2026-01-01:0.18:0.12",
    ])
    ok = await ha.recalculate_cost_statistics(
        default_high_rate=0.18,
        default_low_rate=0.12,
        tariff_history=history,
    )
    assert ok is True

    imports = {
        call.args[0]["metadata"]["statistic_id"]: call.args[0]["stats"]
        for call in ws.send_json.call_args_list
        if call.args[0].get("type") == "recorder/import_statistics"
    }
    assert imports["zsdis_diportal:cost_vt"] == [
        {"start": "2025-12-31T21:00:00+00:00", "sum": 0.4, "state": 0.4},
        {"start": "2026-01-01T08:00:00+00:00", "sum": 0.58, "state": 0.18},
    ]
    assert imports["zsdis_diportal:cost_nt"] == [
        {"start": "2025-12-31T21:00:00+00:00", "sum": 0.14, "state": 0.14},
        {"start": "2026-01-01T08:00:00+00:00", "sum": 0.5, "state": 0.36},
    ]
    assert imports["zsdis_diportal:cost_total"] == [
        {"start": "2025-12-31T21:00:00+00:00", "sum": 0.54, "state": 0.54},
        {"start": "2026-01-01T08:00:00+00:00", "sum": 1.08, "state": 0.54},
    ]


@pytest.mark.asyncio
async def test_listen_for_sync_events_triggers_recalculate_event():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"

    sync_event = asyncio.Event()
    recalc_event = asyncio.Event()
    stop_event = asyncio.Event()

    event_msg = MagicMock()
    event_msg.type = aiohttp.WSMsgType.TEXT
    event_msg.json = MagicMock(
        return_value={
            "id": 2,
            "type": "event",
            "event": {"event_type": "zsdis_diportal_recalculate_costs"},
        }
    )

    ws = MagicMock()
    ws.send_json = AsyncMock()
    ws.receive_json = AsyncMock(
        side_effect=[
            {"type": "auth_required"},
            {"type": "auth_ok"},
            {"id": 1, "type": "result", "success": True},
            {"id": 2, "type": "result", "success": True},
        ]
    )

    async def fake_receive():
        stop_event.set()
        return event_msg

    ws.receive = fake_receive
    ws_ctx = MagicMock()
    ws_ctx.__aenter__ = AsyncMock(return_value=ws)
    ws_ctx.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.ws_connect = MagicMock(return_value=ws_ctx)
    ha._session = mock_session

    await ha.listen_for_sync_events(
        sync_event,
        stop_event,
        reconnect_delay=0.01,
        recalculate_event=recalc_event,
    )

    assert sync_event.is_set() is False
    assert recalc_event.is_set() is True


def test_parse_stat_start_utc_formats():
    # Epoch milliseconds (HA recorder WS)
    dt_ms = _parse_stat_start_utc(1704067200000)
    assert dt_ms == datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    # Epoch seconds
    dt_s = _parse_stat_start_utc(1704067200)
    assert dt_s == datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    # Naive ISO string -> treated as UTC
    dt_naive = _parse_stat_start_utc("2026-06-01T12:00:00")
    assert dt_naive == datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    # Offset ISO string -> converted to UTC
    dt_aware = _parse_stat_start_utc("2026-06-01T14:00:00+02:00")
    assert dt_aware == datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    # Invalid
    assert _parse_stat_start_utc("not-a-date") is None
    assert _parse_stat_start_utc(None) is None


def test_build_hourly_stats_daily_fallback_without_intervals_and_tariff_history():
    records = [
        {"date": "2025-12-31", "total_kwh": 10.0, "vt_kwh": 2.0, "nt_kwh": 8.0},
        {"date": "2026-01-01", "total_kwh": 10.0, "vt_kwh": 2.0, "nt_kwh": 8.0},
    ]
    history = parse_tariff_history(["2025-01-01:0.20:0.14", "2026-01-01:0.18:0.12"])
    costs = _build_hourly_stats(
        records,
        "cost_total",
        base_sum=0.0,
        tariff_high_rate=0.18,
        tariff_low_rate=0.12,
        tariff_history=history,
    )
    # 2025-12-31: 2*0.20 + 8*0.14 = 1.52; 2026-01-01: 2*0.18 + 8*0.12 = 1.32
    assert len(costs) == 2
    assert costs[0]["state"] == 1.52
    assert costs[0]["sum"] == 1.52
    assert costs[1]["state"] == 1.32
    assert costs[1]["sum"] == 2.84


def _mock_ws_session(receive_values):
    ws = MagicMock()
    ws.send_json = AsyncMock()
    ws.receive_json = AsyncMock(side_effect=receive_values)
    ws_ctx = MagicMock()
    ws_ctx.__aenter__ = AsyncMock(return_value=ws)
    ws_ctx.__aexit__ = AsyncMock(return_value=False)
    session = MagicMock()
    session.closed = False
    session.ws_connect = MagicMock(return_value=ws_ctx)
    return session, ws


@pytest.mark.asyncio
async def test_sync_schedule_helper_creates_and_updates():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"

    # Case 1: Create new helper
    session1, ws1 = _mock_ws_session([
        {"type": "auth_required"},
        {"type": "auth_ok"},
        {"id": 1, "result": []},
        {"id": 2, "success": True, "result": {"id": "zsdis_nt_schedule"}},
    ])
    ha._session = session1
    eid = await ha.sync_schedule_helper(
        "ZSDIS NT Schedule", "mdi:clock", [(time(22, 0), time(6, 0))]
    )
    assert eid == "schedule.zsdis_nt_schedule"
    create_payload = ws1.send_json.call_args_list[2].args[0]
    assert create_payload["type"] == "schedule/create"
    assert create_payload["monday"] == [
        {"from": "22:00:00", "to": "24:00:00"},
        {"from": "00:00:00", "to": "06:00:00"},
    ]

    # Case 2: Update existing helper
    session2, ws2 = _mock_ws_session([
        {"type": "auth_required"},
        {"type": "auth_ok"},
        {"id": 1, "result": [{"id": "zsdis_nt_schedule", "name": "ZSDIS NT Schedule"}]},
        {"id": 2, "success": True, "result": {"id": "zsdis_nt_schedule"}},
    ])
    ha._session = session2
    eid2 = await ha.sync_schedule_helper(
        "ZSDIS NT Schedule", "mdi:clock", [(time(0, 30), time(8, 30))]
    )
    assert eid2 == "schedule.zsdis_nt_schedule"
    update_payload = ws2.send_json.call_args_list[2].args[0]
    assert update_payload["type"] == "schedule/update"
    assert update_payload["schedule_id"] == "zsdis_nt_schedule"


@pytest.mark.asyncio
async def test_get_schedule_intervals_via_ws_schedule_list():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"
    session, _ = _mock_ws_session([
        {"type": "auth_required"},
        {"type": "auth_ok"},
        {
            "id": 1,
            "result": [
                {
                    "id": "zsdis_nt_schedule",
                    "saturday": [
                        {"from": "00:00:00", "to": "06:00:00"},
                        {"from": "13:00:00", "to": "15:00:00"},
                        {"from": "22:00:00", "to": "24:00:00"},
                    ],
                }
            ],
        },
    ])
    ha._session = session

    # 2026-12-26 is Saturday
    intervals = await ha.get_schedule_intervals(
        "schedule.zsdis_nt_schedule", target_date=date(2026, 12, 26)
    )
    assert intervals == [(time(13, 0), time(15, 0)), (time(22, 0), time(6, 0))]


@pytest.mark.asyncio
async def test_get_current_month_consumption_sums_daily_changes():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"
    session, ws = _mock_ws_session([
        {"type": "auth_required"},
        {"type": "auth_ok"},
        {
            "id": 1,
            "result": {
                "zsdis_diportal:consumption_total": [
                    {"start": "2026-12-01T00:00:00+00:00", "change": 30.125},
                    {"start": "2026-12-02T00:00:00+00:00", "change": 25.5},
                    {"start": "2026-12-03T00:00:00+00:00", "change": None},
                ]
            },
        },
    ])
    ha._session = session

    mtd = await ha.get_current_month_consumption(date(2026, 12, 3))
    assert mtd == 55.625
    query = ws.send_json.call_args_list[1].args[0]
    assert query["period"] == "day"
    assert query["types"] == ["change"]


@pytest.mark.asyncio
async def test_import_historical_statistics_incremental_with_tariff_history():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"

    base_result = {
        cfg["statistic_id"]: [{"start": "2026-01-01T00:00:00+00:00", "sum": 10.0}]
        for cfg in STATISTIC_CONFIG.values()
    }
    session, ws = _mock_ws_session([
        {"type": "auth_required"},
        {"type": "auth_ok"},
        {"id": 1, "result": base_result},
        *[{"id": i, "success": True} for i in range(2, 8)],
    ])
    ha._session = session

    record = {
        "date": "2026-01-02",
        "total_kwh": 3.0,
        "vt_kwh": 1.0,
        "nt_kwh": 2.0,
        "intervals": [
            {"measuredAt": "09:00:00", "kwh": 1.0, "is_nt": False},
            {"measuredAt": "12:00:00", "kwh": 2.0, "is_nt": True},
        ],
    }
    history = parse_tariff_history(["2026-01-01:0.20:0.10"])
    ok = await ha.import_historical_statistics(
        [record],
        reset_sums=False,
        tariff_high_rate=0.18,
        tariff_low_rate=0.12,
        tariff_history=history,
    )
    assert ok is True
    imports = {
        call.args[0]["metadata"]["statistic_id"]: call.args[0]["stats"]
        for call in ws.send_json.call_args_list
        if call.args[0].get("type") == "recorder/import_statistics"
    }
    # 1.0*0.20 + 2.0*0.10 = 0.40 added to base 10.0 -> 10.40
    assert imports["zsdis_diportal:cost_total"][-1]["sum"] == 10.4
    assert imports["zsdis_diportal:consumption_total"][-1]["sum"] == 13.0


@pytest.mark.asyncio
async def test_disable_recalculate_costs_updates_supervisor_option():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"

    get_resp = MagicMock()
    get_resp.status = 200
    get_resp.json = AsyncMock(
        return_value={"data": {"options": {"recalculate_costs": True, "log_level": "info"}}}
    )
    get_resp.__aenter__ = AsyncMock(return_value=get_resp)
    get_resp.__aexit__ = AsyncMock(return_value=False)

    post_resp = MagicMock()
    post_resp.status = 200
    post_resp.__aenter__ = AsyncMock(return_value=post_resp)
    post_resp.__aexit__ = AsyncMock(return_value=False)

    session = MagicMock()
    session.closed = False
    session.get = MagicMock(return_value=get_resp)
    session.post = MagicMock(return_value=post_resp)
    ha._session = session

    ok = await ha.disable_recalculate_costs()
    assert ok is True
    sent = session.post.call_args.kwargs["json"]
    assert sent == {"options": {"recalculate_costs": False, "log_level": "info"}}


@pytest.mark.asyncio
async def test_stats_lock_serializes_import_and_recalculate():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"

    active = 0
    max_active = 0
    base_result = {
        cfg["statistic_id"]: [{"start": "2026-01-01T00:00:00+00:00", "sum": 0.0}]
        for cfg in STATISTIC_CONFIG.values()
    }
    recalc_result = {
        "zsdis_diportal:consumption_vt": [{"start": "2026-01-02T08:00:00+00:00", "change": 1.0}],
        "zsdis_diportal:consumption_nt": [{"start": "2026-01-02T08:00:00+00:00", "change": 2.0}],
    }

    def make_ws_ctx(call_idx: int):
        nonlocal active, max_active
        ws = MagicMock()
        ws.send_json = AsyncMock()
        if call_idx == 1:
            ws.receive_json = AsyncMock(
                side_effect=[
                    {"type": "auth_required"},
                    {"type": "auth_ok"},
                    {"id": 1, "result": base_result},
                    *[{"id": i, "success": True} for i in range(2, 8)],
                ]
            )
        else:
            ws.receive_json = AsyncMock(
                side_effect=[
                    {"type": "auth_required"},
                    {"type": "auth_ok"},
                    {"id": 1, "result": recalc_result},
                    {"id": 2, "success": True},
                    {"id": 3, "success": True},
                    {"id": 4, "success": True},
                ]
            )

        class _Ctx:
            async def __aenter__(self_inner):
                nonlocal active, max_active
                active += 1
                max_active = max(max_active, active)
                await asyncio.sleep(0.03)
                return ws

            async def __aexit__(self_inner, *_exc):
                nonlocal active
                active -= 1
                return False

        return _Ctx()

    calls = 0

    def ws_connect(_url):
        nonlocal calls
        calls += 1
        return make_ws_ctx(calls)

    session = MagicMock()
    session.closed = False
    session.ws_connect = MagicMock(side_effect=ws_connect)
    ha._session = session

    record = {
        "date": "2026-01-02",
        "total_kwh": 3.0,
        "vt_kwh": 1.0,
        "nt_kwh": 2.0,
        "intervals": [
            {"measuredAt": "09:00:00", "kwh": 1.0, "is_nt": False},
            {"measuredAt": "12:00:00", "kwh": 2.0, "is_nt": True},
        ],
    }

    r1, r2 = await asyncio.gather(
        ha.import_historical_statistics(
            [record], reset_sums=False, tariff_high_rate=0.18, tariff_low_rate=0.12
        ),
        ha.recalculate_cost_statistics(default_high_rate=0.18, default_low_rate=0.12),
    )
    assert r1 is True
    assert r2 is True
    assert max_active == 1


def test_parse_schedule_blocks_full_day_and_is_nt_active():
    from zsdis_client import _is_nt_active

    parsed = _parse_schedule_blocks([{"from": "00:00:00", "to": "24:00:00"}])
    assert parsed == [(time(0, 0), time.max)]
    assert _is_nt_active(parsed, time(0, 0)) is True
    assert _is_nt_active(parsed, time(12, 30)) is True
    assert _is_nt_active(parsed, time(23, 59, 59)) is True


def test_build_hourly_stats_autumn_dst_fallback_with_missing_first_slot():
    # First 02:15 is missing; second 02:15 must still land in 01:00 UTC (fold=1)
    record = {
        "date": "2026-10-25",
        "total_kwh": 8.0,
        "vt_kwh": 8.0,
        "nt_kwh": 0.0,
        "intervals": [
            {"measuredAt": "02:00:00", "kwh": 1.0, "is_nt": False},  # 00:00 UTC
            {"measuredAt": "02:30:00", "kwh": 1.0, "is_nt": False},  # 00:00 UTC
            {"measuredAt": "02:45:00", "kwh": 1.0, "is_nt": False},  # 00:00 UTC
            {"measuredAt": "02:00:00", "kwh": 1.0, "is_nt": False},  # 01:00 UTC (rollback)
            {"measuredAt": "02:15:00", "kwh": 1.0, "is_nt": False},  # 01:00 UTC (fold=1)
            {"measuredAt": "02:30:00", "kwh": 1.0, "is_nt": False},  # 01:00 UTC (fold=1)
            {"measuredAt": "02:45:00", "kwh": 1.0, "is_nt": False},  # 01:00 UTC (fold=1)
            {"measuredAt": "03:00:00", "kwh": 1.0, "is_nt": False},  # 02:00 UTC
        ],
    }
    stats = _build_hourly_stats([record], "total_kwh", base_sum=0.0)
    assert stats == [
        {"start": "2026-10-25T00:00:00+00:00", "sum": 3.0, "state": 3.0},
        {"start": "2026-10-25T01:00:00+00:00", "sum": 7.0, "state": 4.0},
        {"start": "2026-10-25T02:00:00+00:00", "sum": 8.0, "state": 1.0},
    ]


@pytest.mark.asyncio
async def test_get_current_month_consumption_empty_and_error():
    ha = HomeAssistantIntegration()
    ha.token = "dummy"

    # Empty rows [] -> 0.0 (not None)
    session_empty, _ = _mock_ws_session([
        {"type": "auth_required"},
        {"type": "auth_ok"},
        {"id": 1, "success": True, "result": {"zsdis_diportal:consumption_total": []}},
    ])
    ha._session = session_empty
    assert await ha.get_current_month_consumption(date(2027, 1, 1)) == 0.0

    # WS error response -> None
    session_err, _ = _mock_ws_session([
        {"type": "auth_required"},
        {"type": "auth_ok"},
        {"id": 1, "success": False, "error": {"code": "unknown_error"}},
    ])
    ha._session = session_err
    assert await ha.get_current_month_consumption(date(2027, 1, 1)) is None

    # Non-dict result -> None
    session_bad, _ = _mock_ws_session([
        {"type": "auth_required"},
        {"type": "auth_ok"},
        {"id": 1, "success": True, "result": None},
    ])
    ha._session = session_bad
    assert await ha.get_current_month_consumption(date(2027, 1, 1)) is None
