# Spec 49 — Decisions reach every document, and the built system is ready to use

Status: v0.1 (2026-12-25). Direction of the owner (2026-12-25): fix in MasterBA what using the finished HRM system showed ([live run](../docs/live-runs/2026-12-25-impl-hrm-final.md)), for every project. Extends specs 07, 44 and 46.

## 1. What was found

RUN-0025 ended `done` with every test passing. Using the system showed faults no test and no review had named:

| # | Finding | Cause in MasterBA |
|---|---|---|
| 1 | The employee search still has birth date and hire date, which DR-0092 took out | The DR answers a question that names no item, so it reached **no** document and counted as propagated (132 of the 138 DRs of the project are like this). The Detail Design took it over because its writer reads all decisions; the SRS, the Basic Design and an ST case still ask for both. A DR that does name an item has a second hole: impact analysis follows trace links **down**, so nothing leads to the item above or to its test cases. The code followed the ST case and passed |
| 2 | A search of the log by day takes UTC days | The conventions speak of local time for opening hours and closing dates only, and no review check names it |
| 3 | The system does not start from `compose.yaml` and `.env.example` with what the design needs; the README names one account | The scaffold is fixed. The settings the code reads are known only at the end, and nobody compares |
| 4 | The menu shows every screen to every role, the menu page is empty, lists show codes | The shell of the kit has no roles, and no convention or check asks for them |

## 2. A decision reaches what says the opposite

### 2.1 When a DR is propagated

Before the first document of a DR is revised, propagation looks for statements that contradict it.

- **What is read.** The items above those the DR names, over all trace links up (`BRD`, `SRS`, design), and the test cases that check one of these items directly. Nearest first, at most 60,000 characters. Items of a document the DR revises anyway are left out: the reviser reads that document whole. A DR that names only requirements or test cases has nothing to read: nothing stands above a requirement, and a test case follows its design. Without items to read there is no model call.
- **One call.** The agent `conflict-checker` gets the DR and these items and names those that say the opposite, each with an exact quote and what the decision says instead. An item that is only less detailed is no conflict. Code drops an answer that names an item that was not shown or a quote the item does not hold.
- **What happens with a conflict.** Its document joins the affected documents and is revised in V order like the others, with the item in focus; the DR and its stored impact name it (link type `contradicts`). The order rule of spec 07 section 5.3 is checked again with the new documents.
- **The correction is checked.** The reviser and its reviewer are told the quote and the reason. Code then looks whether the item still holds the quote. If so the patch goes back once: correct it, or keep it and say why. A second refusal stands, so a wrong finding cannot stop a propagation.
- **What a revision adds is covered.** When a document revised earlier in the propagation got a new item, the documents below are told its content, not only its id. A Basic Design or ST document in which no item names a new SRS item goes back once: name it where it is covered, add what is missing, or say why not. The same holds for a Detail Design or IT document below a new Basic Design item and for a UT document below a new Detail Design item. It is the coverage rule of the stages, which a revision did not check. The two questions of code are asked together, once per document; only documents the propagation revises are asked.
- **The customer's words.** A DR the decision agent made alone (`design_gap`, spec 45) changes the Basic Design and the tests, never the BRD or the SRS. A conflict there becomes a question in the ledger of spec 13, which names the item, the quote and the DR; the result of the propagation lists it under `conflicts_left`.
- **Once.** The result is stored as `DR-####.conflicts.json`. A propagation that stops and goes on does not ask again, and one that was under way before this rule keeps its documents. A `review_feedback` DR is not checked: it stays in its phase (spec 15).

This changes the rule of spec 07 that no model takes part in finding the documents. Impact analysis itself stays a graph query; the check only adds to it.

Rejected: following all links up and down for every trigger. It would have every document read and revised by a model for each small decision, about 65,000 tokens per document.

Limit: the check follows trace links. A sentence in an item that has no link to the changed one is not seen.

### 2.2 Before code is written

A DR without items has nothing to start from, and a check per answered question would cost a call each. The design readiness review (spec 47 section 4) already reads the design, the IT and ST cases and the decisions in force once, before the architect. It gets a fifth check, `contradiction`: a design item or a case that still says the opposite of a decision in force.

- The reader and the decision agent get each decision with what it was asked about, up to 1,000 characters instead of 240: a list of conditions was cut before its end.
- A contradiction names the decision and at least one design item. Code refuses one that names a decision that is not in force.
- The decision agent reads each a second time and only says whether it is one. An older decision that a newer one replaced is none. For this it also gets, in full, the test cases a contradiction names, the items above and the cases that check them (at most 30,000 characters): the view of the documents holds only the expected result of a case and nothing of the SRS. Its own words are not used and the fail-closed checks of spec 45 do not apply: nothing is decided here.
- All contradictions become one DR that repeats the decisions word for word, oldest first, propagated like any other and before the DR for the other gaps. Section 2.1 then takes it to the SRS and to the cases of the items above. Its trigger is `clarification`, so it may correct the SRS; when one of the decisions was the agent's own it is `design_gap` and leaves the BRD and the SRS alone.
- A run that has a plan applies one DR, so there everything goes into one `design_gap` DR.

Limits: the check runs where the readiness review runs, so not for a DR on finished code nor when every slice is built. It can miss a contradiction, and a run started without the decision agent stops and lists what was found.

## 3. A day is a day of the project

- The conventions of every stack get a section on dates and times: moments are stored in UTC; everything a user reads or types is in the time zone of the project; a day runs from 00:00 to 00:00 there; one shared function turns a day into its start and end, one formats a moment; a unit test of a search by day has a moment at each end.
- `ProjectConfig.time_zone` is written at the end of the conventions each role reads.
- Review check `DDD-08` (blocking) asks for it.

## 4. The system starts with what its README says

- `compose.yaml` passes the whole `.env` to the backend (`env_file`); the values it sets itself win.
- When the system step ends with every case passing, code reads the names of the settings from the production files and adds those `.env.example` does not list, below one heading: `NAME=` when a read has no default, `# NAME=` when all have one. No value is written, and the names compose sets are left out.
- The README says that every empty line of `.env` has to be filled, that screens belong to roles, and that the passwords of accounts created at start are in `.env.example`.
- When the code reads the login id and password of an account the design creates at start (`<NAME>_LOGIN_ID` and `<NAME>_PASSWORD`, other than the scaffold's `ADMIN`), the same step names these accounts first in the README, and says that the scaffold's account may have no role. Finding of the car booking project (RUN-0005, 2026-12-26): the README named only `ADMIN_LOGIN_ID`, whose account can open no screen; the real first administrator was `INITIAL_ADMIN_LOGIN_ID`.

Not here: migrations instead of `synchronize`, and a screen for the administration of accounts when the design has none.

## 5. The menu shows what the user may open

- An entry of the kit's `AppShell` may name the `roles` that may open the screen; the shell leaves out the entries of other roles. The client keeps the roles the login returns. An entry or a shell without roles shows everything, so existing systems and their tests stay as they are. The backend still checks every request.
- The menu page says to choose a screen on the left. It repeats no entry: a second button of the same name would break tests that look for one.
- Conventions: a screen not every role may use names its roles; a list shows names, not codes. Review check `UI-06` (blocking) covers the roles.

## 6. Acceptance criteria

1. A DR on a Detail Design item whose Basic Design item and ST case contradict it revises both, the Basic Design first; without a conflict only the documents below are revised.
2. An answer with an unknown item or a quote that is not there adds nothing; a second start of the propagation makes no second check.
3. A document that keeps the contradicting words goes back once with the quote; the second reading gets the steps of the cases and the SRS items.
4. A document below a new item gets the content of that item and goes back once when nothing in it names the item.
5. A `design_gap` DR that contradicts the SRS leaves the SRS as it is and opens a question.
6. A design item or case that contradicts a decision in force is found before the architect; the DR for it repeats the decision word for word, and a run without contradictions makes none.
7. After a run that ended `done`, `.env.example` names every setting the production code reads, without values.
8. The shell shows an entry with `roles` only to those roles; the scaffold's type check, lint and unit tests pass.
9. `uv run pytest`, `ruff` and `mypy` pass; the code map and the change management document describe the check.
