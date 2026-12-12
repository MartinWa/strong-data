# Deployment

strong-data ships as a non-root container image and publishes no ports on its own:
run it behind a TLS-terminating reverse proxy. SQLite is the only datastore and
lives in a host directory mounted at `/app/data`.

## Requirements

- Docker Engine 24 or newer, with a current Docker Compose release
- a TLS-terminating reverse proxy (Caddy, nginx, Traefik, or a NAS proxy app)
- an `amd64` or `arm64` host

## Images

Released images are published to GHCR for `linux/amd64` and `linux/arm64`:

```sh
docker pull ghcr.io/martinwa/strong-data:latest
```

Pin a version (`ghcr.io/martinwa/strong-data:1.0.0`) or, better, a digest
(`ghcr.io/martinwa/strong-data@sha256:...`) for a deployment you do not want to
change underneath you. To build from a working copy instead:

```sh
docker build --target production -t strong-data:local .
# or let Compose do it, without touching the default deployment path:
docker compose -f compose.yaml -f compose.local-build.yaml up -d
```

`compose.local-build.yaml` always builds and tags `strong-data:local`, whatever
`STRONG_IMAGE` says, so it cannot quietly deploy a published image or overwrite a
release tag with local source.

The image carries both the maintained `locale/sv/LC_MESSAGES/django.po` and the
`django.mo` compiled from it during the build, so a released image serves both
languages without a build step on your host. Nothing is mounted over it, and the
server never writes the catalogue at runtime, so the read-only root stays
read-only. A working copy compiles its own; see
[language and the Swedish catalogue](development.md#language-and-the-swedish-catalogue).

## Configuration

`compose.yaml` reads its values from a private `.env` file next to it, or from the
shell when they are exported there. `.env.example` is the copyable list, with the
three values that have no usable default at the top: `STRONG_SECRET_KEY`,
`STRONG_ALLOWED_HOSTS` and `STRONG_TRUSTED_PROXY`. The example already sets
`STRONG_TRUSTED_PROXY=*`, which is correct when the container is reachable only
from a trusted Docker network or a loopback port.

Production configuration fails loudly rather than half-working: the application
refuses to start when `STRONG_SECRET_KEY` is missing or still the placeholder from
`.env.example`, and the server refuses to start without `STRONG_TRUSTED_PROXY`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `STRONG_SECRET_KEY` | none, required | Django secret. Generate one per installation: `python -c "import secrets; print(secrets.token_urlsafe(50))"`. `STRONG_SECRET_KEY_FILE` reads the value from a file instead, for Docker or Podman secrets. |
| `STRONG_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated public hostnames the proxy forwards, e.g. `workouts.example.com`. Requests with any other `Host` are rejected. |
| `STRONG_TRUSTED_PROXY` | none, required | Address allowed to set forwarding headers. Use `*` when the container is reachable only from a trusted Docker network or a loopback port, or the proxy's IP address on that network to narrow it. Without it `X-Forwarded-Proto` is ignored and HTTPS form submissions fail the CSRF origin check. With a specific address (not `*`, not empty) the app also honors the proxy's `X-Forwarded-Proto` itself (`SECURE_PROXY_SSL_HEADER`); with `*` it does not, and the server prints a warning at startup when `STRONG_HOST_PORT` also publishes the port on the host, because then any client that can reach the port can spoof forwarding headers. |
| `STRONG_IMAGE` | `ghcr.io/martinwa/strong-data:latest` | Image tag or digest to deploy. |
| `STRONG_TIME_ZONE` | `UTC` | IANA zone name, e.g. `Europe/Stockholm`. New sessions use this zone to interpret Strong's wall-clock timestamps. Existing sessions keep their import zone for later merges. The current zone controls local time rendering. |
| `STRONG_LOCALE_DIR` | empty, which means `locale/` in the working copy | Where Django reads compiled catalogues from. The production image leaves it unset and compiles into `/app/locale`; the development image points it at `/state/locale` so a read-only checkout is never written to. |
| `PUID` / `PGID` | `1000` / `1000` | UID and GID the process runs as and that must own the `data` directory. |
| `STRONG_DEBUG` | `false` | Never enable on a public instance, and not passed by the production Compose file at all. With `false` the session, CSRF and language cookies are `Secure`, so the app must be served over HTTPS. |
| `STRONG_CSRF_TRUSTED_ORIGINS` | empty | Comma-separated `https://` origins, only needed if the proxy rewrites the `Host` header. |
| `STRONG_UPDATE_CHECK` | `true` | Lets the footer ask GitHub for the latest stable release and show a dot when a newer one exists. Cached for six hours; never blocks page rendering. Set `false` for an installation that must make no outbound requests. |
| `STRONG_VERSION` | set by the image | The version the footer reports. The production image passes its build argument, which defaults to `development`; a local checkout with no value set reads its own `git describe --tags` instead, so a modified tree or an untagged commit never claims to be a release. Only a value that parses as a stable tag such as `1.2.3` asks GitHub for updates at all. |
| `STRONG_PENDING_SWEEP_SECONDS` | `900` | How often the server deletes expired staged uploads and undo backups. `0` turns the background sweep off, for an installation that prefers an external `manage.py purge_pending` schedule. |
| `STRONG_PENDING_DIR` | `/tmp/strong-data-pending` | Directory holding `staged/` (upload previews awaiting confirmation) and `undo/` (deleted-session backups). The default is the container's tmpfs, so both vanish when the container is recreated. To keep undo across upgrades, point this at a directory on the data volume, for example `/app/data/pending`, owned by `PUID:PGID`; a shared directory is safe, because the sweep only looks inside those two subdirectories and only removes files it created. |
| `STRONG_UNDO_TTL_SECONDS` | `86400` | How long a deleted session can be restored. Ignored for stashes that the sweep has already removed. |
| `STRONG_PORT` | `8000` | Listen port inside the container. Leave it alone: `compose.host-port.yaml` publishes container port 8000, and the production Compose file passes no value for it. |
| `STRONG_DB_PATH` | `/app/data/strong.sqlite3` | Set by the image. Override only when you mount the database somewhere else. |
| `STRONG_STATIC_ROOT` | `/app/staticfiles` | Where collected static files live. The image ships them and is read-only, so override only together with a writable volume. |
| `STRONG_NETWORK` | `strong-data` | Name of the Docker network Compose creates for the app. |
| `PROXY_NETWORK` | `proxy` | Existing proxy network to join, used only with `compose.proxy-network.yaml`. |
| `STRONG_HOST_PORT` | `8000` | Loopback port, used only with `compose.host-port.yaml`. That override also passes the variable into the container, so the wildcard-proxy warning described above can fire when `STRONG_TRUSTED_PROXY=*` is set. |

The production Compose file passes application variables through untouched and
defaults only the image, the user and the network name, so a value in `.env` (or
exported in the shell) is what the container sees. `STRONG_DB_PATH` and
`STRONG_STATIC_ROOT` come from the image; `STRONG_DEBUG` and `STRONG_PORT` are
deliberately not passed. Compose merges a `compose.override.yaml` next to
`compose.yaml` automatically, which is the place to add anything extra:

```yaml
services:
  strong-data:
    environment:
      - STRONG_DEBUG
      - STRONG_PORT
```

`docker compose config` prints the effective configuration, including which
variables are set.

## First start

The `data` directory is a bind mount, so the host owns it and backups are plain
files. Create it and give it to the same UID and GID the container runs as, or the
app cannot create the database:

```sh
mkdir -p data
sudo chown -R 1000:1000 data
cp .env.example .env
# edit .env: STRONG_SECRET_KEY, STRONG_ALLOWED_HOSTS, and STRONG_TIME_ZONE if you are not on UTC
docker compose up -d
docker compose logs -f strong-data
```

If the data directory is not writable, startup stops with an error that names the
directory and the `chown` that fixes it. Create the first account next.

The server sets `umask 0077` before it opens the database, so `strong.sqlite3` and
its `-wal` / `-shm` sidecar files are created with mode `0600`: readable and
writable only by the user the container runs as.

On each start the container applies migrations and serves the app with waitress.
Static files are collected into the image at build time and served locally by
WhiteNoise; nothing is fetched from a CDN. The container runs read-only with all
Linux capabilities dropped, on a tmpfs `/tmp`, and its built-in health check calls
`GET /api/v1/healthz` every 30 seconds:

```sh
docker compose ps
curl -fsS https://workouts.example.com/api/v1/healthz
```

Do not point the `data` directory at NFS or SMB: SQLite write-ahead logging is not
safe on network filesystems.

## Accounts

Signup is disabled and there is no self-service password reset, so every account
is created by an administrator. Create the first one once the stack is up:

```sh
docker compose exec strong-data python manage.py createsuperuser
```

It prompts for a username, e-mail and password. For a scripted setup, pass the
password in the environment and give the e-mail explicitly: `--noinput` needs a
value for every required field, and an empty one is allowed.

```sh
docker compose exec -e DJANGO_SUPERUSER_PASSWORD='<password>' strong-data \
  python manage.py createsuperuser --noinput --username <name> --email ''
```

Sign in at `/accounts/login/`. This account is an administrator: a superuser sees
every account's sessions in `/admin/`. Use it to create the people who import
their own workouts, under **Authentication and Authorization → Users** in
`/admin/`, leaving **Staff status** and **Superuser status** unchecked — an
ordinary account needs neither to log in and use the app. Only superusers can add
users, so keep `createsuperuser` for administrators.

Every account is separate: each one imports its own CSV, keeps its own
muscle-group corrections and API tokens, and never sees another account's data
outside the admin.

## Connecting a reverse proxy

Two patterns cover every common home lab setup. The application needs no
proxy-specific settings for either one.

### A proxy container on a shared Docker network (default)

Compose creates a network named `strong-data`. Attach your proxy container to it and
forward to `strong-data:8000`:

```sh
docker network connect strong-data caddy
```

If your proxy already owns a private network that all your services join, use that
network instead. Its name is the only value you need:

```sh
docker network ls
echo 'PROXY_NETWORK=proxy' >> .env
docker compose -f compose.yaml -f compose.proxy-network.yaml up -d
```

### A proxy on the host

For a proxy installed on the host itself, such as a NAS reverse-proxy package or a
native nginx or Caddy, publish the port on loopback. It is never reachable from
outside the host:

```sh
docker compose -f compose.yaml -f compose.host-port.yaml up -d
```

Point the proxy at `http://127.0.0.1:8000` and set `STRONG_HOST_PORT` if 8000 is
taken. Do not bind the port to `0.0.0.0`.

### Proxy settings

Terminate TLS at the proxy, keep the app unreachable from the public network
except through it, and raise the proxy's upload size limit only as far as needed
for the 10 MB upload limit. Forward the original `Host` and the client's
`X-Forwarded-Proto` on every request:

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    client_max_body_size 10m;
}
```

Caddy forwards `X-Forwarded-Proto` on its own, so this is enough for it:

```caddyfile
workouts.example.com {
    reverse_proxy strong-data:8000
}
```

nginx and Traefik need the header set explicitly. The app enforces the upload
limit on its own side too: the server refuses request bodies above 11 MB before
reading them, so a proxy that forgets its own limit cannot be used to fill the
container's temporary storage. Keep `.env` private: it is gitignored, excluded
from the image build context, and must never be committed.

Prefer naming the proxy's own address in `STRONG_TRUSTED_PROXY` over `*`: with a
specific address the app also trusts the forwarded `X-Forwarded-Proto` at the
Django layer, so HTTPS form submissions pass the CSRF origin check no matter how
the proxy is wired. With `*` that header is ignored by the app, and if
`STRONG_HOST_PORT` publishes the port on the host at the same time, startup
prints a loud warning on stderr: publish the port on `127.0.0.1` only, never on
`0.0.0.0`.

### Transport security

TLS and HSTS are the proxy's job, not the app's. Terminate TLS at the proxy and
send the HSTS header there, so it also covers whatever else that hostname serves.
Caddy:

```caddyfile
workouts.example.com {
    reverse_proxy strong-data:8000
    header Strict-Transport-Security "max-age=31536000; includeSubDomains"
}
```

nginx:

```nginx
add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
```

The app never sends the header itself, so a proxy that does not add it leaves the
deployment without HSTS. The cookies are the app's side: `SameSite=Lax` on both
(Django's default), the session cookie `HttpOnly` (also Django's default), the CSRF
cookie not `HttpOnly` (Django's default again, and the app does not override it),
and `Secure` set on both in production (`SESSION_COOKIE_SECURE` and
`CSRF_COOKIE_SECURE` in `strong_data/settings.py`, lines 73-74), which is why the
app must be reached over HTTPS. `STRONG_DEBUG` turns `Secure` off, for plain-HTTP
local work only.

Failed logins and lockouts are logged and counted. Every failure goes to the `axes`
logger, which writes to the container's console and therefore to
`docker compose logs strong-data`, and django-axes also keeps counter rows in SQLite: one
`AccessAttempt` row per username, connection address and user agent, holding those
three values plus the request path, the query string and the submitted form data
after django-axes' own filtering. Those rows are not deleted when a lockout ends;
they are removed the next time authentication activity finds them expired, one hour
after the row's most recent counted failure. A backup taken while a lockout is
active can therefore contain them.

Those counter rows are the only authentication records Axes writes here, because
both of its optional tables are switched off:
`AXES_ENABLE_ACCESS_FAILURE_LOG = False` (no row per attempt) and
`AXES_DISABLE_ACCESS_LOG = True` (no row per successful sign-in). Django keeps its
own authentication data regardless: the session row for every signed-in browser and
each account's `last_login` timestamp. The logs are a different matter again: Axes
still emits a successful sign-in event at `INFO` and this app points the `axes`
logger at the console, so sign-ins and lockouts are in the container log even though
the database row is gone. Other Django records keep reaching the console as well:
`LOGGING` configures a root logger at `INFO`, so `django.request` warnings are not
lost.

### Rate limiting

The app limits login attempts itself, on both unauthenticated entry points —
`/accounts/login/` and `/admin/` — through django-axes:

- five failed logins for one username from one connection address lock that pair
  out for up to one hour
- once the pair is locked out, the login is answered with the django-axes lockout
  response (HTTP 429) instead of the form, so the password is never checked, even
  when it is the right one
- a blocked retry does not restart the count: the lockout always runs from the last
  counted failure
- a successful login clears the failures counted for that pair
- every failure and lockout is logged on the `axes` logger

The key is the username **and** the connection address together, so a lockout costs
one visitor that one account and nothing else: the same person signing in from
another address, and every other account, still gets the login form. The address is
the one the connection came from, never a header the caller chose: in production
the server trusts `X-Forwarded-For` only from `STRONG_TRUSTED_PROXY` and rewrites
the connection address from the hop that proxy added, and with `STRONG_TRUSTED_PROXY`
set to `*` any client that can reach the port directly can pick the address it is
counted against — which lets a guesser spread attempts over invented addresses but
never reaches another account, and is why `STRONG_TRUSTED_PROXY` should name the
proxy rather than stay `*` (see the wildcard warning above). The counters live in
SQLite with the rest of the data and survive a restart.

The window rolls rather than starting a fixed hour, and expiry is per row rather
than per failure. Each counted failure updates the timestamp of its username,
address and user-agent row, and every failure recorded in that row ages out
together, one hour after that row's most recent counted failure. A lockout therefore
lasts up to the cooloff and can end sooner, when the row that reached the limit
expires, and a blocked retry never extends it.

Proxy-side limiting is then an optional extra layer, useful for throwing away
obvious junk before it reaches the app. For nginx:

```nginx
limit_req_zone $binary_remote_addr zone=auth:10m rate=5r/m;

location = /accounts/login/ {
    limit_req zone=auth burst=5 nodelay;
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    client_max_body_size 10m;
}
location /admin/ {
    limit_req zone=auth burst=5 nodelay;
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    client_max_body_size 10m;
}
```

Each location needs the same `proxy_set_header` lines as `location /` above:
nginx locations do not inherit them, and without `Host` and `X-Forwarded-Proto`
the app sees the upstream address and rejects the request or fails the CSRF
origin check on HTTPS form submissions.

Caddy (`rate_limit` in the site block) and Traefik do the same; the exact
directive differs per proxy, but the two paths above are the ones worth limiting.

## Housekeeping

A CSV is staged on disk until it is confirmed or cancelled, which deletes it
immediately, as does the next upload from the same browser. The sweep catches what
is left behind: it deletes every staged file older than one hour, runs in the
server process every `STRONG_PENDING_SWEEP_SECONDS` (default 900, starting at
boot), and also runs at the start of the preview and sessions pages and once
while accepting an upload.

Undo backups expire after 24 hours and are rejected at restore time once expired.
The same sweep removes their files. Both the lifetime and the staging directory are
passed through by the production Compose file, so `STRONG_UNDO_TTL_SECONDS` and
`STRONG_PENDING_DIR` can be set in `.env`. Uploads are staged in `staged/` and undo
backups in `undo/` below that directory, and the sweep only looks inside those two,
so anything else you keep there (a database, its sidecars, an export you dropped in
by hand) is never deleted. Within them it only removes names it created itself:
`<import id>.csv`, `<import id>.json` and `undo/<stash id>.json`.

Upgrading from a release that staged uploads directly in `STRONG_PENDING_DIR` moves
those files into `staged/` on the first sweep. Adoption is narrow on purpose: the
pair must share an id, the JSON must carry exactly the nine keys of the preview
summary this app writes, and the CSV header must carry the columns the importer
requires, in any order and quoted or not. A file you keep there with a matching
name — an export and its own sidecar, say — never qualifies. To reach that verdict
the sweep opens candidate pairs, which are the only files outside `staged/` and
`undo/` it ever reads: the first 64 KiB of the CSV is enough to check its header,
and a sidecar over 4 MiB is skipped unread. If you had a persistent pending
directory, check it once after upgrading and delete whatever you no longer need:
`docker compose exec strong-data ls -la /app/data/pending`.

Set `STRONG_PENDING_SWEEP_SECONDS=0` to disable the thread and sweep yourself:

```sh
docker compose exec -T strong-data python manage.py purge_pending [--ttl SECONDS]
```

Use `exec`, not `run`: pending files live in the container's `/tmp` tmpfs, which a
fresh container would not see. An installation that mounts a volume at
`STRONG_PENDING_DIR` can run the command from any container instead.

## Auto-updates

The release-status request is separate from page rendering: the footer asks
`/release-status/` after the page has loaded, and that request is the only one that
talks to GitHub. A cold request (nothing cached yet) may wait up to the upstream
timeout before it answers. The result is held in the Django cache, which is
per-process, so any future scheduled fetch has to store its result somewhere shared
— the SQLite data volume — instead of that cache, or each process would keep its
own copy and poll GitHub again.

The image carries no updater and no Watchtower label, so nothing restarts the app
behind your back. If you run Watchtower or Diun, opt this container in explicitly
in your own override file:

```yaml
services:
  strong-data:
    labels:
      - com.centurylinklabs.watchtower.enable=true
```

## Verify and upgrade

When upgrading to merge imports, keep `STRONG_TIME_ZONE` set to the zone used for
your last import until the migration finishes. The migration records that setting
as the import zone for existing sessions.

Merging sessions are matched in each session's recorded import zone, so a later
change of `STRONG_TIME_ZONE` does not turn a re-import into duplicates. Sessions
created before this release only have the zone that was configured while the
migration ran. Migrations `0003` to `0006` change and delete data without a
reverse, so a rollback to an older image is only safe with the database backup
taken before the upgrade.

Take a backup before upgrading (see [backup-and-recovery.md](backup-and-recovery.md)),
update `STRONG_IMAGE` to the new released tag, then:

```sh
docker compose up -d --pull always
```

`--pull always` matters: without it, Compose does not refresh an unchanged tag
such as `latest`. Migrations run automatically on start. To roll back, point
`STRONG_IMAGE` back to the previous tag and restore the database backup together.

## Ownership

The image runs as an unprivileged user and drops every Linux capability, so it can
never `chown` anything, inside the container or on the host. Ownership is therefore
a host concern: the `data` directory must belong to `PUID:PGID` (default
`1000:1000`). On a NAS where those IDs differ, set them and fix the directory once:

```sh
echo 'PUID=1026' >> .env
echo 'PGID=100' >> .env
docker compose down
sudo chown -R 1026:100 data
docker compose up -d
```
