"""Extracted zoom flow keeps window hooks, clamps bounds, and leaves the editor buffer."""

import pytest

from app import session_state, zoom_flow
from app import window as window_mod
from tests import test_editor_data_safety as safety
from tests.test_editor_data_safety import _enter_markdown_editor

_isolated_editor_dependencies = safety._isolated_editor_dependencies
make_data_safety_window = safety.make_data_safety_window


def _snapshot_editor(window):
    document = window._editor.document()
    return {
        "document": document,
        "text": document.toPlainText(),
        "modified": document.isModified(),
        "undo": document.availableUndoSteps(),
        "redo": document.availableRedoSteps(),
        "undo_available": document.isUndoAvailable(),
    }


def _assert_editor_unchanged(window, before):
    document = window._editor.document()
    assert document is before["document"]
    assert document.toPlainText() == before["text"]
    assert document.isModified() is before["modified"]
    assert document.availableUndoSteps() == before["undo"]
    assert document.availableRedoSteps() == before["redo"]
    assert document.isUndoAvailable() is before["undo_available"]


def test_window_keeps_zoom_delegates(make_data_safety_window):
    window = make_data_safety_window()
    assert window._zoom_in.__func__ is window_mod.MainWindow._zoom_in
    assert window._zoom_out.__func__ is window_mod.MainWindow._zoom_out
    assert window._zoom_reset.__func__ is window_mod.MainWindow._zoom_reset
    assert window._apply_zoom.__func__ is window_mod.MainWindow._apply_zoom
    assert window._apply_content_zoom.__func__ is window_mod.MainWindow._apply_content_zoom
    assert window._active_zoom() == pytest.approx(zoom_flow.active_zoom(window))


def test_monkeypatched_window_apply_zoom_still_runs(make_data_safety_window, monkeypatch):
    window = make_data_safety_window()
    calls = []
    monkeypatch.setattr(
        window_mod.MainWindow,
        "_apply_zoom",
        lambda self, factor: calls.append(factor),
    )
    window._zoom_in()
    window._zoom_out()
    window._zoom_reset()
    assert calls[0] == pytest.approx(1.1)
    assert calls[1] == pytest.approx(0.9)
    assert calls[2] == pytest.approx(1.0)


def test_content_zoom_clamps_and_reset_restores_preview(
    make_data_safety_window, tmp_path
):
    path = tmp_path / "note.md"
    path.write_text("# Title\n\nbody\n", encoding="utf-8")
    window = make_data_safety_window()
    window.open_path(str(path))
    settings = session_state.QSettings("markdown-viewer", "MarkdownViewer")
    before = _snapshot_editor(window)

    window._apply_zoom(9)
    assert window._content_zoom == pytest.approx(3.0)
    assert window._renderer._zoom == pytest.approx(3.0)
    assert window._ensure_edit_preview()._zoom == pytest.approx(3.0)
    assert float(settings.value("content_zoom")) == pytest.approx(3.0)

    window._apply_zoom(-1)
    assert window._content_zoom == pytest.approx(0.5)
    assert window._renderer._zoom == pytest.approx(0.5)

    window._zoom_reset()
    assert window._content_zoom == pytest.approx(1.0)
    assert window._renderer._zoom == pytest.approx(1.0)
    assert window._ensure_edit_preview()._zoom == pytest.approx(1.0)
    assert float(settings.value("content_zoom")) == pytest.approx(1.0)
    _assert_editor_unchanged(window, before)


def test_keyboard_zoom_keeps_pdf_and_content_factors_apart(
    make_data_safety_window, tmp_path
):
    markdown = tmp_path / "keys.md"
    markdown.write_text("# Keys\n", encoding="utf-8")
    pdf = tmp_path / "keys.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    window = make_data_safety_window()
    settings = session_state.QSettings("markdown-viewer", "MarkdownViewer")

    window.open_path(str(pdf))
    window._zoom_in()
    assert window._pdf_zoom == pytest.approx(1.1)
    assert window._pdf_view.zoom_calls[-1] == (1.1, None)
    assert window._content_zoom == pytest.approx(1.0)
    assert float(settings.value("pdf_zoom")) == pytest.approx(1.1)

    window.open_path(str(markdown))
    window._zoom_out()
    assert window._content_zoom == pytest.approx(0.9)
    assert window._renderer._zoom == pytest.approx(0.9)
    assert window._pdf_zoom == pytest.approx(1.1)
    assert float(settings.value("content_zoom")) == pytest.approx(0.9)
    assert float(settings.value("pdf_zoom")) == pytest.approx(1.1)

    window._zoom_reset()
    assert window._content_zoom == pytest.approx(1.0)
    assert window._pdf_zoom == pytest.approx(1.1)


def test_pdf_wheel_zoom_clamps_and_defers_persistence(
    make_data_safety_window, tmp_path
):
    pdf = tmp_path / "wheel.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    window = make_data_safety_window()
    window.open_path(str(pdf))
    settings = session_state.QSettings("markdown-viewer", "MarkdownViewer")

    window._pdf_view.set_zoom_factor(4.2)
    window._pdf_view.zoom_changed.emit(4.2)
    assert window._pdf_zoom == pytest.approx(3.0)
    assert window._content_zoom == pytest.approx(1.0)
    assert window._pdf_zoom_sync_timer.isActive()
    assert settings.value("pdf_zoom") is None

    window._commit_pdf_wheel_zoom()
    assert float(settings.value("pdf_zoom")) == pytest.approx(3.0)
    assert float(settings.value("content_zoom") or 1.0) == pytest.approx(1.0)
    assert window._pdf_zoom_sync_timer.isActive() is False


def test_office_zoom_defers_hidden_views_and_leaves_editor_document(
    make_data_safety_window, tmp_path
):
    path = tmp_path / "office-zoom.md"
    path.write_text("dirty draft", encoding="utf-8")
    window = make_data_safety_window()
    _enter_markdown_editor(window, path)
    window._open_office_editor()
    view = window._wysiwyg_view
    view.type_markdown("dirty draft updated")
    before = _snapshot_editor(window)
    settings = session_state.QSettings("markdown-viewer", "MarkdownViewer")
    renderer_zoom = window._renderer._zoom

    window._zoom_in()
    window._zoom_in()
    window._zoom_in()

    assert window._content_zoom == pytest.approx(1.5)
    assert view.zoom_factors[-3:] == pytest.approx([1.1, 1.25, 1.5])
    assert window._renderer._zoom == pytest.approx(renderer_zoom)
    assert settings.value("content_zoom") is None
    assert window._office_zoom_sync_timer.isActive()
    _assert_editor_unchanged(window, before)

    window._commit_office_zoom()
    assert window._renderer._zoom == pytest.approx(1.5)
    assert window._ensure_edit_preview()._zoom == pytest.approx(1.5)
    assert float(settings.value("content_zoom")) == pytest.approx(1.5)
    _assert_editor_unchanged(window, before)

    window._zoom_reset()
    window._commit_office_zoom()
    assert window._content_zoom == pytest.approx(1.0)
    assert float(settings.value("content_zoom")) == pytest.approx(1.0)
    _assert_editor_unchanged(window, before)
