"""An e2e test calls only routes the application has (spec 44 section 10.42).

The test writer used to invent a route (`POST /auth/users`) that no controller had, and the
system step then spent rounds of tokens on `Cannot POST`. Everything here is static and
deterministic: the calls are read from the e2e file, the routes from the production files of the
workspace (`design_scope.code_routes`).
"""

import re
from collections.abc import Iterable
from pathlib import Path

from masterba.impl.design_scope import Route, _covers, code_routes, route_text, segments
from masterba.impl.paths import layer_of
from masterba.impl.stack import StackProfile
from masterba.models import Layer

# `api(token, 'POST', '/employees', body)` and `request.post('/employees')`.
_METHOD_PATH = re.compile(
    r"""['"`](GET|POST|PUT|PATCH|DELETE)['"`]\s*,\s*(['"`])(/[^'"`\n]*)\2""", re.IGNORECASE
)
_VERB_CALL = re.compile(
    r"""\.(get|post|put|patch|delete)\(\s*(['"`])(/[^'"`\n]*)\2""", re.IGNORECASE
)
_PARAM = re.compile(r"\$\{[^}]*\}")
MAX_LISTED = 6


def e2e_calls(text: str) -> list[tuple[int, Route]]:
    """The HTTP calls of an e2e file: (line number, (METHOD, path segments))."""
    found: list[tuple[int, Route]] = []
    for number, line in enumerate(text.splitlines(), 1):
        for pattern in (_METHOD_PATH, _VERB_CALL):
            for match in pattern.finditer(line):
                path = _PARAM.sub("{}", match.group(3))
                parts = segments(path)
                if parts:
                    found.append((number, (match.group(1).upper(), parts)))
    return found


def app_routes(workspace: Path, profile: StackProfile, files: Iterable[str]) -> set[Route]:
    """The routes the production files of the workspace declare."""
    routes: set[Route] = set()
    for rel in files:
        if layer_of(profile, rel) is Layer.TEST or not rel.endswith((".ts", ".py")):
            continue
        path = workspace / rel
        if path.is_file():
            routes |= code_routes(rel, path.read_text(encoding="utf-8", errors="replace"))
    return routes


def route_problems(path: str, text: str, known: set[Route]) -> list[str]:
    """One problem per call of `text` that no route of `known` answers."""
    if not known:
        return []
    out: list[str] = []
    for number, call in e2e_calls(text):
        if any(_covers(route, call) for route in known):
            continue
        first = call[1][0]
        near = sorted(route_text(r) for r in known if first in r[1][:2])
        listed = near or sorted(route_text(r) for r in known)
        out.append(
            f"{path}:{number}: the application has no route {route_text(call)}. Its routes"
            f"{' for that path' if near else ''}: {', '.join(listed[:MAX_LISTED])}"
            f"{', ...' if len(listed) > MAX_LISTED else ''}. Call one of them; a function the "
            "application lacks is asked from the coder, not invented in the test"
        )
    return out


_DECORATOR = re.compile(r"^\s*@(\w+)")
_ROLE_DECORATOR = re.compile(r"@(?:Require)?Roles\(([^)]*)\)")
_CONTROLLER = re.compile(r"@Controller\(\s*(?:\{[^}]*?path\s*:\s*)?(?:['\"`]([^'\"`]*)['\"`])?")
_ROUTE = re.compile(r"@(Get|Post|Put|Patch|Delete)\(\s*(?:['\"`]([^'\"`]*)['\"`])?")
_QUOTED = re.compile(r"['\"`]([^'\"`]+)['\"`]")


def route_table(workspace: Path, profile: StackProfile, files: Iterable[str]) -> list[str]:
    """Spec 44 10.43: `METHOD /path (roles: A, B)` for every route of the production code."""
    lines: set[str] = set()
    for rel in files:
        if layer_of(profile, rel) is Layer.TEST or not rel.endswith(".ts"):
            continue
        path = workspace / rel
        if path.is_file():
            lines |= _table_of(path.read_text(encoding="utf-8", errors="replace"))
    return sorted(lines)


def _table_of(text: str) -> set[str]:
    out: set[str] = set()
    prefix = ""
    class_roles: list[str] = []
    group: list[str] = []

    def flush() -> None:
        nonlocal prefix, class_roles
        joined = "\n".join(group)
        roles = [r for m in _ROLE_DECORATOR.finditer(joined) for r in _QUOTED.findall(m.group(1))]
        if controller := _CONTROLLER.search(joined):
            prefix = controller.group(1) or ""
            class_roles = roles
        for method, sub in _ROUTE.findall(joined):
            parts = segments("/".join([prefix, sub]))
            names = list(dict.fromkeys([*class_roles, *roles]))
            shown = ", ".join(names) if names else "no role named"
            out.add(f"{method.upper()} /{'/'.join(parts)} (roles: {shown})")
        group.clear()

    for line in text.splitlines():
        if _DECORATOR.match(line):
            group.append(line)
        elif group:
            flush()
    flush()
    return out


_ROLES_OF = re.compile(r"\(roles: ([^)]*)\)")


def route_roles(line: str) -> list[str]:
    """The role names of one line of `route_table` (none for `no role named`)."""
    found = _ROLES_OF.search(line)
    if not found or found.group(1) == "no role named":
        return []
    return [r.strip() for r in found.group(1).split(",") if r.strip()]
