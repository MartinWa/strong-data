<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/wordmark-on-dark.png">
    <img src="docs/images/wordmark-on-light.png" alt="strong-data" width="260">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/MartinWa/strong-data/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/MartinWa/strong-data/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/MartinWa/strong-data/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/MartinWa/strong-data?label=release"></a>
  <a href="https://github.com/MartinWa/strong-data/pkgs/container/strong-data"><img alt="Container image on GHCR" src="https://img.shields.io/badge/ghcr.io-strong--data%3Alatest-2496ED?logo=docker&amp;logoColor=white"></a>
  <a href="LICENSE"><img alt="License: PolyForm Noncommercial 1.0.0" src="https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue"></a>
</p>

Self-hosted import of your Strong workout CSV into a private SQLite database, with
a server-rendered web UI and a read-only JSON API.

Strong has no API and no way to get your training history out except its own CSV
export. This app imports that export, keeps it in one SQLite file you own, and
turns it into something you can read: sessions, per-exercise progress, personal
records, muscle-group corrections and a token-authenticated API.

- One container, one database file: no external services beyond the optional
  release check (`STRONG_UPDATE_CHECK=false` turns it off), no sidecar, no
  telemetry, nothing loaded from a CDN
- Reports for training load, muscle balance, consistency, personal records and a
  year-over-year comparison, all server-rendered and printable
- Merging import: confirming an export adds what is not stored yet and never
  deletes; re-importing the same export changes nothing
- Individual session deletion on the Sessions page, with time-limited undo in
  the current sign-in session
- English and Swedish interface, chosen in the account menu and kept in a cookie:
  display numbers and the month and weekday names in report copy follow the
  language, table dates stay ISO, and the admin and the API stay English
- Read-only, versioned, owner-scoped API with a generated OpenAPI reference

## What it looks like

**Importing** is always two steps: preview first, confirm to write — [Import an export](docs/usage.md#import-an-export).

![The import preview: the sessions in the file and a sample of their sets](docs/images/import-preview.png)

**Sessions** are the home page, newest first, one row per workout — [Sessions](docs/usage.md#sessions).

![The sessions page: a push workout expanded, with one table per exercise](docs/images/sessions.png)

**Reports** turn the stored history into totals, load, muscle balance, consistency, records and a yearly comparison, split into five sections you switch between — [Reports](docs/usage.md#reports).

![The reports page: headline totals, training load, muscle balance, consistency, records and the yearly comparison](docs/images/reports.png)

**The API** reads the same data back with a bearer token — [API tokens](docs/usage.md#api-tokens).

![The tokens page: named tokens with prefix, creation date, expiry and status](docs/images/tokens.png)

![The API reference at /api/v1/docs: endpoints grouped by tag, with parameters and response schemas](docs/images/api-docs.png)

## Quick start

Docker Engine 24+ with a current Compose release, on `amd64` or `arm64`, behind a
TLS-terminating reverse proxy.

```sh
mkdir -p data && sudo chown -R 1000:1000 data
cp .env.example .env       # set STRONG_SECRET_KEY and STRONG_ALLOWED_HOSTS
docker compose up -d
```

Then attach your proxy to the `strong-data` network, forward it to `strong-data:8000`,
[create the first account](docs/deployment.md#accounts) and log in.
[Deployment](docs/deployment.md) covers every variable, both proxy patterns,
upgrades and backups.

## Documentation

- [Using the app](docs/usage.md)
- [Deployment](docs/deployment.md) — variables, reverse proxy, upgrades
- [Backup and recovery](docs/backup-and-recovery.md)
- [API](docs/api.md) — the interactive reference is served at `/api/v1/docs`
- [Development](docs/development.md), [contributing](CONTRIBUTING.md) and the
  [security policy](SECURITY.md)

## License

PolyForm Noncommercial 1.0.0: source-available, not OSI open source. Run, modify
and share it for any noncommercial purpose, including a home lab, a nonprofit or
research use. Commercial use needs a separate license, arranged through this
repository's Discussions. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

Contributions are accepted under the [CLA](CLA.md), which keeps your copyright and
grants the project the rights that dual licensing needs.
