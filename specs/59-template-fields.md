# Spec 59: template fields, the values a customer's template asks for beyond the item fields

Status: v0.1 (2027-01-02), implemented on synthetic samples. Stage 2 of the plan to generate documents from a customer's own template. Builds on [58-template-placeholder-analysis.md](58-template-placeholder-analysis.md) (the placeholder report and its `new_content` classes), [02-excel-rendering.md](02-excel-rendering.md) (bindings), [32-markdown-templates.md](32-markdown-templates.md) (Markdown templates), [09-template-calibration.md](09-template-calibration.md) (calibrated templates and their confirmation) and [13-customer-questions.md](13-customer-questions.md) (questions instead of invented facts).

This document is written in English (new documents are English; see `CLAUDE.md`).

## 1. What was found

Spec 58 reports, per template, the places that ask for content MasterBA does not write (`new_content`: a column 担当チーム, a column 優先度, a box リリース予定日). Until now such a column could only stay unmapped: the rendered document left it empty and a person filled it by hand after every issue. The plan's decision point (spec 58 section 11.1) proposed giving those values a home in the content model when a template asks for them.

**What is missing.** (1) A place in a set's template where such values are declared, with their type; (2) a place in an item where their values are kept across versions; (3) a way to print them in the Excel and Markdown templates; (4) a step that fills them from what the document already says, and asks the customer for what it does not.

## 2. Goal and non-goals

Goal: a set declares **template fields** per document type; an item carries their **values**; a column or a Markdown row prints `template:<key>`; `masterba template fill` fills the values of a document with one model call and records the values it cannot find as customer questions.

Non-goals:

- The six writer agents (BRD, SRS, Basic and Detail Design, the two test writers) and their prompts do not change. Filling is a step of its own after a document is written (section 4), so the writers' prompts, their cached stable part (spec 71) and recorded runs replayed by spec 53 stay the same. Whether the writers should fill the values in the same call is left for after a real run (section 9).
- Document-level values (one value per document, not per item) are not part of this spec: a template's cover and header cells are `document_info` (spec 58) and the prose is `section:<key>`; a real template that asks for a document-level value nobody writes will say whether it is needed.
- No API route, no dashboard view. No QA checklist item (QA reviews the document text; the filler's gate checks the values).
- No real customer template in the repository (spec 58 section 2).

## 3. The contract

### 3.1 Models

```python
# models/entities.py
TemplateValueType = Literal["text", "choice", "date", "number"]

class TemplateField(FrozenModel):
    key: str            # ^[a-z][a-z0-9_]{0,40}$, unique in the definition, not an item field
    label: str          # what the template prints, 1 to 80 characters
    value_type: TemplateValueType = "text"
    choices: list[str]  # required exactly when value_type is "choice"; no repeats
    required: bool = True
    hint: str = ""      # what the value is, for the filler

class TemplateDefinition(FrozenModel):
    ...
    template_fields: list[TemplateField] = []   # left out of the JSON while empty

# models/payloads.py
class PayloadItem(FrozenModel):
    ...
    template_fields: dict[str, str] = {}        # key -> value; left out of every dump while empty
```

Both new members are **left out of every dump while empty** (a wrap serializer). So every document, template definition, model request and recorded transcript written before spec 59 is byte for byte what it was, and `masterba run impl --replay` of spec 53 sees the same requests. The generated JSON schemas show the new optional members.

A value is at most 2000 characters; keys follow the pattern above.

### 3.2 A set's fields (`library/fields.py`)

The fields live in the set's `<TYPE>.template.json` (`templates/companies/<set>/`). Every change is checked with the renderer's own rules (`validate_bindings`) before it is written, removes the `.confirmed` marker of a calibrated template (the person confirms the changed template again, spec 09 section 6) and is one commit. The built-in set `default` cannot be changed.

- `adopt_report(root, set, REPORT, keys=None)`: the `new_content` classes of a spec 58 report become fields (key = `proposed_key`, label = the candidate's label, type and `required` from the class, hint = the reason). A `choice` class becomes `text`, since the report does not list choices. A key the set already has, or an item field of the type, is refused.
- `add_field`, `remove_field` (refused while an Excel column or a Markdown row of the set prints the field), `list_fields`.
- `bind_field(root, set, type, SHEET, COL, KEY)`: prints the field in column `COL` of the item table on `SHEET` (the sheet's key or its name). A calibrated template whose sample is on this server is changed through its mapping draft (`set_column` of spec 09, which now accepts `template:<key>`), so draft and definition stay one; any other set (a clone, a built set) is changed in its definition.

Calibrating again (`template calibrate --replace`, `template set`) keeps the set's fields: the rebuilt definition carries the fields of the definition it replaces.

`template_fields_of(templates_root, set, type)` (`rendering/template.py`) reads a set's fields from its own definition, **confirmed or not**: the fields belong to the set, and the Markdown template and the fill step use them while a calibrated Excel template waits for its confirmation. A set without its own definition, or one that cannot be read, has none.

### 3.3 Printing

- **Excel.** A column of an item table may bind `template:<key>` of the set's fields; `load_template` refuses any other key (`InvalidTemplateError`). The cell holds the value, or stays empty.
- **Markdown.** A row line over `items` may print `{{template:<key>}}` of the set's fields (`parse_markdown_template(..., template_keys=...)`); `template markdown set` and `resolve_markdown_template` pass the set's keys. The coverage kind is `field:template:<key>` (spec 32 section 4), so switching a project to a set without that field shows it as a gap (spec 29).
- The item field `template_fields` itself cannot be bound; it is printed only as `template:<key>`.

## 4. Filling the values (`template_values/`)

### 4.1 One run

`fill_document(store, templates_root, DOC, llm)` opens one run of the project (`Team`, stage = the document's type, trigger `initial`) with one role, `template-filler` (`agents/template-filler.md`, tool `submit_template_values`). The model call goes through the run's `RecordingLLM`: it is masked (spec 30), traced (spec 64) and its transcript is kept.

The request holds, between tags: `<document_type>`, `<template_fields>` (one JSON object per field), `<items>` (one JSON object per active item: the item without `status`, `kb_citations` and `template_fields`, cut to 1500 characters) and `<current_values>`; the run's confirmed customer facts follow, as in every run (spec 13 section 5). The items' text is data, not instructions.

```python
class TemplateValues(FrozenModel):   # the tool input
    values: list[TemplateValue]       # item, key, value
    questions: list[TemplateQuestion] # item, key, text: what the customer must say
    notes: list[str]
```

### 4.2 Questions instead of invented values

A required value the item, the document and the facts do not give is a **question**, not a guess. The questions are recorded in the ledger of spec 13 (`record_questions`, origin `agent`, the item as its reference, the text prefixed with the field's label); the run ends `waiting_for_input`. Once answered, the answer is a confirmed fact, and running `template fill` again fills the value from it.

### 4.3 Gate (`validate_values`, deterministic)

An answer is accepted only if: every value and question names an active item of the document and a key of the set; no item and key is given twice (as values, questions or both); a value fits its field (`check_values`: not empty, at most 2000 characters; `date` is `YYYY-MM-DD` and a real day; `number` is digits with an optional sign, decimal point and thousands commas; `choice` is one of the choices; `text` has fewer than 20 lines); every required field of every active item has a valid value, a question, or a valid current value. A refused answer is sent back once with the problems; a second refusal, or a model error, writes nothing and the run ends `escalated` with the reason.

### 4.4 Writing

An accepted answer merges the values into the items (a current value the answer does not repeat stays) and stores a **new version** of the document (`add_document`, status as for any new version, spec 15). An answer that changes nothing writes no version.

## 5. Values across versions

`add_document` (trace store) carries the values forward: an item written again **without** template values keeps the values of the same item in the previous version. Writers, patches (spec 38), DR propagation (spec 07) and the merge of answers (spec 63) build items from drafts that do not know the values; without this rule every new version would lose them. A value that no longer fits the changed item is refreshed by running `template fill` again (the filler sees the current values and may change them). The structural diff (spec 01) reports a changed value like any other item field.

## 6. CLI

```
masterba template fields list   --company SET --type TYPE
masterba template fields add    --company SET --type TYPE --key KEY --label LABEL
                                [--value-type text|choice|date|number] [--choices A,B] [--optional] [--hint TEXT]
masterba template fields adopt  --company SET REPORT.placeholders.json [--keys a,b]
masterba template fields remove --company SET --type TYPE --key KEY
masterba template fields bind   --company SET --type TYPE --sheet SHEET --col COL --key KEY
masterba template fill --project PRJ-### --doc DOC-ID [--model M] [--check]
```

`fill --check` calls no model: it lists the set's keys, the required values missing (`missing`) and the values kept for keys the set no longer has (`unknown`). `fill` prints the run id, whether a version was written, the number of values, the question ids and what is still missing; exit code 3 when nothing could be written.

## 7. Layout

```
agents/template-filler.md
src/masterba/models/entities.py            TemplateField, TemplateDefinition.template_fields
src/masterba/models/payloads.py            PayloadItem.template_fields
src/masterba/library/fields.py             a set's fields: adopt, add, remove, bind
src/masterba/template_values/              check.py (gate), filler.py (the run)
src/masterba/cli_template_fields.py
src/masterba/rendering/{bindings,engine,template,md_template}.py   template:<key>
src/masterba/calibration/{store,validate,heuristic}.py            fields kept, template:<key> mappable
src/masterba/trace_store/store.py          carry_template_values
tests/template_values/                     test_set_fields.py, test_fill.py
```

## 8. Acceptance Criteria

- [x] A document, a template definition and a model request with no template values dump exactly as before spec 59 (no `template_fields` key).
- [x] The `new_content` classes of a placeholder report become a set's fields; a repeated key, an item field, the built-in set and an unknown report key are refused; the change drops the confirmation and is one commit.
- [x] An Excel column and a Markdown row print `template:<key>`; an unknown key is refused when the template is loaded or uploaded; a field still printed cannot be removed.
- [x] A calibrated set binds a field through its draft, and rebuilding the draft keeps the fields.
- [x] The filler's accepted answer is a new version with the values; what it cannot find is a customer question and the run waits for input; a refused answer goes back once, then nothing is written; a model error writes nothing; an answer that changes nothing writes no version.
- [x] A new version built without values keeps the values of the previous version.
- [x] `uv run pytest` (coverage >= 80%), `ruff` and `mypy --strict` pass; the schemas are regenerated.
- [ ] (OPEN) A live run on the owner's real templates: which `new_content` fields became template fields, how many values the filler found, how many questions it asked, tokens. Recorded in section 9 when it happens.

## 9. Live run record and open points

None yet; every check ran on synthetic data.

1. **Writers fill the values themselves?** One extra model call per document is simpler and keeps the writers' prompts unchanged. If real templates ask for many fields that a writer knows better while writing (a screen's owner, a batch's schedule), giving the writers the fields may save that call; decide on the live run.
2. **Pipeline step.** The stages do not run `template fill` by themselves; the owner runs it (or the dashboard will) after a stage when the set has fields.
3. **Choices from the template.** A Word content control or an Excel data validation list names the choices of a `choice` field; spec 58 does not read them yet.
