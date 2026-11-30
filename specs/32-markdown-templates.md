# Spec 32 — Markdown templates

Status: v0.1 (2026-11-30), phase 1. Sources: [31-markdown-documents.md](31-markdown-documents.md), [02-excel-rendering.md](02-excel-rendering.md), [29-template-library.md](29-template-library.md).

## Goal

The Markdown version of a document follows a template, like the workbook does: a built-in default set, company sets next to the Excel templates, the same library (pick, share, clone, switch), a coverage report and a preview. The owner asked for "the whole Markdown template system, like Excel" on 2026-11-30.

## Non-goals (phase 1)

- Making a Markdown template from a sample Markdown document with a model (the counterpart of spec 09 calibration). Phase 2.
- Loops, conditions or expressions in templates. A template is Markdown with placeholders (section 1); nothing in it runs.
- A separate template choice per format: a project uses one set, and the set may hold Excel templates, Markdown templates or both. A type without a template in the set falls back to the built-in one, per format.

## 1. Template format (`templates/<set>/<TYPE>.md`)

A Markdown template is a UTF-8 Markdown file. It reads as an ordinary Markdown document, so it can be written and previewed in any editor. Four kinds of placeholders are allowed.

### 1.1 Values: `{{$source}}` or `{{$source|map}}`

Anywhere outside a row block. `$source` is a header source of spec 02 (`$document.id`, `$document.title`, `$document.version_label`, `$document.status`, `$document.created_on`, `$document.approver`, `$project.name`, `$project.company`...) or `$cases.count` (the active test cases, for 消化状況). `map` is a value map of the default catalog (`doc_status`, `level`, `scope`, `question_status`). A missing value prints as nothing.

### 1.2 Rows: a repeated block

```markdown
<!-- rows items where="kind=functional" empty="（該当する項目はありません。）" -->
| 要件ID | 要求内容 | 受入基準 |
| --- | --- | --- |
| {{requirement_id}} | {{statement}} | {{acceptance_hint}} |
<!-- /rows -->
```

- The source is `items` (the active items of the document, filtered by `where="field=value,..."`) or a list source of spec 19 and 27: `$revisions`, `$trace`, `$questions`, `$exclusions`.
- The last non-empty line of the block is the row line, printed once per row with `{{field}}` or `{{field|map}}` filled. `field` is a field of the item or list row, or a derived field (`$code`, `$verifies_name`). The lines before it print once, before the first row.
- With no rows, only `empty` prints (nothing when it is not given).
- In a row line that starts with `|` a value is escaped as a table cell (`|` as `\|`, line break as `<br>`); elsewhere a line break becomes `<br>`.

### 1.3 Blocks: one directive on its own line

- `{{section <key>}}`: the body of the section (line breaks kept), or the "not stated in the input" line of spec 19.
- `{{sources <key>}}`: `**出典**` and one bullet per source; nothing when the section has none.
- `{{diagrams <kind>[,<kind>...] empty="..."}}`: the agent-drawn diagrams of those kinds (spec 31 section 6), each as heading, 対象 line and fence; `empty` (for example `> （画面遷移図は別途添付）`) when there is none.
- `{{trace_diagram}}`: the Mermaid trace flowchart of spec 31 section 2 under `### トレース関連図`, or the line saying why there is none.

### 1.4 Safety and validation

Every value is text: `<` and `>` become `&lt;` and `&gt;`, so stored content never becomes HTML, and a diagram source goes inside a fence longer than any backtick run in it. A template is checked when it is loaded and when it is uploaded (`load_markdown_template`): an unknown source, field, map, section key, diagram kind or directive, a `where` key that is not an item field, an unclosed or nested row block, or a file over 200 kB is refused with the line number. Rendering is deterministic.

## 2. The built-in set

`rendering/md_shells.py` writes `templates/default/<TYPE>.md` for the eight types from the catalog of spec 27 (`python -m masterba.rendering.md_shells`); a test fails when the committed files drift. The default templates print what spec 31 prints: front matter, cover table, one `##` per sheet in workbook order with the same columns (no hand-entry columns), 目次 as a fixed table, the trace diagram after トレーサビリティ and the diagrams of spec 31 section 6.4 under their sheets. `rendering/markdown.py` renders any template; `markdown_document` renders with a given template, and the default template gives the spec 31 output.

## 3. Company sets

- A set may hold `<TYPE>.md` next to its Excel files. `resolve_markdown_template(templates_root, company_id, doc_type)` returns the set's template when the file exists and the built-in one otherwise. An uploaded Markdown template needs no confirmation: it is written by a person, not calibrated, and is validated on upload.
- Upload and removal are actions on the set and are committed: `template(<set>): markdown <TYPE>` and `template(<set>): remove markdown <TYPE>`. Only a manager of the set (spec 29 section 1.2) may change it. The built-in set cannot be changed.
- A clone copies the Markdown templates too.

## 4. Library

- **Set listing:** each set lists `markdown`: the types it has a Markdown template for.
- **Coverage:** `library.coverage` also reports `markdown`: per type it compares a set's Markdown template with the built-in one by data kind: `header:<source>`, `field:<name>`, `list:<source>`, `section:<key>` (as for Excel), plus `diagram:<kind>` and `trace_diagram`. A type without a Markdown template in the set is `fallback`. The project settings show the Markdown report under the Excel one; a switch with Markdown gaps needs the same `accept_gaps` confirmation.
- **Preview:** `GET /api/projects/{pid}/template/preview/{doc_id}.md?set=<set>` renders a project document with a visible set and writes nothing.
- **Issued versions:** `render_to_project` writes `md/<type>/<DOC_ID>.v<n>.md` next to the workbook in the same commit. The Markdown download serves the committed file for an `approved` or `superseded` version, so a template switch never changes an issued document (spec 29 section 5.1); a re-issue renders both formats again. Draft and in-review versions render on request, as before.

## 5. Interfaces

- API (manager of the set; read: anyone who sees it):
  - `GET /api/templates/{company}/{doc_type}/markdown`: the template text the set uses for that type, with `source` (`set` or `builtin`).
  - `PUT /api/templates/{company}/{doc_type}/markdown` (file upload, `.md`, up to 200 kB): validated, committed; 400 with the problems on a bad template. Audit `template.markdown`.
  - `DELETE /api/templates/{company}/{doc_type}/markdown`: back to the built-in template. Audit `template.markdown`.
- CLI: `masterba template markdown show|set|remove --company C --type BRD [--file f.md]`.
- Dashboard, Templates page: per set and type a Markdown cell (自社 / 標準) with download, upload (managers) and remove; the project settings coverage lists Markdown under Excel; the Documents preview links the Markdown download (unchanged).

## 6. Acceptance criteria

1. The built-in Markdown templates render every document type with one `##` per sheet in workbook order, the trace diagram and the agent diagrams, as spec 31 describes.
2. A company set with its own BRD template renders the BRD with it and every other type with the built-in template.
3. Each validation rule of 1.4 refuses a template with the line number; a refused upload changes nothing.
4. The coverage report of a set whose template leaves out a column, a section or a diagram kind lists exactly those as dropped.
5. An approved version downloads the committed Markdown after a template switch; a draft renders with the new set.
6. A user who does not manage a set cannot upload or remove its Markdown templates (403); one who cannot see it gets 404.

## 7. Phase 2 (proposed)

Calibrate a Markdown template from a customer's sample Markdown document with a model, gated by the validation of 1.4 and confirmed by a person, as spec 09 does for workbooks.
