# Roadmap / TODO — ZSDIS Diportal Client

Planned ideas and future enhancements for `zsdis_diportal_client`.

## Planned

### Offline Cost Recalculation & Historical Tariff Periods
- **Goal:** Allow recalculating `zsdis_diportal:cost_total`, `cost_vt`, and `cost_nt` directly from existing hourly `zsdis_diportal:consumption_vt` and `zsdis_diportal:consumption_nt` statistics stored in the Home Assistant Recorder, without re-downloading raw 15-minute data from `diportal.sk`.
- **Tariff history:** Optionally support dated tariff periods (e.g. different `tariff_high_rate` / `tariff_low_rate` effective from a given date) so supplier price changes across years remain accurate after a full recalculation.
- **Current workaround:** When your electricity tariff changes (e.g. on January 1), simply update `tariff_high_rate` and `tariff_low_rate` in the app configuration **without** enabling `force_reimport` — past days retain the old rates while new days use the updated rates.

## Community-Gated

### Solar / PV Grid Export Support (`production_total`)
- **Goal:** Import grid export/production statistics (`zsdis_diportal:production_total`) for Home Assistant Energy Dashboard *Return to grid* and Virtual Battery tracking.
- **Status:** Blocked until a user with an active PV export profile provides an anonymized `/data/raw/raw_response_*.json` sample (collected with `log_level: debug`) so `profileRole` values and export JSON fields can be verified accurately.
