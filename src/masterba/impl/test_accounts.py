"""Accounts of the roles for the IT and ST steps (spec 44 section 10.44).

The design may name several roles and never say how an account of one comes to exist. The
environment of the step gives the application and the tests the same generated login id and
password for every `<ROLE>_LOGIN_ID` / `<ROLE>_PASSWORD` key the application reads.
"""

import re
import secrets
from collections.abc import Collection, Iterable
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


def account_values(names: Collection[str]) -> dict[str, str]:
    """A generated test value for each key: `u` plus hex for a login id, a token for a password."""
    return {
        name: "u" + secrets.token_hex(6)
        if name.endswith("_LOGIN_ID")
        else secrets.token_urlsafe(18)
        for name in names
    }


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
