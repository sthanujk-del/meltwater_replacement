"""Tolerant parser and matcher for Meltwater-style Boolean searches.

Pipeline:  query text -> tokenize() -> Parser -> AST (Node subclasses)
           item text  -> Document (normalised tokens with positions)
           AST.spans(document) -> list of (start, end) positions; non-empty == match

Positions are floats: a Latin/Malay word advances the position by 1, a CJK
character by 0.5, so NEAR/n distances involving Chinese count characters / 2
as a rough word distance (see DECISIONS.md).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# --------------------------------------------------------------------------
# Errors and warnings
# --------------------------------------------------------------------------


class BooleanSyntaxError(Exception):
    def __init__(self, message: str, position: int):
        super().__init__(f"{message} (at character {position})")
        self.message = message
        self.position = position

    def to_dict(self):
        return {"message": self.message, "position": self.position}


@dataclass
class Warning_:
    message: str
    position: int

    def to_dict(self):
        return {"message": self.message, "position": self.position}


# --------------------------------------------------------------------------
# Text normalisation shared by queries and documents
# --------------------------------------------------------------------------

QUOTE_CHARS = {"“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "＂": '"'}


def _is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x20000 <= cp <= 0x2A6DF
        or 0xF900 <= cp <= 0xFAFF
        or 0x3040 <= cp <= 0x30FF  # kana
        or 0xAC00 <= cp <= 0xD7AF  # hangul
    )


def fold_accents(s: str) -> str:
    out = []
    for ch in unicodedata.normalize("NFKD", s):
        if unicodedata.category(ch) != "Mn":
            out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


@dataclass
class Tok:
    text: str  # accent-folded, original case
    low: str  # accent-folded, casefolded
    pos: float
    cjk: bool

    @property
    def end(self) -> float:
        return self.pos + (0.5 if self.cjk else 1.0)


def text_tokens(s: str) -> list[Tok]:
    """Split text into word tokens. CJK characters and symbols (emoji, flag
    regional indicators) are single-character tokens; punctuation separates."""
    s = fold_accents(s)
    toks: list[Tok] = []
    pos = 0.0
    buf = []

    def flush():
        nonlocal pos
        if buf:
            w = "".join(buf)
            toks.append(Tok(w, w.casefold(), pos, False))
            pos += 1
            buf.clear()

    for ch in s:
        if _is_cjk(ch):
            flush()
            toks.append(Tok(ch, ch, pos, True))
            pos += 0.5
        elif ch.isalnum():
            buf.append(ch)
        else:
            flush()
            cat = unicodedata.category(ch)
            if cat in ("So", "Sk") and ch not in "^`":
                toks.append(Tok(ch, ch, pos, True))
                pos += 0.5
    flush()
    return toks


class Document:
    """An item prepared for matching. Build once per item, reuse across searches."""

    __slots__ = ("tokens", "is_malaysian", "language", "_index", "platform", "outlet_slug", "on_medialist")

    def __init__(self, text: str, is_malaysian: bool = False, language: str | None = None, *,
                 platform: str | None = None, outlet_slug: str | None = None, on_medialist: bool = False):
        self.tokens = text_tokens(text or "")
        # country:my = Malaysian outlet, any media-list outlet, or a .my domain (v3 spec 11)
        self.is_malaysian = bool(is_malaysian) or bool(on_medialist)
        self.language = (language or "").lower()
        self.platform = (platform or "").lower()
        self.outlet_slug = (outlet_slug or "").lower()
        self.on_medialist = bool(on_medialist)
        idx: dict[str, list[int]] = {}
        for i, t in enumerate(self.tokens):
            idx.setdefault(t.low, []).append(i)
        self._index = idx

    def candidates(self, first_low: str, prefix: bool) -> list[int]:
        if not prefix:
            return self._index.get(first_low, [])
        out = []
        for k, v in self._index.items():
            if k.startswith(first_low):
                out.extend(v)
        out.sort()
        return out


# --------------------------------------------------------------------------
# AST
# --------------------------------------------------------------------------

Span = tuple  # (start_pos, end_pos)


class Node:
    def spans(self, doc: Document) -> list[Span]:  # pragma: no cover - abstract
        raise NotImplementedError

    def matches(self, doc: Document) -> bool:
        return bool(self.spans(doc))


@dataclass
class Term(Node):
    raw: str
    words: list  # list[Tok] from the query, lower-cased in .low
    wildcard: bool = False
    case_sensitive: bool = False
    position: int = 0

    def spans(self, doc):
        if not self.words:
            return []
        n = len(self.words)
        out = []
        first = self.words[0]
        last_is_prefix = self.wildcard
        cands = doc.candidates(first.low, prefix=(self.wildcard and n == 1))
        toks = doc.tokens
        for i in cands:
            if i + n > len(toks):
                continue
            ok = True
            for j, w in enumerate(self.words):
                t = toks[i + j]
                a, b = (t.text, w.text) if self.case_sensitive else (t.low, w.low)
                if last_is_prefix and j == n - 1:
                    if not a.startswith(b):
                        ok = False
                        break
                elif a != b:
                    ok = False
                    break
            if ok:
                out.append((toks[i].pos, toks[i + n - 1].end))
        return out

    def describe(self):
        return f'"{self.raw}"' if " " in self.raw else self.raw


@dataclass
class Field(Node):
    name: str
    value: str
    position: int = 0

    def spans(self, doc):
        if self.name == "country":
            if self.value.lower() == "my" and doc.is_malaysian:
                return [(-1.0, -1.0)]
            return []
        if self.name == "language":
            return [(-1.0, -1.0)] if doc.language == self.value.lower() else []
        if self.name == "platform":
            vals = {v.lower() for v in self.value.split("|")}
            plat = getattr(doc, "platform", "") or ""
            return [(-1.0, -1.0)] if plat in vals or (plat == "web" and "news" in vals) else []
        if self.name == "source":
            ok = False
            for v in self.value.lower().split("|"):
                if v == "medialist":
                    ok = ok or getattr(doc, "on_medialist", False)
                else:
                    ok = ok or (getattr(doc, "outlet_slug", "") == v)
            return [(-1.0, -1.0)] if ok else []
        return []  # sourceID and other ignored fields are always false

    def describe(self):
        return f"{self.name}:{self.value}"


@dataclass
class Or(Node):
    children: list

    def spans(self, doc):
        out = []
        for c in self.children:
            out.extend(c.spans(doc))
        return out


@dataclass
class And(Node):
    children: list
    implicit: bool = False

    def spans(self, doc):
        out = []
        for c in self.children:
            s = c.spans(doc)
            if not s:
                return []
            out.extend(s)
        return out


@dataclass
class Not(Node):
    left: Node | None
    right: Node

    def spans(self, doc):
        if self.right.spans(doc):
            return []
        if self.left is None:
            return [(-1.0, -1.0)]
        return self.left.spans(doc)


@dataclass
class Near(Node):
    left: Node
    right: Node
    distance: int

    def spans(self, doc):
        ls = [s for s in self.left.spans(doc) if s[0] >= 0]
        if not ls:
            return []
        rs = [s for s in self.right.spans(doc) if s[0] >= 0]
        if not rs:
            return []
        out = []
        n = self.distance
        for l0, l1 in ls:
            for r0, r1 in rs:
                # spans are [start, end); gap = words strictly between them
                if r0 >= l1:
                    gap = r0 - l1
                elif l0 >= r1:
                    gap = l0 - r1
                else:
                    gap = 0
                if gap <= n:
                    out.append((min(l0, r0), max(l1, r1)))
        return out


# --------------------------------------------------------------------------
# Tokenizer
# --------------------------------------------------------------------------


@dataclass
class QTok:
    kind: str  # LP RP PHRASE WORD AND OR NOT NEAR FIELD EOF
    value: str
    pos: int
    extra: object = None


KNOWN_FIELDS = {"country", "sourceid", "casesensitive", "language", "source", "platform"}
NEAR_RE = re.compile(r"(?i)near/(\d+)$")
WORD_STOP = set(' \t\r\n()"')


def strip_comments(text: str, warnings: list) -> str:
    """Replace !!comment!! with spaces (keeps character positions stable)."""
    out = list(text)
    i = 0
    while True:
        a = text.find("!!", i)
        if a < 0:
            break
        b = text.find("!!", a + 2)
        if b < 0:
            raise BooleanSyntaxError("Unclosed comment marker !!", a)
        for k in range(a, b + 2):
            if out[k] != "\n":
                out[k] = " "
        i = b + 2
    return "".join(out)


def tokenize(text: str, warnings: list) -> list[QTok]:
    for ch, rep in QUOTE_CHARS.items():
        idx = text.find(ch)
        while idx >= 0:
            warnings.append(Warning_(f"Curly quote {ch} normalised to a straight quote", idx))
            idx = text.find(ch, idx + 1)
        text = text.replace(ch, rep)
    text = strip_comments(text, warnings)
    toks: list[QTok] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
            continue
        if c == "(":
            toks.append(QTok("LP", c, i))
            i += 1
            continue
        if c == ")":
            toks.append(QTok("RP", c, i))
            i += 1
            continue
        if c == '"':
            j = text.find('"', i + 1)
            if j < 0:
                raise BooleanSyntaxError("Unclosed quote", i)
            toks.append(QTok("PHRASE", text[i + 1 : j], i))
            i = j + 1
            continue
        # bare word / operator / field
        j = i
        while j < n and text[j] not in WORD_STOP:
            j += 1
        word = text[i:j]
        # field?  name:value  name:"value"  name:(expr)
        m = re.match(r"([A-Za-z]+):(.*)$", word)
        if m:
            fname = m.group(1)
            if fname.lower() not in KNOWN_FIELDS:
                raise BooleanSyntaxError(f"Unknown field '{fname}:'", i)
            rest = m.group(2)
            if rest == "" and j < n and text[j] == '"':
                k = text.find('"', j + 1)
                if k < 0:
                    raise BooleanSyntaxError("Unclosed quote", j)
                toks.append(QTok("FIELD", fname.lower(), i, text[j + 1 : k]))
                i = k + 1
                continue
            if rest == "" and j < n and text[j] == "(":
                toks.append(QTok("FIELD", fname.lower(), i, "("))
                i = j  # the parser will consume the parenthesised group
                continue
            if rest == "":
                raise BooleanSyntaxError(f"Field '{fname}:' has no value", i)
            toks.append(QTok("FIELD", fname.lower(), i, rest))
            i = j
            continue
        up = word.upper()
        if up in ("AND", "OR", "NOT"):
            if word != up:
                warnings.append(Warning_(f"Lower-case operator '{word}' read as {up}", i))
            toks.append(QTok(up, word, i))
        elif NEAR_RE.match(word):
            if not word.startswith("NEAR"):
                warnings.append(Warning_(f"Lower-case operator '{word}' read as NEAR", i))
            toks.append(QTok("NEAR", word, i, int(NEAR_RE.match(word).group(1))))
        elif up == "NEAR" or up.startswith("NEAR/"):
            raise BooleanSyntaxError("NEAR needs a distance, e.g. NEAR/10", i)
        else:
            toks.append(QTok("WORD", word, i))
        i = j
    toks.append(QTok("EOF", "", n))
    return toks


# --------------------------------------------------------------------------
# Parser
#
# Precedence (loosest first):
#   NOT (binary: everything to its left, minus everything to its right)
#   OR
#   AND / implicit AND
#   NEAR/n
#   unary NOT, primary
# --------------------------------------------------------------------------


class Parser:
    def __init__(self, toks: list[QTok], warnings: list):
        self.toks = toks
        self.i = 0
        self.warnings = warnings
        self.terms: list[Term] = []

    def peek(self):
        return self.toks[self.i]

    def take(self):
        t = self.toks[self.i]
        self.i += 1
        return t

    def parse(self) -> Node:
        if self.peek().kind == "EOF":
            raise BooleanSyntaxError("Search is empty", 0)
        node = self.parse_not()
        t = self.peek()
        if t.kind == "RP":
            raise BooleanSyntaxError("Unbalanced ')': no matching '('", t.pos)
        if t.kind != "EOF":
            raise BooleanSyntaxError(f"Unexpected '{t.value}'", t.pos)
        return node

    def parse_not(self):
        left = self.parse_or()
        while self.peek().kind == "NOT":
            self.take()
            right = self.parse_or()
            left = Not(left, right)
        return left

    def parse_or(self):
        items = [self.parse_and()]
        while self.peek().kind == "OR":
            self.take()
            items.append(self.parse_and())
        return items[0] if len(items) == 1 else Or(items)

    def _starts_operand(self, t):
        return t.kind in ("LP", "PHRASE", "WORD", "FIELD")

    def parse_and(self):
        items = [self.parse_near()]
        implicit = False
        while True:
            t = self.peek()
            if t.kind == "AND":
                self.take()
                if self.peek().kind == "NOT":  # "A AND NOT B"
                    self.take()
                    items.append(Not(None, self.parse_near()))
                else:
                    items.append(self.parse_near())
            elif self._starts_operand(t):
                self.warnings.append(
                    Warning_(f"No operator before '{t.value or t.kind}': read as AND", t.pos)
                )
                implicit = True
                items.append(self.parse_near())
            else:
                break
        return items[0] if len(items) == 1 else And(items, implicit)

    def parse_near(self):
        left = self.parse_unary()
        while self.peek().kind == "NEAR":
            d = self.take().extra
            right = self.parse_unary()
            left = Near(left, right, d)
        return left

    def parse_unary(self):
        t = self.peek()
        if t.kind == "NOT":
            self.take()
            return Not(None, self.parse_unary())
        return self.parse_primary()

    def parse_primary(self, case_sensitive=False):
        t = self.take()
        if t.kind == "LP":
            if self.peek().kind == "RP":
                raise BooleanSyntaxError("Empty parentheses", t.pos)
            node = self.parse_not()
            close = self.take()
            if close.kind != "RP":
                raise BooleanSyntaxError("Unbalanced '(': no matching ')'", t.pos)
            return node
        if t.kind in ("PHRASE", "WORD"):
            return self.make_term(t, case_sensitive)
        if t.kind == "FIELD":
            return self.make_field(t)
        if t.kind == "EOF":
            raise BooleanSyntaxError("Search ends where a term was expected", t.pos)
        if t.kind == "RP":
            raise BooleanSyntaxError("Unbalanced ')' or missing term before it", t.pos)
        raise BooleanSyntaxError(f"Operator '{t.value}' where a term was expected", t.pos)

    def make_term(self, t: QTok, case_sensitive: bool):
        raw = t.value
        wildcard = raw.endswith("*")
        core = raw.rstrip("*")
        if "*" in core:
            self.warnings.append(Warning_(f"Wildcard only supported at the end of a word: '{raw}'", t.pos))
            core = core.replace("*", "")
        words = text_tokens(core)
        if not words:
            self.warnings.append(Warning_(f"Term '{raw}' has no matchable characters", t.pos))
        term = Term(raw=raw, words=words, wildcard=wildcard, case_sensitive=case_sensitive, position=t.pos)
        self.terms.append(term)
        return term

    def make_field(self, t: QTok):
        name = t.value
        if name == "casesensitive":
            if t.extra != "(":
                # caseSensitive:MINI or caseSensitive:"MINI"
                return self.make_term(QTok("PHRASE", t.extra, t.pos), True)
            lp = self.take()
            inner = self.parse_cs_group()
            rp = self.take()
            if rp.kind != "RP":
                raise BooleanSyntaxError("Unbalanced '(' after caseSensitive:", lp.pos)
            return inner
        if name in ("platform", "source") and t.extra == "(":
            # platform:(instagram OR tiktok) — a flat OR list of values
            lp = self.take()
            vals = []
            while True:
                nt = self.take()
                if nt.kind == "RP":
                    break
                if nt.kind == "EOF":
                    raise BooleanSyntaxError(f"Unbalanced '(' after {name}:", lp.pos)
                if nt.kind in ("WORD", "PHRASE"):
                    vals.append(nt.value)
                elif nt.kind == "OR":
                    continue
                else:
                    raise BooleanSyntaxError(f"Only OR lists are allowed inside {name}:( )", nt.pos)
            if not vals:
                raise BooleanSyntaxError(f"{name}:( ) is empty", lp.pos)
            return self._check_values(Field(name, "|".join(vals), t.pos))
        if t.extra == "(":
            raise BooleanSyntaxError(f"Field '{name}:' does not take a group", t.pos)
        if name in ("platform", "source"):
            return self._check_values(Field(name, t.extra, t.pos))
        if name == "sourceid":
            self.warnings.append(
                Warning_("sourceID is Meltwater-specific and is ignored (always false)", t.pos)
            )
            return Field("sourceID", t.extra, t.pos)
        if name == "country" and t.extra.lower() != "my":
            self.warnings.append(
                Warning_(f"Only country:my is supported; country:{t.extra} never matches", t.pos)
            )
        return Field(name, t.extra, t.pos)

    PLATFORMS = {"instagram", "tiktok", "facebook", "youtube", "web", "news", "story", "x"}

    def _check_values(self, f):
        if f.name == "platform":
            bad = [v for v in f.value.split("|") if v.lower() not in self.PLATFORMS]
            if bad:
                self.warnings.append(Warning_(f"Unknown platform {', '.join(bad)} (use instagram, tiktok, facebook, "
                                              "youtube or web)", f.position))
        return f

    def parse_cs_group(self):
        """Inside caseSensitive:( ... ) every term is case-sensitive."""
        items = []
        while True:
            t = self.peek()
            if t.kind in ("PHRASE", "WORD"):
                self.take()
                items.append(self.make_term(t, True))
            else:
                raise BooleanSyntaxError("caseSensitive:( ) expects terms joined by OR", t.pos)
            if self.peek().kind == "OR":
                self.take()
                continue
            break
        return items[0] if len(items) == 1 else Or(items)


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


@dataclass
class ParseResult:
    ast: Node | None
    warnings: list = field(default_factory=list)
    error: BooleanSyntaxError | None = None
    terms: list = field(default_factory=list)

    @property
    def ok(self):
        return self.error is None

    def matches(self, doc: Document) -> bool:
        return self.ast is not None and self.ast.matches(doc)

    def to_dict(self):
        return {
            "ok": self.ok,
            "error": self.error.to_dict() if self.error else None,
            "warnings": [w.to_dict() for w in self.warnings],
        }


SUSPICIOUS = [
    (re.compile(r"^(BMW|MINI)(M|X|Z|i)\d"), "looks like a missing space (e.g. 'BMW M340i')"),
]


def _walk(node):
    yield node
    for attr in ("children",):
        for c in getattr(node, attr, []) or []:
            yield from _walk(c)
    for attr in ("left", "right"):
        c = getattr(node, attr, None)
        if isinstance(c, Node):
            yield from _walk(c)


def lint(result: ParseResult):
    if result.ast is None:
        return
    for node in _walk(result.ast):
        if isinstance(node, Or):
            seen = set()
            for c in node.children:
                if isinstance(c, Term):
                    key = ("cs:" if c.case_sensitive else "") + c.raw.casefold()
                    if key in seen:
                        result.warnings.append(Warning_(f"Duplicate term '{c.raw}' in the same OR group", c.position))
                    seen.add(key)
    for t in result.terms:
        for rx, msg in SUSPICIOUS:
            if rx.match(t.raw):
                result.warnings.append(Warning_(f"'{t.raw}' {msg}", t.position))


def parse(text: str) -> ParseResult:
    warnings: list = []
    try:
        toks = tokenize(text or "", warnings)
        p = Parser(toks, warnings)
        ast = p.parse()
        res = ParseResult(ast, warnings, None, p.terms)
        lint(res)
        res.warnings.sort(key=lambda w: w.position)
        return res
    except BooleanSyntaxError as e:
        return ParseResult(None, warnings, e, [])
    except RecursionError:
        return ParseResult(None, warnings, BooleanSyntaxError("Search is nested too deeply", 0), [])


def describe(node: Node, depth=0, max_depth=3) -> str:
    """Compact structural description, used in tests and the editor."""
    if depth >= max_depth:
        return "…"
    d = lambda n: describe(n, depth + 1, max_depth)  # noqa: E731
    if isinstance(node, Term):
        return node.describe()
    if isinstance(node, Field):
        return node.describe()
    if isinstance(node, Or):
        return "OR(" + ", ".join(d(c) for c in node.children) + ")"
    if isinstance(node, And):
        return "AND(" + ", ".join(d(c) for c in node.children) + ")"
    if isinstance(node, Not):
        return f"NOT({d(node.left) if node.left else ''} - {d(node.right)})"
    if isinstance(node, Near):
        return f"NEAR{node.distance}({d(node.left)}, {d(node.right)})"
    return "?"
