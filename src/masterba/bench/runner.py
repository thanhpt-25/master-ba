"""Runs a case's document stages unattended and records what they measured (spec 17 section 3).

Each run gets its own scratch work tree; every phase review gate is approved by `bench` as soon
as its stage ends `done`, and the first stage that does not end `done` ends the chain.
"""

import datetime as dt
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any

import masterba
from masterba.accounts.prices import PriceTable
from masterba.bench.cases import BenchCase
from masterba.bench.record import (
    BATCH,
    RECORD,
    SCORES,
    DocumentFigures,
    RunRecord,
    StageRecord,
    StageStatus,
    score_form,
    write_json,
)
from masterba.bench.tally import Tally, TallyLLM, cost, since
from masterba.doctor import init_root
from masterba.lessons.ledger import document_rows, masked
from masterba.lessons.store import LESSONS, load_lessons
from masterba.llm.base import LLM
from masterba.models.enums import ReviewStage
from masterba.pipeline import (
    StageResult,
    run_basic_design,
    run_brd,
    run_detail_design,
    run_srs,
)
from masterba.quality.report import assess
from masterba.rendering import markdown_filename, render_markdown
from masterba.review.actions import approve_phase
from masterba.trace_store import ProjectStore, create_project, latest_documents

REVIEWER = "bench"
ISSUE = re.compile(r"^\[([^\]]+)\] ")
LLMFactory = Callable[[str], LLM]
Clock = Callable[[], dt.datetime]
Timer = Callable[[], float]


class BenchError(ValueError):
    """A benchmark command that cannot run as asked."""


@dataclass(frozen=True)
class Models:
    """The model of each role; QA and the tester default to the writer's model."""

    writer: str
    qa: str | None = None
    tester: str | None = None

    def as_dict(self) -> dict[str, str]:
        return {
            "writer": self.writer,
            "qa": self.qa or self.writer,
            "tester": self.tester or self.writer,
        }


@dataclass(frozen=True)
class StageLLMs:
    writer: LLM
    qa: LLM | None = None
    tester: LLM | None = None


@dataclass
class ChainOutcome:
    store: ProjectStore
    stages: list[StageRecord] = field(default_factory=list)
    documents: list[DocumentFigures] = field(default_factory=list)
    uncovered: list[int] = field(default_factory=list)

    @property
    def result(self) -> str:
        for stage in self.stages:
            if stage.status != "done":
                return f"{stage.stage} {stage.status}"
        return "done"


def prepare_work_tree(root: Path) -> None:
    """An empty work tree as `doctor --init` makes it, without git's background upkeep."""
    init_root(root)
    for key, value in (("maintenance.auto", "false"), ("gc.auto", "0")):
        subprocess.run(["git", "config", key, value], cwd=root, check=True, capture_output=True)


def _run_stage(
    stage: ReviewStage, store: ProjectStore, templates: Path, llms: StageLLMs, intake: Path
) -> StageResult:
    if stage is ReviewStage.BRD:
        return run_brd(store, templates, llms.writer, intake, qa_llm=llms.qa)
    if stage is ReviewStage.SRS:
        return run_srs(store, templates, llms.writer, qa_llm=llms.qa)
    run = run_basic_design if stage is ReviewStage.BASIC else run_detail_design
    return run(store, templates, llms.writer, tester_llm=llms.tester, qa_llm=llms.qa)


def mailbox_counts(run_dir: Path) -> tuple[int, dict[str, int]]:
    """Gate messages, and QA issues by checklist id without downgrade notes (as
    `scripts/qa_issue_stats.py` counts them), of one run."""
    path = run_dir / "mailbox.json"
    if not path.is_file():
        return 0, {}
    gate = 0
    rules: Counter[str] = Counter()
    for message in json.loads(path.read_text(encoding="utf-8")):
        body = str(message.get("body", ""))
        if message.get("sender") == "gate":
            gate += 1
        elif (
            message.get("sender") == "qa"
            and (m := ISSUE.match(body))
            and (": downgraded (" not in body)
        ):
            rules[m[1]] += 1
    return gate, dict(sorted(rules.items()))


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def first_round_keys(run_dir: Path) -> dict[str, list[str]]:
    """The ledger keys of a run's first round, by role (spec 70 section 2)."""
    if not (run_dir / "mailbox.json").is_file():
        return {}
    out: dict[str, list[str]] = {}
    for row in masked(document_rows("bench", run_dir)):
        if row.first_round == 1:
            out.setdefault(row.role, []).append(row.key)
    return {role: sorted(set(keys)) for role, keys in sorted(out.items())}


def applied_lessons(root: Path) -> list[str]:
    """The approved lessons in a scratch work tree, `STAGE role key` (spec 70 section 2)."""
    return sorted(
        f"{x.stage} {x.role} {x.key}" for x in load_lessons(root) if x.status == "approved"
    )


def document_figures(store: ProjectStore) -> list[DocumentFigures]:
    out: list[DocumentFigures] = []
    for doc, content in sorted(latest_documents(store), key=lambda dc: dc[0].id):
        q = assess(store, doc, content)
        out.append(
            DocumentFigures(
                doc_id=q.doc_id,
                version=q.version,
                status=q.status,
                items=q.active_items,
                traced_upstream=q.traced_upstream,
                traced_downstream=q.traced_downstream,
                missing_sections=list(q.missing_sections),
                style_findings=dict(sorted(q.findings_by_rule.items())),
                open_questions=q.open_questions,
            )
        )
    return out


def run_chain(
    case: BenchCase,
    root: Path,
    llms_for: Callable[[ReviewStage], StageLLMs],
    *,
    tally: Tally | None = None,
    prices: PriceTable | None = None,
    timer: Timer = time.monotonic,
    interrupt: tuple[type[BaseException], ...] = (),
) -> ChainOutcome:
    """Run the case's stages in a prepared work tree; `interrupt` names what a replay raises
    to stop, recorded as a `stopped` stage."""
    store = create_project(root / "projects", case.project_config())
    templates = root / "templates"
    outcome = ChainOutcome(store)
    going = True
    for stage in case.stages:
        if not going:
            outcome.stages.append(StageRecord(stage=stage.value, status="not run"))
            continue
        before = tally.snapshot() if tally else {}
        started = timer()
        status: StageStatus
        result: StageResult | None = None
        error: str | None = None
        try:
            result = _run_stage(stage, store, templates, llms_for(stage), case.intake_path)
            status = result.status.value
        except interrupt as exc:
            status, error = "stopped", str(exc)
        except Exception as exc:  # a stage that raises ends the chain; the record says why
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        seconds = round(timer() - started, 3)
        spent = since(tally.snapshot(), before) if tally else {}
        record = _stage_record(stage, status, error, result, store, spent, prices, seconds)
        outcome.stages.append(record)
        if result is not None and stage is ReviewStage.BRD:
            outcome.uncovered = list(result.uncovered_lines)
        going = status == "done"
        if going:
            approve_phase(store, templates, stage, REVIEWER)
    outcome.documents = document_figures(store)
    return outcome


def _stage_record(
    stage: ReviewStage,
    status: StageStatus,
    error: str | None,
    result: StageResult | None,
    store: ProjectStore,
    spent: dict[str, dict[str, int]],
    prices: PriceTable | None,
    seconds: float,
) -> StageRecord:
    if result is None:
        return StageRecord(
            stage=stage.value,
            status=status,
            error=error,
            tokens=spent,
            cost=cost(spent, prices),
            seconds=seconds,
        )
    gate, rules = mailbox_counts(store.path / "runs" / result.run_id)
    first = first_round_keys(store.path / "runs" / result.run_id)
    return StageRecord(
        stage=stage.value,
        status=status,
        run_id=result.run_id,
        rounds=result.rounds,
        issues_raised=result.issues_raised,
        issues_resolved=result.issues_resolved,
        escalations=list(result.escalations),
        gate_errors=gate,
        qa_rules=rules,
        first_round=first,
        customer_questions=len(result.question_ids),
        tokens_used=result.tokens_used,
        tokens=spent,
        cost=cost(spent, prices),
        seconds=seconds,
    )


def export_documents(store: ProjectStore, templates: Path, folder: Path) -> None:
    for doc, _ in latest_documents(store):
        text = render_markdown(store, doc.id, doc.version, templates_root=templates)
        path = folder / markdown_filename(doc)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def copy_transcripts(outcome: ChainOutcome, folder: Path) -> None:
    for stage in outcome.stages:
        if stage.run_id is None:
            continue
        source = outcome.store.path / "runs" / stage.run_id / "transcripts"
        if source.is_dir():
            shutil.copytree(source, folder / stage.stage)


def masterba_version() -> str:
    """`git describe` of the clone MasterBA runs from, or the package version."""
    source = Path(masterba.__file__).resolve().parents[2]
    if (source / ".git").exists():
        done = subprocess.run(
            ["git", "describe", "--always", "--dirty", "--tags"],
            cwd=source,
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    try:
        return metadata.version("masterba")
    except metadata.PackageNotFoundError:
        return "unknown"


def tallied(factory: LLMFactory, tally: Tally, models: Models) -> StageLLMs:
    made: dict[str, LLM] = {}

    def llm(model: str) -> LLM:
        if model not in made:
            made[model] = TallyLLM(factory(model), model, tally)
        return made[model]

    names = models.as_dict()
    return StageLLMs(llm(names["writer"]), llm(names["qa"]), llm(names["tester"]))


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def run_batch(
    cases: Sequence[BenchCase],
    factory: LLMFactory,
    models: Models,
    out: Path,
    *,
    repeat: int = 1,
    prices: PriceTable | None = None,
    transcripts: bool = False,
    work: Path | None = None,
    keep_work: bool = False,
    lessons: Path | None = None,
    clock: Clock = _now,
    timer: Timer = time.monotonic,
    log: Callable[[dict[str, Any]], None] = lambda _: None,
) -> list[RunRecord]:
    """Run every case `repeat` times and write the batch folder of section 3."""
    if not cases:
        raise BenchError("name at least one case (--case) or --all")
    if repeat < 1:
        raise BenchError("--repeat is at least 1")
    if (out / BATCH).exists():
        raise BenchError(f"{out} holds a batch already; give another --out")
    write_json(
        out / BATCH,
        {
            "created": clock().isoformat(timespec="seconds"),
            "masterba": masterba_version(),
            "models": models.as_dict(),
            "cases": [c.id for c in cases],
            "repeat": repeat,
            "currency": prices.currency if prices and not prices.empty else None,
            "lessons_sha256": sha256_of(lessons) if lessons is not None else None,
        },
    )
    scratch = work or Path(tempfile.mkdtemp(prefix="masterba-bench-"))
    records: list[RunRecord] = []
    try:
        for case in cases:
            for n in range(1, repeat + 1):
                root = scratch / f"{case.id}-run-{n}"
                record = _one_run(case, n, root, factory, models, out, prices, transcripts,
                                  clock, timer, lessons)  # fmt: skip
                records.append(record)
                log({"case": case.id, "run": n, "result": record.result,
                     "tokens": sum(s.tokens_used for s in record.stages),
                     "folder": str(out / case.id / f"run-{n}")})  # fmt: skip
                if not keep_work:
                    shutil.rmtree(root, ignore_errors=True)
    finally:
        if work is None and not keep_work:
            shutil.rmtree(scratch, ignore_errors=True)
    return records


def _one_run(
    case: BenchCase,
    n: int,
    root: Path,
    factory: LLMFactory,
    models: Models,
    out: Path,
    prices: PriceTable | None,
    transcripts: bool,
    clock: Clock,
    timer: Timer,
    lessons: Path | None = None,
) -> RunRecord:
    prepare_work_tree(root)
    if lessons is not None:  # spec 70 section 3: the runs' prompts get these lessons
        (root / LESSONS).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(lessons, root / LESSONS)
    tally = Tally()
    llms = tallied(factory, tally, models)
    started, t0 = clock(), timer()
    outcome = run_chain(case, root, lambda _: llms, tally=tally, prices=prices, timer=timer)
    record = RunRecord(
        case=case.id,
        run=n,
        intake_sha256=case.intake_sha256(),
        models=models.as_dict(),
        started=started.isoformat(timespec="seconds"),
        seconds=round(timer() - t0, 3),
        result=outcome.result,
        stages=outcome.stages,
        documents=outcome.documents,
        intake_lines_uncovered=outcome.uncovered,
        currency=prices.currency if prices and not prices.empty else None,
        lessons=applied_lessons(root),
    )
    folder = out / case.id / f"run-{n}"
    write_json(folder / RECORD, record.model_dump(mode="json"))
    write_json(folder / SCORES, score_form(record.documents))
    export_documents(outcome.store, root / "templates", folder / "documents")
    if transcripts:
        copy_transcripts(outcome, folder / "transcripts")
    return record


__all__ = [
    "BenchError",
    "ChainOutcome",
    "Models",
    "REVIEWER",
    "StageLLMs",
    "mailbox_counts",
    "prepare_work_tree",
    "run_batch",
    "run_chain",
]
