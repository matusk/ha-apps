# ZSDIS Diportal Client

Fetches daily 15-minute electricity consumption from [ZSDIS diportal.sk](https://www.diportal.sk), splits it into High Tariff (VT) and Low Tariff (NT) using your HDO switching schedule, and imports hourly statistics directly into the Home Assistant Energy Dashboard.

## Features

- **Home Assistant Energy Dashboard Integration** — imports hourly external statistics for both energy consumption (`zsdis_diportal:consumption_total`, `zsdis_diportal:consumption_vt`, `zsdis_diportal:consumption_nt`) and EUR costs (`zsdis_diportal:cost_total`, `zsdis_diportal:cost_vt`, `zsdis_diportal:cost_nt`) compatible with Home Assistant 2026.11+.
- **VT / NT Tariff Split & Disk Cache** — cross-references each 15-minute interval against the live HDO schedule published on `www.zsdis.sk`, caching schedules in `/data/hdo_cache.json` as an automatic fallback.
- **Schedule Helpers** — automatically creates and updates `schedule.zsdis_nt_schedule` and `schedule.zsdis_water_heater_schedule` helpers (splitting overnight intervals at midnight).
- **Automated Login & Balance Monitoring** — supports automated login via [2Captcha](https://2captcha.com/) v2 API (`createTask`/`getTaskResult`) with `sensor.zsdis_twocaptcha_balance` monitoring (USD) or manual session cookie fallback.
- **Historical Backfill & Incomplete-Day Recovery** — downloads missing historical data from `historical_start_date` up to yesterday and automatically re-checks days with fewer than 92 intervals (within 7 days).
- **Restart & Outage Resilient** — automatically restores sensor states if Home Assistant Core restarts, retries startup authentication with backoff (`1m → 5m → 15m → 60m`), and raises HA persistent notifications on auth, fetch, or low-balance issues.
- **On-Demand Manual Sync** — listens for the custom Home Assistant event `zsdis_diportal_sync` to run an immediate sync without restarting the app.

## Authentication & Configuration

### Option A: Automated Login via 2Captcha (Recommended)

`diportal.sk` is protected by Google invisible reCAPTCHA. Configure your portal credentials together with a 2Captcha API key so the app automatically renews its session whenever it expires:

1. Open the app **Configuration** tab.
2. Fill in `twocaptcha_api_key`, `portal_username`, and `portal_password`.
3. Leave `cookie_string` blank (or provide one as an initial fallback).
4. **Save** and **Start** the app.

### Option B: Manual Cookie Extraction (Fallback)

1. Open Chrome, navigate to [https://www.diportal.sk](https://www.diportal.sk), and log in.
2. Press `F12` → **Network** tab, refresh the page (`F5`).
3. Click any request to `www.diportal.sk`, copy the full **`Cookie:`** request header value.
4. Paste it into `cookie_string` in the app **Configuration** tab, **Save**, and **Restart**.

> **Note:** Portal sessions expire periodically. If using manual cookies without 2Captcha, enable `keep_alive_ping: true` to reduce expirations.

## Configuration Options

| Option | Default | Description |
|--------|---------|-------------|
| `twocaptcha_api_key` | *(blank)* | 2Captcha API key (masked in UI) |
| `portal_username` | *(blank)* | `diportal.sk` username / email |
| `portal_password` | *(blank)* | `diportal.sk` password (masked in UI) |
| `cookie_string` | *(blank)* | Manual `Cookie:` header fallback (masked in UI) |
| `delivery_point_id` | *(blank)* | Optional EIC / ID (`24Z...`) to select a specific meter (multi-meter accounts log all discovered IDs on startup) |
| `business_partner_id` | *(blank)* | Optional partner ID (`51000...`) if auto-discovery fails |
| `hdo_primary` | *(blank)* | Primary HDO code from your ZSDIS contract (e.g. `259`) |
| `hdo_water_heater` | *(blank)* | Optional boiler/water heater HDO code (e.g. `246`) |
| `tariff_high_rate` | `0.18` | High tariff (VT) rate in €/kWh |
| `tariff_low_rate` | `0.12` | Low tariff (NT) rate in €/kWh |
| `tariff_history` | `[]` | Optional list of dated tariff periods (`YYYY-MM-DD:VT:NT`, e.g. `2025-01-01:0.18:0.12`) |
| `recalculate_costs` | `false` | Recalculate `zsdis_diportal:cost_*` offline from Recorder kWh stats on startup (auto-resets to `false`) |
| `twocaptcha_low_balance_threshold` | `0.5` | USD threshold for low-balance persistent notifications (`0` disables) |
| `update_hour` | *(random 4–12)* | Optional hour (`0–23`, Bratislava time). Leave blank for a random hour in `4–12`. |
| `randomise_run_minute` | `true` | Pick a random minute (`1–59`) within `update_hour` |
| `historical_import` | `true` | Backfill historical data on startup |
| `historical_start_date` | `2024-01-01` | Backfill start date (`YYYY-MM-DD`) |
| `force_reimport` | `false` | Reset import state and re-download history (auto-resets to `false`) |
| `keep_alive_ping` | `false` | Ping portal every 20–40 min while idle (for manual cookie mode) |
| `log_level` | `info` | Log verbosity (`trace`, `debug`, `info`, `notice`, `warning`, `error`, `fatal`) |

## Home Assistant Energy Dashboard Setup

This app publishes **external statistics** directly into the Home Assistant Recorder, so yesterday's hourly consumption appears on the exact hours it occurred:

1. Go to **Settings → Dashboards → Energy**.
2. Under **Electricity grid**, click **Add Consumption**.
3. Choose one of the following:
   - **Total consumption:** select `ZSDIS Consumption Total` (`zsdis_diportal:consumption_total`) and pair it with **Use an entity tracking the total costs** → `ZSDIS Cost Total` (`zsdis_diportal:cost_total`).
   - **Split VT / NT tariffs (recommended):**
     1. Add `ZSDIS Consumption VT (High Tariff)` (`zsdis_diportal:consumption_vt`) and select **Use an entity tracking the total costs** → `ZSDIS Cost VT (High Tariff)` (`zsdis_diportal:cost_vt`).
     2. Add `ZSDIS Consumption NT (Low Tariff)` (`zsdis_diportal:consumption_nt`) and select **Use an entity tracking the total costs** → `ZSDIS Cost NT (Low Tariff)` (`zsdis_diportal:cost_nt`).
4. Click **Save**.

*Note: Home Assistant requires a `stat_cost` statistic (rather than a static fixed price) for external statistics so historical and next-day consumption costs map accurately to each hour.*

*Note: ZSDIS publishes each day's 15-minute data the following morning, so "Today" remains empty until tomorrow morning while "Yesterday" and historical days are populated automatically.*

## Created Entities

| Entity / Statistic | Purpose |
|--------------------|---------|
| `zsdis_diportal:consumption_total` | Hourly total consumption statistic (Energy Dashboard) |
| `zsdis_diportal:consumption_vt` | Hourly High Tariff consumption statistic (Energy Dashboard) |
| `zsdis_diportal:consumption_nt` | Hourly Low Tariff consumption statistic (Energy Dashboard) |
| `zsdis_diportal:cost_total` | Hourly total cost statistic in EUR (`stat_cost` for Energy Dashboard) |
| `zsdis_diportal:cost_vt` | Hourly High Tariff cost statistic in EUR (`stat_cost` for Energy Dashboard) |
| `zsdis_diportal:cost_nt` | Hourly Low Tariff cost statistic in EUR (`stat_cost` for Energy Dashboard) |
| `sensor.zsdis_yesterday_total` | Yesterday's total kWh snapshot |
| `sensor.zsdis_yesterday_vt` | Yesterday's VT kWh snapshot |
| `sensor.zsdis_yesterday_nt` | Yesterday's NT kWh snapshot |
| `sensor.zsdis_yesterday_cost` | Yesterday's estimated cost in EUR |
| `sensor.zsdis_monthly_consumption` | Most recent billed monthly consumption in kWh (with billing period attributes) |
| `sensor.zsdis_current_month_consumption` | Month-to-date consumption in kWh computed from Recorder statistics |
| `sensor.zsdis_current_tariff` | Current tariff (`high` / `low`) based on HDO schedule |
| `sensor.zsdis_current_price` | Current electricity price (`EUR/kWh`) based on active VT/NT tariff |
| `sensor.zsdis_twocaptcha_balance` | Remaining 2Captcha account balance in USD *(when `twocaptcha_api_key` is configured)* |
| `sensor.zsdis_last_sync` | Timestamp of last successful sync |
| `schedule.zsdis_nt_schedule` | Synced primary HDO schedule helper |
| `schedule.zsdis_water_heater_schedule` | Synced water heater HDO schedule helper |

## Notifications & Manual Sync

### Persistent Notifications

The app publishes actionable persistent notifications in Home Assistant and automatically dismisses them as soon as the issue resolves:

| Notification ID | Trigger | Cleared when |
|---|---|---|
| `zsdis_diportal_auth` | Startup authentication fails or all 3 daily re-auth attempts fail | Authentication succeeds |
| `zsdis_diportal_fetch` | All 3 daily data fetch attempts fail | Next fetch succeeds or data is already up to date |
| `zsdis_diportal_twocaptcha_balance` | 2Captcha balance drops below `twocaptcha_low_balance_threshold` (default `$0.50` USD) | Balance reaches or exceeds the threshold |

### Manual On-Demand Sync (`zsdis_diportal_sync`)

Instead of waiting for the scheduled daily run or restarting the app, fire the custom event `zsdis_diportal_sync` from **Developer Tools → Events** or via a Home Assistant script/automation:

```yaml
script:
  zsdis_sync_now:
    alias: "Sync ZSDIS Now"
    sequence:
      - event: zsdis_diportal_sync
```

You can bind `script.zsdis_sync_now` to any dashboard button's `tap_action`. Manual syncs update sensors and statistics immediately without skipping the next scheduled daily run.

### Updating Tariff Prices & Offline Cost Recalculation

- **Simple forward-only price change:** Update `tariff_high_rate` and `tariff_low_rate` in Configuration **without** enabling `force_reimport`. Past days keep their original cost statistics while new days use the updated prices.
- **Historical tariff periods & offline recalculation:** Add dated entries to `tariff_history` in the format `YYYY-MM-DD:VT:NT` (for example `2024-01-01:0.19:0.13`, `2026-01-01:0.18:0.12`). Dates earlier than the first entry fall back to `tariff_high_rate`/`tariff_low_rate`. To retroactively recalculate all `zsdis_diportal:cost_*` statistics locally from existing HA Recorder `consumption_vt`/`consumption_nt` data (without contacting `diportal.sk` or using 2Captcha), either toggle `recalculate_costs: true` and restart, or fire the `zsdis_diportal_recalculate_costs` Home Assistant event.

## Troubleshooting

- **Automatic recovery & offline resilience:** If startup authentication fails (e.g. network not ready after a power outage), the app retries automatically with exponential backoff (`1m → 5m → 15m → 60m`). Days with fewer than 92 intervals are automatically re-checked on the next run (within 7 days), and HDO schedules fall back to `/data/hdo_cache.json` if `www.zsdis.sk` is temporarily unavailable.
- **Multiple delivery points:** If your ZSDIS account manages more than one meter and `delivery_point_id` is empty, startup logs list all discovered `deliveryPointId` values so you can copy the right one into Configuration.
- **Roadmap:** Planned features and future ideas are tracked in [ROADMAP.md](./ROADMAP.md).
- **Debugging API payloads:** Set `log_level: debug` in Configuration to temporarily store raw portal responses in `/data/raw/` (automatically pruned after 7 days).

## Privacy & Security

- All connections to `www.diportal.sk`, `www.zsdis.sk`, and `api.2captcha.com` use standard verified TLS certificates.
- Credentials (`twocaptcha_api_key`, `portal_password`, `cookie_string`) are masked in the Home Assistant UI and never logged.
- Session cookies are stored locally in `/data/session.json` with `0600` permissions.
