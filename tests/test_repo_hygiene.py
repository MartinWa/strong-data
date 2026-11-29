import io
import os
import re
import struct
import subprocess
import zlib
from pathlib import Path

import pytest

from tools.check_no_private_data import (
    MAX_SCAN_BYTES,
    BlobReader,
    GitBlobs,
    GitUnavailable,
    candidate_files,
    content_violations,
    find_violations,
    index_scan,
    line_findings,
    main,
    untracked_files,
)
from tools.publish_release import version_number

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_allows_source_and_synthetic_config_files():
    paths = [
        "README.md",
        "pyproject.toml",
        "uv.lock",
        "src/app.py",
        "tests/parsing/test_parse.py",
        ".env.example",
    ]
    assert find_violations(paths) == []


def test_rejects_private_data_files():
    paths = [
        "export.csv",
        "data.sqlite3",
        "state.db",
        "state.db-wal",
        "dump.sql",
        "backup.sql.gz",
        "archive.zip",
        "secrets.env",
        ".env.local",
        "planning/data-model.md",
        "reference/init.sql",
    ]
    assert find_violations(paths) == sorted(paths)


def test_rejects_private_documents_by_name():
    assert find_violations(["invoice.pdf", "docs/statement.PDF"]) == [
        "docs/statement.PDF",
        "invoice.pdf",
    ]


def test_rejects_sqlite_sidecar_files():
    paths = [
        "db.sqlite3-wal",
        "db.sqlite3-shm",
        "db.sqlite3-journal",
        "state.db-wal",
        "cache.sqlite-shm",
    ]
    assert find_violations(paths) == sorted(paths)


def test_ignore_rules_cover_sqlite_sidecars():
    for ignore_file in (".gitignore", ".dockerignore"):
        path = REPO_ROOT / ignore_file
        if path.is_file():
            patterns = path.read_text(encoding="utf-8").splitlines()
            assert "*.sqlite3-*" in patterns


def test_production_compose_ships_working_defaults():
    text = (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")

    assert 'image: "${STRONG_IMAGE:-ghcr.io/martinwa/strong-data:latest}"' in text
    assert 'user: "${PUID:-1000}:${PGID:-1000}"' in text
    assert "- ./data:/app/data" in text
    assert 'name: "${STRONG_NETWORK:-strong-data}"' in text
    assert "env_file" not in text
    assert "build:" not in text


def test_production_compose_passes_application_variables_through():
    text = (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")
    environment = text[text.index("    environment:") : text.index("    volumes:")]

    for name in (
        "STRONG_SECRET_KEY",
        "STRONG_ALLOWED_HOSTS",
        "STRONG_TRUSTED_PROXY",
        "STRONG_TIME_ZONE",
        "STRONG_SECRET_KEY_FILE",
        "STRONG_CSRF_TRUSTED_ORIGINS",
        "STRONG_UPDATE_CHECK",
        "STRONG_PENDING_SWEEP_SECONDS",
        "STRONG_PENDING_DIR",
        "STRONG_UNDO_TTL_SECONDS",
    ):
        assert f"      - {name}\n" in environment
    assert "${" not in environment
    assert "STRONG_DEBUG" not in text
    assert "STRONG_PORT" not in text


def test_production_compose_hardens_the_container():
    text = (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")

    for hardening in ("read_only: true", "cap_drop", "no-new-privileges:true", "init: true"):
        assert hardening in text


def test_optional_overrides_cover_the_documented_patterns():
    host_port = (REPO_ROOT / "compose.host-port.yaml").read_text(encoding="utf-8")
    proxy_network = (REPO_ROOT / "compose.proxy-network.yaml").read_text(encoding="utf-8")
    local_build = (REPO_ROOT / "compose.local-build.yaml").read_text(encoding="utf-8")

    assert '"127.0.0.1:${STRONG_HOST_PORT:-8000}:8000"' in host_port
    assert "external: true" in proxy_network
    assert 'name: "${PROXY_NETWORK:?Set the existing private proxy network}"' in proxy_network
    assert "image: strong-data:local" in local_build
    assert "pull_policy: build" in local_build
    assert "target: production" in local_build
    assert "STRONG_IMAGE" not in local_build


def test_required_settings_are_documented_consistently():
    example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    deployment = (REPO_ROOT / "docs/deployment.md").read_text(encoding="utf-8")

    assert example[:3] == [
        "STRONG_SECRET_KEY=replace-with-a-long-random-value",
        "STRONG_ALLOWED_HOSTS=workouts.example.com",
        "STRONG_TRUSTED_PROXY=*",
    ]
    for required in ("STRONG_SECRET_KEY", "STRONG_TRUSTED_PROXY"):
        assert f"| `{required}` | none, required |" in deployment
    assert "| `STRONG_ALLOWED_HOSTS` |" in deployment


def test_release_tagging_is_scripted():
    script = (REPO_ROOT / "tools/tag_release.ps1").read_text(encoding="utf-8")

    assert "Switch to main before creating a release tag." in script
    assert "Commit or stash working-tree changes" in script
    assert "tag -a $Version" in script
    assert "refs/tags/$Version" in script


def test_published_package_must_be_publicly_pullable():
    text = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")

    assert "ghcr.io/token?scope=repository" in text
    assert "-f visibility=public" in text
    assert "secrets.PACKAGE_TOKEN || github.token" in text
    assert "it is not public" not in text


def test_release_checks_and_attests_each_platform():
    text = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")

    assert "platforms: linux/amd64" in text
    assert "platforms: linux/arm64" in text
    assert text.count("push-by-digest=true") == 2
    assert text.count("bash tools/check_release_image.sh") == 2
    assert "sbom-amd64.spdx.json" in text
    assert "sbom-arm64.spdx.json" in text


def test_each_release_build_is_built_from_scratch():
    text = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    builds = text.split("uses: docker/build-push-action")[1:]

    assert len(builds) == 2
    for build in builds:
        assert "no-cache: true" in build


def test_ci_builds_the_production_image_without_a_layer_cache():
    text = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    production = text[text.index("- name: Build production image without publishing") :]

    assert "no-cache: true" in production


def test_no_layer_cache_buster_is_left_behind():
    paths = [REPO_ROOT / "Dockerfile", *sorted((REPO_ROOT / ".github/workflows").glob("*.yml"))]

    for path in paths:
        text = path.read_text(encoding="utf-8")
        assert "OS_PACKAGE_DATE" not in text, path.name
        assert "os-package-date" not in text, path.name
        assert "Date the OS package layer" not in text, path.name


def test_contributor_agreement_allows_commercial_relicensing():
    text = (REPO_ROOT / "CLA.md").read_text(encoding="utf-8")

    assert "You retain ownership of the copyright" in text
    assert "sublicense and distribute" in text
    assert "right to relicense" in text
    assert "## 6. Corporate contributions" in text
    assert "harmonyagreements.org" in text
    assert "## 13. Signature records" in text
    assert "the owner of the `MartinWa/strong-data` GitHub repository" in text
    assert "the laws of Sweden" in text
    assert re.search(r"\[[A-Z][A-Z _]*\]", text) is None


def test_contributor_agreement_is_enforced_without_an_archived_action():
    contributing = (REPO_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    workflows = [
        path.read_text(encoding="utf-8") for path in (REPO_ROOT / ".github/workflows").glob("*.yml")
    ]

    assert "Contributor License Agreement" in contributing
    assert "cla-assistant.io" in contributing
    assert not any("contributor-assistant/github-action" in text for text in workflows)
    assert not (REPO_ROOT / "signatures").exists()


def test_example_environment_lists_no_dead_settings():
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    for dead in ("STRONG_ENV_FILE", "STRONG_DB_PATH", "STRONG_STATIC_ROOT"):
        assert dead not in text
    assert "STRONG_SECRET_KEY=" in text
    assert "STRONG_ALLOWED_HOSTS=" in text


def test_production_entrypoint_starts_the_pending_sweeper():
    text = (REPO_ROOT / "tools/serve.py").read_text(encoding="utf-8")

    assert "pending.start_sweeper(settings.PENDING_SWEEP_SECONDS)" in text


def test_production_body_cap_probe_derives_from_the_configured_cap():
    text = (REPO_ROOT / "tools/check_production.py").read_text(encoding="utf-8")

    assert "max_request_body_size=MAX_REQUEST_BODY_BYTES" in (
        REPO_ROOT / "tools/serve.py"
    ).read_text(encoding="utf-8")
    assert "OVERSIZED_BODY_BYTES = MAX_REQUEST_BODY_BYTES + 1" in text


def test_development_compose_needs_no_env_file():
    text = (REPO_ROOT / "compose.development.yaml").read_text(encoding="utf-8")

    assert "env_file" not in text
    assert "target: development" in text
    assert "127.0.0.1:8002:8000" in text


def test_restore_docs_stop_copy_rechown_and_start():
    text = (REPO_ROOT / "docs/backup-and-recovery.md").read_text(encoding="utf-8")
    restore = text[text.index("## Restore") :]

    stop = restore.index("docker compose stop strong-data")
    copy = restore.index("sudo cp ./strong-data-")
    chown = restore.index("sudo chown 1000:1000 data/strong.sqlite3")
    start = restore.index("docker compose start strong-data")
    assert stop < copy < chown < start
    assert "strong.sqlite3-wal" in restore


def test_backup_verification_reads_the_copy_immutably():
    text = (REPO_ROOT / "docs/backup-and-recovery.md").read_text(encoding="utf-8")
    verify = text[text.index("## Verify a backup") : text.index("## Restore")]

    assert "mode=ro&immutable=1" in verify
    assert "uri=True" in verify
    assert "strong-data:local" in verify
    assert "ghcr.io/" in verify


def test_ownership_is_fixed_on_the_host_never_in_a_root_container():
    for document in ("docs/backup-and-recovery.md", "docs/deployment.md"):
        text = (REPO_ROOT / document).read_text(encoding="utf-8")

        assert "--cap-add CHOWN" not in text
        assert "sudo chown" in text


def test_content_scan_flags_private_content(tmp_path):
    sample = tmp_path / "notes.md"
    email = "real.person" + "@" + "corp.example"
    access_key = "AKIA" + "IOSFODNN7EXAMPLE"
    host_path = "C:" + "\\Users\\someone\\export.csv"
    sample.write_text(f"contact {email}\nkey {access_key}\npath {host_path}\n", encoding="utf-8")

    findings = content_violations([str(sample)])

    assert findings == [
        f"{sample}:1: email address",
        f"{sample}:2: AWS access key",
        f"{sample}:3: absolute host path",
    ]


def test_content_scan_allows_synthetic_examples(tmp_path):
    sample = tmp_path / "notes.md"
    sample.write_text(
        "user@example.com\n"
        "https://workouts.example.com/api/v1/healthz\n"
        "editor-home:/home/developer\n",
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == []


def test_content_scan_finds_an_address_that_ends_a_sentence(tmp_path):
    address = "someone" + "@" + "corp.example"
    quoted = "owner" + "@" + "corp.example"
    sample = tmp_path / "notes.md"
    sample.write_text(
        f"mail me at {address}.\nor see ({address})\nquoted '{quoted}'!\nasked why? {quoted}?\n",
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == [
        f"{sample}:1: email address",
        f"{sample}:2: email address",
        f"{sample}:3: email address",
        f"{sample}:4: email address",
    ]


def test_content_scan_keeps_exempt_domains_unreported_after_trimming(tmp_path):
    sample = tmp_path / "notes.md"
    sample.write_text(
        "question for user@example.com.\nor (user@example.org), or user@example.net;\n",
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == []


def test_email_exemption_is_an_exact_domain_match(tmp_path):
    reserved = "user" + "@" + "example.com"
    near_miss = "user" + "@" + "example.company"
    sample = tmp_path / "notes.md"
    sample.write_text(f"reserved {reserved}\nnear miss {near_miss}\n", encoding="utf-8")

    assert content_violations([str(sample)]) == [f"{sample}:2: email address"]


def test_content_scan_honours_the_allow_marker(tmp_path):
    sample = tmp_path / "notes.md"
    email = "real.person" + "@" + "corp.example"
    sample.write_text(f"contact {email}  <!-- hygiene: allow -->\n", encoding="utf-8")

    assert content_violations([str(sample)]) == []


def test_content_scan_flags_assigned_secrets(tmp_path):
    sample = tmp_path / "settings.py"
    long_value = "Abcdefghijklmnopqrstuvwxyz" + "0123456"
    sample.write_text(f'SECRET_KEY = "{long_value}"\n', encoding="utf-8")

    assert content_violations([str(sample)]) == [f"{sample}:1: assigned secret"]


def test_a_placeholder_does_not_hide_a_second_assignment_on_the_same_line(tmp_path):
    sample = tmp_path / "settings.py"
    long_value = "Abcdefghijklmnopqrstuvwxyz" + "0123456"
    sample.write_text(
        f'SECRET_KEY = "changeme"  API_KEY = "{long_value}"\n',
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == [f"{sample}:1: assigned secret"]


def test_a_placeholder_value_is_not_itself_reported(tmp_path):
    sample = tmp_path / "settings.py"
    sample.write_text('SECRET_KEY = "changeme"\n', encoding="utf-8")

    assert content_violations([str(sample)]) == []


def test_content_scan_allows_example_and_test_env_values(tmp_path):
    sample = tmp_path / "example.env"
    sample.write_text(
        "STRONG_SECRET_KEY=replace-with-a-long-random-value\n"
        'os.environ["STRONG_SECRET_KEY"] = "test-only-secret-key-never-for-runtime-000000000000"\n'
        'PASSWORD = "short"\n',
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == []


def test_content_scan_flags_more_absolute_host_paths(tmp_path):
    sample = tmp_path / "notes.md"
    host_path = "D:" + "\\Users\\someone\\export.csv"
    sample.write_text(
        "/" + "root/secret\n" + "/" + "srv/app\n" + "/" + "mnt/disk\n" + host_path + "\n",
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == [
        f"{sample}:{line}: absolute host path" for line in (1, 2, 3, 4)
    ]


def _png_bytes(*extra_chunks: bytes) -> bytes:
    def chunk(chunk_type: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
        return len(payload).to_bytes(4, "big") + chunk_type + payload + crc.to_bytes(4, "big")

    body = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
    body += chunk(b"IDAT", zlib.compress(b"\x00"))
    for chunk_type in extra_chunks:
        body += chunk(chunk_type, b"Comment\x00hello")
    return b"\x89PNG\r\n\x1a\n" + body + chunk(b"IEND", b"")


def test_content_scan_flags_png_metadata_chunks(tmp_path):
    for chunk_type in (b"tEXt", b"iTXt", b"zTXt", b"eXIf"):
        sample = tmp_path / f"image-{chunk_type.decode('latin-1')}.png"
        sample.write_bytes(_png_bytes(chunk_type))

        assert content_violations([str(sample)]) == [
            f"{sample}: PNG {chunk_type.decode('latin-1')} metadata chunk"
        ]


def test_content_scan_allows_png_image_data_only(tmp_path):
    sample = tmp_path / "image.png"
    sample.write_bytes(_png_bytes())

    assert content_violations([str(sample)]) == []


def test_content_scan_flags_jpeg_exif_metadata(tmp_path):
    sample = tmp_path / "photo.jpg"
    sample.write_bytes(b"\xff\xd8\xff\xe1\x00\x10Exif\x00\x00" + b"\x00" * 8 + b"\xff\xd9")

    assert content_violations([str(sample)]) == [f"{sample}: JPEG Exif metadata"]


def test_content_scan_allows_jpeg_without_exif(tmp_path):
    sample = tmp_path / "photo.jpeg"
    sample.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 8 + b"\xff\xd9")

    assert content_violations([str(sample)]) == []


def _oversized_png_bytes() -> bytes:
    def chunk(chunk_type: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
        return len(payload).to_bytes(4, "big") + chunk_type + payload + crc.to_bytes(4, "big")

    body = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
    body += chunk(b"IDAT", b"\x00" * MAX_SCAN_BYTES)
    body += chunk(b"tEXt", b"Comment\x00hello")
    return b"\x89PNG\r\n\x1a\n" + body + chunk(b"IEND", b"")


def test_content_scan_finds_png_metadata_past_the_size_cutoff(tmp_path):
    sample = tmp_path / "screenshot.png"
    sample.write_bytes(_oversized_png_bytes())

    assert sample.stat().st_size > MAX_SCAN_BYTES
    assert content_violations([str(sample)]) == [f"{sample}: PNG tEXt metadata chunk"]


def test_content_scan_finds_jpeg_metadata_past_the_size_cutoff(tmp_path):
    sample = tmp_path / "screenshot.jpg"
    sample.write_bytes(b"\xff\xd8" + b"\x00" * (MAX_SCAN_BYTES + 3) + b"Exif\x00\x00" + b"\xff\xd9")

    assert sample.stat().st_size > MAX_SCAN_BYTES
    assert content_violations([str(sample)]) == [f"{sample}: JPEG Exif metadata"]


def test_content_scan_flags_fine_grained_github_tokens(tmp_path):
    sample = tmp_path / "notes.md"
    token = "github" + "_pat_" + "11ABCDEFG0123456789_" + "zyxwvutsrqponmlkjihgfedc"
    sample.write_text(f"token {token}\n", encoding="utf-8")

    assert content_violations([str(sample)]) == [f"{sample}:1: GitHub token"]


def test_content_scan_reads_the_head_and_tail_of_large_files(tmp_path):
    email = "real.person" + "@" + "corp.example"
    filler = ("a" * 60 + "\n") * (MAX_SCAN_BYTES // 61 + 10)
    head_sample = tmp_path / "head.log"
    head_sample.write_text(f"contact {email}\n" + filler, encoding="utf-8")
    tail_sample = tmp_path / "tail.log"
    tail_sample.write_text(filler + f"contact {email}\n", encoding="utf-8")

    assert content_violations([str(head_sample)]) == [f"{head_sample}:1: email address"]
    tail_findings = content_violations([str(tail_sample)])
    assert len(tail_findings) == 1
    _, tail_line, tail_label = tail_findings[0].rsplit(":", 2)
    assert int(tail_line) > 1
    assert tail_label == " email address"


def test_repository_content_is_clean():
    violations, findings = index_scan()

    assert violations == []
    assert findings == []
    assert content_violations(candidate_files()) == []


def test_repository_tracks_no_private_data_files():
    assert find_violations(candidate_files()) == []


def git_environment():
    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "Synthetic Test",
        "GIT_AUTHOR_EMAIL": "synthetic@example.com",
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00 +0000",
        "GIT_COMMITTER_NAME": "Synthetic Test",
        "GIT_COMMITTER_EMAIL": "synthetic@example.com",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00 +0000",
    }


def git_command(path, *arguments):
    return subprocess.run(  # noqa: S603
        ["git", *arguments],  # noqa: S607
        cwd=path,
        env=git_environment(),
        check=True,
        capture_output=True,
    )


def staging_repository(path):
    (path / ".gitignore").write_text("planning/\n", encoding="utf-8")
    (path / "tracked.txt").write_text("synthetic tracked file\n", encoding="utf-8")
    git_command(path, "init", "-q")
    git_command(path, "add", ".gitignore", "tracked.txt")
    git_command(path, "commit", "-q", "-m", "Synthetic initial commit")


def test_untracked_mode_lists_only_files_git_would_add(tmp_path, monkeypatch):
    staging_repository(tmp_path)
    (tmp_path / "untracked.md").write_text("synthetic notes\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert untracked_files() == ["untracked.md"]
    assert candidate_files() == [".gitignore", "tracked.txt"]


def test_untracked_mode_flags_private_files_before_they_are_tracked(tmp_path, monkeypatch, capsys):
    staging_repository(tmp_path)
    (tmp_path / "export.csv").write_text("Date,Workout Name\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main(["--untracked"]) == 1
    assert "export.csv" in capsys.readouterr().out
    assert main([]) == 0


def test_untracked_mode_reuses_the_content_scan(tmp_path, monkeypatch, capsys):
    staging_repository(tmp_path)
    email = "real.person" + "@" + "corp.example"
    (tmp_path / "notes.md").write_text(f"contact {email}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main(["--untracked"]) == 1
    assert "notes.md:1: email address" in capsys.readouterr().out


def test_untracked_mode_leaves_ignored_private_directories_alone(tmp_path, monkeypatch):
    staging_repository(tmp_path)
    (tmp_path / "planning").mkdir()
    (tmp_path / "planning" / "export.csv").write_text("synthetic\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert untracked_files() == []
    assert main(["--untracked"]) == 0


def test_scanner_fails_outside_a_git_work_tree(tmp_path, monkeypatch, capsys):
    (tmp_path / "export.csv").write_text("Date,Workout Name\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main([]) == 2
    assert main(["--untracked"]) == 2
    assert "not a git working tree" in capsys.readouterr().err


def test_tracked_content_is_read_from_the_index(tmp_path, monkeypatch, capsys):
    staging_repository(tmp_path)
    email = "real.person" + "@" + "corp.example"
    notes = tmp_path / "notes.md"
    notes.write_text(f"contact {email}\n", encoding="utf-8")
    git_command(tmp_path, "add", "notes.md")
    notes.write_text("contact nobody\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert content_violations(["notes.md"]) == []
    assert main([]) == 1
    assert "notes.md:1: email address" in capsys.readouterr().out


def test_untracked_scan_never_follows_a_symlink(tmp_path, monkeypatch, capsys):
    staging_repository(tmp_path)
    email = "real.person" + "@" + "corp.example"
    (tmp_path / "private.txt").write_text(f"contact {email}\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("planning/\nprivate.txt\n", encoding="utf-8")
    try:
        (tmp_path / "innocent.md").symlink_to("private.txt")
    except OSError, NotImplementedError:
        pytest.skip("this platform does not allow creating symlinks")
    monkeypatch.chdir(tmp_path)

    assert main(["--untracked"]) == 1
    output = capsys.readouterr().out
    assert "innocent.md: symbolic link not inspected" in output
    assert "email address" not in output


def test_scanner_fails_cleanly_without_git(monkeypatch, capsys):
    def missing_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr("tools.check_no_private_data.subprocess.run", missing_git)

    assert main([]) == 2
    assert main(["--untracked"]) == 2
    assert "git is not installed" in capsys.readouterr().err


def test_ignore_files_exclude_the_private_directories():
    for ignore_file in (".gitignore", ".dockerignore"):
        lines = (REPO_ROOT / ignore_file).read_text(encoding="utf-8").splitlines()
        assert "planning/" in lines
        assert "reference/" in lines


def add_index_symlink(path, name, target):
    oid = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],  # noqa: S603, S607
        input=target.encode(),
        cwd=path,
        env=git_environment(),
        check=True,
        capture_output=True,
    ).stdout.decode()
    git_command(path, "update-index", "--add", "--cacheinfo", f"120000,{oid.strip()},{name}")


def test_index_symlink_is_reported_even_for_an_exempt_path(tmp_path, monkeypatch, capsys):
    staging_repository(tmp_path)
    add_index_symlink(tmp_path, ".env.example", "private.txt")
    (tmp_path / "private.txt").write_text("contact nobody\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main([]) == 1
    output = capsys.readouterr().out
    assert ".env.example: symbolic link not inspected" in output
    assert "Tracked private-data files found" not in output


def test_working_copy_of_a_tracked_file_is_scanned_when_it_differs(tmp_path, monkeypatch, capsys):
    staging_repository(tmp_path)
    email = "real.person" + "@" + "corp.example"
    (tmp_path / "tracked.txt").write_text(f"contact {email}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main([]) == 1
    assert "tracked.txt:1: email address" in capsys.readouterr().out


def test_renamed_file_working_copy_is_still_scanned(tmp_path, monkeypatch, capsys):
    staging_repository(tmp_path)
    git_command(tmp_path, "mv", "tracked.txt", "renamed.txt")
    email = "real.person" + "@" + "corp.example"
    (tmp_path / "renamed.txt").write_text(f"contact {email}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main([]) == 1
    assert "renamed.txt:1: email address" in capsys.readouterr().out


def test_assigned_secret_is_found_late_in_a_long_line(tmp_path):
    value = "Abcdefghijklmnopqrstuvwxyz" + "0123456"
    sample = tmp_path / "config.js"
    sample.write_text("x" * (256 * 1024) + f' SECRET_KEY = "{value}"\n', encoding="utf-8")

    assert content_violations([str(sample)]) == [f"{sample}:1: assigned secret"]


def test_long_line_with_one_at_sign_is_scanned_without_findings(tmp_path, monkeypatch):
    monkeypatch.setattr("tools.check_no_private_data.MAX_SCAN_BYTES", 4 * MAX_SCAN_BYTES)
    sample = tmp_path / "minified.json"
    sample.write_text("b" * MAX_SCAN_BYTES + "@" + "c" * MAX_SCAN_BYTES + "\n", encoding="utf-8")

    assert content_violations([str(sample)]) == []


def test_renamed_strong_export_is_reported(tmp_path):
    sample = tmp_path / "notes.txt"
    sample.write_text(
        "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
        "2026-01-05 07:00:00,Push Day,30m,Bench Press,1,80,5,0,0,8\n",
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == [
        f"{sample}:1: Strong export row",
        f"{sample}:2: Strong export row",
    ]


def test_strong_export_with_a_byte_order_mark_is_reported(tmp_path):
    sample = tmp_path / "export.txt"
    sample.write_text(
        "\ufeffDate,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps\n",
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == [f"{sample}:1: Strong export row"]


def test_strong_export_without_its_header_is_reported(tmp_path):
    sample = tmp_path / "rows.txt"
    sample.write_text(
        "2026-01-05 07:00:00,Push Day,30m,Bench Press (Barbell),1,80,5,0,0,8\n",
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == [f"{sample}:1: Strong export row"]


@pytest.mark.parametrize(
    "line",
    [
        b'"Date","Workout Name","Duration","Exercise Name","Set Order","Weight","Reps"\n',
        b'"2026-01-05 07:00:00","Push Day","30m","Bench Press (Barbell)","1","80","5"\n',
        b"2026-01-05 07:00:00,Push Day,30m,Pull Up,1,,,0,0,8\n",
    ],
)
def test_strong_export_shapes_are_reported(line):
    assert line_findings("notes.txt", 1, line) == ["notes.txt:1: Strong export row"]


def test_strong_export_header_inside_a_test_literal_is_not_reported():
    line = b'HEADER = "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps\\n"\n'

    assert line_findings("tests/api/conftest.py", 10, line) == []


def test_exempt_path_that_is_a_link_is_still_reported(tmp_path, monkeypatch):
    link = tmp_path / ".env.example"
    link.write_text("placeholder\n", encoding="utf-8")
    monkeypatch.setattr(Path, "is_symlink", lambda self: True)

    assert content_violations([str(link)]) == [f"{link}: symbolic link not inspected"]


def test_long_single_line_is_reported_instead_of_skipped(tmp_path):
    sample = tmp_path / "minified.js"
    sample.write_text(
        "a" * (MAX_SCAN_BYTES + 1) + "\ncontact real.person" + "@" + "corp.example\n",
        encoding="utf-8",
    )

    assert content_violations([str(sample)]) == [
        f"{sample}:1: content too long to scan",
        f"{sample}:2: email address",
    ]


def test_blob_reader_accepts_a_complete_object():
    reader = BlobReader(io.BytesIO(), io.BytesIO(b"abc123 blob 2\nhi\n"))

    stream = reader.request("abc123")

    assert stream is not None
    assert stream.read() == b"hi"
    reader.finish(stream)


def test_blob_reader_rejects_a_truncated_object():
    reader = BlobReader(io.BytesIO(), io.BytesIO(b"abc123 blob 5\n12"))

    stream = reader.request("abc123")

    assert stream is not None
    with pytest.raises(GitUnavailable):
        reader.finish(stream)


class FakeGitProcess:
    def __init__(self, payload, returncode, error):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(payload)
        self.stderr = io.BytesIO(error)
        self.returncode = returncode

    def wait(self):
        return self.returncode


def test_git_blobs_fails_when_git_exits_non_zero(monkeypatch):
    monkeypatch.setattr(
        "tools.check_no_private_data.subprocess.Popen",
        lambda *args, **kwargs: FakeGitProcess(b"", 1, b"fatal: cannot read objects\n"),
    )
    blobs = GitBlobs()

    with pytest.raises(GitUnavailable):
        blobs.close()


def test_release_script_rejects_leading_zeros_in_stable_tags():
    assert version_number("1.2.3") == (1, 2, 3)
    assert version_number("0.0.0") == (0, 0, 0)
    assert version_number("01.2.3") is None
    assert version_number("1.2.03") is None
