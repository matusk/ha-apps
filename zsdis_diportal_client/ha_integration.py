#!/usr/bin/env python3
"""
Home Assistant integration — publishes sensor states, schedule helpers,
and external statistics via the HA Supervisor REST and WebSocket APIs.
"""

import asyncio
import logging
import os
import urllib.parse
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

import aiohttp

from hdo_parser import get_slovak_tz

logger = logging.getLogger(__name__)

HA_BASE = 'http://supervisor/core'
HA_WS_URL = 'ws://supervisor/core/api/websocket'

STATISTICS_CHUNK_SIZE = 2000
SYNC_EVENT_NAME = 'zsdis_diportal_sync'

STATISTIC_CONFIG = {
    'total_kwh': {
        'statistic_id': 'zsdis_diportal:consumption_total',
        'name': 'ZSDIS Consumption Total',
        'unit': 'kWh',
        'unit_class': 'energy',
        'precision': 3,
    },
    'vt_kwh': {
        'statistic_id': 'zsdis_diportal:consumption_vt',
        'name': 'ZSDIS Consumption VT (High Tariff)',
        'unit': 'kWh',
        'unit_class': 'energy',
        'precision': 3,
    },
    'nt_kwh': {
        'statistic_id': 'zsdis_diportal:consumption_nt',
        'name': 'ZSDIS Consumption NT (Low Tariff)',
        'unit': 'kWh',
        'unit_class': 'energy',
        'precision': 3,
    },
    'cost_total': {
        'statistic_id': 'zsdis_diportal:cost_total',
        'name': 'ZSDIS Cost Total',
        'unit': 'EUR',
        'unit_class': None,
        'precision': 4,
    },
    'cost_vt': {
        'statistic_id': 'zsdis_diportal:cost_vt',
        'name': 'ZSDIS Cost VT (High Tariff)',
        'unit': 'EUR',
        'unit_class': None,
        'precision': 4,
    },
    'cost_nt': {
        'statistic_id': 'zsdis_diportal:cost_nt',
        'name': 'ZSDIS Cost NT (Low Tariff)',
        'unit': 'EUR',
        'unit_class': None,
        'precision': 4,
    },
}


def _local_hour_to_utc(date_str: str, hour_int: int) -> datetime:
    """Convert a local Europe/Bratislava date + hour into a UTC datetime."""
    tz = get_slovak_tz()
    base_date = date.fromisoformat(date_str)
    if hour_int >= 24:
        base_date += timedelta(days=hour_int // 24)
        hour_int = hour_int % 24
    local_dt = datetime(
        base_date.year, base_date.month, base_date.day, hour_int, 0, 0, tzinfo=tz
    )
    return local_dt.astimezone(timezone.utc)


def _day_start_utc(date_str: str) -> datetime:
    """Return midnight Europe/Bratislava for date_str converted to UTC."""
    return _local_hour_to_utc(date_str, 0)


def _format_schedule_intervals(intervals: list[tuple[time, time]]) -> list[dict[str, str]]:
    """
    Convert (start, end) time tuples into HA schedule helper entries.

    HA schedule helpers require from < to within a single 00:00:00–24:00:00 day,
    so overnight intervals (e.g. 22:00–06:00) are split at midnight.
    """
    formatted: list[dict[str, str]] = []
    for start, end in intervals:
        if start <= end:
            if start < end:
                formatted.append({
                    'from': start.strftime('%H:%M:%S'),
                    'to': end.strftime('%H:%M:%S'),
                })
        else:
            formatted.append({
                'from': start.strftime('%H:%M:%S'),
                'to': '24:00:00',
            })
            if end != time(0, 0):
                formatted.append({
                    'from': '00:00:00',
                    'to': end.strftime('%H:%M:%S'),
                })
    return formatted


def _parse_stat_start_utc(raw_start) -> Optional[datetime]:
    """Parse recorder statistic 'start' (epoch ms or ISO string) into UTC datetime."""
    if isinstance(raw_start, (int, float)):
        # HA recorder WS returns milliseconds since epoch
        seconds = raw_start / 1000.0 if raw_start > 1e11 else raw_start
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    if isinstance(raw_start, str):
        try:
            dt = datetime.fromisoformat(raw_start)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            return None
    return None


def _compute_record_value(record: dict, field: str, high_rate: float, low_rate: float) -> float:
    """Compute a daily fallback value when 15-minute intervals are absent."""
    if field == 'cost_vt':
        return float(record.get('vt_kwh', 0) or 0) * high_rate
    if field == 'cost_nt':
        return float(record.get('nt_kwh', 0) or 0) * low_rate
    if field == 'cost_total':
        return (
            float(record.get('vt_kwh', 0) or 0) * high_rate
            + float(record.get('nt_kwh', 0) or 0) * low_rate
        )
    return float(record.get(field, 0) or 0)


def _compute_interval_value(
    kwh: float,
    is_nt: bool,
    field: str,
    high_rate: float,
    low_rate: float,
) -> float:
    """Compute a single 15-minute interval contribution for energy or cost stats."""
    if field == 'vt_kwh':
        return 0.0 if is_nt else kwh
    if field == 'nt_kwh':
        return kwh if is_nt else 0.0
    if field == 'cost_vt':
        return 0.0 if is_nt else kwh * high_rate
    if field == 'cost_nt':
        return kwh * low_rate if is_nt else 0.0
    if field == 'cost_total':
        return kwh * (low_rate if is_nt else high_rate)
    return kwh


def _build_hourly_stats(
    daily_records: list[dict],
    field: str,
    base_sum: float = 0.0,
    tariff_high_rate: float = 0.0,
    tariff_low_rate: float = 0.0,
) -> list[dict]:
    """
    Build chronological hourly recorder statistics in UTC from daily records.

    Aggregates 15-minute intervals into UTC hour buckets so DST transitions
    never create duplicate timestamps.
    """
    precision = STATISTIC_CONFIG.get(field, {}).get('precision', 3)
    utc_hourly_sums: dict[datetime, float] = {}

    for record in sorted(daily_records, key=lambda r: r['date']):
        date_str = record['date']
        intervals = record.get('intervals')
        if not intervals:
            val = _compute_record_value(record, field, tariff_high_rate, tariff_low_rate)
            utc_start = _day_start_utc(date_str)
            utc_hourly_sums[utc_start] = utc_hourly_sums.get(utc_start, 0.0) + val
            continue

        for iv in intervals:
            kwh = float(iv.get('kwh', 0) or 0)
            is_nt = bool(iv.get('is_nt', False))
            val = _compute_interval_value(
                kwh, is_nt, field, tariff_high_rate, tariff_low_rate
            )

            time_str = iv.get('measuredAt') or '00:00:00'
            try:
                hour_int = int(time_str.split(':')[0])
            except ValueError:
                hour_int = 0

            utc_start = _local_hour_to_utc(date_str, hour_int)
            utc_hourly_sums[utc_start] = utc_hourly_sums.get(utc_start, 0.0) + val

    stats: list[dict] = []
    cumulative = float(base_sum)
    for utc_start in sorted(utc_hourly_sums.keys()):
        val = utc_hourly_sums[utc_start]
        cumulative += val
        stats.append({
            'start': utc_start.isoformat(),
            'sum': round(cumulative, precision),
            'state': round(val, precision),
        })
    return stats


class HomeAssistantIntegration:
    """Async client for Home Assistant Core & Supervisor APIs."""

    def __init__(self):
        self.token = os.environ.get('SUPERVISOR_TOKEN', os.environ.get('HASSIO_TOKEN', ''))
        self.base_url = HA_BASE
        if not self.token:
            logger.warning("SUPERVISOR_TOKEN not set — HA API calls will fail")
        self._session: Optional[aiohttp.ClientSession] = None

    @property
    def _headers(self) -> dict[str, str]:
        return {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {self.token}',
        }

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15)
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None

    async def disable_force_reimport(self) -> bool:
        """Set force_reimport to false via the Supervisor API so the app does not loop."""
        url = 'http://supervisor/addons/self/options'
        info_url = 'http://supervisor/addons/self/info'
        try:
            session = await self._get_session()
            async with session.get(info_url, headers=self._headers) as resp:
                if resp.status not in (200, 201):
                    return False
                data = await resp.json()
                current_options = data.get('data', {}).get('options', {})

            current_options['force_reimport'] = False
            payload = {"options": current_options}

            async with session.post(url, headers=self._headers, json=payload) as resp:
                ok = resp.status in (200, 201)
                if not ok:
                    body = await resp.text()
                    logger.error(f"Supervisor API error {resp.status} updating options: {body[:200]}")
                return ok
        except Exception as e:
            logger.error(f"Supervisor API connection error: {e}")
            return False

    async def _post(self, path: str, payload: dict) -> bool:
        """POST to HA Core REST API."""
        url = f'{self.base_url}{path}'
        try:
            session = await self._get_session()
            async with session.post(url, headers=self._headers, json=payload) as resp:
                ok = resp.status in (200, 201)
                if not ok:
                    body = await resp.text()
                    logger.error(f"HA API error {resp.status} for {path}: {body[:200]}")
                return ok
        except Exception as e:
            logger.error(f"HA API connection error ({url}): {e}")
            return False

    async def _get(self, path: str, quiet_404: bool = False) -> Optional[dict]:
        """GET from HA Core REST API. Returns parsed JSON or None on error."""
        url = f'{self.base_url}{path}'
        try:
            session = await self._get_session()
            async with session.get(url, headers=self._headers) as resp:
                if resp.status == 200:
                    return await resp.json()
                if resp.status == 404 and quiet_404:
                    return None
                body = await resp.text()
                logger.error(f"HA API error {resp.status} for {path}: {body[:200]}")
                return None
        except Exception as e:
            logger.error(f"HA API connection error ({url}): {e}")
            return None

    async def entity_exists(self, entity_id: str) -> bool:
        """Return True if an entity currently exists in Home Assistant state machine."""
        if not self.token or not entity_id:
            return False
        data = await self._get(f'/api/states/{entity_id}', quiet_404=True)
        return data is not None

    async def set_state(
        self,
        entity_id: str,
        state,
        attributes: Optional[dict] = None,
    ) -> bool:
        """Set a sensor state in HA via the States API."""
        payload: dict = {'state': str(state)}
        if attributes:
            payload['attributes'] = attributes
        ok = await self._post(f'/api/states/{entity_id}', payload)
        if ok:
            logger.debug(f"{entity_id} = {state}")
        return ok

    async def send_persistent_notification(
        self,
        notification_id: str,
        title: str,
        message: str,
    ) -> bool:
        """Create or update a persistent notification in Home Assistant."""
        if not self.token:
            return False
        return await self._post(
            '/api/services/persistent_notification/create',
            {
                'notification_id': notification_id,
                'title': title,
                'message': message,
            },
        )

    async def dismiss_persistent_notification(self, notification_id: str) -> bool:
        """Dismiss a persistent notification in Home Assistant."""
        if not self.token:
            return False
        return await self._post(
            '/api/services/persistent_notification/dismiss',
            {'notification_id': notification_id},
        )

    async def publish_twocaptcha_balance(self, balance_usd: float) -> bool:
        """Publish the 2Captcha account balance sensor in Home Assistant."""
        if not self.token:
            return False
        ts = datetime.now(tz=timezone.utc).isoformat()
        return await self.set_state(
            'sensor.zsdis_twocaptcha_balance',
            round(balance_usd, 2),
            {
                'friendly_name': 'ZSDIS 2Captcha Balance',
                'unit_of_measurement': 'USD',
                'device_class': 'monetary',
                'icon': 'mdi:wallet-outline',
                'last_update': ts,
            },
        )

    # ─── Schedule helper integration ──────────────────────────────────────────

    async def sync_schedule_helper(
        self,
        name: str,
        icon: str,
        intervals: list[tuple[time, time]],
    ) -> Optional[str]:
        """
        Connect to HA WebSocket API to create or update a schedule helper.
        Returns the entity_id of the helper, or None on failure.
        """
        if not self.token:
            return None

        day_schedule = _format_schedule_intervals(intervals)
        schedule_data: dict = {
            day: day_schedule
            for day in (
                'monday',
                'tuesday',
                'wednesday',
                'thursday',
                'friday',
                'saturday',
                'sunday',
            )
        }
        schedule_data['name'] = name
        schedule_data['icon'] = icon

        try:
            session = await self._get_session()
            async with session.ws_connect(HA_WS_URL) as ws:
                await ws.receive_json()
                await ws.send_json({"type": "auth", "access_token": self.token})
                msg = await ws.receive_json()
                if msg.get('type') != 'auth_ok':
                    logger.error(f"WS auth failed: {msg}")
                    return None

                await ws.send_json({"id": 1, "type": "schedule/list"})
                msg = await ws.receive_json()
                existing = msg.get('result', [])

                target_id = None
                for item in existing:
                    if item.get('name') == name:
                        target_id = item.get('id')
                        break

                if target_id:
                    payload: dict = {"id": 2, "type": "schedule/update", "schedule_id": target_id}
                else:
                    payload = {"id": 2, "type": "schedule/create"}
                payload.update(schedule_data)

                await ws.send_json(payload)
                resp = await ws.receive_json()
                if not resp.get('success'):
                    logger.error(f"Failed to sync schedule helper {name}: {resp}")
                    return None

                result_id = resp.get('result', {}).get('id')
                if result_id:
                    return f"schedule.{result_id}"
                return None
        except Exception as e:
            logger.error(f"Error syncing schedule helper {name}: {e}")
            return None

    async def get_schedule_state(self, entity_id: str) -> Optional[str]:
        if not entity_id:
            return None
        data = await self._get(f'/api/states/{entity_id}')
        if data is None:
            return None
        state = data.get('state')
        if state not in ('on', 'off'):
            logger.warning(f"Schedule entity {entity_id!r} returned unexpected state: {state!r}")
            return None
        return state

    async def get_schedule_intervals(self, entity_id: str) -> list[tuple[time, time]]:
        if not entity_id:
            return []

        end_time = datetime.now(tz=timezone.utc)
        start_time = end_time - timedelta(hours=25)

        path = (
            f'/api/history/period/{urllib.parse.quote(start_time.isoformat())}'
            f'?filter_entity_id={entity_id}'
            f'&end_time={urllib.parse.quote(end_time.isoformat())}'
            f'&minimal_response=true'
            f'&no_attributes=true'
        )

        data = await self._get(path)
        if not data or not isinstance(data, list) or not data[0]:
            logger.warning(f"No history found for schedule entity {entity_id!r}.")
            return []

        records = data[0]
        transitions: list[tuple[str, time]] = []
        tz = get_slovak_tz()
        for record in records:
            state = record.get('state')
            last_changed = record.get('last_changed')
            if state not in ('on', 'off') or not last_changed:
                continue
            try:
                dt = datetime.fromisoformat(last_changed)
                local_time = dt.astimezone(tz).time().replace(second=0, microsecond=0)
                transitions.append((state, local_time))
            except (ValueError, TypeError):
                continue

        if not transitions:
            return []

        intervals: list[tuple[time, time]] = []
        on_start: Optional[time] = None

        for state, t in transitions:
            if state == 'on' and on_start is None:
                on_start = t
            elif state == 'off' and on_start is not None:
                intervals.append((on_start, t))
                on_start = None

        if on_start is not None:
            current_data = await self._get(f'/api/states/{entity_id}')
            if current_data:
                next_event_str = current_data.get('attributes', {}).get('next_event')
                if next_event_str:
                    try:
                        next_event = (
                            datetime.fromisoformat(next_event_str)
                            .astimezone(tz)
                            .time()
                            .replace(second=0, microsecond=0)
                        )
                        intervals.append((on_start, next_event))
                    except (ValueError, TypeError):
                        pass

        return intervals

    # ─── Energy sensors ───────────────────────────────────────────────────────

    async def publish_energy_sensors(
        self,
        date_str: str,
        total_kwh: float,
        vt_kwh: float,
        nt_kwh: float,
        cost_eur: float,
        monthly_kwh: Optional[float],
        tariff_high_rate: float,
        tariff_low_rate: float,
    ) -> bool:
        """
        Publish daily snapshot energy sensors.

        Note: these represent yesterday's daily totals (not monotonic counters),
        so state_class='total' is intentionally omitted to prevent Recorder from
        computing negative deltas. Long-term Energy Dashboard history is stored in
        external statistics (zsdis_diportal:consumption_*).
        """
        ts = datetime.now(tz=timezone.utc).isoformat()
        success = True

        sensors = [
            (
                'sensor.zsdis_yesterday_total',
                round(total_kwh, 3),
                {
                    'friendly_name': 'ZSDIS Yesterday Total',
                    'unit_of_measurement': 'kWh',
                    'device_class': 'energy',
                    'icon': 'mdi:lightning-bolt',
                    'data_date': date_str,
                    'last_update': ts,
                    'source': 'diportal.sk',
                    'statistic_id': STATISTIC_CONFIG['total_kwh']['statistic_id'],
                },
            ),
            (
                'sensor.zsdis_yesterday_vt',
                round(vt_kwh, 3),
                {
                    'friendly_name': 'ZSDIS Yesterday VT (high tariff)',
                    'unit_of_measurement': 'kWh',
                    'device_class': 'energy',
                    'icon': 'mdi:lightning-bolt-circle',
                    'data_date': date_str,
                    'last_update': ts,
                    'statistic_id': STATISTIC_CONFIG['vt_kwh']['statistic_id'],
                },
            ),
            (
                'sensor.zsdis_yesterday_nt',
                round(nt_kwh, 3),
                {
                    'friendly_name': 'ZSDIS Yesterday NT (low tariff)',
                    'unit_of_measurement': 'kWh',
                    'device_class': 'energy',
                    'icon': 'mdi:lightning-bolt-outline',
                    'data_date': date_str,
                    'last_update': ts,
                    'statistic_id': STATISTIC_CONFIG['nt_kwh']['statistic_id'],
                },
            ),
            (
                'sensor.zsdis_yesterday_cost',
                round(cost_eur, 4),
                {
                    'friendly_name': 'ZSDIS Yesterday Cost',
                    'unit_of_measurement': 'EUR',
                    'device_class': 'monetary',
                    'icon': 'mdi:currency-eur',
                    'high_rate_eur': round(tariff_high_rate, 4),
                    'low_rate_eur': round(tariff_low_rate, 4),
                    'vt_cost': round(vt_kwh * tariff_high_rate, 4),
                    'nt_cost': round(nt_kwh * tariff_low_rate, 4),
                    'data_date': date_str,
                    'last_update': ts,
                    'statistic_id': STATISTIC_CONFIG['cost_total']['statistic_id'],
                },
            ),
            (
                'sensor.zsdis_last_sync',
                ts,
                {
                    'friendly_name': 'ZSDIS Last Sync',
                    'device_class': 'timestamp',
                    'icon': 'mdi:sync',
                    'last_data_date': date_str,
                },
            ),
        ]

        if monthly_kwh is not None:
            sensors.append((
                'sensor.zsdis_monthly_consumption',
                round(monthly_kwh, 3),
                {
                    'friendly_name': 'ZSDIS Monthly Consumption',
                    'unit_of_measurement': 'kWh',
                    'device_class': 'energy',
                    'icon': 'mdi:calendar-month',
                    'last_update': ts,
                },
            ))

        for entity_id, state, attrs in sensors:
            ok = await self.set_state(entity_id, state, attrs)
            success = success and ok

        return success

    async def publish_tariff_sensors(
        self,
        current_tariff: str,
        next_switch: str,
        hdo_primary_active: bool,
        primary_code: str,
    ) -> bool:
        """Publish HDO-based tariff sensor."""
        ts = datetime.now(tz=timezone.utc).isoformat()
        success = True

        if primary_code:
            ok = await self.set_state(
                'sensor.zsdis_current_tariff',
                current_tariff,
                {
                    'friendly_name': f'ZSDIS Current Tariff ({primary_code})',
                    'icon': (
                        'mdi:transmission-tower'
                        if current_tariff == 'high'
                        else 'mdi:transmission-tower-off'
                    ),
                    'hdo_code': primary_code,
                    'next_switch': next_switch,
                    'hdo_primary_active': hdo_primary_active,
                    'last_update': ts,
                },
            )
            success = success and ok

        return success

    async def listen_for_sync_events(
        self,
        sync_event: asyncio.Event,
        stop_event: asyncio.Event,
        event_type: str = SYNC_EVENT_NAME,
        reconnect_delay: float = 15.0,
    ) -> None:
        """
        Subscribe to a Home Assistant custom event via WebSocket and set *sync_event*
        whenever the event is fired, waking up the daily loop for an immediate sync.
        """
        if not self.token:
            return

        while not stop_event.is_set():
            try:
                session = await self._get_session()
                async with session.ws_connect(HA_WS_URL, heartbeat=30.0) as ws:
                    await ws.receive_json()
                    await ws.send_json({"type": "auth", "access_token": self.token})
                    auth_msg = await ws.receive_json()
                    if auth_msg.get('type') != 'auth_ok':
                        logger.warning(f"WS event listener auth failed: {auth_msg}")
                        raise RuntimeError("WS auth failed")

                    await ws.send_json({
                        "id": 1,
                        "type": "subscribe_events",
                        "event_type": event_type,
                    })
                    sub_resp = await ws.receive_json()
                    if not sub_resp.get('success'):
                        logger.warning(f"WS event subscription failed: {sub_resp}")
                        raise RuntimeError("WS subscribe failed")

                    logger.info(f"Listening for HA event '{event_type}' for manual sync")
                    while not stop_event.is_set():
                        try:
                            msg = await asyncio.wait_for(ws.receive(), timeout=5.0)
                        except asyncio.TimeoutError:
                            continue

                        if msg.type == aiohttp.WSMsgType.TEXT:
                            msg_data = msg.json()
                            if (
                                msg_data.get('type') == 'event'
                                and (msg_data.get('event') or {}).get('event_type') == event_type
                            ):
                                logger.info(
                                    f"Received Home Assistant event '{event_type}' — triggering sync"
                                )
                                sync_event.set()
                        elif msg.type in (
                            aiohttp.WSMsgType.CLOSED,
                            aiohttp.WSMsgType.CLOSING,
                            aiohttp.WSMsgType.ERROR,
                        ):
                            break
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.debug(f"Sync event listener reconnecting after error: {e}")

            if stop_event.is_set():
                break
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=reconnect_delay)
            except asyncio.TimeoutError:
                continue

    # ─── External Recorder Statistics ─────────────────────────────────────────

    def _build_metadata(self, field: str) -> dict:
        cfg = STATISTIC_CONFIG[field]
        return {
            'statistic_id': cfg['statistic_id'],
            'name': cfg['name'],
            'source': 'zsdis_diportal',
            'unit_of_measurement': cfg['unit'],
            'unit_class': cfg['unit_class'],
            'mean_type': 0,
            'has_sum': True,
        }

    async def _fetch_base_sums_before(
        self,
        ws,
        before_utc: datetime,
        msg_id_start: int = 1,
    ) -> tuple[dict[str, float], int]:
        """
        Query HA recorder for the latest cumulative sum strictly before *before_utc*.

        Checks the last 30 days at hourly resolution first, falling back to 10 years
        at daily resolution so long outages never reset the running sum.
        """
        stat_ids = [cfg['statistic_id'] for cfg in STATISTIC_CONFIG.values()]
        base_sums = {sid: 0.0 for sid in stat_ids}
        msg_id = msg_id_start

        for lookback_days, period in ((30, 'hour'), (3650, 'day')):
            missing_ids = [sid for sid, val in base_sums.items() if val == 0.0]
            if not missing_ids:
                break

            start_dt = before_utc - timedelta(days=lookback_days)
            await ws.send_json({
                'id': msg_id,
                'type': 'recorder/statistics_during_period',
                'start_time': start_dt.isoformat(),
                'end_time': before_utc.isoformat(),
                'statistic_ids': missing_ids,
                'period': period,
                'types': ['sum'],
            })
            msg_id += 1
            resp = await ws.receive_json()
            result = resp.get('result') or {}

            for sid in missing_ids:
                rows = result.get(sid) or []
                valid_rows = []
                for row in rows:
                    row_dt = _parse_stat_start_utc(row.get('start'))
                    if row_dt is None or row_dt < before_utc:
                        valid_rows.append(row)
                if valid_rows:
                    base_sums[sid] = float(valid_rows[-1].get('sum') or 0.0)

        return base_sums, msg_id

    async def _send_stats_chunked(
        self,
        ws,
        metadata: dict,
        stats: list[dict],
        msg_id_start: int,
    ) -> tuple[bool, int]:
        """Send statistics to recorder/import_statistics in chunks of STATISTICS_CHUNK_SIZE."""
        if not stats:
            return True, msg_id_start

        msg_id = msg_id_start
        all_ok = True
        for i in range(0, len(stats), STATISTICS_CHUNK_SIZE):
            chunk = stats[i:i + STATISTICS_CHUNK_SIZE]
            await ws.send_json({
                'id': msg_id,
                'type': 'recorder/import_statistics',
                'metadata': metadata,
                'stats': chunk,
            })
            msg_id += 1
            resp = await ws.receive_json()
            if not resp.get('success'):
                logger.error(
                    f"Statistics import failed for {metadata['statistic_id']}: {resp}"
                )
                all_ok = False
        return all_ok, msg_id

    async def import_day_statistics(
        self,
        day_record: dict,
        tariff_high_rate: float = 0.0,
        tariff_low_rate: float = 0.0,
    ) -> bool:
        """
        Import a single day's data into HA external statistics, continuing
        the running cumulative sum from before that day.
        """
        if not day_record or not self.token:
            return False

        return await self.import_historical_statistics(
            [day_record],
            reset_sums=False,
            tariff_high_rate=tariff_high_rate,
            tariff_low_rate=tariff_low_rate,
        )

    async def import_historical_statistics(
        self,
        daily_records: list[dict],
        reset_sums: bool = True,
        tariff_high_rate: float = 0.0,
        tariff_low_rate: float = 0.0,
    ) -> bool:
        """
        Import one or more days into HA external recorder statistics.

        When *reset_sums* is True (fresh historical backfill), cumulative sums start
        from 0.0. When False (incremental batch or single-day import), existing
        cumulative sums strictly before the earliest imported record are queried
        and continued seamlessly.
        """
        if not daily_records or not self.token:
            return True

        sorted_records = sorted(daily_records, key=lambda r: r['date'])
        earliest_utc = _day_start_utc(sorted_records[0]['date'])
        all_ok = True

        try:
            session = await self._get_session()
            async with session.ws_connect(HA_WS_URL) as ws:
                await ws.receive_json()
                await ws.send_json({"type": "auth", "access_token": self.token})
                msg = await ws.receive_json()
                if msg.get('type') != 'auth_ok':
                    logger.error(f"WS auth failed for statistics import: {msg}")
                    return False

                msg_id = 1
                if reset_sums:
                    base_sums = {
                        cfg['statistic_id']: 0.0 for cfg in STATISTIC_CONFIG.values()
                    }
                else:
                    base_sums, msg_id = await self._fetch_base_sums_before(
                        ws, earliest_utc, msg_id_start=msg_id
                    )

                for field, cfg in STATISTIC_CONFIG.items():
                    sid = cfg['statistic_id']
                    unit = cfg['unit']
                    precision = cfg['precision']
                    base_sum = base_sums.get(sid, 0.0)
                    stats = _build_hourly_stats(
                        sorted_records,
                        field,
                        base_sum=base_sum,
                        tariff_high_rate=tariff_high_rate,
                        tariff_low_rate=tariff_low_rate,
                    )
                    metadata = self._build_metadata(field)

                    ok, msg_id = await self._send_stats_chunked(
                        ws, metadata, stats, msg_id_start=msg_id
                    )
                    if not ok:
                        all_ok = False
                    elif stats:
                        end_sum = stats[-1]['sum']
                        delta = round(end_sum - base_sum, precision)
                        logger.info(
                            f"  Stats updated: {sid} +{delta:.{precision}f} {unit} "
                            f"({len(stats)} hourly entries, running total: {end_sum:.{precision}f} {unit})"
                        )

        except Exception as e:
            logger.error(f"Error connecting to WS for statistics import: {e}")
            return False

        return all_ok
