"""Cross-file replace planning, disk safety, open-tab undo, and backup restore."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QMessageBox

from app.global_replace import (
    SCOPE_FOLDER,
    SCOPE_LIBRARY,
    SCOPE_OPEN_TABS,
    OpenBuffer,
    ReplaceFlags,
    ReplaceScope,
    execute_replace,
    plan_replace,
    restore_backup,
)
from app.global_search import GlobalSearchView
from app.i18n import t
from app.search_index import SearchIndex, file_version, path_key


@pytest.fixture(autouse=True)
def isolated_replace_settings(monkeypatch):
    monkeypatch.setattr("app.global_replace.load_excluded_folders", lambda: [])


def _folder_scope(folder: Path) -> ReplaceScope:
    return ReplaceScope(SCOPE_FOLDER, folder=folder)


def _plan(folder: Path, query: str, replacement: str, **flag_kwargs):
    return plan_replace(
        query,
        replacement,
        ReplaceFlags(**flag_kwargs),
        _folder_scope(folder),
    )


def _execute(plan, tmp_path: Path, **kwargs):
    backup = tmp_path / "replace-backups" / "run"
    return execute_replace(plan, backup_dir=backup, **kwargs)


def test_preview_does_not_write_and_lists_match_context(tmp_path):
    note = tmp_path / "note.md"
    note.write_text("alpha needle beta\n", encoding="utf-8")
    before = note.read_bytes()

    plan = _plan(tmp_path, "needle", "thread")

    assert plan.error is None
    assert plan.file_count == 1
    assert plan.match_count == 1
    match = plan.files[0].matches[0]
    assert match.line_number == 1
    assert "needle" in match.context
    assert "thread" in match.replacement_line
    assert note.read_bytes() == before


@pytest.mark.parametrize(
    ("raw", "encoding", "newline"),
    [
        ("標題 needle\n下一行\n".encode("utf-8"), "utf-8", "\n"),
        (b"\xef\xbb\xbf" + "標題 needle\n".encode("utf-8"), "utf-8-sig", "\n"),
        ("測試 needle\n".encode("cp950"), "cp950", "\n"),
        ("alpha needle\r\nbeta\r\n".encode("utf-8"), "utf-8", "\r\n"),
        ("alpha needle\nbeta\n".encode("utf-8"), "utf-8", "\n"),
    ],
)
def test_disk_replace_preserves_encoding_and_newlines(
    tmp_path, raw, encoding, newline
):
    note = tmp_path / "note.md"
    note.write_bytes(raw)
    plan = _plan(tmp_path, "needle", "詞")
    assert plan.file_count == 1
    assert plan.files[0].encoding == encoding
    assert plan.files[0].newline == newline

    report = _execute(plan, tmp_path)

    assert report.errors == ()
    assert len(report.modified) == 1
    written = note.read_bytes()
    if encoding == "utf-8-sig":
        assert written.startswith(b"\xef\xbb\xbf")
        text = written.decode("utf-8-sig")
    else:
        text = written.decode(encoding)
    assert "needle" not in text
    assert "詞" in text
    if newline == "\r\n":
        assert b"\r\n" in written
        assert b"\n" not in written.replace(b"\r\n", b"")
    else:
        assert b"\r\n" not in written


def test_open_tab_document_is_single_undo_and_disk_untouched(qapp, tmp_path):
    note = tmp_path / "open.md"
    original = "hello foo and foo\n"
    note.write_text(original, encoding="utf-8")
    document = QTextDocument()
    document.setPlainText(original)
    document.setModified(False)
    buffer = OpenBuffer(note, document=document)

    plan = plan_replace(
        "foo",
        "bar",
        ReplaceFlags(case_sensitive=True),
        ReplaceScope(SCOPE_OPEN_TABS),
        [buffer],
    )
    report = execute_replace(
        plan,
        documents={path_key(note): document},
        backup_dir=tmp_path / "backups",
    )

    assert report.errors == ()
    assert report.modified[0].mode == "document"
    assert note.read_text(encoding="utf-8") == original
    assert document.toPlainText() == "hello bar and bar\n"
    assert document.isModified()
    document.undo()
    assert document.toPlainText() == original
    assert not document.isModified()


def test_external_mtime_or_size_change_is_skipped(tmp_path):
    note = tmp_path / "note.md"
    note.write_text("needle stays\n", encoding="utf-8")
    plan = _plan(tmp_path, "needle", "thread")
    note.write_text("needle stays and grew\n", encoding="utf-8")
    changed = note.read_bytes()

    report = _execute(plan, tmp_path)

    assert report.modified == ()
    assert note.read_bytes() == changed
    assert any(item.reason == t("replace.skip.external") for item in report.skipped)


def test_read_only_file_is_skipped(tmp_path):
    note = tmp_path / "locked.md"
    note.write_text("needle\n", encoding="utf-8")
    note.chmod(stat.S_IREAD)
    try:
        plan = _plan(tmp_path, "needle", "thread")
        report = _execute(plan, tmp_path)
        assert plan.files == ()
        assert any(item.reason == t("replace.skip.read_only") for item in plan.skipped)
        assert report.modified == ()
        assert note.read_text(encoding="utf-8") == "needle\n"
    finally:
        note.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_symlink_is_skipped(tmp_path):
    target = tmp_path / "real.md"
    target.write_text("needle\n", encoding="utf-8")
    link = tmp_path / "alias.md"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlink creation is not permitted")

    plan = _plan(tmp_path, "needle", "thread")
    report = _execute(plan, tmp_path)

    assert any(
        item.path == link and item.reason == t("replace.skip.symlink")
        for item in plan.skipped
    )
    assert link.is_symlink()
    assert target.read_text(encoding="utf-8") == "thread\n"
    assert report.modified[0].path == target


def test_unc_path_is_skipped_without_touching_the_network(tmp_path):
    unc = Path(r"\\server\share\note.md")
    plan = plan_replace(
        "needle",
        "thread",
        ReplaceFlags(),
        ReplaceScope(SCOPE_OPEN_TABS),
        [OpenBuffer(unc)],
    )
    assert plan.files == ()
    assert plan.skipped[0].reason == t("replace.skip.unc")


def test_undecodable_and_binary_files_are_skipped(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_bytes(b"needle\xffstill")
    binary = tmp_path / "blob.md"
    binary.write_bytes(b"needle\x00binary")

    plan = _plan(tmp_path, "needle", "thread")

    reasons = {item.path.name: item.reason for item in plan.skipped}
    assert reasons["bad.md"] == t("replace.skip.binary")
    assert reasons["blob.md"] == t("replace.skip.binary")
    assert plan.files == ()
    assert bad.read_bytes() == b"needle\xffstill"
    assert binary.read_bytes() == b"needle\x00binary"


def test_regex_backreference_and_invalid_pattern(tmp_path):
    note = tmp_path / "note.md"
    note.write_text("foo bar\n", encoding="utf-8")
    plan = _plan(
        tmp_path,
        r"(\w+) (\w+)",
        r"\2-\1",
        regex=True,
        case_sensitive=True,
    )
    assert plan.error is None
    report = _execute(plan, tmp_path)
    assert report.errors == ()
    assert note.read_text(encoding="utf-8") == "bar-foo\n"

    broken = _plan(tmp_path, "[", "x", regex=True)
    assert broken.error
    assert "正則" in broken.error or "regular" in broken.error.lower()
    before = note.read_bytes()
    failed = _execute(broken, tmp_path)
    assert failed.modified == ()
    assert note.read_bytes() == before

    note.write_text("keep\n", encoding="utf-8")
    bad_group = _plan(tmp_path, r"keep", r"\1", regex=True, case_sensitive=True)
    assert bad_group.files == ()
    assert any("取代" in item.reason or "Replacement" in item.reason for item in bad_group.skipped)
    assert note.read_text(encoding="utf-8") == "keep\n"


def test_backup_manifest_and_batch_restore(tmp_path):
    first = tmp_path / "a.md"
    second = tmp_path / "b.md"
    first.write_bytes("one needle\r\n".encode("utf-8"))
    second.write_bytes(b"\xef\xbb\xbf" + "two needle\n".encode("utf-8"))
    original = {first: first.read_bytes(), second: second.read_bytes()}
    index = SearchIndex()
    index.read(first, lambda path: ("one needle\n", "utf-8", "\n"), lambda: False)

    plan = _plan(tmp_path, "needle", "thread")
    report = _execute(plan, tmp_path, index=index)

    assert report.manifest_path is not None
    assert report.manifest_path.is_file()
    assert (report.backup_dir / "manifest.json").is_file()
    assert first.read_bytes() != original[first]
    assert index.peek(first, file_version(first)) is None

    restored = restore_backup(report.manifest_path, index=index)

    assert set(restored.restored) == {first, second}
    assert first.read_bytes() == original[first]
    assert second.read_bytes() == original[second]
    assert restored.errors == ()


def test_cancellation_leaves_remaining_files_untouched(tmp_path):
    paths = []
    for name in ("a.md", "b.md", "c.md"):
        path = tmp_path / name
        path.write_text(f"{name} needle\n", encoding="utf-8")
        paths.append(path)
    originals = {path: path.read_bytes() for path in paths}
    plan = _plan(tmp_path, "needle", "thread")
    assert [item.path.name for item in plan.files] == ["a.md", "b.md", "c.md"]

    calls = {"count": 0}

    def should_cancel():
        calls["count"] += 1
        return calls["count"] > 1

    report = _execute(plan, tmp_path, should_cancel=should_cancel)

    assert report.cancelled
    assert paths[0].read_text(encoding="utf-8") == "a.md thread\n"
    assert paths[1].read_bytes() == originals[paths[1]]
    assert paths[2].read_bytes() == originals[paths[2]]


def test_wysiwyg_unsynced_tab_is_skipped(tmp_path):
    note = tmp_path / "office.md"
    note.write_text("needle\n", encoding="utf-8")
    plan = plan_replace(
        "needle",
        "thread",
        ReplaceFlags(),
        ReplaceScope(SCOPE_OPEN_TABS),
        [OpenBuffer(note, wysiwyg_unsynced=True)],
    )
    assert plan.files == ()
    assert plan.skipped[0].reason == t("replace.skip.wysiwyg")
    assert note.read_text(encoding="utf-8") == "needle\n"


def test_unchecked_match_is_left_unchanged(tmp_path):
    note = tmp_path / "note.md"
    note.write_text("needle and needle\n", encoding="utf-8")
    plan = _plan(tmp_path, "needle", "thread", case_sensitive=True)
    selection = {path_key(note): {0}}
    report = _execute(plan, tmp_path, selection=selection)
    assert report.modified[0].replacements == 1
    assert note.read_text(encoding="utf-8") == "thread and needle\n"


def test_library_scope_uses_roots(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    note = root / "note.md"
    note.write_text("needle\n", encoding="utf-8")
    outside = tmp_path / "outside.md"
    outside.write_text("needle\n", encoding="utf-8")
    plan = plan_replace(
        "needle",
        "thread",
        ReplaceFlags(),
        ReplaceScope(SCOPE_LIBRARY, roots=(root,)),
    )
    assert [item.path for item in plan.files] == [note]
    _execute(plan, tmp_path)
    assert note.read_text(encoding="utf-8") == "thread\n"
    assert outside.read_text(encoding="utf-8") == "needle\n"


def test_whole_word_does_not_replace_inside_a_longer_token(tmp_path):
    note = tmp_path / "note.md"
    note.write_text("cat catalog\n", encoding="utf-8")
    plan = _plan(tmp_path, "cat", "dog", whole_word=True, case_sensitive=True)
    _execute(plan, tmp_path)
    assert note.read_text(encoding="utf-8") == "dog catalog\n"


def test_replace_preview_checkboxes_execute_and_restore(qapp, tmp_path, monkeypatch):
    import time

    note = tmp_path / "note.md"
    note.write_text("needle and needle\n", encoding="utf-8")
    view = GlobalSearchView(
        roots_provider=lambda: [tmp_path],
        on_result_selected=lambda *_args: None,
    )
    view.set_backup_root(tmp_path / "replace-backups")
    view.show_replace()
    assert not view._replace_panel.isHidden()
    view._input.setText("needle")
    view._replace_input.setText("thread")
    view._replace_case.setChecked(True)
    view._start_replace_preview()
    deadline = time.monotonic() + 3
    while view._replace_plan is None and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()

    assert view._replace_plan is not None
    assert view._list.count() == 3
    match_item = view._list.item(2)
    assert match_item.flags() & Qt.ItemFlag.ItemIsUserCheckable
    match_item.setCheckState(Qt.CheckState.Unchecked)

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)
    view._confirm_replace()
    deadline = time.monotonic() + 3
    while view._replace_job is not None and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()

    assert note.read_text(encoding="utf-8") == "thread and needle\n"
    view._restore_last_replace()
    assert note.read_text(encoding="utf-8") == "needle and needle\n"
