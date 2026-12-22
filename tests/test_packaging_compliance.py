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
        "LGPL-3.0 Section 4(d)",
        "does not apply to modification, replacement, relinking",
        "reverse engineering necessary for debugging such modifications",
        "不適用於依 LGPL-3.0 等第三方開源授權所允許之修改、替換、重新連結，"
        "以及為除錯該等修改所必要之反向工程",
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
        "pypdfium2",
        "pypdfium2_raw",
        "pypdf 7.4.2",
        "cryptography",
        "cffi",
        "pycparser",
        "Pillow",
        "PDFium",
        "BSD-3-Clause",
        "Apache-2.0",
        "MIT-0",
        "MIT-CMU",
        "markdown-it-py",
        "Pygments",
        "python-docx",
        "python-pptx",
        "highlight.js",
        "github-markdown-css",
        "licenses/LGPL-3.0.txt",
        "licenses/GPL-3.0.txt",
    )
    for token in required:
        assert token in text, token
    lowered = text.lower()
    for banned in ("pymupdf", "agpl", "artifex", "fitz"):
        assert banned not in lowered, banned


def test_official_gnu_license_texts_are_bundled():
    lgpl = (ROOT / "licenses" / "LGPL-3.0.txt").read_text(encoding="utf-8")
    gpl = (ROOT / "licenses" / "GPL-3.0.txt").read_text(encoding="utf-8")
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in lgpl
    assert "Version 3, 29 June 2007" in lgpl
    assert "Combined Works" in lgpl
    assert "GNU GENERAL PUBLIC LICENSE" in gpl
    assert "Version 3, 29 June 2007" in gpl
    assert "END OF TERMS AND CONDITIONS" in gpl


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
    assert "licenses/LGPL-3.0.txt" in spec
    assert "licenses/GPL-3.0.txt" in spec
    assert "onefile" not in spec.lower()
