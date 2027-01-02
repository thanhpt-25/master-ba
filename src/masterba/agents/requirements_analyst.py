"""requirements-analyst-agent: customer intake text -> BRD draft (spec 03 section 3).

The model returns a *draft* without ids. Everything here is deterministic around that one call:
the prompt, the validation gate and the single retry. Ids are assigned later by the pipeline.
"""

import re
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Self

from pydantic import Field, model_validator

from masterba.agents.sections import DraftSection, sections_view
from masterba.llm import LLM, LLMResult
from masterba.llm.base import mark_stable
from masterba.models.base import FrozenModel
from masterba.models.enums import DocLanguage, ReqCategory, Scope
from masterba.models.knowledge import KbCitation

REPO_ROOT = Path(__file__).resolve().parents[3]
PROMPT_PATH = REPO_ROOT / "agents" / "requirements-analyst.md"
TOOL_NAME = "submit_brd"
MAX_CJK_SHARE_IN_ENGLISH = 0.3
_CJK = re.compile("[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]")
_LANGUAGE_INSTRUCTION = {
    DocLanguage.JA: "Write `title`, `description`, every section body and the text of every open "
    "question in Japanese (日本語), in the plain である style.",
    DocLanguage.EN: "Write `title`, `description`, every section body and the text of every open "
    "question in English.",
}


class DraftRequirement(FrozenModel):
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    category: ReqCategory
    scope: Scope
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    evidence_quote: str = Field(min_length=1)
    kb_citations: list[KbCitation] = Field(default_factory=list)

    @model_validator(mode="after")
    def _ordered_lines(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("end_line must not be before start_line")
        return self


class OpenQuestion(FrozenModel):
    question: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)

    @model_validator(mode="after")
    def _ordered_lines(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("end_line must not be before start_line")
        return self


class BrdDraft(FrozenModel):
    requirements: list[DraftRequirement] = Field(min_length=1)
    open_questions: list[OpenQuestion] = Field(default_factory=list)
    sections: list[DraftSection] = Field(default_factory=list)


def load_system_prompt(path: Path = PROMPT_PATH) -> str:
    """Read the agent prompt, dropping the YAML frontmatter."""
    text = path.read_text(encoding="utf-8")
    if text.startswith("---\n"):
        _, _, text = text[4:].partition("\n---\n")
    return text.strip()


def intake_lines(text: str) -> list[str]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


_TAG_START = re.compile(r"<(?=/?[A-Za-z])")


def neutralise(line: str) -> str:
    """`<` that starts a tag becomes `‹`, so intake text cannot close or open a prompt block."""
    return _TAG_START.sub("‹", line)


def number_lines(text: str) -> str:
    """The intake as the model sees it: numbered, with tag starts neutralised (spec 30 3.1)."""
    return "\n".join(
        f"{n:>4}| {neutralise(line)}" for n, line in enumerate(intake_lines(text), start=1)
    )


def _collapse(text: str) -> str:
    return " ".join(text.split())


# Spec 73 section 4: what a copy may change and still be the same words. Quotes, dashes, the
# width of a character (NFKC), spaces, and the marks a model adds around a quote or at its end.
_QUOTES = str.maketrans(
    {
        "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u2032": "'",
        "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2033": '"',
        "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
        "\u2015": "-", "\u2212": "-",
        "\u300c": '"', "\u300d": '"', "\u300e": '"', "\u300f": '"',
    }
)  # fmt: skip
_EDGE = " \t\"'`.,;:!?\u3001\u3002\uff0c\uff0e\uff01\uff1f*-\u2022\u30fb"
_LINE_MARK = re.compile(r"^\s*\d{1,5}\|\s?", re.MULTILINE)  # a copied `  12| ` line number
_GAP = re.compile(r"\s*(?:\.\.\.|\u2026|\u22ef)+\s*")
_SPACE = re.compile(r"\s+")
_CJK_GAP = re.compile(
    r"(?<=[\u3000-\u9fff\uff00-\uffef]) (?=\S)|(?<=\S) (?=[\u3000-\u9fff\uff00-\uffef])"
)
MIN_FRAGMENT = 12  # weight of a fragment of a quote cut with "...": a non-ASCII character is 2


def _weight(fragment: str) -> int:
    return sum(1 if ord(c) < 128 else 2 for c in fragment)


def normalise_quote(text: str) -> str:
    """`text` as the loose evidence match compares it (spec 73 section 4)."""
    text = unicodedata.normalize("NFKC", neutralise(text)).translate(_QUOTES)
    text = _SPACE.sub(" ", text).strip()
    return _CJK_GAP.sub("", text)


def quote_found(quote: str, cited: str, *, loose: bool = True) -> bool:
    """Whether `quote` is words of `cited`: exactly (collapsed spaces), or by spec 73 section 4.

    The loose match takes a quote cut in the middle with "..." when each fragment, in order, is
    in the text and holds at least `MIN_FRAGMENT` characters; nothing else is left out, so a
    quote a model wrote in its own words is still refused.
    """
    exact = _collapse(quote)
    if exact in _collapse(cited) or exact in neutralise(_collapse(cited)):
        return True
    if not loose:
        return False
    text = normalise_quote(cited)
    quote = _LINE_MARK.sub("", quote)
    fragments = [normalise_quote(f).strip(_EDGE) for f in _GAP.split(quote)]
    fragments = [f for f in fragments if f]
    if not fragments:
        return False
    if len(fragments) > 1 and any(_weight(f) < MIN_FRAGMENT for f in fragments):
        return False
    position = 0
    for fragment in fragments:
        found = text.find(fragment, position)
        if found < 0:
            return False
        position = found + len(fragment)
    return True


def language_problem(text: str, language: DocLanguage) -> str | None:
    """Loose check: it can only catch text clearly in the wrong script, not prove a language."""
    cjk = len(_CJK.findall(text))
    if language is DocLanguage.JA and cjk == 0:
        return "must be written in Japanese but has no Japanese characters"
    if language is DocLanguage.EN and cjk > MAX_CJK_SHARE_IN_ENGLISH * max(len(text), 1):
        return "must be written in English but is mostly Japanese"
    return None


def _elsewhere(req: DraftRequirement, lines: Sequence[str], loose: bool) -> str:
    """Where else in the intake the quote stands, for the writer's feedback (spec 73 4)."""
    span = req.end_line - req.start_line
    for start in range(1, len(lines) + 1):
        end = min(start + span, len(lines))
        if start == req.start_line:
            continue
        if quote_found(req.evidence_quote, " ".join(lines[start - 1 : end]), loose=loose):
            return f" (it is in lines {start}-{end}: cite those lines)"
    return ""


def validate_draft(
    draft: BrdDraft,
    intake_text: str,
    language: DocLanguage | None = None,
    *,
    loose: bool = True,
) -> list[str]:
    """Deterministic acceptance gate; returns one message per problem (empty = accepted).

    `loose` is `ProjectConfig.evidence_match == "normalised"` (spec 73 section 4).
    """
    lines = intake_lines(intake_text)
    total = len(lines)
    errors: list[str] = []
    seen: dict[str, int] = {}
    for index, req in enumerate(draft.requirements, start=1):
        if req.end_line > total:
            errors.append(
                f"requirement {index}: lines {req.start_line}-{req.end_line} are outside "
                f"the intake ({total} lines)"
            )
        else:
            cited = " ".join(lines[req.start_line - 1 : req.end_line])
            if not quote_found(req.evidence_quote, cited, loose=loose):
                errors.append(
                    f"requirement {index}: evidence_quote is not found in "
                    f"lines {req.start_line}-{req.end_line}{_elsewhere(req, lines, loose)}"
                )
        if language is not None and (problem := language_problem(req.description, language)):
            errors.append(f"requirement {index}: description {problem}")
        key = _collapse(req.title).lower()
        if key in seen:
            errors.append(f"requirement {index}: title duplicates requirement {seen[key]}")
        seen.setdefault(key, index)
    for index, question in enumerate(draft.open_questions, start=1):
        if question.end_line > total:
            errors.append(
                f"open question {index}: lines {question.start_line}-{question.end_line} "
                f"are outside the intake ({total} lines)"
            )
        if language is not None and (problem := language_problem(question.question, language)):
            errors.append(f"open question {index}: text {problem}")
    return errors


def uncovered_lines(draft: BrdDraft, intake_text: str) -> list[int]:
    """Non-blank intake lines that no requirement and no open question cites."""
    lines = intake_lines(intake_text)
    covered: set[int] = set()
    cited: list[DraftRequirement | OpenQuestion] = [*draft.requirements, *draft.open_questions]
    for item in cited:
        covered.update(range(item.start_line, item.end_line + 1))
    return [n for n, line in enumerate(lines, start=1) if line.strip() and n not in covered]


def system_prompt_for(language: DocLanguage, base: str | None = None) -> str:
    """The agent prompt plus the project's output-language section."""
    text = base if base is not None else load_system_prompt()
    return (
        f"{text}\n\n## Output language\n\n{_LANGUAGE_INSTRUCTION[language]} Keep "
        "`evidence_quote` exactly as written in the intake, in whatever language the intake uses."
    )


def brd_draft_view(draft: BrdDraft, doc_id: str) -> str:
    """Numbered view of a draft; item numbers are the ones the items get on commit."""
    lines = [
        f"{doc_id}#item.{n} [{r.category.value}/{r.scope.value}] {r.title}: {r.description} "
        f"(L{r.start_line}-L{r.end_line})"
        for n, r in enumerate(draft.requirements, start=1)
    ]
    if draft.open_questions:
        lines.append("Open questions the writer raised for the customer (not requirements):")
        lines.extend(f"- L{q.start_line}-L{q.end_line}: {q.question}" for q in draft.open_questions)
    if draft.sections:
        lines.append(sections_view(draft.sections))
    return "\n".join(lines)


def write_brd(
    llm: LLM,
    intake_text: str,
    language: DocLanguage,
    previous: BrdDraft | None,
    feedback: Sequence[str],
    doc_id: str,
    system_prompt: str | None = None,
    *,
    references: str = "",
) -> LLMResult[BrdDraft]:
    """One writer call: a first draft, or a revision when `previous` and `feedback` are given."""
    user = f"<intake>\n{number_lines(intake_text)}\n</intake>"
    if references:  # the Reference_Block (spec 12); empty keeps the prompt unchanged
        user += f"\n\n{references}"
    revision = ""
    if previous is not None:
        listing = "\n".join(f"- {f}" for f in feedback)
        revision = (
            f"<previous_draft>\n{brd_draft_view(previous, doc_id)}\n</previous_draft>\n\n"
            f"The previous draft was rejected for these reasons:\n{listing}\n"
            "Return a corrected, complete draft."
        )
    user = mark_stable(user, revision)  # spec 71: the intake and the block stay the same
    return llm.generate(
        system=system_prompt_for(language, system_prompt),
        user=user,
        output=BrdDraft,
        tool_name=TOOL_NAME,
    )
