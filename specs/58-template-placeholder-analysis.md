# Spec 58: read a customer's template and report the placeholders it asks for

Status: v0.1 (2027-01-01), implemented on synthetic samples. Stage 1 of the plan to generate documents from a customer's own template (Word or Excel). Builds on [09-template-calibration.md](09-template-calibration.md) (profile and heuristic of an Excel sample), [30-sensitive-data-guardrails.md](30-sensitive-data-guardrails.md) (masking before a model call) and [19-deliverable-fit.md](19-deliverable-fit.md) part 2 (document sections). Direction of the owner: read and report first, decide on a change of the content model only from what real templates ask for.

This document is written in English (new documents are English; see `CLAUDE.md`).

## 1. What was found

Calibration (spec 09) maps the columns of an Excel sample to the item fields MasterBA already writes; a column with no such field is listed as *unmapped* and then dropped. Word templates are not read at all (a `.docx` is only an intake or knowledge file). So when a customer's template asks for something MasterBA does not write (a column 画面遷移条件, a section 運用上の注意, a box for an approval stamp), nobody sees it until the rendered document is compared with the template by hand.

**What is missing.** A step that reads a template, finds every place a value is expected, and says for each one whether MasterBA already has it, whether a person fills it, or whether it is new content. The count of new content per template decides whether the content model must grow (stage 2 of the plan) or the renderer is enough.

## 2. Goal and non-goals

Goal: `masterba template analyze FILE --type TYPE` reads an `.xlsx` or `.docx` template and writes a placeholder report (JSON and Markdown). Without a model the report is built by code; with `--model` an agent classifies the candidates and its answer replaces the code's when it passes the gate.

Non-goals:

- No change to the content models, the writer agents, the renderer, the template sets or any confirmed template. Nothing is written under `templates/` or `projects/` and nothing is committed.
- No API route and no dashboard view in this stage.
- No rendering into a Word template (stage 3) and no new Excel renderer features (stage 4).
- No real customer template in the repository: the tests use synthetic samples built in code (`tests/calibration_samples.py`). Real templates stay outside the public repository; the live run is recorded in section 10.

## 3. Models (`masterba.calibration.placeholders.models`)

```python
class PlaceholderKind(StrEnum):
    EXISTING_FIELD = "existing_field"  # an item field of the type, or a document section
    DOCUMENT_INFO = "document_info"  # a header source of spec 02 ($document.id, $project.name ...)
    MANUAL = "manual"  # filled by a person on paper or in the file (stamp, signature)
    NEW_CONTENT = "new_content"  # content MasterBA does not write yet
    FIXED_TEXT = "fixed_text"  # guidance or boilerplate, not a place for a value


class Signal(StrEnum):  # why code picked a place; the value is the name in lower case
    UNMAPPED_COLUMN = "unmapped_column"
    EMPTY_VALUE_CELL = "empty_value_cell"
    FILL_COLOR = "fill_color"
    MARKER_TEXT = "marker_text"
    EXPLICIT_TAG = "explicit_tag"
    CONTENT_CONTROL = "content_control"
    HIGHLIGHTED_RUN = "highlighted_run"
    EMPTY_TABLE = "empty_table"
    INSTRUCTION_PARAGRAPH = "instruction_paragraph"


class PlaceholderCandidate(FrozenModel):
    id: str  # C-001, in the order found
    location: str  # Excel: "要件一覧!F4"; Word: "p12", "t2.r1.c3", "sdt1"
    label: str  # the header, the label left of or above it, or the heading
    sample: str  # text found there (at most 200 characters)
    signals: list[Signal]
    context: str  # Word: the heading path; Excel: the sheet


class PlaceholderClass(FrozenModel):
    candidate: str  # a candidate id
    kind: PlaceholderKind
    field: str | None  # existing_field: an item field, or "section:<key>"
    source: str | None  # document_info: a header source
    proposed_key: str | None  # new_content: snake_case, unique in the report
    value_type: Literal["text", "choice", "date", "number"] | None  # new_content
    required: bool | None  # new_content
    reason: str


class Classification(FrozenModel):  # the agent's tool input
    classes: list[PlaceholderClass]
    notes: list[str]


class PlaceholderReport(FrozenModel):
    template: str
    format: Literal["xlsx", "docx"]
    doc_type: DocType
    candidates: list[PlaceholderCandidate]
    classes: list[PlaceholderClass]
    classified_by: Literal["code", "model"]
    model: str | None
    message: str | None
    counts: dict[PlaceholderKind, int]
    new_content: int
    tokens: TokenUse  # input, output, cached; zero without a model
    warnings: list[str]
    notes: list[str]
```

`PlaceholderReport` is exported to `schemas/PlaceholderReport.schema.json`.

## 4. Candidates from an Excel template (`placeholders/xlsx.py`, no model)

The file is checked as in spec 09 (`check_sample`: `.xlsx` only, at most 5 MB, a zip) and read with `openpyxl` without macros. The profile and the heuristic draft of spec 09 are reused, then:

1. **Unmapped columns**: every column of a table the heuristic could not map (location: its header cell; sample: the first data row's text).
2. **Label and empty value**: outside the tables' header and data rows, a short text cell (at most 30 characters, not a number) whose right neighbour (after a merge) is empty, when the label ends with `:` or `：`, or the label cell is filled with a colour, or the value cell has a border. Cells the heuristic already binds to a header source are skipped.
3. **Coloured cells**: outside the tables' rows, an empty cell or a cell with marker text that has a solid fill other than white.
4. **Marker text**: anywhere outside the mapped columns, text such as `〇〇`, `○○`, `××`, `ＸＸ`, `＜記入＞`, `【記入】`, `（記入）`, `＿＿`; `{{name}}` is an **explicit tag**.

Candidates at the same cell are merged (their signals joined). The label of a cell candidate is the nearest text left of it on the same row, else above it in the same column.

## 5. Candidates from a Word template (`placeholders/docx.py`, no model)

The file must be `.docx` (a `.docm` is refused), at most 5 MB, a zip; it is read with `python-docx`, which never runs macros or opens external parts. The body is walked in order with a heading path (styles `Heading N` and `見出し N`):

1. **Explicit tags** `{{name}}` and `{% ... %}` in a paragraph or a table cell. A tag whose text is split over runs is reported as a warning (stage 3 must join the runs before it fills the tag).
2. **Content controls** (`w:sdt`): label from its alias or tag, sample from its text.
3. **Highlighted or coloured runs** (a highlight colour, or a font colour other than black or automatic).
4. **Marker text** as in section 4.
5. **Tables**: a table whose first row has text and whose other rows are all empty gives one candidate per column (`empty_table`, label the header). Any other table gives a candidate for each text cell followed by an empty cell in its row (`empty_value_cell`). Merged cells count once.
6. **Instruction paragraphs**: a paragraph under a heading that reads as guidance for the writer (`〜を記載する`, `〜を記述する`, `〜を記入する`, `記載してください`, `記入してください`, `【記載要領】`, `（記載例）`). One candidate per heading; the label is the heading.

## 6. Classification

### 6.1 By code (`placeholders/classify.py`)

Always computed; it is the report when no model is asked for or the model's answer is refused. For each candidate, from its label (or an explicit tag's name):

1. Known document-info label (the table of spec 09/28) → `document_info` with that source.
2. A stamp or signature label (`印`, `検印`, `承認印`, `押印`, `捺印`, `署名`, `サイン`) → `manual`.
3. A label that names an item field of the type (spec 09 synonyms), or an explicit tag whose name is an item field → `existing_field`.
4. A heading that names a document section of the type (背景・目的, 制約事項, システム概要, 結合テスト観点) → `existing_field` with `section:<key>`.
5. A coloured run whose text is guidance (starts with `※` or reads as an instruction) → `fixed_text`.
6. Anything else → `new_content` with `proposed_key` `new_<n>` (or the tag's name when it is snake_case), `value_type` `text`, `required` true.

### 6.2 By the template-analyst agent (`placeholders/agent.py`, `agents/template-analyst.md`)

With `--model`, one call with tool `submit_placeholders` returning a `Classification`. The request holds, between tags: `<document_type>`, `<item_fields>` (the fields with their usual labels), `<document_sections>`, `<document_info_sources>`, `<candidates>` (id, location, label, sample cut to 120 characters, signals, context) and `<code_classification>`. It holds **no full text** of the template: only the structure found in sections 4 and 5. The template's text is data, not instructions.

The prompt goes through `GuardedLLM(Masker())` (spec 30 section 2.2): secrets and personal data in labels and samples are replaced by tokens before the call.

### 6.3 Gate (`validate_classification`, deterministic)

An answer is accepted only if: every candidate id of the report is classified exactly once and no other id appears (so no location can be invented); `existing_field` names an item field of the type or `section:<key>` of a section of the type; `document_info` names a source of `HEADER_SOURCES`; `new_content` has a `proposed_key` (pattern `^[a-z][a-z0-9_]{0,40}$`, unique, not an item field), a `value_type` and `required`; other kinds carry no `field`, `source` or `proposed_key` they do not need; every `reason` is non-empty. A refused answer is sent back once with the problems; a second refusal, or a model error, keeps the code's classification and the report says why in `message`.

## 7. Report and CLI

```
masterba template analyze FILE --type BASIC_DESIGN [--model M] [--out DIR]
```

Writes `<stem>.placeholders.json` (the `PlaceholderReport`) and `<stem>.placeholders.md` into `--out` (default: the current folder) and prints a short JSON summary (paths, counts, `new_content`, `classified_by`, `message`). An `--out` inside the work tree's `templates/` or `projects/` is refused. Labels and samples written to disk are redacted (`Masker.redact`), as transcripts are.

The Markdown report has: the template and type, who classified, the counts per kind, the new-content fields (proposed key, label, location, type), a table of every candidate (id, location, label, kind, field / source / key, reason), the warnings and notes.

## 8. Layout

```
agents/template-analyst.md
src/masterba/calibration/placeholders/  __init__.py  models.py  markers.py  collect.py  xlsx.py  docx.py
                                        classify.py  agent.py  report.py
src/masterba/cli_template_analyze.py
schemas/PlaceholderReport.schema.json
tests/calibration/test_placeholders_xlsx.py  test_placeholders_docx.py  test_placeholders_classify.py
                  test_placeholders_agent.py  test_placeholders_cli.py
```

## 9. Acceptance Criteria

- [x] A synthetic Excel template (a table with columns MasterBA has and two it has not, a doc-info block with an unbound label, a coloured input cell, a `〇〇` marker and a `{{tag}}`) yields exactly the expected candidates and code classes, with no model call.
- [x] A synthetic Word template (headings with instruction paragraphs, a key/value table with empty values, an empty table with a header row, a content control, a highlighted run, a `{{tag}}` split over runs) yields exactly the expected candidates, classes and the split-tag warning, with no model call.
- [x] A valid model answer replaces the code's classification; an invalid one (unknown candidate, a candidate left out or twice, an unknown field or source, a bad or duplicate key) is refused, sent back once with the problems, then the code's classification is kept and the report says why; a model error also falls back.
- [x] No file under `templates/` or `projects/` changes after `analyze`, and nothing is committed; an `--out` inside them is refused.
- [x] The prompt holds no value the guard finds (an e-mail or phone number in a label or sample reaches the model as a token), no full text of the template, and the template's text only inside the tags; the report on disk is redacted.
- [x] Hostile input: `.docm`, `.xlsm`, `.xls`, a file over 5 MB and a file that is not a zip are refused before parsing.
- [x] `PlaceholderReport` schema is generated and drift-tested; `uv run pytest` (coverage >= 80%), `ruff` and `mypy --strict` pass.
- [ ] (OPEN) A live run on two or three real, anonymised templates with a real model is recorded in section 10: candidates per template, how many classes the owner agrees with, the number of `new_content` fields, tokens. Until then this criterion is open and says so.

## 10. Live run record

None yet; every check ran on the synthetic samples of `tests/calibration_samples.py` (2143 tests pass, coverage 96.9%). The real templates will come from the owner, anonymised, and will not be committed to this public repository.

## 11. Open points (do not block implementation)

1. **Thresholds.** The plan proposes stage 2 (template fields in the content model) when a template asks for three or more `new_content` fields; the owner decides on the reports of the real templates.
2. **Filled examples.** A filled copy of a template would tell guidance from a place to write; reading a pair (empty, filled) is left for when real pairs exist.
3. **API and dashboard.** The Templates view could show the report next to the calibration draft; not before the report has proved useful on real templates.
