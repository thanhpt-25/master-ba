# Spec 69: lessons a person approves go into the prompts of the agents that need them

Status: v0.1 (2027-01-02). Third step of the plan for a memory of lessons (the feasibility review of 2027-01-02). Builds on spec 68 (the ledger and its candidates) and spec 47 section 6.4 (the stable part of a prompt is cached). The owner left the two open choices of the plan to the team; this spec takes the plan's defaults: a lesson is proposed at 3 first-round runs in 2 projects, and it is approved on the command line first (a dashboard page can follow). Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

The ledger of spec 68 shows which keys fail in the first round again and again, but nothing carries that into the next run: the writer of the SRS misses the same checklist entry in every project, and the fix is a line in a prompt that someone has to write by hand. A lesson made by a model alone could be wrong and would stay in every prompt; a lesson that is really a bug of the harness should become a spec, not a prompt line.

## 2. Lessons

A **lesson** (`lessons/lessons.json` under the work tree root, a list) has:

| Field | Meaning |
|---|---|
| `id` | `L-0001`, in the order proposed, never reused |
| `key`, `source`, `stage`, `role` | the ledger key it is about, and the stage and role whose prompt it goes into |
| `text` | one line for that prompt |
| `status` | `pending`, `approved`, `rejected` or `retired` |
| `evidence` | `runs`, `projects`, `first_round_runs` when it was proposed |
| `sources` | up to 10 `PRJ-### RUN-####` the key came from |
| `basis` | the runs in the ledger when it was approved (`PRJ-### RUN-####`); later runs count as after it |
| `check_sha` | for a `qa` or `review` key, the SHA-256 of its checklist entry's text when it was proposed; empty for a gate key |
| `created`, `decided` | dates (`YYYY-MM-DD`) |
| `note` | why it was rejected or retired, when given |

## 3. Commands (no model call)

- `masterba lessons propose [--min-runs N] [--min-projects N]`: builds the ledger (spec 68) and adds a `pending` lesson for each candidate key and each stage and role it failed in, unless a lesson for that key, stage and role exists with any status. The text:
  - a `qa` key: `Before you answer, check: <the checklist entry's text>` (the entry is found by its id in `skills/qa-review/checklists/*.toml`);
  - a `review` key: the same with the entry of the implementation checklists;
  - a `gate` or `code-gate` key: `Earlier drafts were refused for this; make sure yours is not: <the key without its prefix>`.
  A key whose entry is no longer in any checklist is not proposed.
- `masterba lessons list [--status S]`: the lessons with, for an approved one, what happened after it (section 5).
- `masterba lessons approve L-#### [--text TEXT]`: makes it `approved`, with `basis` set to the runs of the ledger now. A new text replaces the proposed one; it must be one line of at most 300 characters and pass the guard (spec 30): a text with a secret or personal data is refused. Refused when the stage and role already have `MAX_PER_ROLE` (15) approved lessons: retire or merge one first.
- `masterba lessons reject L-#### [--note TEXT]` and `masterba lessons retire L-#### [--note TEXT]`: out of every prompt. The approval step is where a person decides that a lesson is really a fault of the harness or a checklist; the note says so and the lesson is rejected.

The CLI writes nothing else; `lessons.json` is not committed anywhere (it belongs to the work tree, like the ledger).

## 4. Into the prompts

The approved lessons of a stage and role are a section at the end of that agent's **system** prompt, which is cached (spec 47 section 6.4):

```
## Lessons from earlier runs

Earlier runs of this stage were stopped for these in their first round. Check your answer against each before you submit it.

- Before you answer, check: Every functional requirement has at least one acceptance criterion ...
```

- **Document stages**: the writers of the BRD and the SRS (`writer`), the designers and testers of the Basic and the Detail Design (`designer`, `tester`). The pipeline wraps the agent's model (`lessons.prompt.WithLessons`, outside the recording, so the transcript shows what the model saw). The QA reviewer is not given lessons: it checks the checklist as it is.
- **Implementation**: lessons of stage `CODE`, role `coder`, are added to the stack conventions of the run (`run_impl`), which the test writer, the coder and the e2e writer have in their system prompts.
- `ProjectConfig.lessons` (default true): false gives no lessons to the project's runs. A work tree with no `lessons.json` or no approved lesson gives no section, and the prompts are as before this spec.

## 5. After approval

`lessons list` gives an approved lesson, from the ledger now:

- `after_runs`: runs of its stage that are not in `basis`;
- `after_first_round`: of those, the runs in which its key still failed in the first round;
- `hint`: `may_be_learned` when `after_runs` is at least 10 and `after_first_round` is 0 (try retiring it), `not_helping` when `after_runs` is at least 3 and the key failed in the first round at least as often as before (`first_round_runs` of the evidence over `runs`), `stale` when its checklist entry's text changed since it was proposed, empty otherwise.

A run with no failure at all leaves no row in the ledger; the runs of a stage are counted from the run folders (`team-summary.json`, `code/reports`) for this.

## 6. Limits

- Lessons are for the whole work tree; lessons of one project or of one company's templates, from the reviewers' rejections, are left for later (the plan's "later" part).
- The lesson text comes from the checklist or the gate; a person may write a better one when approving.
- Whether a lesson helps is measured by spec 70 with paid runs; until then `hint` is only a sign.

## 7. Tests

- `tests/lessons/test_lessons_store.py`: propose from candidates (text per source, no duplicate, a key without a checklist entry), approve (basis, new text, a text with personal data refused, the limit per role), reject and retire, ids never reused.
- `tests/lessons/test_lessons_after.py`: `after_runs`, `after_first_round`, the hints, `stale`.
- `tests/lessons/test_lessons_prompt.py`: the section, only approved lessons of the stage and role, none without lessons, `WithLessons` adds it to the system prompt only.
- `tests/pipeline/`: an SRS run with an approved lesson shows it in the writer's system prompt and not in QA's; `ProjectConfig.lessons` false shows none; an implementation run shows a `CODE` lesson in the coder's system prompt.
- `tests/test_cli_lessons.py`: `propose`, `list`, `approve`, `reject`, `retire`.

## 8. Acceptance

- [x] Sections 2 to 5 built, with the tests of section 7.
- [x] The full suite, ruff, ruff format and mypy strict pass as on main; coverage stays above the floor (2255 passed, 97.03 %).
