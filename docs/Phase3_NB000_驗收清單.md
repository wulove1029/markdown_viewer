# Phase 3 NB000 實機驗收清單（Windows 繁體中文）

> **適用裝置**：NB000（Windows 11，繁體中文系統，觸控板）  
> **適用版本**：Phase 3 Wave 3.5+  
> **更新日期**：2026-12-21  
> **驗收人**：（請填入）  
> 格式：`[ ]` 未驗 → `[x]` 通過 → `[!]` 失敗（附截圖/步驟）

---

## 一、IME 輸入法相容性（注音、倉頡）

> 目標：所有輸入框在 IME 組字期間不截字、不觸發快捷鍵、送字後游標位置正確。

| 編號 | 測試情境 | 相關程式碼 | 驗收條件 | 結果 |
|------|----------|-----------|---------|------|
| I1 | 在 **Source Editor**（`app/editor.py`）以注音輸入中文段落，確認 `commit_input_composition` 在組字結束後才觸發行為 | `app/editor.py`：`commit_input_composition` | 組字中不出現亂字；Enter 送字後滾動位置不跳 | `[ ]` |
| I2 | 在 **Vditor WYSIWYG** 編輯器中以注音／倉頡輸入，確認組字框（候選視窗）不被 JS 層攔截 | `app/wysiwyg_view.py`，vditor IME hooks | 組字中游標不移位；送字後 Markdown 原文正確 | `[ ]` |
| I3 | 在 **尋找／取代列**（`Ctrl+F` / `Ctrl+H`）輸入中文搜尋詞，確認 `_resume_composition_search` 在組字結束後才觸發搜尋 | `app/search_flow.py`：`_resume_composition_search` | 組字中不跳結果；送字後才更新 highlight | `[ ]` |
| I4 | 在 **全域搜尋**（`Ctrl+Shift+F`）輸入中文關鍵字，確認搜尋同 I3 | `app/global_search.py` | 組字中不觸發跨文件搜尋；送字後才列結果 | `[ ]` |
| I5 | 在 **快速開啟**（`Ctrl+P`）與 **命令搜尋**（`Ctrl+Alt+P`）輸入中文，確認候選項目依送字結果篩選 | `app/quick_open.py`、`app/command_palette.py` | 組字中列表不抖動；送字後篩選正確 | `[ ]` |
| I6 | 在 **Mermaid 工作區** (`Ctrl+Shift+M`) 節點標籤輸入中文 | `app/mermaid_workspace.py` | 節點標籤可正確顯示中文；不觸發 Delete/Backspace | `[ ]` |
| I7 | 在 **檔案樹篩選框** 與 **新增筆記對話框** 輸入中文名稱 | `app/file_browser.py`、`app/new_note_dialog.py` | 組字期間篩選框不清空；新筆記名稱正確 | `[ ]` |

---

## 二、高 DPI 顯示（100% / 125% / 150% / 200%）

> 目標：在系統縮放設定 100% / 125% / 150% / 200% 下介面清晰、不截字、無模糊。

| 編號 | 測試情境 | 相關程式碼 | 驗收條件 | 結果 |
|------|----------|-----------|---------|------|
| D1 | 各縮放比例下，工具列圖示、分頁列、側邊欄圖示是否清晰（無模糊像素） | `app/theme.py`：`svg_icon()`；`app/toolbar_utilities.py` | 圖示銳利；`TOOLBAR_HEIGHT` 在 150%+ 下視覺高度正確 | `[ ]` |
| D2 | WebEngine 預覽、WYSIWYG、Mermaid 圖在 150%+ 下文字是否清晰 | `app/renderer.py`：`devicePixelRatio`；`app/wysiwyg_view.py` | 文字清晰，無 1× 模糊退化 | `[ ]` |
| D3 | PDF 匯出時 `devicePixelRatioF()` 是否正確套用（150% 裝置輸出 PDF 解析度應為 2×） | `app/pdf_view.py`：`devicePixelRatioF` | PDF 內嵌圖片解析度 ≥ 150 DPI；文字不鋸齒 | `[ ]` |
| D4 | 設定對話框、匯出對話框在 150%+ 下是否有版面溢出或控件重疊 | `app/settings_dialog.py`；`app/export_actions.py` | 所有輸入框可見；無截字；按鈕可點選 | `[ ]` |
| D5 | IME 候選視窗在 150%+ 下位置是否跟隨游標（不出現在螢幕角落） | Windows IME 候選視窗定位 | 候選框緊跟輸入游標；不超出螢幕邊界 | `[ ]` |

---

## 三、多螢幕混合 DPI

> 目標：在不同 DPI 螢幕間拖曳視窗後，介面可自動調整；二螢幕拔除後不崩潰。

| 編號 | 測試情境 | 相關程式碼 | 驗收條件 | 結果 |
|------|----------|-----------|---------|------|
| M1 | 將主視窗從 100% 螢幕拖曳至 150% / 200% 螢幕，確認介面即時縮放 | `app/window.py`：`changeEvent(QEvent.ScreenChangeInternal)` | 拖曳後圖示與文字縮放正確；無白塊 | `[ ]` |
| M2 | 在 150% 螢幕上以「分頁右鍵 → 移至新視窗」分離視窗，確認新視窗 DPI 正確 | `app/window.py`：`_detach_tab`；`_is_detached` | 分離後新視窗圖示清晰；DPI 與所在螢幕一致 | `[ ]` |
| M3 | 開啟對話框（設定、匯出）時，對話框應在父視窗所在螢幕顯示，且縮放正確 | `app/settings_dialog.py`；`app/export_actions.py` | 對話框在父螢幕居中；不跳到另一螢幕 | `[ ]` |
| M4 | 拔除 150% 二螢幕後，原本在二螢幕的視窗應自動移至主螢幕且不崩潰 | Qt `QScreen::availableGeometryChanged` 訊號處理 | 視窗可見且正常使用；無 crash/白畫面 | `[ ]` |
| M5 | 開啟比較窗格（`Ctrl+\`）後，拖曳至混合 DPI 環境，確認分隔線與焦點環清晰 | `app/window.py`：`_toggle_compare_pane` | 分隔線可拖曳；2px 焦點環在兩螢幕皆可見 | `[ ]` |

---

## 四、Phase 3 功能實機抽檢

### Wave 3.0 — UI 語系切換

| 編號 | 測試情境 | 相關設定 | 驗收條件 | 結果 |
|------|----------|---------|---------|------|
| W30-1 | 設定 → `ui_language = zh-TW`，重啟後所有選單、工具提示顯示繁體中文 | QSettings `ui_language` | 無英文殘字 | `[ ]` |
| W30-2 | 設定 → `ui_language = en`，重啟後所有選單、工具提示顯示英文 | QSettings `ui_language` | 無中文殘字 | `[ ]` |

### Wave 3.1 — 可攜式單檔 HTML 匯出

| 編號 | 測試情境 | 相關程式碼 | 驗收條件 | 結果 |
|------|----------|-----------|---------|------|
| W31-1 | 匯出含圖片與 Mermaid 的 Markdown 為單檔 HTML，在無網路瀏覽器開啟 | `app/html_portable_export.py` | 圖片顯示；Mermaid 圖渲染；無外部請求 | `[ ]` |
| W31-2 | 匯出檔案大小 < 10 MB（典型文件） | — | 檔案可信件夾傳送 | `[ ]` |

### Wave 3.2 — `markdownviewer://` Tangram 往返

| 編號 | 測試情境 | 相關程式碼 | 驗收條件 | 結果 |
|------|----------|-----------|---------|------|
| W32-1 | 在 Tangram 貼上 `markdownviewer://open?path=…`，確認 app 開啟對應文件並分頁 | `app/url_protocol.py`、`app/url_schemes.py` | 文件正確載入；已開啟則切換分頁不重開 | `[ ]` |
| W32-2 | 連結中含中文路徑（URL encode），確認解碼正確 | `app/url_protocol.py`：URL decode | 路徑解碼正確；文件可開啟 | `[ ]` |

### Wave 3.3 — 並排比較窗格

| 編號 | 測試情境 | 相關程式碼 | 驗收條件 | 結果 |
|------|----------|-----------|---------|------|
| W33-1 | `Ctrl+\` 開啟比較窗格；再按一次關閉 | `app/window.py`：`_toggle_compare_pane` | 窗格開／關正常；狀態列有提示 | `[ ]` |
| W33-2 | `F6` 在主文件區與比較窗格間切換鍵盤焦點 | `app/window.py`：`_focus_toggle_compare_pane` | 焦點環移動；Tab 鍵可在窗格內操作 | `[ ]` |
| W33-3 | 比較窗格與主文件區同步捲動（若已實作） | — | 捲動位置對齊；無閃爍 | `[ ]` |

### Wave 3.4 — 跨文件全域取代

| 編號 | 測試情境 | 相關程式碼 | 驗收條件 | 結果 |
|------|----------|-----------|---------|------|
| W34-1 | `Ctrl+Shift+H` 開啟全域取代面板，輸入詞彙後執行取代 | `app/window.py`：`_open_global_replace`；`app/global_search.py` | 跨文件取代成功；受影響檔案更新 | `[ ]` |
| W34-2 | 取代前備份建立正確，可還原 | `app/recovery.py` / 備份機制 | `Ctrl+Z` 或備份還原後原文恢復 | `[ ]` |

### Wave 3.5 — 鍵盤導覽與無障礙

| 編號 | 測試情境 | 相關程式碼 | 驗收條件 | 結果 |
|------|----------|-----------|---------|------|
| W35-1 | 鍵盤 Tab 鍵循環：側邊欄篩選框 → 檔案樹 → 分頁列 → 編輯區（不卡住） | `app/accessibility.py`：`apply_main_window_tab_order` | Tab 可到達每個區域；Shift+Tab 反向 | `[ ]` |
| W35-2 | 開啟命令搜尋（`Ctrl+Alt+P`）後按 `Esc`，焦點回到開啟前的元件 | `app/accessibility.py`：`FocusTrap` | 焦點還原；不停在命令搜尋 | `[ ]` |
| W35-3 | 開啟快捷鍵對話框後按 `Esc`，焦點回到開啟前的元件 | `app/accessibility.py`：`FocusTrap` | 焦點還原 | `[ ]` |
| W35-4 | 以 **Windows Narrator** 朗讀工具列圖示按鈕，確認 `accessibleName` 被朗讀 | `app/accessibility.py`：`set_accessible_names_main_window` | Narrator 朗讀「收合側邊欄」等正確名稱 | `[ ]` |
| W35-5 | 以 **Accessibility Insights for Windows** 掃描主視窗，確認 Bounding Box 和 Name 完整 | — | 無 "Name is empty" 警告於工具列圖示 | `[ ]` |
| W35-6 | 在深色主題下確認工具列、側邊欄文字 WCAG AA 對比（≥ 4.5:1）以色差計量 | `app/theme.py`：`DARK` | 主文字 / 背景對比 ≥ 4.5:1 | `[ ]` |
| W35-7 | 在淺色主題下確認同上 | `app/theme.py`：`LIGHT` | 主文字 / 背景對比 ≥ 4.5:1 | `[ ]` |
| W35-8 | 鍵盤焦點環在淺色／深色主題下皆清晰可見（目標 2px，且顏色符合對比） | `app/theme.py`：`FOCUS_BORDER` | 焦點環 ≥ 2px；與背景對比 ≥ 3:1 | `[ ]` |

---

## 五、驗收紀錄欄

| 項目 | 通過數 | 失敗數 | 備註 |
|------|-------|-------|------|
| IME（I1–I7） | — | — | |
| 高 DPI（D1–D5） | — | — | |
| 多螢幕（M1–M5） | — | — | |
| Wave 3.0（W30-1–2） | — | — | |
| Wave 3.1（W31-1–2） | — | — | |
| Wave 3.2（W32-1–2） | — | — | |
| Wave 3.3（W33-1–3） | — | — | |
| Wave 3.4（W34-1–2） | — | — | |
| Wave 3.5（W35-1–8） | — | — | |
| **總計** | — | — | |

### 失敗項目記錄

> 格式：`[編號] 步驟 → 預期 → 實際 → 截圖路徑`

（無）

---

*本清單由 Wave 3.5 自動生成，請結合實機測試後填寫結果欄。*
