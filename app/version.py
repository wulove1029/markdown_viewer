APP_NAME = "Markdown Viewer"
VERSION = "1.42.0"

# Shown in the About dialog; update alongside CHANGELOG.md on each release.
RELEASE_NOTES = [
    "免費全功能預覽版：Pro 功能目前全部解鎖（ENFORCE_PRO_GATING = False）。",
    "閱讀增強：章節摺疊、懸停預覽、朗讀、仿生閱讀、閱讀清單、書籤與 Portal 參照。",
    "PDF 閱讀升級：夜間模式、閱讀尺、縮圖側欄、雙頁、旋轉、裁邊與智慧跳轉。",
    "PDF 引擎改用 pypdfium2、pypdf 與 QtPdf，移除採 AGPL 授權的 PyMuPDF。",
    "新增中英雙語 EULA 與第三方授權全文，以及「關於」與「管理 Pro 授權」對話框。",
    "首次啟動會依系統語系選擇繁體中文或 English，並開啟對應語言的歡迎導覽。",
    "修正淺色主題下的選單黑底問題；移除 AI Agents 面板與 Agent Watchdog 監看。",
    "穩定與安全：授權操作改在背景執行，歡迎檔不覆寫既有檔案或符號連結。",
]

GITHUB_OWNER = "wulove1029"
GITHUB_REPO = "markdown_viewer"
GITHUB_REPOSITORY = f"{GITHUB_OWNER}/{GITHUB_REPO}"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases/latest"
