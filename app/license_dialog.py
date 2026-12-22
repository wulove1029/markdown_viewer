"""Pro license management dialog, loosely coupled to ``app.licensing``."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, Protocol

from PySide6.QtCore import QRunnable
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from . import background_jobs
from .accessibility import FocusTrap, exec_with_focus_restore
from .i18n import t
from .theme import Theme, app_stylesheet, get_theme
from .worker_relay import WorkerRelay


@dataclass(frozen=True)
class LicenseSnapshot:
    """Normalized license status shown by the dialog."""

    available: bool
    preview: bool
    status: str
    tier: str = ""
    device: str = ""
    expires: str = ""
    detail: str = ""


@dataclass(frozen=True)
class LicenseActionResult:
    ok: bool
    message: str


class LicensingBackend(Protocol):
    """Minimal surface Track P2 can satisfy with ``app.licensing``."""

    def status(self) -> Any: ...

    def activate(self, key: str) -> Any: ...

    def reverify(self) -> Any: ...

    def deactivate(self) -> Any: ...


def normalize_license_key(raw: str) -> str:
    """Trim and collapse internal whitespace without logging the key."""
    return " ".join(str(raw or "").split())


def _as_mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    data: dict[str, Any] = {}
    for name in (
        "status",
        "state",
        "tier",
        "plan",
        "device",
        "device_id",
        "expires",
        "expiration",
        "expires_at",
        "detail",
        "message",
        "ok",
        "success",
        "error_message",
        "instance_name",
        "instance_id",
        "variant_name",
        "product_name",
        "edition",
        "transient",
    ):
        if hasattr(value, name):
            data[name] = getattr(value, name)
    return data


def _first_text(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _call_backend(backend: object, names: tuple[str, ...], *args: object) -> Any:
    for name in names:
        method = getattr(backend, name, None)
        if callable(method):
            return method(*args)
    raise AttributeError(names[0])


def _is_license_manager(backend: object) -> bool:
    """True for the real ``LicenseManager`` surface from ``app.licensing``."""
    return all(
        callable(getattr(backend, name, None))
        for name in ("load_cached_license", "activate", "validate", "deactivate")
    )


def _localized_status(raw_status: str, *, ok: bool) -> str:
    token = (raw_status or "").strip().lower()
    mapping = {
        "active": "license.status.active",
        "unlicensed": "license.status.unlicensed",
        "inactive": "license.status.inactive",
        "invalid": "license.status.invalid",
        "expired": "license.status.expired",
        "error": "license.status.error",
    }
    key = mapping.get(token)
    if key:
        return t(key)
    if ok:
        return t("license.status.active")
    return raw_status.strip() or t("license.status.unknown")


def _snapshot_from_result(result: object) -> LicenseSnapshot:
    data = _as_mapping(result)
    ok = bool(data.get("ok"))
    raw_status = _first_text(data, "status", "state")
    edition = _first_text(data, "variant_name", "product_name", "edition")
    tier = t("license.tier.pro") if ok else t("license.tier.free")
    if edition:
        tier = f"{tier} · {edition}"
    detail = _first_text(data, "error_message", "detail", "message")
    if data.get("transient") and ok and not detail:
        detail = t("license.offline_grace")
    elif data.get("transient") and ok:
        detail = f"{detail} ({t('license.offline_grace')})"
    return LicenseSnapshot(
        available=True,
        preview=False,
        status=_localized_status(raw_status, ok=ok),
        tier=tier,
        device=_first_text(data, "instance_name", "device", "instance_id", "device_id"),
        expires=_first_text(data, "expires_at", "expires", "expiration"),
        detail=detail,
    )


def _action_from_result(result: object) -> LicenseActionResult:
    if result is None:
        return LicenseActionResult(True, t("license.success.generic"))
    if isinstance(result, bool):
        return LicenseActionResult(
            result,
            t("license.success.generic") if result else t("license.error.generic"),
        )
    data = _as_mapping(result)
    ok = bool(data.get("ok", data.get("success", True)))
    message = _first_text(data, "error_message", "message", "detail")
    if not message:
        message = t("license.success.generic") if ok else t("license.error.generic")
    elif ok and data.get("transient"):
        message = f"{message} ({t('license.offline_grace')})"
    return LicenseActionResult(ok, message)


class LicensingAdapter:
    """Bind the dialog to ``LicenseManager``, or wrap an injected test backend."""

    def __init__(self, backend: object | None = None, *, autoload: bool = True):
        if backend is not None:
            self._backend = backend
        elif autoload:
            self._backend = import_licensing_backend()
        else:
            self._backend = None

    @property
    def available(self) -> bool:
        return self._backend is not None

    @property
    def backend(self) -> object | None:
        return self._backend

    def snapshot(self) -> LicenseSnapshot:
        if self._backend is None:
            return LicenseSnapshot(
                available=False,
                preview=True,
                status=t("license.preview"),
                detail=t("license.preview.detail"),
            )
        try:
            if _is_license_manager(self._backend):
                raw = self._backend.load_cached_license()  # type: ignore[attr-defined]
            else:
                raw = _call_backend(
                    self._backend,
                    ("status", "get_status", "current_status", "license_status"),
                )
        except Exception:
            return LicenseSnapshot(
                available=True,
                preview=False,
                status=t("license.status.unknown"),
                detail=t("license.error.generic"),
            )
        if _is_license_manager(self._backend) or hasattr(raw, "ok"):
            return _snapshot_from_result(raw)
        data = _as_mapping(raw)
        status = _first_text(data, "status", "state") or t("license.status.unknown")
        return LicenseSnapshot(
            available=True,
            preview=False,
            status=status,
            tier=_first_text(data, "tier", "plan"),
            device=_first_text(data, "device", "device_id"),
            expires=_first_text(data, "expires", "expiration", "expires_at"),
            detail=_first_text(data, "detail", "message"),
        )

    def activate(self, key: str) -> LicenseActionResult:
        return self._run_action(("activate", "activate_license"), key)

    def reverify(self) -> LicenseActionResult:
        if self._backend is not None and _is_license_manager(self._backend):
            return self._run_action(("validate",))
        return self._run_action(("reverify", "re_verify", "verify", "refresh", "validate"))

    def deactivate(self) -> LicenseActionResult:
        return self._run_action(("deactivate", "deactivate_device", "deactivate_this_device"))

    def _run_action(self, names: tuple[str, ...], *args: object) -> LicenseActionResult:
        if self._backend is None:
            return LicenseActionResult(False, t("license.preview.action"))
        try:
            raw = _call_backend(self._backend, names, *args)
        except Exception:
            return LicenseActionResult(False, t("license.error.generic"))
        return _action_from_result(raw)


def import_licensing_backend() -> object | None:
    """Return the real ``LicenseManager`` when ``app.licensing`` is present."""
    try:
        module = importlib.import_module("app.licensing")
    except ImportError:
        return None
    factory = getattr(module, "get_default_license_manager", None)
    if callable(factory):
        return factory()
    manager_cls = getattr(module, "LicenseManager", None)
    if callable(manager_cls):
        return manager_cls()
    return None


def license_stylesheet(theme: Theme) -> str:
    return (
        app_stylesheet(theme)
        + f"""
QDialog#licenseDialog {{
    background: {theme.window};
    color: {theme.text};
}}
QLabel#licenseTitle {{
    color: {theme.text};
    font-size: 20px;
    font-weight: 700;
}}
QLabel#licenseStatusBadge {{
    background: {theme.accent_soft};
    color: {theme.text};
    border-radius: 10px;
    padding: 4px 10px;
    font-weight: 600;
}}
QLabel#licenseFeedback[state="error"] {{
    color: {theme.danger};
}}
QLabel#licenseFeedback[state="ok"] {{
    color: {theme.success};
}}
QLabel#licenseFeedback[state="info"] {{
    color: {theme.text_muted};
}}
"""
    )


class _LicenseTask(QRunnable):
    """Runs one license action; ``report(result)`` is the dialog's
    ``WorkerRelay.emit``, so the task owns no Qt object."""

    def __init__(self, action: Callable[[], LicenseActionResult], report: Callable[..., None]):
        super().__init__()
        self._action, self._report = action, report

    def run(self) -> None:
        try:
            result = self._action()
        except Exception:
            # Not logged: the message could contain the key.
            result = LicenseActionResult(False, t("license.error.generic"))
        self._report(result)


class LicenseDialog(QDialog):
    """Activate, re-verify, or deactivate a Pro license on this device.

    Actions wait for the license server on a worker thread. Their outcome is
    shown when it arrives, or ignored if the dialog is closed by then. The
    action methods return a result only when they refuse to start.
    """

    def __init__(
        self,
        parent=None,
        *,
        theme: Theme | str | None = None,
        backend: object | None = None,
        adapter: LicensingAdapter | None = None,
    ):
        super().__init__(parent)
        if isinstance(theme, Theme):
            self._theme = theme
        elif isinstance(theme, str):
            self._theme = get_theme("dark" if theme == "dark" else "light")
        else:
            parent_theme = getattr(parent, "_theme", None)
            self._theme = parent_theme if isinstance(parent_theme, Theme) else get_theme("light")

        self._adapter = adapter or LicensingAdapter(backend)
        self._preview = False
        self._busy = False  # an action is running, even if the dialog is closed
        self._closed = False
        self._activating = False
        self._focus_trap = FocusTrap(None)
        self._relay = WorkerRelay(self, self._finish_action)
        self.setObjectName("licenseDialog")
        self.setWindowTitle(t("license.title"))
        self.setModal(True)
        self.resize(520, 360)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        title = QLabel(t("license.heading"))
        title.setObjectName("licenseTitle")
        root.addWidget(title)

        self._status_badge = QLabel()
        self._status_badge.setObjectName("licenseStatusBadge")
        root.addWidget(self._status_badge)

        form = QFormLayout()
        self._tier_label = QLabel("—")
        self._device_label = QLabel("—")
        self._expires_label = QLabel("—")
        form.addRow(t("license.tier"), self._tier_label)
        form.addRow(t("license.device"), self._device_label)
        form.addRow(t("license.expires"), self._expires_label)
        root.addLayout(form)

        self._key_edit = QLineEdit()
        self._key_edit.setObjectName("licenseKeyEdit")
        self._key_edit.setPlaceholderText(t("license.key.placeholder"))
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_edit.setClearButtonEnabled(True)
        root.addWidget(QLabel(t("license.key")))
        root.addWidget(self._key_edit)

        actions = QHBoxLayout()
        self._activate_btn = QPushButton(t("license.activate"))
        self._activate_btn.setObjectName("licenseActivateButton")
        self._reverify_btn = QPushButton(t("license.reverify"))
        self._reverify_btn.setObjectName("licenseReverifyButton")
        self._deactivate_btn = QPushButton(t("license.deactivate"))
        self._deactivate_btn.setObjectName("licenseDeactivateButton")
        self._activate_btn.clicked.connect(self.activate_license)
        self._reverify_btn.clicked.connect(self.reverify_license)
        self._deactivate_btn.clicked.connect(self.deactivate_license)
        actions.addWidget(self._activate_btn)
        actions.addWidget(self._reverify_btn)
        actions.addWidget(self._deactivate_btn)
        root.addLayout(actions)

        self._busy_bar = QProgressBar()
        self._busy_bar.setObjectName("licenseBusy")
        self._busy_bar.setRange(0, 0)
        self._busy_bar.setTextVisible(False)
        self._busy_bar.setFixedHeight(8)
        root.addWidget(self._busy_bar)

        self._feedback = QLabel()
        self._feedback.setObjectName("licenseFeedback")
        self._feedback.setWordWrap(True)
        self._feedback.setProperty("state", "info")
        root.addWidget(self._feedback)
        root.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_btn = buttons.button(QDialogButtonBox.StandardButton.Close)
        if close_btn is not None:
            close_btn.setText(t("license.close"))
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.apply_theme(self._theme)
        self.refresh_status()

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.setStyleSheet(license_stylesheet(theme))

    def current_key(self) -> str:
        return normalize_license_key(self._key_edit.text())

    def refresh_status(self) -> LicenseSnapshot:
        snapshot = self._adapter.snapshot()
        self._status_badge.setText(snapshot.status)
        self._tier_label.setText(snapshot.tier or "—")
        self._device_label.setText(snapshot.device or "—")
        self._expires_label.setText(snapshot.expires or "—")
        self._preview = snapshot.preview or not snapshot.available
        self._update_controls()
        if self._preview:
            self._set_feedback(snapshot.detail or t("license.preview.action"), "info")
        elif snapshot.detail:
            self._set_feedback(snapshot.detail, "info")
        return snapshot

    def _update_controls(self) -> None:
        enabled = not self._preview and not self._busy
        self._activate_btn.setEnabled(enabled)
        self._reverify_btn.setEnabled(enabled)
        self._deactivate_btn.setEnabled(enabled)
        self._key_edit.setEnabled(enabled)
        # Swap the two, hiding first: with both visible the dialog would grow.
        gone, shown = (
            (self._feedback, self._busy_bar) if self._busy else (self._busy_bar, self._feedback)
        )
        gone.hide()
        shown.show()

    def activate_license(self) -> LicenseActionResult | None:
        if not self._adapter.available:
            result = LicenseActionResult(False, t("license.preview.action"))
            self._set_feedback(result.message, "info")
            return result
        key = self.current_key()
        if not key:
            result = LicenseActionResult(False, t("license.empty_key"))
            self._set_feedback(result.message, "error")
            return result
        self._start_action(partial(self._adapter.activate, key), activating=True)
        return None

    def reverify_license(self) -> LicenseActionResult | None:
        if not self._adapter.available:
            result = LicenseActionResult(False, t("license.preview.action"))
            self._set_feedback(result.message, "info")
            return result
        self._start_action(self._adapter.reverify)
        return None

    def deactivate_license(self) -> LicenseActionResult | None:
        if not self._adapter.available:
            result = LicenseActionResult(False, t("license.preview.action"))
            self._set_feedback(result.message, "info")
            return result
        self._start_action(self._adapter.deactivate)
        return None

    def _start_action(
        self, action: Callable[[], LicenseActionResult], *, activating: bool = False
    ) -> None:
        if self._busy:
            return
        self._busy = True
        self._activating = activating
        focused = self.focusWidget()
        self._set_feedback("", "info")
        self._update_controls()
        if focused is not None and not focused.isEnabled():
            # Qt has moved focus on to Close, where another Enter would dismiss
            # the dialog. Park it on the dialog until the control is back.
            self._focus_trap = FocusTrap(focused)
            self.setFocus()
        background_jobs.submit(
            _LicenseTask(action, self._relay.emit), priority=background_jobs.VISIBLE
        )

    def _finish_action(self, result: LicenseActionResult) -> None:
        self._busy = False
        self._update_controls()
        if self.focusWidget() is self:
            self._focus_trap.release()
        if self._closed:
            return
        message = result.message
        if self._activating and not result.ok:
            message = message or t("license.error.invalid")
        self._set_feedback(message, "ok" if result.ok else "error")
        if result.ok:
            if self._activating:
                self._key_edit.clear()
            self.refresh_status()

    def showEvent(self, event) -> None:
        self._closed = False
        super().showEvent(event)

    def done(self, result: int) -> None:
        self._closed = True
        super().done(result)

    def _set_feedback(self, message: str, state: str) -> None:
        self._feedback.setText(message)
        self._feedback.setProperty("state", state)
        self._feedback.style().unpolish(self._feedback)
        self._feedback.style().polish(self._feedback)


def show_license_dialog(parent=None, *, backend: object | None = None) -> LicenseDialog:
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, LicenseDialog) and widget._busy:
            # Closed while its action still runs. Bring it back, because a new
            # dialog would let the same key be activated a second time.
            exec_with_focus_restore(widget)
            return widget
    theme = getattr(parent, "_theme", None)
    dialog = LicenseDialog(
        parent,
        theme=theme if isinstance(theme, Theme) else None,
        backend=backend,
    )
    exec_with_focus_restore(dialog)
    return dialog
