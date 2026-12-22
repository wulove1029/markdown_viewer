# Markdown Viewer — 開發環境建置指南

換新電腦時，依照以下步驟重建開發環境。

---

## 必要軟體

| 軟體         | 版本需求               | 下載                              |
| ------------ | ---------------------- | --------------------------------- |
| Python       | 3.13（與 CI／發版一致） | https://www.python.org/downloads/ |
| Git          | 任意版本               | https://git-scm.com/              |
| Inno Setup 6 | 打包安裝檔才需要       | https://jrsoftware.org/isdl.php   |

> **Windows 注意**：安裝 Python 時勾選 **「Add Python to PATH」**。
> 安裝後用 `py -3 --version` 確認版本，不要用 `python3`（Windows Store stub）。

---

## 1. Clone 專案

```bash
git clone <你的 repo URL>
cd markdown_viewer
```

---

## 2. 安裝 Python 套件

```bash
py -3 -X utf8 -m pip install -r requirements.lock
```

`requirements.lock` 固定 Windows／Python 3.13 的執行、測試與打包相依版本（含間接相依）。
`requirements.txt` 保留開發用途的最低版本，`requirements-dev.txt` 包含 pytest、pytest-qt、pytest-cov、Ruff、mypy、Pillow 與 PyInstaller。
更新 lock 時在乾淨 Python 3.13 虛擬環境安裝這兩份清單，以 `pip freeze` 產生新 lock，執行完整測試與打包驗證後提交；不要從個人全域環境 freeze。

Windows 同時安裝多版 Python 時先設定 `$env:PY_PYTHON3='3.13'`，再以 `py -3 -X utf8 -c "import sys; print(sys.version)"` 確認。CI 也會斷言版本，避免 launcher 選到較新的次版本；設定依據見 [Python launcher 官方文件](https://docs.python.org/3.13/using/windows.html#customizing-default-python-versions)。

主要執行期套件包含：

```
PySide6>=6.11
markdown-it-py>=3.0
mdit_py_plugins>=0.4
linkify-it-py>=2.0
Pygments>=2.17
pypdfium2>=4.30
pypdf>=5.0
python-pptx>=1.0
python-docx>=1.1
```

> PySide6 內含 QtPdf / QtPdfWidgets（PDF 閱讀）與 QtWebEngine（Markdown 渲染），
> 不需額外安裝。KaTeX 數學字型已離線打包於 `assets/katex/`。

---

## 3. 執行程式（開發模式）

本輪完整測試的命令、預設／WebEngine 兩組數字、跳過原因與封裝證據見 [2026-09-21 基準](docs/upgrades/2026-09-21-test-baseline.md)。

```bash
py -3 main.py
```

帶入 .md 檔案直接開啟：

```bash
py -3 main.py path/to/file.md
```

---

## 4. 重建圖示（選用）

只有替換 `ICON/icon.png` 時才需要執行，用來重新產生 `ICON/icon.ico`。

需額外安裝 Pillow：

```bash
py -3 -m pip install Pillow
py -3 tools/build_icon.py
```

---

## 5. 打包成 .exe（選用）

### 5-1. 安裝 PyInstaller

```bash
py -3 -m pip install pyinstaller
```

### 5-2. 執行打包

```bash
py -3 -m PyInstaller markdown_viewer.spec
```

輸出在 `dist/MarkdownViewer/`。

### 5-3. 製作 Windows 安裝檔（本機手動打包）

1. 安裝 **Inno Setup 6**
2. 用 Inno Setup 開啟 `installer.iss`
3. 按 **Build → Compile**
4. 安裝檔輸出至 `installer_output/MarkdownViewer_Setup_v<版號>.exe`

> 正式發布不需要手動打包，請走下方第 6 節的自動發布流程。

---

## 6. 發布新版本（自動化流程）

發布由 GitHub Actions（`.github/workflows/release.yml`）自動完成。
**單純提升版號不會觸發發布，真正的觸發點是推送 `v*.*.*` 格式的 git tag。**

### 6-1. 提升版號

先把本版說明寫進 `CHANGELOG.md` 的 `## [Unreleased]`，再執行：

```bash
py -3 tools/bump_version.py 1.2.3
py -3 tools/bump_version.py --check
```

此腳本會同步：

- `app/version.py` 的 `VERSION` 與 `RELEASE_NOTES`（預設從 CHANGELOG 條列擷取）
- `installer.iss` 的 `MyAppVersion`
- `CHANGELOG.md`：把 `## [Unreleased]` 提升為 `## [X.Y.Z] - YYYY-MM-DD`，並補回空白的 Unreleased

常用選項：`--dry-run` 只印 diff、`--date YYYY-MM-DD`、`--notes-from keep` 保留原 RELEASE_NOTES、`--allow-downgrade`、`--require-clean`。`--check` 會核對 VERSION、安裝檔版號、CHANGELOG 最新版本標題；在 tag CI 裡也會核對 tag。

### 6-2. 提交並推送

```bash
git add -A
git commit -m "Bump version to 1.2.3"
git push
```

此時 push CI 會執行測試、Ruff 與 mypy；全部通過後才推正式版本 tag。

### 6-3. 打 tag 觸發發布

```bash
git tag v1.2.3
git push origin v1.2.3
```

tag 推上去後，GitHub Actions 會在 `windows-latest` 上自動執行：

1. 先跑 `bump_version.py --check`：tag、VERSION、installer.iss、CHANGELOG 必須一致，否則立刻失敗
2. 安裝 Python 3.13 與 `requirements.lock`，執行一般測試、真實 Chromium、Ruff、mypy
3. 安裝 Inno Setup，重建圖示 → PyInstaller 打包 → 編譯安裝檔（流程不再於 runner 上改寫版號）
4. 產生 `installer_output/SHA256SUMS.txt` 並自我核對，從當版 `RELEASE_NOTES` 寫發布說明（含 SHA-256）
5. 建立 **draft** Release：穩定 tag `vX.Y.Z` 的 `prerelease=false`，RC tag `vX.Y.Z-rc.N` 的 `prerelease=true`；仍須手動轉正式發布
6. 核對已上傳資產與 GitHub digest，並寫入 Job Summary

完成後可在 GitHub Releases 頁面下載 `MarkdownViewer_Setup_v1.2.3.exe` 與 `SHA256SUMS.txt`。

---

## 專案結構

以下按功能分群列代表入口，避免把全部模組逐一列出而再次過時。

| 範圍 | 入口與責任 |
|---|---|
| 啟動與視窗 | `main.py`：日誌、URL scheme、單一實例 IPC；`app/window.py`：Qt 組裝、分頁與編輯協調 |
| 編輯與渲染 | `app/editor.py`、`renderer.py`、`render_service.py`、`md_converter.py`：來源編輯、背景解析與預覽；`wysiwyg_view.py`：Office 影子文件橋接 |
| 分頁與復原 | `app/tab_state.py`、`session_state.py`、`recovery.py`、`recovery_browser.py`；編輯唯一真值仍為分頁的 `QTextDocument` |
| PDF | `app/pdf_flow.py` 協調；`pdf_view.py` 閱讀與畫布；`pdf_notes.py`／`pdf_highlights.py` sidecar；`pdf_annotation_writer.py` 內嵌註解；`pdf_engine.py`／`pdf_structure.py` 以 pypdfium2 與 pypdf 處理目錄、文字與結構 |
| 文件庫與連結 | `app/document_libraries.py`、`file_browser.py`、`global_search.py`、`links.py`、`graph_model.py`／`graph_view.py`；`file_ops.py` 與 `backlink_rename.py` 負責搬移／改名交易 |
| 標籤與屬性 | `app/tag_flow.py`、`tag_index.py`、`doc_tags.py`；`frontmatter_properties.py`／`properties_panel.py` 保守修改 YAML 屬性 |
| 工具流程 | `app/translation_flow.py`、`export_actions.py`、`update_flow.py`；沿用自由函式接收視窗的模式，公開 property 提供共用狀態 |
| 介面與圖表 | `app/theme.py` 共用樣式；`format_commands.py` 格式命令；`mermaid_workspace.py` 與各圖表 model／canvas |
| 離線資源 | `assets/vditor/`、`vditor_host.html`／`vditor_glue.js`、`katex/`、`mermaid.min.js`、預覽 CSS／JS 與 SVG 圖示；不要憑副檔名刪除動態載入資源 |
| 品質與發布 | `tests/`、`pyproject.toml`、`requirements.lock`；`.github/workflows/ci.yml`／`release.yml`；`markdown_viewer.spec`／`installer.iss` |
| 工具與證據 | `tools/`：benchmark、smoke、版號／發布說明工具；`docs/upgrades/`／`docs/audits/`：驗收與仍開放事項；`ICON/`：原始與產生圖示 |

視窗拆分的共享狀態契約見 `translation_flow.py`／`tag_flow.py`／`pdf_flow.py`；WYSIWYG、模式切換與分頁持久化仍維持原有協調，不可把網頁內容改成保存真值。

---

## 常見問題

**Q: `py -3` 找不到指令？**
重新安裝 Python 並勾選「Install launcher for all users」。

**Q: `PySide6` 安裝失敗？**
確認 pip 是最新版：`py -3 -m pip install --upgrade pip`

**Q: 執行時出現 `No module named 'PySide6'`？**
代表 IDE 使用的 Python 與 `py -3` 不同。在 VS Code 按 `Ctrl+Shift+P` → `Python: Select Interpreter`，選與 `py -3` 相同的路徑。

**Q: 圖示在 Windows 沒有更新？**
清除圖示快取：

```bash
ie4uinit.exe -show
```

或重新登出/登入 Windows。


## 1.36 升級的隔離驗收

使用鎖版虛擬環境，避免全域 PySide6 與建置版本不同。每個診斷程序必須先呼叫 `tools.isolated_runtime.install`，再匯入 app／建立視窗；它將所有 QSettings overload 指向自己的 INI，並隔離文件庫、草稿、標籤、搬移 journal 與 WebEngine storage。

Windows 上 `QSettings(org, app)` 不受 `setDefaultFormat(IniFormat)` 保證，僅呼叫 `setPath` 不構成隔離。報告必須記錄 INI 的實際路徑；修改診斷工具後，以 native registry 與持久資料摘要前後一致作獨立驗收。既有較早 benchmark 的隔離聲稱已在 2026-10-22 審查中撤回。

`benchmark_file_switching.py` 的 `--root` 可指向基準來源快照；工具與相依版本保持一致。下列均是離線／暖 OS cache 代理，不能宣稱為實體首幀或冷啟動。

```powershell
.\tmp\upgrade-venv\Scripts\python.exe -X utf8 tools/benchmark_file_switching.py --working-set 10 --repeats 10 --output tmp/switching.json
.\tmp\upgrade-venv\Scripts\python.exe -X utf8 tools/benchmark_library_search.py --files 10000 --repeats 30 --output tmp/library-search.json
.\tmp\upgrade-venv\Scripts\python.exe -X utf8 tools/benchmark_editor_writing.py --repeats 100 --output tmp/editor-writing.json
.\tmp\upgrade-venv\Scripts\python.exe -X utf8 -m PyInstaller --noconfirm --distpath dist/upgrade-20261022 --workpath build/upgrade-20261022 markdown_viewer.spec
.\tmp\upgrade-venv\Scripts\python.exe -X utf8 tools/benchmark_packaged.py --exe dist/upgrade-20261022/MarkdownViewer/MarkdownViewer.exe --working-set 10 --repeats 10 --output tmp/packaged.json
```

`passed` 代表內容、樣本完整性與操作完成；P95／RSS 是否達產品目標須另外檢查。搜尋報告分開列 debounce、worker dispatch 後首筆、端到端首筆與全部結果，不能只取其中最小值。記憶體包含子程序與關閉分頁後數值。

安裝包以 Inno Setup 的 `/DMySourceDir=<絕對路徑>` 指向這一份候選資料夾，使用 `/O<獨立輸出路徑>`；編譯不會驗證系統檔案關聯或覆蓋升級。安裝流程由使用者驗收，實體 IME、DPI、雙螢幕與代表使用者流程依[本輪驗收紀錄](docs/upgrades/2026-10-23-1.36.0-release.md)補驗。
