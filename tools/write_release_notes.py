"""Write only the current version's release notes for GitHub publishing."""

from __future__ import annotations

import argparse
import re
import runpy
from pathlib import Path

TAG_CORE_RE = re.compile(
    r"^v?(?P<core>\d+\.\d+\.\d+)(?:-rc\.\d+)?$"
)


def core_version(tag: str) -> str:
    match = TAG_CORE_RE.fullmatch(tag.strip())
    if not match:
        raise ValueError(f"Unsupported release tag: {tag}")
    return match.group("core")


def render_release_notes(version: str, notes: list[str]) -> str:
    if not notes or any(not isinstance(note, str) or not note.strip() for note in notes):
        raise ValueError("Release notes must contain non-empty strings")
    return f"## Markdown Viewer {version}\n\n" + "\n".join(f"- {note}" for note in notes) + "\n"


def render_sha256_section(checksums_text: str) -> str:
    lines = [line.rstrip("\r") for line in checksums_text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("SHA256SUMS.txt is empty")
    body = "\n".join(f"- `{line}`" for line in lines)
    return f"\n### SHA-256\n\n{body}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--checksums", type=Path)
    args = parser.parse_args()
    metadata = runpy.run_path(str(Path(__file__).resolve().parents[1] / "app/version.py"))
    try:
        requested = core_version(args.version)
    except ValueError as exc:
        parser.error(str(exc))
    if requested != metadata["VERSION"]:
        parser.error("Requested version does not match app/version.py")
    text = render_release_notes(metadata["VERSION"], metadata["RELEASE_NOTES"])
    if args.checksums is not None:
        text += render_sha256_section(args.checksums.read_text(encoding="utf-8"))
    args.output.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
