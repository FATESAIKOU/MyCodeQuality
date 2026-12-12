"""Gate analysis for a task job's `if` (design #139 section 2.4): normalize_if (N-1…N-7), analyze_gate (G-1…G-7).

Stdlib only and pure: no clock, no environment, no I/O. Nothing here raises for caller input; every failure is
returned as a reason. The steps and their failure exits follow the normative tables in section 2.4 exactly.
"""

import hashlib
import json
import re
from typing import NamedTuple

ROLES = ("OWNER", "MEMBER", "COLLABORATOR", "CONTRIBUTOR")
CORE_ROLES = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# The template task gate's three clauses (C-25 pins these to the template file).
GATE_CLAUSES = {
    "G_PREFIX": "github.event_name == 'issues' && contains(fromJSON('",
    "G_SUFFIX": "'), github.event.issue.author_association)",
    "S_PREFIX": "github.event.schedule == '",
    "D_FIXED": "github.event_name == 'workflow_dispatch' && inputs.tickets != ''",
}

MASK = "\x01"  # marks a string-literal position in a masked copy of an expression; never an expression character
EXPR_WHITESPACE = " \t\r\n"
EXPR_CHARS = frozenset(EXPR_WHITESPACE) | frozenset(chr(code) for code in range(0x21, 0x7F))
CRON_CHARS = frozenset("0123456789*/,- ")
CRON_MAX = 100
SPACE_RUN = re.compile(r"[ \t\r\n]+")


class NormResult(NamedTuple):
    n1: str | None
    clauses: tuple
    reason: str | None


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fail(reason: str) -> NormResult:
    return NormResult(None, (), reason)


# ---- N-1 and N-2: scan literals, check the expression alphabet, rewrite double-quoted fromJSON -----------


def _literal_end(text: str, start: int):
    """Index just past the single-quoted literal that opens at `start`; None if it never closes. `''` is content."""
    pos = start + 1
    while pos < len(text):
        if text[pos] == "'":
            if text.startswith("''", pos):
                pos += 2
                continue
            return pos + 1
        pos += 1
    return None


def _json_literal_end(text: str, start: int):
    """Index just past the double-quoted JSON string that opens at `start`; a backslash skips one character."""
    pos = start + 1
    while pos < len(text):
        if text[pos] == "\\":
            pos += 2
            continue
        if text[pos] == '"':
            return pos + 1
        pos += 1
    return None


def _decode_fromjson(text: str, start: int):
    """N-2 at `start` (the opening quote of fromJSON("…")). Returns (X, index after the ')') or (None, reason)."""
    end = _json_literal_end(text, start)
    if end is None or end >= len(text) or text[end] != ")":
        return None, "quote_rewrite_unsafe"
    try:
        content = json.loads(text[start:end])
        if "'" in content:
            return None, "quote_rewrite_unsafe"
        json.loads(content)
    except (ValueError, RecursionError):
        return None, "quote_rewrite_unsafe"
    return content, end


def _scan(text: str):
    """N-1 and N-2. Returns (segments, None) or (None, reason). A segment is (is_literal, text)."""
    segments, expr, pos = [], [], 0
    while pos < len(text):
        if text[pos] == "'":
            end = _literal_end(text, pos)
            if end is None:
                return None, "unparseable_if"
            _flush(segments, expr)
            segments.append((True, text[pos:end]))
            pos = end
        elif text.startswith('fromJSON("', pos):
            content, end = _decode_fromjson(text, pos + len("fromJSON("))
            if content is None:
                return None, end
            expr.extend("fromJSON(")
            _flush(segments, expr)
            segments.append((True, "'" + content + "'"))
            pos = end
        else:
            if text[pos] not in EXPR_CHARS:
                return None, "non_ascii_in_expr"
            expr.append(text[pos])
            pos += 1
    _flush(segments, expr)
    return segments, None


def _flush(segments: list, expr: list) -> None:
    if expr:
        segments.append((False, "".join(expr)))
        expr.clear()


# ---- N-3 fold, N-4 balance, N-5 strip, N-6 split, N-7 result -----------------------------------------------


def _fold(segments: list):
    """N-3: fold runs of expression whitespace to one space, strip the ends. Returns (text, mask)."""
    text_parts, mask_parts = [], []
    for is_literal, piece in segments:
        if is_literal:
            text_parts.append(piece)
            mask_parts.append(MASK * len(piece))
        else:
            folded = SPACE_RUN.sub(" ", piece)
            text_parts.append(folded)
            mask_parts.append(folded)
    return _trim("".join(text_parts), "".join(mask_parts))


def _trim(text: str, mask: str):
    """Strip spaces at both ends. Literals never start or end with a space, so the cut is always in expression text."""
    stripped = text.lstrip(" ")
    cut = len(text) - len(stripped)
    text, mask = text[cut:], mask[cut:]
    kept = text.rstrip(" ")
    return kept, mask[: len(kept)]


def _balanced(mask: str) -> bool:
    depth = 0
    for char in mask:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            return False
    return depth == 0


def _close_of_open(mask: str) -> int:
    """Index of the parenthesis that closes the one at index 0, or -1."""
    depth = 0
    for index, char in enumerate(mask):
        depth += (char == "(") - (char == ")")
        if depth == 0:
            return index
    return -1


def _has_expr_token(text: str, mask: str, token: str) -> bool:
    """True when `token` occurs entirely in expression positions."""
    found = text.find(token)
    while found != -1:
        if mask[found: found + len(token)] == token:
            return True
        found = text.find(token, found + 1)
    return False


def _wrapped_in_parens(text: str, mask: str) -> bool:
    return len(mask) >= 2 and mask[0] == "(" and _close_of_open(mask) == len(mask) - 1


def _wrapped_in_shell(text: str, mask: str) -> bool:
    if len(text) < 5 or not (text.startswith("${{") and text.endswith("}}")):
        return False
    inner = mask[3:-2]
    return "${{" not in inner and "}}" not in inner


def _strip_wrappers(text: str, mask: str):
    """N-5: strip matching outer parentheses and one ${{ }} shell until nothing changes."""
    while True:
        if _wrapped_in_parens(text, mask):
            text, mask = _trim(text[1:-1], mask[1:-1])
        elif _wrapped_in_shell(text, mask):
            text, mask = _trim(text[3:-2], mask[3:-2])
        else:
            return text, mask


def _split_top_or(text: str, mask: str):
    """Pieces between `||` that sit at parenthesis depth 0 in expression positions (leftmost, non-overlapping)."""
    pieces, depth, start, pos = [], 0, 0, 0
    while pos < len(mask):
        char = mask[pos]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif depth == 0 and mask.startswith("||", pos):
            pieces.append((text[start:pos], mask[start:pos]))
            pos += 2
            start = pos
            continue
        pos += 1
    pieces.append((text[start:], mask[start:]))
    return pieces


def _split_clauses(text: str, mask: str):
    """N-6: the clauses of an OR expression, or None when a piece is empty. Each piece is split again."""
    work, clauses = [(text, mask)], []
    while work:
        piece, piece_mask = _strip_wrappers_only(*work.pop())
        if not piece:
            return None
        pieces = _split_top_or(piece, piece_mask)
        if len(pieces) == 1:
            clauses.append(piece)
        else:
            work.extend(pieces)
    return clauses


def _strip_wrappers_only(text: str, mask: str):
    text, mask = _trim(text, mask)
    while _wrapped_in_parens(text, mask):
        text, mask = _trim(text[1:-1], mask[1:-1])
    return text, mask


def normalize_if(text: str) -> NormResult:
    """§2.4.a: the normal form N1 of an `if` text, its clauses, or a failure reason. Never raises."""
    segments, reason = _scan(text)
    if segments is None:
        return _fail(reason)
    folded, mask = _fold(segments)
    if not _balanced(mask):
        return _fail("unparseable_if")
    folded, mask = _strip_wrappers(folded, mask)
    if not folded or _has_expr_token(folded, mask, "${{") or _has_expr_token(folded, mask, "}}"):
        return _fail("unparseable_if")
    clauses = _split_clauses(folded, mask)
    if clauses is None:
        return _fail("unparseable_if")
    ordered = tuple(sorted(set(clauses)))
    return NormResult(" || ".join(ordered), ordered, None)


# ---- G-4 clause shapes, G-6 roles, G-7 comparison ----------------------------------------------------------


def _cron_ok(cron: str) -> bool:
    return 1 <= len(cron) <= CRON_MAX and all(char in CRON_CHARS for char in cron)


def _clause_shape(clause: str):
    """(shape, value) for a clause of the template's three forms, or (None, None). Shapes: D, S (cron), G (middle)."""
    g_prefix, g_suffix = GATE_CLAUSES["G_PREFIX"], GATE_CLAUSES["G_SUFFIX"]
    s_prefix = GATE_CLAUSES["S_PREFIX"]
    if clause == GATE_CLAUSES["D_FIXED"]:
        return "D", None
    if clause.startswith(s_prefix) and clause.endswith("'") and _cron_ok(clause[len(s_prefix):-1]):
        return "S", clause[len(s_prefix):-1]
    if len(clause) > len(g_prefix) + len(g_suffix) and clause.startswith(g_prefix) and clause.endswith(g_suffix):
        return "G", clause[len(g_prefix): len(clause) - len(g_suffix)]
    return None, None


def _classify(clauses) -> tuple | None:
    """G-4 and G-5. Returns (G middle text, cron list) or None: a clause outside the three forms, or a count error."""
    middles, crons, counts = [], [], {"D": 0, "S": 0, "G": 0}
    for clause in clauses:
        shape, value = _clause_shape(clause)
        if shape is None:
            return None
        counts[shape] += 1
        if shape == "G":
            middles.append(value)
        elif shape == "S":
            crons.append(value)
    if counts["D"] < 1 or counts["S"] < 1 or counts["G"] != 1:
        return None
    return middles[0], crons


def _roles_of(middle: str):
    """G-6. Returns (sorted role list, None) or (None, reason). Decoded JSON decides; no pattern scan of the text."""
    if "'" in middle:
        return None, "not_exact"
    try:
        items = json.loads(middle)
    except (ValueError, RecursionError):
        return None, "roles_unparseable"
    if not isinstance(items, list):
        return None, "roles_unparseable"
    if not items or not all(isinstance(item, str) and item in ROLES for item in items):
        return None, "roles_invalid"
    return sorted(set(items)), None


def _result(state: str, **fields) -> dict:
    base = {"state": state, "reason": None, "roles": None, "if_sha256": None, "extra": None, "missing": None,
            "crons": []}
    base.update(fields)
    return base


def _nonstandard(reason: str, **fields) -> dict:
    return _result("nonstandard", reason=reason, **fields)


def analyze_gate(if_text, has_issues_trigger: bool, roles_allowed) -> dict:
    """§2.4.b (G-1…G-7). Returns {state, reason, roles, if_sha256, extra, missing, crons}; state is ok, missing,
    nonstandard or no_issues. G-8 and G-9 belong to the caller (drift.py and drift_rules.py)."""
    if not has_issues_trigger:
        return _result("no_issues")
    if if_text is None:
        return _result("missing")
    norm = normalize_if(if_text)
    digest = sha256_text(norm.n1 if norm.n1 is not None else if_text)
    if norm.n1 is None:
        return _nonstandard(norm.reason, if_sha256=digest)
    classified = _classify(norm.clauses)
    if classified is None:
        return _nonstandard("not_exact", if_sha256=digest)
    middle, crons = classified
    roles, reason = _roles_of(middle)
    if roles is None:
        return _nonstandard(reason, if_sha256=digest)
    return _compare_roles(set(roles), roles_allowed, digest, crons)


def _compare_roles(found: set, roles_allowed, digest: str, crons: list) -> dict:
    """G-7: the role set must sit inside the allowed set and contain the core roles."""
    allowed = frozenset(roles_allowed)
    roles = sorted(found)
    extra = sorted(found - allowed)
    if extra:
        return _nonstandard("roles_extra", if_sha256=digest, roles=roles, extra=extra, crons=crons)
    missing = sorted((CORE_ROLES & allowed) - found)
    if missing:
        return _nonstandard("roles_missing", if_sha256=digest, roles=roles, missing=missing, crons=crons)
    return _result("ok", if_sha256=digest, roles=roles, crons=crons)


def schedule_crons(text: str) -> list:
    """The <CRON> of every S-form clause in the normal form of `text` (§2.4 cron_if_mismatch). [] when N1 is None."""
    norm = normalize_if(text)
    if norm.n1 is None:
        return []
    found = []
    for clause in norm.clauses:
        shape, value = _clause_shape(clause)
        if shape == "S":
            found.append(value)
    return found
