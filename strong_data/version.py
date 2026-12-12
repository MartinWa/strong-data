"""Report the version of a local source checkout.

The image always supplies ``STRONG_VERSION`` (the Dockerfile's build argument), and the
production image ships no ``.git``, so git is only consulted in a working copy.
"""

import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

CHECKOUT_DIRECTORY = Path(__file__).resolve().parent.parent


@lru_cache(maxsize=1)
def app_version() -> str:
    """STRONG_VERSION wins; otherwise the checkout's tag, or "development" without git."""
    return os.environ.get("STRONG_VERSION") or checkout_version(CHECKOUT_DIRECTORY)


def checkout_version(directory):
    try:
        result = subprocess.run(
            [
                "git",
                "describe",
                "--tags",
                "--always",
                "--dirty",
                "--match",
                "[0-9]*.[0-9]*.[0-9]*",
                "--match",
                "v[0-9]*.[0-9]*.[0-9]*",
            ],
            cwd=directory,
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except OSError, subprocess.SubprocessError:
        return "development"
    version = result.stdout.strip()
    if re.fullmatch(
        r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
        r"(-[0-9]+-g[0-9a-f]{7,40})?(-dirty)?",
        version,
    ):
        return version
    if re.fullmatch(r"[0-9a-f]{7,40}(-dirty)?", version):
        return f"dev-{version}"
    return "development"
