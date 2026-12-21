"""Bump or verify the Markdown Viewer release version.

Usage:
    py -3 tools/bump_version.py 1.2.3 [--dry-run] [--date YYYY-MM-DD]
        [--notes-from changelog|keep] [--allow-downgrade] [--require-clean]
    py -3 tools/bump_version.py --check

Exit codes:
    0  success
    1  validation failed (bad version/date, downgrade, empty notes, dirty tree)
    2  usage error
    3  --check found a mismatch
    4  write failed (files rolled back)
"""

from __future__ import annotations

import argparse
import ast
import difflib
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Asia/Taipei has used UTC+8 with no DST since 1979. A fixed offset keeps the
# default release date correct on Windows, where zoneinfo needs the tzdata
# package that this repository does not install.
TAIPEI = timezone(timedelta(hours=8), name="Asia/Taipei")

EXIT_OK = 0
EXIT_VALIDATION = 1
EXIT_USAGE = 2
EXIT_CHECK = 3
EXIT_WRITE = 4

VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
TAG_RE = re.compile(
    r"^v?(?P<core>(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))"
    r"(?:-rc\.(?P<rc>0|[1-9]\d*))?$"
)
HEADING_RE = re.compile(
    r"^## \[((?:Unreleased)|(?:(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)))\]"
    r"(?: - (\d{4}-\d{2}-\d{2}))?\s*$"
)
VERSION_PY_RE = re.compile(r'^VERSION = "([^"]+)"\s*$', re.MULTILINE)
INSTALLER_RE = re.compile(r'^#define MyAppVersion "([^"]+)"\s*$', re.MULTILINE)
RELEASE_NOTES_RE = re.compile(
    r"^RELEASE_NOTES = \[.*?^\]\s*$",
    re.MULTILINE | re.DOTALL,
)
TODO_RE = re.compile(r"\bTODO\b", re.IGNORECASE)

UNRELEASED_TEMPLATE = """## [Unreleased]

"""

RELEASE_TEMPLATE = """### Added
- TODO: describe this release

"""


class BumpError(Exception):
    def __init__(self, message: str, code: int = EXIT_VALIDATION) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PlannedFile:
    path: Path
    original: str
    updated: str


def taipei_today() -> date:
    return datetime.now(TAIPEI).date()


def parse_semver(value: str) -> tuple[int, int, int]:
    match = VERSION_RE.fullmatch(value.strip())
    if not match:
        raise BumpError(f"Version must use semantic format X.Y.Z, got {value!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def parse_date(value: str) -> date:
    match = DATE_RE.fullmatch(value.strip())
    if not match:
        raise BumpError(f"Date must use YYYY-MM-DD, got {value!r}")
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError as exc:
        raise BumpError(f"Invalid calendar date: {value}") from exc


def parse_release_tag(tag: str) -> tuple[str, str | None]:
    match = TAG_RE.fullmatch(tag.strip())
    if not match:
        raise BumpError(f"Release tag must be vX.Y.Z or vX.Y.Z-rc.N, got {tag!r}")
    rc = match.group("rc")
    return match.group("core"), (f"rc.{rc}" if rc is not None else None)


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def current_version(root: Path) -> str:
    text = read_text(root / "app" / "version.py")
    match = VERSION_PY_RE.search(text)
    if not match:
        raise BumpError("No VERSION field matched in app/version.py")
    return match.group(1)


def installer_version(root: Path) -> str:
    text = read_text(root / "installer.iss")
    match = INSTALLER_RE.search(text)
    if not match:
        raise BumpError("No MyAppVersion field matched in installer.iss")
    return match.group(1)


def release_notes_from_version_py(text: str) -> list[str]:
    match = RELEASE_NOTES_RE.search(text)
    if not match:
        raise BumpError("No RELEASE_NOTES list matched in app/version.py")
    notes: list[str] = []
    for raw in match.group(0).splitlines()[1:-1]:
        line = raw.strip().rstrip(",")
        if not line:
            continue
        try:
            value = ast.literal_eval(line)
        except (SyntaxError, ValueError) as exc:
            raise BumpError(f"Unreadable RELEASE_NOTES entry: {raw}") from exc
        if not isinstance(value, str):
            raise BumpError(f"Unreadable RELEASE_NOTES entry: {raw}")
        notes.append(value)
    return notes


def changelog_sections(text: str) -> list[tuple[str, str | None, int, int]]:
    """Return (name, date, start, end) for each ## heading, in file order."""
    lines = text.splitlines(keepends=True)
    headings: list[tuple[str, str | None, int]] = []
    offset = 0
    for line in lines:
        match = HEADING_RE.match(line.rstrip("\r\n"))
        if match:
            headings.append((match.group(1), match.group(2), offset))
        offset += len(line)
    sections: list[tuple[str, str | None, int, int]] = []
    for index, (name, heading_date, start) in enumerate(headings):
        end = headings[index + 1][2] if index + 1 < len(headings) else len(text)
        sections.append((name, heading_date, start, end))
    return sections


def latest_released_heading(text: str) -> tuple[str, str | None, str]:
    for name, heading_date, start, end in changelog_sections(text):
        if name != "Unreleased":
            return name, heading_date, text[start:end]
    raise BumpError("CHANGELOG.md has no released version heading")


def extract_notes_from_section(section: str) -> list[str]:
    notes: list[str] = []
    for line in section.splitlines()[1:]:
        stripped = line.strip()
        if stripped.startswith("- "):
            notes.append(stripped[2:].strip())
    if notes:
        return notes
    for line in section.splitlines()[1:]:
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            notes.append(stripped)
    return notes


def format_release_notes_block(notes: list[str]) -> str:
    if not notes or any(not note.strip() for note in notes):
        raise BumpError("RELEASE_NOTES must contain non-empty strings")
    lines = ["RELEASE_NOTES = ["]
    for note in notes:
        escaped = note.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'    "{escaped}",')
    lines.append("]")
    return "\n".join(lines) + "\n"


def promote_changelog(text: str, version: str, stamp: str) -> str:
    sections = changelog_sections(text)
    unreleased = next((item for item in sections if item[0] == "Unreleased"), None)
    heading = f"## [{version}] - {stamp}\n"
    if unreleased is None:
        insertion = UNRELEASED_TEMPLATE + heading + "\n" + RELEASE_TEMPLATE
        # Keep the title line, then insert before the first version heading.
        first = next((item for item in sections if item[0] != "Unreleased"), None)
        if first is None:
            body = text.rstrip() + "\n\n" + insertion
            return body if body.endswith("\n") else body + "\n"
        return text[: first[2]] + insertion + text[first[2] :]

    _name, _date, start, end = unreleased
    body = text[start:end]
    body_lines = body.splitlines(keepends=True)
    content = "".join(body_lines[1:]).lstrip("\n")
    promoted = heading + ("\n" + content if content else "\n")
    if not promoted.endswith("\n"):
        promoted += "\n"
    if not promoted.endswith("\n\n"):
        promoted += "\n"
    return text[:start] + UNRELEASED_TEMPLATE + promoted + text[end:]


def replace_once(pattern: re.Pattern[str], repl: str, text: str, label: str) -> str:
    updated, count = pattern.subn(repl, text, count=1)
    if count != 1:
        raise BumpError(f"No {label} matched")
    return updated


def git_is_clean(root: Path) -> bool:
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise BumpError(f"Unable to inspect git status: {exc}") from exc
    if result.returncode != 0:
        raise BumpError(result.stderr.strip() or "git status failed")
    return result.stdout.strip() == ""


def ci_release_tag() -> str | None:
    for key in ("RELEASE_TAG", "GITHUB_REF_NAME"):
        value = os.environ.get(key, "").strip()
        if value:
            if key == "GITHUB_REF_NAME" and os.environ.get("GITHUB_REF_TYPE") not in {
                None,
                "",
                "tag",
            }:
                continue
            if value.startswith("v") or TAG_RE.fullmatch(value):
                return value
    ref = os.environ.get("GITHUB_REF", "").strip()
    if ref.startswith("refs/tags/"):
        return ref.removeprefix("refs/tags/")
    return None


def unified_diff(plan: PlannedFile) -> str:
    return "".join(
        difflib.unified_diff(
            plan.original.splitlines(keepends=True),
            plan.updated.splitlines(keepends=True),
            fromfile=f"a/{plan.path.name}",
            tofile=f"b/{plan.path.name}",
        )
    )


def plan_bump(
    root: Path,
    version: str,
    *,
    stamp: str,
    notes_from: str,
    allow_downgrade: bool,
) -> list[PlannedFile]:
    parse_semver(version)
    current = current_version(root)
    current_tuple = parse_semver(current)
    new_tuple = parse_semver(version)
    if new_tuple <= current_tuple and not allow_downgrade:
        raise BumpError(
            f"Version {version} is not a strict increase over {current}; "
            "pass --allow-downgrade to override"
        )

    version_py = root / "app" / "version.py"
    installer = root / "installer.iss"
    changelog = root / "CHANGELOG.md"
    version_text = read_text(version_py)
    installer_text = read_text(installer)
    changelog_text = read_text(changelog)

    new_version_text = replace_once(
        re.compile(r'VERSION = "[^"]+"'),
        f'VERSION = "{version}"',
        version_text,
        "VERSION field",
    )
    new_installer = replace_once(
        re.compile(r'#define MyAppVersion "[^"]+"'),
        f'#define MyAppVersion "{version}"',
        installer_text,
        "MyAppVersion field",
    )
    new_changelog = promote_changelog(changelog_text, version, stamp)

    if notes_from == "changelog":
        _name, _date, section = latest_released_heading(new_changelog)
        notes = extract_notes_from_section(section)
        if not notes:
            raise BumpError(
                "CHANGELOG.md has no notes for the new version; "
                "fill ## [Unreleased] or pass --notes-from keep"
            )
        new_version_text = RELEASE_NOTES_RE.sub(
            format_release_notes_block(notes),
            new_version_text,
            count=1,
        )

    return [
        PlannedFile(version_py, version_text, new_version_text),
        PlannedFile(installer, installer_text, new_installer),
        PlannedFile(changelog, changelog_text, new_changelog),
    ]


def atomic_write_all(plans: list[PlannedFile]) -> None:
    pending = [plan for plan in plans if plan.original != plan.updated]
    temps: list[tuple[Path, Path, str]] = []
    replaced: list[tuple[Path, str]] = []
    try:
        for plan in pending:
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{plan.path.name}.",
                suffix=".tmp",
                dir=str(plan.path.parent),
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(plan.updated.encode("utf-8"))
                    handle.flush()
                    os.fsync(handle.fileno())
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
            temps.append((tmp_path, plan.path, plan.original))
        for tmp_path, target, original in temps:
            os.replace(tmp_path, target)
            replaced.append((target, original))
        temps.clear()
    except Exception as exc:
        for target, original in reversed(replaced):
            target.write_bytes(original.encode("utf-8"))
        for tmp_path, _target, _original in temps:
            tmp_path.unlink(missing_ok=True)
        raise BumpError(f"Atomic write failed and was rolled back: {exc}", EXIT_WRITE) from exc


def check_release(root: Path) -> list[str]:
    errors: list[str] = []
    try:
        version = current_version(root)
        parse_semver(version)
    except BumpError as exc:
        return [str(exc)]

    try:
        installer = installer_version(root)
    except BumpError as exc:
        errors.append(str(exc))
        installer = ""
    if installer and installer != version:
        errors.append(
            f"installer.iss MyAppVersion {installer!r} does not match VERSION {version!r}"
        )

    changelog_path = root / "CHANGELOG.md"
    try:
        changelog = read_text(changelog_path)
        heading, _heading_date, section = latest_released_heading(changelog)
    except (OSError, BumpError) as exc:
        errors.append(str(exc))
        heading, section = "", ""
    if heading and heading != version:
        errors.append(
            f"CHANGELOG.md latest heading {heading!r} does not match VERSION {version!r}"
        )
    if section and TODO_RE.search(section):
        errors.append("CHANGELOG.md current version section still contains TODO placeholders")

    try:
        notes = release_notes_from_version_py(read_text(root / "app" / "version.py"))
    except BumpError as exc:
        errors.append(str(exc))
        notes = []
    if not notes or any(not note.strip() for note in notes):
        errors.append("RELEASE_NOTES in app/version.py is empty")

    tag = ci_release_tag()
    if tag:
        try:
            core, _pre = parse_release_tag(tag)
        except BumpError as exc:
            errors.append(str(exc))
        else:
            if core != version:
                errors.append(
                    f"Release tag {tag!r} does not match VERSION {version!r}"
                )
    return errors


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Bump or verify the Markdown Viewer release version."
    )
    parser.add_argument("version", nargs="?", help="Target version X.Y.Z")
    parser.add_argument("--check", action="store_true", help="Verify version files match")
    parser.add_argument("--dry-run", action="store_true", help="Print diffs without writing")
    parser.add_argument("--date", dest="stamp", help="Release date YYYY-MM-DD")
    parser.add_argument(
        "--notes-from",
        choices=("changelog", "keep"),
        default="changelog",
        help="Source for RELEASE_NOTES (default: changelog)",
    )
    parser.add_argument(
        "--allow-downgrade",
        action="store_true",
        help="Allow a version that is not a strict increase",
    )
    parser.add_argument(
        "--require-clean",
        action="store_true",
        help="Refuse to write when the git working tree is dirty",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help=argparse.SUPPRESS,
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()

    try:
        if args.check:
            if args.version or args.dry_run or args.stamp or args.allow_downgrade:
                raise BumpError("--check cannot be combined with bump options", EXIT_USAGE)
            errors = check_release(root)
            if errors:
                for error in errors:
                    print(error, file=sys.stderr)
                return EXIT_CHECK
            print(f"Version check passed for {current_version(root)}")
            return EXIT_OK

        if not args.version:
            parser.print_usage(sys.stderr)
            return EXIT_USAGE

        version = args.version.strip().lstrip("vV")
        parse_semver(version)
        stamp = parse_date(args.stamp).isoformat() if args.stamp else taipei_today().isoformat()
        if args.require_clean and not git_is_clean(root):
            raise BumpError("Working tree is dirty; commit or stash before bumping")

        plans = plan_bump(
            root,
            version,
            stamp=stamp,
            notes_from=args.notes_from,
            allow_downgrade=args.allow_downgrade,
        )
        if args.dry_run:
            for plan in plans:
                diff = unified_diff(plan)
                if diff:
                    sys.stdout.write(diff)
                    if not diff.endswith("\n"):
                        sys.stdout.write("\n")
            print(f"Dry run: version would become {version}")
            return EXIT_OK

        atomic_write_all(plans)
        print(f"Updated version to {version}")
        return EXIT_OK
    except BumpError as exc:
        print(str(exc), file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
