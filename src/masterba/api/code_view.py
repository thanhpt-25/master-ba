"""What the dashboard shows of generated code: runs, files, diffs, the zip (spec 44 s. 8.1)."""

import io
import json
import zipfile
from pathlib import Path
from typing import Any

from masterba.impl.paths import path_problem
from masterba.impl.report import autonomous_decisions
from masterba.impl.stops import ADVICE, stop_class, stop_reason
from masterba.impl.workspace import code_dir, workspace_dir, workspace_files
from masterba.models import CodeUnit
from masterba.models.enums import ItemStatus
from masterba.trace_store import ProjectStore, get_code_index
from masterba.trace_store.git import git_text

MAX_FILE_CHARS = 300_000
MAX_DIFF_CHARS = 200_000
MAX_ZIP_BYTES = 100 * 1024 * 1024
ZIP_TIME = (2026, 1, 1, 0, 0, 0)  # fixed, so the same code gives the same bytes


def unit_json(unit: CodeUnit) -> dict[str, Any]:
    return {
        "id": unit.id,
        "kind": unit.kind.value,
        "layer": unit.layer.value,
        "design_refs": list(unit.design_refs),
        "test_ids": list(unit.test_ids),
    }


def active_units(store: ProjectStore) -> dict[str, CodeUnit]:
    return {u.path: u for u in get_code_index(store).units if u.status is ItemStatus.ACTIVE}


def tree(store: ProjectStore) -> list[dict[str, Any]]:
    """The workspace files, sorted, with their size and their code unit when indexed."""
    workspace = workspace_dir(store.path)
    if not workspace.is_dir():
        return []
    units = active_units(store)
    out: list[dict[str, Any]] = []
    for rel in workspace_files(workspace):
        unit = units.get(rel)
        out.append(
            {
                "path": rel,
                "size": (workspace / rel).stat().st_size,
                "unit": unit_json(unit) if unit else None,
            }
        )
    return out


def read_file(store: ProjectStore, path: str) -> dict[str, Any] | None:
    """A workspace file's text, or None when the path is refused or the file is absent."""
    if path_problem(path) is not None:
        return None
    workspace = workspace_dir(store.path)
    target = workspace / path
    if target.is_symlink() or not target.is_file():
        return None
    resolved = target.resolve()
    if not resolved.is_relative_to(workspace.resolve()):
        return None
    text = resolved.read_text(encoding="utf-8", errors="replace")
    unit = active_units(store).get(path)
    return {
        "path": path,
        "text": text[:MAX_FILE_CHARS],
        "truncated": len(text) > MAX_FILE_CHARS,
        "unit": unit_json(unit) if unit else None,
    }


def slice_diff(store: ProjectStore, run_id: str, slice_id: str) -> dict[str, Any] | None:
    """The patch of the commit `checkpoint RUN-#### SL-##`, or None when there is none."""
    subject = f"code({store.project_id}): checkpoint {run_id} {slice_id}"
    found = git_text(
        ["log", "--format=%H", "--fixed-strings", f"--grep={subject}", "-n", "1"], store.root
    )
    sha = (found or "").strip()
    shown = (
        git_text(["show", "--format=%H%n%s%n%an%n%aI", "--patch", sha], store.root) if sha else None
    )
    if shown is None:
        return None
    head, _, patch = shown.partition("\n\n")
    parts = head.splitlines()
    return {
        "commit": sha,
        "subject": parts[1] if len(parts) > 1 else subject,
        "patch": patch[:MAX_DIFF_CHARS],
        "truncated": len(patch) > MAX_DIFF_CHARS,
    }


def _slice_state(slice_id: str, done: set[str], escalated: bool, current: str | None) -> str:
    if slice_id in done:
        return "done"
    return "escalated" if escalated and slice_id == current else "pending"


def runs(store: ProjectStore) -> list[dict[str, Any]]:
    """The `CODE` runs, newest first, with the state of each slice read from the checkpoint."""
    folder = store.path / "runs"
    out: list[dict[str, Any]] = []
    made = autonomous_decisions(store)
    for path in sorted(folder.glob("RUN-????/team-summary.json"), reverse=True):
        summary = json.loads(path.read_text("utf-8"))
        if summary.get("stage") != "CODE":
            continue
        checkpoint_path = path.parent / "checkpoint.json"
        drafts: dict[str, Any] = {}
        if checkpoint_path.is_file():
            drafts = json.loads(checkpoint_path.read_text("utf-8")).get("drafts") or {}
        progress = drafts.get("progress") or {}
        done = set(progress.get("done") or [])
        stats = progress.get("stats") or {}
        escalated = summary.get("status") in {"escalated", "waiting_for_input"}
        slices = (drafts.get("slice_plan") or {}).get("slices") or []
        current = next((s["id"] for s in slices if s["id"] not in done), None)
        rows = [
            {
                "id": item["id"],
                "title": item["title"],
                "state": _slice_state(item["id"], done, escalated, current),
                **{
                    key: stats.get(item["id"], {}).get(key, default)
                    for key, default in (
                        ("red_attempts", 0),
                        ("green_attempts", 0),
                        ("review_rounds", 0),
                        ("questions", 0),
                        ("gate_failures", 0),
                        ("upgraded", []),
                        ("advisories", []),
                    )
                },
            }
            for item in slices
        ]
        out.append(
            {
                "run_id": summary.get("run_id"),
                "trigger": summary.get("trigger", "initial"),
                "status": summary.get("status"),
                "escalations": summary.get("escalations") or [],
                "tokens_used": summary.get("tokens_used"),
                "slices": rows,
                "system_done": bool(progress.get("system_done")),
                "resumable": escalated and checkpoint_path.is_file(),
                # spec 45 section 2.2: what MasterBA decided for the run, and why it stopped
                "decisions": [
                    d.dr_id
                    for d in made
                    if (d.source or "").startswith(f"{summary.get('run_id')}:")
                    or d.dr_id == summary.get("trigger")
                ],
                "replanned": list(progress.get("replanned") or []),
                **_stop(summary.get("escalations") or [], escalated),
            }
        )
    return out


def _stop(escalations: list[str], escalated: bool) -> dict[str, str]:
    if not escalated:
        return {}
    reason = stop_reason(escalations)
    kind = stop_class(escalations[0]) if escalations else "unknown"
    return {"stop_reason": reason, "stop_class": kind, "advice": ADVICE[reason]}


def domain_model(store: ProjectStore) -> dict[str, Any] | None:
    code = code_dir(store.path)
    markdown = code / "domain-model.md"
    model = code / "domain-model.json"
    if not markdown.is_file() or not model.is_file():
        return None
    return {
        "markdown": markdown.read_text("utf-8"),
        "model": json.loads(model.read_text("utf-8")),
    }


def zip_bytes(store: ProjectStore) -> bytes | None:
    """`workspace/`, `reports/` and `domain-model.md` as one zip; None above the size limit."""
    code = code_dir(store.path)
    sources: list[tuple[str, Path]] = []
    workspace = workspace_dir(store.path)
    if workspace.is_dir():
        sources += [(f"workspace/{rel}", workspace / rel) for rel in workspace_files(workspace)]
    reports = code / "reports"
    if reports.is_dir():
        sources += [(f"reports/{p.name}", p) for p in sorted(reports.glob("RUN-*.json"))]
    model = code / "domain-model.md"
    if model.is_file():
        sources.append(("domain-model.md", model))
    buffer = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, path in sources:
            if path.is_symlink():
                continue
            data = path.read_bytes()
            total += len(data)
            if total > MAX_ZIP_BYTES:
                return None
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return buffer.getvalue()
