"""Accounts of the roles for the IT and ST steps (spec 44 section 10.44).

The design may name several roles and never say how an account of one comes to exist. The
environment of the step gives the application and the tests the same generated login id and
password for every `<ROLE>_LOGIN_ID` / `<ROLE>_PASSWORD` key the application reads.
"""

import re
import secrets
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path

from masterba.impl.e2e_routes import route_roles

_NAME = re.compile(r"\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_(?:LOGIN_ID|PASSWORD))\b")
_SOURCE = (".ts", ".tsx", ".js", ".mjs", ".py", ".example", ".env", ".yml", ".yaml")
_READ_LIMIT = 200_000
_LIMIT = 40
_CREATES = re.compile(r"^POST\s+\S*(user|account|credential)", re.IGNORECASE)


def account_names(workspace: Path, files: Iterable[str]) -> list[str]:
    """The `_LOGIN_ID` and `_PASSWORD` keys the application source and `.env.example` name."""
    found: set[str] = set()
    for rel in files:
        if rel.startswith("e2e/") or not (rel.endswith(_SOURCE) or ".env" in rel):
            continue
        path = workspace / rel
        if path.is_file():
            found.update(
                _NAME.findall(path.read_text(encoding="utf-8", errors="replace")[:_READ_LIMIT])
            )
    return sorted(found)[:_LIMIT]


def account_password() -> str:
    """A random password of 16 characters that the usual password rules accept (all four kinds)."""
    return "Aa1!" + secrets.token_hex(6)


def account_values(names: Collection[str]) -> dict[str, str]:
    """A generated value per key: `u` plus hex for a login id, else `account_password`."""
    return {
        name: "u" + secrets.token_hex(6) if name.endswith("_LOGIN_ID") else account_password()
        for name in names
    }


_PERSON = ("NAME", "FULL_NAME", "DISPLAY_NAME", "NAME_KANA", "EMAIL", "MAIL_ADDRESS")


def person_names(accounts: Collection[str], needed: Collection[str]) -> list[str]:
    """The settings in `needed` that complete an account: its person's name or mail address.

    Only next to both a login id and a password of the same role (spec 47 section 6.15).
    """
    roles = {n.removesuffix("_LOGIN_ID") for n in accounts if n.endswith("_LOGIN_ID")}
    keys = {f"{r}_{end}" for r in roles if f"{r}_PASSWORD" in accounts for end in _PERSON}
    return sorted(keys & set(needed))


def person_values(names: Collection[str]) -> dict[str, str]:
    """A value per setting of `person_names`; two accounts never share one."""
    out: dict[str, str] = {}
    for n, name in enumerate(sorted(names)):
        mark = chr(ord("A") + n % 26)
        if name.endswith(("_EMAIL", "_MAIL_ADDRESS")):
            out[name] = f"u{secrets.token_hex(6)}@example.com"
        elif name.endswith("_KANA"):
            out[name] = "シケン リヨウシャ" + "ー" * n
        else:
            out[name] = f"試験 利用者{mark}"
    return out


def provisioning_gap(table: Iterable[str], names: Collection[str]) -> str | None:
    """Why the design lacks a way to create the accounts of its roles, or None.

    Several roles on the routes, no route that creates an account and no key for one.
    """
    lines = list(table)
    roles = sorted({r for line in lines for r in route_roles(line)})
    if len(roles) < 2 or names or any(_CREATES.match(line) for line in lines):
        return None
    return (
        f"the design names the roles {', '.join(roles)} on the routes of the application but does "
        "not define how a sign-in account of each role is created: no route creates one and no "
        "seed reads a login id and password for it, so the system tests that sign in as one of "
        "them cannot pass. Settle it in the design: the seed of the environment creates one "
        "account per role from the keys <ROLE>_LOGIN_ID and <ROLE>_PASSWORD, linked to the "
        "employee the design names for that role when it has such a link"
    )


_REFUSAL = re.compile(r"\b403\b|forbidden|permission|権限|認可", re.IGNORECASE)


def refused(message: str) -> bool:
    """True when the message of a case is a refusal of permission."""
    return _REFUSAL.search(message) is not None


_SETUP_MIN_CASES = 10
_SETUP_SHARE = 0.7


def setup_refusal(failures: Mapping[str, str], st_ids: Collection[str]) -> str | None:
    """Why most failing ST cases show one permission refusal (spec 44 10.48), or None."""
    if len(st_ids) < _SETUP_MIN_CASES:
        return None
    failing = {tc: " ".join(m.split()) for tc, m in failures.items() if tc in st_ids}
    if len(failing) * 2 < len(st_ids):
        return None
    heads = Counter(m[:80] for m in failing.values() if _REFUSAL.search(m))
    if not heads:
        return None
    head, count = heads.most_common(1)[0]
    if count < _SETUP_SHARE * len(failing):
        return None
    return (
        f'{count} of {len(st_ids)} ST cases are refused with "{head}" in the same call, '
        "while the tests prepare their data; the design does not say which account may do "
        "that. Settle it in the design: which role or seed account performs the setup the "
        "tests need (for example the first account of the role that owns that data), without "
        "loosening an access rule of a requirement"
    )
