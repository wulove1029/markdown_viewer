"""Unit tests for tools/bump_version.py."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools import bump_version as bv

VERSION_PY = '''\
APP_NAME = "Markdown Viewer"
VERSION = "1.40.0"

# Shown in the About dialog; update alongside CHANGELOG.md on each release.
RELEASE_NOTES = [
    "Old note one.",
    "Old note two.",
]
'''

INSTALLER = '''\
#define MyAppName "Markdown Viewer"
#define MyAppVersion "1.40.0"
#define MyAppPublisher "Jerry"
'''

CHANGELOG_UNRELEASED = """\
# Changelog

## [Unreleased]

### Added
- First unreleased note.
- Second unreleased note.

## [1.40.0] - 2026-11-12

### Changed
- Previous release.
"""

CHANGELOG_NO_UNRELEASED = """\
# Changelog

## [1.40.0] - 2026-11-12

### Changed
- Previous release.
"""


def write_repo(root: Path, changelog: str = CHANGELOG_UNRELEASED) -> None:
    (root / "app").mkdir()
    (root / "tools").mkdir()
    (root / "app" / "version.py").write_text(VERSION_PY, encoding="utf-8")
    (root / "installer.iss").write_text(INSTALLER, encoding="utf-8")
    (root / "CHANGELOG.md").write_text(changelog, encoding="utf-8")


def run_cli(
    root: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    for key in ("RELEASE_TAG", "GITHUB_REF_NAME", "GITHUB_REF", "GITHUB_REF_TYPE"):
        merged.pop(key, None)
    if env:
        merged.update(env)
    script = str(Path(bv.__file__).resolve())
    return subprocess.run(
        [sys.executable, "-X", "utf8", script, "--root", str(root), *args],
        capture_output=True,
        text=True,
        timeout=20,
        env=merged,
    )


def test_parse_semver_accepts_xyz():
    assert bv.parse_semver("1.41.0") == (1, 41, 0)
    assert bv.parse_semver("0.0.1") == (0, 0, 1)


@pytest.mark.parametrize("value", ["1.41", "v1.41.0", "1.41.0-rc.1", "01.2.3", "1.02.3", ""])
def test_parse_semver_rejects_invalid(value):
    with pytest.raises(bv.BumpError):
        bv.parse_semver(value)


def test_parse_date_rejects_invalid_calendar_day():
    with pytest.raises(bv.BumpError, match="Invalid calendar date"):
        bv.parse_date("2026-02-30")


def test_parse_release_tag_stable_and_rc():
    assert bv.parse_release_tag("v1.41.0") == ("1.41.0", None)
    assert bv.parse_release_tag("v1.41.0-rc.2") == ("1.41.0", "rc.2")


def test_bump_promotes_unreleased_and_syncs_notes(tmp_path):
    write_repo(tmp_path)
    code = bv.main(
        ["--root", str(tmp_path), "1.41.0", "--date", "2026-12-21", "--notes-from", "changelog"]
    )
    assert code == bv.EXIT_OK
    version_text = (tmp_path / "app" / "version.py").read_text(encoding="utf-8")
    assert 'VERSION = "1.41.0"' in version_text
    assert "First unreleased note." in version_text
    assert "Old note one." not in version_text
    installer = (tmp_path / "installer.iss").read_text(encoding="utf-8")
    assert '#define MyAppVersion "1.41.0"' in installer
    changelog = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert changelog.startswith("# Changelog\n\n## [Unreleased]\n")
    assert "## [1.41.0] - 2026-12-21" in changelog
    assert "First unreleased note." in changelog.split("## [1.40.0]")[0]
    assert "## [1.40.0] - 2026-11-12" in changelog


def test_bump_inserts_template_when_unreleased_absent(tmp_path):
    write_repo(tmp_path, CHANGELOG_NO_UNRELEASED)
    code = bv.main(
        [
            "--root",
            str(tmp_path),
            "1.41.0",
            "--date",
            "2026-12-21",
            "--notes-from",
            "keep",
        ]
    )
    assert code == bv.EXIT_OK
    changelog = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]" in changelog
    assert "## [1.41.0] - 2026-12-21" in changelog
    assert "TODO: describe this release" in changelog
    version_text = (tmp_path / "app" / "version.py").read_text(encoding="utf-8")
    assert "Old note one." in version_text


def test_notes_from_keep_leaves_release_notes(tmp_path):
    write_repo(tmp_path)
    code = bv.main(
        ["--root", str(tmp_path), "1.41.0", "--date", "2026-12-21", "--notes-from", "keep"]
    )
    assert code == bv.EXIT_OK
    version_text = (tmp_path / "app" / "version.py").read_text(encoding="utf-8")
    assert "Old note one." in version_text
    assert "First unreleased note." not in version_text


def test_dry_run_prints_diff_and_leaves_files(tmp_path, capsys):
    write_repo(tmp_path)
    before = {
        path: path.read_text(encoding="utf-8")
        for path in (
            tmp_path / "app" / "version.py",
            tmp_path / "installer.iss",
            tmp_path / "CHANGELOG.md",
        )
    }
    code = bv.main(["--root", str(tmp_path), "1.41.0", "--date", "2026-12-21", "--dry-run"])
    captured = capsys.readouterr()
    assert code == bv.EXIT_OK
    assert "--- a/version.py" in captured.out
    assert '+VERSION = "1.41.0"' in captured.out
    for path, text in before.items():
        assert path.read_text(encoding="utf-8") == text


def test_rejects_non_increasing_version_without_flag(tmp_path):
    write_repo(tmp_path)
    code = bv.main(["--root", str(tmp_path), "1.40.0", "--date", "2026-12-21"])
    assert code == bv.EXIT_VALIDATION
    code = bv.main(["--root", str(tmp_path), "1.39.9", "--date", "2026-12-21"])
    assert code == bv.EXIT_VALIDATION
    assert 'VERSION = "1.40.0"' in (tmp_path / "app" / "version.py").read_text(encoding="utf-8")


def test_allow_downgrade_writes_older_version(tmp_path):
    write_repo(tmp_path)
    code = bv.main(
        [
            "--root",
            str(tmp_path),
            "1.39.0",
            "--date",
            "2026-12-21",
            "--allow-downgrade",
            "--notes-from",
            "keep",
        ]
    )
    assert code == bv.EXIT_OK
    assert 'VERSION = "1.39.0"' in (tmp_path / "app" / "version.py").read_text(encoding="utf-8")


def test_require_clean_refuses_dirty_tree(tmp_path):
    write_repo(tmp_path)
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=dev@example.com", "-c", "user.name=Dev", "commit", "-m", "init"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    (tmp_path / "dirty.txt").write_text("x", encoding="utf-8")
    code = bv.main(
        ["--root", str(tmp_path), "1.41.0", "--date", "2026-12-21", "--require-clean"]
    )
    assert code == bv.EXIT_VALIDATION
    assert 'VERSION = "1.40.0"' in (tmp_path / "app" / "version.py").read_text(encoding="utf-8")


def test_check_passes_when_files_agree(tmp_path):
    write_repo(tmp_path)
    changelog = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    stripped = changelog.replace(
        "## [Unreleased]\n\n### Added\n- First unreleased note.\n"
        "- Second unreleased note.\n\n",
        "",
    )
    (tmp_path / "CHANGELOG.md").write_text(stripped, encoding="utf-8")
    code = bv.main(["--root", str(tmp_path), "--check"])
    assert code == bv.EXIT_OK


def test_check_fails_on_installer_mismatch(tmp_path, capsys):
    write_repo(tmp_path)
    (tmp_path / "installer.iss").write_text(
        INSTALLER.replace("1.40.0", "1.39.0"), encoding="utf-8"
    )
    code = bv.main(["--root", str(tmp_path), "--check"])
    captured = capsys.readouterr()
    assert code == bv.EXIT_CHECK
    assert "MyAppVersion" in captured.err


def test_check_fails_on_todo_placeholder(tmp_path, capsys):
    write_repo(tmp_path, CHANGELOG_NO_UNRELEASED.replace("Previous release.", "TODO later"))
    code = bv.main(["--root", str(tmp_path), "--check"])
    captured = capsys.readouterr()
    assert code == bv.EXIT_CHECK
    assert "TODO" in captured.err


def test_check_fails_on_empty_release_notes(tmp_path, capsys):
    write_repo(tmp_path, CHANGELOG_NO_UNRELEASED)
    (tmp_path / "app" / "version.py").write_text(
        VERSION_PY.replace('    "Old note one.",\n    "Old note two.",\n', ""),
        encoding="utf-8",
    )
    code = bv.main(["--root", str(tmp_path), "--check"])
    captured = capsys.readouterr()
    assert code == bv.EXIT_CHECK
    assert "RELEASE_NOTES" in captured.err


def test_check_compares_ci_tag(tmp_path, monkeypatch, capsys):
    write_repo(tmp_path, CHANGELOG_NO_UNRELEASED)
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_REF_NAME", "v1.40.0")
    assert bv.main(["--root", str(tmp_path), "--check"]) == bv.EXIT_OK

    monkeypatch.setenv("GITHUB_REF_NAME", "v1.40.0-rc.1")
    assert bv.main(["--root", str(tmp_path), "--check"]) == bv.EXIT_OK

    monkeypatch.setenv("GITHUB_REF_NAME", "v1.41.0")
    code = bv.main(["--root", str(tmp_path), "--check"])
    captured = capsys.readouterr()
    assert code == bv.EXIT_CHECK
    assert "Release tag" in captured.err


def test_cli_usage_error_without_arguments(tmp_path):
    write_repo(tmp_path)
    result = run_cli(tmp_path)
    assert result.returncode == bv.EXIT_USAGE


def test_cli_rejects_invalid_version(tmp_path):
    write_repo(tmp_path)
    result = run_cli(tmp_path, "1.41")
    assert result.returncode == bv.EXIT_VALIDATION
    assert "X.Y.Z" in result.stderr


def test_atomic_write_rolls_back_on_replace_failure(tmp_path, monkeypatch):
    write_repo(tmp_path)
    original = (tmp_path / "app" / "version.py").read_text(encoding="utf-8")
    calls = {"n": 0}
    real_replace = os.replace

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("simulated replace failure")
        return real_replace(src, dst)

    monkeypatch.setattr(bv.os, "replace", flaky)
    code = bv.main(["--root", str(tmp_path), "1.41.0", "--date", "2026-12-21"])
    assert code == bv.EXIT_WRITE
    assert (tmp_path / "app" / "version.py").read_text(encoding="utf-8") == original
    leftovers = list(tmp_path.rglob("*.tmp"))
    assert leftovers == []


def test_default_date_uses_taipei_today(tmp_path, monkeypatch):
    write_repo(tmp_path)
    monkeypatch.setattr(bv, "taipei_today", lambda: bv.date(2026, 12, 21))
    code = bv.main(["--root", str(tmp_path), "1.41.0", "--notes-from", "keep"])
    assert code == bv.EXIT_OK
    changelog = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [1.41.0] - 2026-12-21" in changelog


def test_taipei_today_does_not_need_tzdata():
    today = bv.taipei_today()
    utc_plus_eight = bv.datetime.now(bv.TAIPEI).date()
    assert today == utc_plus_eight
    assert bv.TAIPEI.utcoffset(None) == bv.timedelta(hours=8)
