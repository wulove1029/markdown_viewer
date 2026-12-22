import sys

from tools import package_policy as pp
from tools.package_policy import filter_webengine_locales


def test_texttospeech_plugins_are_optional_and_not_duplicated(tmp_path):
    folder = tmp_path / "texttospeech"
    folder.mkdir()
    dll = folder / "qtexttospeech_sapi.dll"
    dll.write_bytes(b"plugin")
    (folder / "notes.txt").write_text("skip", encoding="utf-8")
    files = pp.texttospeech_plugin_files(folder)
    assert files == [dll]
    assert pp.texttospeech_plugin_files(tmp_path / "missing") == []
    already = [(
        "PySide6/qt-plugins/texttospeech/qtexttospeech_sapi.dll",
        "collected",
        "BINARY",
    )]
    assert pp.missing_texttospeech_binaries(already, files) == []
    dest = f"{pp.default_texttospeech_dest()}/qtexttospeech_sapi.dll"
    added = pp.missing_texttospeech_binaries([], files)
    assert added == [(dest, str(dll), "BINARY")]
    assert pp.missing_texttospeech_binaries(added, files) == []


def test_speech_plugin_dest_matches_pyinstaller_layout(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert pp.default_texttospeech_dest() == "PySide6/plugins/texttospeech"
    monkeypatch.setattr(sys, "platform", "linux")
    assert pp.default_texttospeech_dest() == "PySide6/Qt/plugins/texttospeech"


def test_locale_filter_keeps_required_locales_and_other_resource_packs():
    entries = [(f"PySide6/translations/qtwebengine_locales/{locale}.pak", "source", "DATA")
               for locale in ("zh-TW", "zh-CN", "en-US", "fr", "ja")]
    other = ("PySide6/resources/qtwebengine_resources.pak", "source", "DATA")
    result = filter_webengine_locales(entries + [other])
    assert result == entries[:3] + [other]
