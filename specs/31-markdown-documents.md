# Spec 31 — Markdown documents

Status: v0.2 (2026-11-30), part A implemented, part B implemented. Sources: [02-excel-rendering.md](02-excel-rendering.md), [27-sier-default-templates.md](27-sier-default-templates.md), [28-print-ready-workbooks.md](28-print-ready-workbooks.md).

## Goal

Every stored document can also be read and handed over as Markdown, next to the Excel workbook. Markdown is the better format for diagrams (Mermaid sequence diagrams, flowcharts, screen flows), for prototypes and for review in git, wiki or editor tools (GitHub, GitLab, Backlog, VS Code, Obsidian). The owner asked for it on 2026-11-30.

The work is split like spec 27:

- **Part A (this version):** a deterministic Markdown rendering of the existing content, with a Mermaid trace diagram built from the stored trace links. No LLM, no new payload data.
- **Part B:** the design agents write diagrams themselves (section 6). The owner chose to do it in a second PR (2026-11-30).

## Non-goals (part A)

- Excel stays the deliverable of record; nothing about the workbooks changes.
- Markdown files are not committed. They are rendered on request, like the registers of spec 27 and the xlsx download of spec 28 section 4. The JSON content in git already is the reviewable source.
- No company template for Markdown: the layout is the default layout of spec 27 (the same one the dashboard preview shows), whatever template set the project uses.
- No diagram content the store does not hold. 画面遷移図 and システム構成図・業務フロー keep their "attached separately" note until part B.

## 1. Layout (`rendering/markdown.py`, no LLM)

`markdown_document(doc, content, context)` returns UTF-8 text built from `preview_sheets` (spec 19 section 14), so the Markdown, the preview and the default workbook show the same sheets, columns and text:

1. YAML front matter: `document`, `type`, `version`, `status`, `title`.
2. `# <document title>` (業務要件定義書, ...), then the cover rows as a two-column table (項目 / 内容).
3. One `##` heading per sheet, in workbook order (改訂履歴, 目次, content sheets, tail sheet):
   - table sheet: the sheet note as a quote, then a GitHub-flavoured Markdown table with the columns that have a field (hand-entry columns such as 判定 and 実施日 are left out, as in the preview); no rows prints `（該当する項目はありません。）`;
   - section sheet: the body as paragraphs (or the "not stated in the input" line), then `**出典**` and one bullet per source;
   - note sheet (画面遷移図, システム構成図・業務フロー): the note as a quote;
   - 消化状況: the counts of the preview (every case is 未実施 in a stored document).
4. トレーサビリティ: after its table, a Mermaid flowchart (section 2).

Escaping: in table cells `|` becomes `\|` and a line break becomes `<br>`; everywhere `<` and `>` become `&lt;` and `&gt;`, so stored text never becomes raw HTML. Output is deterministic: the same stored version and store state give the same bytes.

## 2. Trace diagram (Mermaid)

The トレーサビリティ section ends with a fenced `mermaid` block, `flowchart LR`, drawn from the same `TraceRow`s as the table:

- three subgraphs: 上流 (upstream ends), the document title (its active items), 下流 (downstream ends); a subgraph without nodes is left out;
- a node per item or reference, labelled with its display code (REQ id, test case id, `SCR-0012`, ...) and its name, cut to 30 characters; a reference the store has no code for prints as itself;
- an edge `upstream --> item` and `item --> downstream` for every link end, each once;
- node ids are `n1`, `n2`, ... in order of first appearance; labels are quoted and `"`, `<`, `>` are written as Mermaid entities (`#quot;`, `#lt;`, `#gt;`);
- more than 200 edges, or no edge at all: no diagram, and a line says why (the table stays).

`RenderContext.codes` (item ref or REQ id to display code, over the latest documents, `history.item_codes`) supplies the codes of the link ends.

## 3. Access

- Library: `rendering.render_markdown(store, doc_id, version=None) -> str` (same `build_context` as the workbook).
- CLI: `masterba export document --project P --doc DOC-BRD-0001 [--version N] [--format md|xlsx] [--out FILE]`; the default format is `xlsx` (the workbook as it renders now, `render_bytes`), the default file is `<DOC_ID>.v<n>.md` or `.xlsx`. The register exports are unchanged.
- API: `GET /api/projects/{pid}/documents/{doc_id}/markdown?version=N` (viewer), `text/markdown; charset=utf-8`, attachment `<DOC_ID>.v<n>.md`; 404 for an unknown document or version. Nothing is written.
- Dashboard: the document preview header gets a `Markdown` download button next to `Excel`.

## 4. Acceptance criteria

1. The Markdown of every document type has one `##` heading per sheet of its default workbook, in the same order, after the cover.
2. Table cells holding `|`, line breaks or `<script>` come out escaped; the text is otherwise the preview text.
3. A document with trace links ends its トレーサビリティ section with a `mermaid` flowchart whose edges are exactly the link ends of the table; a document without links prints no diagram.
4. Rendering the same version twice gives identical text; the download and the CLI write no commit.
5. The API answers 404 for an unknown version, and a viewer can download.

## 5. Sensitive data

The Markdown holds the same text as the workbook, so spec 30 applies unchanged (stored content is checked when it enters the system, not at export).

## 6. Part B: diagrams written by the design agents

### 6.1 Data (`models/payloads.py`)

```python
class DiagramKind(StrEnum):  # models/enums.py
    SEQUENCE = "sequence"        # シーケンス図 (Mermaid sequenceDiagram)
    SCREEN_FLOW = "screen_flow"  # 画面遷移図 (Mermaid stateDiagram-v2 or flowchart)
    ER = "er"                    # ER図 (Mermaid erDiagram)
    SYSTEM = "system"            # システム構成図 / 業務フロー (Mermaid flowchart)
    FLOW = "flow"                # 処理フロー (Mermaid flowchart)
    WIREFRAME = "wireframe"      # 画面イメージ: a plain-text screen layout, not Mermaid

class DocumentDiagram(FrozenModel):
    kind: DiagramKind
    title: str                   # min length 1
    source: str                  # Mermaid source, or the text layout of a wireframe
    refs: list[ItemRef]          # min length 1: items of this document the diagram draws
```

`BasicDesignContent.diagrams` and `DetailDesignContent.diagrams` (default empty, so stored documents stay valid). Kinds per document (`DIAGRAMS_BY_TYPE`): Basic Design `screen_flow`, `sequence`, `er`, `system`, `wireframe`; Detail Design `sequence`, `flow`, `er`. Diagrams are not items: no id, no trace link, no ID Stability Rule.

### 6.2 Drafts and gate (`agents/diagrams.py`, no LLM)

`BasicDesignDraft.diagrams` and `DetailDesignDraft.diagrams` hold `DraftDiagram`s with the same fields; `refs` use the draft's item numbering (`DOC-BASIC_DESIGN-0001#item.3`), which is the numbering the pipeline stores. `validate_diagrams` sends a draft back when:

- the kind is not allowed for the document, or there are more than 20 diagrams, or two share a title;
- a ref is not an item of the draft, or a `screen_flow` / `wireframe` refers to no `screen` item (Basic Design);
- the source is longer than 6,000 characters, holds a code fence, or (Mermaid kinds) its first line that is not a `%%` comment does not start with the kind's header: `sequenceDiagram`; `stateDiagram-v2` or `flowchart` for `screen_flow`; `erDiagram`; `flowchart` or `graph` for `system` and `flow`;
- the source carries a Mermaid directive (`%%{`), an interaction line (`click `) or `<script` (a diagram is data, never behaviour);
- the title is not in the document language.

A missing diagram is allowed, as for sections: better none than an invented one. The designer and QA see the diagrams in the draft view (`diagrams_view`), so QA can raise issues about them under the existing checklists.

### 6.3 Prompts

`agents/basic-design.md`: one `screen_flow` over the screens when there are at least two, one `sequence` per interface (and per function that calls one), an `er` when there are at least two data entities and the SRS states how they relate, and one `wireframe` per screen (fields as `[ name ]`, buttons as `( label )`, one line per row). `agents/detail-design.md`: a `sequence` per API and a `flow` per processing step whose spec has branches, an `er` over the db tables. Both: draw only elements and messages the items state, label participants with the item names, refs list every item drawn.

### 6.4 Output

- Markdown (and the preview JSON, `sheets[].diagrams`): each diagram under the sheet of its kind, as `### <title>`, a 対象 line with the display codes of its refs, then a `mermaid` fence (`text` for a wireframe). Basic Design: `screen_flow` → 画面遷移図, `wireframe` → 画面一覧, `sequence` / `er` / `system` → システム構成図・業務フロー. Detail Design: `sequence` / `flow` → 処理一覧, `er` → テーブル定義. A note sheet that has diagrams no longer prints its "attached separately" note.
- Dashboard: the preview shows each diagram's title, refs and source as code (no Mermaid script in the browser; the CSP stays as it is).
- Excel: a document with diagrams gets a last sheet 図一覧 (No., 種類, 図名, 対象, 記述) holding the source, with the note that the diagrams are drawn in the Markdown version. A document without diagrams renders byte-identical to before.

### 6.5 Change propagation

A revision patch changes items only; diagrams are kept as they are, like sections (spec 19 part 2). A diagram whose refs include a removed item still prints; redrawing diagrams on a DR is left for later.

### 6.6 Acceptance criteria (part B)

1. A Basic Design draft with a valid sequence, screen flow and wireframe is stored with its diagrams; the Markdown prints them in 画面一覧, 画面遷移図 and システム構成図・業務フロー.
2. Each gate rule of 6.2 sends a draft back with a reason naming the diagram.
3. Stored documents without `diagrams` load, render and print as before (byte-identical workbook).
4. A workbook with diagrams ends with 図一覧 holding each source.
