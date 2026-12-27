import asyncio
import json
import sys
from datetime import date, datetime, time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "zsdis_diportal_client"))

import main


def test_load_config_uses_random_hour_when_update_hour_omitted(tmp_path):
    cfg_file = tmp_path / "options.json"
    cfg_file.write_text(
        json.dumps({"update_hour": None, "tariff_high_rate": 0.21}),
        encoding="utf-8",
    )
    cfg = main.load_config(cfg_file)
    assert cfg["update_hour"] == main._DEFAULT_UPDATE_HOUR
    assert 4 <= cfg["update_hour"] <= 12
    assert cfg["tariff_high_rate"] == 0.21


def test_load_config_respects_explicit_update_hour(tmp_path):
    cfg_file = tmp_path / "options.json"
    cfg_file.write_text(json.dumps({"update_hour": 0}), encoding="utf-8")
    cfg = main.load_config(cfg_file)
    assert cfg["update_hour"] == 0


def test_compute_next_run_never_double_runs_same_day():
    tz = ZoneInfo("Europe/Bratislava")
    now = datetime(2026, 12, 6, 7, 15, 0, tzinfo=tz)

    # Even if random.randint returns 55 (> 15) in the same hour, min_date pushes to tomorrow
    with patch("main.random.randint", return_value=55):
        next_run, label = main.compute_next_run(
            target_hour=7,
            now=now,
            min_date=date(2026, 12, 7),
            randomise_minute=True,
        )
    assert next_run.date() == date(2026, 12, 7)
    assert next_run.hour == 7
    assert next_run.minute == 55
    assert "randomised" in label


def test_compute_next_run_exact_minute():
    tz = ZoneInfo("Europe/Bratislava")
    now = datetime(2026, 12, 6, 6, 30, 0, tzinfo=tz)
    next_run, label = main.compute_next_run(
        target_hour=7,
        now=now,
        min_date=None,
        randomise_minute=False,
    )
    assert next_run == datetime(2026, 12, 6, 7, 0, 0, tzinfo=tz)
    assert label == ":00 (exact)"


@pytest.mark.asyncio
async def test_authenticate_with_backoff_retries_and_notifies():
    client = MagicMock()
    client.ensure_authenticated = AsyncMock(side_effect=[False, False, True])
    ha = MagicMock()
    ha.send_persistent_notification = AsyncMock(return_value=True)
    ha.dismiss_persistent_notification = AsyncMock(return_value=True)
    stop_event = asyncio.Event()

    with patch("main._sleep_interruptible", new=AsyncMock(return_value=False)) as sleep_mock:
        ok = await main.authenticate_with_backoff(
            client, ha, stop_event, delays=(10, 20, 30)
        )

    assert ok is True
    assert client.ensure_authenticated.call_count == 3
    assert [c.args[0] for c in sleep_mock.call_args_list] == [10, 20]
    ha.send_persistent_notification.assert_called_once()
    assert ha.send_persistent_notification.call_args.args[0] == main.AUTH_NOTIFICATION_ID
    ha.dismiss_persistent_notification.assert_called_with(main.AUTH_NOTIFICATION_ID)


def test_incomplete_dates_tracking_and_pruning(tmp_path, monkeypatch):
    state_file = tmp_path / "state.json"
    monkeypatch.setattr(main, "STATE_FILE", state_file)

    state = {"last_imported_date": "2026-12-05", "incomplete_dates": ["2026-11-20"]}
    # Add 2026-12-04 as incomplete
    main.update_incomplete_dates(state, date(2026, 12, 4), is_complete=False, interval_count=60)
    assert state["incomplete_dates"] == ["2026-11-20", "2026-12-04"]

    # Prunes 2026-11-20 (> 7 days before 2026-12-05) and starts at 2026-12-04
    start = main.compute_fetch_start_date(state, date(2026, 12, 5))
    assert state["incomplete_dates"] == ["2026-12-04"]
    assert start == date(2026, 12, 4)

    # Once 2026-12-04 becomes complete, removed and start moves to yesterday + 1
    main.update_incomplete_dates(state, date(2026, 12, 4), is_complete=True, interval_count=96)
    assert state["incomplete_dates"] == []
    assert main.compute_fetch_start_date(state, date(2026, 12, 5)) == date(2026, 12, 6)


@pytest.mark.asyncio
async def test_update_twocaptcha_balance_low_and_ok(tmp_path, monkeypatch):
    state_file = tmp_path / "state.json"
    monkeypatch.setattr(main, "STATE_FILE", state_file)
    state = {}

    client = MagicMock()
    ha = MagicMock()
    ha.publish_twocaptcha_balance = AsyncMock(return_value=True)
    ha.send_persistent_notification = AsyncMock(return_value=True)
    ha.dismiss_persistent_notification = AsyncMock(return_value=True)

    # Low balance (< $0.50) triggers notification
    client.get_twocaptcha_balance = AsyncMock(return_value=0.35)
    bal = await main.update_twocaptcha_balance(client, ha, state)
    assert bal == 0.35
    assert state["last_twocaptcha_balance"] == 0.35
    ha.publish_twocaptcha_balance.assert_called_with(0.35)
    ha.send_persistent_notification.assert_called_once()
    assert ha.send_persistent_notification.call_args.args[0] == main.BALANCE_NOTIFICATION_ID

    # Healthy balance dismisses notification
    client.get_twocaptcha_balance = AsyncMock(return_value=3.50)
    bal = await main.update_twocaptcha_balance(client, ha, state)
    assert bal == 3.50
    ha.dismiss_persistent_notification.assert_called_with(main.BALANCE_NOTIFICATION_ID)


@pytest.mark.asyncio
async def test_sleep_until_next_run_wakes_on_manual_sync_event():
    tz = ZoneInfo("Europe/Bratislava")
    client = MagicMock()
    stop_event = asyncio.Event()
    wake_event = asyncio.Event()

    async def fire_wake():
        await asyncio.sleep(0.05)
        wake_event.set()

    trigger_task = asyncio.create_task(fire_wake())
    with patch("main._now_local", return_value=datetime(2026, 12, 6, 10, 0, 0, tzinfo=tz)):
        should_run = await asyncio.wait_for(
            main.sleep_until_next_run(
                target_hour=7,
                client=client,
                keep_alive=False,
                randomise_minute=False,
                stop_event=stop_event,
                wake_event=wake_event,
            ),
            timeout=2.0,
        )
    await trigger_task

    assert should_run is True
    assert wake_event.is_set() is True


@pytest.mark.asyncio
async def test_resolve_portal_ids_auto_discovery_only():
    client = MagicMock()
    client.auto_discover_ids = AsyncMock(return_value=("51000123", "24ZDP001", "OD"))
    client.set_ids = MagicMock()

    ok = await main.resolve_portal_ids(client, {})

    assert ok is True
    client.auto_discover_ids.assert_awaited_once()
    client.set_ids.assert_called_once_with("51000123", "24ZDP001", "OD")


@pytest.mark.asyncio
async def test_resolve_portal_ids_dp_override_preserves_bp_and_role():
    client = MagicMock()
    client.auto_discover_ids = AsyncMock(return_value=("51000123", "24ZDP001", "OD"))
    client.set_ids = MagicMock()

    ok = await main.resolve_portal_ids(client, {"delivery_point_id": "24ZDP002"})

    assert ok is True
    client.auto_discover_ids.assert_awaited_once()
    client.set_ids.assert_called_once_with("51000123", "24ZDP002", "OD")


@pytest.mark.asyncio
async def test_resolve_portal_ids_both_configured_preserves_discovered_role():
    client = MagicMock()
    client.auto_discover_ids = AsyncMock(return_value=("51000123", "24ZDP001", "OD"))
    client.set_ids = MagicMock()

    ok = await main.resolve_portal_ids(
        client,
        {"business_partner_id": "51009999", "delivery_point_id": "24ZDP999"},
    )

    assert ok is True
    client.auto_discover_ids.assert_awaited_once()
    client.set_ids.assert_called_once_with("51009999", "24ZDP999", "OD")


@pytest.mark.asyncio
async def test_resolve_portal_ids_fallback_when_discovery_fails():
    client = MagicMock()
    client.auto_discover_ids = AsyncMock(return_value=(None, None, "KZ"))
    client.set_ids = MagicMock()

    ok_full = await main.resolve_portal_ids(
        client,
        {"business_partner_id": "51009999", "delivery_point_id": "24ZDP999"},
    )
    assert ok_full is True
    client.set_ids.assert_called_once_with("51009999", "24ZDP999", "KZ")

    client.set_ids.reset_mock()
    ok_partial = await main.resolve_portal_ids(client, {"delivery_point_id": "24ZDP999"})
    assert ok_partial is False
    client.set_ids.assert_not_called()


@pytest.mark.asyncio
async def test_authenticate_with_backoff_stops_immediately_on_rejected_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "STATE_FILE", tmp_path / "state.json")
    state = {}

    client = MagicMock()
    client.ensure_authenticated = AsyncMock(return_value=False)
    client.credentials_rejected = True
    client.credentials_hash = "deadbeef"
    ha = MagicMock()
    ha.send_persistent_notification = AsyncMock(return_value=True)
    ha.dismiss_persistent_notification = AsyncMock(return_value=True)
    stop_event = asyncio.Event()
    stop_event.set()

    ok = await main.authenticate_with_backoff(client, ha, stop_event, state=state)

    assert ok is False
    assert client.ensure_authenticated.call_count == 1
    assert state["failed_credentials_hash"] == "deadbeef"
    ha.send_persistent_notification.assert_awaited_once()
    assert "Invalid Portal Credentials" in ha.send_persistent_notification.call_args.kwargs["title"]


@pytest.mark.asyncio
async def test_fetch_and_publish_day_returns_false_when_stats_import_fails():
    client = MagicMock()
    client.fetch_day = AsyncMock(
        return_value={
            "date": "2026-12-23",
            "total_kwh": 10.0,
            "vt_kwh": 2.0,
            "nt_kwh": 8.0,
            "interval_count": 96,
            "is_complete": True,
            "intervals": [],
        }
    )
    client.fetch_monthly_consumption = AsyncMock(return_value=[])
    ha = MagicMock()
    ha.import_day_statistics = AsyncMock(return_value=False)
    ha.publish_energy_sensors = AsyncMock(return_value=True)
    ha.get_current_month_consumption = AsyncMock(return_value=None)

    ok, day_data = await main.fetch_and_publish_day(
        client,
        ha,
        date(2026, 12, 23),
        {"tariff_high_rate": 0.18, "tariff_low_rate": 0.12},
        [],
    )
    assert ok is False
    assert day_data is not None


@pytest.mark.asyncio
async def test_sync_missing_days_atomic_batch_and_mid_range_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "STATE_FILE", tmp_path / "state.json")
    cfg = {"hdo_primary": "259", "tariff_high_rate": 0.18, "tariff_low_rate": 0.12}
    parser = MagicMock()
    parser.get_intervals_for_date = MagicMock(return_value=[])

    day1 = {
        "date": "2026-12-21",
        "total_kwh": 20.0,
        "vt_kwh": 4.0,
        "nt_kwh": 16.0,
        "interval_count": 96,
        "is_complete": True,
        "intervals": [],
    }
    day2 = {
        "date": "2026-12-22",
        "total_kwh": 25.0,
        "vt_kwh": 5.0,
        "nt_kwh": 20.0,
        "interval_count": 96,
        "is_complete": True,
        "intervals": [],
    }

    # Mid-range failure must NOT mutate incomplete_dates or import partial stats
    state_fail = {"last_imported_date": "2026-12-21", "incomplete_dates": ["2026-12-21"]}
    client_fail = MagicMock()
    client_fail.fetch_day = AsyncMock(side_effect=[day1, {}])
    ha_fail = MagicMock()
    ha_fail.import_historical_statistics = AsyncMock(return_value=True)

    ok_fail = await main.sync_missing_days(
        client_fail, ha_fail, parser, date(2026, 12, 21), date(2026, 12, 22), cfg, state_fail, []
    )
    assert ok_fail is False
    ha_fail.import_historical_statistics.assert_not_awaited()
    assert state_fail["incomplete_dates"] == ["2026-12-21"]

    # Full success imports both days in one batch and publishes sensors once for newest day
    state_ok = {"last_imported_date": "2026-12-21", "incomplete_dates": ["2026-12-21"]}
    client_ok = MagicMock()
    client_ok.fetch_day = AsyncMock(side_effect=[day1, day2])
    client_ok.fetch_monthly_consumption = AsyncMock(
        return_value=[{"billedConsumption": 831.0, "billingPeriod": "2026-11"}]
    )
    ha_ok = MagicMock()
    ha_ok.import_historical_statistics = AsyncMock(return_value=True)
    ha_ok.get_current_month_consumption = AsyncMock(return_value=650.5)
    ha_ok.publish_energy_sensors = AsyncMock(return_value=True)

    ok = await main.sync_missing_days(
        client_ok, ha_ok, parser, date(2026, 12, 21), date(2026, 12, 22), cfg, state_ok, []
    )
    assert ok is True
    ha_ok.import_historical_statistics.assert_awaited_once()
    assert len(ha_ok.import_historical_statistics.call_args.args[0]) == 2
    ha_ok.publish_energy_sensors.assert_awaited_once()
    assert ha_ok.publish_energy_sensors.call_args.kwargs["date_str"] == "2026-12-22"
    assert ha_ok.publish_energy_sensors.call_args.kwargs["current_month_kwh"] == 650.5
    assert state_ok["incomplete_dates"] == []
    assert state_ok["last_imported_date"] == "2026-12-22"


@pytest.mark.asyncio
async def test_update_twocaptcha_balance_custom_threshold(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "STATE_FILE", tmp_path / "state.json")
    state = {}
    client = MagicMock()
    client.get_twocaptcha_balance = AsyncMock(return_value=1.20)
    ha = MagicMock()
    ha.publish_twocaptcha_balance = AsyncMock(return_value=True)
    ha.send_persistent_notification = AsyncMock(return_value=True)
    ha.dismiss_persistent_notification = AsyncMock(return_value=True)

    await main.update_twocaptcha_balance(client, ha, state, low_balance_threshold=2.0)
    ha.send_persistent_notification.assert_awaited_once()

    # Threshold 0 disables low-balance notifications
    ha.send_persistent_notification.reset_mock()
    await main.update_twocaptcha_balance(client, ha, state, low_balance_threshold=0.0)
    ha.send_persistent_notification.assert_not_awaited()
    ha.dismiss_persistent_notification.assert_awaited()


@pytest.mark.asyncio
async def test_run_historical_import_stops_cleanly_on_stop_event(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "STATE_FILE", tmp_path / "state.json")
    state = {"last_imported_date": None, "historical_complete": False}
    stop_event = asyncio.Event()
    stop_event.set()

    client = MagicMock()
    client.fetch_range = AsyncMock(return_value=[])
    ha = MagicMock()

    await main.run_historical_import(
        client,
        ha,
        {"historical_start_date": "2026-12-01", "tariff_high_rate": 0.18, "tariff_low_rate": 0.12},
        state,
        [],
        stop_event=stop_event,
    )
    client.fetch_range.assert_not_awaited()
    assert state["historical_complete"] is False


def test_extract_monthly_info_variants():
    assert main._extract_monthly_info([]) == (None, {})
    kwh, meta = main._extract_monthly_info([
        {
            "billedConsumption": 831.5,
            "year": 2026,
            "month": 11,
            "dateFrom": "2026-11-01",
            "dateTo": "2026-11-30",
        }
    ])
    assert kwh == 831.5
    assert meta["billing_period"] == "2026-11"
    assert meta["period_from"] == "2026-11-01"
    assert meta["period_to"] == "2026-11-30"


@pytest.mark.asyncio
async def test_resolve_portal_ids_with_backoff_retries_and_succeeds():
    client = MagicMock()
    client.auto_discover_ids = AsyncMock(
        side_effect=[(None, None, "KZ"), ("51000123", "24ZDP001", "KZ")]
    )
    client.set_ids = MagicMock()
    stop_event = asyncio.Event()

    with patch("main._sleep_interruptible", new=AsyncMock(return_value=False)) as sleep_mock:
        ok = await main.resolve_portal_ids_with_backoff(
            client, {}, stop_event, delays=(5, 10)
        )
    assert ok is True
    assert sleep_mock.await_count == 1
    client.set_ids.assert_called_once_with("51000123", "24ZDP001", "KZ")


@pytest.mark.asyncio
async def test_tariff_and_sensor_watchdog_recovers_after_ha_restart_and_publishes_price():
    stop_event = asyncio.Event()
    ha = MagicMock()
    ha.entity_exists = AsyncMock(return_value=False)
    ha.publish_energy_sensors = AsyncMock(return_value=True)
    ha.publish_twocaptcha_balance = AsyncMock(return_value=True)
    ha.publish_tariff_sensors = AsyncMock(return_value=True)

    parser = MagicMock()
    parser.get_status_from_cache = MagicMock(
        return_value={
            "primary_tariff": "low",
            "next_switch": "21:30",
            "hdo_primary_active": True,
        }
    )

    state = {
        "last_day_data": {
            "date": "2026-12-25",
            "total_kwh": 32.0,
            "vt_kwh": 4.0,
            "nt_kwh": 28.0,
            "cost": 4.08,
            "tariff_high_rate": 0.18,
            "tariff_low_rate": 0.12,
            "monthly_kwh": 831.0,
            "monthly_meta": {"billing_period": "2026-11"},
            "current_month_kwh": 750.0,
            "current_month_label": "2026-12",
        },
        "last_twocaptcha_balance": 2.49,
    }
    config = {
        "hdo_primary": "259",
        "tariff_high_rate": 0.18,
        "tariff_low_rate": 0.12,
        "tariff_history": [],
    }

    sleep_calls = 0

    async def one_iteration_sleep(_seconds, _stop):
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls == 1:
            return False
        stop_event.set()
        return True

    with patch("main._sleep_interruptible", side_effect=one_iteration_sleep):
        await main.tariff_and_sensor_watchdog(
            ha, parser, config, state, stop_event, interval_seconds=0.01
        )

    ha.publish_energy_sensors.assert_awaited_once()
    assert ha.publish_energy_sensors.call_args.kwargs["current_month_kwh"] == 750.0
    assert ha.publish_energy_sensors.call_args.kwargs["monthly_meta"] == {"billing_period": "2026-11"}
    ha.publish_twocaptcha_balance.assert_awaited_once_with(2.49)
    ha.publish_tariff_sensors.assert_awaited_once()
    assert ha.publish_tariff_sensors.call_args.kwargs["tariff_low_rate"] == 0.12


@pytest.mark.asyncio
async def test_recalculate_costs_watcher_runs_on_event():
    ha = MagicMock()
    ha.recalculate_cost_statistics = AsyncMock(return_value=True)
    recalc_event = asyncio.Event()
    stop_event = asyncio.Event()

    async def trigger_and_stop():
        await asyncio.sleep(0.02)
        recalc_event.set()
        await asyncio.sleep(0.05)
        stop_event.set()

    config = {
        "tariff_high_rate": 0.18,
        "tariff_low_rate": 0.12,
        "tariff_history": ["2025-01-01:0.20:0.14"],
    }
    t = asyncio.create_task(trigger_and_stop())
    await asyncio.wait_for(
        main.recalculate_costs_watcher(ha, config, recalc_event, stop_event),
        timeout=2.0,
    )
    await t

    ha.recalculate_cost_statistics.assert_awaited_once()
    kwargs = ha.recalculate_cost_statistics.call_args.kwargs
    assert kwargs["tariff_history"] == [(date(2025, 1, 1), 0.20, 0.14)]


@pytest.mark.asyncio
async def test_run_historical_import_completes_and_persists_state(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "STATE_FILE", tmp_path / "state.json")
    tz = ZoneInfo("Europe/Bratislava")
    state = {"last_imported_date": None, "historical_complete": False}
    config = {
        "historical_start_date": "2026-12-23",
        "tariff_high_rate": 0.18,
        "tariff_low_rate": 0.12,
        "tariff_history": [],
    }
    client = MagicMock()
    client.fetch_range = AsyncMock(
        return_value=[
            {"date": "2026-12-23", "total_kwh": 30.0, "vt_kwh": 5.0, "nt_kwh": 25.0},
            {"date": "2026-12-24", "total_kwh": 32.0, "vt_kwh": 4.0, "nt_kwh": 28.0},
        ]
    )
    ha = MagicMock()
    ha.import_historical_statistics = AsyncMock(return_value=True)

    with patch("main._now_local", return_value=datetime(2026, 12, 25, 10, 0, tzinfo=tz)):
        await main.run_historical_import(client, ha, config, state, [])

    assert state["historical_complete"] is True
    assert state["last_imported_date"] == "2026-12-24"
    ha.import_historical_statistics.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_tariff_sensors_uses_tariff_history_for_current_price():
    tz = ZoneInfo("Europe/Bratislava")
    ha = MagicMock()
    ha.sync_schedule_helper = AsyncMock(
        side_effect=["schedule.zsdis_nt_schedule", "schedule.zsdis_water_heater_schedule"]
    )
    ha.get_schedule_intervals = AsyncMock(return_value=[(time(0, 30), time(8, 30))])
    ha.publish_tariff_sensors = AsyncMock(return_value=True)

    parser = MagicMock()
    parser.get_current_status = AsyncMock(
        return_value={
            "primary_tariff": "low",
            "next_switch": "08:30",
            "hdo_primary_active": True,
            "schedule_source": "web",
        }
    )
    parser.get_cached_intervals = MagicMock(return_value=[(time(0, 30), time(8, 30))])

    config = {
        "hdo_primary": "259",
        "hdo_water_heater": "246",
        "tariff_high_rate": 0.18,
        "tariff_low_rate": 0.12,
        "tariff_history": ["2027-01-01:0.22:0.15"],
    }
    with patch("main._now_local", return_value=datetime(2027, 1, 5, 10, 0, tzinfo=tz)):
        _status, sot = await main.update_tariff_sensors(ha, parser, config)

    assert sot == [(time(0, 30), time(8, 30))]
    ha.publish_tariff_sensors.assert_awaited_once()
    assert ha.publish_tariff_sensors.call_args.kwargs["tariff_high_rate"] == 0.22
    assert ha.publish_tariff_sensors.call_args.kwargs["tariff_low_rate"] == 0.15


@pytest.mark.asyncio
async def test_sync_missing_days_uses_today_local_for_current_month_label(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "STATE_FILE", tmp_path / "state.json")
    tz = ZoneInfo("Europe/Bratislava")
    cfg = {"hdo_primary": "259", "tariff_high_rate": 0.18, "tariff_low_rate": 0.12}
    parser = MagicMock()
    parser.get_intervals_for_date = MagicMock(return_value=[])
    state = {"last_imported_date": "2026-12-30", "incomplete_dates": []}

    day_dec31 = {
        "date": "2026-12-31",
        "total_kwh": 20.0,
        "vt_kwh": 5.0,
        "nt_kwh": 15.0,
        "interval_count": 96,
        "is_complete": True,
        "intervals": [],
    }
    client = MagicMock()
    client.fetch_day = AsyncMock(return_value=day_dec31)
    client.fetch_monthly_consumption = AsyncMock(return_value=[])
    ha = MagicMock()
    ha.import_historical_statistics = AsyncMock(return_value=True)
    ha.get_current_month_consumption = AsyncMock(return_value=0.0)
    ha.publish_energy_sensors = AsyncMock(return_value=True)

    with patch("main._now_local", return_value=datetime(2027, 1, 1, 7, 15, tzinfo=tz)):
        ok = await main.sync_missing_days(
            client, ha, parser, date(2026, 12, 31), date(2026, 12, 31), cfg, state, []
        )

    assert ok is True
    ha.get_current_month_consumption.assert_awaited_once_with(date(2027, 1, 1))
    assert ha.publish_energy_sensors.call_args.kwargs["current_month_label"] == "2027-01"
    assert ha.publish_energy_sensors.call_args.kwargs["current_month_kwh"] == 0.0
    assert state["last_day_data"]["current_month_label"] == "2027-01"


@pytest.mark.asyncio
async def test_authenticate_with_backoff_keeps_failed_hash_when_cookie_auth_succeeds(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(main, "STATE_FILE", tmp_path / "state.json")
    stop_event = asyncio.Event()
    ha = MagicMock()
    ha.dismiss_persistent_notification = AsyncMock(return_value=True)

    # Cookie auth succeeds, but credentials are still rejected -> keep failed_credentials_hash
    state_rejected = {"failed_credentials_hash": "bad-hash"}
    client_rejected = MagicMock()
    client_rejected.ensure_authenticated = AsyncMock(return_value=True)
    client_rejected.credentials_rejected = True

    ok = await main.authenticate_with_backoff(
        client_rejected, ha, stop_event, state=state_rejected
    )
    assert ok is True
    assert state_rejected["failed_credentials_hash"] == "bad-hash"

    # When credentials_rejected is False -> clear failed_credentials_hash
    state_ok = {"failed_credentials_hash": "old-hash"}
    client_ok = MagicMock()
    client_ok.ensure_authenticated = AsyncMock(return_value=True)
    client_ok.credentials_rejected = False

    ok2 = await main.authenticate_with_backoff(client_ok, ha, stop_event, state=state_ok)
    assert ok2 is True
    assert "failed_credentials_hash" not in state_ok


@pytest.mark.asyncio
async def test_main_starts_listeners_early_and_keeps_recalc_flag_on_failure(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(main, "STATE_FILE", tmp_path / "state.json")
    events_order: list[str] = []

    ha = MagicMock()
    ha.close = AsyncMock()
    ha.disable_recalculate_costs = AsyncMock(return_value=True)

    async def fake_listener(_sync_ev, stop_ev, recalculate_event=None):
        events_order.append("listener_started")
        await stop_ev.wait()

    async def fake_watcher(_ha, _cfg, _recalc_ev, stop_ev):
        events_order.append("watcher_started")
        await stop_ev.wait()

    async def fake_recalc(**_kwargs):
        await asyncio.sleep(0)
        events_order.append("recalc_ran")
        return False

    ha.listen_for_sync_events = fake_listener
    ha.recalculate_cost_statistics = AsyncMock(side_effect=fake_recalc)

    client = MagicMock()
    client.close = AsyncMock()
    parser = MagicMock()
    parser.close = AsyncMock()

    config = {
        "log_level": "info",
        "recalculate_costs": True,
        "tariff_high_rate": 0.18,
        "tariff_low_rate": 0.12,
    }

    with (
        patch("main.load_config", return_value=config),
        patch("main.load_state", return_value={}),
        patch("main.HomeAssistantIntegration", return_value=ha),
        patch("main.ZSDISClient", return_value=client),
        patch("main.HDOParser", return_value=parser),
        patch("main.recalculate_costs_watcher", side_effect=fake_watcher),
        patch("main.authenticate_with_backoff", new=AsyncMock(return_value=False)),
        patch("main._register_signal_handlers"),
    ):
        await main.main()

    assert events_order[0:2] == ["listener_started", "watcher_started"]
    assert "recalc_ran" in events_order
    ha.disable_recalculate_costs.assert_not_awaited()
