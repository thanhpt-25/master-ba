"""The settings the generated system reads from its environment (spec 49 section 4).

`compose.yaml` passes `.env` to the backend whole, so a setting reaches the application as soon as
`.env.example` names it. The names come from the code, not from a model.
"""

import re
from collections.abc import Iterable
from pathlib import Path

EXAMPLE = ".env.example"
_NAME = r"([A-Z][A-Z0-9_]*)"
_READS = (
    re.compile(rf"process\.env\.{_NAME}\b(\s*(?:\?\?|\|\|))?"),
    re.compile(rf"process\.env\[\s*['\"]{_NAME}['\"]\s*\](\s*(?:\?\?|\|\|))?"),
    re.compile(rf"\bos\.environ\[\s*['\"]{_NAME}['\"]\s*\]()"),
    re.compile(rf"\bos\.(?:environ\.get|getenv)\(\s*['\"]{_NAME}['\"]\s*(,)?"),
)
# Given by compose.yaml itself, or a switch of the scaffold with a default.
GIVEN = frozenset({"DATABASE_URL", "FRONTEND_ORIGIN", "PORT", "DB_SYNC", "NODE_ENV", "TZ"})
_LISTED = re.compile(rf"^#?\s*{_NAME}=", re.MULTILINE)
_GIVEN_VALUE = re.compile(rf"^{_NAME}=[ \t]*([^\s#].*)$", re.MULTILINE)
HEADING = "# この設計で使う設定です。先頭が # の行は省略できます（使うときは # を外します）。"


def settings_read(workspace: Path, files: Iterable[str]) -> dict[str, bool]:
    """Name -> True when some read of it has no default, over the given production files."""
    found: dict[str, bool] = {}
    for rel in files:
        path = workspace / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in _READS:
            for name, default in pattern.findall(text):
                found[name] = found.get(name, False) or not default
    return {name: found[name] for name in sorted(found) if name not in GIVEN}


_SECRET = re.compile(r"PASSWORD|SECRET|TOKEN|KEY")


def settings_in_tests(workspace: Path, files: Iterable[str], tests: Iterable[str]) -> list[str]:
    """One line per setting the code reads: who reads it, and a value a test gives it.

    Spec 47 section 6.17: a test writer that sees them does not guess a format or an account.
    """
    readers: dict[str, str] = {}
    for rel in files:
        for name in settings_read(workspace, [rel]):
            readers.setdefault(name, rel)
    texts = {t: (workspace / t).read_text(encoding="utf-8", errors="replace") for t in tests}
    lines = []
    for name, reader in sorted(readers.items()):
        given = re.compile(rf"\b{name}\b['\"\]]*\s*[=:,]\s*(['\"])([^'\"\n]+)\1")
        found = next(((t, m.group(2)) for t, x in texts.items() if (m := given.search(x))), None)
        line = f"- {name}: read by {reader}"
        if found:
            value = "a secret" if _SECRET.search(name) else f"`{found[1]}`"
            line += f"; {found[0]} gives {value}"
        lines.append(line)
    return lines


def example_values(workspace: Path, names: Iterable[str]) -> dict[str, str]:
    """The values `.env.example` gives to these settings (spec 47 section 6.15)."""
    path = workspace / EXAMPLE
    if not path.is_file():
        return {}
    given = dict(_GIVEN_VALUE.findall(path.read_text(encoding="utf-8", errors="replace")))
    values = {
        name: given[name].split(" #")[0].strip().strip("\"'") for name in names if name in given
    }
    return {name: value for name, value in values.items() if value}


def complete_example(workspace: Path, files: Iterable[str]) -> list[str]:
    """Add the settings `.env.example` lacks; returns their names. A value is never written."""
    path = workspace / EXAMPLE
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    listed = set(_LISTED.findall(text))
    missing = {n: need for n, need in settings_read(workspace, files).items() if n not in listed}
    if not missing:
        return []
    lines = [f"{name}=" if need else f"# {name}=" for name, need in missing.items()]
    head = [] if HEADING in text else ["", HEADING]
    path.write_text("\n".join([text.rstrip("\n"), *head, *lines]) + "\n", encoding="utf-8")
    return list(missing)


README = "README.md"
# The part of the scaffold's README that says who signs in: up to the first list item.
_SIGN_IN = re.compile(
    r"^ブラウザで (http\S+) を開き、.*?(?=^- 画面は役割)", re.MULTILINE | re.DOTALL
)
_SCAFFOLD_ACCOUNT = "ADMIN"


def complete_readme(workspace: Path, files: Iterable[str]) -> list[str]:
    """Name the accounts the design creates at start in the README; returns their prefixes.

    The scaffold's own account may have no role of the design (spec 49 section 4).
    """
    path = workspace / README
    names = settings_read(workspace, files)
    prefixes = [n.removesuffix("_LOGIN_ID") for n in names if n.endswith("_LOGIN_ID")]
    own = [p for p in prefixes if p != _SCAFFOLD_ACCOUNT and f"{p}_PASSWORD" in names]
    if not own or not path.is_file():
        return []
    rows = [(p, "設計書の役割を持つ、起動時に作られるアカウント") for p in own]
    if _SCAFFOLD_ACCOUNT in prefixes:
        rows.append(
            (
                _SCAFFOLD_ACCOUNT,
                "基盤のアカウント。設計書の役割がなく、業務の画面を開けないことがあります",
            )
        )
    table = "\n".join(f"| `{p}_LOGIN_ID` | `{p}_PASSWORD` | {note} |" for p, note in rows)
    text = path.read_text(encoding="utf-8")
    done = _SIGN_IN.sub(
        lambda m: (
            f"ブラウザで {m.group(1)} を開き、次の表の上にあるアカウントで"
            "ログインします。値は `.env` に設定したものです。\n\n"
            f"| ログイン ID | パスワード | アカウント |\n|---|---|---|\n{table}\n\n"
        ),
        text,
        count=1,
    )
    if done != text:
        path.write_text(done, encoding="utf-8")
    return own
