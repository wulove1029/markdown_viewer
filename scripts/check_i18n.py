"""Verify zh-TW / en catalog key, placeholder, and emptiness parity."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _ensure_import_path() -> None:
    root = str(ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def collect_issues() -> list[str]:
    """Return human-readable catalog problems; an empty list means OK."""
    _ensure_import_path()
    from app.i18n import catalogs, placeholder_names

    tables = catalogs()
    issues: list[str] = []
    zh = tables.get("zh-TW", {})
    en = tables.get("en", {})
    zh_keys = set(zh)
    en_keys = set(en)
    missing_in_en = sorted(zh_keys - en_keys)
    extra_in_en = sorted(en_keys - zh_keys)
    if missing_in_en:
        issues.append("en missing keys: " + ", ".join(missing_in_en))
    if extra_in_en:
        issues.append("en extra keys: " + ", ".join(extra_in_en))
    for key in sorted(zh_keys | en_keys):
        zh_value = zh.get(key, "")
        en_value = en.get(key, "")
        if key in zh and not str(zh_value).strip():
            issues.append(f"empty zh-TW value: {key}")
        if key in en and not str(en_value).strip():
            issues.append(f"empty en value: {key}")
        if key in zh and key in en:
            zh_placeholders = placeholder_names(str(zh_value))
            en_placeholders = placeholder_names(str(en_value))
            if zh_placeholders != en_placeholders:
                issues.append(
                    f"placeholder mismatch for {key}: "
                    f"zh-TW={sorted(zh_placeholders)} en={sorted(en_placeholders)}"
                )
    return issues


def main() -> int:
    issues = collect_issues()
    if issues:
        print("i18n catalog check failed:")
        for issue in issues:
            print(f"  - {issue}")
        return 1
    print("i18n catalogs OK: zh-TW and en have matching keys and placeholders.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
