"""The report of an implementation run and the results written back (spec 44 sections 2.4, 9).

All of it is computed by code from what the run recorded (the latest result of every test case
from the JUnit reports, the latest coverage report) and from the trace graph; no model is asked.
"""

import datetime as dt
import statistics
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import networkx as nx

from masterba.accounts.prices import PriceTable
from masterba.impl.architecture import Architecture
from masterba.impl.decision import DECISION_AGENT
from masterba.impl.ledger import RunLedger, call_totals, stop_counts, token_split
from masterba.impl.paths import layer_of
from masterba.impl.readiness import MANUAL
from masterba.impl.stack import StackProfile
from masterba.models import (
    AutonomousDecision,
    CaseReport,
    CodeIndex,
    CodeKind,
    CodeReport,
    RtmRow,
    RunCost,
    SliceReport,
    StackChoice,
    TestCaseItem,
    TestSpecContent,
)
from masterba.models.enums import ItemStatus, TestResult
from masterba.trace_store import (
    ProjectStore,
    add_document,
    get_code_index,
    get_document,
    known_nodes,
    latest_documents,
    list_decision_records,
)
from masterba.trace_store.graph import build_graph

NOT_RUN = "not_run"
OUTCOMES = ("passed", "failed", "error", "skipped", MANUAL, NOT_RUN)
DESIGN_PREFIXES = ("DOC-BASIC_DESIGN-", "DOC-DETAIL_DESIGN-")


def reports_dir(store: ProjectStore) -> Path:
    return store.path / "code" / "reports"


def report_path(store: ProjectStore, run_id: str) -> Path:
    return reports_dir(store) / f"{run_id}.json"


def _mean(values: Iterable[float]) -> float:
    items = list(values)
    return round(statistics.fmean(items), 2) if items else 0.0


def _upstream(store: ProjectStore) -> Mapping[str, set[str]]:
    """Every trace node's ancestors through trace links (requirement -> design -> test)."""
    graph = build_graph(store)
    view: nx.DiGraph[str] = nx.subgraph_view(
        graph, filter_edge=lambda u, v: bool(graph.edges[u, v]["kind"] == "trace")
    )

    class _Lazy(dict[str, set[str]]):
        def __missing__(self, node: str) -> set[str]:
            found: set[str] = set(nx.ancestors(view, node)) if node in view else set()
            self[node] = found
            return found

    return _Lazy()


def _coverage(
    profile: StackProfile, architecture: Architecture, files: Mapping[str, float]
) -> tuple[dict[str, float], dict[str, float]]:
    by_layer: dict[str, list[float]] = {}
    for path, pct in files.items():
        by_layer.setdefault(layer_of(profile, path).value, []).append(pct)
    rules = profile.workspace
    by_context: dict[str, float] = {}
    for context in architecture.model.contexts:
        root = rules.context_root.format(context=rules.folder(context.name)) + "/"
        values = [pct for path, pct in files.items() if path.startswith(root)]
        if values:
            by_context[context.name] = _mean(values)
    return {k: _mean(v) for k, v in sorted(by_layer.items())}, by_context


def autonomous_decisions(
    store: ProjectStore, run_id: str | None = None, applied: str | None = None
) -> list[AutonomousDecision]:
    """The DRs the decision agent made (spec 45 section 2.2), newest first.

    With `run_id`, only those whose source names that run, plus `applied` (the DR the run
    applied, its trigger).
    """
    rows: list[AutonomousDecision] = []
    for dr in list_decision_records(store):
        if dr.approver != DECISION_AGENT:
            continue
        if run_id is not None and not (
            (dr.source or "").startswith(f"{run_id}:") or dr.id == applied
        ):
            continue
        rows.append(
            AutonomousDecision(
                dr_id=dr.id,
                status=dr.status.value,
                description=dr.description,
                decision=dr.decision,
                rationale=dr.rationale,
                source=dr.source,
            )
        )
    return sorted(rows, key=lambda r: r.dr_id, reverse=True)


def build_report(
    store: ProjectStore,
    *,
    run_id: str,
    profile: StackProfile,
    choice: StackChoice,
    architecture: Architecture,
    cases: Sequence[TestCaseItem],
    index: CodeIndex,
    results: Mapping[str, Mapping[str, Any]],
    coverage: Mapping[str, float],
    stats: Mapping[str, Mapping[str, Any]],
    system: Mapping[str, Any],
    tokens_by_model: Mapping[str, int],
    tokens_by_role: Mapping[str, int],
    run_at: dt.datetime,
    trigger: str | None = None,
    replanned: Sequence[str] = (),
    prices: PriceTable | None = None,
) -> CodeReport:
    """The run's report: results per case and level, coverage, slices, tokens and the RTM."""
    active = [u for u in index.units if u.status is ItemStatus.ACTIVE]
    sources = [u for u in active if u.kind is CodeKind.SOURCE]
    slice_of = {tc: s.id for s in architecture.plan.slices for tc in s.test_ids}
    known = known_nodes(store)
    upstream = _upstream(store)
    rows: list[CaseReport] = []
    rtm: list[RtmRow] = []
    totals: dict[str, dict[str, int]] = {}
    for case in sorted(cases, key=lambda c: c.test_id):
        record = results.get(case.test_id, {})
        result = str(record.get("result", NOT_RUN))
        level = case.level.value
        totals.setdefault(level, dict.fromkeys(OUTCOMES, 0))[result] += 1
        above = upstream[case.item_id] | set(case.verifies)
        design = sorted(n for n in above if n.startswith(DESIGN_PREFIXES) and "#item." in n)
        units = sorted(u.id for u in sources if set(u.design_refs) & set(design))
        rows.append(
            CaseReport(
                test_id=case.test_id,
                level=level,
                result=result,
                reason=str(record.get("reason", "")),
                seconds=float(record.get("seconds", 0.0)),
                slice_id=slice_of.get(case.test_id),
                test_files=sorted(u.path for u in active if case.test_id in u.test_ids),
                code_units=units,
            )
        )
        rtm.append(
            RtmRow(
                requirements=sorted(n for n in above if known.get(n) == "requirement"),
                design_refs=design,
                code_units=units,
                test_id=case.test_id,
                result=result,
            )
        )
    layers, contexts = _coverage(profile, architecture, coverage)
    slices = [
        SliceReport(id=s.id, title=s.title, **dict(stats.get(s.id, {})))
        for s in architecture.plan.slices
    ]
    ledger = RunLedger(store.path / "runs" / run_id)
    return CodeReport(
        run_id=run_id,
        profile=profile.id,
        options=dict(choice.options),
        run_at=run_at.isoformat(timespec="seconds"),
        cases=rows,
        totals=totals,
        coverage_min=profile.coverage_min,
        coverage_layers=layers,
        coverage_contexts=contexts,
        coverage_files=dict(sorted(coverage.items())),
        slices=slices,
        system=dict(system),
        tokens_by_model=dict(sorted(tokens_by_model.items())),
        tokens_by_role=dict(sorted(tokens_by_role.items())),
        rtm=rtm,
        decisions=autonomous_decisions(store, run_id, trigger),
        replanned=list(replanned),
        calls=call_totals(ledger.calls()),
        stops=stop_counts(ledger.stops()),
        cost=run_cost(ledger.calls(), prices),
    )


def run_cost(rows: Iterable[dict[str, Any]], prices: PriceTable | None) -> RunCost | None:
    """What the calls cost per model (spec 56 section 3); None without a price table."""
    if prices is None or prices.empty:
        return None
    split = token_split(rows)["by_model"]
    by_model: dict[str, float] = {}
    unpriced: list[str] = []
    as_input: list[str] = []
    for model, tokens in split.items():
        price = prices.models.get(model)
        if price is None:
            unpriced.append(model)
            continue
        if price.cache_read is None and tokens["input_cached"]:
            as_input.append(model)
        cached = tokens["input_cached"]
        spent = price.cost(tokens["input_new"] + cached, tokens["output"], cached)
        by_model[model] = round(spent, 6)
    return RunCost(
        currency=prices.currency,
        total=round(sum(by_model.values()), 6),
        by_model=by_model,
        unpriced=unpriced,
        cache_priced_as_input=as_input,
    )


def write_report(store: ProjectStore, report: CodeReport) -> Path:
    """Write the report without committing: the run commits it with the code."""
    path = report_path(store, report.run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


def get_report(store: ProjectStore, run_id: str | None = None) -> CodeReport:
    """A run's report; the latest one when no run is named."""
    folder = reports_dir(store)
    if run_id is None:
        found = sorted(folder.glob("RUN-*.json")) if folder.is_dir() else []
        if not found:
            raise FileNotFoundError("no implementation report yet; run `masterba run impl`")
        path = found[-1]
    else:
        path = report_path(store, run_id)
        if not path.is_file():
            raise FileNotFoundError(f"no implementation report for {run_id}")
    return CodeReport.model_validate_json(path.read_text(encoding="utf-8"))


def record_results(
    store: ProjectStore,
    doc_ids: Sequence[str],
    results: Mapping[str, Mapping[str, Any]],
    run_id: str,
    run_at: dt.datetime,
) -> list[tuple[str, int]]:
    """New versions of the test specifications with each case's result (a `result_only` change).

    Returns the documents written as (id, version); a document whose cases have no result is
    left alone.
    """
    written: list[tuple[str, int]] = []
    for doc_id in doc_ids:
        doc, content = get_document(store, doc_id)
        if not isinstance(content, TestSpecContent):
            continue
        items = []
        changed = False
        for case in content.items:
            record = results.get(case.test_id)
            if record is None or case.status is not ItemStatus.ACTIVE:
                items.append(case)
                continue
            changed = True
            items.append(
                case.model_copy(
                    update={
                        "last_result": TestResult(str(record["result"])),
                        "run_id": run_id,
                        "run_at": run_at,
                        "manual_reason": record.get("reason"),
                    }
                )
            )
        if not changed:
            continue
        version = doc.version + 1
        revised = doc.model_copy(
            update={
                "version": version,
                "content_ref": f"json/{doc.type.value.lower()}/{doc_id}.v{version}.json",
                "render_ref": None,
            }
        )
        add_document(store, revised, content.model_copy(update={"items": items}))
        written.append((doc_id, version))
    return written


def rtm_columns(
    store: ProjectStore, paths: Sequence[Sequence[str]]
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """The RTM's "code" and "result" columns (spec 44 section 2.3), keyed by the test case node
    that ends each path: the active production files implementing a design item of the path, and
    the case's last result."""
    sources = [
        u
        for u in get_code_index(store).units
        if u.status is ItemStatus.ACTIVE and u.kind is CodeKind.SOURCE
    ]
    cases: dict[str, TestCaseItem] = {}
    for _, content in latest_documents(store):
        if isinstance(content, TestSpecContent):
            cases.update({c.item_id: c for c in content.items})
    code: dict[str, set[str]] = {}
    results: dict[str, str] = {}
    for path in paths:
        end = path[-1] if path else ""
        case = cases.get(end)
        if case is None:
            continue
        found = code.setdefault(end, set())
        found.update(u.id for u in sources if set(u.design_refs) & set(path))
        results[end] = case.last_result.value if case.last_result else NOT_RUN
    return {k: sorted(v) for k, v in sorted(code.items())}, results


__all__ = [
    "NOT_RUN",
    "build_report",
    "get_report",
    "record_results",
    "rtm_columns",
    "report_path",
    "write_report",
]
