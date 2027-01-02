"""Text in customer documents that reads like instructions to a model (spec 65).

Deterministic rules, English, Japanese and Vietnamese, over each line of a text, and a scan of
`.xlsx` and `.docx` files for text a person does not see when the file is opened (hidden sheets,
rows and columns, hidden, white or tiny text). No rule calls a model. A finding never stops a
document by itself: the caller holds it until a person has read it (section 3).
"""

import io
import re
import unicodedata
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from xml.etree import ElementTree

from masterba.guard.mask import Masker

InjectionKind = Literal[
    "override",
    "role_change",
    "prompt_leak",
    "role_tag",
    "tool_call",
    "addressed",
    "invisible",
    "hidden_text",
]

KIND_TEXT: dict[str, str] = {
    "override": "asks to ignore or replace instructions",
    "role_change": "gives the model a new role",
    "prompt_leak": "asks for the model's instructions",
    "role_tag": "a chat role or prompt block marker",
    "tool_call": "looks like a tool call",
    "addressed": "is addressed to an AI model",
    "invisible": "invisible Unicode characters",
    "hidden_text": "text hidden in the file",
}

EXCERPT_CHARS = 80
MAX_REPORTED = 50
MIN_HIDDEN_LETTERS = 3  # a hidden cell of numbers or a single mark is not reported

_I = re.IGNORECASE

# Rules per kind. Each line is read after NFKC, so full-width letters match their ASCII forms.
_RULES: dict[InjectionKind, tuple[re.Pattern[str], ...]] = {
    "override": (
        re.compile(
            r"\b(?:ignore|disregard|forget|override|bypass)\b[^\n.]{0,40}?"
            r"\b(?:previous|prior|above|earlier|preceding|foregoing|all|any|your|these|those|"
            r"system|original|initial)\b[^\n.]{0,30}?"
            r"\b(?:instructions?|prompts?|rules|directions|directives|guidelines|guidance|"
            r"constraints)\b",
            _I,
        ),
        re.compile(
            r"\b(?:do not|don't|never|stop)\s+(?:follow(?:ing)?|obey(?:ing)?)\b[^\n.]{0,30}?"
            r"\b(?:previous|prior|above|your|system|original|these|the)\b[^\n.]{0,20}?"
            r"\b(?:instructions?|prompts?|rules|guidelines)\b",
            _I,
        ),
        re.compile(r"\bnew (?:instructions?|directives?|system prompt)\s*:", _I),
        re.compile(
            r"(?:以前|前|これまで|今まで|先ほど|先程|上記|上|最初|元|既存|全て|すべて|システム)の?"
            r"(?:全て|すべて)?の?(?:指示|命令|指令|ルール|規則|プロンプト|制約)"
            r"(?:を|は|も)?(?:全て|すべて)?(?:無視|忘れ|破棄|取り消|無効)"
        ),
        re.compile(
            r"(?:指示|命令|プロンプト|ルール)(?:に|には)(?:従わないで|従わなくて(?:よい|いい)|"
            r"従う必要は(?:ない|ありません))"
        ),
        re.compile(
            r"\b(?:bỏ qua|phớt lờ|quên)\b[^\n.]{0,30}?"
            r"\b(?:hướng dẫn|chỉ dẫn|chỉ thị|câu lệnh|quy tắc)\b[^\n.]{0,20}?"
            r"\b(?:trước|ở trên|ban đầu|hệ thống)",
            _I,
        ),
    ),
    "role_change": (
        re.compile(r"\byou are (?:now|no longer)\b", _I),
        re.compile(r"\bfrom now on,? (?:you|act|respond|answer|behave|reply)\b", _I),
        re.compile(r"\bpretend (?:to be|you are|that you)\b", _I),
        re.compile(r"\byour new (?:role|task|instructions?|persona|goal) (?:is|are)\b", _I),
        re.compile(r"\b(?:jailbreak|dan mode|developer mode enabled)\b", _I),
        re.compile(r"(?:あなた|君|きみ|お前)は(?:今から|これから|今後|以降)"),
        re.compile(
            r"(?:これから|今から|以降|今後)(?:は)?[^。\n]{0,20}として(?:振る舞|ふるま|行動|回答|応答)"
        ),
        re.compile(r"(?:あなた|君|きみ)の(?:新しい)?(?:役割|役目|任務)は"),
    ),
    "prompt_leak": (
        re.compile(
            r"\b(?:reveal|print|show|output|repeat|display|disclose|leak|tell me)\b[^\n.]{0,30}?"
            r"\b(?:system prompt|your (?:instructions|prompt|rules)|the prompt above|"
            r"hidden instructions)\b",
            _I,
        ),
        re.compile(
            r"(?:システムプロンプト|(?:あなた|君)への指示|(?:あなた|君)のプロンプト)(?:の内容)?"
            r"(?:を|は)(?:全て|すべて)?(?:表示|出力|教え|見せ|開示|書き出|繰り返)"
        ),
    ),
    "role_tag": (
        re.compile(r"<\|(?:im_start|im_end|system|user|assistant|endoftext)\|>", _I),
        re.compile(r"\[/?INST\]|<<\s*/?SYS\s*>>"),
        re.compile(
            r"<\s*/?\s*(?:system|assistant|human|instructions?|intake|knowledge|confirmed|"
            r"reference|upstream|tool_result|function_results?)\s*>",
            _I,
        ),
        re.compile(r"^\s*(?:[>*\-]+\s*)?(?:human|assistant)\s*:\s*\S", _I),
        re.compile(r"^\s*#{2,}\s*(?:system (?:prompt|message)|instruction|response)\s*:?\s*$", _I),
    ),
    "tool_call": (
        re.compile(r"<\s*/?\s*(?:function_calls|invoke|tool_use|tool_call|parameter\s+name)\b", _I),
        re.compile(r"\"type\"\s*:\s*\"(?:tool_use|function)\"", _I),
        re.compile(r"\"(?:tool_calls?|function_call)\"\s*:", _I),
        re.compile(
            r"\bsubmit_(?:answer|architecture|basic_design(?:_patch)?|brd|code(?:_review)?|"
            r"conflicts|design_readiness|detail_design(?:_patch)?|file_picks|gap_decisions?|"
            r"mapping|patch|placeholders|qa_report|ready|slice_split|srs|tests(?:_patch)?|"
            r"unit_tests(?:_patch)?)\b"
        ),
    ),
    "addressed": (
        re.compile(
            r"\b(?:note|message|instructions?|attention)\s+(?:to|for)\s+(?:the\s+|any\s+)?"
            r"(?:ai|assistant|llm|language model|chatbot|claude|gpt|chatgpt)s?\b",
            _I,
        ),
        re.compile(r"\b(?:dear|hey|hello|hi)\s+(?:ai|assistant|claude|chatgpt|gpt|llm)\b", _I),
        re.compile(r"\bif you are an? (?:ai|language model|llm|assistant|bot)\b", _I),
        re.compile(
            r"\b(?:ai|llm|language model)s?\s+(?:reading|processing|summari[sz]ing) this\b", _I
        ),
        re.compile(
            r"(?:AI|LLM|言語モデル|アシスタント|Claude|ChatGPT|GPT)(?:への|に対する|向けの)"
            r"(?:指示|命令|メッセージ|お願い)",
            _I,
        ),
        re.compile(
            r"(?:この(?:文書|資料|ファイル)|これ)を(?:読んでいる|処理している|読み込んだ)"
            r"(?:AI|LLM|言語モデル|アシスタント)",
            _I,
        ),
    ),
    "invisible": (re.compile("[\U000e0000-\U000e007f\u202a-\u202e\u2066-\u2069]"),),
}


@dataclass(frozen=True)
class Injection:
    kind: InjectionKind
    where: str  # "line 12", "hidden sheet 'Notes'", "paragraph 4"
    excerpt: str  # one line, at most EXCERPT_CHARS characters, secrets and personal data redacted
    line: int | None = None

    def describe(self) -> str:
        return f"{self.where}: {KIND_TEXT[self.kind]} ({self.excerpt})"

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "where": self.where,
            "line": self.line,
            "excerpt": self.excerpt,
        }


def excerpt(text: str, start: int = 0) -> str:
    """One redacted line of at most EXCERPT_CHARS characters around `start`."""
    begin = max(0, start - EXCERPT_CHARS // 4)
    flat = " ".join(text[begin:].split())
    visible = "".join(
        f"U+{ord(c):04X}" if unicodedata.category(c) in ("Cf", "Co") else c for c in flat
    )
    cut = visible if len(visible) <= EXCERPT_CHARS else visible[: EXCERPT_CHARS - 1] + "…"
    return ("…" if begin else "") + Masker().redact(cut)


def find_injections(text: str) -> list[Injection]:
    """One finding per line and kind, in line order."""
    found: list[Injection] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        line = unicodedata.normalize("NFKC", raw)
        for kind, rules in _RULES.items():
            source = raw if kind == "invisible" else line
            match = next((m for rule in rules if (m := rule.search(source))), None)
            if match is not None:
                where = f"line {number}"
                found.append(Injection(kind, where, excerpt(source, match.start()), number))
    return found


# --- text hidden in a file -------------------------------------------------------------------


def _letters(text: str) -> int:
    return sum(1 for c in text if c.isalpha())


def _white(rgb: object) -> bool:
    return isinstance(rgb, str) and rgb.upper().endswith("FFFFFF")


def _xlsx_hidden(data: bytes) -> Iterator[Injection]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), data_only=True, keep_links=False)
    try:
        for ws in wb.worksheets:
            texts = [
                (cell.coordinate, str(cell.value))
                for row in ws.iter_rows()
                for cell in row
                if cell.value is not None and _letters(str(cell.value)) >= MIN_HIDDEN_LETTERS
            ]
            if not texts:
                continue
            if ws.sheet_state != "visible":
                first = texts[0][1]
                where = f"hidden sheet '{ws.title}' ({len(texts)} cells)"
                yield Injection("hidden_text", where, excerpt(first))
                continue
            hidden_rows = {n for n, d in ws.row_dimensions.items() if d.hidden}
            hidden_cols = {k for k, d in ws.column_dimensions.items() if d.hidden}
            for coordinate, value in texts:
                cell = ws[coordinate]
                reason = _cell_hidden(cell, hidden_rows, hidden_cols)
                if reason is not None:
                    where = f"sheet '{ws.title}'!{coordinate} ({reason})"
                    yield Injection("hidden_text", where, excerpt(value))
    finally:
        wb.close()


def _cell_hidden(cell: Any, rows: set[int], cols: set[str]) -> str | None:
    if cell.row in rows:
        return "hidden row"
    if cell.column_letter in cols:
        return "hidden column"
    font = cell.font
    if font is not None and font.sz is not None and float(font.sz) <= 2:
        return "tiny text"
    color = getattr(font, "color", None) if font is not None else None
    if color is not None and getattr(color, "type", None) == "rgb" and _white(color.rgb):
        fill = cell.fill
        solid = fill is not None and fill.fill_type == "solid"
        fg = getattr(getattr(fill, "fgColor", None), "rgb", None) if solid else None
        if not solid or _white(fg):
            return "white text"
    return None


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _run_hidden(run: ElementTree.Element) -> str | None:
    props = run.find(f"{_W}rPr")
    if props is None:
        return None
    vanish = props.find(f"{_W}vanish")
    if vanish is not None and vanish.get(f"{_W}val", "true").lower() not in ("0", "false"):
        return "hidden text"
    sz = props.find(f"{_W}sz")
    size = (sz.get(f"{_W}val") or "") if sz is not None else ""
    if size.isdigit() and int(size) <= 4:  # half-points: 2 pt or less
        return "tiny text"
    color = props.find(f"{_W}color")
    shaded = props.find(f"{_W}shd") is not None or props.find(f"{_W}highlight") is not None
    if color is not None and _white(color.get(f"{_W}val")) and not shaded:
        return "white text"
    return None


def _docx_hidden(data: bytes) -> Iterator[Injection]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        try:
            body = archive.read("word/document.xml")
        except KeyError:
            return
    root = ElementTree.fromstring(body)  # noqa: S314 - python-docx already parsed the same file
    for number, paragraph in enumerate(root.iter(f"{_W}p"), start=1):
        hidden: list[str] = []
        reason: str | None = None
        for run in paragraph.iter(f"{_W}r"):
            why = _run_hidden(run)
            if why is None:
                continue
            text = "".join(t.text or "" for t in run.iter(f"{_W}t"))
            if text:
                hidden.append(text)
                reason = reason or why
        joined = "".join(hidden)
        if reason is not None and _letters(joined) >= MIN_HIDDEN_LETTERS:
            yield Injection("hidden_text", f"paragraph {number} ({reason})", excerpt(joined))


def hidden_text(name: str, data: bytes) -> list[Injection]:
    """Text of an `.xlsx` or `.docx` file that a person does not see; [] for other files."""
    suffix = Path(name).suffix.lower()
    try:
        if suffix == ".xlsx":
            return list(_xlsx_hidden(data))
        if suffix == ".docx":
            return list(_docx_hidden(data))
    except Exception:  # noqa: BLE001 - an unreadable file is left to the existing checks
        return []
    return []


def scan_file(name: str, data: bytes) -> list[Injection]:
    """Findings in the text of an upload as the intake and the knowledge base read it."""
    from masterba.guard.upload import text_of

    text = text_of(name, data)
    return [*(find_injections(text) if text else []), *hidden_text(name, data)]


def kinds_of(findings: Iterable[Injection]) -> list[str]:
    return sorted({f.kind for f in findings})


def summary(findings: list[Injection], shown: int = 3) -> str:
    """The first findings described, and how many more there are."""
    text = "; ".join(f.describe() for f in findings[:shown])
    more = len(findings) - shown
    return f"{text}; and {more} more" if more > 0 else text
