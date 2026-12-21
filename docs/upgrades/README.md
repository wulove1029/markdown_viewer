# 升級紀錄

本目錄保存升級計畫、實作紀錄與驗收說明。根目錄的 `.md` 檔留在 `main`，既有文件連結維持可用。

## 歷史證據資料夾已歸檔

下列 `evidence-*` 目錄已從 `main` 的 HEAD 移除，完整內容保留在歸檔分支
[`archive/upgrades-evidence`](https://github.com/wulove1029/markdown_viewer/tree/archive/upgrades-evidence)。
該分支指向移除前的 `main` 提交
[`1d8b3b5bd839f217b6e542c52a21ed0dcb3326cf`](https://github.com/wulove1029/markdown_viewer/commit/1d8b3b5bd839f217b6e542c52a21ed0dcb3326cf)
（`1d8b3b5`）。git history 未改寫。

| 目錄 | 內容 |
|---|---|
| `evidence-2026-09-08/` | 2026-09-08 升級、復原、搬移與發布證據 |
| `evidence-2026-09-16/` | 2026-09-16 PDF 手形工具與 1.33.0 發布證據 |
| `evidence-2026-09-16-session/` | 工作階段還原與 1.33.1 發布證據 |
| `evidence-2026-10-15-file-open-implementation/` | 開檔實作與獨立驗收證據 |
| `evidence-20261022/` | 2026-10-22／23 效能、打包與發布就緒證據 |

本目錄根層的升級 `.md` 仍可能寫到上述相對路徑（例如 `evidence-20261022/...`）。那些檔案請到歸檔分支的同一路徑讀取：

```text
git fetch origin archive/upgrades-evidence
git show archive/upgrades-evidence:docs/upgrades/evidence-20261022/build-manifest.json
```

或在 GitHub 開啟：
https://github.com/wulove1029/markdown_viewer/tree/archive/upgrades-evidence/docs/upgrades

根層另有 `recovery-independent-probe.json`，不屬於 `evidence-*` 目錄，仍留在 `main`。
