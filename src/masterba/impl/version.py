"""The version of the harness: a hash of its code, prompts and stacks (spec 47 section 6.3)."""

import hashlib
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PARTS = (
    ("src/masterba", ("*.py",)),
    ("agents", ("*.md",)),
    ("skills", ("*.toml", "*.md")),
    ("stacks", ("profile.toml", "conventions.md")),
)


@lru_cache(maxsize=1)
def harness_version() -> str:
    """Changes when anything that decides how a run behaves changes."""
    digest = hashlib.sha256()
    for folder, patterns in PARTS:
        base = ROOT / folder
        files = {p for pattern in patterns for p in base.rglob(pattern)}
        for path in sorted(f for f in files if "node_modules" not in f.parts):
            digest.update(path.relative_to(ROOT).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


__all__ = ["harness_version"]
