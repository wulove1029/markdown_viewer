"""External lookup URLs: encoding, empty text, and https-only opening."""

from urllib.parse import quote, unquote

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QMenu

from app.editor import EditorView
from app.pdf_view import PdfView
from app.selection_lookup import (
    MAX_QUERY_CHARS,
    append_lookup_actions,
    build_lookup_url,
    is_safe_https_url,
    open_lookup_url,
)


def test_lookup_urls_are_utf8_https_and_capped():
    web = build_lookup_url("web", "測試 hello")
    assert web.startswith("https://www.google.com/search?")
    assert quote("測試 hello", safe="") in web
    assert "http://" not in web

    dictionary = build_lookup_url("dictionary", "字典")
    assert dictionary.startswith("https://dict.revised.moe.edu.tw/search.jsp?word=")
    assert quote("字典", safe="") in dictionary

    wiki = build_lookup_url("wikipedia", "Markdown")
    assert wiki.startswith("https://zh.wikipedia.org/w/index.php?search=Markdown")

    for blank in ("", "   ", "\n\t", "\x00\x1f"):
        assert build_lookup_url("web", blank) is None
        assert build_lookup_url("dictionary", blank) is None

    folded = build_lookup_url("web", "hello\nworld\t!")
    assert "hello%20world%20%21" in folded

    long_url = build_lookup_url("dictionary", "測" * (MAX_QUERY_CHARS + 80))
    query = unquote(long_url.split("word=", 1)[1])
    assert query == "測" * MAX_QUERY_CHARS
    assert build_lookup_url("nope", "hello") is None


def test_non_https_urls_are_rejected_before_the_opener_runs():
    rejected = [
        "http://example.com/search?q=1",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "HTTPS://example.com/",
        "https://user:pass@example.com/a",
        "https://example.com/a\nb",
        "https://example.com/a b",
        "https:///no-host",
        "",
        None,
    ]
    opened = []

    def opener(url):
        opened.append(url)
        return True

    for url in rejected:
        assert is_safe_https_url(url) is False
        assert open_lookup_url(url, opener) is False
    assert opened == []

    assert is_safe_https_url("https://example.com/search?q=1") is True
    assert open_lookup_url("https://example.com/search?q=1", opener) is True
    assert opened == ["https://example.com/search?q=1"]


def test_menu_actions_follow_translate_and_skip_blank_text(qapp):
    menu = QMenu()
    opened = []
    actions = append_lookup_actions(menu, "  \n ")
    assert actions == []
    assert menu.actions() == []

    actions = append_lookup_actions(menu, "字典", opener=opened.append)
    assert [action.text() for action in actions] == ["查字典", "維基百科", "外部搜尋"]
    for action in actions:
        assert str(action.data()).startswith("https://")
        assert is_safe_https_url(action.data())
    actions[0].trigger()
    actions[2].trigger()
    assert opened[0].startswith("https://dict.revised.moe.edu.tw/")
    assert quote("字典", safe="") in opened[0]
    assert opened[1].startswith("https://www.google.com/search?")


def test_editor_menu_places_lookup_next_to_translate(qapp):
    editor = EditorView()
    try:
        editor.setPlainText("hello world")
        idle = QMenu()
        editor._add_selection_actions(idle)
        assert idle.actions() == []

        editor.selectAll()
        menu = QMenu()
        editor._add_selection_actions(menu)
        labels = [action.text() for action in menu.actions() if action.text()]
        assert labels[0] == "翻譯選取內容"
        assert labels[1:] == ["查字典", "維基百科", "外部搜尋"]
    finally:
        editor.close()


def test_pdf_menu_without_selection_has_no_lookup(qapp):
    view = PdfView()
    try:
        menu = view._build_context_menu(QPoint(0, 0))
        labels = [action.text() for action in menu.actions()]
        assert "翻譯選取內容" not in labels
        assert "查字典" not in labels
        assert "維基百科" not in labels
        assert "外部搜尋" not in labels
    finally:
        view.close()
