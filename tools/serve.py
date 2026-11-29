import ipaddress
import os
import sys

os.umask(0o077)

from pathlib import Path  # noqa: E402

from django.conf import settings  # noqa: E402
from django.core.management import call_command  # noqa: E402
from waitress import serve  # noqa: E402

from strong_data.wsgi import application  # noqa: E402
from workouts import pending  # noqa: E402
from workouts.limits import MAX_REQUEST_BODY_BYTES  # noqa: E402

TRUSTED_PROXY = os.environ.get("STRONG_TRUSTED_PROXY", "").strip() or None
PORT = int(os.environ.get("STRONG_PORT", "8000"))

if TRUSTED_PROXY is None:
    raise SystemExit(
        "STRONG_TRUSTED_PROXY must be set to the reverse proxy address, or to * when the "
        "app is reachable only from a trusted container network. The example .env file "
        "ships *. Without it the proxy's X-Forwarded-Proto header is ignored and HTTPS "
        "form submissions fail CSRF checks."
    )

if TRUSTED_PROXY is not None and TRUSTED_PROXY != "*":
    try:
        ipaddress.ip_address(TRUSTED_PROXY)
    except ValueError:
        raise SystemExit(
            "STRONG_TRUSTED_PROXY must be an IP address, or * for a container network. "
            "A container name never matches the peer address, so X-Forwarded-Proto "
            "would be ignored and HTTPS form submissions would fail CSRF checks. Use "
            "the proxy's IP address on the shared network."
        ) from None

if TRUSTED_PROXY == "*" and os.environ.get("STRONG_HOST_PORT", "").strip():
    print(
        "WARNING: STRONG_TRUSTED_PROXY=* trusts X-Forwarded-* headers from every client "
        "that can reach the port, and STRONG_HOST_PORT publishes that port on the host. "
        "Publish it on 127.0.0.1 only (never 0.0.0.0), or set STRONG_TRUSTED_PROXY to the "
        "proxy's own address instead of *.",
        file=sys.stderr,
    )


def verify_data_directory() -> None:
    directory = Path(settings.DATABASES["default"]["NAME"]).parent
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".write-probe"
        probe.touch()
        probe.unlink()
    except OSError as error:
        raise SystemExit(
            f"Cannot write to {directory}: {error}. The host directory behind the data mount "
            "must be owned by the UID and GID in PUID and PGID, for example "
            "sudo chown -R 1000:1000 data."
        ) from error


verify_data_directory()
call_command("migrate", interactive=False)
pending.start_sweeper(settings.PENDING_SWEEP_SECONDS)
serve(
    application,
    host="0.0.0.0",
    port=PORT,
    trusted_proxy=TRUSTED_PROXY,
    trusted_proxy_headers={"x-forwarded-proto", "x-forwarded-for"},
    clear_untrusted_proxy_headers=True,
    max_request_body_size=MAX_REQUEST_BODY_BYTES,
)
