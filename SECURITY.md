# Security Policy

## Supported Versions

| Version | Supported |
|---------|-----------|
| `0.1.x` | Yes       |
| `< 0.1.0` | No      |

## Reporting a Vulnerability

If you discover a security vulnerability in this repository or the `zsdis_diportal_client` add-on, please **do not open a public GitHub issue**.

Instead, report it privately using GitHub Security Advisories:
- [Report a vulnerability](https://github.com/matusk/ha-apps/security/advisories/new)

## Sensitive Data Reminder

When opening regular bug reports or support requests, **never** include:
- `cookie_string` values (`MYSAPSSO2`, `JSESSIONID`, etc.)
- `portal_password` or `portal_username`
- `twocaptcha_api_key`
- Raw `/data/session.json` contents
