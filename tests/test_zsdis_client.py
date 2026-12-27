import logging
import sys
from datetime import date, time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "zsdis_diportal_client"))

import zsdis_client
from zsdis_client import ZSDISClient


def test_no_insecure_tls_or_legacy_2captcha_in_source():
    addon_dir = Path(__file__).resolve().parent.parent / "zsdis_diportal_client"
    for py_file in addon_dir.glob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "CERT_NONE" not in content
        assert "check_hostname" not in content
        assert "in.php" not in content
        assert "res.php" not in content


def test_parse_cookie_string():
    client = ZSDISClient()
    parsed = client._parse_cookie_string("JSESSIONID=abc123; MYSAPSSO2=xyz==; empty=")
    assert parsed == {"JSESSIONID": "abc123", "MYSAPSSO2": "xyz==", "empty": ""}


def test_parse_profile_data_vt_nt_split():
    client = ZSDISClient()
    target = date(2026, 6, 24)
    raw = {
        "data": {
            "profileData": {
                "dailyIntervalData": [
                    {
                        "date": "2026-06-24",
                        "consumption": 3.0,
                        "values": [
                            {"measuredAt": "01:00:00", "measuredValue": 4.0},  # 1.0 kWh (NT)
                            {"measuredAt": "09:00:00", "measuredValue": 8.0},  # 2.0 kWh (VT)
                        ],
                    }
                ]
            }
        }
    }
    nt_intervals = [(time(0, 30), time(6, 30))]
    parsed = client._parse_profile_data(raw, target, nt_intervals)
    assert parsed["date"] == "2026-06-24"
    assert parsed["total_kwh"] == 3.0
    assert parsed["nt_kwh"] == 1.0
    assert parsed["vt_kwh"] == 2.0
    assert len(parsed["intervals"]) == 2
    assert parsed["intervals"][0]["is_nt"] is True
    assert parsed["intervals"][1]["is_nt"] is False


@pytest.mark.asyncio
async def test_solve_captcha_v2_flow():
    client = ZSDISClient(twocaptcha_api_key="test-key")

    create_resp = MagicMock()
    create_resp.__aenter__ = AsyncMock(return_value=create_resp)
    create_resp.__aexit__ = AsyncMock(return_value=False)
    create_resp.json = AsyncMock(return_value={"errorId": 0, "taskId": 999111})

    processing_resp = MagicMock()
    processing_resp.__aenter__ = AsyncMock(return_value=processing_resp)
    processing_resp.__aexit__ = AsyncMock(return_value=False)
    processing_resp.json = AsyncMock(return_value={"errorId": 0, "status": "processing"})

    ready_resp = MagicMock()
    ready_resp.__aenter__ = AsyncMock(return_value=ready_resp)
    ready_resp.__aexit__ = AsyncMock(return_value=False)
    ready_resp.json = AsyncMock(
        return_value={
            "errorId": 0,
            "status": "ready",
            "solution": {"gRecaptchaResponse": "captcha-token-ok"},
        }
    )

    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.post = MagicMock(side_effect=[create_resp, processing_resp, ready_resp])

    client._session = mock_session
    with patch("zsdis_client.asyncio.sleep", new=AsyncMock()):
        token = await client._solve_captcha()

    assert token == "captcha-token-ok"
    assert mock_session.post.call_count == 3
    first_call = mock_session.post.call_args_list[0]
    assert first_call.args[0] == zsdis_client.TWOCAPTCHA_CREATE_TASK_URL
    assert first_call.kwargs["json"]["clientKey"] == "test-key"
    assert first_call.kwargs["json"]["task"]["type"] == "RecaptchaV2TaskProxyless"
    assert first_call.kwargs["json"]["task"]["isInvisible"] is True


def test_parse_profile_data_completeness_flag():
    client = ZSDISClient()
    target = date(2026, 6, 24)

    def _make_raw(count: int) -> dict:
        vals = [{"measuredAt": f"{i // 4:02d}:{(i % 4) * 15:02d}:00", "measuredValue": 1.0} for i in range(count)]
        return {"data": {"profileData": {"dailyIntervalData": [{"date": "2026-06-24", "consumption": count * 0.25, "values": vals}]}}}

    incomplete = client._parse_profile_data(_make_raw(80), target)
    assert incomplete["interval_count"] == 80
    assert incomplete["is_complete"] is False

    dst_spring = client._parse_profile_data(_make_raw(92), target)
    assert dst_spring["interval_count"] == 92
    assert dst_spring["is_complete"] is True

    normal = client._parse_profile_data(_make_raw(96), target)
    assert normal["interval_count"] == 96
    assert normal["is_complete"] is True


@pytest.mark.asyncio
async def test_get_twocaptcha_balance_success_and_missing_key():
    empty_client = ZSDISClient(twocaptcha_api_key="")
    assert await empty_client.get_twocaptcha_balance() is None

    client = ZSDISClient(twocaptcha_api_key="test-key")
    resp = MagicMock()
    resp.status = 200
    resp.__aenter__ = AsyncMock(return_value=resp)
    resp.__aexit__ = AsyncMock(return_value=False)
    resp.json = AsyncMock(return_value={"errorId": 0, "balance": 4.3219})

    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.post = MagicMock(return_value=resp)
    client._session = mock_session

    bal = await client.get_twocaptcha_balance()
    assert bal == 4.3219
    call = mock_session.post.call_args
    assert call.args[0] == zsdis_client.TWOCAPTCHA_GET_BALANCE_URL
    assert call.kwargs["json"] == {"clientKey": "test-key"}

    err_resp = MagicMock()
    err_resp.status = 200
    err_resp.__aenter__ = AsyncMock(return_value=err_resp)
    err_resp.__aexit__ = AsyncMock(return_value=False)
    err_resp.json = AsyncMock(return_value={"errorId": 1, "errorCode": "ERROR_KEY_DOES_NOT_EXIST"})
    mock_session.post = MagicMock(return_value=err_resp)
    assert await client.get_twocaptcha_balance() is None


@pytest.mark.asyncio
async def test_auto_discover_logs_multiple_delivery_points(caplog):
    client = ZSDISClient()
    bp_resp = MagicMock()
    bp_resp.status = 200
    bp_resp.__aenter__ = AsyncMock(return_value=bp_resp)
    bp_resp.__aexit__ = AsyncMock(return_value=False)
    bp_resp.json = AsyncMock(
        return_value={"data": [{"businessPartnerId": "51000123", "businessRoleIds": ["KZ"]}]}
    )

    dp_resp = MagicMock()
    dp_resp.status = 200
    dp_resp.__aenter__ = AsyncMock(return_value=dp_resp)
    dp_resp.__aexit__ = AsyncMock(return_value=False)
    dp_resp.json = AsyncMock(
        return_value={
            "data": [
                {"deliveryPointId": "24ZDP001", "address": "Hlavna 1"},
                {"deliveryPointId": "24ZDP002", "address": "Chata 42"},
            ]
        }
    )

    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.get = MagicMock(return_value=bp_resp)
    mock_session.post = MagicMock(return_value=dp_resp)
    client._session = mock_session

    with caplog.at_level(logging.INFO):
        bp_id, dp_id, role = await client.auto_discover_ids()

    assert (bp_id, dp_id, role) == ("51000123", "24ZDP001", "KZ")
    assert "Multiple delivery points discovered (2)" in caplog.text
    assert "24ZDP001" in caplog.text
    assert "24ZDP002" in caplog.text
    assert "Chata 42" in caplog.text


@pytest.mark.asyncio
async def test_fetch_day_http_400_logs_actionable_hint(caplog):
    client = ZSDISClient(
        cookie_string="JSESSIONID=test",
        business_partner_id="51000123",
        delivery_point_id="24ZDP001",
    )

    resp = MagicMock()
    resp.status = 400
    resp.__aenter__ = AsyncMock(return_value=resp)
    resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.post = MagicMock(return_value=resp)
    client._session = mock_session

    with caplog.at_level(logging.ERROR):
        result = await client.fetch_day(date(2026, 12, 8), skip_session_check=True)

    assert result == {}
    assert "HTTP 400" in caplog.text
    assert "auto-discovery" in caplog.text


@pytest.mark.asyncio
async def test_credentials_rejected_circuit_breaker_stops_2captcha():
    cred_hash = zsdis_client.compute_credentials_hash("user@example.com", "wrong-pass")
    client = ZSDISClient(
        twocaptcha_api_key="test-key",
        portal_username="user@example.com",
        portal_password="wrong-pass",
        failed_credentials_hash=cred_hash,
    )
    assert client.credentials_rejected is True
    client._perform_auto_login = AsyncMock(return_value=True)
    client._load_session = MagicMock(return_value=False)

    ok = await client.ensure_authenticated()
    assert ok is False
    client._perform_auto_login.assert_not_awaited()

    # Changing the password resets the circuit breaker
    client_updated = ZSDISClient(
        twocaptcha_api_key="test-key",
        portal_username="user@example.com",
        portal_password="new-correct-pass",
        failed_credentials_hash=cred_hash,
    )
    assert client_updated.credentials_rejected is False


@pytest.mark.asyncio
async def test_perform_auto_login_marks_credentials_rejected_on_401():
    client = ZSDISClient(
        twocaptcha_api_key="test-key",
        portal_username="user@example.com",
        portal_password="wrong-pass",
    )
    client._solve_captcha = AsyncMock(return_value="valid-captcha-token")

    login_resp = MagicMock()
    login_resp.status = 401
    login_resp.text = AsyncMock(return_value='{"error": "Invalid username or password"}')
    login_resp.__aenter__ = AsyncMock(return_value=login_resp)
    login_resp.__aexit__ = AsyncMock(return_value=False)

    login_session = MagicMock()
    login_session.post = MagicMock(return_value=login_resp)
    login_session.__aenter__ = AsyncMock(return_value=login_session)
    login_session.__aexit__ = AsyncMock(return_value=False)

    with patch("zsdis_client.aiohttp.ClientSession", return_value=login_session):
        ok = await client._perform_auto_login()

    assert ok is False
    assert client.credentials_rejected is True
    assert client.last_auth_error == "HTTP 401"


@pytest.mark.asyncio
async def test_perform_auto_login_invokes_on_credentials_rejected_callback():
    rejected_hashes: list[str] = []
    client = ZSDISClient(
        twocaptcha_api_key="test-key",
        portal_username="user@example.com",
        portal_password="wrong-pass",
        on_credentials_rejected=rejected_hashes.append,
    )
    client._solve_captcha = AsyncMock(return_value="valid-captcha-token")

    login_resp = MagicMock()
    login_resp.status = 401
    login_resp.text = AsyncMock(return_value='{"error": "Invalid credentials"}')
    login_resp.__aenter__ = AsyncMock(return_value=login_resp)
    login_resp.__aexit__ = AsyncMock(return_value=False)

    login_session = MagicMock()
    login_session.post = MagicMock(return_value=login_resp)
    login_session.__aenter__ = AsyncMock(return_value=login_session)
    login_session.__aexit__ = AsyncMock(return_value=False)

    with patch("zsdis_client.aiohttp.ClientSession", return_value=login_session):
        ok = await client._perform_auto_login()

    assert ok is False
    assert client.credentials_rejected is True
    assert rejected_hashes == [client.credentials_hash]


@pytest.mark.asyncio
async def test_dynamic_recaptcha_sitekey_discovery_and_fallback():
    client = ZSDISClient()
    new_key = "6L" + "A" * 38

    resp = MagicMock()
    resp.status = 200
    resp.text = AsyncMock(return_value=f'<div data-sitekey="{new_key}"></div>')
    resp.__aenter__ = AsyncMock(return_value=resp)
    resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.get = MagicMock(return_value=resp)
    client._session = mock_session

    assert await client._get_recaptcha_site_key() == new_key
    # Second call uses cached value without another HTTP request
    assert await client._get_recaptcha_site_key() == new_key
    assert mock_session.get.call_count == 1

    # Fallback when page fetch fails
    client2 = ZSDISClient()
    mock_session2 = MagicMock()
    mock_session2.closed = False
    mock_session2.get = MagicMock(side_effect=RuntimeError("network error"))
    client2._session = mock_session2
    assert await client2._get_recaptcha_site_key() == zsdis_client.ZSDIS_RECAPTCHA_SITE_KEY


@pytest.mark.asyncio
async def test_fetch_monthly_consumption_retries_after_405():
    client = ZSDISClient(
        cookie_string="JSESSIONID=expired",
        business_partner_id="51000123",
        delivery_point_id="24ZDP001",
    )

    resp_405 = MagicMock()
    resp_405.status = 405
    resp_405.__aenter__ = AsyncMock(return_value=resp_405)
    resp_405.__aexit__ = AsyncMock(return_value=False)

    resp_200 = MagicMock()
    resp_200.status = 200
    resp_200.json = AsyncMock(
        return_value={"data": {"consumptionHistory": [{"billedConsumption": 831.0, "period": "2026-11"}]}}
    )
    resp_200.__aenter__ = AsyncMock(return_value=resp_200)
    resp_200.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.post = MagicMock(side_effect=[resp_405, resp_200])
    client._session = mock_session
    client.ensure_authenticated = AsyncMock(return_value=True)

    history = await client.fetch_monthly_consumption()
    assert history == [{"billedConsumption": 831.0, "period": "2026-11"}]
    client.ensure_authenticated.assert_awaited_once_with(skip_initial_session_check=True)


def test_session_atomic_save_load_and_bootstrap(tmp_path, monkeypatch):
    session_file = tmp_path / "session.json"
    monkeypatch.setattr(zsdis_client, "SESSION_FILE", session_file)

    client = ZSDISClient(cookie_string="JSESSIONID=first; SAP=1")
    assert client._try_bootstrap_from_config() is True
    assert session_file.exists()
    assert not (tmp_path / "session.json.tmp").exists()
    # Second bootstrap with same cookie_string does not overwrite
    assert client._try_bootstrap_from_config() is False

    # Reload into a new instance
    client2 = ZSDISClient(cookie_string="JSESSIONID=first; SAP=1")
    assert client2._load_session() is True
    assert client2.cookies == {"JSESSIONID": "first", "SAP": "1"}
    assert client2._try_bootstrap_from_config() is False

    # Changing cookie_string triggers re-bootstrap
    client3 = ZSDISClient(cookie_string="JSESSIONID=second; SAP=2")
    client3._load_session()
    assert client3._try_bootstrap_from_config() is True
    assert client3.cookies == {"JSESSIONID": "second", "SAP": "2"}


@pytest.mark.asyncio
async def test_is_session_valid_statuses():
    client = ZSDISClient()
    # Empty cookies -> False without HTTP call
    assert await client.is_session_valid() is False

    client.cookies = {"JSESSIONID": "abc"}
    for status, expected in ((200, True), (400, True), (417, True), (302, False), (401, False), (405, False)):
        resp = MagicMock()
        resp.status = status
        resp.__aenter__ = AsyncMock(return_value=resp)
        resp.__aexit__ = AsyncMock(return_value=False)
        session = MagicMock()
        session.closed = False
        session.post = MagicMock(return_value=resp)
        client._session = session
        assert await client.is_session_valid() is expected


@pytest.mark.asyncio
async def test_perform_auto_login_captcha_error_does_not_trip_circuit_breaker():
    client = ZSDISClient(
        twocaptcha_api_key="test-key",
        portal_username="user@example.com",
        portal_password="good-password",
    )
    client._solve_captcha = AsyncMock(return_value="bad-token")

    login_resp = MagicMock()
    login_resp.status = 400
    login_resp.text = AsyncMock(return_value='{"error": "reCAPTCHA verification failed"}')
    login_resp.__aenter__ = AsyncMock(return_value=login_resp)
    login_resp.__aexit__ = AsyncMock(return_value=False)

    login_session = MagicMock()
    login_session.post = MagicMock(return_value=login_resp)
    login_session.__aenter__ = AsyncMock(return_value=login_session)
    login_session.__aexit__ = AsyncMock(return_value=False)

    with patch("zsdis_client.aiohttp.ClientSession", return_value=login_session):
        ok = await client._perform_auto_login()

    assert ok is False
    # Transient captcha failure must NOT lock out credentials
    assert client.credentials_rejected is False


@pytest.mark.asyncio
async def test_fetch_day_reauthenticates_on_405_and_succeeds():
    client = ZSDISClient(
        cookie_string="JSESSIONID=old",
        business_partner_id="51000123",
        delivery_point_id="24ZDP001",
    )

    resp_405 = MagicMock()
    resp_405.status = 405
    resp_405.__aenter__ = AsyncMock(return_value=resp_405)
    resp_405.__aexit__ = AsyncMock(return_value=False)

    resp_200 = MagicMock()
    resp_200.status = 200
    resp_200.json = AsyncMock(
        return_value={
            "data": {
                "profileData": {
                    "dailyIntervalData": [
                        {
                            "date": "2026-12-20",
                            "consumption": 4.0,
                            "values": [{"measuredAt": "09:00:00", "measuredValue": 16.0}],
                        }
                    ]
                }
            }
        }
    )
    resp_200.__aenter__ = AsyncMock(return_value=resp_200)
    resp_200.__aexit__ = AsyncMock(return_value=False)

    session = MagicMock()
    session.closed = False
    session.post = MagicMock(side_effect=[resp_405, resp_200])
    client._session = session
    client.ensure_authenticated = AsyncMock(return_value=True)

    result = await client.fetch_day(date(2026, 12, 20), skip_session_check=True)
    assert result["total_kwh"] == 4.0
    client.ensure_authenticated.assert_awaited_once_with(skip_initial_session_check=True)


@pytest.mark.asyncio
async def test_fetch_range_stops_early_on_stop_event():
    import asyncio

    client = ZSDISClient(business_partner_id="51000123", delivery_point_id="24ZDP001")
    client.is_session_valid = AsyncMock(return_value=True)
    stop_event = asyncio.Event()

    async def fake_fetch_day(d, *_args, **_kwargs):
        stop_event.set()
        return {"date": str(d), "total_kwh": 10.0, "vt_kwh": 2.0, "nt_kwh": 8.0}

    client.fetch_day = AsyncMock(side_effect=fake_fetch_day)

    records = await client.fetch_range(
        date(2026, 12, 1),
        date(2026, 12, 10),
        stop_event=stop_event,
    )
    assert len(records) == 1
    assert client.fetch_day.await_count == 1
