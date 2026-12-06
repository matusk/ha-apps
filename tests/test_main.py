import json
import sys
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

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
