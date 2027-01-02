# Spec 60: documents issued in the customer's own Word template

Status: v0.1 (2027-01-02), implemented on synthetic samples. Stage 3 of the plan to generate documents from a customer's own template. Builds on [58-template-placeholder-analysis.md](58-template-placeholder-analysis.md) (the placeholder report of a `.docx`), [59-template-fields.md](59-template-fields.md) (template fields), [32-markdown-templates.md](32-markdown-templates.md) (the tag language this one follows) and [02-excel-rendering.md](02-excel-rendering.md) (header sources, byte-deterministic output).

This document is written in English (new documents are English; see `CLAUDE.md`).

## 1. What was found

A document is issued as a workbook (spec 02) and as Markdown (spec 31, 32). Many customers deliver design documents in Word, in their own layout (cover, headers with the document number, numbered headings, tables). Spec 58 reads such a `.docx` and reports its placeholders; nothing can fill it.

## 2. Goal and non-goals

Goal: a set may hold a Word template per document type, `templates/companies/<set>/<TYPE>.docx`: the customer's own document with tags. It is checked when uploaded, filled without a model, and issued with the workbook and the Markdown of every version (`xlsx/`, `md/`, `docx/` in the same commit). The tags can be written into the customer's document by code from a spec 58 report; the person opens that copy, corrects it in Word, previews it filled with a demo document and uploads it.

Non-goals:

- **No new dependency.** The plan offered `docxtpl` (Jinja2); the filler is written on `python-docx`, already a dependency, so nothing new is installed.
- No model: tagging and filling are code. The placeholder report, which may come from the template-analyst agent, is the only model input.
- No diagram pictures in Word (they stay in the workbook and the Markdown), no Word template for the built-in set `default`, no API route or dashboard view.
- A run of a paragraph keeps the format of its first run only (section 3.4).

## 3. The tag language (`rendering/docx_template.py`)

Tags follow the Markdown templates of spec 32:

| Tag | Where | Filled with |
|---|---|---|
| `{{$document.id}}`, `{{$project.company}}` … (the header sources of spec 02), with an optional value map `{{$x\|map}}` | any paragraph or table cell, also the page headers and footers | the value |
| `{{section <key>}}` | alone in a paragraph | the section's body, one paragraph per line, in the tag paragraph's style; `SECTION_EMPTY` when not written |
| `{{#items}}`, `{{#items where="kind=screen"}}`, `{{#revisions}}`, `{{#trace}}`, `{{#questions}}`, `{{#fields}}`, `{{#exclusions}}` | in a cell of a table row | the row once per active item (or list row); the marker is removed; a table without rows left keeps its header |
| the same marker, then `{{/items}}` | each alone in a paragraph | the paragraphs (and tables) between them once per item or list row |
| `{{name}}`, `{{$code}}`, `{{template:<key>}}` … | inside a repeated row or block | the item's field, a derived field, or a template field of the set (spec 59); a list row's field |

### 3.1 Check (`parse_docx_template`)

A template is refused with every problem and its place (`p12`, `p7.r2`, `h1.p1` for a header) when: a tag is unknown where it stands (an item field outside a repeated row or block), a section tag does not stand alone or names a section the type does not have, a repeat source is unknown, a `where` is not `field=value` of an item (or is given to a list), a block is not closed or is closed without opening, a value map is unknown, or `template:<key>` names a key the set does not have. The file itself is refused before parsing when it is not named `.docx`, is larger than 5 MB, is not a zip, carries a `vbaProject.bin` (macros) or cannot be read. The check returns what the template prints as coverage kinds (`header:`, `section:`, `field:`, `list:`), as spec 32 section 4.

### 3.2 Fill (`docx_document`)

The body, then every page header and footer not linked to the previous section, are walked in order. Values are filled everywhere; repeated rows and blocks are copied (`deepcopy` of the XML) per item or list row, filled, and the tag row or the marker paragraphs are removed. Items are the **active** items, as in the workbook and the Markdown.

### 3.3 Byte-deterministic output

The core properties are set from the version (created and modified = the date of the first revision, or 2000-01-01; last modified by = the render context's author; revision = the version; title = `<DOC> v<n>`), and the archive is written again with every entry at 1980-01-01 00:00, in the same order, deflated. Two renders of the same version are the same bytes.

### 3.4 Runs

Word often splits a tag over several runs (spec 58 warns about it). A paragraph that holds a tag is written back as **one run in the format of its first run**: the tag is always found, at the price of a format change inside that one paragraph. A paragraph without a tag is not touched.

## 4. Tagging a customer's document (`library/word.py`, `tag_from_report`)

From a spec 58 report of the same `.docx`, code writes a copy with tags:

- `document_info` → `{{<source>}}`: a key/value cell gets the tag; a paragraph keeps its label up to `:` or `：` and gets the tag after it; a content control's text becomes the tag.
- `existing_field` with `section:<key>` at an instruction paragraph → the paragraph becomes `{{section <key>}}`.
- An empty table (signal `empty_table`) whose header columns are `existing_field` or `new_content` → its first empty row becomes the repeated row: `{{#items}}` in the first cell, `{{<field>}}` or `{{template:<key>}}` per column; the other empty rows are removed.
- Everything else is listed as **skipped** with the reason: `manual` and `fixed_text` are left as they are; an item value outside an empty table needs a repeated row or block and is tagged by hand.

The result names what was tagged and skipped, the problems the check of section 3.1 would report (with the report's `new_content` keys as the set's keys), and whether marker text (〇〇, ＜記入＞) is left. Nothing is written under `templates/` or `projects/`.

## 5. The set and the issue

- `set_word_template(root, set, type, data)`: checked with section 3.1 and the set's template fields; committed as `<TYPE>.docx`. `remove_word_template`. The built-in set is refused. Cloning a set copies its Word templates.
- `resolve_docx(templates_root, set, type)`: the set's template, or none.
- `write_rendered` (spec 19/28, used by `render_to_project`, a switch of set and a re-issue) renders the Word document when the set has a Word template and writes it to `docx/<type>/<DOC>.v<n>.docx` in the same commit as the workbook and the Markdown; every file is rendered before any is written.
- `docx_bytes(store, DOC, templates_root)`: the Word document of a stored version, written nowhere.

## 6. CLI

```
masterba template word set     --company SET --type TYPE --file TEMPLATE.docx
masterba template word show    --company SET --type TYPE          # what it prints
masterba template word remove  --company SET --type TYPE
masterba template word preview --company SET --type TYPE --out FILE.docx   # a demo document
masterba template word tag FILE.docx REPORT.placeholders.json --out TAGGED.docx
masterba export document --project PRJ-### --doc DOC --format docx [--out FILE]
```

`preview` and `tag` refuse an `--out` inside `templates/` or `projects/` of the work tree. `preview` fills every template field with `(<key>)`.

## 7. Layout

```
src/masterba/rendering/docx_template.py   check, fill, deterministic zip, resolve_docx
src/masterba/rendering/project.py         docx_path, docx_bytes, write_rendered
src/masterba/library/word.py              set, remove, tag_from_report
src/masterba/cli_template_word.py
tests/template_values/test_word.py
```

## 8. Acceptance Criteria

- [x] A synthetic template with a header value, a section, a repeated row with a `where` and a template field, a repeated block and a revisions row is read with what it prints, filled with no tag left, the right rows and blocks, and the same bytes twice.
- [x] Every kind of wrong tag of section 3.1 is refused with its place; `.docm`, a file over 5 MB, a non-zip, a file with macros and an unreadable file are refused before parsing.
- [x] A set's Word template is checked on upload, issued with the workbook and the Markdown by `render_to_project`, exported with `--format docx`, shown, previewed and removed; the built-in set has none.
- [x] The spec 58 report of the synthetic Word template becomes tags in a copy: the document-info cell, the empty table as a repeated row with a template field, the stamp left for a person.
- [x] No new dependency; `uv run pytest` (coverage >= 80%), `ruff` and `mypy --strict` pass.
- [ ] (OPEN) A real customer `.docx` from the owner: tags written by code against tags written by hand, and the issued document opened in Word. Recorded in section 9 when it happens.

## 9. Live run record and open points

None yet; every check ran on synthetic documents.

1. **Formats inside a tag paragraph.** If real templates put a bold label and a plain value in one paragraph with a tag, the filler could replace only the runs the tag spans; decide on real templates.
2. **Numbered headings per item.** A block that repeats a heading (`■ {{name}}` as 見出し 2) is supported; Word renumbers it on open. Cross-references and a table of contents are updated by Word, not by MasterBA.
3. **Pictures.** Diagrams (spec 34) could be placed at a `{{diagrams <kind>}}` paragraph; not before a real template asks for it.
