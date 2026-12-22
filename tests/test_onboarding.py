"""First-launch welcome sample selection, gating, and bundled copy."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from app.i18n import set_language
from app.onboarding import (
    WELCOME_SHOWN_KEY,
    find_welcome_asset,
    maybe_open_welcome,
    should_show_welcome,
    welcome_filename,
)

_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "onboarding.ini"), QSettings.Format.IniFormat)


class _TabBar:
    def __init__(self, count: int = 0):
        self._count = count

    def count(self) -> int:
        return self._count


class _Window:
    def __init__(self, tabs: int = 0):
        self.tab_bar = _TabBar(tabs)
        self.opened: list[str] = []

    def open_path(self, path: str) -> None:
        self.opened.append(path)
        self.tab_bar._count += 1


def test_welcome_files_exist_and_showcase_core_features():
    english = (_ROOT / "assets" / "welcome_en.md").read_text(encoding="utf-8")
    chinese = (_ROOT / "assets" / "welcome_zh_tw.md").read_text(encoding="utf-8")
    for text in (english, chinese):
        assert "```mermaid" in text
        assert "flowchart" in text
        assert "|" in text and "---" in text
        assert "[^" in text
        assert "```python" in text
        assert "Ctrl+Shift+O" in text
    assert "reading focus" in english.lower() or "Reading focus" in english
    assert "閱讀聚焦" in chinese
    assert find_welcome_asset("en") is not None
    assert find_welcome_asset("zh-TW") is not None


def test_language_selects_matching_welcome_file():
    assert welcome_filename("zh-TW") == "welcome_zh_tw.md"
    assert welcome_filename("en") == "welcome_en.md"
    set_language("zh-TW")
    assert welcome_filename() == "welcome_zh_tw.md"
    set_language("en")
    assert welcome_filename() == "welcome_en.md"
    set_language("zh-TW")


def test_fresh_install_opens_welcome_and_sets_flag(qapp, settings, tmp_path):
    set_language("en")
    window = _Window()
    opened = maybe_open_welcome(
        window,
        settings=settings,
        dest_dir=tmp_path / "copy",
        skip_test_env=False,
        language="en",
    )
    assert opened is not None
    assert opened.name == "welcome_en.md"
    assert opened.is_file()
    assert window.opened == [str(opened)]
    assert settings.value(WELCOME_SHOWN_KEY) in {True, "true", "1"}
    source = _ROOT / "assets" / "welcome_en.md"
    assert opened.resolve() != source.resolve()
    set_language("zh-TW")


def test_fresh_install_opens_traditional_chinese_welcome(qapp, settings, tmp_path):
    window = _Window()
    opened = maybe_open_welcome(
        window,
        settings=settings,
        dest_dir=tmp_path / "copy-zh",
        skip_test_env=False,
        language="zh-TW",
    )
    assert opened is not None
    assert opened.name == "welcome_zh_tw.md"


def test_second_launch_does_not_reopen_welcome(qapp, settings, tmp_path):
    window = _Window()
    first = maybe_open_welcome(
        window,
        settings=settings,
        dest_dir=tmp_path / "copy",
        skip_test_env=False,
        language="en",
    )
    assert first is not None
    again = maybe_open_welcome(
        _Window(),
        settings=settings,
        dest_dir=tmp_path / "copy2",
        skip_test_env=False,
        language="en",
    )
    assert again is None


def test_cli_path_or_restored_tabs_skip_welcome(qapp, settings, tmp_path):
    assert (
        should_show_welcome(
            _Window(),
            cli_path="notes.md",
            settings=settings,
            skip_test_env=False,
        )
        is False
    )
    assert (
        should_show_welcome(
            _Window(tabs=1),
            settings=settings,
            skip_test_env=False,
        )
        is False
    )
    skipped = maybe_open_welcome(
        _Window(tabs=2),
        settings=settings,
        dest_dir=tmp_path / "copy",
        skip_test_env=False,
    )
    assert skipped is None
    assert settings.value(WELCOME_SHOWN_KEY) in {None, False, "false"}


def test_pytest_environment_suppresses_welcome_by_default(settings):
    assert os.environ.get("PYTEST_CURRENT_TEST")
    assert should_show_welcome(_Window(), settings=settings, skip_test_env=True) is False
