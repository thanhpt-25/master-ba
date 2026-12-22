"""Deterministic code gates between green and review (spec 44 section 7).

They read the files a slice touched, never the whole scaffold, and need no model. Each gate
returns problems (the coder must fix them) and advisories (shown to the reviewer).
"""

import ast
import hashlib
import posixpath
import re
import sys
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from masterba.guard.detect import find
from masterba.impl.paths import layer_of
from masterba.impl.sandbox import SandboxResult
from masterba.impl.stack import CHECKED_LAYERS, StackProfile
from masterba.impl.workspace import HEADER_LINES, SOURCE_SUFFIXES
from masterba.models import Layer
from masterba.models.ids import DOMAIN_REF_PATTERN, ITEM_REF_PATTERN

MAX_FILE_LINES = 400
MAX_FUNCTION_LINES = 60
BLOCKING_PII = frozenset({"card", "my_number"})
NODE_BUILTINS = frozenset(
    {
        "assert",
        "async_hooks",
        "buffer",
        "child_process",
        "cluster",
        "console",
        "constants",
        "crypto",
        "dgram",
        "diagnostics_channel",
        "dns",
        "events",
        "fs",
        "http",
        "http2",
        "https",
        "inspector",
        "module",
        "net",
        "os",
        "path",
        "perf_hooks",
        "process",
        "punycode",
        "querystring",
        "readline",
        "stream",
        "string_decoder",
        "timers",
        "tls",
        "tty",
        "url",
        "util",
        "v8",
        "vm",
        "worker_threads",
        "zlib",
    }
)
_TS_SUFFIXES = (".ts", ".tsx", ".js", ".mjs")
_TS_IMPORTS = (
    re.compile(r"""\b(?:import|export)\s[^'"`;]*?\bfrom\s*['"]([^'"]+)['"]"""),
    # a bare `import 'x'` counts only at the start of a statement (spec 44 10.8)
    re.compile(r"""(?:^|;)[ \t]*import\s*['"]([^'"]+)['"]""", re.MULTILINE),
    re.compile(r"""\b(?:require|import)\(\s*['"]([^'"]+)['"]\s*\)"""),
)
_TS_OPENS = re.compile(r"(?:\)\s*(?::\s*[^{=]+)?|=>\s*)\{$")
_TS_NAME = re.compile(r"([A-Za-z_$][\w$]*)\s*(?:=\s*(?:async\s*)?)?(?:<[^>]*>)?\(")
_TS_KEYWORDS = frozenset(
    {"if", "for", "while", "switch", "catch", "return", "else", "do", "with", "super"}
)
_TRACE = re.compile(r"@trace\b(.*)")
_ITEM_REF = re.compile(ITEM_REF_PATTERN.strip("^$"))
_DOMAIN_REF = re.compile(DOMAIN_REF_PATTERN.strip("^$"))
_TEST_FILE = re.compile(r"(\.spec\.tsx?|\.it-spec\.tsx?|\.test\.tsx?|^test_[^/]*\.py)$")


@dataclass
class GateReport:
    problems: list[str] = field(default_factory=list)
    advisories: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.problems

    def extend(self, other: "GateReport") -> None:
        self.problems += other.problems
        self.advisories += other.advisories


@dataclass(frozen=True)
class Import:
    file: str
    target: str  # the module as written
    line: int
    # The workspace path it points to (relative import or import root), else None.
    local: str | None
    leaves: bool = False  # a relative import above the workspace root


def is_test_file(path: str) -> bool:
    """A file of tests the runners collect (not a helper or fixture of the test folder)."""
    return _TEST_FILE.search(PurePosixPath(path).name) is not None


def snapshot(workspace: Path, paths: Iterable[str]) -> dict[str, str]:
    """The text of the given workspace files (the state a diff or a gate compares with)."""
    out: dict[str, str] = {}
    for rel in paths:
        path = workspace / rel
        if path.is_file():
            out[rel] = path.read_text(encoding="utf-8", errors="replace")
    return out


def hashes(workspace: Path, paths: Iterable[str]) -> dict[str, str]:
    return {
        rel: hashlib.sha256((workspace / rel).read_bytes()).hexdigest()
        for rel in paths
        if (workspace / rel).is_file()
    }


def _ts_local(workspace: Path, file: str, spec: str) -> tuple[str | None, bool]:
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(file), spec))
    if joined.startswith(".."):
        return None, True
    for candidate in (joined, *(joined + s for s in _TS_SUFFIXES), joined + "/index.ts"):
        if (workspace / candidate).is_file():
            return candidate, False
    return joined + ".ts", False


def _ts_imports(workspace: Path, file: str, text: str) -> list[Import]:
    found: list[Import] = []
    for pattern in _TS_IMPORTS:
        for match in pattern.finditer(text):
            spec = match.group(1)
            line = text.count("\n", 0, match.start()) + 1
            if spec.startswith("."):
                local, leaves = _ts_local(workspace, file, spec)
                found.append(Import(file, spec, line, local, leaves))
            else:
                found.append(Import(file, spec, line, None))
    return sorted(found, key=lambda i: (i.line, i.target))


def _py_path(workspace: Path, base: str) -> str:
    package = base + "/__init__.py"
    return package if (workspace / package).is_file() else base + ".py"


def _py_imports(workspace: Path, profile: StackProfile, file: str, text: str) -> list[Import]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []  # the typecheck step reports it
    roots = profile.workspace.import_roots
    found: list[Import] = []

    def absolute(module: str, line: int) -> None:
        top, _, rest = module.partition(".")
        if top in roots:
            base = roots[top] + ("/" + rest.replace(".", "/") if rest else "")
            found.append(Import(file, module, line, _py_path(workspace, base)))
        else:
            found.append(Import(file, module, line, None))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                absolute(alias.name, node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                absolute(node.module or "", node.lineno)
                continue
            parts = PurePosixPath(file).parts[:-1]
            up = node.level - 1
            if up >= len(parts):
                found.append(Import(file, "." * node.level, node.lineno, None, True))
                continue
            base = "/".join(parts[: len(parts) - up])
            module = (node.module or "").replace(".", "/")
            target = f"{base}/{module}" if module else base
            if module:
                found.append(
                    Import(
                        file,
                        "." * node.level + (node.module or ""),
                        node.lineno,
                        _py_path(workspace, target),
                    )
                )
            else:
                for alias in node.names:
                    found.append(
                        Import(
                            file,
                            "." * node.level + alias.name,
                            node.lineno,
                            _py_path(workspace, f"{target}/{alias.name}"),
                        )
                    )
    return sorted(found, key=lambda i: (i.line, i.target))


def imports_of(workspace: Path, profile: StackProfile, path: str) -> list[Import]:
    file = workspace / path
    if not file.is_file():
        return []
    text = file.read_text(encoding="utf-8", errors="replace")
    suffix = PurePosixPath(path).suffix
    if suffix == ".py":
        return _py_imports(workspace, profile, path, text)
    if suffix in (*_TS_SUFFIXES, ".jsx"):
        return _ts_imports(workspace, path, text)
    return []


def package_of(target: str) -> str:
    """The package an import names: `@nestjs/common/x` -> `@nestjs/common`, `a.b` -> `a`."""
    if target.startswith("@"):
        return "/".join(target.split("/")[:2])
    return re.split(r"[./]", target, maxsplit=1)[0]


def _normalise(distribution: str) -> str:
    return re.sub(r"\[.*\]$", "", distribution).lower().replace("-", "_")


def allowed_packages(profile: StackProfile) -> set[str]:
    names = profile.workspace.import_names
    out: set[str] = set()
    for dependency in profile.allowed_dependencies:
        out.add(dependency)
        out.add(_normalise(dependency))
        out.update(names.get(dependency, []))
    return out


def is_standard(item: Import) -> bool:
    if PurePosixPath(item.file).suffix == ".py":
        return package_of(item.target) in sys.stdlib_module_names
    name = item.target.removeprefix("node:")
    return item.target.startswith("node:") or package_of(name) in NODE_BUILTINS


def _layer_name(layer: Layer) -> str:
    return layer.value


def check_imports(workspace: Path, profile: StackProfile, paths: Iterable[str]) -> GateReport:
    """The layer and dependency gates over the given files."""
    report = GateReport()
    allowed = allowed_packages(profile)
    domain_ok = set(profile.workspace.domain_packages)
    for path in paths:
        layer = layer_of(profile, path)
        for item in imports_of(workspace, profile, path):
            where = f"{path}:{item.line}"
            if item.leaves:
                report.problems.append(f"{where}: import {item.target!r} leaves the workspace")
                continue
            if item.local is not None:
                target = layer_of(profile, item.local)
                rule = profile.layers.get(layer)
                if (
                    layer in CHECKED_LAYERS
                    and target in CHECKED_LAYERS
                    and target is not layer
                    and rule is not None
                    and target not in rule.may_import
                ):
                    report.problems.append(
                        f"{where}: the {_layer_name(layer)} layer may not import the "
                        f"{_layer_name(target)} layer ({item.target})"
                    )
                continue
            if is_standard(item):
                continue
            package = package_of(item.target)
            if package not in allowed:
                report.problems.append(
                    f"{where}: {package!r} is not an allowed dependency of {profile.id}"
                )
            elif layer is Layer.DOMAIN and package not in domain_ok:
                report.problems.append(
                    f"{where}: the domain layer may not import {package!r} "
                    "(no framework, ORM or HTTP package in the domain)"
                )
    return report


def _header(text: str) -> list[str]:
    return [m[1] for line in text.splitlines()[:HEADER_LINES] if (m := _TRACE.search(line))]


def is_production(profile: StackProfile, path: str) -> bool:
    """A source file that is not a test and not a type declaration (`.d.ts`)."""
    return (
        PurePosixPath(path).suffix in SOURCE_SUFFIXES
        and not path.endswith(".d.ts")
        and layer_of(profile, path) is not Layer.TEST
    )


def check_trace(
    workspace: Path,
    profile: StackProfile,
    paths: Iterable[str],
    known_refs: Collection[str],
    domain_refs: Collection[str],
    before: Mapping[str, str],
) -> GateReport:
    """Every touched production file names the design items it implements."""
    report = GateReport()
    for path in paths:
        file = workspace / path
        if not is_production(profile, path) or not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            continue
        headers = _header(text)
        if not headers:
            report.problems.append(
                f"{path}: no @trace header in the first {HEADER_LINES} lines "
                "(name the design items it implements)"
            )
            continue
        joined = " ".join(headers)
        design = _ITEM_REF.findall(joined)
        domain = _DOMAIN_REF.findall(joined)
        if not design:
            old = _header(before.get(path, ""))
            if any(h.strip().startswith("scaffold") for h in old) and joined.strip().startswith(
                "scaffold"
            ):
                continue
            report.problems.append(f"{path}: the @trace header names no design item")
            continue
        unknown = [r for r in design if r not in known_refs]
        unknown += [r for r in domain if r not in domain_refs]
        report.problems += [f"{path}: @trace names {r}, which does not exist" for r in unknown]
    return report


def check_tests_untouched(expected: Mapping[str, str], now: Mapping[str, str]) -> GateReport:
    report = GateReport()
    for path in sorted(set(expected) | set(now)):
        if expected.get(path) != now.get(path):
            report.problems.append(f"{path}: a test file changed after the red step")
    return report


def check_secrets(workspace: Path, profile: StackProfile, paths: Iterable[str]) -> GateReport:
    """Spec 30's detector; a generic `password = ...` in a test is test data, an advisory."""
    report = GateReport()
    for path in paths:
        test = layer_of(profile, path) is Layer.TEST
        file = workspace / path
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="replace")
        for finding in find(text):
            where = f"{path}:{finding.line}"
            if test and finding.kind == "credential":
                report.advisories.append(f"{where}: a password or secret in test data")
            elif finding.category == "secret" or finding.kind in BLOCKING_PII:
                report.problems.append(
                    f"{where}: a {finding.kind} is written in the code; read it from the "
                    "environment or use an obvious placeholder"
                )
            elif finding.category == "pii":
                report.advisories.append(f"{where}: looks like personal data ({finding.kind})")
    return report


def check_coverage(
    profile: StackProfile, result: SandboxResult, paths: Iterable[str], failure: str
) -> GateReport:
    """Line coverage of the touched `domain` and `application` files (`coverage_layers`)."""
    report = GateReport()
    if not result.passed:
        report.problems.append(f"the coverage run failed: {failure}")
        return report
    for path in paths:
        if not is_production(profile, path) or layer_of(profile, path) not in set(
            profile.coverage_layers
        ):
            continue
        pct = result.coverage.get(path)
        if pct is not None and pct < profile.coverage_min:
            report.problems.append(
                f"{path}: line coverage {pct:g}% is under {profile.coverage_min}% "
                f"({layer_of(profile, path).value} layer); add the code paths the tests reach, "
                "or remove code no test case needs"
            )
    return report


def _py_long_functions(text: str) -> list[tuple[str, int]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    out: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.end_lineno:
            length = node.end_lineno - node.lineno + 1
            if length > MAX_FUNCTION_LINES:
                out.append((node.name, length))
    return out


def _ts_function_name(line: str) -> str | None:
    """The name of a function or method whose body opens on this line, else None."""
    text = line.strip()
    if text.startswith(("}", "//", "*")) or not _TS_OPENS.search(text):
        return None
    found = _TS_NAME.search(text)
    if found is None:
        return None
    name = found.group(1)
    return None if name in _TS_KEYWORDS else name


def _ts_long_functions(text: str) -> list[tuple[str, int]]:
    lines = text.splitlines()
    out: list[tuple[str, int]] = []
    for start, line in enumerate(lines):
        name = _ts_function_name(line)
        if name is None:
            continue
        depth = 0
        for end in range(start, len(lines)):
            depth += lines[end].count("{") - lines[end].count("}")
            if depth <= 0:
                length = end - start + 1
                if length > MAX_FUNCTION_LINES:
                    out.append((name, length))
                break
    return out


_OWN_USER_SHAPE = re.compile(r"\buser\??\s*:\s*\{")


def check_auth_contract(workspace: Path, profile: StackProfile, paths: Iterable[str]) -> GateReport:
    """Spec 44 10.37: a controller reads the claims the token carries, not a shape of its own."""
    report = GateReport()
    if "typescript" not in profile.languages:
        return report
    for path in paths:
        file = workspace / path
        if (
            layer_of(profile, path) is not Layer.INTERFACE
            or "/identity/" in path
            or not path.endswith(".ts")
            or not file.is_file()
        ):
            continue
        for number, line in enumerate(
            file.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            if _OWN_USER_SHAPE.search(line):
                report.problems.append(
                    f"{path}:{number}: a shape of its own for the request user; use "
                    "AuthenticatedRequest and TokenClaims of the identity context (sub, loginId, "
                    "roles), so the controller reads only what the token carries"
                )
    return report


def check_size(workspace: Path, profile: StackProfile, paths: Iterable[str]) -> GateReport:
    """Long files and functions: a refactor signal for the reviewer, never a failure."""
    report = GateReport()
    for path in paths:
        file = workspace / path
        if not is_production(profile, path) or not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="replace")
        count = len(text.splitlines())
        if count > MAX_FILE_LINES:
            report.advisories.append(f"{path}: {count} lines (over {MAX_FILE_LINES})")
        suffix = PurePosixPath(path).suffix
        found = _py_long_functions(text) if suffix == ".py" else _ts_long_functions(text)
        report.advisories += [
            f"{path}: function {name} has {length} lines (over {MAX_FUNCTION_LINES})"
            for name, length in found
        ]
    return report


__all__ = [
    "GateReport",
    "Import",
    "allowed_packages",
    "check_auth_contract",
    "check_coverage",
    "check_imports",
    "check_secrets",
    "check_size",
    "check_tests_untouched",
    "check_trace",
    "hashes",
    "imports_of",
    "is_production",
    "is_test_file",
    "package_of",
    "snapshot",
]
