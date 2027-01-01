"""Classification by code, and the gate for any classification (spec 58 sections 6.1 and 6.3)."""

from collections import Counter
from collections.abc import Sequence

from masterba.calibration.heuristic import doc_info_source, fields_for, match_field, normalise
from masterba.calibration.placeholders.markers import is_instruction, is_snake_key
from masterba.calibration.placeholders.models import (
    KEY,
    PlaceholderCandidate,
    PlaceholderClass,
    PlaceholderKind,
    Signal,
    ValueType,
)
from masterba.models.enums import DocType, SectionKey
from masterba.models.payloads import SECTIONS_BY_TYPE
from masterba.rendering.bindings import HEADER_SOURCES

SECTION_LABELS: dict[SectionKey, tuple[str, ...]] = {
    SectionKey.BACKGROUND: ("背景・目的", "背景", "目的", "background"),
    SectionKey.CONSTRAINTS: ("制約事項", "制約条件", "制約", "constraints"),
    SectionKey.SYSTEM_OVERVIEW: ("システム概要", "system overview"),
    SectionKey.IT_VIEWPOINTS: ("結合テスト観点", "テスト観点", "test viewpoints"),
}
_MANUAL_ENDINGS = ("印", "署名", "サイン", "sign", "signature")
_DATE_HINTS = ("日付", "年月日", "date")
SECTION_PREFIX = "section:"


def section_of(label: str, doc_type: DocType) -> SectionKey | None:
    """The document section of the type a heading names, if any."""
    text = normalise(label)
    if not text:
        return None
    for key in SECTIONS_BY_TYPE.get(doc_type, ()):
        if any(normalise(word) in text for word in SECTION_LABELS.get(key, ())):
            return key
    return None


def is_manual(label: str) -> bool:
    text = normalise(label)
    return bool(text) and text.endswith(tuple(normalise(e) for e in _MANUAL_ENDINGS))


def _value_type(label: str) -> ValueType:
    text = normalise(label)
    return "date" if text.endswith("日") or any(h in text for h in _DATE_HINTS) else "text"


def _tag_name(candidate: PlaceholderCandidate) -> str | None:
    return candidate.label if Signal.EXPLICIT_TAG in candidate.signals else None


class _Keys:
    """Proposed keys: a tag's own snake_case name once, else `new_<n>`."""

    def __init__(self, reserved: set[str]) -> None:
        self.reserved = reserved
        self.given: set[str] = set()
        self.count = 0

    def next(self, wanted: str | None) -> str:
        if wanted and is_snake_key(wanted) and wanted not in self.given:
            self.given.add(wanted)
            return wanted
        while True:
            self.count += 1
            key = f"new_{self.count}"
            if key not in self.given and key not in self.reserved:
                self.given.add(key)
                return key


def _by_label(
    candidate: PlaceholderCandidate, doc_type: DocType, fields: set[str]
) -> PlaceholderClass | None:
    label = candidate.label
    source = doc_info_source(label)
    if source is not None and source in HEADER_SOURCES:
        return PlaceholderClass(
            candidate=candidate.id,
            kind=PlaceholderKind.DOCUMENT_INFO,
            source=source,
            reason=f"the label {label} is a document-info label",
        )
    if is_manual(label):
        return PlaceholderClass(
            candidate=candidate.id,
            kind=PlaceholderKind.MANUAL,
            reason=f"the label {label} asks for a stamp or a signature",
        )
    field = match_field(label, fields)
    if field is not None:
        return PlaceholderClass(
            candidate=candidate.id,
            kind=PlaceholderKind.EXISTING_FIELD,
            field=field,
            reason=f"the label {label} names the item field {field}",
        )
    section = section_of(label, doc_type)
    if section is not None:
        return PlaceholderClass(
            candidate=candidate.id,
            kind=PlaceholderKind.EXISTING_FIELD,
            field=SECTION_PREFIX + section.value,
            reason=f"the heading {label} names the section {section.value}",
        )
    return None


def _by_tag(
    name: str, candidate: PlaceholderCandidate, fields: set[str]
) -> PlaceholderClass | None:
    if name in fields:
        return PlaceholderClass(
            candidate=candidate.id,
            kind=PlaceholderKind.EXISTING_FIELD,
            field=name,
            reason=f"the tag {name} is an item field",
        )
    source = "$" + name.lstrip("$")
    if source in HEADER_SOURCES:
        return PlaceholderClass(
            candidate=candidate.id,
            kind=PlaceholderKind.DOCUMENT_INFO,
            source=source,
            reason=f"the tag {name} is a header source",
        )
    return None


def classify_by_code(
    candidates: Sequence[PlaceholderCandidate], doc_type: DocType
) -> list[PlaceholderClass]:
    """One class per candidate, in order; unknown places are new content."""
    fields = fields_for(doc_type)
    keys = _Keys({n for c in candidates if (n := _tag_name(c)) and is_snake_key(n)} - fields)
    classes: list[PlaceholderClass] = []
    for candidate in candidates:
        name = _tag_name(candidate)
        known = _by_tag(name, candidate, fields) if name else None
        if known is None and Signal.INSTRUCTION_PARAGRAPH in candidate.signals:
            section = section_of(candidate.label, doc_type)
            if section is not None:
                known = PlaceholderClass(
                    candidate=candidate.id,
                    kind=PlaceholderKind.EXISTING_FIELD,
                    field=SECTION_PREFIX + section.value,
                    reason=f"the heading {candidate.label} names the section {section.value}",
                )
        elif (
            known is None
            and candidate.signals == [Signal.HIGHLIGHTED_RUN]
            and (candidate.sample.startswith("※") or is_instruction(candidate.sample))
        ):
            known = PlaceholderClass(
                candidate=candidate.id,
                kind=PlaceholderKind.FIXED_TEXT,
                reason="a coloured note for the writer",
            )
        elif known is None and name is None:
            known = _by_label(candidate, doc_type, fields)
        if known is None:
            wanted = name if name and name not in fields else None
            known = PlaceholderClass(
                candidate=candidate.id,
                kind=PlaceholderKind.NEW_CONTENT,
                proposed_key=keys.next(wanted),
                value_type=_value_type(candidate.label),
                required=True,
                reason=f"no {doc_type.value} field matches {candidate.label or candidate.location}",
            )
        classes.append(known)
    return classes


def _check_one(
    item: PlaceholderClass, doc_type: DocType, fields: set[str], sections: set[str]
) -> list[str]:
    where = f"{item.candidate}"
    problems: list[str] = []
    if not item.reason.strip():
        problems.append(f"{where}: reason is empty")
    extra = {
        "field": item.field is not None,
        "source": item.source is not None,
        "proposed_key": item.proposed_key is not None,
    }
    needed: set[str] = set()
    if item.kind is PlaceholderKind.EXISTING_FIELD:
        needed = {"field"}
        if item.field is None:
            problems.append(f"{where}: existing_field needs a field")
        elif item.field.startswith(SECTION_PREFIX):
            if item.field.removeprefix(SECTION_PREFIX) not in sections:
                problems.append(f"{where}: {doc_type.value} has no section {item.field}")
        elif item.field not in fields:
            problems.append(f"{where}: {item.field} is not a {doc_type.value} item field")
    elif item.kind is PlaceholderKind.DOCUMENT_INFO:
        needed = {"source"}
        if item.source not in HEADER_SOURCES:
            problems.append(f"{where}: {item.source} is not a header source")
    elif item.kind is PlaceholderKind.NEW_CONTENT:
        needed = {"proposed_key"}
        if item.proposed_key is None or not is_snake_key(item.proposed_key):
            problems.append(f"{where}: new_content needs a proposed_key matching {KEY}")
        elif item.proposed_key in fields:
            problems.append(f"{where}: {item.proposed_key} is already an item field")
        if item.value_type is None or item.required is None:
            problems.append(f"{where}: new_content needs value_type and required")
    for name, present in extra.items():
        if present and name not in needed:
            problems.append(f"{where}: {item.kind.value} takes no {name}")
    return problems


def validate_classification(
    classes: Sequence[PlaceholderClass],
    candidates: Sequence[PlaceholderCandidate],
    doc_type: DocType,
) -> list[str]:
    """Problems of a classification; an empty list means it is accepted."""
    fields = fields_for(doc_type)
    sections = {k.value for k in SECTIONS_BY_TYPE.get(doc_type, ())}
    known = [c.id for c in candidates]
    seen = Counter(c.candidate for c in classes)
    problems: list[str] = []
    for ident in known:
        if seen[ident] == 0:
            problems.append(f"{ident}: not classified")
        elif seen[ident] > 1:
            problems.append(f"{ident}: classified {seen[ident]} times")
    problems += [f"{ident}: no such candidate" for ident in seen if ident not in set(known)]
    for item in classes:
        problems += _check_one(item, doc_type, fields, sections)
    new_keys = Counter(
        c.proposed_key for c in classes if c.kind is PlaceholderKind.NEW_CONTENT and c.proposed_key
    )
    problems += [f"proposed_key {key} is used {n} times" for key, n in new_keys.items() if n > 1]
    return problems


def counts_of(classes: Sequence[PlaceholderClass]) -> dict[PlaceholderKind, int]:
    counted = Counter(c.kind for c in classes)
    return {kind: counted.get(kind, 0) for kind in PlaceholderKind}
