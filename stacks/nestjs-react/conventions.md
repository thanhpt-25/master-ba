# Conventions: nestjs-react

Backend: NestJS 11 (CommonJS), TypeScript 5.9 strict, TypeORM 0.3, PostgreSQL. Tests: Jest 30 with ts-jest.
The dependencies are fixed by the sandbox image; never change a `package.json` or a lockfile.

## Folders

- A bounded context `order_history` lives in `backend/src/order-history/` (kebab case), one folder per layer:
  `domain/`, `application/`, `infrastructure/`, `interface/`.
- `domain/`: aggregates, entities, value objects, domain events, repository **interfaces**. Plain TypeScript:
  no `@nestjs/*`, no `typeorm`, no `express`. Errors extend `DomainError` from `backend/src/shared/domain/domain-error.ts`.
- `application/`: one service class per use case (`register-order.service.ts`), taking repository interfaces and ports
  in its constructor. Imports only `domain`.
- `infrastructure/`: TypeORM entities (`*.orm-entity.ts`) and repository implementations (`typeorm-*.repository.ts`).
- `interface/`: controllers, DTOs, the context's Nest module (`<context>.module.ts`), imported by `backend/src/app.module.ts`.
- Every route needs a valid JWT unless it is marked `@Public()` (`backend/src/identity/interface/public.decorator.ts`).
- File names are kebab case; classes PascalCase.

## Tests

- Unit tests: `backend/test/unit/<context>/*.spec.ts`. No database, no network, no real clock: use in-memory fakes of
  the repository interfaces in the same folder (`in-memory.ts`).
- Integration tests: `backend/test/it/*.it-spec.ts` (PostgreSQL through TypeORM; they run after the last slice).
- Name every test after its test case: `it('TC-UT-0003 rejects an empty title', ...)`; a `describe` may group them.
- Import production code with relative paths, e.g. `../../../src/order-history/domain/order`.

## Frontend (React)

- React 19 with Vite and TypeScript strict. A context's screens live in `frontend/src/<context>/` (kebab case):
  one component per screen (`OrderListPage.tsx`), and its unit test next to it (`OrderListPage.test.tsx`,
  Vitest with Testing Library, named after its `TC-UT-` case like the backend tests).
- Call the API only through `frontend/src/api/client.ts` (`ApiClient`): add one method per endpoint there; it sends
  the bearer token. A screen takes the `ApiClient` as a prop, so its test passes a fake.
- `frontend/src/App.tsx` shows the menu after sign-in: add a button or link per screen there.
- Labels, headings and messages are the Japanese texts of the Basic Design screens; give every input a `<label>`.
- Every production file starts with the `@trace` header, as in the backend.

## System tests (ST)

- After the last slice the end-to-end writer adds Playwright tests in `e2e/tests/*.e2e.ts`, one or more per `TC-ST-`
  case, named after it: `test('TC-ST-0003 an administrator registers an order', ...)`.
  Code the tests share lives in a helper such as `e2e/tests/support.ts`, never in a `*.e2e.ts` file
  (Playwright refuses a test that imports a test file).
- They run against the whole system: the backend on port 3000 with a fresh PostgreSQL, the frontend on port 5173.
  Sign in through the login screen with `ADMIN_LOGIN_ID` and `ADMIN_PASSWORD` from the environment.

## Trace header

Every production file starts with `// @trace DOC-DETAIL_DESIGN-0001#item.3, DOC-BASIC_DESIGN-0001#item.2`.

## Authorisation

- A scope or role lookup uses only the identity the design names (the account row or the token claim it lists). When that identity is missing the result is empty: no fallback to the login name or to a guessed column, and no empty `catch` that lets the request through.
- A guard or permission list admits only the roles the design names for the functions it protects. Never add a role to a guard that also protects other functions to make a test pass: split the guard per function. An operation that creates or changes accounts or roles never lets the caller grant a role above its own and never creates the top administrator role.
