import asyncio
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
