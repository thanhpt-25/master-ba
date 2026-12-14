"""Workspace paths: glob matching, layers and the paths an agent may write (spec 44 section 4)."""

import functools
import re
from pathlib import PurePosixPath

from masterba.impl.stack import StackProfile
from masterba.models import Layer

# Folders that never belong to the source tree (dependencies, runner output, caches).
JUNK_PARTS = frozenset(
    {
        "node_modules",
        "reports",
        "dist",
        "build",
        "coverage",
        ".vite-cache",
        ".git",
        "__pycache__",
        ".venv",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "test-results",
        "playwright-report",
    }
)
MAX_FILE_CHARS = 60_000  # one file an agent writes
# Layers matched first: a test file under `frontend/src` is a test, not frontend code.
_ORDER = (
    Layer.TEST,
    Layer.DOMAIN,
    Layer.APPLICATION,
    Layer.INFRASTRUCTURE,
    Layer.INTERFACE,
    Layer.FRONTEND,
)


@functools.lru_cache(maxsize=512)
def _pattern(glob: str) -> re.Pattern[str]:
    out = []
    i = 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def glob_match(path: str, glob: str) -> bool:
    """`*` stays in one folder, `**` crosses folders (`a/**` matches everything under `a`)."""
    return _pattern(glob).match(path) is not None


def layer_of(profile: StackProfile, path: str) -> Layer:
    for layer in _ORDER:
        rule = profile.layers.get(layer)
        if rule is not None and any(glob_match(path, g) for g in rule.paths):
            return layer
    return Layer.OTHER


def is_junk(path: str) -> bool:
    return any(part in JUNK_PARTS for part in PurePosixPath(path).parts)


def path_problem(path: str) -> str | None:
    """Why a path an agent named cannot be written, or None."""
    pure = PurePosixPath(path)
    if not path or path != path.strip() or "\\" in path or pure.is_absolute():
        return f"{path!r} is not a relative path"
    if any(part in {"", ".", ".."} for part in path.split("/")):
        return f"{path!r} must not contain '.', '..' or empty parts"
    if is_junk(path) or any(part.startswith(".") for part in pure.parts[:-1]):
        return f"{path!r} is in a generated or hidden folder"
    return None


def protected(profile: StackProfile, path: str) -> bool:
    return any(glob_match(path, g) for g in profile.workspace.protected)
