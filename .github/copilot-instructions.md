# Repository Instructions for Copilot & Coding Agents

## Project Overview

This repository hosts Home Assistant Apps (add-ons), currently:
- `zsdis_diportal_client/`: Python 3.13 async Home Assistant add-on fetching 15-minute electricity consumption from ZSDIS `diportal.sk` and HDO schedules from `www.zsdis.sk`, publishing sensors, `schedule.*` helpers, and external statistics to Home Assistant.
- `tests/`: `pytest` unit test suite.
- `.github/workflows/`: CI (`ci.yaml`), multi-arch GHCR Docker release (`release.yaml`), and automated issue triage (`issue-triage.yaml`).

## Testing & Validation

Run the test suite locally before pushing or opening a PR:

```bash
pip install -r zsdis_diportal_client/requirements.txt pytest pytest-asyncio pyyaml tzdata ruff
ruff check zsdis_diportal_client tests
pytest -v
```

## Mandatory Invariants

1. **Security & TLS:**
   - Never disable TLS certificate verification (`ssl.CERT_NONE` or `check_hostname = False` are forbidden).
   - Never log credentials, session cookies, or API keys.
   - Keep `cookie_string`, `twocaptcha_api_key`, and `portal_password` typed as `password?` in `zsdis_diportal_client/config.yaml`.
   - Use 2Captcha JSON POST API v2 (`https://api.2captcha.com/createTask`, `/getTaskResult`, and `/getBalance`), never legacy `in.php` / `res.php`.
   - Always escape dynamic values in regexes (e.g. `re.escape(hdo_code)`).
2. **Home Assistant 2026.11+ Compatibility:**
   - Publish Energy Dashboard statistics as external statistics: consumption (`zsdis_diportal:consumption_total`, `zsdis_diportal:consumption_vt`, `zsdis_diportal:consumption_nt`) with `source: "zsdis_diportal"`, `unit_of_measurement: "kWh"`, `unit_class: "energy"`, `mean_type: 0`, `has_sum: True`, and costs (`zsdis_diportal:cost_total`, `zsdis_diportal:cost_vt`, `zsdis_diportal:cost_nt`) with `unit_of_measurement: "EUR"`, `unit_class: None`, `mean_type: 0`, `has_sum: True` (never `has_mean`).
   - Do not add `state_class: total` to daily snapshot sensors (`sensor.zsdis_yesterday_*`).
   - Convert local `Europe/Bratislava` timestamps to UTC before importing statistics, and aggregate per UTC hour to handle DST transitions cleanly.
   - Split overnight HDO intervals (`start > end`) at midnight (`24:00:00` / `00:00:00`) when syncing HA `schedule.*` helpers.
   - Do not re-introduce deprecated `armv7` support.
3. **Config, Translations & Docs Parity:**
   - Whenever an option is added, removed, or renamed in `zsdis_diportal_client/config.yaml`, update `zsdis_diportal_client/translations/en.yaml`, `zsdis_diportal_client/translations/sk.yaml`, `zsdis_diportal_client/DOCS.md`, and `zsdis_diportal_client/README.md` in the same PR.
