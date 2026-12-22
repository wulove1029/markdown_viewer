# 歡迎使用 Markdown Viewer

本機優先的 Markdown 與研究工作台。開啟筆記後就能閱讀、整理與寫作，不必先登入帳號。

## 三十秒導覽

1. 用 `Ctrl+Shift+O` 跳到任一標題。
2. 摺疊較長的程式碼區塊，複製時不含行號。
3. 在預覽中排序或篩選 Markdown 表格。
4. 懸停註腳，或開啟閱讀聚焦，讓目前段落留在視線中央。

## 流程圖

```mermaid
flowchart LR
    Open[開啟筆記] --> Read[閱讀與跳轉]
    Read --> Research[整理參照]
    Research --> Write[在本機編輯]
    Write --> Export[匯出 PDF 或 HTML]
```

## 研究用表格

| 主題 | 狀態 | 下一步 |
| --- | --- | --- |
| 標題跳轉 | 可用 | 按下 Ctrl+Shift+O |
| 表格排序／篩選 | 可用 | 使用預覽表頭 |
| 註腳 | 可用 | 懸停標記 |
| 程式碼摺疊 | 可用 | 收合較長區塊 |

## 註腳

閱讀時，引用可以留在正在看的句子旁邊。[^workbench]

[^workbench]: 註腳保存在文件裡。懸停標記即可預覽內容，不必離開目前頁面。

## 程式碼區塊

```python
def reading_focus(paragraph: str) -> str:
    """Keep the current paragraph in view while the rest of the page recedes."""
    return paragraph.strip()
```

## 閱讀聚焦與工作台

開啟閱讀聚焦後，目前段落以外的內容會退到背景。搭配大綱、標題跳轉與上方研究表，就能快速複習長筆記。檔案留在本機，不必綁定雲端，也不強制登入。
