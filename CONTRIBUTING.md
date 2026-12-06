# Contributing to matuSK HA Apps

Thank you for your interest in contributing to this repository!

## Local Development Setup

1. Fork the repository and create a feature branch from `main`.
2. Set up a Python 3.13 virtual environment:

   ```bash
   python -m venv .venv
   source .venv/bin/activate  # or .venv\Scripts\activate on Windows
   pip install -r zsdis_diportal_client/requirements.txt pytest pytest-asyncio pyyaml tzdata
   ```

3. Run the unit test suite:

   ```bash
   pytest -v
   ```

## Guidelines

- **Never commit secrets or personal data:** Do not include `session.json`, `cookie_string`, `portal_password`, `twocaptcha_api_key`, or real `delivery_point_id` / `business_partner_id` values in code, tests, or logs.
- **Keep translations in sync:** If you add or change any option in `zsdis_diportal_client/config.yaml`, update both `zsdis_diportal_client/translations/en.yaml` and `zsdis_diportal_client/translations/sk.yaml` as well as `zsdis_diportal_client/DOCS.md` and `zsdis_diportal_client/README.md`.
- **Versioning & Changelog:** Bump `version` in `zsdis_diportal_client/config.yaml` and document user-facing changes in `zsdis_diportal_client/CHANGELOG.md` when preparing a release.
- **Pull Requests:** Open a Pull Request against `main` using the PR template and ensure all CI checks (`test-and-validate` and `docker-build-check`) pass.
