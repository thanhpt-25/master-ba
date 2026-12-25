# Conventions: fastapi-react

Backend: FastAPI, Python 3.12, SQLAlchemy 2.1, Pydantic 2, PostgreSQL. Tests: pytest 9. Lint and types: ruff and mypy strict.
The dependencies are fixed by the sandbox image; never change `requirements*.txt`, `constraints.txt` or `pyproject.toml`.

## Folders

- A bounded context `order_history` lives in the package `backend/app/order_history/` (snake case), one subpackage
  per layer: `domain/`, `application/`, `infrastructure/`, `interface/`. Every package has an `__init__.py`.
- `domain/`: aggregates, entities, value objects (frozen dataclasses), domain events, repository **protocols**.
  Plain Python: no `fastapi`, no `sqlalchemy`, no `pydantic`. Errors subclass `DomainError` from `app.shared.domain.errors`.
- `application/`: one service class per use case (`register_order.py`), taking repository protocols and ports in
  `__init__`. Imports only `domain`.
- `infrastructure/`: SQLAlchemy mappings (`orm.py`) and repository implementations (`sqlalchemy_*_repository.py`).
- `interface/`: the FastAPI router (`api.py`), included by `app/main.py`. Protected routes depend on
  `current_user` from `app.identity.interface.auth`.
- Every function and method has type annotations (mypy strict); lines are at most 100 characters.

## Tests

- Unit tests: `backend/tests/unit/<context>/test_*.py`, with an `__init__.py` in the folder. No database, no network,
  no real clock: use in-memory fakes of the repository protocols (`fakes.py` in the same folder).
- Integration tests: `backend/tests/it/test_*.py` (PostgreSQL; they run after the last slice).
- Name every test after its test case: `def test_TC_UT_0003_rejects_an_empty_title() -> None:`.
- Import production code as `from app.order_history.domain.order import Order`.

- An integration test signs in through the real login and sends the token; it never replaces the application's
  guard or builds a request user by hand (the change is refused): a controller must work with the claims the
  token really carries.
- The sandbox runs in UTC. A clock time of the design (opening hours, a closing date) is local time of the business: write
  it with that offset (`2026-12-24T07:59:00+09:00` for Japan), never with `Z`.
- Prepare the start data of an integration test the way the running system does: through its start-up seed and its API,
  with every environment value those need set in the test file. Do not call a use case with a made-up input.
- Check an HTTP status so that a failure also shows what the server answered:
  `assert res.status_code == 200, res.text`.

## Frontend (React)

- React 19 with Vite and TypeScript strict. A context's screens live in `frontend/src/<context>/` (kebab case):
  one component per screen (`OrderListPage.tsx`), and its unit test next to it (`OrderListPage.test.tsx`,
  Vitest with Testing Library, named after its `TC-UT-` case like the backend tests).
- Call the API only through `frontend/src/api/client.ts` (`ApiClient`): add one method per endpoint there; it sends
  the bearer token. A screen takes the `ApiClient` as a prop.
- The test of a screen passes a real `ApiClient` with a fake `fetch` that answers the routes of the design, as
  `frontend/src/auth/LoginPage.test.tsx` does: `new ApiClient('http://api', fetchFn)`. Never cast an object to
  `ApiClient`: the names of its methods are the coder's, and a wrong name only shows when the test runs.
- `frontend/src/App.tsx` shows the application shell after sign-in: add one `{ id, label }` entry per screen to its
  `NAV` array and show the screen when `page` is its id. A screen not every role may use gets `roles` too: the codes
  the design gives for its functions (`{ id, label, roles: ['HR'] }`), so the menu shows a user only what they may open.
- What a list, a detail or an input shows of a department, a position or a state: see "Names and codes".
- Labels, headings and messages are the Japanese texts of the Basic Design screens; give every input a `<label>`.
- Look and feel (spec 46): build every screen from the kit in `frontend/src/ui/` (it is protected: use it, do not edit it):
  `AppShell`, `PageTitle` (the one `h1`), `Field` (label, 必須 mark, error text) for every input, `Button`
  (`primary` on the right, `secondary` next to it, `danger` for deletes), `Table` for lists, `Notice` for results,
  `EmptyState` and `Spinner`. `main.tsx` imports `ui/tokens.css` and `ui/base.css`.
- No inline `style`, no raw `<table>`, `<button>` or `<input>` outside the kit, no colour or font written by hand:
  take them from the CSS variables of `tokens.css`; extra styles go in a CSS file next to the screen and use the variables.
- Every screen that loads data shows a `Spinner` while loading, a `Notice kind="error"` when the request fails and an
  `EmptyState` (or the `Table` empty text) when there is nothing; every action that changes data shows a
  `Notice kind="success"` afterwards; every form field shows its error text through `Field`.
- Load data like this. The lint refuses a `set...` call that runs directly in an effect (`setLoading(true)`, or a function
  that starts with one): set state only in the callbacks, start with `null` for "loading", and reload by raising `version`.

  ```tsx
  const [rows, setRows] = useState<Row[] | null>(null); // null: show the Spinner
  const [error, setError] = useState('');
  const [version, setVersion] = useState(0); // setVersion((v) => v + 1) after a change loads again
  useEffect(() => {
    let active = true;
    api.listRows().then(
      (found) => active && setRows(found),
      (e: Error) => active && setError(e.message),
    );
    return () => {
      active = false;
    };
  }, [api, version]);
  ```
- Every production file starts with the `@trace` header, as in the backend.

## System tests (ST)

- After the last slice the end-to-end writer adds Playwright tests in `e2e/tests/*.e2e.ts`, one or more per `TC-ST-`
  case, named after it: `test('TC-ST-0003 an administrator registers an order', ...)`.
  Code the tests share lives in a helper such as `e2e/tests/support.ts`, never in a `*.e2e.ts` file
  (Playwright refuses a test that imports a test file).
- They run against the whole system: the backend on port 3000 with a fresh PostgreSQL, the frontend on port 5173.
  Sign in through the login screen with `ADMIN_LOGIN_ID` and `ADMIN_PASSWORD` from the environment.

## Environment

- The scaffold reads these values, and their names are fixed: `DATABASE_URL` (database address), `JWT_SECRET` (signs and
  checks the access token, at least 32 characters), `ADMIN_LOGIN_ID` and `ADMIN_PASSWORD` (the first administrator,
  created at start when missing), `FRONTEND_ORIGIN` (allowed origin) and `VITE_API_URL` (API address of the frontend).
- An account of another role that the design creates at start reads `<ROLE>_LOGIN_ID` and `<ROLE>_PASSWORD`.
- A setting only the design needs has the name the design gives it.

## Names and codes

- A user sees and chooses names. Where the design names an entry of a master (所属部署, 役職) and does not say コード or ID, it
  means the name. A response that a screen shows carries the name next to the code or id (`departmentCode`,
  `departmentName`), looked up in the backend; the slice that builds the response adds it, not the one that builds the screen.
- An input that names such an entry is a `<select>` in a `Field` (`control`), filled from the API: the name is the text,
  the code or id is the value. The user never types a code by hand, unless the design asks for the code itself.
- A stored state or type (`ACTIVE`) is shown with its label of the design.
- An interface for another system returns exactly the fields its design lists.

## Errors

- Where the design names a status or a body, use it. Where it says nothing: 400 input that breaks a rule, 401 not signed in
  or a wrong login, 403 no right, 404 not found, 409 a duplicate, a state that does not allow the action or a
  concurrent change.
- The body is the body of `HTTPException`, `{"detail": message}`; FastAPI itself answers 422 when a body has the wrong shape. The message is the text of the design.

## Database tables

- The tables come from the SQLAlchemy models on `Base`; a model states its lengths, nullability, unique constraints and
  indexes. Write no migration and no `CREATE TABLE`: MasterBA writes the files in `backend/migrations/versions/` after the
  last test.
- `app/main.py` calls `prepare_schema(engine)` of `backend/app/shared/infrastructure/schema.py`, which decides how tables
  are created. Never call `Base.metadata.create_all` in production code.
- A new required column of a model that may already have rows gets a `server_default`.

## Dates and times

- Moments are stored and compared in UTC. Everything a user reads or types is in the time zone of the project (named at
  the end of these conventions): a shown time, a day to search by, "today", a deadline, a retention period in days.
- A day a user gives is a day of that zone: it starts at 00:00 there and ends before 00:00 of the next day there. For
  Japan, `2026/12/25` is `2026-12-24T15:00:00Z` up to, not including, `2026-12-25T15:00:00Z`. Never cut a day with
  `date.today()`, `datetime.combine(day, time.min)` without the zone, or `.date()` of a UTC moment.
- One shared function turns a day into its start and end, and one formats a moment; no file has its own.
- A unit test of a search by day has a moment just after 00:00 and one just before 24:00 of that day in the zone.

## Trace header

Every production file starts with `# @trace DOC-DETAIL_DESIGN-0001#item.3, DOC-BASIC_DESIGN-0001#item.2`.

## Authorisation

- A scope or role lookup uses only the identity the design names (the account row or the token claim it lists). When that identity is missing the result is empty: no fallback to the login name or to a guessed column, and no empty `catch` that lets the request through.
- A guard or permission list admits only the roles the design names for the functions it protects. Never add a role to a guard that also protects other functions to make a test pass: split the guard per function. An operation that creates or changes accounts or roles never lets the caller grant a role above its own and never creates the top administrator role.
