import asyncio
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
