APP_NAME = "Markdown Viewer"
VERSION = "1.41.1"

# Shown in the About dialog; update alongside CHANGELOG.md on each release.
RELEASE_NOTES = [
    "可將文件匯出成離線也能開啟的單檔 HTML，並可與 Tangram 互相複製、開啟連結。",
    "右側可開啟唯讀對照視窗（Ctrl+\\、F6）；跨文件取代（Ctrl+Shift+H）會先預覽，並能從備份還原。",
    "鍵盤導覽與無障礙：整理 Tab 動線、提高對比度與焦點框，並避免同一範圍內的快捷鍵互相衝突。",
    "大型 PDF 再次翻頁時渲染更快；介面語言可跟隨系統，或選繁體中文／English。",
    "DeepL 金鑰在 Windows 以 DPAPI 加密；匯出擋下 SSRF 與 UNC，預覽與 Mermaid 加強隔離。",
    "發布流程會附上 SHA256SUMS.txt，並在打包前自動核對 tag 與版號是否一致。",
]

GITHUB_OWNER = "wulove1029"
GITHUB_REPO = "markdown_viewer"
GITHUB_REPOSITORY = f"{GITHUB_OWNER}/{GITHUB_REPO}"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases/latest"
