"""製造・単体テスト結果報告書: the report of an implementation run as a workbook (spec 44 s. 9).

Printed from `code/reports/RUN-####.json` with no model and no write, like the registers of
spec 27: byte-deterministic and print-ready (spec 28).
"""

from collections.abc import Sequence

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from masterba.impl.report import get_report
from masterba.models import CodeReport
from masterba.rendering.finish import print_setup
from masterba.rendering.registers import _cell, _fixed, _table, _title
from masterba.rendering.xlsxio import workbook_bytes
from masterba.trace_store import ProjectStore

TITLE = "製造・単体テスト結果報告書"
LEVELS = {"UT": "単体テスト", "IT": "結合テスト", "ST": "システムテスト"}
RESULTS = {
    "passed": "合格",
    "failed": "不合格",
    "error": "エラー",
    "skipped": "スキップ",
    "manual": "手動",
    "not_run": "未実施",
}
LAYERS = {
    "domain": "ドメイン層",
    "application": "アプリケーション層",
    "infrastructure": "インフラストラクチャ層",
    "interface": "インターフェース層",
    "frontend": "フロントエンド",
    "test": "テスト",
    "other": "その他",
}
ROLES = {
    "architect": "アーキテクト",
    "test-writer": "テスト作成",
    "coder": "実装",
    "reviewer": "コードレビュー",
    "e2e-writer": "E2Eテスト作成",
    "decision-agent": "設計判断",
    "design-reader": "設計確認",
    "file-scout": "参照ファイル選定",
}
CASE_COLUMNS = (
    ("No.", 6),
    ("テストケースID", 14),
    ("テストレベル", 14),
    ("結果", 10),
    ("手動の理由", 30),
    ("実行時間(秒)", 12),
    ("スライス", 10),
    ("テストファイル", 44),
    ("対象コード", 24),
)
TOTAL_COLUMNS = (
    ("テストレベル", 16),
    ("件数", 8),
    ("合格", 8),
    ("不合格", 8),
    ("エラー", 8),
    ("スキップ", 8),
    ("手動", 8),
    ("未実施", 8),
)
COVERAGE_COLUMNS = (("区分", 14), ("対象", 60), ("行カバレッジ(%)", 16), ("基準(%)", 10))
SLICE_COLUMNS = (
    ("No.", 6),
    ("スライスID", 10),
    ("名称", 30),
    ("テスト作成回数", 12),
    ("実装回数", 10),
    ("レビュー回数", 12),
    ("質問", 8),
    ("ゲート不合格", 12),
    ("上位モデル使用", 16),
    ("指摘（参考）", 50),
)
RTM_COLUMNS = (
    ("No.", 6),
    ("要件", 16),
    ("設計項目", 36),
    ("コード", 24),
    ("テストケースID", 14),
    ("結果", 10),
)
TOKEN_COLUMNS = (("区分", 12), ("役割・モデル", 40), ("トークン数・費用", 16))
CALL_COLUMNS = (
    ("区分", 12),
    ("対象", 24),
    ("呼び出し回数", 12),
    ("不採用", 10),
    ("送信文字数", 14),
    ("入力トークン", 14),
    ("うちキャッシュ", 14),
    ("出力トークン", 14),
    ("時間(秒)", 10),
)
CALL_BY = {
    "stage": "工程",
    "role": "役割",
    "model": "モデル",
    "slice": "スライス",
    "cause": "失敗原因",
}
CALL_STAGES = {
    "readiness": "設計確認",
    "plan": "設計・計画",
    "slices": "スライス実装",
    "redo": "設計変更の反映",
    "early": "早期の結合・システムテスト",
    "system": "結合・システムテスト",
    "decision": "設計判断",
}
STOP_CLASSES = {
    "test": "テスト",
    "code": "コード",
    "design": "設計",
    "environment": "実行環境",
    "model": "AIモデル",
    "harness limit": "上限到達",
    "request": "依頼による停止",
    "unknown": "原因不明",
}
DECISION_COLUMNS = (
    ("No.", 6),
    ("DR", 10),
    ("状態", 12),
    ("内容", 40),
    ("判断", 40),
    ("理由", 50),
    ("発生元", 40),
)
DR_STATUS = {
    "proposed": "提案",
    "approved": "承認済",
    "propagated": "反映済",
    "closed": "完了",
}


def _summary(wb: Workbook, store: ProjectStore, report: CodeReport) -> None:
    ws = wb.active
    assert ws is not None
    ws.title = "概要"
    _title(ws, TITLE, store.project_id)
    options = "、".join(f"{k}={v}" for k, v in sorted(report.options.items()))
    fields = (
        ("実行番号", report.run_id),
        ("実行日時", report.run_at),
        ("技術スタック", report.profile),
        ("オプション", options or None),
    )
    ws.column_dimensions["A"].width = 16
    for offset, (label, value) in enumerate(fields):
        _cell(ws, 4 + offset, 1, label, bold=True)
        _cell(ws, 4 + offset, 2, value)
    rows: list[tuple[object, ...]] = []
    for level, label in LEVELS.items():
        counts = report.totals.get(level)
        if counts is None:
            continue
        rows.append((label, sum(counts.values()), *(counts.get(k, 0) for k in RESULTS)))
    _block(ws, 9, TOTAL_COLUMNS, rows)
    layer_rows: list[tuple[object, ...]] = [
        (LAYERS.get(layer, layer), pct, report.coverage_min)
        for layer, pct in report.coverage_layers.items()
        if layer in ("domain", "application")
    ]
    layer_columns = (("レイヤー", 16), ("行カバレッジ(%)", 16), ("基準(%)", 10))
    _block(ws, 11 + len(rows), layer_columns, layer_rows)
    print_setup(ws)


def _block(
    ws: Worksheet,
    header_row: int,
    columns: tuple[tuple[str, int], ...],
    rows: list[tuple[object, ...]],
) -> None:
    """A small table at any row (the summary sheet holds two)."""
    for index, (header, width) in enumerate(columns, start=1):
        letter = get_column_letter(index)
        ws.column_dimensions[letter].width = max(ws.column_dimensions[letter].width or 0, width)
        _cell(ws, header_row, index, header, bold=True)
    for offset, row in enumerate(rows, start=1):
        for index, value in enumerate(row, start=1):
            _cell(ws, header_row + offset, index, value if value is None else str(value))


def _sheet(
    wb: Workbook,
    store: ProjectStore,
    name: str,
    columns: tuple[tuple[str, int], ...],
    rows: Sequence[tuple[str | int | float | None, ...]],
) -> None:
    ws = wb.create_sheet(name)
    _title(ws, f"{TITLE}（{name}）", store.project_id)
    _table(ws, columns, rows)
    print_setup(ws)


def _number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".") if value else "0"


def code_report_workbook(store: ProjectStore, report: CodeReport) -> Workbook:
    wb = Workbook()
    _summary(wb, store, report)
    _sheet(
        wb,
        store,
        "テスト結果",
        CASE_COLUMNS,
        [
            (
                n,
                c.test_id,
                LEVELS.get(c.level, c.level),
                RESULTS.get(c.result, c.result),
                c.reason or None,
                _number(c.seconds),
                c.slice_id,
                "\n".join(c.test_files) or None,
                "\n".join(c.code_units) or None,
            )
            for n, c in enumerate(report.cases, start=1)
        ],
    )
    coverage: list[tuple[str | int | None, ...]] = [
        ("レイヤー", LAYERS.get(k, k), _number(v), _number(report.coverage_min))
        for k, v in report.coverage_layers.items()
    ]
    coverage += [("コンテキスト", k, _number(v), None) for k, v in report.coverage_contexts.items()]
    coverage += [("ファイル", k, _number(v), None) for k, v in report.coverage_files.items()]
    _sheet(wb, store, "カバレッジ", COVERAGE_COLUMNS, coverage)
    _sheet(
        wb,
        store,
        "スライス",
        SLICE_COLUMNS,
        [
            (
                n,
                s.id,
                s.title,
                s.red_attempts,
                s.green_attempts,
                s.review_rounds,
                s.questions,
                s.gate_failures,
                "、".join(ROLES.get(r, r) for r in s.upgraded) or None,
                "\n".join(s.advisories) or None,
            )
            for n, s in enumerate(report.slices, start=1)
        ],
    )
    _sheet(
        wb,
        store,
        "トレーサビリティ",
        RTM_COLUMNS,
        [
            (
                n,
                "\n".join(r.requirements) or None,
                "\n".join(r.design_refs) or None,
                "\n".join(r.code_units) or None,
                r.test_id,
                RESULTS.get(r.result, r.result),
            )
            for n, r in enumerate(report.rtm, start=1)
        ],
    )
    tokens: list[tuple[str | int | float | None, ...]] = [
        ("役割", ROLES.get(k, k), v) for k, v in report.tokens_by_role.items()
    ]
    tokens += [("モデル", k, v) for k, v in report.tokens_by_model.items()]
    if report.cost is not None:  # spec 56 section 3
        tokens += [
            (f"費用 ({report.cost.currency})", k, v) for k, v in report.cost.by_model.items()
        ]
        tokens.append((f"費用 ({report.cost.currency})", "合計", report.cost.total))
    _sheet(wb, store, "トークン", TOKEN_COLUMNS, tokens)
    calls: list[tuple[str | int | None, ...]] = [
        (
            CALL_BY.get(c.by, c.by),
            {"stage": CALL_STAGES, "role": ROLES}.get(c.by, {}).get(c.name, c.name),
            c.calls,
            c.refused,
            c.chars,
            c.tokens_in,
            c.tokens_cached,
            c.tokens_out,
            round(c.seconds),
        )
        for c in report.calls
    ]
    calls += [
        ("停止", STOP_CLASSES.get(kind, kind), n, None, None, None, None, None, None)
        for kind, n in report.stops.items()
    ]
    if calls:  # spec 47 section 3: reports written before it have no ledger
        _sheet(wb, store, "AI呼び出し", CALL_COLUMNS, calls)
    rows: list[tuple[str | int | None, ...]] = [
        (
            n,
            r.dr_id,
            DR_STATUS.get(r.status, r.status),
            r.description,
            r.decision,
            r.rationale,
            r.source,
        )
        for n, r in enumerate(report.decisions, start=1)
    ]
    rows += [
        (len(rows) + n, None, "再計画", f"{slice_id} を分割", None, None, report.run_id)
        for n, slice_id in enumerate(report.replanned, start=1)
    ]
    if rows:  # spec 45 section 2.2: only when MasterBA decided something
        _sheet(wb, store, "MasterBAの判断", DECISION_COLUMNS, rows)
    return _fixed(wb)


def code_report_bytes(store: ProjectStore, run_id: str | None = None) -> bytes:
    return workbook_bytes(code_report_workbook(store, get_report(store, run_id)))


def code_report_filename(store: ProjectStore, run_id: str | None = None) -> str:
    report = get_report(store, run_id)
    return f"{store.project_id}_{TITLE}_{report.run_id}.xlsx"


__all__ = ["TITLE", "code_report_bytes", "code_report_filename", "code_report_workbook"]
