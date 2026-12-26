# ZSDIS Diportal Client (Home Assistant App)

[Slovenčina](#slovenčina) | [English](#english)

---

## Slovenčina

Tento Home Assistant doplnok (app) automaticky sťahuje dennú spotrebu elektriny a HDO rozvrh z portálu [ZSDIS diportal.sk](https://www.diportal.sk) a integruje ich do Home Assistant Energy Dashboardu.

### Čo doplnok poskytuje
- **Hodinové štatistiky pre Energy Dashboard** — spotreba (`zsdis_diportal:consumption_total`, `zsdis_diportal:consumption_vt`, `zsdis_diportal:consumption_nt`) aj náklady v EUR (`zsdis_diportal:cost_total`, `zsdis_diportal:cost_vt`, `zsdis_diportal:cost_nt`) vrátane historického backfillu.
- **Rozdelenie VT / NT s lokálnou cache** — 15-minútové dáta rozdelené podľa živého HDO rozvrhu zo stránky `www.zsdis.sk`, s automatickou zálohou v `/data/hdo_cache.json` pri výpadku webu.
- **Senzory spotreby, ceny a 2Captcha kreditu** — `sensor.zsdis_yesterday_*`, `sensor.zsdis_monthly_consumption` (s atribútmi fakturačného obdobia), `sensor.zsdis_current_month_consumption` (aktuálny mesiac MTD), `sensor.zsdis_current_price` (`€/kWh`) a `sensor.zsdis_twocaptcha_balance` (USD zostatok s nastaviteľným upozornením).
- **HDO pomocníci a aktuálna tarifa** — `sensor.zsdis_current_tariff`, `schedule.zsdis_nt_schedule` a `schedule.zsdis_water_heater_schedule`.
- **Automatické zotavenie a upozornenia v HA** — štartovací retry s exponenciálnym odstupom (`1m → 5m → 15m → 60m`), automatické overovanie neúplných dní (`< 92` intervalov až 7 dní dozadu) a persistentné notifikácie v HA (`zsdis_diportal_auth`, `zsdis_diportal_fetch`, `zsdis_diportal_twocaptcha_balance`).
- **Okamžitý ručný sync** — možnosť spustiť synchronizáciu kedykoľvek cez HA udalosť `zsdis_diportal_sync` bez reštartu doplnku.

### Inštalácia

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmatusk%2Fha-apps)

Alebo manuálne v Home Assistente: **Nastavenia → Doplnky → Obchod s doplnkami → (⋮) Repozitáre** → pridaj `https://github.com/matusk/ha-apps` a nainštaluj **ZSDIS Diportal Client**.

### Prihlásenie a základné nastavenie

Portál `diportal.sk` je chránený neviditeľnou Google reCAPTCHA. Doplnok podporuje dva spôsoby prihlásenia:

- **Možnosť A — Automaticky cez 2Captcha (odporúčané):**
  1. V záložke **Konfigurácia** vyplň `twocaptcha_api_key` ([2Captcha.com](https://2captcha.com/)), `portal_username` a `portal_password`.
  2. Pole `cookie_string` nechaj prázdne (alebo ako počiatočnú zálohu).
  3. Ulož a spusti doplnok.
- **Možnosť B — Manuálne cookies z prehliadača (záloha):**
  1. Prihlás sa v Chrome na `https://www.diportal.sk`, otvor `F12` → **Network**, obnov stránku (`F5`).
  2. Klikni na ľubovoľnú požiadavku na `www.diportal.sk`, skopíruj hodnotu hlavičky **`Cookie:`** a vlož ju do `cookie_string`.

Nezabudni nastaviť svoj **`hdo_primary`** kód zo zmluvy (prípadne aj `hdo_water_heater` pre bojler) a ceny taríf `tariff_high_rate` / `tariff_low_rate`. ID odberného miesta (`delivery_point_id`) a partnera (`business_partner_id`) doplnok zistí automaticky — ak máš pod jedným ZSDIS účtom viac odberných miest, pri štarte vypíše do logu všetky nájdené `deliveryPointId`, aby si si mohol zvoliť konkrétne.

### Ručný sync a zmena cien

- **Okamžitý ručný sync:** Namiesto čakania na plánovanú hodinu alebo reštartu doplnku stačí v **Nástroje pre vývojárov → Udalosti** (alebo z tlačidla/automatizácie) odpáliť udalosť `zsdis_diportal_sync`:

```yaml
script:
  zsdis_sync_now:
    alias: "Sync ZSDIS Now"
    sequence:
      - event: zsdis_diportal_sync
```

- **Zmena cien taríf & offline prepočet:** Pri zmene cenníka stačí upraviť `tariff_high_rate` / `tariff_low_rate` **bez** zapínania `force_reimport`. Ak chceš spätne prepočítať historické náklady (alebo definovať ceny pre rôzne roky), použi voliteľný zoznam `tariff_history` vo formáte `RRRR-MM-DD:VT:NT` a prepínač `recalculate_costs: true` (prípadne udalosť `zsdis_diportal_recalculate_costs`) — prepočet prebehne lokálne z HA Recordera bez volania `diportal.sk`.

### Nastavenie Energy Dashboardu

1. Prejdi do **Nastavenia → Ovládacie panely → Energia**.
2. V sekcii **Elektrická sieť** klikni na **Pridať spotrebu**:
   - **Jednotarifne:** vyber `zsdis_diportal:consumption_total` a ako sledovanie nákladov vyber `zsdis_diportal:cost_total`.
   - **Dvojtarifne (VT/NT):** pridaj `zsdis_diportal:consumption_vt` (s nákladmi `zsdis_diportal:cost_vt`) a potom `zsdis_diportal:consumption_nt` (s nákladmi `zsdis_diportal:cost_nt`).

*Poznámka: ZSDIS zverejňuje 15-minútové dáta vždy nasledujúce ráno, takže „Dnes“ ostáva prázdne a „Včera“ aj história sa doplnia automaticky.*

Podrobný zoznam všetkých konfiguračných volieb a technické detaily nájdeš v anglickej sekcii nižšie, v [DOCS.md](./DOCS.md), histórii zmien [CHANGELOG.md](./CHANGELOG.md) a pláne rozvoja [ROADMAP.md](./ROADMAP.md).

---

## English

This Home Assistant App automatically fetches your daily energy consumption and HDO tariff schedule from [ZSDIS diportal.sk](https://www.diportal.sk) and pushes them into your Home Assistant Energy Dashboard.

It tracks and provides:
- **Hourly Energy Dashboard statistics** — consumption (`zsdis_diportal:consumption_total`, `zsdis_diportal:consumption_vt`, `zsdis_diportal:consumption_nt`) and EUR cost (`zsdis_diportal:cost_total`, `zsdis_diportal:cost_vt`, `zsdis_diportal:cost_nt`) backfilled directly into HA Recorder
- **VT/NT split with disk cache fallback** — high and low tariff consumption derived from your live ZSDIS HDO schedule, persisted to `/data/hdo_cache.json` if `www.zsdis.sk` is unreachable
- **Daily, monthly, price & 2Captcha balance sensors** — `sensor.zsdis_yesterday_*`, `sensor.zsdis_monthly_consumption` (with billing period attributes), `sensor.zsdis_current_month_consumption` (month-to-date), `sensor.zsdis_current_price` (`EUR/kWh`), and `sensor.zsdis_twocaptcha_balance` (USD, with configurable low-balance threshold)
- **HDO Tariff Status & Schedule Helpers** — `sensor.zsdis_current_tariff`, `schedule.zsdis_nt_schedule`, and `schedule.zsdis_water_heater_schedule`
- **Outage resilience & alerts** — startup authentication backoff (`1m → 5m → 15m → 60m`), automatic re-checks for incomplete days (`< 92` intervals within 7 days), and Home Assistant persistent notifications (`zsdis_diportal_auth`, `zsdis_diportal_fetch`, `zsdis_diportal_twocaptcha_balance`)
- **On-demand manual sync** — fire the `zsdis_diportal_sync` Home Assistant event anytime to trigger an immediate sync without restarting the app

### Installation

1. In your Home Assistant UI, navigate to **Settings → Add-ons → Add-on Store**.
2. Click the three dots (top right) and select **Repositories**.
3. Add the URL of this repository: `https://github.com/matusk/ha-apps`
4. Refresh the page and search for **ZSDIS Diportal Client**.
5. Click **Install**.

### Authentication & Configuration

The ZSDIS portal (`diportal.sk`) is protected by Google invisible reCAPTCHA. **This app supports two modes of authentication**: Automated via 2Captcha v2 API (Recommended), or Manual via Session Cookies.

You can configure *either* or *both*. If both are configured, the app prioritizes existing valid cookies and automatically falls back to 2Captcha when the session expires.

#### Option A: Fully Automated via 2Captcha (Recommended)

1. Go to the App **Configuration** tab.
2. Fill in `twocaptcha_api_key` ([2Captcha.com](https://2captcha.com/)).
3. Fill in `portal_username` and `portal_password`.
4. Leave `cookie_string` blank (unless you also want a manual fallback).
5. **Save** and **Start** the app.

#### Option B: Manual Cookie Extraction (Fallback)

1. Open Google Chrome, go to [https://www.diportal.sk](https://www.diportal.sk), and **Log In**.
2. Press `F12` to open Developer Tools → **Network** tab, then refresh (`F5`).
3. Click any request to `www.diportal.sk`, copy the **`Cookie:`** value under **Request Headers**.
4. Paste it into `cookie_string` in the App Configuration, **Save**, and **Restart**.

#### App Configuration Reference

| Option | Default | Description |
|--------|---------|-------------|
| `twocaptcha_api_key` | *(blank)* | Your API key for 2Captcha.com (for automated login) |
| `portal_username` | *(blank)* | Your login email/username for `diportal.sk` |
| `portal_password` | *(blank)* | Your password for `diportal.sk` |
| `cookie_string` | *(blank)* | Optional raw `Cookie:` header string from `diportal.sk` |
| `delivery_point_id` | *(blank)* | Optional EIC / ID (`24Z...`) to select a specific meter (multi-meter accounts log all discovered IDs on startup) |
| `business_partner_id` | *(blank)* | Optional partner ID (`51000...`) if auto-discovery fails |
| `hdo_primary` | *(blank)* | Your main tariff HDO code from your ZSDIS contract (e.g. `259`) |
| `hdo_water_heater` | *(blank)* | Optional boiler/water heater HDO code |
| `tariff_high_rate` | `0.18` | High tariff price in €/kWh |
| `tariff_low_rate` | `0.12` | Low tariff price in €/kWh |
| `tariff_history` | `[]` | Optional dated tariff periods (`YYYY-MM-DD:VT:NT`, e.g. `2025-01-01:0.18:0.12`) |
| `recalculate_costs` | `false` | Recalculate `zsdis_diportal:cost_*` offline from HA Recorder on startup (auto-resets to `false`) |
| `twocaptcha_low_balance_threshold` | `0.5` | USD threshold for low-balance notifications (`0` disables) |
| `update_hour` | *(random 4–12)* | Optional hour (`0–23`, Bratislava time); leave empty to pick a random hour in `4–12` |
| `randomise_run_minute` | `true` | Pick a random minute (`1–59`) within `update_hour` |
| `historical_import` | `true` | Download history into HA Statistics on first start |
| `historical_start_date` | `2024-01-01` | Start date for backfill (`YYYY-MM-DD`) |
| `force_reimport` | `false` | Toggle to `true` to wipe import state and re-download all historical data |
| `keep_alive_ping` | `false` | Ping the portal every 20–40 min during idle (only needed for manual cookies without 2Captcha) |
| `log_level` | `info` | Log verbosity |

### Home Assistant Energy Dashboard Setup

1. Go to **Settings → Dashboards → Energy**.
2. Under **Electricity grid**, click **Add Consumption**.
3. **Choose your setup:**
   - **Option A (Simple Total):** Select **`zsdis_diportal:consumption_total`** (`ZSDIS Consumption Total`) and link **`zsdis_diportal:cost_total`** (`ZSDIS Cost Total`) for cost tracking.
   - **Option B (Multi-Tariff):**
     1. Add **`zsdis_diportal:consumption_vt`** (`ZSDIS Consumption VT (High Tariff)`) and link **`zsdis_diportal:cost_vt`** (`ZSDIS Cost VT (High Tariff)`).
     2. Click **Add Consumption** again, select **`zsdis_diportal:consumption_nt`** (`ZSDIS Consumption NT (Low Tariff)`), and link **`zsdis_diportal:cost_nt`** (`ZSDIS Cost NT (Low Tariff)`).
4. Click **Save**.

*Note: Because ZSDIS only publishes data the following morning, your Energy Dashboard for "Today" will usually be empty, while "Yesterday" and historical days will be populated automatically.*

### Manual Sync & Tariff Rate Updates

- **On-demand sync:** Fire `zsdis_diportal_sync` from **Developer Tools → Events** or via a script bound to a dashboard button:

```yaml
script:
  zsdis_sync_now:
    alias: "Sync ZSDIS Now"
    sequence:
      - event: zsdis_diportal_sync
```

- **Updating tariff prices & offline recalculation:** For a simple forward-only change, update `tariff_high_rate` / `tariff_low_rate` **without** enabling `force_reimport`. To track multi-year tariff changes or retroactively recalculate `zsdis_diportal:cost_*` locally from existing HA Recorder consumption data (zero `diportal.sk` / 2Captcha calls), configure `tariff_history` (`YYYY-MM-DD:VT:NT`) and toggle `recalculate_costs: true` or fire the `zsdis_diportal_recalculate_costs` event.

See also: [DOCS.md](./DOCS.md) | [CHANGELOG.md](./CHANGELOG.md) | [ROADMAP.md](./ROADMAP.md)

### Privacy & Security

This app connects directly from your Home Assistant instance to ZSDIS servers (and optionally `api.2captcha.com` for automated logins) using verified HTTPS connections. Secrets are masked in the Home Assistant UI and never logged.
