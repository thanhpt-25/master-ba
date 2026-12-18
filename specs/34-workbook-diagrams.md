# Spec 34 — Diagrams in workbooks

Status: v0.1 (2026-11-30), implemented. Sources: [28-print-ready-workbooks.md](28-print-ready-workbooks.md), [30-sensitive-data-guardrails.md](30-sensitive-data-guardrails.md), [31-markdown-documents.md](31-markdown-documents.md).

## Goal

The design agents draw diagrams (spec 31 part B), but a workbook only lists their Mermaid source on 図一覧, so a customer who reads the Excel deliverable sees no picture. The owner asked on 2026-11-30 for the diagrams to appear in the xlsx. After this spec, each Mermaid diagram is drawn as a picture on the sheet of its kind (画面遷移図, システム構成図・業務フロー, 処理一覧, テーブル定義), sized to print, and 図一覧 keeps the source.

## Non-goals

- No new payload data and no change to the agents: the diagrams are the ones spec 31 part B stores.
- Wireframes (画面イメージ) stay text on 図一覧; they are not Mermaid.
- No diagram service on the network: drawing happens on the machine that renders (spec 30). Sending design content to mermaid.ink, Kroki or a CDN is out.
- No SVG in the workbook: openpyxl writes PNG, and every Excel version shows PNG.

## 1. Renderer (`rendering/diagram_images.py`)

Mermaid is a JavaScript library, so drawing needs a browser engine. Three ways were compared in the container:

| Way | Extra size | Notes |
| --- | --- | --- |
| `@mermaid-js/mermaid-cli` (`mmdc`) | 464 MB of npm packages plus Node and a browser | the standard CLI; most of the size is the bundled React, puppeteer and icon sets |
| Python `playwright` + browser | about 40 MB package plus a browser | a new Python dependency for one feature |
| **headless Chromium CLI + one `mermaid.min.js`** | 1.6 MB (gzip) in the repo plus a browser | no Node, no new Python package; chosen |

The chosen way runs the browser binary once per diagram (`--dump-dom --virtual-time-budget=10000`) on a local HTML page that loads the vendored `mermaid.min.js` (Mermaid 12.4.0, MIT, `rendering/vendor/mermaid.min.js.gz` with its licence). The page renders the source to SVG at its own size (Mermaid otherwise scales it to the window) with a 16-pixel white margin, paints it on a canvas at twice that size, so it prints sharp, and writes the PNG as base64 on `<body>`, or the error Mermaid raised. A browser that does not answer within the time limit (30 seconds) is run once more: a loaded CI runner timed out on a drawing that a second run finished, and a diagram left out of a workbook for that reason is not a result worth keeping. A first try with `--screenshot` and a window of the drawing's size lost the lower part of wide, flat drawings, so the canvas way replaced it.

Mermaid runs with `securityLevel: "strict"`, `deterministicIds: true`, the `neutral` theme (prints well in black and white) and a Japanese font list. The source is put in the page as JSON (`<` escaped), never as script text. Each run has a 30-second timeout and a fresh temporary profile; the page loads nothing from the network (`--disable-background-networking`, and the page has no remote URL).

**Finding the browser.** `MASTERBA_CHROMIUM` (a path, or `off` to turn drawing off); otherwise the first of `chromium`, `chromium-browser`, `google-chrome`, `google-chrome-stable`, `chrome-headless-shell`, `chrome` on `PATH`; otherwise Google Chrome or Chromium in `/Applications` (macOS); otherwise a Playwright browser under `PLAYWRIGHT_BROWSERS_PATH` or its default cache. No browser means no pictures, never an error (section 4).

**Interface.** `DiagramRenderer` is a protocol with `render(source: str) -> bytes | None` (a PNG, or None when the source cannot be drawn). `ChromiumRenderer` is the implementation; `default_renderer()` returns it or None. Tests use a fake.

## 2. Stable bytes: the picture cache

A rendered workbook must stay byte-identical when nothing changed (spec 02, spec 28), and a browser upgrade must not turn every re-render into a new commit. So pictures are content-addressed and committed:

- key: `sha256("mermaid-12.4.0\n" + kind + "\n" + source)`, first 32 hex characters;
- file: `projects/<id>/diagrams/<key>.png`, written next to the workbook and committed in the same commit (`write_rendered` returns it with the xlsx and Markdown paths);
- a picture already in the cache is never drawn again, so re-rendering uses the same bytes whatever browser the machine has, and a machine without a browser still prints every diagram that was drawn once.

`render_bytes` (download, preview of another template set, CLI export) writes nothing: it reads the cache and draws missing pictures in memory.

## 3. Placement (`engine.py`, no I/O)

`RenderContext.images` maps the key to a `DiagramImage` (PNG bytes, pixel width and height read from the PNG header). For each Mermaid diagram with a picture, in stored order:

- **Sheet.** The sheet of its kind as in spec 31 section 6.4 (`preview.DIAGRAM_SHEETS`), found through the template's sheet map. A template without that sheet (a company template) gets the picture on 図一覧 instead, below the source table.
- **Block.** Two rows below the last used row: a bold caption `図<n>　<kind label>：<title>` and a `対象：` line with the display codes of the refs, then the picture anchored at column A of the next row. Rows under the picture are left empty: the next block starts below the rows the picture covers (20 pixels a row).
- **Size.** Displayed at half the PNG size (its CSS size), scaled down to at most the sheet's printed width (or 960 pixels when the sheet is narrower), and further down when it would not fit one A4 landscape page printed one page wide (spec 28): the page height is taken as 0.6 of its width, less the rows above the picture on that page (repeated title rows included). The PNG keeps its full resolution.
- **Row heights.** Before the first picture on a sheet, every row with wrapped text and no height gets an explicit height from its text (lines by column width, as section cells do). LibreOffice places a picture from the saved row heights before rows grow to fit their text, so without this a picture below a table covers its caption.
- **Page breaks.** Each block starts a new printed page, except the first block on a sheet whose only content is the header band and the note (画面遷移図, システム構成図・業務フロー), so a picture never splits across pages.
- **Note.** On a sheet that gets a picture, a cell holding the shell note `（図は別途添付）` or `（画面遷移図は別途添付）` becomes `（下図参照）`.
- **図一覧.** The sheet stays, with the source as fallback and for review. Its note says the pictures are on each sheet when at least one was drawn, and keeps the Markdown note otherwise. A diagram without a picture is listed only there.

A document without diagrams renders byte-identical to before. A document with diagrams but no pictures renders as before this spec.

## 4. Degrading

- No browser, `MASTERBA_CHROMIUM=off`, a timeout, a Mermaid syntax error or a drawing larger than 4,000 × 4,000 CSS pixels: that diagram has no picture and stays on 図一覧 only. A log line says why; the render does not fail.
- The browser runs with its sandbox, except as root or in the container (`MASTERBA_IN_CONTAINER`), where Chromium cannot create one. When a sandboxed run exits with an error (Ubuntu 24.04 refuses the user namespaces the sandbox needs, so Chrome aborts), the same page is run once more without the sandbox: the page is local and loads nothing else.
- `masterba doctor` prints a non-required check `diagrams`: the browser it found, or how to install one (`apt install chromium fonts-noto-cjk`, Google Chrome on macOS, or `MASTERBA_CHROMIUM=/path/to/chrome`).
- Docker: the image installs `chromium` and `fonts-noto-cjk` unless built with `--build-arg DIAGRAMS=0` (about 350 MB smaller, no pictures).
- Tests set `MASTERBA_CHROMIUM=off` by default, so the suite never starts a browser; one test marked `slow` draws a real diagram when a browser is present.

## 5. Sensitive data

The source is already stored content checked by spec 30, and it never leaves the machine: the browser loads a local file and the vendored script only.

## 6. Acceptance criteria

1. A Basic Design with a screen flow, a sequence and a wireframe renders a workbook with the screen flow picture on 画面遷移図, the sequence picture on システム構成図・業務フロー, both captioned, and the wireframe only on 図一覧.
2. A Detail Design places sequence and flow pictures on 処理一覧 and the ER picture on テーブル定義, below the table, each on a new printed page.
3. Rendering twice gives identical bytes; the second render draws nothing (the cache is used).
4. With no renderer, the workbook equals the one without pictures, and a diagram the renderer rejects is left out without failing the render.
5. `render_to_project` commits the PNGs it drew with the workbook; `render_bytes` writes nothing.
6. With a real browser, a sequence diagram with Japanese labels draws a PNG at twice its CSS size.
