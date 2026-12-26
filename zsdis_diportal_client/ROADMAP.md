# Roadmap / TODO — ZSDIS Diportal Client

Planned ideas and future enhancements for `zsdis_diportal_client`.

## Community-Gated

### Solar / PV Grid Export Support (`production_total`)
- **Goal:** Import grid export/production statistics (`zsdis_diportal:production_total`) for Home Assistant Energy Dashboard *Return to grid* and Virtual Battery tracking.
- **Status:** Blocked until a user with an active PV export profile provides an anonymized `/data/raw/raw_response_*.json` sample (collected with `log_level: debug`) so `profileRole` values and export JSON fields can be verified accurately.

## Completed

- **Offline Cost Recalculation & Historical Tariff Periods** — implemented in `v0.5.0` (`tariff_history`, `recalculate_costs`, and `zsdis_diportal_recalculate_costs` event).
