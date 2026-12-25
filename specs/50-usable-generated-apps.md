# Spec 50 — Generated applications show names and upgrade their database safely

Status: v0.1 (2026-12-25). Direction of the owner (2026-12-25): the applications MasterBA generates are still rough; fix the causes in MasterBA, for every project. Extends specs 33, 44, 46 and 49.

## 1. What was found

Checked against the code and the design of RUN-0025 ([live run](../docs/live-runs/2026-12-25-impl-hrm-final.md)) and against `main` after spec 49.

| # | Finding | Cause in MasterBA | State before this spec |
|---|---|---|---|
| 1 | Lists show `D00001` for a department and `P001` for a position, and a search by department wants the code typed in | The Basic Design says 所属部署 and never whether that is the name or the code. The backend slice is built first and returns the stored code only, so no screen can show a name. The rule of spec 49 stands under "Frontend" and no check asks for it | convention only |
| 2 | Tables are created by `synchronize` / `create_all`. A later version of the application changes a database with data by guesswork: TypeORM drops and re-creates a column whose length changes | Neither scaffold has migrations and no step writes one | open |
| 3 | No shared look | | done: specs 46.1 and 46.2 |
| 4 | The menu page is empty | | done: spec 49 section 5 |

## 2. A user sees and chooses names

- **Design.** The `basic-design` prompt: an item of a screen that stands for an entry of another data entity (a department, a position) says in `rule` what the user sees and how it is chosen. Without another request in the SRS that is the name, chosen from a list. This is wording for a value the SRS names already, not a new feature.
- **Conventions, for backend and frontend alike.** A response that a screen shows carries the name next to the code or id of the entry; an input that names such an entry is a `<select>` in a `Field`, filled from the API, with the name as text and the code as value; a stored state or type is shown with its label. An interface for another system keeps exactly the fields its design lists.
- **Review check `UI-07`** (blocking). It reaches the coder's first brief like the other blocking checks.
- **Advisory of the `ui` gate.** A table column whose `key` ends in `Code` or `Id`, whose cell shows that value as it is and whose header does not speak of a code, an id or a number is named to the reviewer. It never blocks: whether the design wants the code is a question of reading.

## 3. Migrations

### 3.1 How the application creates its tables

One protected file per stack decides (`database.ts`, `schema.py`):

| `DB_SYNC` | Migration files | At start |
|---|---|---|
| `true` | any | tables from the ORM entities (IT and ST in the sandbox, as before) |
| not set | none | the same, so a run that is not finished can still be started |
| not set | at least one | the pending migrations run, each in a transaction |
| `false` | any | the pending migrations run |

`compose.yaml` does not set `DB_SYNC`, so a finished system uses its migrations. SQLite in the unit tests of `fastapi-react` always creates the tables.

### 3.2 Who writes them

No model does. After IT and ST passed, the sandbox step `migration` runs against an empty PostgreSQL:

1. start the application with the migrations that exist;
2. compare the tables with the entities and write the difference as one new file;
3. empty the database, start the application again with all migrations and its start-up seeds, and compare again: nothing may be left.

Without a difference no file is written. MasterBA takes only new files of the migration folder from the sandbox; an existing migration is never changed. The agents may not write there, nor in the generator or the file of 3.1.

When the step fails, the run is still `done` (every test passed) and the first advisory of the run report says that the migration is missing and why.

### 3.3 Data is not lost silently

- A longer or shorter text column and a change between number types become `ALTER COLUMN ... TYPE`. PostgreSQL refuses a value that no longer fits, and the transaction is rolled back.
- Before a column or a table is dropped, the migration looks whether it holds data. If it does, the migration stops, names the column, and nothing is changed. The operator saves the data and starts once with `PGOPTIONS=-c app.allow_data_loss=true`.
- The run report names each such change. A renamed column is one of them: a difference cannot tell a new name from a new column.

### 3.4 Limits

- A code tree made before this spec has no file of 3.1; it stays as it is and gets no migration.
- A database that `synchronize` created has no record of migrations. The first migration then stops on the first table that exists. The README says so.
- Values that a migration must compute (a new required column without a default) are not written; PostgreSQL refuses the change when the table has rows.

## 4. Acceptance criteria

1. A column `departmentCode` with the header 所属部署 that shows the raw value is named to the reviewer; one with a `render` that shows a name, or with the header 部署コード, is not. `UI-07` is in the coder's first brief.
2. In the real sandbox, both scaffolds get a first migration, and an application started from it has no difference to its entities.
3. After an entity changed, a second file holds only the change. A longer column keeps its data. Dropping a column with data stops, and goes on with the option of 3.3.
4. A stack or a workspace without the files of 3.1 never runs the step. A failed step leaves the run `done` with the reason as its first advisory.
5. `uv run pytest`, `ruff` and `mypy` pass, and so do the scaffolds' own checks in the sandbox.
