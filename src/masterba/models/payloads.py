"""Content payloads, one per document family (specs/01-data-contracts.md section 2.1)."""

import datetime as dt
import re
from collections.abc import Sequence
from typing import Any

from pydantic import Field, SerializerFunctionWrapHandler, field_validator, model_serializer

from masterba.models.base import FrozenModel
from masterba.models.enums import (
    BasicDesignKind,
    DetailDesignKind,
    DiagramKind,
    DocType,
    FacetKey,
    ItemStatus,
    Level,
    Scope,
    SectionKey,
    SrsKind,
    TestResult,
)
from masterba.models.ids import ItemRef, ReqId, ReqOrItemRef, RunId, TcId
from masterba.models.knowledge import KbCitation

TEMPLATE_KEY = re.compile(r"^[a-z][a-z0-9_]{0,40}$")


TEMPLATE_VALUE_MAX = 2000


class PayloadItem(FrozenModel):
    item_id: ItemRef
    status: ItemStatus = ItemStatus.ACTIVE
    kb_citations: list[KbCitation] = Field(default_factory=list)
    # Spec 59: values of the set's template fields, by key. Left out of every dump while empty,
    # so documents, prompts and recorded requests written before spec 59 stay the same.
    template_fields: dict[str, str] = Field(default_factory=dict)

    @field_validator("template_fields")
    @classmethod
    def _template_values(cls, value: dict[str, str]) -> dict[str, str]:
        for key, text in value.items():
            if not TEMPLATE_KEY.match(key):
                raise ValueError(f"template field key {key!r} is not snake_case")
            if len(text) > TEMPLATE_VALUE_MAX:
                raise ValueError(f"template field {key!r} is longer than {TEMPLATE_VALUE_MAX}")
        return value

    @model_serializer(mode="wrap")
    def _omit_empty(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if not self.template_fields:
            data.pop("template_fields", None)
        return data


class BrdItem(PayloadItem):
    requirement_id: ReqId
    title: str = Field(min_length=1)
    description: str
    scope: Scope
    source_ref: str = Field(min_length=1)


class SrsItem(PayloadItem):
    requirement_id: ReqId
    kind: SrsKind
    statement: str = Field(min_length=1)
    acceptance_hint: str | None = None
    derives_from: list[ReqId] = Field(default_factory=list)


class ItemFacet(FrozenModel):
    """One labelled heading of a design item: 処理内容, 入力チェック, エラー処理 ... (spec 33)."""

    key: FacetKey
    body: str = Field(min_length=1)


# The heading each facet prints with, in the order a reviewer reads them (spec 33 section 1).
FACET_LABELS: dict[FacetKey, str] = {
    FacetKey.ACTOR: "利用者・権限",
    FacetKey.TRIGGER: "起動契機",
    FacetKey.EVENTS: "画面イベント",
    FacetKey.INPUT: "入力",
    FacetKey.PROCESSING: "処理内容",
    FacetKey.OUTPUT: "出力",
    FacetKey.EXCHANGE: "連携仕様",
    FacetKey.OPERATIONS: "公開操作",
    FacetKey.VALIDATION: "入力チェック",
    FacetKey.ERRORS: "エラー処理・例外",
    FacetKey.MESSAGES: "メッセージ",
    FacetKey.TRANSACTION: "トランザクション・排他",
    FacetKey.DATA_LIFECYCLE: "データ保持・削除",
    FacetKey.BUSINESS_RULES: "業務ルール",
    FacetKey.NON_FUNCTIONAL: "非機能（性能・セキュリティ・運用）",
    FacetKey.OPEN_POINTS: "未決事項",
}


class ItemField(FrozenModel):
    """One row of a design item's definition table: 画面項目, IF項目, 列 (spec 33)."""

    name: str = Field(min_length=1)
    role: str = ""  # 区分: 入力, 表示, ボタン, 要求, 応答, 列 ...
    data_type: str = ""
    length: str = ""
    required: bool | None = None
    rule: str = ""  # チェック・編集仕様・備考


class BasicDesignItem(PayloadItem):
    kind: BasicDesignKind
    name: str = Field(min_length=1)
    description: str
    realizes: list[ReqOrItemRef] = Field(default_factory=list)
    facets: list[ItemFacet] = Field(default_factory=list)
    data_fields: list[ItemField] = Field(default_factory=list)


class DetailDesignItem(PayloadItem):
    kind: DetailDesignKind
    name: str = Field(min_length=1)
    spec: str
    refines: list[ItemRef] = Field(default_factory=list)
    facets: list[ItemFacet] = Field(default_factory=list)
    data_fields: list[ItemField] = Field(default_factory=list)


class TestCaseItem(PayloadItem):
    __test__ = False  # not a pytest class

    test_id: TcId
    level: Level
    precondition: str
    input: str
    steps: list[str]
    expected: str = Field(min_length=1)
    verifies: list[ReqOrItemRef] = Field(default_factory=list)
    # Set only by an implementation run (spec 44 section 2.4); a change here is `result_only`.
    last_result: TestResult | None = None
    run_id: RunId | None = None
    run_at: dt.datetime | None = None
    manual_reason: str | None = None  # why a person runs it (spec 47 section 4)


class TestExclusion(FrozenModel):
    """An item deliberately left without a test case, with the reason."""

    __test__ = False  # not a pytest class

    item_ref: ItemRef
    reason: str = Field(min_length=1)


class DocumentSection(FrozenModel):
    """Document-level prose (背景・目的, 制約事項, ...) with the sources it rests on.

    Sources are intake citations (`intake/<file>#L<a>-L<b>`) in a BRD and upstream REQ ids or
    item refs in later documents. Sections are not items: they carry no id and no trace link.
    """

    key: SectionKey
    body: str = Field(min_length=1)
    sources: list[str] = Field(min_length=1)


class DocumentDiagram(FrozenModel):
    """A diagram of a design document (spec 31 section 6): Mermaid source, or a text wireframe.

    Like a section it is not an item: no id, no trace link. `refs` name the items it draws.
    """

    kind: DiagramKind
    title: str = Field(min_length=1)
    source: str = Field(min_length=1)
    refs: list[ItemRef] = Field(min_length=1)


class BrdContent(FrozenModel):
    items: list[BrdItem]
    sections: list[DocumentSection] = Field(default_factory=list)


class SrsContent(FrozenModel):
    items: list[SrsItem]
    sections: list[DocumentSection] = Field(default_factory=list)


class BasicDesignContent(FrozenModel):
    items: list[BasicDesignItem]
    sections: list[DocumentSection] = Field(default_factory=list)
    diagrams: list[DocumentDiagram] = Field(default_factory=list)


class DetailDesignContent(FrozenModel):
    items: list[DetailDesignItem]
    sections: list[DocumentSection] = Field(default_factory=list)
    diagrams: list[DocumentDiagram] = Field(default_factory=list)


class TestSpecContent(FrozenModel):
    __test__ = False  # not a pytest class

    items: list[TestCaseItem]
    exclusions: list[TestExclusion] = Field(default_factory=list)


Payload = BrdContent | SrsContent | BasicDesignContent | DetailDesignContent | TestSpecContent

PAYLOAD_BY_TYPE: dict[DocType, type[Payload]] = {
    DocType.BRD: BrdContent,
    DocType.SRS: SrsContent,
    DocType.BASIC_DESIGN: BasicDesignContent,
    DocType.DETAIL_DESIGN: DetailDesignContent,
    DocType.TEST_IT: TestSpecContent,
    DocType.TEST_ST: TestSpecContent,
    DocType.TEST_UT: TestSpecContent,
    DocType.TEST_UAT: TestSpecContent,
}

LEVEL_BY_TEST_TYPE: dict[DocType, Level] = {
    DocType.TEST_IT: Level.IT,
    DocType.TEST_ST: Level.ST,
    DocType.TEST_UT: Level.UT,
    DocType.TEST_UAT: Level.UAT,
}


SECTIONS_BY_TYPE: dict[DocType, tuple[SectionKey, ...]] = {
    DocType.BRD: (SectionKey.BACKGROUND, SectionKey.CONSTRAINTS),
    DocType.SRS: (SectionKey.BACKGROUND, SectionKey.CONSTRAINTS),
    DocType.BASIC_DESIGN: (SectionKey.IT_VIEWPOINTS,),
    DocType.DETAIL_DESIGN: (SectionKey.SYSTEM_OVERVIEW,),
}


DIAGRAMS_BY_TYPE: dict[DocType, tuple[DiagramKind, ...]] = {
    DocType.BASIC_DESIGN: (
        DiagramKind.SCREEN_FLOW,
        DiagramKind.SEQUENCE,
        DiagramKind.ER,
        DiagramKind.SYSTEM,
        DiagramKind.WIREFRAME,
    ),
    DocType.DETAIL_DESIGN: (DiagramKind.SEQUENCE, DiagramKind.FLOW, DiagramKind.ER),
}


def payload_items(payload: Payload) -> Sequence[PayloadItem]:
    return payload.items


def payload_sections(payload: Payload) -> Sequence[DocumentSection]:
    return getattr(payload, "sections", ())


def payload_diagrams(payload: Payload) -> Sequence[DocumentDiagram]:
    return getattr(payload, "diagrams", ())
