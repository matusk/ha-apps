# Changelog

## [0.4.2] - 2026-12-09

### Fixed
- **Portal ID resolution & `businessRoleId` preservation** — always runs `auto_discover_ids()` on startup so the account's actual `businessRoleId` is resolved even when `delivery_point_id` and/or `business_partner_id` are manually configured; configured values act as overrides (fixing single-field `delivery_point_id` overrides for multi-meter accounts while keeping a manual fallback if discovery fails).
- **Actionable `HTTP 400` diagnostic hint** — `fetch_day()` now logs a clear troubleshooting hint on `HTTP 400` advising users to leave `delivery_point_id` and `business_partner_id` empty for auto-discovery and verify 15-minute IMS data availability.

## [0.4.1] - 2026-12-06

### Documentation
- Expanded and synchronized documentation across `README.md`, `zsdis_diportal_client/README.md`, `zsdis_diportal_client/DOCS.md`, option translations (`translations/en.yaml`, `translations/sk.yaml`), and `.github/copilot-instructions.md` to cover all `v0.4.0` features (cost statistics, HDO disk cache, 2Captcha balance monitoring, persistent notifications, multi-meter discovery, and `zsdis_diportal_sync` manual event).

## [0.4.0] - 2026-12-06

### Added
- **On-demand manual sync via Home Assistant event** — listens for the custom `zsdis_diportal_sync` event on the HA WebSocket bus to trigger an immediate sync from any dashboard button or automation without restarting the app.
- **Multi-delivery-point discovery logging** — when an account has multiple ZSDIS delivery points and `delivery_point_id` is unset, `auto_discover_ids()` logs all discovered delivery point IDs and metadata on startup so you can easily pick a specific one.
- **Roadmap ([ROADMAP.md](./ROADMAP.md))** — documented future ideas including offline `cost_*` recalculation from Recorder statistics and community-gated PV export support.

## [0.3.0] - 2026-12-06

### Added
- **Startup authentication backoff** — retries failed initial logins on startup with `60s -> 300s -> 900s -> 3600s` backoff instead of blocking until a manual restart.
- **Persistent HDO disk cache (`/data/hdo_cache.json`)** — stores the last valid HDO schedules on disk and falls back to them automatically if `www.zsdis.sk` is unreachable, preventing NT consumption from falling back to VT.
- **Home Assistant persistent notifications** — raises actionable notifications in HA on authentication failure (`zsdis_diportal_auth`), daily fetch failure (`zsdis_diportal_fetch`), or low 2Captcha balance (`zsdis_diportal_twocaptcha_balance`), and automatically dismisses them once resolved.
- **Incomplete-day detection & re-check** — marks days returning fewer than 92 quarter-hour intervals and automatically re-verifies them on the next run (up to 7 days back) while keeping cumulative statistics monotonic.
- **2Captcha balance sensor** — publishes `sensor.zsdis_twocaptcha_balance` (USD) when a `twocaptcha_api_key` is configured and warns when balance drops below `$0.50`.

## [0.2.0] - 2026-12-06

### Added
- **Energy Dashboard cost tracking (`stat_cost`):** Publishes hourly external cost statistics in EUR (`zsdis_diportal:cost_total`, `zsdis_diportal:cost_vt`, `zsdis_diportal:cost_nt`) using configured `tariff_high_rate` and `tariff_low_rate`, enabling full historical and daily cost graphs in the Home Assistant Energy Dashboard.

### Security
- Restricted GitHub Actions `ci.yaml` workflow `GITHUB_TOKEN` permissions to `contents: read` (resolving CodeQL workflow permissions warnings).

---

## [0.1.2] - 2026-12-06

### Fixed
- Replaced deprecated `bashio::addon.version` with `bashio::app.version` in `run.sh`.

---

## [0.1.1] - 2026-12-06

### Added
- **Pre-built multi-arch GHCR images** (`linux/amd64`, `linux/arm64`) at `ghcr.io/matusk/zsdis-diportal-client` for fast installation and updates.
- **Add-on icon & logo** (`icon.png`, `logo.png`) for the Home Assistant Add-on Store.
- **Bilingual README** — added a Slovak quick-start section at the top of both the repository and add-on READMEs.
- **LF line-ending enforcement** via `.gitattributes` for shell scripts, Python sources, and `Dockerfile`.

### Changed
- Updated `aiohttp` minimum version constraint to `>=3.14.5,<4.0.0`.

---

## [0.1.0] - 2026-12-06

### Initial Public Release
- **ZSDIS 15-minute consumption import** — fetches daily quarter-hour consumption from `www.diportal.sk` with automatic Business Partner and Delivery Point ID discovery (`auto_discover_ids`).
- **Home Assistant 2026.11+ Energy Dashboard statistics** — publishes external hourly statistics (`zsdis_diportal:consumption_total`, `zsdis_diportal:consumption_vt`, `zsdis_diportal:consumption_nt`) using `mean_type: 0` and `unit_class: "energy"`, with DST-safe `Europe/Bratislava` → UTC bucketing and continuous cumulative sums.
- **Live HDO VT / NT splitting & Schedule Helpers** — scrapes current HDO switching times from `www.zsdis.sk` with verified TLS, updates `sensor.zsdis_current_tariff`, and syncs `schedule.zsdis_nt_schedule` and `schedule.zsdis_water_heater_schedule` (splitting overnight intervals cleanly at midnight).
- **Daily & monthly sensors + restart watchdog** — publishes `sensor.zsdis_yesterday_*`, `sensor.zsdis_monthly_consumption`, and `sensor.zsdis_last_sync`, automatically restoring sensor states if Home Assistant Core restarts.
- **Automated login & security** — supports 2Captcha JSON POST API v2 (`/createTask` & `/getTaskResult`) and manual `cookie_string` fallback, masks sensitive fields in UI (`password?`), stores session cookies with `0600` permissions, and prunes optional debug payloads in `/data/raw/` after 7 days.
- **Historical backfill & flexible scheduling** — batch-safe historical import from `historical_start_date`, optional `force_reimport` reset toggle, configurable or randomised `update_hour` (`4–12`) and `randomise_run_minute`, and `keep_alive_ping`.
- **Packaging, translations & tests** — built on `ghcr.io/home-assistant/base-python:3.13-alpine3.23` (`amd64` and `aarch64`), with full English and Slovak UI translations (`translations/en.yaml`, `translations/sk.yaml`), `DOCS.md`, and `pytest` unit test coverage.
