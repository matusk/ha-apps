#!/usr/bin/env python3
"""
ZSDIS Diportal Client — main entry point.

Runs once per day at a configured (or randomly chosen) hour and a
randomised minute within that hour, fetches the previous day's data,
publishes it to Home Assistant, and back-fills historical records on
first run.
"""

import asyncio
import json
import logging
import os
import random
import signal
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Optional

from hdo_parser import HDOParser, get_slovak_tz
from ha_integration import HomeAssistantIntegration
from zsdis_client import ZSDISClient

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)-8s %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
)
logger = logging.getLogger(__name__)

STATE_FILE = Path(os.environ.get('STATE_FILE', '/data/state.json'))
CONFIG_PATH = Path(os.environ.get('CONFIG_PATH', '/data/options.json'))

# Randomised once per process start so config reloads don't re-roll the hour.
_DEFAULT_UPDATE_HOUR: int = random.randint(4, 12)


def _now_local() -> datetime:
    return datetime.now(tz=get_slovak_tz())


# ─── Config ──────────────────────────────────────────────────────────────────

def load_config(config_path: Optional[Path] = None) -> dict:
    """Load add-on options from JSON, falling back to safe defaults."""
    path = config_path or CONFIG_PATH
    defaults: dict = {
        'cookie_string': '',
        'twocaptcha_api_key': '',
        'portal_username': '',
        'portal_password': '',
        'delivery_point_id': '',
        'business_partner_id': '',
        'hdo_primary': '',
        'hdo_water_heater': '',
        'tariff_high_rate': 0.18,
        'tariff_low_rate': 0.12,
        'update_hour': _DEFAULT_UPDATE_HOUR,
        'historical_start_date': '2024-01-01',
        'historical_import': True,
        'force_reimport': False,
        'keep_alive_ping': False,
        'log_level': 'info',
        'randomise_run_minute': True,
    }
    if path.exists():
        try:
            cfg = json.loads(path.read_text(encoding='utf-8'))
            for k, v in cfg.items():
                if v != '' and v is not None:
                    defaults[k] = v
        except Exception as e:
            logger.error(f"Config load error: {e}")

    try:
        hour = int(defaults['update_hour'])
        defaults['update_hour'] = max(0, min(23, hour))
    except (TypeError, ValueError):
        defaults['update_hour'] = _DEFAULT_UPDATE_HOUR

    return defaults


# ─── State persistence ────────────────────────────────────────────────────────

def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding='utf-8'))
        except Exception:
            pass
    return {'last_imported_date': None, 'historical_complete': False}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding='utf-8')


# ─── Scheduling ───────────────────────────────────────────────────────────────

async def _sleep_interruptible(
    seconds: float,
    stop_event: Optional[asyncio.Event] = None,
) -> bool:
    """
    Sleep up to *seconds*, returning True early if *stop_event* is set.
    """
    if seconds <= 0:
        return bool(stop_event and stop_event.is_set())
    if stop_event is None:
        await asyncio.sleep(seconds)
        return False
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)
        return True
    except asyncio.TimeoutError:
        return False


def compute_next_run(
    target_hour: int,
    now: Optional[datetime] = None,
    min_date: Optional[date] = None,
    randomise_minute: bool = True,
) -> tuple[datetime, str]:
    """
    Compute the next scheduled run datetime and human-readable minute label.

    If *min_date* is given, the resulting date will never be earlier than *min_date*,
    preventing a second run on the same calendar day when *randomise_minute* picks
    a later minute within the same hour.
    """
    current_now = now or _now_local()
    if randomise_minute:
        run_minute = random.randint(1, 59)
        minute_label = f":{run_minute:02d} (randomised)"
    else:
        run_minute = 0
        minute_label = ":00 (exact)"

    next_run = current_now.replace(
        hour=target_hour, minute=run_minute, second=0, microsecond=0
    )
    if next_run <= current_now:
        next_run += timedelta(days=1)

    if min_date is not None and next_run.date() < min_date:
        next_run = datetime.combine(
            min_date,
            time(target_hour, run_minute),
            tzinfo=current_now.tzinfo,
        )

    return next_run, minute_label


async def sleep_until_next_run(
    target_hour: int,
    client: ZSDISClient,
    keep_alive: bool = False,
    randomise_minute: bool = True,
    min_date: Optional[date] = None,
    stop_event: Optional[asyncio.Event] = None,
) -> bool:
    """
    Sleep until the next occurrence of *target_hour*.

    Returns True if woken normally for the scheduled run, or False if cancelled
    via *stop_event*.
    """
    now = _now_local()
    next_run, minute_label = compute_next_run(
        target_hour,
        now=now,
        min_date=min_date,
        randomise_minute=randomise_minute,
    )

    total_wait = max(0.0, (next_run - now).total_seconds())
    logger.info(
        f"Next data fetch at {next_run.strftime('%Y-%m-%d %H:%M:%S')} "
        f"(in {total_wait/3600:.1f}h, minute {minute_label})"
    )

    if not keep_alive:
        stopped = await _sleep_interruptible(total_wait, stop_event)
        return not stopped

    while True:
        if stop_event and stop_event.is_set():
            return False

        now = _now_local()
        wait_seconds = (next_run - now).total_seconds()
        if wait_seconds <= 0:
            return True

        ping_interval = random.randint(1200, 2400)
        if wait_seconds > ping_interval:
            if await _sleep_interruptible(ping_interval, stop_event):
                return False
            logger.debug(
                f"Pinging ZSDIS portal to keep session alive (slept {ping_interval // 60}m)..."
            )
            if not await client.is_session_valid():
                logger.info("Session expired during idle — re-authenticating...")
                if not await client.ensure_authenticated():
                    return True
        else:
            stopped = await _sleep_interruptible(wait_seconds, stop_event)
            return not stopped


# ─── Core tasks ───────────────────────────────────────────────────────────────

async def fetch_and_publish_day(
    client: ZSDISClient,
    ha: HomeAssistantIntegration,
    target_date: date,
    config: dict,
    nt_intervals: list,
) -> tuple[bool, Optional[dict]]:
    """Fetch one day's data and push sensors + statistics to HA."""
    logger.info(f"Fetching data for {target_date}...")
    data = await client.fetch_day(target_date, nt_intervals)

    if not data:
        logger.warning(f"No data returned for {target_date}")
        return False, None

    vt = data['vt_kwh']
    nt = data['nt_kwh']
    total = data['total_kwh']
    high_rate = float(config['tariff_high_rate'])
    low_rate = float(config['tariff_low_rate'])
    cost = vt * high_rate + nt * low_rate

    logger.info(f"  Total={total:.3f} kWh  VT={vt:.3f}  NT={nt:.3f}  Cost={cost:.2f}€")

    monthly_kwh = None
    try:
        monthly_data = await client.fetch_monthly_consumption()
        if monthly_data:
            monthly_kwh = monthly_data[0].get('billedConsumption')
    except Exception as e:
        logger.warning(f"Could not fetch monthly consumption: {e}")

    ok = await ha.publish_energy_sensors(
        date_str=str(target_date),
        total_kwh=total,
        vt_kwh=vt,
        nt_kwh=nt,
        cost_eur=cost,
        tariff_high_rate=high_rate,
        tariff_low_rate=low_rate,
        monthly_kwh=monthly_kwh,
    )

    if ok:
        stat_ok = await ha.import_day_statistics(
            data,
            tariff_high_rate=high_rate,
            tariff_low_rate=low_rate,
        )
        if not stat_ok:
            logger.warning(
                f"Statistics import failed for {target_date} — Energy Dashboard may lag"
            )

    last_day_data = {
        'date': str(target_date),
        'total_kwh': total,
        'vt_kwh': vt,
        'nt_kwh': nt,
        'cost': cost,
        'monthly_kwh': monthly_kwh,
        'tariff_high_rate': high_rate,
        'tariff_low_rate': low_rate,
    }
    return ok, last_day_data


async def run_historical_import(
    client: ZSDISClient,
    ha: HomeAssistantIntegration,
    config: dict,
    state: dict,
    nt_intervals: list,
) -> None:
    """Import missing historical data into HA statistics batch-by-batch."""
    if state.get('historical_complete'):
        logger.info("Historical import already completed — skipping")
        return

    start_str = config.get('historical_start_date', '2024-01-01')
    try:
        start_date = date.fromisoformat(start_str)
    except ValueError:
        logger.error(f"Invalid historical_start_date: {start_str}")
        return

    is_fresh_start = not state.get('last_imported_date')
    last_str = state.get('last_imported_date')
    if last_str:
        try:
            resume_date = date.fromisoformat(last_str) + timedelta(days=1)
            if resume_date > start_date:
                start_date = resume_date
        except ValueError:
            pass

    yesterday = _now_local().date() - timedelta(days=1)
    if start_date > yesterday:
        logger.info("No historical dates to import")
        state['historical_complete'] = True
        save_state(state)
        return

    total_days = (yesterday - start_date).days + 1
    logger.info(f"Historical import: {start_date} -> {yesterday} ({total_days} days)")
    if nt_intervals:
        logger.info(f"  Using current NT intervals for VT/NT split: {nt_intervals}")
    else:
        logger.info("  No NT intervals — all historical consumption will be treated as VT")

    current = start_date
    batch_num = 0
    imported_any = False
    had_error = False

    high_rate = float(config['tariff_high_rate'])
    low_rate = float(config['tariff_low_rate'])

    while current <= yesterday:
        batch_end = min(current + timedelta(days=29), yesterday)
        batch_num += 1
        logger.info(f"  Batch {batch_num}: {current} -> {batch_end}")

        records = await client.fetch_range(current, batch_end, nt_intervals)
        if records:
            ok = await ha.import_historical_statistics(
                records,
                reset_sums=is_fresh_start,
                tariff_high_rate=high_rate,
                tariff_low_rate=low_rate,
            )
            if not ok:
                logger.error(
                    f"Historical statistics import failed for batch {current} -> {batch_end} — will retry next run"
                )
                had_error = True
                break
            is_fresh_start = False
            imported_any = True
            state['last_imported_date'] = str(batch_end)
            save_state(state)

        current = batch_end + timedelta(days=1)
        if current <= yesterday:
            logger.info("  Pausing 10s between batches...")
            await asyncio.sleep(10)

    if not had_error:
        if imported_any:
            logger.info("Historical import complete")
            state['last_imported_date'] = str(yesterday)
        else:
            logger.warning("No historical records fetched (portal may have limited history)")
        state['historical_complete'] = True
        save_state(state)


async def update_tariff_sensors(
    ha: HomeAssistantIntegration,
    parser: HDOParser,
    config: dict,
) -> tuple[dict, list]:
    """Fetch current HDO schedule, sync to HA Schedule Helpers, and publish tariff sensors."""
    status = await parser.get_current_status()
    primary_code = config.get('hdo_primary', '')
    wh_code = config.get('hdo_water_heater', '')

    intervals_primary = parser.get_cached_intervals(primary_code)
    primary_entity_id = None
    if primary_code:
        primary_entity_id = await ha.sync_schedule_helper(
            name="ZSDIS NT Schedule",
            icon="mdi:home-clock-outline",
            intervals=intervals_primary,
        )
        if primary_entity_id:
            logger.info(f"Synced primary schedule to helper: {primary_entity_id}")

    intervals_wh = parser.get_cached_intervals(wh_code)
    if wh_code:
        wh_entity_id = await ha.sync_schedule_helper(
            name="ZSDIS Water Heater Schedule",
            icon="mdi:water-boiler",
            intervals=intervals_wh,
        )
        if wh_entity_id:
            logger.info(f"Synced water heater schedule to helper: {wh_entity_id}")

    sot_intervals: list = []
    if primary_entity_id:
        sot_intervals = await ha.get_schedule_intervals(primary_entity_id)

    if not sot_intervals:
        logger.info("Using freshly scraped intervals as SoT fallback (history unavailable yet).")
        sot_intervals = intervals_primary

    await ha.publish_tariff_sensors(
        current_tariff=status.get('primary_tariff', 'unknown'),
        next_switch=status.get('next_switch', 'unknown'),
        hdo_primary_active=status.get('hdo_primary_active', False),
        primary_code=primary_code,
    )
    logger.info(
        f"  Tariff: {status.get('primary_tariff', 'unknown')}, "
        f"next switch: {status.get('next_switch', 'unknown')} "
        f"(source: {status.get('schedule_source', 'unknown')})"
    )
    return status, sot_intervals


async def tariff_and_sensor_watchdog(
    ha: HomeAssistantIntegration,
    parser: HDOParser,
    config: dict,
    state: dict,
    stop_event: asyncio.Event,
    interval_seconds: float = 60.0,
) -> None:
    """
    Background loop that:
      1. Keeps sensor.zsdis_current_tariff accurate across HDO switching boundaries
         using cached intervals (no external HTTP calls).
      2. Detects Home Assistant Core restarts (missing sensor.zsdis_last_sync) and
         immediately re-publishes cached energy and tariff sensors.
    """
    primary_code = config.get('hdo_primary', '')
    last_tariff_key: Optional[tuple[str, str]] = None

    while not stop_event.is_set():
        stopped = await _sleep_interruptible(interval_seconds, stop_event)
        if stopped:
            break

        try:
            ha_restarted = not await ha.entity_exists('sensor.zsdis_last_sync')
            if ha_restarted:
                logger.info("Detected missing ZSDIS sensors (HA restarted?) — re-publishing cached states...")
                last_day = state.get('last_day_data')
                if last_day:
                    await ha.publish_energy_sensors(
                        date_str=last_day['date'],
                        total_kwh=last_day['total_kwh'],
                        vt_kwh=last_day['vt_kwh'],
                        nt_kwh=last_day['nt_kwh'],
                        cost_eur=last_day['cost'],
                        tariff_high_rate=last_day['tariff_high_rate'],
                        tariff_low_rate=last_day['tariff_low_rate'],
                        monthly_kwh=last_day.get('monthly_kwh'),
                    )

            if primary_code:
                status = parser.get_status_from_cache()
                tariff_key = (
                    status.get('primary_tariff', 'unknown'),
                    status.get('next_switch', 'unknown'),
                )
                if ha_restarted or tariff_key != last_tariff_key:
                    await ha.publish_tariff_sensors(
                        current_tariff=tariff_key[0],
                        next_switch=tariff_key[1],
                        hdo_primary_active=status.get('hdo_primary_active', False),
                        primary_code=primary_code,
                    )
                    last_tariff_key = tariff_key
        except Exception as e:
            logger.debug(f"Watchdog iteration error: {e}")


# ─── Main ─────────────────────────────────────────────────────────────────────

def _register_signal_handlers(stop_event: asyncio.Event) -> None:
    """Register SIGTERM/SIGINT handlers when supported by the event loop."""
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass


async def main() -> None:
    logger.info("=" * 60)
    logger.info("ZSDIS Diportal Client starting...")
    logger.info("=" * 60)

    config = load_config()
    state = load_state()

    log_level = str(config.get('log_level', 'info')).upper()
    logging.getLogger().setLevel(getattr(logging, log_level, logging.INFO))

    cookie_string = config.get('cookie_string', '')
    update_hour = int(config.get('update_hour', _DEFAULT_UPDATE_HOUR))
    keep_alive_ping = bool(config.get('keep_alive_ping', False))
    randomise_run_minute = bool(config.get('randomise_run_minute', True))

    stop_event = asyncio.Event()
    _register_signal_handlers(stop_event)

    ha = HomeAssistantIntegration()
    client = ZSDISClient(
        cookie_string=cookie_string,
        twocaptcha_api_key=config.get('twocaptcha_api_key', ''),
        portal_username=config.get('portal_username', ''),
        portal_password=config.get('portal_password', ''),
        delivery_point_id=config.get('delivery_point_id', ''),
        business_partner_id=config.get('business_partner_id', ''),
    )
    parser = HDOParser(
        primary_code=config.get('hdo_primary', ''),
        water_heater_code=config.get('hdo_water_heater', ''),
    )
    watchdog_task: Optional[asyncio.Task] = None

    try:
        # ── Force Re-import ──
        if config.get('force_reimport', False):
            logger.warning("FORCE RE-IMPORT enabled — resetting historical state")
            state['historical_complete'] = False
            state['last_imported_date'] = None
            save_state(state)
            await ha.disable_force_reimport()

        # ── Authentication ──
        logger.info("Authenticating with diportal.sk...")
        authenticated = await client.ensure_authenticated()

        if not authenticated:
            logger.warning("Waiting for manual cookie bootstrap (or shutdown)...")
            while not stop_event.is_set():
                if await _sleep_interruptible(3600, stop_event):
                    break
            return

        logger.info("Authenticated!")

        # ── Auto-Discover IDs ──
        dp_id = config.get('delivery_point_id', '')
        bp_id = config.get('business_partner_id', '')

        if not dp_id or not bp_id:
            logger.info("IDs not provided in config — attempting auto-discovery...")
            discovered_bp, discovered_dp, _ = await client.auto_discover_ids()
            if not discovered_bp or not discovered_dp:
                logger.error(
                    "Auto-discovery failed. Please provide delivery_point_id and "
                    "business_partner_id manually in the Add-on configuration."
                )
                sys.exit(1)
        else:
            client.set_ids(bp_id, dp_id)

        # ── HDO status & Tariff sensors ──
        _, nt_intervals = await update_tariff_sensors(ha, parser, config)

        # ── Historical import (first run only) ──
        if config.get('historical_import', True) and not state.get('historical_complete'):
            logger.info("Starting historical data import...")
            await run_historical_import(client, ha, config, state, nt_intervals)

        # ── Fetch any missing days immediately on startup ──
        yesterday = _now_local().date() - timedelta(days=1)
        last_imported_str = state.get('last_imported_date')
        last_day_data = state.get('last_day_data')

        if last_day_data and last_day_data.get('date') == str(yesterday):
            logger.info(f"Restoring sensors for {yesterday} from state...")
            await ha.publish_energy_sensors(
                date_str=last_day_data['date'],
                total_kwh=last_day_data['total_kwh'],
                vt_kwh=last_day_data['vt_kwh'],
                nt_kwh=last_day_data['nt_kwh'],
                cost_eur=last_day_data['cost'],
                tariff_high_rate=last_day_data['tariff_high_rate'],
                tariff_low_rate=last_day_data['tariff_low_rate'],
                monthly_kwh=last_day_data.get('monthly_kwh'),
            )

        if last_imported_str:
            start_fetch_date = date.fromisoformat(last_imported_str) + timedelta(days=1)
            if start_fetch_date > yesterday and not last_day_data:
                start_fetch_date = yesterday
        else:
            start_fetch_date = yesterday

        if start_fetch_date <= yesterday:
            current = start_fetch_date
            while current <= yesterday and not stop_event.is_set():
                ok, day_data = await fetch_and_publish_day(
                    client, ha, current, config, nt_intervals
                )
                if ok:
                    state['last_imported_date'] = str(current)
                    if day_data:
                        state['last_day_data'] = day_data
                    save_state(state)
                else:
                    break
                current += timedelta(days=1)

        # ── Start background watchdog for tariff updates & HA restarts ──
        watchdog_task = asyncio.create_task(
            tariff_and_sensor_watchdog(ha, parser, config, state, stop_event)
        )

        # ── Main loop: run once daily at update_hour (configurable minute) ──
        minute_mode = "randomised (1–59)" if randomise_run_minute else "exact (:00)"
        logger.info(
            f"Init complete. Running daily at {update_hour:02d}:XX — "
            f"minute mode: {minute_mode}"
        )

        min_next_date: Optional[date] = None

        while not stop_event.is_set():
            should_run = await sleep_until_next_run(
                update_hour,
                client,
                keep_alive=keep_alive_ping,
                randomise_minute=randomise_run_minute,
                min_date=min_next_date,
                stop_event=stop_event,
            )
            if not should_run or stop_event.is_set():
                break

            run_date = _now_local().date()
            logger.info("=" * 40)
            logger.info(f"Daily run — {_now_local().strftime('%Y-%m-%d %H:%M')}")

            max_retries = 3
            retry_delay_seconds = 15 * 60

            for attempt in range(1, max_retries + 1):
                if stop_event.is_set():
                    break

                if not await client.is_session_valid():
                    logger.info("Session expired — re-authenticating...")
                    if not await client.ensure_authenticated():
                        logger.error(
                            f"Re-authentication failed (attempt {attempt}/{max_retries})"
                        )
                        if attempt < max_retries:
                            await _sleep_interruptible(retry_delay_seconds, stop_event)
                        continue

                parser.invalidate_cache()
                _, nt_intervals = await update_tariff_sensors(ha, parser, config)

                yesterday = _now_local().date() - timedelta(days=1)
                last_imported_str = state.get('last_imported_date')
                if last_imported_str:
                    start_fetch_date = (
                        date.fromisoformat(last_imported_str) + timedelta(days=1)
                    )
                else:
                    start_fetch_date = yesterday

                if start_fetch_date > yesterday:
                    logger.info("Daily data is already up to date")
                    break

                all_ok = True
                current = start_fetch_date
                while current <= yesterday and not stop_event.is_set():
                    ok, day_data = await fetch_and_publish_day(
                        client, ha, current, config, nt_intervals
                    )
                    if ok:
                        state['last_imported_date'] = str(current)
                        if day_data:
                            state['last_day_data'] = day_data
                        save_state(state)
                    else:
                        all_ok = False
                        break
                    current += timedelta(days=1)

                if all_ok:
                    logger.info("Daily run complete")
                    break
                logger.warning(f"Data fetch failed (attempt {attempt}/{max_retries})")
                if attempt < max_retries:
                    logger.info("Retrying in 15 minutes...")
                    await _sleep_interruptible(retry_delay_seconds, stop_event)
                else:
                    logger.error("All retries exhausted — will retry tomorrow")

            min_next_date = run_date + timedelta(days=1)

    finally:
        stop_event.set()
        if watchdog_task and not watchdog_task.done():
            watchdog_task.cancel()
            try:
                await watchdog_task
            except asyncio.CancelledError:
                pass
        await client.close()
        await parser.close()
        await ha.close()
        logger.info("ZSDIS Diportal Client stopped cleanly.")


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Stopped by user")
    except Exception as e:
        logger.exception(f"Fatal error: {e}")
        sys.exit(1)
