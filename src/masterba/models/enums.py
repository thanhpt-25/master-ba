"""Enumerations shared across entities (specs/01-data-contracts.md section 2)."""

from enum import StrEnum


class DocType(StrEnum):
    BRD = "BRD"
    SRS = "SRS"
    BASIC_DESIGN = "BASIC_DESIGN"
    DETAIL_DESIGN = "DETAIL_DESIGN"
    TEST_IT = "TEST_IT"
    TEST_ST = "TEST_ST"
    TEST_UT = "TEST_UT"
    TEST_UAT = "TEST_UAT"


class CodeStage(StrEnum):
    """The stage of a team run that writes code, not a document (spec 44 section 4)."""

    CODE = "CODE"


RunStage = DocType | CodeStage


class Level(StrEnum):
    UT = "UT"
    IT = "IT"
    ST = "ST"
    UAT = "UAT"


class ItemStatus(StrEnum):
    ACTIVE = "active"
    REMOVED = "removed"


class TestResult(StrEnum):
    """Outcome of one test case in a sandbox run (spec 44 section 2.4)."""

    __test__ = False  # not a pytest class

    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ERROR = "error"
    MANUAL = "manual"  # for a person to run (spec 47 section 4)


class ReqCategory(StrEnum):
    BUSINESS = "business"
    FUNCTIONAL = "functional"
    NON_FUNCTIONAL = "non_functional"


class DocStatus(StrEnum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    SUPERSEDED = "superseded"


class LinkType(StrEnum):
    REALIZES = "realizes"
    VERIFIES = "verifies"
    DERIVES_FROM = "derives_from"
    TESTS = "tests"
    IMPLEMENTS = "implements"


class DrTrigger(StrEnum):
    REQUIREMENT_CHANGE = "requirement_change"
    DESIGN_CHANGE = "design_change"
    DEFECT = "defect"
    CLARIFICATION = "clarification"
    KNOWLEDGE_CHANGE = "knowledge_change"
    REVIEW_FEEDBACK = "review_feedback"
    # Spec 45: a gap in the design settled by the decision agent during an implementation run.
    DESIGN_GAP = "design_gap"


class DrStatus(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    PROPAGATED = "propagated"
    CLOSED = "closed"


class TemplateSource(StrEnum):
    BASELINE = "baseline"
    CALIBRATED_FROM_SAMPLE = "calibrated_from_sample"


class DocLanguage(StrEnum):
    JA = "ja"
    EN = "en"


class PropagationMode(StrEnum):
    MANUAL_GATE = "manual_gate"
    AUTO_LOW_RISK = "auto_low_risk"
    AUTO = "auto"


class TeamRunStatus(StrEnum):
    RUNNING = "running"
    DONE = "done"
    ESCALATED = "escalated"
    WAITING_FOR_INPUT = "waiting_for_input"


class Scope(StrEnum):
    IN = "in"
    OUT = "out"


class SrsKind(StrEnum):
    FUNCTIONAL = "functional"
    NON_FUNCTIONAL = "non_functional"


class BasicDesignKind(StrEnum):
    FUNCTION = "function"
    SCREEN = "screen"
    INTERFACE = "interface"
    DATA_ENTITY = "data_entity"


class SectionKey(StrEnum):
    """A prose section of a document (spec 19 part 2)."""

    BACKGROUND = "background"  # 背景・目的
    CONSTRAINTS = "constraints"  # 制約事項
    SYSTEM_OVERVIEW = "system_overview"  # システム概要
    IT_VIEWPOINTS = "it_viewpoints"  # 結合テスト観点


class DiagramKind(StrEnum):
    """A diagram a design agent draws (spec 31 section 6)."""

    SEQUENCE = "sequence"  # シーケンス図
    SCREEN_FLOW = "screen_flow"  # 画面遷移図
    ER = "er"  # ER図
    SYSTEM = "system"  # システム構成図・業務フロー
    FLOW = "flow"  # 処理フロー
    WIREFRAME = "wireframe"  # 画面イメージ (plain text, not Mermaid)


class FacetKey(StrEnum):
    """A labelled heading of a design item (spec 33 section 1); labels in rendering/context.py."""

    ACTOR = "actor"  # 利用者・権限
    TRIGGER = "trigger"  # 起動契機
    INPUT = "input"  # 入力
    PROCESSING = "processing"  # 処理内容
    OUTPUT = "output"  # 出力
    VALIDATION = "validation"  # 入力チェック
    ERRORS = "errors"  # エラー処理・例外
    MESSAGES = "messages"  # メッセージ
    EVENTS = "events"  # 画面イベント
    EXCHANGE = "exchange"  # 連携仕様
    OPERATIONS = "operations"  # 公開操作
    TRANSACTION = "transaction"  # トランザクション・排他
    DATA_LIFECYCLE = "data_lifecycle"  # データ保持・削除
    BUSINESS_RULES = "business_rules"  # 業務ルール
    NON_FUNCTIONAL = "non_functional"  # 非機能（性能・セキュリティ・運用）
    OPEN_POINTS = "open_points"  # 未決事項


class DetailDesignKind(StrEnum):
    MODULE = "module"
    PROCESSING_STEP = "processing_step"
    DB_TABLE = "db_table"
    API = "api"


class QuestionStatus(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    WITHDRAWN = "withdrawn"


class QuestionOrigin(StrEnum):
    AGENT = "agent"
    QA_BLOCKER = "qa_blocker"


class ReviewStage(StrEnum):
    """A phase that is reviewed as a whole (spec 15 section 1)."""

    BRD = "brd"
    SRS = "srs"
    BASIC = "basic"
    DETAIL = "detail"


class ReviewDecision(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
