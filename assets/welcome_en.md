# Welcome to Markdown Viewer

A local-first Markdown and research workbench. Open a note, stay on this machine, and move from reading to writing without an account.

## Thirty-second tour

1. Jump to any heading with `Ctrl+Shift+O`.
2. Collapse long fenced code, then copy it without line numbers.
3. Sort or filter a Markdown table in the preview.
4. Hover a footnote, or switch on reading focus when you want the paragraph to stay put.

## Flowchart

```mermaid
flowchart LR
    Open[Open a note] --> Read[Read and jump]
    Read --> Research[Collect references]
    Research --> Write[Edit locally]
    Write --> Export[Export PDF or HTML]
```

## Research table

| Topic | Status | Next step |
| --- | --- | --- |
| Heading jump | Ready | Press Ctrl+Shift+O |
| Table sort / filter | Ready | Use the preview header |
| Footnotes | Ready | Hover the marker |
| Code folding | Ready | Collapse a long fence |

## Footnotes

Markdown Viewer keeps citations close to the sentence you are reading.[^workbench]

[^workbench]: Footnotes stay in the document. Hover the marker to preview the note without leaving the page.

## Code block

```python
def reading_focus(paragraph: str) -> str:
    """Keep the current paragraph in view while the rest of the page recedes."""
    return paragraph.strip()
```

## Reading focus and the workbench

Use reading focus to dim everything except the current passage. Pair it with the outline, heading jump, and the research table above when you are reviewing a long note. Everything stays on disk: no cloud lock-in, no required sign-in.
