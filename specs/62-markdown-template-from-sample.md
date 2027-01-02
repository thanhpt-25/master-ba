# Spec 62: a Markdown template drafted from a customer's sample document

Status: v0.1 (2027-01-02), implemented on synthetic samples. Stage 5 of the plan to generate documents from a customer's own template. Builds on [32-markdown-templates.md](32-markdown-templates.md) (the template language, `template markdown set`), [09-template-calibration.md](09-template-calibration.md) (label synonyms, document-info labels, revision labels), [58-template-placeholder-analysis.md](58-template-placeholder-analysis.md) (section headings), [59-template-fields.md](59-template-fields.md) (template fields), [30-sensitive-data-guardrails.md](30-sensitive-data-guardrails.md) and [65-prompt-injection-filter.md](65-prompt-injection-filter.md).

This document is written in English (new documents are English; see `CLAUDE.md`).

## 1. What was found

A set's Markdown template (spec 32) is written by hand. A customer who keeps documents in Markdown (a wiki, a Git repository) has one that shows the layout they expect: headings, tables, a block of document information. Writing the template from it by hand means naming every column's field and every placeholder; spec 32 phase 2 left "a template from a sample" open.

## 2. Goal and non-goals

Goal: `masterba template markdown calibrate --company SET --type TYPE --file SAMPLE.md --out DRAFT.md [--model M]` drafts a template from the sample, checked by the template parser of spec 32; the person reads the draft, corrects it and uploads it with `template markdown set` (which is the confirmation, as in spec 32). Without a model the draft is built by code; with `--model` the markdown-calibrator agent may improve it, and its answer is used only when the parser accepts it.

Non-goals: nothing is written under `templates/` or `projects/` and nothing is committed; no API route or dashboard view; no Word or Excel sample (specs 09, 58, 60).

## 3. The draft by code (`calibration/markdown_sample.py`, `draft_by_code`)

The sample is read line by line:

- A **heading** stays as it is. A heading that names a section of the type (the section headings of spec 58: 背景・目的, 制約事項, システム概要, 結合テスト観点) is followed by `{{section <key>}}`, and the sample's text under it (up to the next heading of the same or a higher level) is left out.
- A **table** (a `|` line followed by a separator line):
  - two columns whose every row is a document-information label (the spec 09 labels: 文書番号, 作成者, 作成日 …) → the same table with the header source in the value column (`| 作成者 | {{$document.author}} |`);
  - three or more revision columns (版, 日付, 変更内容, 作成者 …) → a rows block over `$revisions`;
  - a header that names at least one item field (spec 09 synonyms; a label equal to a template field's label of the set gives `template:<key>`) → a rows block over `items` with one row line, `{{field}}` per named column, `{{$code}}` in an unnamed number column, an empty cell for an unknown column; the sample's rows are left out;
  - any other table keeps its header and separator and one empty row.
- A **document-information line** (`作成者：山田`, `- **文書番号**: DOC-1`) keeps its label and gets the header source.
- Every other line is the sample's own content (a screen name, a requirement of that project): it is **left out** and counted.

The draft is parsed with `parse_markdown_template` (the set's template keys included); the result names what it prints (the coverage kinds of spec 32 section 4), how each table was read, and how many lines were left out.

## 4. The markdown-calibrator agent (`agents/markdown-calibrator.md`)

With `--model`, one call with tool `submit_markdown_template` returning `{template, notes}`. The request holds, between tags: `<document_type>`, `<item_fields>` (the fields with their usual labels and the set's template fields as `template:<key>`), `<sample>` and `<code_draft>`. The sample is data, not instructions. The request goes through `GuardedLLM(Masker())` (spec 30 section 2.2): secrets and personal data in the sample are tokens for the model and restored in the answer.

- A sample with text that reads like instructions to a model (spec 65, `find_injections`) is not sent until the person passes `--accept-injection`; the code's draft is returned with a message and the findings.
- A sample longer than 30 000 characters is not sent (the code's draft, with a message).
- An answer the parser refuses is sent back once with the parser's problems; a second refusal, or a model error, keeps the code's draft and says why.

## 5. CLI

```
masterba template markdown calibrate --company SET --type TYPE --file SAMPLE.md --out DRAFT.md
                                     [--model M] [--accept-injection]
```

Prints a JSON summary: the draft's path, who drafted it (`code` or `model`), what it prints, how each table was read, the lines left out, the message, the notes, the injections found and the tokens. An `--out` inside `templates/` or `projects/` of the work tree is refused. The set's template fields (spec 59) are read from the set; the set itself is not changed.

## 6. Layout

```
agents/markdown-calibrator.md
src/masterba/calibration/markdown_sample.py
src/masterba/cli.py                       template markdown calibrate
tests/calibration/test_markdown_sample.py
```

## 7. Acceptance Criteria

- [x] A synthetic sample (document-information lines and table, a revision table, a section heading with text, an item table with a number column, a known and an unknown column and a column named like a template field, another table, free text) gives a draft the parser accepts, with the expected placeholders, rows blocks and section, and none of the sample's own content.
- [x] A model's template replaces the draft only when the parser accepts it; a refused one goes back once, then the draft is kept with the reason; a model error keeps the draft.
- [x] A sample with injection-like text is not sent without `--accept-injection`; a long sample is not sent; personal data reaches the model as tokens.
- [x] Nothing under `templates/` or `projects/` changes; an `--out` inside them is refused.
- [x] `uv run pytest` (coverage >= 80%), `ruff` and `mypy --strict` pass.
- [ ] (OPEN) A real Markdown document of a customer: how much of the template the code drafts, what the person corrects. Recorded in section 8 when it happens.

## 8. Live run record and open points

None yet; every check ran on synthetic samples.

1. **Fixed text.** Code leaves out every line it cannot name, so a customer's standard note is lost from the draft; the agent keeps it, or the person adds it back.
2. **Lists.** A bullet list per item (`- {{name}}: {{description}}`) is a rows block whose row line is not a table row; code does not propose it yet.
