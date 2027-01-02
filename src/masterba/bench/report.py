"""The report of a benchmark batch, and the comparison of two (spec 17 section 7).

No model is called. Only a person's scores count toward the pass level.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from typing import Any

from masterba.bench.lessons_compare import lessons_markdown
from masterba.bench.record import (
    BATCH,
    CRITERIA,
    RECORD,
    SCORES,
    RunRecord,
    read_record,
    read_scores,
)
from masterba.bench.runner import BenchError
from masterba.bench.tally import KINDS

TOP_RULES = 5


@dataclass(frozen=True)
class Thresholds:
    """The pass level; the defaults are the suggested levels of the scoring checklist."""

    min_score: float = 3
    avg_score: float = 3.5
    missing_sections: int = 0
    done_rate: float = 0.8
    # Spec 70 section 5: the share the first-round keys with a lesson must fall by.
    lesson_drop: float = 0.3

    @classmethod
    def read(cls, path: Path | None) -> "Thresholds":
        if path is None or not path.is_file():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        unknown = set(data) - set(cls.__dataclass_fields__)
        if unknown:
            raise BenchError(f"{path}: unknown thresholds {', '.join(sorted(unknown))}")
        return cls(**data)


@dataclass(frozen=True)
class ScoredRun:
    record: RunRecord
    scores: dict[str, dict[str, int]]

    @property
    def fully_scored(self) -> bool:
        return bool(self.record.documents) and all(
            set(self.scores.get(d.doc_id, {})) == set(CRITERIA) for d in self.record.documents
        )


@dataclass
class Batch:
    folder: Path
    info: dict[str, Any]
    cases: dict[str, list[ScoredRun]] = field(default_factory=dict)


def load_batch(folder: Path) -> Batch:
    info_path = folder / BATCH
    if not info_path.is_file():
        raise BenchError(f"{folder} has no {BATCH}; it is not a benchmark batch")
    batch = Batch(folder, json.loads(info_path.read_text(encoding="utf-8")))
    for path in sorted(folder.glob(f"*/run-*/{RECORD}"), key=_run_order):
        record = read_record(path)
        try:
            scores = read_scores(path.parent / SCORES)
        except ValueError as exc:
            raise BenchError(str(exc)) from exc
        batch.cases.setdefault(record.case, []).append(ScoredRun(record, scores))
    return batch


def _run_order(path: Path) -> tuple[str, int]:
    run = path.parent.name.removeprefix("run-")
    return path.parent.parent.name, int(run) if run.isdigit() else 0


def _mean(values: list[float]) -> float | None:
    return round(mean(values), 2) if values else None


@dataclass(frozen=True)
class CaseSummary:
    case: str
    runs: int
    chain_done: int
    stages: dict[str, dict[str, Any]]
    top_rules: list[tuple[str, int]]
    tokens: float
    tokens_by_model: dict[str, dict[str, float]]
    cost: float | None
    seconds: float
    documents: dict[str, dict[str, Any]]
    scores: dict[str, float | None]
    score_avg: float | None
    score_min: int | None
    scored_runs: int
    verdict: str
    reasons: list[str]

    @property
    def done_rate(self) -> float:
        return self.chain_done / self.runs if self.runs else 0.0

    @property
    def gate_errors(self) -> float:
        return sum(s["gate_errors"] or 0 for s in self.stages.values())

    @property
    def qa_issues(self) -> float:
        return sum(s["qa_issues"] or 0 for s in self.stages.values())


def summarize(case: str, runs: list[ScoredRun], thresholds: Thresholds) -> CaseSummary:
    records = [r.record for r in runs]
    stages: dict[str, dict[str, Any]] = {}
    for name in dict.fromkeys(s.stage for r in records for s in r.stages):
        ran = [s for r in records for s in r.stages if s.stage == name and s.status != "not run"]
        stages[name] = {
            "ran": len(ran),
            "done": sum(1 for s in ran if s.status == "done"),
            "rounds": _mean([s.rounds for s in ran]),
            "gate_errors": _mean([s.gate_errors for s in ran]),
            "qa_issues": _mean([sum(s.qa_rules.values()) for s in ran]),
            "questions": _mean([s.customer_questions for s in ran]),
        }
    rules: Counter[str] = Counter()
    for r in records:
        for s in r.stages:
            rules.update(s.qa_rules)
    by_model: dict[str, dict[str, float]] = {}
    for model in sorted({m for r in records for m in r.tokens_by_model()}):
        by_model[model] = {
            k: round(
                sum(r.tokens_by_model().get(model, {}).get(k, 0) for r in records) / len(records), 1
            )
            for k in KINDS
        }
    costs = [c for r in records if (c := r.cost_total()) is not None]
    documents: dict[str, dict[str, Any]] = {}
    for doc_id in sorted({d.doc_id for r in records for d in r.documents}):
        figures = [d for r in records for d in r.documents if d.doc_id == doc_id]
        documents[doc_id] = {
            "runs": len(figures),
            "items": _mean([d.items for d in figures]),
            "upstream": _mean([100 * d.traced_upstream / d.items for d in figures if d.items]),
            "downstream": _mean([100 * d.traced_downstream / d.items for d in figures if d.items]),
            "missing_sections": max(len(d.missing_sections) for d in figures),
            "style_findings": _mean([sum(d.style_findings.values()) for d in figures]),
        }
    values: dict[str, list[int]] = {c: [] for c in CRITERIA}
    for run in runs:
        for doc_scores in run.scores.values():
            for criterion, value in doc_scores.items():
                values[criterion].append(value)
    all_scores = [v for vs in values.values() for v in vs]
    scored_runs = sum(1 for r in runs if r.fully_scored)
    summary_scores = {c: _mean([float(v) for v in vs]) for c, vs in values.items()}
    verdict, reasons = _verdict(runs, documents, thresholds, all_scores, scored_runs)
    return CaseSummary(
        case=case,
        runs=len(records),
        chain_done=sum(1 for r in records if r.done),
        stages=stages,
        top_rules=rules.most_common(TOP_RULES),
        tokens=round(mean([sum(s.tokens_used for s in r.stages) for r in records]), 1),
        tokens_by_model=by_model,
        cost=_mean(costs),
        seconds=round(mean([r.seconds for r in records]), 1),
        documents=documents,
        scores=summary_scores,
        score_avg=_mean([float(v) for v in all_scores]),
        score_min=min(all_scores) if all_scores else None,
        scored_runs=scored_runs,
        verdict=verdict,
        reasons=reasons,
    )


def _verdict(
    runs: list[ScoredRun],
    documents: dict[str, dict[str, Any]],
    t: Thresholds,
    scores: list[int],
    scored_runs: int,
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    done = sum(1 for r in runs if r.record.done)
    if done / len(runs) < t.done_rate:
        reasons.append(f"chain done in {done}/{len(runs)} runs, below {t.done_rate:.0%}")
    missing = {d: f["missing_sections"] for d, f in documents.items()}
    over = [d for d, n in missing.items() if n > t.missing_sections]
    if over:
        reasons.append(f"missing sections in {', '.join(over)}")
    if scored_runs < len(runs):
        return ("fail" if reasons else "not scored"), reasons
    if min(scores) < t.min_score:
        reasons.append(f"lowest score {min(scores)}, below {t.min_score}")
    average = mean(scores)
    if average < t.avg_score:
        reasons.append(f"average score {average:.2f}, below {t.avg_score}")
    return ("fail" if reasons else "pass"), reasons


def summarize_batch(batch: Batch, thresholds: Thresholds) -> list[CaseSummary]:
    return [summarize(case, runs, thresholds) for case, runs in sorted(batch.cases.items())]


def _n(value: float | None, digits: int = 1) -> str:
    if value is None:
        return "-"
    if digits == 0 or float(value).is_integer():
        return f"{value:,.0f}"
    return f"{value:,.{digits}f}"


def to_markdown(batch: Batch, thresholds: Thresholds) -> str:
    info = batch.info
    models = info.get("models", {})
    lines = [
        f"# Benchmark report: {batch.folder.name}",
        "",
        f"- Created: {info.get('created', '-')}, MasterBA {info.get('masterba', '-')}",
        f"- Models: writer {models.get('writer', '-')}, QA {models.get('qa', '-')}, "
        f"tester {models.get('tester', '-')}",
        f"- Runs per case: {info.get('repeat', '-')}",
        f"- Pass level: lowest score {thresholds.min_score}, average {thresholds.avg_score}, "
        f"missing sections at most {thresholds.missing_sections}, chain done in at least "
        f"{thresholds.done_rate:.0%} of runs",
        "",
    ]
    summaries = summarize_batch(batch, thresholds)
    if not summaries:
        return "\n".join([*lines, "No runs yet.", ""])
    currency = info.get("currency")
    lines += [
        "| Case | Chain done | Tokens per run | Cost per run | Minutes per run | Reviewer avg "
        "| Verdict |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in summaries:
        cost = f"{_n(s.cost, 2)} {currency}" if s.cost is not None and currency else "-"
        lines.append(
            f"| {s.case} | {s.chain_done}/{s.runs} | {_n(s.tokens, 0)} | {cost} | "
            f"{_n(s.seconds / 60)} | {_n(s.score_avg, 2)} | {s.verdict} |"
        )
    for s in summaries:
        lines += _case_lines(s, currency)
    return "\n".join(lines) + "\n"


def _case_lines(s: CaseSummary, currency: str | None) -> list[str]:
    lines = ["", f"## {s.case}", ""]
    if s.reasons:
        lines += [f"Verdict {s.verdict}: {'; '.join(s.reasons)}.", ""]
    lines += [
        "| Stage | Done | Rounds | Gate errors | QA issues | Customer questions |",
        "|---|---|---|---|---|---|",
    ]
    for name, st in s.stages.items():
        lines.append(
            f"| {name} | {st['done']}/{st['ran']} | {_n(st['rounds'])} | "
            f"{_n(st['gate_errors'])} | {_n(st['qa_issues'])} | {_n(st['questions'])} |"
        )
    if s.top_rules:
        listed = ", ".join(f"{rule} ({n})" for rule, n in s.top_rules)
        lines += ["", f"Most frequent QA rules: {listed}."]
    if s.tokens_by_model:
        lines += [
            "",
            "| Model (mean per run) | Calls | New input | Cached input | Output | Unusable | "
            "Estimated |",
            "|---|---|---|---|---|---|---|",
        ]
        for model, row in s.tokens_by_model.items():
            lines.append(
                f"| {model} | {_n(row['calls'])} | {_n(row['input_new'], 0)} | "
                f"{_n(row['input_cached'], 0)} | {_n(row['output'], 0)} | {_n(row['unusable'])} | "
                f"{_n(row.get('estimated', 0))} |"
            )
    if s.documents:
        lines += [
            "",
            "| Document | Items | Upstream traced % | Downstream traced % | Missing sections | "
            "Style findings |",
            "|---|---|---|---|---|---|",
        ]
        for doc_id, d in s.documents.items():
            lines.append(
                f"| {doc_id} | {_n(d['items'])} | {_n(d['upstream'])} | {_n(d['downstream'])} | "
                f"{d['missing_sections']} | {_n(d['style_findings'])} |"
            )
    scored = ", ".join(f"{c} {_n(v, 2)}" for c, v in s.scores.items())
    lines += [
        "",
        f"Reviewer scores ({s.scored_runs}/{s.runs} runs fully scored): {scored}; "
        f"average {_n(s.score_avg, 2)}, lowest {s.score_min if s.score_min is not None else '-'}.",
    ]
    return lines


def _delta(before: float | None, after: float | None, digits: int = 1) -> str:
    if before is None or after is None:
        return "-"
    change = after - before
    sign = "+" if change > 0 else ""
    return f"{sign}{_n(change, digits)}" if change else "0"


def compare_markdown(batch: Batch, other: Batch, thresholds: Thresholds) -> str:
    now = {s.case: s for s in summarize_batch(batch, thresholds)}
    before = {s.case: s for s in summarize_batch(other, thresholds)}
    lines = [
        f"# {other.folder.name} → {batch.folder.name}",
        "",
        "| Case | Measure | Before | After | Change |",
        "|---|---|---|---|---|",
    ]
    for case in sorted(set(now) | set(before)):
        a, b = now.get(case), before.get(case)
        if a is None or b is None:
            lines.append(f"| {case} | runs | {b.runs if b else '-'} | {a.runs if a else '-'} | - |")
            continue
        rows: list[tuple[str, float | None, float | None, int]] = [
            ("chain done %", 100 * b.done_rate, 100 * a.done_rate, 0),
            ("tokens per run", b.tokens, a.tokens, 0),
            ("cost per run", b.cost, a.cost, 2),
            ("gate errors per run", b.gate_errors, a.gate_errors, 1),
            ("QA issues per run", b.qa_issues, a.qa_issues, 1),
            ("reviewer average", b.score_avg, a.score_avg, 2),
        ]
        for name, x, y, digits in rows:
            lines.append(
                f"| {case} | {name} | {_n(x, digits)} | {_n(y, digits)} | {_delta(x, y, digits)} |"
            )
    section = lessons_markdown(
        {c: [r.record for r in runs] for c, runs in other.cases.items()},
        {c: [r.record for r in runs] for c, runs in batch.cases.items()},
        tokens=(_overall(before, "tokens"), _overall(now, "tokens")),
        score=(_overall(before, "score_avg"), _overall(now, "score_avg")),
        lesson_drop=thresholds.lesson_drop,
    )
    return "\n".join(lines) + "\n" + (f"\n{section}" if section else "")


def _overall(summaries: dict[str, CaseSummary], name: str) -> float | None:
    values = [getattr(s, name) for s in summaries.values()]
    found = [float(v) for v in values if v is not None]
    return round(mean(found), 2) if found else None


__all__ = [
    "Batch",
    "CaseSummary",
    "Thresholds",
    "compare_markdown",
    "load_batch",
    "summarize",
    "summarize_batch",
    "to_markdown",
]
