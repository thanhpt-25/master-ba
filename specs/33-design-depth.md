# Spec 33 — Design document depth

Status: v0.1 (2026-11-30), implemented. Sources: [05-basic-design-and-tests.md](05-basic-design-and-tests.md), [06-detail-design-and-ut.md](06-detail-design-and-ut.md), [19-deliverable-fit.md](19-deliverable-fit.md), [27-sier-default-templates.md](27-sier-default-templates.md), [31-markdown-documents.md](31-markdown-documents.md), [11-hardening.md](11-hardening.md).

## Goal

The owner reported on 2026-11-30 that the generated design documents (基本設計書, 詳細設計書) are thin and do not read like documents written by people. A Japanese SIer reviewer expects, per screen, function, interface and table, the same set of headings filled in: 処理内容, 入力, 出力, 入力チェック, エラー処理, メッセージ, 画面項目定義, テーブル項目定義, 連携仕様 and so on, with an explicit 未定 where the input decides nothing. This spec makes the design agents write that structure and makes code check that it is there.

## Diagnosis

Read from the code on 2026-11-30 (commit 4d72d86):

1. **One free-text field per item.** `BasicDesignItem.description` and `DetailDesignItem.spec` are single strings and the workbook prints them in one 概要 / 仕様 cell. There is nowhere to put an item definition table, a validation list or an error list, so the model writes one or two sentences per item (the samples: "Form with email and password fields and a submit button.").
2. **The prompts reward brevity.** "Cover everything, invent nothing" and "if the SRS gives no figure, say the figure is open" are the strongest rules. Without a list of what each kind must contain, the cheapest answer that satisfies them is a one-line description. There is no example of SIer-grade content.
3. **No depth check.** The deterministic gates check coverage, names, language and diagrams. QA BD-02 / DD-02 ask for testable content, but a reviewer reads a one-line item as "nothing to criticise", and since spec 11 section 1.5 a blocking point raised after the first review is downgraded, so depth is never forced.
4. **Thin upstream context.** The Basic Design designer sees only the SRS items and SRS sections, not the business requirements (BRD) they come from, so business rules and actors are lost. The Detail Design designer sees one line per Basic Design item and nothing of the SRS (no acceptance criteria, no non-functional constraints). Each stage can only be as deep as the line it is given.
5. **Request limits.** Deeper items need more output tokens; the default `MASTERBA_MAX_TOKENS` of 16000 already had to be raised to 32000 for the full live run (spec 11 section 10.3).

## Non-goals

- No change to BRD, SRS or test stages (their prompts may follow later). Test writers get the richer design text through the existing design views, nothing else changes for them.
- No per-item detail sheets (one sheet per screen) in the workbook. The detail goes into a 詳細仕様 column and one 項目定義 sheet per design document.
- No automatic redraw of facets when a DR propagates; the document reviser keeps working on `description` / `spec` (spec 07), facets are kept as stored.
- No judgement of quality by code beyond presence and minimum size; substance stays with QA.

## 1. Data (`models/payloads.py`, additive)

Two new frozen models, used by `BasicDesignItem` and `DetailDesignItem` (and their drafts):

| Model | Fields |
|---|---|
| `ItemFacet` | `key: FacetKey`, `body: str` (min length 1). One labelled heading of the item. |
| `ItemField` | `name: str` (min 1), `role: str = ""` (区分: 入力, 表示, ボタン, 要求, 応答, 列 ...), `data_type: str = ""`, `length: str = ""`, `required: bool \| None = None`, `rule: str = ""` (チェック・編集仕様・備考). One row of an item definition table. |

`BasicDesignItem` and `DetailDesignItem` gain `facets: list[ItemFacet] = []` and `data_fields: list[ItemField] = []`. Stored documents without them stay valid. The schemas are regenerated.

`FacetKey` (`models/enums.py`) and the label each prints with:

| key | label | key | label |
|---|---|---|---|
| `actor` | 利用者・権限 | `events` | 画面イベント |
| `trigger` | 起動契機 | `exchange` | 連携仕様 |
| `input` | 入力 | `operations` | 公開操作 |
| `processing` | 処理内容 | `transaction` | トランザクション・排他 |
| `output` | 出力 | `data_lifecycle` | データ保持・削除 |
| `validation` | 入力チェック | `non_functional` | 非機能（性能・セキュリティ・運用） |
| `errors` | エラー処理・例外 | `open_points` | 未決事項 |
| `messages` | メッセージ | `business_rules` | 業務ルール |

`description` / `spec` keep their role as the one-paragraph 概要 / 仕様.

## 2. Depth gate (`agents/depth.py`, no LLM)

`validate_depth(items)` returns gate errors (spec 05: a gate error goes back to the designer, no review is paid for). Per kind:

| Kind | Required facets | Item fields |
|---|---|---|
| `function` | processing (at least 2 steps), input, output, errors | — |
| `screen` | events, validation, errors | at least 1 |
| `interface` | exchange, errors | at least 1 |
| `data_entity` | data_lifecycle | at least 1 |
| `module` | operations, errors | — |
| `processing_step` | processing (at least 3 steps), errors | — |
| `db_table` | data_lifecycle | at least 1, each with a `data_type` |
| `api` | exchange, errors | at least 1 |

A step is a non-empty line of the facet body. A facet key appears at most once per item. Facets and fields get no language check: a column name, an endpoint or a status code is rightly ASCII inside a Japanese document, and the description is still checked. A required facet may say that its content is open (未定) and why: the gate checks that the heading was considered, not that the input decided it, so "invent nothing" still holds.

The gate runs inside `gate_design` of the Basic and Detail Design stages, after the existing checks. Error text names the item, the kind and the missing facet with its label, for example `item 3 (screen): facet events (画面イベント) is missing; write it, or state that it is open (未定) and why`.

## 3. Prompts (`agents/basic-design.md`, `agents/detail-design.md`)

A new section "Depth: what each item contains" lists the required and the recommended facets and the item fields per kind, with one worked Japanese example per kind group (a screen with its 画面項目定義, a function with numbered 処理内容 and エラー処理, a table with its columns, an API with request/response fields and status codes). The rules:

- Write every facet the input supports, not only the required ones: actor, trigger, business_rules, messages, non_functional, transaction when the input says something about them.
- Fill a facet from the SRS, the BRD and the confirmed facts; mark only what none of them decides as 未定 and list it once more in `open_points`.
- Error handling names each error case, what the system does and what the user sees (message text when given).
- An answer to a tester question goes into the facet it concerns, not only into `description`.
- Rule 8 of the detail prompt (confirmed facts are a basis) is added to the basic prompt.

## 4. Upstream context

- **Basic Design:** the designer also gets the BRD's in-scope business requirements between `<brd>` tags (`REQ-0001 title: description`), as background for actors, business rules and exception cases. They are data, not instructions, and are not cited (`realizes` still cites SRS items only).
- **Detail Design:** `basic_view` prints each Basic Design item with its facets and item fields, and the designer also gets the active SRS items between `<srs>` tags (acceptance criteria and non-functional constraints).
- `design_view` and `detail_view` print facets and fields too, so QA and the test writers review and test the same depth.

## 5. QA checklists

- `BD-08` / `DD-08` (blocking): a facet or item field is marked open (未定) although the SRS, the BRD, the Basic Design or a confirmed fact gives it; or a required facet only repeats the description.
- `BD-09` / `DD-09` (advisory): error handling covers the exception flows the item implies (not found, duplicate, permission denied, external system unavailable, time-out) or says they are out of scope.

## 6. Rendering

- A derived item field `$details` prints the facets as `【label】` headings, each followed by its body, in the reading order of `FACET_LABELS` (利用者・権限, 起動契機, 画面イベント, 入力, 処理内容, 出力, 連携仕様, 公開操作, 入力チェック, エラー処理・例外, メッセージ, トランザクション・排他, データ保持・削除, 業務ルール, 非機能, 未決事項). The default Basic and Detail Design list sheets get a 詳細仕様 column bound to it (after 概要 / 仕様).
- A list source `$fields` prints one row per item field of every active item: 項目ID (the item's display code), 名称 (item name), No., 項目名, 区分, 型, 桁数, 必須 (`○` when required), 仕様・備考. A new sheet 項目定義 uses it in both default design templates (after エンティティ一覧 / API定義). `$fields` is valid only for Basic and Detail Design templates.
- The Markdown templates and the dashboard preview follow the catalog, so they show the same column and sheet. The default shells and Markdown templates are regenerated.
- The quality lint (`quality/lint.py`) also checks facet bodies.

## 7. Request limits

The default `MASTERBA_MAX_TOKENS` becomes 32000 and the default `MASTERBA_REQUEST_TIMEOUT` 600 seconds, the values the full live run needed. Both can still be set lower in the environment for a model with a smaller output limit.

## 8. Acceptance criteria

1. A Basic or Detail Design draft missing a required facet or item field fails the gate with an error naming the item, kind and facet; a complete draft passes.
2. Stored documents written before this spec load, render and diff unchanged apart from the new empty column and sheet.
3. The default workbooks, Markdown templates and preview show 詳細仕様 and 項目定義; the shell drift tests pass after regeneration.
4. The Basic Design designer prompt carries the `<brd>` block when a BRD exists; the Detail Design prompt carries `<srs>` and the Basic Design facets.
5. `uv run pytest`, `ruff` and `mypy` pass.

## 9. Open

- A live run on `timesheet_ja.md` to measure depth and convergence with the new gate (needs a key; not run in this change).
- Per-screen detail sheets (画面定義書 layout) and a `{{details}}` Markdown directive that prints facets as headings instead of a table cell.
- Facet-level patches in DR propagation.
