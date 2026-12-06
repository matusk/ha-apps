#!/usr/bin/env python3
"""
HDO (Hromadné Diaľkové Ovládanie) parser.

Fetches the current tariff switching schedule from the public ZSDIS website
(no login required) and evaluates NT/VT tariff state in Europe/Bratislava time.
"""

import logging
import re
from datetime import date, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp

logger = logging.getLogger(__name__)

HDO_PAGE_URL = 'https://www.zsdis.sk/Uvod/Online-sluzby/Casy-prepinania-nizkej-a-vysokej-tarify'
HDO_PAGE_URL_ALT = 'https://www.zsdis.sk/sk/distribucna-siet/hdo'


def get_slovak_tz():
    """Return Europe/Bratislava ZoneInfo, falling back to local system tz."""
    try:
        return ZoneInfo('Europe/Bratislava')
    except ZoneInfoNotFoundError:
        return datetime.now().astimezone().tzinfo


def _now_slovak() -> datetime:
    """Return current timezone-aware datetime in Europe/Bratislava."""
    return datetime.now(tz=get_slovak_tz())


class HDOParser:
    """Fetches, parses, and caches ZSDIS HDO tariff schedules."""

    def __init__(self, primary_code: str = '', water_heater_code: str = ''):
        self.primary_code = str(primary_code or '').strip()
        self.water_heater_code = str(water_heater_code or '').strip()
        self._schedule_cache: Optional[dict[str, list[tuple[time, time]]]] = None
        self._cache_date: Optional[date] = None
        self._schedule_source: str = 'unavailable'
        self._session: Optional[aiohttp.ClientSession] = None
        logger.info(
            f"HDO Parser: primary={self.primary_code or '(none)'}, "
            f"water_heater={self.water_heater_code or '(none)'}"
        )

    async def _get_session(self) -> aiohttp.ClientSession:
        """Return a reusable aiohttp ClientSession with default TLS verification."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=20)
            )
        return self._session

    async def close(self) -> None:
        """Close the underlying HTTP session if open."""
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None

    def invalidate_cache(self) -> None:
        """Clear cached schedules so the next check fetches fresh data."""
        self._cache_date = None
        self._schedule_cache = None

    def get_cached_intervals(self, code: str) -> list[tuple[time, time]]:
        """Return cached (start_time, end_time) intervals for an HDO code."""
        if not code or not self._schedule_cache:
            return []
        return list(self._schedule_cache.get(code, []))

    async def _fetch_schedule_page(self) -> Optional[str]:
        """Fetch the ZSDIS HDO schedule page HTML over verified HTTPS."""
        headers = {
            'User-Agent': 'Mozilla/5.0 (compatible; HomeAssistant ZSDIS App)',
            'Accept-Language': 'sk-SK,sk;q=0.9',
        }
        session = await self._get_session()

        for url in (HDO_PAGE_URL, HDO_PAGE_URL_ALT):
            try:
                async with session.get(url, headers=headers) as resp:
                    if resp.status == 200:
                        return await resp.text()
            except Exception as e:
                logger.debug(f"HDO fetch from {url} failed: {e}")
        return None

    def _parse_schedule(self, html: str, hdo_code: str) -> list[tuple[time, time]]:
        """
        Parse ZSDIS HDO schedule JS objects for a given HDO code.

        Returns list of (start_time, end_time) tuples when NT (low tariff) is active.
        """
        code = str(hdo_code or '').strip()
        if not code or not html:
            return []

        escaped_code = re.escape(code)
        pattern = re.compile(
            rf"code:\s*['\"]?{escaped_code}['\"]?,\s*intervals:\s*\[(.*?)\]",
            re.DOTALL | re.IGNORECASE,
        )
        match = pattern.search(html)

        if not match:
            logger.warning(
                f"HDO code {code!r} not found in schedule page — no NT intervals will be applied"
            )
            return []

        intervals_str = match.group(1)
        time_pattern = re.compile(
            r"t_from:\s*['\"](\d{1,2}:\d{2})['\"],\s*t_to:\s*['\"](\d{1,2}:\d{2})['\"]"
        )
        intervals: list[tuple[time, time]] = []
        for start_str, end_str in time_pattern.findall(intervals_str):
            try:
                start = datetime.strptime(start_str, '%H:%M').time()
                end = datetime.strptime(end_str, '%H:%M').time()
                intervals.append((start, end))
            except ValueError:
                continue

        if intervals:
            logger.info(f"HDO {code} schedule: {intervals}")
        return intervals

    def _is_tariff_active(
        self,
        intervals: list[tuple[time, time]],
        check_time: Optional[datetime] = None,
    ) -> tuple[bool, Optional[str]]:
        """
        Determine if NT (low tariff / HDO active) is currently active.

        Returns (is_active, next_switch_time_str).
        """
        now = check_time or _now_slovak()
        current_time = now.time().replace(tzinfo=None)

        for start, end in intervals:
            if start <= end:
                active = start <= current_time < end
            else:
                # Overnight interval (e.g. 22:00–06:00 crosses midnight)
                active = current_time >= start or current_time < end

            if active:
                return True, end.strftime('%H:%M')

        # Not active — find the next start time
        upcoming: list[datetime] = []
        naive_now = now.replace(tzinfo=None)
        for start, _ in intervals:
            start_dt = datetime.combine(naive_now.date(), start)
            if start_dt <= naive_now:
                start_dt += timedelta(days=1)
            upcoming.append(start_dt)

        if upcoming:
            next_dt = min(upcoming)
            return False, next_dt.strftime('%H:%M')

        return False, 'unknown'

    def get_status_from_cache(
        self,
        check_time: Optional[datetime] = None,
        schedule_source: Optional[str] = None,
    ) -> dict:
        """
        Evaluate tariff status using cached intervals without making HTTP requests.
        """
        cache = self._schedule_cache or {}
        schedule_primary = cache.get(self.primary_code, [])
        schedule_wh = cache.get(self.water_heater_code, [])

        nt_active_primary, next_switch_primary = self._is_tariff_active(
            schedule_primary, check_time=check_time
        )
        nt_active_wh, _ = self._is_tariff_active(
            schedule_wh, check_time=check_time
        )

        primary_tariff = 'low' if nt_active_primary else 'high'
        return {
            'primary_tariff': primary_tariff,
            'next_switch': next_switch_primary or 'unknown',
            'water_heater_on': nt_active_wh,
            'hdo_primary_active': nt_active_primary,
            'hdo_water_heater_active': nt_active_wh,
            'schedule_source': schedule_source or self._schedule_source,
        }

    async def get_current_status(self) -> dict:
        """
        Return the current HDO tariff status for both configured codes.

        Schedule is cached per Slovak calendar day; fetched fresh each new day.
        """
        today = _now_slovak().date()
        schedule_source = 'cache'

        if self._cache_date != today or self._schedule_cache is None:
            html = await self._fetch_schedule_page()
            if html:
                schedule_primary = self._parse_schedule(html, self.primary_code)
                schedule_wh = self._parse_schedule(html, self.water_heater_code)
                schedule_source = 'web'
            else:
                logger.warning(
                    "Could not fetch HDO schedule from ZSDIS — NT intervals unavailable. "
                    "All consumption will be treated as VT until the next successful fetch."
                )
                schedule_primary = []
                schedule_wh = []
                schedule_source = 'unavailable'

            self._schedule_cache = {}
            if self.primary_code:
                self._schedule_cache[self.primary_code] = schedule_primary
            if self.water_heater_code:
                self._schedule_cache[self.water_heater_code] = schedule_wh
            self._cache_date = today
            self._schedule_source = schedule_source

        return self.get_status_from_cache(schedule_source=schedule_source)
