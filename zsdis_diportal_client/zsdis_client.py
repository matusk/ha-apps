#!/usr/bin/env python3
"""
ZSDIS Diportal Client — handles authentication and data fetching from www.diportal.sk.
Supports automated login via 2Captcha v2 API and manual cookie bootstrap.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path

import aiohttp

logger = logging.getLogger(__name__)

BASE_URL = 'https://www.diportal.sk'
SESSION_FILE = Path(os.environ.get('SESSION_FILE', '/data/session.json'))
RAW_DATA_DIR = Path(os.environ.get('RAW_DATA_DIR', '/data/raw'))

INTERVAL_DATA_API = f'{BASE_URL}/portal/api/interval-data/getProfileData'
MONTHLY_CONSUMPTION_API = f'{BASE_URL}/portal/api/history-consumption/list'
TWOCAPTCHA_CREATE_TASK_URL = 'https://api.2captcha.com/createTask'
TWOCAPTCHA_GET_RESULT_URL = 'https://api.2captcha.com/getTaskResult'
TWOCAPTCHA_GET_BALANCE_URL = 'https://api.2captcha.com/getBalance'
ZSDIS_RECAPTCHA_SITE_KEY = '6LfdaLUZAAAAAHCVziF1iDFvmCxAjlIP1xF6pjHg'
USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/136.0.0.0 Safari/537.36'
)

RAW_RETENTION_DAYS = 7
MIN_COMPLETE_INTERVALS = 92

_SITEKEY_PATTERNS = (
    re.compile(
        r'''(?:site[Kk]ey|data-sitekey|recaptchaSiteKey)\s*["']?\s*[:=]\s*["'](6L[0-9A-Za-z_-]{38})["']'''
    ),
    re.compile(
        r'''grecaptcha\.execute\(\s*["'](6L[0-9A-Za-z_-]{38})["']'''
    ),
)


def _atomic_write_text(path: Path, text: str, mode: int | None = None) -> None:
    """Atomically write text to *path* via a sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_text(text, encoding='utf-8')
    if mode is not None:
        try:
            os.chmod(tmp_path, mode)
        except OSError:
            pass
    os.replace(tmp_path, path)


def compute_credentials_hash(username: str, password: str) -> str:
    """Return a PBKDF2-HMAC-SHA256 fingerprint of portal credentials, or empty string if incomplete."""
    u = (username or "").strip()
    p = (password or "").strip()
    if not u or not p:
        return ""
    return hashlib.pbkdf2_hmac(
        'sha256',
        f"{u}\0{p}".encode(),
        b'zsdis-diportal-credentials-v1',
        200_000,
    ).hex()


class ZSDISClient:
    """Async HTTP client for ZSDIS diportal.sk."""

    def __init__(
        self,
        cookie_string: str = "",
        twocaptcha_api_key: str = "",
        portal_username: str = "",
        portal_password: str = "",
        business_partner_id: str = "",
        delivery_point_id: str = "",
        business_role_id: str = "KZ",
        source: str = "KOC",
        failed_credentials_hash: str = "",
        on_credentials_rejected: Callable[[str], None] | None = None,
    ):
        self.cookie_string = (cookie_string or "").strip()
        self.twocaptcha_api_key = (twocaptcha_api_key or "").strip()
        self.portal_username = (portal_username or "").strip()
        self.portal_password = (portal_password or "").strip()
        self.business_partner_id = (business_partner_id or "").strip()
        self.delivery_point_id = (delivery_point_id or "").strip()
        self.business_role_id = (business_role_id or "KZ").strip() or "KZ"
        self.source = (source or "KOC").strip() or "KOC"

        self.cookies: dict[str, str] = {}
        self.config_cookie_hash = (
            hashlib.sha256(self.cookie_string.encode('utf-8')).hexdigest()
            if self.cookie_string
            else ""
        )
        self.credentials_hash = compute_credentials_hash(
            self.portal_username, self.portal_password
        )
        self.credentials_rejected: bool = bool(
            self.credentials_hash and failed_credentials_hash == self.credentials_hash
        )
        self.last_auth_error: str | None = (
            "Previously rejected portal credentials" if self.credentials_rejected else None
        )
        self.saved_hash: str | None = None
        self._cached_site_key: str | None = None
        self._session: aiohttp.ClientSession | None = None
        self._on_credentials_rejected = on_credentials_rejected

    def set_ids(
        self,
        business_partner_id: str,
        delivery_point_id: str,
        business_role_id: str = "KZ",
    ) -> None:
        """Store discovered or configured ZSDIS identifiers on this client."""
        self.business_partner_id = (business_partner_id or "").strip()
        self.delivery_point_id = (delivery_point_id or "").strip()
        self.business_role_id = (business_role_id or "KZ").strip() or "KZ"

    async def _get_session(self) -> aiohttp.ClientSession:
        """Return a reusable aiohttp ClientSession with default TLS verification."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                cookie_jar=aiohttp.DummyCookieJar(),
                timeout=aiohttp.ClientTimeout(total=20),
            )
        return self._session

    async def close(self) -> None:
        """Close the reusable HTTP session if open."""
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None

    # ─── Session persistence ──────────────────────────────────────────────────

    def _load_session(self) -> bool:
        """Load persisted cookies and hash from session.json."""
        if SESSION_FILE.exists():
            try:
                data = json.loads(SESSION_FILE.read_text(encoding='utf-8'))
                self.cookies = data.get('cookies', {})
                self.saved_hash = data.get('config_cookie_hash', "")
                logger.info(f"Session loaded ({len(self.cookies)} cookies)")
                return bool(self.cookies)
            except Exception as e:
                logger.error(f"Failed to load session: {e}")
        return False

    def _save_session(self) -> None:
        """Persist current cookies atomically to session.json with restrictive permissions."""
        _atomic_write_text(
            SESSION_FILE,
            json.dumps(
                {
                    'cookies': self.cookies,
                    'config_cookie_hash': self.config_cookie_hash,
                    'saved_at': datetime.now().isoformat(),
                },
                indent=2,
            ),
            mode=0o600,
        )
        logger.info("Session saved to session.json")

    def _parse_cookie_string(self, raw: str) -> dict[str, str]:
        """Parse a raw HTTP Cookie header string into a key-value dict."""
        parsed: dict[str, str] = {}
        for chunk in raw.split(';'):
            chunk = chunk.strip()
            if not chunk:
                continue
            if '=' in chunk:
                k, v = chunk.split('=', 1)
                parsed[k.strip()] = v.strip()
            else:
                parsed[chunk] = ""
        return parsed

    def _try_bootstrap_from_config(self) -> bool:
        """Load cookies from config if present and not already known-expired."""
        if not self.cookie_string:
            return False

        if self.config_cookie_hash == self.saved_hash and self.cookies:
            return False

        parsed = self._parse_cookie_string(self.cookie_string)
        if not parsed:
            logger.error("Failed to parse the provided cookie_string in configuration.")
            return False

        self.cookies = parsed
        self.saved_hash = self.config_cookie_hash
        self._save_session()
        logger.info(f"Loaded {len(self.cookies)} cookies from configuration string!")
        return True

    # ─── HTTP helpers ─────────────────────────────────────────────────────────

    def _build_cookie_header(self) -> str:
        return '; '.join(f'{k}={v}' for k, v in self.cookies.items())

    def _base_headers(self) -> dict[str, str]:
        """Standard headers for all diportal API requests."""
        return {
            'User-Agent': USER_AGENT,
            'Accept': 'application/json, text/plain, */*',
            'Accept-Language': 'sk-SK,sk;q=0.9,cs;q=0.8,en;q=0.7',
            'Origin': BASE_URL,
            'Referer': f'{BASE_URL}/portal/',
            'X-Requested-With': 'XMLHttpRequest',
            # The portal does not validate CSRF tokens for the API endpoints we use,
            # so a placeholder value is sufficient.
            'X-CSRF': 'DUMMY',
            'Content-Type': 'application/json',
            'Cookie': self._build_cookie_header(),
        }

    # ─── Authentication ───────────────────────────────────────────────────────

    async def is_session_valid(self) -> bool:
        """
        Check if current cookies give an authenticated portal session.
        A 200, 400, or 417 response means auth worked (unauthed returns 302/401/403/405).
        """
        if not self.cookies:
            return False

        payload = {
            "filter": {
                "deliveryPointId": "dummy",
                "from": date.today().strftime('%Y-%m-%d'),
                "to": date.today().strftime('%Y-%m-%d'),
                "profileRole": None,
                "loadProfileRoles": True,
            },
            "businessPartnerId": "dummy",
            "businessRoleId": self.business_role_id,
            "source": self.source,
        }
        try:
            session = await self._get_session()
            async with session.post(
                INTERVAL_DATA_API,
                headers=self._base_headers(),
                json=payload,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                logger.debug(f"Session check: HTTP {resp.status}")
                if resp.status in (200, 400, 417):
                    logger.info(f"Session valid (HTTP {resp.status})")
                    return True
                if resp.status in (302, 401, 403, 405):
                    logger.info(f"Session expired (HTTP {resp.status})")
                    return False
                logger.warning(f"Session check unexpected status: {resp.status}")
                return False
        except Exception as e:
            logger.error(f"Session check error: {e}")
        return False

    async def ensure_authenticated(self, skip_initial_session_check: bool = False) -> bool:
        """
        Ensure a valid session using:
        1. Existing session.json (skipped if caller already confirmed it expired)
        2. cookie_string from configuration UI
        3. Automated login via 2Captcha v2 API (paused if credentials were rejected)
        """
        if not skip_initial_session_check:
            if self._load_session() and await self.is_session_valid():
                logger.info("Existing session is valid")
                return True

        if self._try_bootstrap_from_config() and await self.is_session_valid():
            logger.info("Config cookies are valid")
            return True

        if self.twocaptcha_api_key and self.portal_username and self.portal_password:
            if self.credentials_rejected:
                logger.error(
                    "Auto-login via 2Captcha is paused because diportal.sk previously rejected "
                    "these credentials. Update portal_username/portal_password in Configuration "
                    "to resume automatic login (preventing unnecessary 2Captcha charges)."
                )
                return False
            logger.info("Attempting auto-login via 2Captcha...")
            if await self._perform_auto_login():
                return True
            logger.error("Auto-login failed.")

        logger.warning(
            "Session is expired or missing. Steps to get fresh cookies:\n"
            " 1. Open Chrome -> go to https://www.diportal.sk\n"
            " 2. Log in manually\n"
            " 3. Press F12 to open Developer Tools -> Network tab\n"
            " 4. Refresh the page and click on a request to diportal.sk\n"
            " 5. Find 'Cookie:' under Request Headers, right-click -> Copy Value\n"
            " 6. Paste it into the 'cookie_string' field in the Add-on Configuration\n"
            " 7. Save and Restart the add-on\n"
        )
        return False

    # ─── Auto-Login via 2Captcha v2 ───────────────────────────────────────────

    async def get_twocaptcha_balance(self) -> float | None:
        """Query remaining 2Captcha account balance (USD) via JSON API v2."""
        if not self.twocaptcha_api_key:
            return None

        try:
            session = await self._get_session()
            async with session.post(
                TWOCAPTCHA_GET_BALANCE_URL,
                json={"clientKey": self.twocaptcha_api_key},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.warning(f"2Captcha balance check failed: HTTP {resp.status}")
                    return None
                res = await resp.json(content_type=None)
                if res.get("errorId") != 0:
                    logger.warning(
                        f"2Captcha balance error: "
                        f"{res.get('errorCode')} — {res.get('errorDescription')}"
                    )
                    return None
                return round(float(res.get("balance", 0.0)), 4)
        except Exception as e:
            logger.warning(f"2Captcha balance check error: {e}")
            return None

    async def _get_recaptcha_site_key(self) -> str:
        """Discover the current ZSDIS reCAPTCHA sitekey from the portal page, with fallback."""
        if self._cached_site_key:
            return self._cached_site_key

        try:
            session = await self._get_session()
            async with session.get(
                f"{BASE_URL}/portal/",
                headers={
                    'User-Agent': USER_AGENT,
                    'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8',
                    'Accept-Language': 'sk-SK,sk;q=0.9,en;q=0.7',
                },
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status == 200:
                    html = await resp.text()
                    for pattern in _SITEKEY_PATTERNS:
                        match = pattern.search(html)
                        if match:
                            discovered = match.group(1)
                            self._cached_site_key = discovered
                            if discovered != ZSDIS_RECAPTCHA_SITE_KEY:
                                logger.info("Discovered updated reCAPTCHA sitekey from portal page")
                            return discovered
        except Exception as e:
            logger.debug(f"Dynamic reCAPTCHA sitekey lookup failed (using fallback): {e}")

        self._cached_site_key = ZSDIS_RECAPTCHA_SITE_KEY
        return ZSDIS_RECAPTCHA_SITE_KEY

    async def _solve_captcha(self) -> str | None:
        """Solve ZSDIS invisible reCAPTCHA via the 2Captcha JSON v2 API."""
        site_key = await self._get_recaptcha_site_key()
        create_payload = {
            "clientKey": self.twocaptcha_api_key,
            "task": {
                "type": "RecaptchaV2TaskProxyless",
                "websiteURL": BASE_URL,
                "websiteKey": site_key,
                "isInvisible": True,
            },
        }

        try:
            session = await self._get_session()
            async with session.post(
                TWOCAPTCHA_CREATE_TASK_URL,
                json=create_payload,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                res = await resp.json(content_type=None)
                if res.get("errorId") != 0:
                    logger.error(
                        f"2Captcha task creation failed: "
                        f"{res.get('errorCode')} — {res.get('errorDescription')}"
                    )
                    return None
                task_id = res.get("taskId")
                if not task_id:
                    logger.error("2Captcha createTask returned no taskId")
                    return None

            logger.info(f"2Captcha task submitted (ID: {task_id}). Waiting 15s before polling...")
            await asyncio.sleep(15)

            result_payload = {
                "clientKey": self.twocaptcha_api_key,
                "taskId": task_id,
            }

            for _ in range(24):  # Poll up to 24 times (120 seconds)
                async with session.post(
                    TWOCAPTCHA_GET_RESULT_URL,
                    json=result_payload,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    res = await resp.json(content_type=None)
                    if res.get("errorId") != 0:
                        logger.error(
                            f"2Captcha failed: {res.get('errorCode')} — {res.get('errorDescription')}"
                        )
                        return None
                    status = res.get("status")
                    if status == "ready":
                        token = (res.get("solution") or {}).get("gRecaptchaResponse")
                        if token:
                            logger.info("2Captcha solved successfully!")
                            return token
                        logger.error("2Captcha ready response missing gRecaptchaResponse")
                        return None
                    if status == "processing":
                        await asyncio.sleep(5)
                    else:
                        logger.error(f"2Captcha unexpected status: {status}")
                        return None

            logger.error("2Captcha timeout (took too long to solve).")
            return None
        except Exception as e:
            logger.error(f"2Captcha error: {e}")
            return None

    async def _perform_auto_login(self) -> bool:
        """Log into diportal.sk using credentials and solved reCAPTCHA token."""
        token = await self._solve_captcha()
        if not token:
            return False

        login_url = f"{BASE_URL}/portal/api/security/login"
        payload = {
            "userId": self.portal_username,
            "password": self.portal_password,
            "invisibleRecaptchaResponse": token,
        }

        try:
            # Use a temporary session with an active CookieJar to capture Set-Cookie headers.
            async with aiohttp.ClientSession() as login_session:
                async with login_session.post(
                    login_url,
                    json=payload,
                    headers={
                        'User-Agent': USER_AGENT,
                        'Accept': 'application/json, text/plain, */*',
                        'Origin': BASE_URL,
                        'Referer': f'{BASE_URL}/portal/',
                        'Content-Type': 'application/json',
                    },
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status == 200:
                        cookies = login_session.cookie_jar.filter_cookies(login_url)
                        if cookies:
                            self.cookies = {
                                name: cookie.value for name, cookie in cookies.items()
                            }
                            self.credentials_rejected = False
                            self.last_auth_error = None
                            self._save_session()
                            logger.info("Auto-login successful, cookies extracted and saved!")
                            return True
                        logger.error("Auto-login returned 200 but no cookies were found.")
                    else:
                        text = await resp.text()
                        preview = text[:200].replace('\n', ' ') if text else '(empty)'
                        logger.error(f"Auto-login failed. HTTP {resp.status} — {preview}")
                        self.last_auth_error = f"HTTP {resp.status}"
                        if resp.status in (400, 401, 403) and 'captcha' not in text.lower():
                            self.credentials_rejected = True
                            if self._on_credentials_rejected and self.credentials_hash:
                                try:
                                    self._on_credentials_rejected(self.credentials_hash)
                                except Exception as cb_err:
                                    logger.warning(
                                        f"Failed to invoke on_credentials_rejected callback: {cb_err}"
                                    )
                            logger.error(
                                "Portal rejected the configured credentials — pausing automatic "
                                "2Captcha retries until portal_username/portal_password change."
                            )
        except Exception as e:
            logger.error(f"Auto-login exception: {e}")

        return False

    # ─── ID Discovery ─────────────────────────────────────────────────────────

    async def auto_discover_ids(self) -> tuple[str | None, str | None, str]:
        """
        Fetch metering points from the portal API and return
        (business_partner_id, delivery_point_id, business_role_id) for the first entry.
        Also stores discovered IDs on self. Returns (None, None, 'KZ') on failure.
        """
        try:
            session = await self._get_session()
            bp_api = f'{BASE_URL}/portal/api/commons/getBusinessPartnersForUser'
            logger.debug("Auto-discovery step 1: Fetching business partners")
            async with session.get(
                bp_api,
                headers=self._base_headers(),
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.error(f"BP discovery failed: HTTP {resp.status}")
                    return None, None, 'KZ'

                data = await resp.json(content_type=None)
                bps = data.get('data', [])
                if not bps:
                    logger.error("BP discovery: no business partners returned")
                    return None, None, 'KZ'

                bp_id: str | None = None
                bp_role = 'KZ'
                for bp in bps:
                    if bp.get('businessPartnerId'):
                        bp_id = str(bp['businessPartnerId'])
                        role_ids = bp.get('businessRoleIds')
                        if role_ids:
                            bp_role = str(role_ids[0])
                        break

                if not bp_id:
                    logger.error("BP discovery: businessPartnerId not found in response")
                    return None, None, 'KZ'

            dp_api = f'{BASE_URL}/portal/api/delivery-points-list/loadDeliveryPoints'
            payload = {
                "filter": {
                    "onlyActive": True,
                    "smartMeterEnabled": None,
                    "dateFrom": "",
                    "dateTo": "",
                },
                "businessPartnerId": bp_id,
                "businessRoleId": bp_role,
            }

            logger.debug(f"Auto-discovery step 2: Fetching delivery points for BP {bp_id}")
            async with session.post(
                dp_api,
                headers=self._base_headers(),
                json=payload,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.error(f"DP discovery failed: HTTP {resp.status}")
                    return None, None, bp_role

                data = await resp.json(content_type=None)
                points = data.get('data', [])
                if not points:
                    logger.error("DP discovery: no delivery points returned")
                    return None, None, bp_role

                valid_points = [p for p in points if p.get('deliveryPointId')]
                if not valid_points:
                    logger.error("DP discovery: deliveryPointId not found in response")
                    return None, None, bp_role

                if len(valid_points) > 1:
                    logger.info(
                        f"Multiple delivery points discovered ({len(valid_points)}):"
                    )
                    label_keys = (
                        'eic',
                        'eicCode',
                        'name',
                        'description',
                        'address',
                        'deliveryPointAddress',
                        'city',
                        'street',
                    )
                    for idx, point in enumerate(valid_points, start=1):
                        pid = str(point['deliveryPointId'])
                        extras = [
                            f"{k}={point[k]}"
                            for k in label_keys
                            if point.get(k)
                        ]
                        suffix = f" ({', '.join(extras)})" if extras else ""
                        logger.info(f"  [{idx}] deliveryPointId={pid}{suffix}")
                    logger.info(
                        "Selecting the first delivery point by default. "
                        "To monitor a different one, set 'delivery_point_id' in Configuration."
                    )

                dp_id = str(valid_points[0]['deliveryPointId'])
                if bp_id and dp_id:
                    self.set_ids(bp_id, dp_id, bp_role)
                    logger.info(
                        f"Discovered: businessPartnerId={bp_id}, "
                        f"deliveryPointId={dp_id}, businessRoleId={bp_role}"
                    )
                    return bp_id, dp_id, bp_role

                logger.error("DP discovery: deliveryPointId not found in response")
                return None, None, bp_role

        except Exception as e:
            logger.error(f"ID discovery error: {e}")
            return None, None, 'KZ'

    # ─── Raw response debugging ───────────────────────────────────────────────

    def _save_raw_debug_response(self, date_str: str, data: dict) -> None:
        """Save raw API response only in DEBUG mode and prune files older than 7 days."""
        if not logger.isEnabledFor(logging.DEBUG):
            return
        try:
            RAW_DATA_DIR.mkdir(parents=True, exist_ok=True)
            (RAW_DATA_DIR / f'raw_response_{date_str}.json').write_text(
                json.dumps(data, indent=2, ensure_ascii=False),
                encoding='utf-8',
            )
            cutoff = datetime.now() - timedelta(days=RAW_RETENTION_DAYS)
            for path in RAW_DATA_DIR.glob('raw_response_*.json'):
                try:
                    mtime = datetime.fromtimestamp(path.stat().st_mtime)
                    if mtime < cutoff:
                        path.unlink()
                except OSError:
                    pass
        except OSError as e:
            logger.debug(f"Failed saving raw debug response: {e}")

    # ─── Data fetching ────────────────────────────────────────────────────────

    async def fetch_day(
        self,
        target_date: date,
        hdo_nt_intervals: list | None = None,
        skip_session_check: bool = False,
    ) -> dict:
        """
        Fetch 15-minute interval data for a specific date.

        Requires business_partner_id and delivery_point_id to be set.
        """
        if not skip_session_check and not await self.is_session_valid():
            logger.error("Session expired, cannot fetch data")
            return {}

        if not self.delivery_point_id or not self.business_partner_id:
            logger.error("delivery_point_id or business_partner_id missing on ZSDISClient")
            return {}

        date_str = target_date.strftime('%Y-%m-%d')
        payload = {
            "filter": {
                "deliveryPointId": self.delivery_point_id,
                "from": date_str,
                "to": date_str,
                "profileRole": None,
                "loadProfileRoles": True,
            },
            "businessPartnerId": self.business_partner_id,
            "businessRoleId": self.business_role_id,
            "source": self.source,
        }

        try:
            session = await self._get_session()
            for attempt in range(2):
                logger.info(f"Fetching consumption for {date_str}")
                async with session.post(
                    INTERVAL_DATA_API,
                    headers=self._base_headers(),
                    json=payload,
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        self._save_raw_debug_response(date_str, data)
                        return self._parse_profile_data(data, target_date, hdo_nt_intervals)

                    if resp.status in (302, 401, 403, 405) and attempt == 0:
                        logger.warning(
                            f"HTTP {resp.status} fetching {date_str} — attempting re-authentication..."
                        )
                        if await self.ensure_authenticated(skip_initial_session_check=True):
                            continue
                        return {}

                    if resp.status == 400:
                        logger.error(
                            f"Failed to fetch data for {date_str}: HTTP 400. "
                            "Check that delivery_point_id and business_partner_id are left empty "
                            "for auto-discovery (or match the internal portal IDs) and that "
                            "15-minute IMS interval data is enabled for this delivery point."
                        )
                        return {}

                    logger.error(f"Failed to fetch data for {date_str}: HTTP {resp.status}")
                    return {}
        except Exception as e:
            logger.error(f"Error fetching interval data: {e}")
        return {}

    def _parse_profile_data(
        self,
        data: dict,
        target_date: date,
        hdo_nt_intervals: list | None = None,
    ) -> dict:
        """
        Parse raw JSON API response into daily totals and 15-minute intervals.

        Each 15-minute slot carries measuredValue (kW), so kWh = measuredValue * 0.25.
        """
        try:
            root = data.get('data', data)
            profile_data = root.get('profileData', {})
            daily_data = profile_data.get('dailyIntervalData', [])

            if not daily_data:
                logger.warning("No dailyIntervalData found in response")
                return {}

            date_str = target_date.strftime('%Y-%m-%d')
            day_entry = next(
                (e for e in daily_data if e.get('date') == date_str), None
            )
            if not day_entry:
                logger.warning(f"No data found for {date_str}")
                return {}

            intervals = day_entry.get('values', [])
            if not intervals:
                logger.warning(f"No interval values found for {date_str}")
                return {}

            total_kwh = float(day_entry.get('consumption') or 0.0)
            vt_kwh = 0.0
            nt_kwh = 0.0
            enriched_intervals = []

            for v in intervals:
                kwh = float(v.get('measuredValue', 0.0)) * 0.25
                is_nt = False
                if hdo_nt_intervals and v.get('measuredAt'):
                    slot_time = datetime.strptime(v['measuredAt'], '%H:%M:%S').time()
                    if _is_nt_active(hdo_nt_intervals, slot_time):
                        is_nt = True
                        nt_kwh += kwh
                    else:
                        vt_kwh += kwh
                else:
                    vt_kwh += kwh

                enriched_intervals.append({
                    'measuredAt': v.get('measuredAt'),
                    'kwh': kwh,
                    'is_nt': is_nt,
                })

            if total_kwh == 0.0:
                total_kwh = vt_kwh + nt_kwh

            return {
                'date': date_str,
                'total_kwh': round(total_kwh, 3),
                'vt_kwh': round(vt_kwh, 3),
                'nt_kwh': round(nt_kwh, 3),
                'interval_count': len(enriched_intervals),
                'is_complete': len(enriched_intervals) >= MIN_COMPLETE_INTERVALS,
                'intervals': enriched_intervals,
            }
        except Exception as e:
            logger.error(f"Error parsing profile data: {e}")
            return {}

    async def fetch_monthly_consumption(self) -> list:
        """
        Fetch monthly aggregated consumption history for the current delivery point.
        Returns a list of monthly records, most recent first.
        """
        if not self.delivery_point_id or not self.business_partner_id:
            logger.error("delivery_point_id or business_partner_id missing on ZSDISClient")
            return []

        payload = {
            "businessPartnerId": self.business_partner_id,
            "businessRoleId": self.business_role_id,
            "filter": {
                "deliveryPointIds": [self.delivery_point_id],
            },
        }

        try:
            session = await self._get_session()
            for attempt in range(2):
                async with session.post(
                    MONTHLY_CONSUMPTION_API,
                    headers=self._base_headers(),
                    json=payload,
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        return data.get('data', {}).get('consumptionHistory', [])
                    if resp.status in (302, 401, 403, 405) and attempt == 0:
                        logger.warning(
                            f"HTTP {resp.status} fetching monthly consumption — re-authenticating..."
                        )
                        if await self.ensure_authenticated(skip_initial_session_check=True):
                            continue
                        return []
                    logger.warning(f"Monthly consumption fetch failed: HTTP {resp.status}")
                    return []
        except Exception as e:
            logger.error(f"Error fetching monthly consumption: {e}")

        return []

    async def fetch_range(
        self,
        from_date: date,
        to_date: date,
        hdo_nt_intervals: list | None = None,
        stop_event: asyncio.Event | None = None,
    ) -> list:
        """Fetch data for a date range (for historical import). Rate-limited & interruptible."""
        if not await self.is_session_valid():
            if not await self.ensure_authenticated(skip_initial_session_check=True):
                logger.error("Cannot fetch range — authentication failed")
                return []

        results = []
        current = from_date
        while current <= to_date:
            if stop_event and stop_event.is_set():
                logger.info("Stopping range fetch due to shutdown signal")
                break
            data = await self.fetch_day(
                current,
                hdo_nt_intervals,
                skip_session_check=True,
            )
            if data and data.get('total_kwh', 0) > 0:
                results.append(data)
                logger.info(
                    f"  {current}: {data['total_kwh']:.3f} kWh "
                    f"(VT={data['vt_kwh']:.3f}, NT={data['nt_kwh']:.3f})"
                )
            else:
                logger.debug(f"  {current}: no data / zero")
            current += timedelta(days=1)
            if current <= to_date:
                if stop_event is not None:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=1.5)
                        break
                    except TimeoutError:
                        pass
                else:
                    await asyncio.sleep(1.5)
        return results


# ─── HDO helper (module-level, used by _parse_profile_data) ──────────────────

def _is_nt_active(intervals: list, check_time: time) -> bool:
    """Return True if check_time falls within any NT (low tariff) window."""
    for start, end in intervals:
        if start <= end:
            if end == time.max:
                if start <= check_time <= end:
                    return True
            elif start <= check_time < end:
                return True
        else:
            # Overnight interval, e.g. 22:00–06:00
            if check_time >= start or check_time < end:
                return True
    return False
