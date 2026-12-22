# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs
from tools.package_policy import (
    filter_webengine_locales,
    missing_texttospeech_binaries,
    texttospeech_plugin_files,
)

block_cipher = None

EXCLUDES = ['tkinter', 'unittest']

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=collect_dynamic_libs('pypdfium2_raw'),
    datas=[
        ('assets', 'assets'),   # 帶入 CSS 檔案
        ('ICON/icon.ico', 'ICON'),
        ('EULA.txt', '.'),
        ('THIRD_PARTY_LICENSES.txt', '.'),
        ('licenses/LGPL-3.0.txt', 'licenses'),
        ('licenses/GPL-3.0.txt', 'licenses'),
    ] + collect_data_files('pptx') + collect_data_files('docx')
      + collect_data_files('pypdfium2') + collect_data_files('pypdfium2_raw'),
    hiddenimports=[
        'app.render_service',
        'app.render_worker',
        'pygments.lexers._mapping',
        'pygments.formatters.html',
        'mdit_py_plugins.tasklists',
        'mdit_py_plugins.front_matter',
        'mdit_py_plugins.footnote',
        'mdit_py_plugins.deflist',
        'mdit_py_plugins.dollarmath',
        'linkify_it',
        'pypdf',
        'pypdfium2',
        'pypdfium2_raw',
        'pptx',
        'docx',
        'lxml.etree',
        'lxml._elementpath',
        'PySide6.QtPdf',
        'PySide6.QtPdfWidgets',
        'PySide6.QtWebChannel',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtTextToSpeech',
        'PySide6.QtSvg',
        'shiboken6',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# The desktop UI is Chinese; retain both Chinese locales plus Chromium's
# English fallback. Never filter resource packs outside qtwebengine_locales.
a.datas = filter_webengine_locales(a.datas)

# SAPI / WinRT (or the platform's speech plugin) must sit next to the other
# Qt plugins. Plugins the Qt hook already collected are left alone. If the
# folder is missing, this adds nothing and the app reports "no speech engine".
a.binaries += missing_texttospeech_binaries(
    a.binaries, texttospeech_plugin_files()
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MarkdownViewer',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # 不顯示黑色命令列視窗
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='ICON/icon.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='MarkdownViewer',
)
