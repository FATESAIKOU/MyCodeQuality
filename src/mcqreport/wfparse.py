"""Minimal YAML subset parser for caller workflow files (design #139 section 2.2).

Stdlib only. Reads text and returns nested dict, list, str, or None. Anything outside the subset raises
ParseError with a code; it never guesses and never returns a partial result. It does not read files,
the clock, or the network.
"""

import re
from collections import namedtuple

MAX_BYTES = 256 * 1024
MAX_LINES = 5000
MAX_DEPTH = 20

NULL_WORDS = ("~", "null", "Null", "NULL")
RESERVED_START = "&*!%@`,[]{}|>?"
PLAIN_VALUE_BAD_START = "&*!%@`,]}"
ESCAPES = {'"': '"', "\\": "\\", "n": "\n", "t": "\t"}

COMMENT_RE = re.compile(r"(?:^|[ \t])#")
MARKER_RE = re.compile(r"(?:---|\.\.\.)(?:[ \t]|$)")
HEX4_RE = re.compile(r"[0-9a-fA-F]{4}")
# The printable set PyYAML uses, minus the characters PyYAML itself treats as line breaks (NEL, LS, PS).
BAD_ASCII_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _bad_non_ascii(ch):
    """PyYAML rejects code points outside its printable set, and NEL, LS and PS (it reads them as breaks)."""
    code = ord(ch)
    if code in (0x85, 0x2028, 0x2029) or 0x7F < code < 0xA0:
        return True
    return 0xD800 <= code <= 0xDFFF or code in (0xFFFE, 0xFFFF)


_Tok = namedtuple("_Tok", "index indent text")


class ParseError(Exception):
    """Rejected input. `code` is a section 2.2 code; `line` is the 1-based line number when known, else None."""

    def __init__(self, code, line=None):
        super().__init__(code)
        self.code = code
        self.line = line


def parse_workflow(data):
    """Parse one caller workflow (bytes or str) into a dict. Raises ParseError; never returns partial results."""
    text = _decode(data)
    lines = _split_lines(text)
    _prescan(lines)
    parser = _Parser(lines, text.endswith("\n"))
    try:
        return parser.document()
    except ParseError as err:
        if err.line is None:
            err.line = parser.line
        raise


def _decode(data):
    if isinstance(data, bytes):
        if len(data) > MAX_BYTES:
            raise ParseError("too_large")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ParseError("bad_utf8") from None
    else:
        if len(data.encode("utf-8", "surrogatepass")) > MAX_BYTES:
            raise ParseError("too_large")
        text = data
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _split_lines(text):
    if BAD_ASCII_RE.search(text) or any(_bad_non_ascii(ch) for ch in text if ord(ch) > 0x7F):
        raise ParseError("bad_scalar")
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    if len(lines) > MAX_LINES:
        raise ParseError("too_many_lines")
    return lines


def _prescan(lines):
    """Whole-file checks that need no structure: tabs, document markers, directives.

    Column-0 lines are never block scalar content (content is always indented past its parent), so a
    column-0 marker is always structural. The first significant `---` is dropped; any other marker is refused.
    """
    first = True
    for index, raw in enumerate(lines):
        _check_tabs(raw, index + 1)
        body = raw.strip(" \t")
        if body and not body.startswith("#"):
            _check_document_line(lines, index, raw, first)
            first = False


def _check_tabs(raw, line):
    if "\t" in raw[: len(raw) - len(raw.lstrip(" \t"))]:
        raise ParseError("tab_indent", line)
    if "\t" in raw:  # tabs past the indentation are refused: the subset does not need them
        raise ParseError("unsupported_syntax", line)


def _check_document_line(lines, index, raw, first):
    if MARKER_RE.match(raw):
        if not first or raw.rstrip(" \t") != "---":
            raise ParseError("unsupported_syntax", index + 1)
        lines[index] = ""
    elif first and raw.startswith("%"):
        raise ParseError("unsupported_syntax", index + 1)


class _Parser:
    def __init__(self, lines, final_break):
        self.lines = lines
        self.final_break = final_break  # False when the last physical line has no line break
        self.i = 0
        self.line = None

    def document(self):
        tok = self._peek()
        if tok is None:
            raise ParseError("empty_file")
        if _is_seq(tok.text) or _split_key(tok.text) is None:
            raise ParseError("not_a_mapping", tok.index + 1)
        result = self._mapping(tok.indent, 1)
        if self._peek() is not None:
            raise ParseError("bad_indent", self.line)
        return result

    def _peek(self):
        """Next significant line from self.i, not consumed. Blank and comment-only lines are skipped."""
        while self.i < len(self.lines):
            raw = self.lines[self.i]
            body = raw.lstrip(" ")
            if body and not body.startswith("#"):
                self.line = self.i + 1
                return _Tok(self.i, len(raw) - len(body), body.rstrip(" "))
            self.i += 1
        return None

    def _enter(self, depth):
        if depth > MAX_DEPTH:
            raise ParseError("too_deep", self.line)

    def _mapping(self, indent, depth):
        self._enter(depth)
        out = {}
        while True:
            tok = self._peek()
            if tok is None or tok.indent < indent:
                return out
            if tok.indent > indent or _is_seq(tok.text):
                raise ParseError("bad_indent", tok.index + 1)
            pair = _split_key(tok.text)
            if pair is None:
                raise ParseError("unsupported_syntax", tok.index + 1)
            key, rest = pair
            if key in out:
                raise ParseError("duplicate_key", tok.index + 1)
            self.i = tok.index + 1
            out[key] = self._value(rest, indent, depth + 1, same_seq=True)

    def _sequence(self, indent, depth):
        self._enter(depth)
        items = []
        while True:
            tok = self._peek()
            if tok is None or tok.indent < indent:
                return items
            if tok.indent > indent:
                raise ParseError("bad_indent", tok.index + 1)
            if not _is_seq(tok.text):
                return items
            items.append(self._item(tok, depth + 1))

    def _item(self, tok, child):
        stripped = tok.text[1:].lstrip(" ")
        if _is_seq(stripped):
            raise ParseError("unsupported_syntax", tok.index + 1)
        if stripped and _split_key(stripped) is not None:
            # "- key: v": the mapping's column is where `key` starts; rewrite the line so the mapping parser reads it.
            col = tok.indent + len(tok.text) - len(stripped)
            self.lines[tok.index] = " " * col + stripped
            self.i = tok.index
            return self._mapping(col, child)
        self.i = tok.index + 1
        return self._value(stripped, tok.indent, child)

    def _value(self, rest, indent, child, same_seq=False):
        """Value after a key or dash. `indent` is the parent's indentation; `child` is the depth of a container."""
        if _strip_comment(rest) == "":
            return self._nested(indent, child, same_seq)
        head = rest[0]
        if head in "|>":
            return self._block_scalar(rest, indent)
        if head in "[{":
            return self._flow(rest, child)
        value = _quoted_scalar(rest) if head in "'\"" else _plain(rest)
        self._no_continuation(indent)
        return value

    def _no_continuation(self, indent):
        """A scalar value cannot continue on a more-indented line (multi-line plain or quoted scalars)."""
        tok = self._peek()
        if tok is not None and tok.indent > indent:
            raise ParseError("unsupported_syntax", tok.index + 1)

    def _nested(self, indent, child, same_seq):
        tok = self._peek()
        if tok is None:
            return None
        if tok.indent > indent:
            if _is_seq(tok.text):
                return self._sequence(tok.indent, child)
            return self._mapping(tok.indent, child)
        if same_seq and tok.indent == indent and _is_seq(tok.text):
            return self._sequence(indent, child)  # "key:" followed by "- x" at the key's own column
        return None

    def _flow(self, rest, depth):
        self._enter(depth)
        close = "]" if rest[0] == "[" else "}"
        parts, end = _flow_split(rest, close)
        if not _tail_ok(rest[end + 1 :]):
            raise ParseError("unsupported_syntax", self.line)
        stripped = [part.strip(" ") for part in parts]
        if stripped == [""]:
            return [] if close == "]" else {}
        if "" in stripped or any(part == "-" or part.startswith("- ") for part in stripped):
            raise ParseError("unsupported_syntax", self.line)  # empty element, or a block dash inside flow
        if close == "]":
            return [_flow_scalar(part) for part in stripped]
        return _flow_map(stripped)

    def _block_scalar(self, rest, parent):
        style, chomp, explicit = _block_header(rest)
        content, appended = self._block_lines(self._block_indent(parent, explicit))
        unbroken_end = self.i == len(self.lines) and appended and not self.final_break
        return _block_value(style, chomp, content, unbroken_end)

    def _block_indent(self, parent, explicit):
        """Content indentation of a block scalar; None when the body is empty."""
        if explicit:
            return parent + explicit
        for raw in self.lines[self.i :]:
            if raw.strip(" "):
                indent = len(raw) - len(raw.lstrip(" "))
                return indent if indent > parent else None
        return None

    def _block_lines(self, ci):
        """Raw content lines of a block scalar, with `ci` stripped. Blank lines become "".
        The body ends at the first non-blank line indented less than `ci`.
        Returns (lines, whether the last line read contributed a line)."""
        out = []
        started = False
        appended = False
        while self.i < len(self.lines):
            raw = self.lines[self.i]
            if raw.strip(" "):
                if ci is None or _indent_of(raw) < ci:
                    break
                out.append(raw[ci:])
                started = True
                appended = True
            else:
                piece = self._blank_piece(raw, ci, started)
                appended = piece is not None
                if appended:
                    out.append(piece)
            self.i += 1
        return out, appended

    def _blank_piece(self, raw, ci, started):
        """Text of a blank line inside a block scalar, or None when it is not a line of the value."""
        piece = ""
        if ci is not None:
            if not started and len(raw) > ci:
                raise ParseError("bad_indent", self.i + 1)  # blank line deeper than the content it precedes
            piece = raw[ci:]
        # A blank final line with no line break after it is not a line of the value.
        if piece or self.i < len(self.lines) - 1 or self.final_break:
            return piece
        return None


def _is_seq(text):
    return text == "-" or text.startswith("- ")


def _indent_of(raw):
    return len(raw) - len(raw.lstrip(" "))


def _tail_ok(tail):
    """Text after a complete value: nothing, or a comment that is separated from the value by whitespace."""
    stripped = tail.lstrip(" \t")
    return stripped == "" or (stripped[0] == "#" and len(stripped) != len(tail))


def _strip_comment(text):
    match = COMMENT_RE.search(text)
    return (text[: match.start()] if match else text).strip(" \t")


def _key_colon(text):
    """Index of the first ':' that ends a plain key (followed by a space or the end), or -1."""
    for j, ch in enumerate(text):
        if ch == ":" and text[j + 1 : j + 2] in ("", " "):
            return j
    return -1


def _split_key(text):
    """(key, rest) when `text` starts a `key: rest` pair, else None. Raises for key forms outside the subset."""
    if text == "?" or text.startswith("? "):
        raise ParseError("unsupported_syntax")  # complex key
    if text[0] in "'\"":
        key, end = _quoted(text, 0)
        after = text[end:].lstrip(" ")
        if after[:1] != ":" or (len(after) > 1 and after[1] != " "):
            return None
        return key, after[1:].lstrip(" ")
    j = _key_colon(text)
    if j < 0:
        return None
    key = text[:j].rstrip(" ")
    _check_plain_key(key)
    return key, text[j + 1 :].lstrip(" ")


def _check_plain_key(key):
    if not key or key[0] in RESERVED_START or COMMENT_RE.search(key) or key in NULL_WORDS or key == "<<":
        raise ParseError("unsupported_syntax")


def _plain(rest):
    value = _strip_comment(rest)
    if value[0] in PLAIN_VALUE_BAD_START or value in ("?", "-") or value[:2] in ("? ", "- "):
        raise ParseError("unsupported_syntax")
    if ": " in value or value.endswith(":"):
        raise ParseError("unsupported_syntax")
    return _null_or(value)


def _null_or(value):
    return None if value in NULL_WORDS else value


def _quoted_scalar(rest):
    value, end = _quoted(rest, 0)
    if not _tail_ok(rest[end:]):
        raise ParseError("bad_scalar")
    return value


def _quoted(text, start):
    """Read the quoted scalar at text[start]. Returns (value, index just after the closing quote)."""
    if text[start] == "'":
        return _single_quoted(text, start)
    return _double_quoted(text, start)


def _single_quoted(text, start):
    out = []
    pos = start + 1
    while pos < len(text):
        if text[pos] != "'":
            out.append(text[pos])
            pos += 1
        elif text[pos + 1 : pos + 2] == "'":
            out.append("'")
            pos += 2
        else:
            return "".join(out), pos + 1
    raise ParseError("bad_scalar")


def _double_quoted(text, start):
    out = []
    pos = start + 1
    while pos < len(text):
        ch = text[pos]
        if ch == '"':
            return "".join(out), pos + 1
        if ch == "\\":
            char, pos = _escape(text, pos)
            out.append(char)
        else:
            out.append(ch)
            pos += 1
    raise ParseError("bad_scalar")


def _escape(text, pos):
    """Decode the escape at text[pos] (a backslash). Returns (char, index just after the escape)."""
    code = text[pos + 1 : pos + 2]
    if code in ESCAPES:
        return ESCAPES[code], pos + 2
    digits = text[pos + 2 : pos + 6]
    if code == "u" and HEX4_RE.fullmatch(digits):
        return chr(int(digits, 16)), pos + 6
    raise ParseError("bad_scalar")


def _block_header(rest):
    """Parse `|` or `>` with optional chomping and indentation indicators (either order) and a trailing comment."""
    j = 1
    mods = ""
    while j < len(rest) and rest[j] in "+-123456789" and len(mods) < 2:
        mods += rest[j]
        j += 1
    chomp = [c for c in mods if c in "+-"]
    digits = [c for c in mods if c.isdigit()]
    if len(chomp) + len(digits) != len(mods) or len(chomp) > 1 or len(digits) > 1 or not _tail_ok(rest[j:]):
        raise ParseError("bad_scalar")
    return rest[0], (chomp[0] if chomp else ""), int(digits[0]) if digits else 0


def _block_value(style, chomp, lines, unbroken_end):
    """Block scalar text. `unbroken_end`: the body runs to the end of a file with no final line break."""
    trailing = 0
    while lines and lines[-1] == "":
        lines.pop()
        trailing += 1
    if not lines:
        return "\n" * trailing if chomp == "+" else ""
    body = "\n".join(lines) if style == "|" else _fold(lines)
    if chomp == "-":
        return body
    value = body + "\n" + ("\n" * trailing if chomp == "+" else "")
    if unbroken_end and not trailing:
        value = value[:-1]
    return value


def _fold(lines):
    """Folded (`>`) block text: a single line break between two plain lines becomes a space; spaced lines keep breaks."""
    out = []
    prev_spaced = None
    empties = 0
    for line in lines:
        if line == "":
            empties += 1
            continue
        spaced = line[0] == " "
        if prev_spaced is None:
            out.append("\n" * empties)
        elif prev_spaced or spaced:
            out.append("\n" * (empties + 1))
        elif empties == 0:
            out.append(" ")
        else:
            out.append("\n" * empties)
        out.append(line)
        prev_spaced = spaced
        empties = 0
    return "".join(out)


def _flow_split(rest, close):
    """Split a one-line flow collection into raw element texts. Returns (parts, index of the closing bracket)."""
    parts = []
    part_start = 1
    blank = True  # the current element has only spaces so far; kept as a flag so the scan stays linear
    # A quote starts a quoted scalar only at an element start or at a flow value, right after the key's colon (#187).
    quote_ok = True
    pos = 1
    while pos < len(rest):
        ch = rest[pos]
        if ch == close:
            parts.append(rest[part_start:pos])
            return parts, pos
        if ch in "[]{}":
            raise ParseError("unsupported_syntax")
        if ch == ",":
            parts.append(rest[part_start:pos])
            part_start = pos + 1
            blank = True
            quote_ok = True
        elif ch in "'\"" and quote_ok:
            _, pos = _quoted(rest, pos)
            blank = False
            quote_ok = False
            continue
        elif ch == "?" or (ch == ":" and blank):
            raise ParseError("unsupported_syntax")  # PyYAML ends or refuses plain scalars here in flow context
        elif ch != " ":
            blank = False
            # Only a key/value separator (': ' in flow context) starts a value, so only then may a quote
            # open a quoted scalar. A bare ':' stays inside the plain scalar, as PyYAML reads it (#187).
            quote_ok = ch == ":" and rest[pos + 1 : pos + 2] == " "
        pos += 1
    raise ParseError("unsupported_syntax")  # the collection does not close on this line


def _flow_scalar(text):
    if text[0] in "'\"":
        value, end = _quoted(text, 0)
        if end != len(text):
            raise ParseError("unsupported_syntax")
        return value
    if text[0] in RESERVED_START or text[0] == ":" or COMMENT_RE.search(text) or ": " in text or text.endswith(":"):
        raise ParseError("unsupported_syntax")
    return _null_or(text)


def _flow_map(parts):
    out = {}
    for part in parts:
        pair = _split_key(part)
        if pair is None:
            raise ParseError("unsupported_syntax")
        key, rest = pair
        if key in out:
            raise ParseError("duplicate_key")
        out[key] = None if rest == "" else _flow_scalar(rest)
    return out
