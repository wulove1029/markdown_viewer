#!/usr/bin/env python3
"""Audit the i18n string registry for completeness.

Exits with code 0 if every registered key carries a non-empty translation for
every supported locale.  Prints violations and exits with code 1 otherwise.

Usage::

    python scripts/check_i18n.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# Allow running from any working directory.
sys.path.insert(0, str(Path(__file__).parent.parent))

# Import without initialising Qt (the module-level registry is a plain dict).
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.i18n import _STRINGS, SUPPORTED_LOCALES, all_keys  # noqa: E402


def main() -> int:
    violations: list[str] = []

    for key in all_keys():
        entry = _STRINGS[key]
        for locale in SUPPORTED_LOCALES:
            value = entry.get(locale, "")
            if not value or not value.strip():
                violations.append(
                    f"  MISSING  {key!r}[{locale!r}]"
                )

    if violations:
        print(f"check_i18n: {len(violations)} violation(s) found:")
        for v in violations:
            print(v)
        return 1

    print(
        f"check_i18n: OK — {len(all_keys())} keys × "
        f"{len(SUPPORTED_LOCALES)} locales, 0 violations."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
