# matuSK HA Apps

[Slovenčina](#slovenčina) | [English](#english)

---

## Slovenčina

Tento repozitár obsahuje vlastné Home Assistant aplikácie (add-ony) vytvorené pre slovenských používateľov.

### Rýchla inštalácia

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmatusk%2Fha-apps)

#### Manuálna inštalácia

1. Otvor svoj Home Assistant.
2. Prejdi do **Nastavenia** → **Doplnky (Add-ons)** → **Obchod s doplnkami**.
3. Vpravo hore klikni na tri bodky a vyber **Repozitáre**.
4. Vlož URL tohto repozitára: `https://github.com/matusk/ha-apps`
5. Klikni **Pridať**, zavri okno a spusti **Skontrolovať aktualizácie**.
6. Nájdi a nainštaluj **ZSDIS Diportal Client**.

### Dostupné aplikácie

#### [ZSDIS Diportal Client](./zsdis_diportal_client/)
Automaticky sťahuje dennú 15-minútovú spotrebu elektriny zo ZSDIS `diportal.sk` a zapisuje hodinové externé štatistiky spotreby (`zsdis_diportal:consumption_*`) aj nákladov (`zsdis_diportal:cost_*`) do Home Assistant Energy Dashboardu. Podporuje automatické rozdelenie VT/NT taríf podľa HDO rozvrhu zo `zsdis.sk` s diskovou cache (`/data/hdo_cache.json`), senzor aktuálnej ceny (`sensor.zsdis_current_price`) a spotreby aktuálneho mesiaca (`sensor.zsdis_current_month_consumption`), synchronizáciu `schedule.*` pomocníkov, automatické prihlásenie cez 2Captcha (vrátane senzora zostatku), HA notifikácie, okamžitý ručný sync cez udalosť `zsdis_diportal_sync` aj historický import dát.

- Dokumentácia: [DOCS.md](./zsdis_diportal_client/DOCS.md) · Zmeny: [CHANGELOG.md](./zsdis_diportal_client/CHANGELOG.md) · Plán: [ROADMAP.md](./zsdis_diportal_client/ROADMAP.md)

---

## English

This repository contains custom Home Assistant Apps (formerly known as Add-ons) developed by matuSK.

### Quick Install

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmatusk%2Fha-apps)

#### Manual Installation

1. Navigate to your Home Assistant instance.
2. Go to **Settings** → **Add-ons** → **Add-on Store**.
3. Click the three dots (menu) in the top right corner and select **Repositories**.
4. Paste the URL of this repository: `https://github.com/matusk/ha-apps`
5. Click **Add** and then **Close**.
6. Reload or click **Check for updates**, then install **ZSDIS Diportal Client**.

### Available Apps

#### [ZSDIS Diportal Client](./zsdis_diportal_client/)
Fetches daily 15-minute energy consumption from ZSDIS `diportal.sk` and integrates hourly external consumption (`zsdis_diportal:consumption_*`) and cost (`zsdis_diportal:cost_*`) statistics with the Home Assistant Energy Dashboard. Supports automatic VT/NT tariff splitting via live ZSDIS HDO schedules with disk cache fallback (`/data/hdo_cache.json`), current price (`sensor.zsdis_current_price`) and month-to-date consumption (`sensor.zsdis_current_month_consumption`) sensors, `schedule.*` helper synchronization, automated 2Captcha login with balance monitoring, HA persistent notifications, on-demand sync via the `zsdis_diportal_sync` event, and historical data backfilling.

- Documentation: [DOCS.md](./zsdis_diportal_client/DOCS.md) · Changelog: [CHANGELOG.md](./zsdis_diportal_client/CHANGELOG.md) · Roadmap: [ROADMAP.md](./zsdis_diportal_client/ROADMAP.md)
