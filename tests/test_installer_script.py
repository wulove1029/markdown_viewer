"""Static checks on the Inno Setup script."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _installer_text() -> str:
    return (ROOT / "installer.iss").read_text(encoding="utf-8-sig")


def test_setup_file_carries_the_app_version():
    # Without VersionInfoVersion the setup's file properties show 0.0.0.0.
    lines = [line.strip() for line in _installer_text().splitlines()]
    assert "VersionInfoVersion={#MyAppVersion}" in lines


def test_installer_is_bilingual_and_shows_the_eula():
    script = _installer_text()
    assert 'Name: "english"' in script
    assert 'Name: "chinesetraditional"' in script
    assert "ChineseTraditional.isl" in script
    assert "LicenseFile=EULA.txt" in script
    assert "Jerry" not in script
    assert '#define MyAppPublisher "BRAND_COMPANY_NAME"' in script
    assert '#define MyAppURL "' in script
    assert "EULA.txt" in script
    assert "THIRD_PARTY_LICENSES.txt" in script
    assert r'Source: "licenses\LGPL-3.0.txt"; DestDir: "{app}\licenses"' in script
    assert r'Source: "licenses\GPL-3.0.txt"; DestDir: "{app}\licenses"' in script
    assert (ROOT / "licenses" / "LGPL-3.0.txt").is_file()
    assert (ROOT / "licenses" / "GPL-3.0.txt").is_file()
    assert (ROOT / "ChineseTraditional.isl").is_file()
    isl = (ROOT / "ChineseTraditional.isl").read_text(encoding="utf-8-sig")
    assert "LanguageName=" in isl
    assert "LanguageID=$0404" in isl
