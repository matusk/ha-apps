import asyncio
import json
import sys
from datetime import date, datetime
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
