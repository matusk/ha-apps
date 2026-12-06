import asyncio
import sys
from datetime import datetime, time, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "zsdis_diportal_client"))

from ha_integration import (
    HomeAssistantIntegration,
    STATISTIC_CONFIG,
    _build_hourly_stats,
    _format_schedule_intervals,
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
        {"start": f"2026-01-01T00:00:00+00:00", "sum": float(i), "state": 1.0}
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
