APP_NAME = "Markdown Viewer"
VERSION = "1.42.1"

# Shown in the About dialog; update alongside CHANGELOG.md on each release.
RELEASE_NOTES = [
    "修正：開啟 Markdown 檔案不再凍結視窗，未連結提及掃描改在背景執行緒執行，並支援取消與去重。",
    "免費全功能預覽版：Pro 功能目前全部解鎖（ENFORCE_PRO_GATING = False）。",
]

GITHUB_OWNER = "wulove1029"
GITHUB_REPO = "markdown_viewer"
GITHUB_REPOSITORY = f"{GITHUB_OWNER}/{GITHUB_REPO}"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases/latest"
