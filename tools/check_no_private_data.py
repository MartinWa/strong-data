"""Fail when private data is tracked by git, by name or by content.

A line that legitimately needs to look like private data (for example a security
contact address) can opt out of the content scan by carrying the marker
``hygiene: allow``. Tracked file contents are read from the index, which is what a
commit would contain; ``--untracked`` runs the same checks over the working copies
git would add. The check needs a git working tree: outside one it stops with a
message instead of guessing which files to read. Files are streamed, never loaded
whole, so a large image is still inspected for metadata.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath
from typing import BinaryIO


class GitUnavailable(Exception):
    """The scan cannot list files, so it must not pretend the tree is clean."""


BAD_SUFFIXES = (
    ".7z",
    ".bak",
    ".backup",
    ".csv",
    ".db",
    ".dump",
    ".env",
    ".gz",
    ".pdf",
    ".sql",
    ".sqlite",
    ".sqlite3",
    ".tar",
    ".tgz",
    ".zip",
)
BAD_DIRECTORIES = frozenset({"planning", "reference"})
MAX_SCAN_BYTES = 2 * 1024 * 1024
BLOCK_BYTES = 64 * 1024
ALLOW_MARKER = "hygiene: allow"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_METADATA_CHUNKS = frozenset({b"tEXt", b"iTXt", b"zTXt", b"eXIf"})
JPEG_EXIF_MARKER = b"Exif\x00\x00"

CONTENT_PATTERNS = (
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    (
        "GitHub token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})"),
    ),
    ("Slack token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    (
        "assigned secret",
        re.compile(
            r"(?i)\b(secret[_-]?key|api[_-]?key|token|password)\b\s*[:=]\s*[\"'][A-Za-z0-9_\-/+]{32,}[\"']"
        ),
    ),
    (
        "email address",
        re.compile(r"[A-Za-z0-9._%+-]+@(?!example\.(?:com|org|net)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    ),
    (
        "absolute host path",
        re.compile(
            r"(?:[A-Za-z]:\\Users\\|/Users/[A-Za-z]|/home/(?!developer\b)[A-Za-z]|/(?:root|srv|mnt)/)"
        ),
    ),
)


def is_violation(path: str) -> bool:
    candidate = PurePosixPath(path)
    if any(part in BAD_DIRECTORIES for part in candidate.parts):
        return True
    name = candidate.name.lower()
    if name.startswith(".env") and name != ".env.example":
        return True
    if ".db-" in name or ".sqlite-" in name or ".sqlite3-" in name:
        return True
    return name.endswith(BAD_SUFFIXES)


def find_violations(paths: Iterable[str]) -> list[str]:
    return sorted(path for path in paths if is_violation(path))


def skip_bytes(stream: BinaryIO, count: int) -> None:
    remaining = count
    while remaining > 0:
        block = stream.read(min(BLOCK_BYTES, remaining))
        if not block:
            return
        remaining -= len(block)


def png_metadata_findings(path: str, stream: BinaryIO) -> list[str]:
    findings = []
    if stream.read(len(PNG_SIGNATURE)) != PNG_SIGNATURE:
        return findings
    while True:
        header = stream.read(8)
        if len(header) < 8:
            return findings
        length = int.from_bytes(header[:4], "big")
        chunk_type = header[4:8]
        if chunk_type in PNG_METADATA_CHUNKS:
            findings.append(f"{path}: PNG {chunk_type.decode('latin-1')} metadata chunk")
        if chunk_type == b"IEND":
            return findings
        skip_bytes(stream, length + 4)


def jpeg_metadata_findings(path: str, stream: BinaryIO) -> list[str]:
    overlap = b""
    while True:
        block = stream.read(BLOCK_BYTES)
        if not block:
            return []
        window = overlap + block
        if JPEG_EXIF_MARKER in window:
            return [f"{path}: JPEG Exif metadata"]
        overlap = window[-(len(JPEG_EXIF_MARKER) - 1) :]


def read_text_sample(stream: BinaryIO) -> str:
    head = stream.read(MAX_SCAN_BYTES)
    tail = b""
    while True:
        block = stream.read(BLOCK_BYTES)
        if not block:
            break
        tail = (tail + block)[-MAX_SCAN_BYTES:]
    return (head + tail if tail else head).decode("utf-8", errors="ignore")


def scan_stream(path: str, stream: BinaryIO) -> list[str]:
    name = PurePosixPath(path).name.lower()
    if name.endswith(".png"):
        return png_metadata_findings(path, stream)
    if name.endswith((".jpg", ".jpeg")):
        return jpeg_metadata_findings(path, stream)
    findings = []
    for line_number, line in enumerate(read_text_sample(stream).splitlines(), start=1):
        if ALLOW_MARKER in line:
            continue
        for label, pattern in CONTENT_PATTERNS:
            if pattern.search(line):
                findings.append(f"{path}:{line_number}: {label}")
    return findings


def content_violations(paths: Iterable[str]) -> list[str]:
    findings = []
    for path in paths:
        candidate = Path(path)
        if candidate.is_symlink():
            findings.append(f"{path}: symlink, not inspected")
            continue
        try:
            with candidate.open("rb") as stream:
                findings.extend(scan_stream(path, stream))
        except OSError as error:
            findings.append(f"{path}: cannot be inspected ({error.strerror or error})")
    return findings


class BlobStream:
    """Read at most ``size`` bytes of one blob from a pipe, then stop."""

    def __init__(self, stream: BinaryIO, size: int) -> None:
        self._stream = stream
        self._remaining = size

    def read(self, count: int = -1) -> bytes:
        if self._remaining <= 0:
            return b""
        if count < 0 or count > self._remaining:
            count = self._remaining
        data = self._stream.read(count)
        self._remaining -= len(data)
        return data

    def drain(self) -> None:
        skip_bytes(self, self._remaining)


def index_streams(paths: list[str]) -> Iterator[tuple[str, BlobStream | None]]:
    newline = "\n"
    query = "".join(f":{path}{newline}" for path in paths if newline not in path)
    try:
        process = subprocess.Popen(
            ["git", "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError as error:
        raise GitUnavailable(
            "git is not installed, so the scan cannot read the indexed content."
        ) from error
    if process.stdin is None or process.stdout is None:
        raise GitUnavailable("git cat-file could not be started.")
    try:
        process.stdin.write(query.encode())
        process.stdin.close()
        for path in paths:
            if newline in path:
                yield path, None
                continue
            header = process.stdout.readline()
            if not header:
                detail = process.stderr.read() if process.stderr else b""
                raise GitUnavailable(
                    f"git cat-file failed: {detail.decode(errors='replace').strip()}"
                )
            parts = header.split()
            if len(parts) < 3:
                yield path, None
                continue
            stream = BlobStream(process.stdout, int(parts[2]))
            yield path, stream
            stream.drain()
            process.stdout.readline()
    finally:
        process.wait()


def index_content_violations(paths: list[str]) -> list[str]:
    findings = []
    for path, stream in index_streams(paths):
        if stream is None:
            findings.append(f"{path}: not in the index")
            continue
        findings.extend(scan_stream(path, stream))
    return findings


def git_files(*arguments: str) -> list[str]:
    try:
        result = subprocess.run(["git", *arguments], capture_output=True, check=True)
    except FileNotFoundError as error:
        raise GitUnavailable(
            "git is not installed, so the scan cannot list the files to check."
        ) from error
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode(errors="replace").strip()
        raise GitUnavailable(f"git {arguments[0]} failed: {detail}") from error
    return [entry.decode() for entry in result.stdout.split(b"\0") if entry]


def tracked_files() -> list[str]:
    return git_files("ls-files", "-z")


def candidate_files() -> list[str]:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as error:
        raise GitUnavailable(
            "git is not installed, so the scan cannot list the files to check."
        ) from error
    if result.returncode != 0 or result.stdout.strip() != b"true":
        raise GitUnavailable(
            "this is not a git working tree, so there are no files the scan can list. "
            "Run the check from a checkout of the repository."
        )
    return tracked_files()


def untracked_files() -> list[str]:
    return git_files("ls-files", "-z", "--others", "--exclude-standard")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fail when private data is present by file name or by content."
    )
    parser.add_argument(
        "--untracked",
        action="store_true",
        help="scan files git would add (untracked, ignored paths excluded) instead of the "
        "tracked tree",
    )
    arguments = parser.parse_args(argv)

    if arguments.untracked:
        scope = "untracked"
        lister = untracked_files
        scanner = content_violations
    else:
        scope = "tracked"
        lister = candidate_files
        scanner = index_content_violations

    try:
        files = lister()
        findings = scanner(files)
    except (GitUnavailable, OSError) as error:
        print(f"Hygiene check cannot run: {error}", file=sys.stderr)
        return 2

    violations = find_violations(files)
    if violations:
        print(f"{scope.capitalize()} private-data files found:")
        for path in violations:
            print(f"  {path}")
    if findings:
        print(f"Private data found in {scope} file contents:")
        for finding in findings:
            print(f"  {finding}")
    if violations or findings:
        return 1
    print(f"Hygiene check passed: no private-data files or content are {scope}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
