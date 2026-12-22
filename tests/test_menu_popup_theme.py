from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QComboBox,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.search_flow import search_style
from app.theme import (
    DARK,
    LIGHT,
    app_stylesheet,
    apply_app_theme,
    apply_combo_popup_theme,
    apply_menu_theme,
    menu_stylesheet,
    panel_stylesheet,
    theme_palette,
    toolbar_stylesheet,
)


def _dark_os_palette() -> QPalette:
    palette = QPalette()
    black = QColor("#000000")
    white = QColor("#ffffff")
    dark = QColor("#202020")
    for group in (
        QPalette.ColorGroup.Active,
        QPalette.ColorGroup.Inactive,
        QPalette.ColorGroup.Disabled,
    ):
        palette.setColor(group, QPalette.ColorRole.Window, dark)
        palette.setColor(group, QPalette.ColorRole.WindowText, white)
        palette.setColor(group, QPalette.ColorRole.Base, black)
        palette.setColor(group, QPalette.ColorRole.Text, white)
        palette.setColor(group, QPalette.ColorRole.Button, dark)
        palette.setColor(group, QPalette.ColorRole.ButtonText, white)
        palette.setColor(group, QPalette.ColorRole.Highlight, QColor("#3d3d3d"))
        palette.setColor(group, QPalette.ColorRole.HighlightedText, white)
    return palette


def _corner_color(widget):
    image = widget.grab().toImage()
    return image.pixelColor(3, 3)


def test_menu_stylesheet_covers_light_and_dark_popup_states():
    for theme in (LIGHT, DARK):
        sheet = menu_stylesheet(theme)
        app_sheet = app_stylesheet(theme)
        toolbar = toolbar_stylesheet(theme)
        panel = panel_stylesheet(theme)
        for source in (sheet, app_sheet, toolbar, panel):
            assert f"background: {theme.surface};" in source
            assert f"color: {theme.text};" in source
            assert "QMenu::item:selected" in source
            assert "QMenu::item:disabled" in source
            assert "QMenu::separator" in source
            assert "QMenu::indicator" in source
        assert f"color: {theme.text_subtle};" in sheet
        assert "QWidget#topToolbar QWidget:!QMenu" in toolbar
        assert "QWidget#panelHeader QWidget:!QMenu" in panel
        palette = theme_palette(theme)
        assert palette.color(QPalette.ColorRole.WindowText) == QColor(theme.text)
        assert palette.color(QPalette.ColorRole.Base) == QColor(theme.surface)
        assert palette.color(
            QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text
        ) == QColor(theme.text_subtle)


def test_toolbar_more_menu_stays_opaque_when_os_palette_is_dark(qapp):
    original = QPalette(qapp.palette())
    qapp.setPalette(_dark_os_palette())
    root = QMainWindow()
    try:
        for theme in (LIGHT, DARK, LIGHT):
            apply_app_theme(qapp, theme)
            root.setStyleSheet(app_stylesheet(theme))
            toolbar = QWidget()
            toolbar.setObjectName("topToolbar")
            toolbar.setStyleSheet(toolbar_stylesheet(theme))
            layout = QVBoxLayout(toolbar)
            more = QPushButton("更多")
            menu = QMenu(more)
            apply_menu_theme(menu, theme)
            checked = menu.addAction("精簡工具列")
            checked.setCheckable(True)
            checked.setChecked(True)
            disabled = menu.addAction("停用項目")
            disabled.setEnabled(False)
            menu.addSeparator()
            menu.addAction("重新載入")
            more.setMenu(menu)
            layout.addWidget(more)
            root.setCentralWidget(toolbar)
            root.resize(420, 240)
            root.show()
            qapp.processEvents()
            menu.popup(QPoint(24, 24))
            qapp.processEvents()
            assert menu.palette().color(QPalette.ColorRole.Window) == QColor(theme.surface)
            assert menu.palette().color(QPalette.ColorRole.WindowText) == QColor(theme.text)
            pixel = _corner_color(menu)
            assert pixel.alpha() == 255
            assert pixel == QColor(theme.surface)
            menu.hide()
    finally:
        root.close()
        qapp.setPalette(original)


def test_menubar_search_and_panel_menus_keep_theme_surface(qapp):
    original = QPalette(qapp.palette())
    qapp.setPalette(_dark_os_palette())
    root = QMainWindow()
    try:
        for theme in (LIGHT, DARK):
            apply_app_theme(qapp, theme)
            root.setStyleSheet(app_stylesheet(theme) + panel_stylesheet(theme))
            host = QWidget()
            layout = QVBoxLayout(host)
            header = QWidget()
            header.setObjectName("panelHeader")
            header_btn = QPushButton("x", header)
            panel_menu = QMenu(header_btn)
            panel_menu.addAction("重新命名")
            search = QWidget()
            search.setObjectName("searchBar")

            class _SearchHost:
                _theme = theme

            search.setStyleSheet(search_style(_SearchHost()))
            edit = QLineEdit("搜尋", search)
            layout.addWidget(header)
            layout.addWidget(search)
            root.setCentralWidget(host)
            file_menu = root.menuBar().addMenu("檔案")
            file_menu.addAction("開啟")
            root.resize(420, 240)
            root.show()
            qapp.processEvents()

            for menu in (file_menu, panel_menu, edit.createStandardContextMenu()):
                apply_menu_theme(menu, theme)
                menu.popup(QPoint(24, 24))
                qapp.processEvents()
                pixel = _corner_color(menu)
                assert pixel.alpha() == 255
                assert pixel == QColor(theme.surface)
                menu.hide()
            root.menuBar().clear()
    finally:
        root.close()
        qapp.setPalette(original)


def test_workspace_combo_popup_uses_theme_surface_after_dark_os_palette(qapp):
    original = QPalette(qapp.palette())
    qapp.setPalette(_dark_os_palette())
    root = QWidget()
    toolbar = QWidget(root)
    toolbar.setObjectName("topToolbar")
    layout = QVBoxLayout(toolbar)
    combo = QComboBox()
    combo.addItems(["閱讀", "寫作", "並排"])
    layout.addWidget(combo)
    root.resize(400, 200)
    toolbar.resize(300, 56)
    root.show()
    try:
        for theme in (LIGHT, DARK, LIGHT):
            apply_app_theme(qapp, theme)
            root.setStyleSheet(app_stylesheet(theme))
            toolbar.setStyleSheet(toolbar_stylesheet(theme))
            apply_combo_popup_theme(combo, theme)
            combo.showPopup()
            qapp.processEvents()
            view = combo.view()
            pixels = view.viewport().grab().toImage()
            assert pixels.pixelColor(pixels.width() - 3, pixels.height() - 3) == QColor(
                theme.surface
            )
            combo.hidePopup()
    finally:
        root.close()
        qapp.setPalette(original)
