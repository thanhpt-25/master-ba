"""Spec 23 section 10: commits made for a signed-in user name that user as author."""

import subprocess
from pathlib import Path

from fastapi import FastAPI

from api_support import ClientFor, Script, new_project, wait_for
from factories import draft_for, intake_path, qa_pass
from masterba.trace_store.git import author_line

P = "/api/projects/PRJ-001"
LOGIN = "login_system.txt"


def _log(root: Path, fmt: str) -> list[str]:
    out = subprocess.run(
        ["git", "log", f"--format={fmt}"], cwd=root, capture_output=True, text=True, check=True
    )
    return out.stdout.splitlines()


def test_request_and_job_commits_name_the_signed_in_user(
    empty_app: FastAPI, empty_client: ClientFor, empty_root: Path, script: Script
) -> None:
    server = _log(empty_root, "%cn <%ce>")[0]
    admin, approver = empty_client("admin"), empty_client("approver")
    created = new_project(admin, {"project_id": "PRJ-001", "document_language": "en"})
    assert created.status_code == 201
    upload = approver.post(f"{P}/intake", files={"file": (LOGIN, intake_path(LOGIN).read_bytes())})
    assert upload.status_code == 201
    script.add(draft_for(LOGIN), qa_pass())
    started = approver.post(f"{P}/stages/brd/run", json={"intake": LOGIN})
    assert started.status_code == 202
    assert wait_for(empty_app, approver, started.json()["id"])["status"] == "done"

    lines = [line.split("|") for line in _log(empty_root, "%an <%ae>|%cn <%ce>|%s")]
    mine = {subject: author for author, _, subject in lines if "(PRJ-001)" in subject}
    assert mine["project(PRJ-001): create"] == "root <root@masterba.invalid>"
    assert mine["intake(PRJ-001): add login_system.txt"] == "alice <alice@masterba.invalid>"
    # Commits written by the job thread name the user who started it.
    assert mine["doc(PRJ-001): create DOC-BRD-0001 v1"] == "alice <alice@masterba.invalid>"
    assert mine["run(PRJ-001): RUN-0001 done"] == "alice <alice@masterba.invalid>"
    # The server stays the committer of every commit.
    assert {committer for _, committer, subject in lines if "(PRJ-001)" in subject} == {server}


def test_an_author_line_has_no_brackets_or_line_breaks() -> None:
    assert author_line("a<b>\nc") == "abc <abc@masterba.invalid>"
