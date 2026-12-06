# Changelog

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

### Security
- **Removed TLS verification bypass** (`ssl.CERT_NONE` / `check_hostname = False`) in `zsdis_client.py` and `hdo_parser.py` — all HTTPS connections now use standard verified TLS.
- **Masked sensitive fields in HA UI** — `cookie_string` and `twocaptcha_api_key` now use `password?` schema type.
- **Migrated 2Captcha to JSON POST API v2** (`/createTask` & `/getTaskResult`) so API keys are sent in JSON payloads instead of legacy form/query params.
- **Hardened regex & debug storage** — `hdo_code` is escaped with `re.escape()`, and raw portal JSON files in `/data/raw/` are only written at `debug` log level and automatically pruned after 7 days.

### Changed & Compatibility
- **Home Assistant 2026.11+ Recorder compatibility** — migrated Energy Dashboard statistics to external statistics (`zsdis_diportal:consumption_total`, `zsdis_diportal:consumption_vt`, `zsdis_diportal:consumption_nt`) using `mean_type: 0` and `unit_class: "energy"`.
- **Upgraded base image & dropped EOL `armv7`** — updated `build.yaml` to `ghcr.io/home-assistant/base-python:3.13-alpine3.23` (`amd64` and `aarch64` only), added `tzdata`, and removed unused `beautifulsoup4`, `mqtt:want`, and `addon_config:rw`.
- **Removed `state_class: total` from daily snapshot sensors** (`sensor.zsdis_yesterday_*`) so Home Assistant Recorder does not compute bogus negative deltas on daily values.

### Fixed
- **Timezone & DST correctness** — hourly statistics timestamps are converted from `Europe/Bratislava` to UTC and aggregated per UTC hour, preventing DST duplicates and time shifts.
- **Cumulative sum continuity** — `import_day_statistics` now queries Recorder sums strictly before the imported day (with 10-year daily fallback) so multi-day gaps never reset or corrupt running sums.
- **Overnight HDO intervals in Schedule Helpers** — intervals crossing midnight (e.g. `22:00–06:00`) are properly split into `22:00–24:00` + `00:00–06:00` for HA `schedule.*` helpers.
- **Prevented same-day double runs** — `sleep_until_next_run` enforces `min_date` after each completed daily run.
- **`update_hour` randomisation** — omitted from `options` default so leaving it blank in UI genuinely picks a random hour in `[4, 12]`.
- **Live tariff updates & HA restart resilience** — added background watchdog that updates `sensor.zsdis_current_tariff` across HDO transitions and immediately re-publishes cached sensors if HA Core restarts.
- **Batch-safe historical import** — imports and commits each 30-day batch in chunks of 2000 entries and only advances `state.json` after HA confirms success.

---

## [0.0.9] - 2026-07-03

### Added
- **`randomise_run_minute` config toggle** (default `true`) — when `true`, the daily fetch fires at a random minute in `[1, 59]` within the target hour (introduced in 0.0.8). Set to `false` to restore the original `HH:00` behaviour for strict scheduling needs.

---

## [0.0.8] - 2026-07-03

### Changed
- **Randomised default update hour** — when `update_hour` is left at its default value (`7`), the add-on now picks a random hour in the range 4–12 (inclusive) once per process start.
- **Randomised run minute** — daily fetches no longer fire exactly on the hour (`HH:00`). Each sleep cycle picks a random minute in `[1, 59]`.

---

## [0.0.7] - 2026-07-01

### Fixed
- `Optional` import missing from `main.py` — caused crash on startup
- Bashio log level is now applied before reading other config values
- Energy Dashboard statistics now update correctly after every daily fetch

### Added
- `keep_alive_ping` config option (default `false`)

---

## [0.0.6] - 2026-06-29

### Fixed
- Session expiry handling during idle periods
- Incremental daily statistics import correctly continues cumulative sum

---

## [0.0.1] - 2026-06-28

### Changed
- Replaced file-based cookie export with a direct UI configuration input (`cookie_string`)
- Delivery Point ID and Business Partner ID are now auto-discovered from the portal API
- Reduced supported architectures to amd64, aarch64, armv7

### Added
- Automatic ID discovery (`auto_discover_ids`)
- VT/NT consumption split using the HDO schedule
- Automatic synchronization of scraped HDO schedules to Home Assistant Schedule Helpers
- Force re-import toggle with auto-reset after use
- Slovak translation (`translations/sk.yaml`)
- Automated login via 2Captcha

---

## [0.0.0] - 2025-10-13

### Added
- Initial release
