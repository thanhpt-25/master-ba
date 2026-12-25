"""The public surface of a source file: what other code may call (spec 47 section 6.4).

`surface` returns the exported names with their signatures, types and decorators, without
function bodies, comments and private members. It returns None when the text cannot be read
safely; the caller then shows the file in full.
"""

import ast
import re
from dataclasses import dataclass, field

VALUE_CHARS = 400  # the initial value of a constant is cut here

_TS_START = re.compile(r"[^\s{})\]|&?:.=,;]")  # a `{` alone opens the body of a wrapped head
_TS_KIND = re.compile(
    r"(?P<export>export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?"
    r"(?P<kind>class|interface|type|enum|const\s+enum|function|const|let|var)\b"
)
_TS_EXPORTED = re.compile(
    r"^export\s+(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?"
    r"(?:class|interface|type|enum|const\s+enum|function\*?|const|let|var)\s+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
_TS_PRIVATE = re.compile(r"(?:(?:static|override|readonly|async|declare)\s+)*(?:private\b|#)")
_DECORATOR = re.compile(r"@[\w.$]+\s*")
_PAIRS = {"(": ")", "[": "]", "{": "}"}
_REGEX_BEFORE = frozenset("(,=:[!&|?{;\n")


class _Unreadable(Exception):
    pass


def _blank(text: str) -> str:
    return "".join(c if c == "\n" else " " for c in text)


def _masked(text: str) -> tuple[str, str]:
    """The text without comments, and the same with strings and patterns blanked."""
    plain: list[str] = []
    mask: list[str] = []

    def put(a: str, b: str) -> None:
        plain.append(a)
        mask.append(b)

    def template(i: int) -> int:
        """The end of the template literal that opens at `i`."""
        i += 1
        while i < len(text):
            if text[i] == "\\":
                i += 2
            elif text[i] == "`":
                return i + 1
            elif text.startswith("${", i):
                depth, i = 1, i + 2
                while i < len(text) and depth:
                    if text[i] == "`":
                        i = template(i)
                        continue
                    depth += {"{": 1, "}": -1}.get(text[i], 0)
                    i += 1
            else:
                i += 1
        raise _Unreadable

    i = 0
    before = "\n"  # the last character that is not a space
    while i < len(text):
        c = text[i]
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i)
            if end < 0:
                raise _Unreadable
            put(_blank(text[i : end + 2]), _blank(text[i : end + 2]))
            i = end + 2
            continue
        end = i + 1
        if c in "'\"":
            while end < len(text) and text[end] not in (c, "\n"):
                end += 2 if text[end] == "\\" else 1
            if end >= len(text) or text[end] == "\n":  # an apostrophe in the text of a screen
                end = i + 1
            else:
                end += 1
        elif c == "`":
            end = template(i)
        elif c == "/" and (
            before in _REGEX_BEFORE or re.search(r"\breturn\s*$", "".join(mask[-8:]))
        ):
            in_set = False
            while end < len(text) and text[end] != "\n" and (in_set or text[end] != "/"):
                in_set = {"[": True, "]": False}.get(text[end], in_set)
                end += 2 if text[end] == "\\" else 1
            end = i + 1 if end >= len(text) or text[end] == "\n" else end + 1
        token = text[i:end]
        put(token, token if end == i + 1 and c not in "'\"" else "_" + _blank(token[1:]))
        if not token.isspace():
            before = token[-1]
        i = end
    return "".join(plain), "".join(mask)


def _match(mask: str) -> dict[int, int]:
    """The closing position of every opening bracket."""
    pairs: dict[int, int] = {}
    open_at: list[int] = []
    for i, c in enumerate(mask):
        if c in _PAIRS:
            open_at.append(i)
        elif c in ")]}":
            if not open_at or _PAIRS[mask[open_at[-1]]] != c:
                raise _Unreadable
            pairs[open_at.pop()] = i
    if open_at:
        raise _Unreadable
    return pairs


def _tidy(text: str) -> str:
    lines = (line.rstrip() for line in text.splitlines())
    return "\n".join(line for line in lines if line.strip())


@dataclass
class _Ts:
    text: str
    mask: str
    pairs: dict[int, int]
    out: list[str] = field(default_factory=list)

    def decorators(self, i: int, end: int) -> int:
        """The position after the decorators that start at `i`."""
        while True:
            while i < end and self.mask[i].isspace():
                i += 1
            found = _DECORATOR.match(self.mask, i, end)
            if not found:
                return i
            i = found.end()
            if i < end and self.mask[i] == "(":
                i = self.pairs[i] + 1

    def signature(self, start: int, end: int) -> tuple[str, int]:
        """The text up to the first function body, and where that code ends."""
        i = start
        called = False
        assigned = False  # an arrow before `=` belongs to a type, not to a body
        angle = 0  # inside `<T = X>` a `=` assigns nothing
        while i < end:
            c = self.mask[i]
            if self.mask.startswith("=>", i):
                if not (called and assigned):
                    i += 2
                    continue
                j = i + 2
                while j < end and self.mask[j].isspace():
                    j += 1
                return self.text[start:i].rstrip() + " => …;", self._after(j, end)
            head = self.mask[start:i].rstrip()
            if c == "{" and called and head[-1] not in ":<|&=,(?" and not head.endswith("=>"):
                return self.text[start:i].rstrip() + ";", self.pairs[i] + 1
            if c == ";":
                return self._value(self.text[start : i + 1]), i + 1
            angle = max(0, angle + {"<": 1, ">": -1}.get(c, 0))
            assigned = assigned or (c == "=" and not angle)
            if c in _PAIRS:
                called = called or c == "("
                i = self.pairs[i]
            i += 1
        return self._value(self.text[start:end].rstrip()), end

    def _after(self, i: int, end: int) -> int:
        while i < end and self.mask[i] != ";":
            i = self.pairs[i] + 1 if self.mask[i] in _PAIRS else i + 1
        return min(i + 1, end)

    @staticmethod
    def _value(text: str) -> str:
        return text if len(text) <= VALUE_CHARS else text[:VALUE_CHARS].rstrip() + " … (cut)"

    def class_of(self, start: int, code: int, end: int) -> str:
        body = self.mask.find("{", code, end)
        while body >= 0 and self.mask[code:body].rstrip()[-1:] in "<=:,|&":  # a type argument
            body = self.mask.find("{", self.pairs[body], end)
        if body < 0:
            raise _Unreadable
        close = self.pairs[body]
        lines = [self.text[start : body + 1]]
        i = body + 1
        while True:
            head = self.decorators(i, close)
            if head >= close:
                break
            if self.mask[head] == ";":
                i = head + 1
                continue
            member, after = self.signature(head, close)
            if not _TS_PRIVATE.match(self.mask, head):
                lines.append(self.text[i:head] + member)
            i = max(after, head + 1)
        return "\n".join([*lines, "}"])

    def statement(self, start: int, end: int) -> None:
        code = self.decorators(start, end)
        head = _TS_KIND.match(self.mask, code, end)
        if head is None:
            if self.mask.startswith("export", code):  # `export * from`, `export { a }`
                self.out.append(self.text[start:end])
            return
        kind = head["kind"].split()[0]
        if kind in ("interface", "type") or (head["export"] and "enum" in head["kind"]):
            self.out.append(self.text[start:end])
        elif not head["export"]:
            return
        elif kind == "class":
            self.out.append(self.class_of(start, code, end))
        else:
            self.out.append(self.text[start:code] + self.signature(code, end)[0])


def _typescript(source: str) -> str:
    text, mask = _masked(source)
    pairs = _match(mask)
    starts: list[int] = []
    depth_end = -1
    at = 0
    decorated = False
    for line in mask.splitlines(keepends=True):
        if at > depth_end and _TS_START.match(line):
            if not decorated:
                starts.append(at)
            decorated = line.startswith("@")
        for i, c in enumerate(line, start=at):
            if c in _PAIRS and i > depth_end:
                depth_end = pairs[i]
        at += len(line)
    ts = _Ts(text, mask, pairs)
    for start, end in zip(starts, [*starts[1:], len(text)], strict=True):
        ts.statement(start, end)
    shown = _tidy("\n".join(ts.out))
    for name in _TS_EXPORTED.findall(mask):
        if not re.search(rf"\b{re.escape(name)}\b", shown):
            raise _Unreadable
    return shown


def _public(name: str) -> bool:
    return not name.startswith("_") or name in ("__init__", "__call__")


def _python(source: str) -> str:
    def value(node: ast.stmt) -> str:
        text = ast.unparse(node)
        return text if len(text) <= VALUE_CHARS else text[:VALUE_CHARS].rstrip() + " … (cut)"

    def shown(nodes: list[ast.stmt], indent: str) -> list[str]:
        lines: list[str] = []
        for node in nodes:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if not _public(node.name):
                    continue
                node.body = [ast.Expr(ast.Constant(...))]
                text = ast.unparse(node).replace(":\n    ...", ": ...")
            elif isinstance(node, ast.ClassDef):
                inner = shown(node.body, "    ")
                node.body = [ast.Expr(ast.Constant(...))]
                head = ast.unparse(node).removesuffix("    ...").rstrip()
                text = "\n".join([head, *(inner or ["    ..."])])
            elif isinstance(node, ast.Assign | ast.AnnAssign):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names = [t.id for t in targets if isinstance(t, ast.Name)]
                if not names or not all(_public(n) for n in names):
                    continue
                text = value(node)
            else:
                continue
            lines += [indent + line for line in text.splitlines()]
        return lines

    return "\n".join(shown(ast.parse(source).body, ""))


def surface(path: str, source: str) -> str | None:
    """The public surface of a source file, None when it cannot be read, "" when it has none."""
    try:
        if path.endswith(".py"):
            return _python(source)
        if path.endswith((".ts", ".tsx")) and not path.endswith(".d.ts"):
            return _typescript(source)
    except (_Unreadable, SyntaxError, ValueError, RecursionError, IndexError):
        return None
    return ""


__all__ = ["VALUE_CHARS", "surface"]
