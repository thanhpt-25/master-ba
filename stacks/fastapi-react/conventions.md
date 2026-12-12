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
- Integration tests: `backend/tests/it/test_*.py` (PostgreSQL; run in a later step).
- Name every test after its test case: `def test_TC_UT_0003_rejects_an_empty_title() -> None:`.
- Import production code as `from app.order_history.domain.order import Order`.

## Trace header

Every production file starts with `# @trace DOC-DETAIL_DESIGN-0001#item.3, DOC-BASIC_DESIGN-0001#item.2`.
