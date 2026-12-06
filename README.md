# matuSK HA Apps

This repository contains custom Home Assistant Apps (formerly known as Add-ons) developed by matuSK.

## Quick Install

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmatusk%2Fha-apps)

### Manual Installation

1. Navigate to your Home Assistant instance.
2. Go to **Settings** → **Add-ons** → **Add-on Store**.
3. Click the three dots (menu) in the top right corner and select **Repositories**.
4. Paste the URL of this repository: `https://github.com/matusk/ha-apps`
5. Click **Add** and then **Close**.
6. Reload or click **Check for updates**, then install **ZSDIS Diportal Client**.

## Available Apps

### [ZSDIS Diportal Client](./zsdis_diportal_client/)
Fetches daily 15-minute energy consumption from ZSDIS `diportal.sk` and integrates hourly external statistics (`zsdis_diportal:consumption_*`) with the Home Assistant Energy Dashboard. Supports automatic VT/NT tariff splitting via live ZSDIS HDO schedules, `schedule.*` helper synchronization, automated 2Captcha login, and historical data backfilling.
