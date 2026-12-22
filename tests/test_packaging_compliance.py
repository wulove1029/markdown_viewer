"""Licensing notices and PyInstaller onedir / LGPL packaging checks."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8-sig")


def test_eula_is_bilingual_template_with_placeholders():
    path = ROOT / "EULA.txt"
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "Inno Setup LicenseFile needs UTF-8 BOM"
    text = raw.decode("utf-8-sig")
    for token in (
        "[BRAND_COMPANY_NAME]",
        "[PRODUCT_NAME]",
        "[SUPPORT_CONTACT]",
        "END-USER LICENSE AGREEMENT",
        "使用者授權合約",
        "LGPL-3.0",
        "THIRD_PARTY_LICENSES.txt",
    ):
        assert token in text


def test_third_party_notices_cover_runtime_components():
    text = _read("THIRD_PARTY_LICENSES.txt")
    required = (
        "PySide6",
        "LGPL-3.0",
        "Dynamic linking",
        "relink",
        "Vditor",
        "MIT",
        "Mermaid",
        "11.15.0",
        "KaTeX",
        "0.16.11",
        "SIL",
        "OFL",
        "PyMuPDF",
        "AGPL-3.0",
        "markdown-it-py",
        "Pygments",
        "python-docx",
        "python-pptx",
        "highlight.js",
        "github-markdown-css",
    )
    for token in required:
        assert token in text, token


def test_frontend_license_files_match_bundled_assets():
    mermaid = _read("assets/mermaid.LICENSE")
    assert "Mermaid 11.15.0" in mermaid
    assert "MIT License" in mermaid
    assert "Knut Sveidqvist" in mermaid
    assert "DOMPurify" in mermaid

    katex = _read("assets/katex/LICENSE")
    assert "KaTeX 0.16.11" in katex
    assert "MIT License" in katex
    assert "Khan Academy" in katex
    assert "SIL OPEN FONT LICENSE Version 1.1" in katex
    assert "KaTeX fonts" in katex
    assert (ROOT / "assets" / "katex" / "katex.min.js").is_file()
    assert (ROOT / "assets" / "katex" / "fonts").is_dir()
    assert (ROOT / "assets" / "mermaid.min.js").is_file()
    assert (ROOT / "assets" / "vditor" / "LICENSE").is_file()


def test_pyinstaller_spec_keeps_onedir_lgpl_layout_and_notices():
    spec = (ROOT / "markdown_viewer.spec").read_text(encoding="utf-8")
    assert "COLLECT(" in spec
    assert "exclude_binaries=True" in spec
    assert spec.count("upx=False") >= 2
    assert "EULA.txt" in spec
    assert "THIRD_PARTY_LICENSES.txt" in spec
    assert "onefile" not in spec.lower()
