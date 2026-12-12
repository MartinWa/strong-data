# Development

Local setup and checks for working on the application.

## Setup

Python 3.14 is pinned in `.python-version`; uv installs it automatically.

```sh
uv sync --frozen
STRONG_DEBUG=true uv run python manage.py migrate
```

Settings are read from the environment: `STRONG_SECRET_KEY`, `STRONG_DEBUG`,
`STRONG_ALLOWED_HOSTS`, `STRONG_DB_PATH` and `STRONG_TIME_ZONE`. `.env.example`
lists them for Compose, but `uv run` and `manage.py` do not read a `.env` file at
all: export the variables in your shell (`set -a; . ./.env; set +a`) or pass them
per command. Never commit a real `.env`. With `STRONG_DEBUG` unset the app runs in
production mode and refuses to start without a real secret key, so either export
one or set `STRONG_DEBUG=true` as above for the local fallback. `STRONG_TIME_ZONE`
sets the import zone for new sessions and the zone used to render local times.
Existing sessions keep their import zone for later merges. The test suite
supplies its own synthetic key through
`tests/settings.py`, so `uv run pytest -q` needs no environment. The test settings
also switch the login rate limiter off (`AXES_ENABLED = False`), so no suite
throttles itself; `tests/test_rate_limiting.py` turns it back on with
`override_settings` for its own cases.

The version the footer reports comes from `STRONG_VERSION` when it is set, otherwise
from `git describe --tags` of the checkout itself, and reads `development` outside a
working copy or when git cannot answer. A checkout therefore reports what it really
is: `1.2.3` on the tag, `1.2.3-dirty` with local changes, `1.2.3-4-gabc1234` four
commits past it, and `dev-abc1234` on an untagged commit. `project.version` in
`pyproject.toml` is not read at runtime, so it cannot make a build claim a release it
was not cut from. Because that value is read once and cached, `tests/settings.py`
pins `STRONG_VERSION` to `0.1.0` so the suite does not depend on the tag the
developer happens to be standing on.

## Commands

```sh
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run python tools/check_no_private_data.py
uv run python tools/compile_translations.py --check
```

The hygiene guard reads tracked blobs from the object database by object id — what a
commit would contain, not the working copy — and also scans a tracked file's working
copy when git reports it as changed, so a secret added but not yet staged is still
caught. It fails on private file names (databases, CSV exports, PDF documents,
archives, anything under `planning/` or `reference/`), on private content (key
blocks, tokens, e-mail addresses, absolute host paths) and on image metadata.
Content is streamed in blocks, so a screenshot larger than the scan budget is still
inspected and an over-long single line is reported instead of truncating the rest,
and a symbolic link is reported without ever being opened.
`uv run python tools/check_no_private_data.py --untracked` runs the name and content
checks over the working copies git would add, so a stray export is caught before it
is committed. Ignored paths stay outside that scan — `planning/`, `reference/` and
every other `.gitignore` entry — which is exactly why they must never be force-added
with `git add -f`. Both modes need a git checkout: outside a working tree, or with
no `git` on the machine, the guard stops with a `Hygiene check cannot run` message
and exit code 2 rather than guessing which files to read.

## Language and the Swedish catalogue

The interface is English and Swedish. `UiLocaleMiddleware` in
`strong_data/middleware.py` reads the language from the `django_language` cookie
alone: `Accept-Language` is ignored, a missing or unsupported cookie means
English, and `/admin/` and `/api/v1/` are forced to English. It sets
`Content-Language` on every page and API response and adds `Vary: Cookie` to the
responses that actually vary by the cookie.

GNU gettext is not installed here or in the image, so there is no `makemessages`
and no `compilemessages`: the catalogue is maintained by hand in
`locale/sv/LC_MESSAGES/django.po` and compiled with `tools/compile_translations.py`,
which uses `polib`. Only the `.po` is in Git and `*.mo` is ignored.

```sh
uv run python tools/compile_translations.py                    # writes the .mo beside the .po
uv run python tools/compile_translations.py --check            # reports and writes nothing
uv run python tools/compile_translations.py --output DIR       # writes under DIR instead
```

Run the compiler after `uv sync` and after every catalogue edit, then restart a
running server so it reloads the new `.mo`. `--check` writes nothing and fails on
a fuzzy, untranslated or placeholder-mismatched entry, on a plural entry missing
one of the forms the catalogue's own `Plural-Forms` header requires, and on a
translation that swaps a `%(name)s` placeholder for a `{name}` field or changes
the conversion character (`%(name)d` for `%(name)s`); CI runs it,
and the build compiles the catalogue with the same refusal.
`tests/test_translations.py` extracts every marked message from the Python and the
templates and fails when one has no Swedish translation, when the catalogue
carries an entry the source no longer marks, or when a `gettext` call takes its
message from a variable, which would hide the string from the extraction. Adding
a translated string means adding its entry to the `.po`. The suite compiles the
catalogue into a temporary directory of its own, so `uv run pytest -q` renders
Swedish from a clean checkout without a local `.mo`.

`tests/rendering/` holds the server-rendered page checks: they drive Django's test
client and assert on the HTML, so they cover templates and context, not JavaScript.

CI runs these in the Linux development container, plus the lockfile check, the
dependency and image audits, the production-image check and a start of the shipped
image under its own `CMD` and `HEALTHCHECK`. Images that get
audited or published are built without the layer cache, so the Debian packages
they inherit are upgraded on every run instead of a cached `apt-get upgrade`
leaving fixes unapplied while the scan reports them. To reproduce CI's
environment locally:

```sh
docker compose -f compose.development.yaml build strong-data
docker compose -f compose.development.yaml run --rm strong-data pytest -q
docker compose -f compose.development.yaml down
```

## Container development

`compose.development.yaml` is a standalone development stack. It builds the
`development` image target, serves on `127.0.0.1:8002` only, needs no `.env`, and
keeps all state — database, virtualenv, caches — on named volumes while your
working copy is bind-mounted into the container:

```sh
docker compose -f compose.development.yaml up --build
```

Port `8000` is often taken by another service, so this stack publishes loopback
`8002`. Change the mapping in `compose.development.yaml` if `8002` is busy too. The
local-build stack publishes nothing on its own: add `-f compose.host-port.yaml` for
a loopback port, and set `STRONG_HOST_PORT=8002` to match this one.

Rebuild after a dependency change so the seeded virtualenv is refreshed from the
image. It also compiles the translation catalogue at startup: the `.po` files come
from the bind mount at `/app/locale` and the `.mo` files are written to
`/state/locale`, which `STRONG_LOCALE_DIR` points Django at, so an edited `.po`
needs a restart and no rebuild, and the checkout itself is never written to.

## Reports benchmark

The reports page renders the same query layer as the API (`api/queries.py`), so a
new number belongs there and is covered by the parity suite. The benchmark tool
builds a synthetic dataset and times each query block and each report section:

```sh
uv run python tools/benchmark_reports.py
uv run python tools/benchmark_reports.py --json
```

It uses a temporary SQLite database, needs no private data, and enforces the
reference budget (2.5 s for any report section page, 1.0 s for any single block)
unless `--budget 0 --block-budget 0` is passed. Each section is timed for the
default range and for all time. CI runs the small-fixture correctness and
query-count checks and does not run the benchmark.

Reference dataset: 2,000 sessions, 60,000 sets and ten years on the Linux
development image. The pre-optimization baseline for the `all` volume series plus
the muscle breakdown alone was 5.0–5.1 s. After the shared query-layer pass the
recorded timings are:

| Step | Seconds |
| --- | --- |
| Series, volume, 90 days | 0.006 |
| Series, volume, 1 year | 0.014 |
| Series, volume, all time (chunked by year) | 0.145 |
| Muscle totals, all time | 0.233 |
| Consistency card, all time | 0.030 |
| Personal bests, all time | 0.179 |
| Yearly totals | 0.022 |

The report is five section pages, so the tool reports one line per section. A run
on a Windows development host with the same dataset:

| Section page | 90 days | All time |
| --- | --- | --- |
| Overview | 0.538 | 1.117 |
| Time | 0.088 | 0.089 |
| Progress | 0.066 | 0.853 |
| Balance | 0.069 | 0.259 |
| Records | 0.239 | 0.305 |

The overview is the summary page: its four highlight cards read the same queries
as the section pages they link to, so it stays the heaviest page while each
section page only builds its own cards.

Re-run the tool after changing an aggregate; a block that regresses past 1.0 s, or
a section page past 2.5 s, blocks release.

## Optional parity check

Set `STRONG_LOCAL_CSV` to a local export to run the opt-in parser parity test. It
is skipped when unset, so CI stays deterministic and never needs private data.

## Merging Dependabot updates

`.github/workflows/dependabot-auto-merge.yml` merges patch updates with the
`AUTOMERGE_TOKEN` Dependabot secret: a fine-grained token limited to this
repository with `contents: write` and `pull requests: write`. A merge made with
`GITHUB_TOKEN` starts no push workflow, so its commit reaches `main` with no CI
push run, and `tools/publish_release.py` then refuses a release tag on that
commit. Actions secrets are not visible to workflows that Dependabot triggers,
so the token belongs under Dependabot secrets. Without it that job fails before
merging, instead of leaving a commit no release can be tagged on.
