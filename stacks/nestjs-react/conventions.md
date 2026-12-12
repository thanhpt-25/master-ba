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
- Integration tests: `backend/test/it/*.it-spec.ts` (PostgreSQL through TypeORM; run in a later step).
- Name every test after its test case: `it('TC-UT-0003 rejects an empty title', ...)`; a `describe` may group them.
- Import production code with relative paths, e.g. `../../../src/order-history/domain/order`.

## Trace header

Every production file starts with `// @trace DOC-DETAIL_DESIGN-0001#item.3, DOC-BASIC_DESIGN-0001#item.2`.
