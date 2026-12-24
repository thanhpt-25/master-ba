"""The gate against code beyond the design (spec 45 section 5).

The design, the test cases and the decisions in force name the HTTP routes and the role codes the
system has. A change of the coder that adds a route or a role nobody named is refused, with the
reason, so "the coder added two APIs the design lacks" or "the coder let a new role through to
make a test pass" becomes a gate result instead of a question for a human.

Everything here is deterministic and generic: the routes are read from any text with
`METHOD /path` (the `exchange` facet of a Detail Design `api` item, a test case, a decision), the
role codes from the lines that speak of roles. The code side reads the route declarations of the
web frameworks of the stacks (NestJS decorators, FastAPI routers). A project whose documents name
no route (or no role) is not checked on that point: the gate says so as an advisory and never
blocks on what it cannot judge.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from masterba.impl.code_gates import GateReport
from masterba.impl.paths import layer_of
from masterba.impl.stack import StackProfile
from masterba.models import Layer

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_METHOD = "|".join(METHODS)
# `POST /api/timesheets/{id}/approve` in prose, a table cell or Mermaid; stops at spaces, CJK
# punctuation, quotes and closing brackets.
_DOC_ROUTE = re.compile(rf"\b({_METHOD})\s+(/[^\s、。，,;；)）\]】」』'\"`]*)")
# Words that mark a line about roles (English and Japanese).
_ROLE_LINE = re.compile(r"role|ロール|権限|役割", re.IGNORECASE)
# A role code as documents and code write it: upper case with at least three characters.
_CODE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*\b")
_QUOTED_CODE = re.compile(r"""['"`]([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*)['"`]""")
MIN_CODE = 3
# Any word of a role line, to give the coder the documents' own spelling (`admin`, not `ADMIN`).
_WORD = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_]*(?![A-Za-z0-9_])")
# Spec 44 10.33: error and status codes are quoted next to role words too; they are not roles.
_NOT_A_ROLE = re.compile(
    r"^(?:FORBIDDEN|UNAUTHORIZED|CONFLICT|ERROR)$"
    r"|^(?:INVALID|UNKNOWN|MISSING)_"  # spec 44 10.45
    r"|_(?:FORBIDDEN|DENIED|DENY|UNAUTHORIZED|INVALID|REQUIRED|EXPIRED|NOT_FOUND|ERROR|FAILED|CONFLICT)$"
)

# NestJS: `@Controller('timesheets')`, `@Controller({ path: 'x' })`, `@Post(':id/approve')`.
_TS_CONTROLLER = re.compile(r"@Controller\(\s*(?:\{[^}]*?path\s*:\s*)?(?:['\"`]([^'\"`]*)['\"`])?")
_TS_ROUTE = re.compile(r"@(Get|Post|Put|Patch|Delete)\(\s*(?:['\"`]([^'\"`]*)['\"`])?")
# FastAPI: `router = APIRouter(prefix="/x")`, `@router.post("/y")`, `@app.get("/z")`.
_PY_ROUTER = re.compile(r"^(\w+)\s*=\s*APIRouter\((.*)\)", re.MULTILINE)
_PY_PREFIX = re.compile(r"prefix\s*=\s*['\"]([^'\"]*)['\"]")
_PY_ROUTE = re.compile(r"@(\w+)\.(get|post|put|patch|delete)\(\s*['\"]([^'\"]*)['\"]")


Route = tuple[str | None, tuple[str, ...]]


def segments(path: str) -> tuple[str, ...]:
    """Path segments in lower case, every parameter (`:id`, `{id}`, `<int:id>`) as `{}`."""
    out: list[str] = []
    for part in path.split("?")[0].split("/"):
        part = part.strip()
        if not part:
            continue
        out.append("{}" if part[0] in ":{<" else part.lower())
    return tuple(out)


def route_text(route: Route) -> str:
    method, parts = route
    return f"{method or 'ANY'} /{'/'.join(parts)}"


def _covers(known: Route, found: Route) -> bool:
    """Same method (or none named) and one path ends with the other (a global prefix such as
    `/api` may sit on either side)."""
    (k_method, k_parts), (f_method, f_parts) = known, found
    if k_method is not None and f_method is not None and k_method != f_method:
        return False
    if not k_parts or not f_parts:
        return k_parts == f_parts
    shorter, longer = sorted((k_parts, f_parts), key=len)
    return longer[len(longer) - len(shorter) :] == shorter


def _resource(route: Route) -> str:
    """The first fixed segment after a global prefix (`/api/v1/employees/{}` is `employees`)."""
    fixed = [p for p in route[1] if p not in ("{}", "api") and not re.fullmatch(r"v\d+", p)]
    return fixed[0] if fixed else ""


@dataclass(frozen=True)
class DesignScope:
    """What the documents name: the routes and the role codes the system may have."""

    routes: frozenset[Route] = frozenset()
    roles: frozenset[str] = frozenset()
    # Every upper-case code the documents name, roles or not (a role may be named elsewhere).
    codes: frozenset[str] = frozenset()
    # False when the design leaves paths open: an `api` item names none, or there is no such item.
    settled: bool = True
    # The words of the role lines as written; a role code in another case is told the right one.
    words: frozenset[str] = frozenset()

    def spelling(self, code: str) -> str | None:
        """How the documents write `code` when they write it in another case."""
        return min((w for w in self.words if w.lower() == code.lower()), default=None)

    def covers(self, route: Route) -> bool:
        return any(_covers(known, route) for known in self.routes)

    def judges(self, route: Route) -> bool:
        """True when the documents say enough to refuse `route`."""
        return self.settled or _resource(route) in {_resource(known) for known in self.routes}


def design_scope(texts: Iterable[str], apis: Iterable[str] | None = None) -> DesignScope:
    """Read the routes and role codes from the design, test case and decision texts.

    `apis` are the texts of the design's `api` items: they tell whether it settles paths.
    """
    routes: set[Route] = set()
    roles: set[str] = set()
    codes: set[str] = set()
    words: set[str] = set()
    for text in texts:
        for method, path in _DOC_ROUTE.findall(text):
            routes.add((method, segments(path)))
        for line in text.splitlines():
            found = {c for c in _CODE.findall(line) if len(c) >= MIN_CODE}
            codes |= found
            if _ROLE_LINE.search(line):
                roles |= found - set(METHODS)
                words |= set(_WORD.findall(line))
    items = None if apis is None else list(apis)
    settled = items is None or (bool(items) and all(_DOC_ROUTE.search(t) for t in items))
    return DesignScope(
        frozenset(routes), frozenset(roles), frozenset(codes), settled, frozenset(words)
    )


def _join(*parts: str) -> tuple[str, ...]:
    return tuple(s for part in parts for s in segments(part))


def code_routes(path: str, text: str) -> set[Route]:
    """The routes a source file declares (NestJS or FastAPI); empty for any other file."""
    routes: set[Route] = set()
    suffix = PurePosixPath(path).suffix
    if suffix in (".ts", ".tsx"):
        prefix = ""
        for line in text.splitlines():
            if controller := _TS_CONTROLLER.search(line):
                prefix = controller.group(1) or ""
            for method, sub in _TS_ROUTE.findall(line):
                routes.add((method.upper(), _join(prefix, sub)))
    elif suffix == ".py":
        prefixes = {}
        for name, args in _PY_ROUTER.findall(text):
            found = _PY_PREFIX.search(args)
            prefixes[name] = found.group(1) if found else ""
        for name, method, sub in _PY_ROUTE.findall(text):
            routes.add((method.upper(), _join(prefixes.get(name, ""), sub)))
    return routes


def _added_lines(before: str, now: str) -> list[str]:
    old = set(before.splitlines())
    return [line for line in now.splitlines() if line not in old]


def _checked(profile: StackProfile, path: str) -> bool:
    """Backend production code: not a test, not the frontend."""
    if PurePosixPath(path).suffix not in (".ts", ".tsx", ".py") or path.endswith(".d.ts"):
        return False
    return layer_of(profile, path) not in (Layer.TEST, Layer.FRONTEND)


def check_scope(
    workspace: Path,
    profile: StackProfile,
    paths: Iterable[str],
    before: Mapping[str, str],
    scope: DesignScope,
) -> GateReport:
    """Routes and role codes a change adds that no document names (spec 45 section 5)."""
    problems: list[str] = []
    advisories: list[str] = []
    open_routes: list[str] = []
    unchecked_routes = unchecked_roles = False
    for path in paths:
        file = workspace / path
        if not _checked(profile, path) or not file.is_file():
            continue
        now = file.read_text(encoding="utf-8", errors="replace")
        old = before.get(path, "")
        added = code_routes(path, now) - code_routes(path, old)
        if added and not scope.routes:
            unchecked_routes = True
        for route in sorted(added, key=route_text):
            if not scope.routes or scope.covers(route):
                continue
            if not scope.judges(route):
                open_routes.append(route_text(route))
            else:
                problems.append(
                    f"{path}: the route {route_text(route)} is not named by the Detail Design, a "
                    "test case or a decision in force; remove it or use a route the design names"
                )
        for line in _added_lines(old, now):
            if not _ROLE_LINE.search(line):
                continue
            for code in dict.fromkeys(_QUOTED_CODE.findall(line)):
                if len(code) < MIN_CODE or code in scope.codes or _NOT_A_ROLE.search(code):
                    continue
                if not scope.roles:
                    unchecked_roles = True
                    continue
                if written := scope.spelling(code):
                    problems.append(
                        f"{path}: the documents write the role {code} as `{written}`; use exactly "
                        "that spelling, a role compares by its exact text"
                    )
                    continue
                problems.append(
                    f"{path}: the role {code} is not named by the design or a decision in force; "
                    "use only the roles the design names, never a new or wider one"
                )
    if unchecked_routes:
        advisories.append("routes not checked: the documents name no `METHOD /path` route")
    if open_routes:
        advisories.append(
            "routes the design leaves open, chosen by the code: " + ", ".join(open_routes)
        )
    if unchecked_roles:
        advisories.append("roles not checked: the documents name no role code")
    return GateReport(problems, advisories)


__all__ = [
    "DesignScope",
    "Route",
    "check_scope",
    "code_routes",
    "design_scope",
    "route_text",
    "segments",
]
