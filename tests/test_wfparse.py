"""#139 PR-1 contracts for mcqreport.wfparse: C-1 (matches PyYAML on the subset), C-2 (every unsupported
item gives its code, never a partial result), C-3 (seeded fuzz: only a dict or ParseError, never a traceback).

PyYAML is a dev dependency and is used only here, as the oracle. The oracle drops every implicit resolver
except null, so `on`, `yes`, `3.10` and `1` stay strings, as they do in wfparse.
"""

import random
import time
from pathlib import Path

import pytest
import yaml

from mcqreport.wfparse import ParseError, parse_workflow

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "callers" / "wfparse"
NULL_TAG = "tag:yaml.org,2002:null"


class _Oracle(yaml.SafeLoader):
    pass


_Oracle.yaml_implicit_resolvers = {
    first: [(tag, regex) for tag, regex in rules if tag == NULL_TAG]
    for first, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def oracle(text):
    return yaml.load(text, Loader=_Oracle)


def fixture_texts():
    return {path.name: path.read_text(encoding="utf-8") for path in sorted(FIXTURES.glob("*.yml"))}


SNIPPETS = {
    "folded_strip": "a: >-\n  x\n  y\n",
    "folded_keep_blank": "a: >+\n  x\n\n  y\n\n",
    "literal_keep": "a: |+\n  x\n\n",
    "literal_clip_blank_middle": "a: |\n  x\n\n  y\n",
    "explicit_indent": "a: |2\n    lead\n  tail\n",
    "explicit_indent_seq": "a:\n  - |1\n     x\n",
    "spaced_fold": "a: >\n  x\n   spaced\n  y\n",
    "double_escapes": 'a: "t\\tn\\nq\\"b\\\\u\\u0041"\n',
    "single_escape": "a: 'it''s'\n",
    "quoted_key_on": '"on":\n  push: {}\n',
    "plain_on_key": "on:\n  issues:\n    types: [opened]\n",
    "on_scalar": "on: issues\n",
    "on_flow": "on: [push, issues]\n",
    "seq_same_indent": "steps:\n- name: a\n  run: b\n- name: c\n",
    "seq_four_space": "steps:\n    -   name: a\n        run: b\n",
    "crlf": "a: 1\r\nb:\r\n  - x\r\n",
    "comment_lines": "# head\na: 1  # tail\n# between\nb: 'x # y'\n",
    "nulls": "a:\nb: ~\nc: null\nd: Null\ne: NULL\n",
    "numbers_and_bools_stay_str": "a: 3.10\nb: 1\nc: yes\nd: true\n",
    "dollar_expr_not_null": "if: ${{ !cancelled() }}\n",
    "plain_symbols": "a: a && b\nb: 17 3 * * 1\nc: build & test\nd: x != 'a*b'\n",
    "expr_hash_truncates": "if: ${{ a # b }}\n",
    "quoted_hash_kept": "name: 'x # y'\n",
    "url_value": "uses: https://example.invalid/a:b\n",
    "flow_map_empty_value": "m: {x: 1, z: }\n",
    "flow_seq_quoted_comma": "s: [a, \"b, c\", 'd']\n",
    "nested_map_under_seq": "a:\n  - k: v\n    j: w\n  - k: z\n",
    "unbroken_end_clip": "a: |\n  x",
    "unbroken_end_keep": "a: |+\n  x",
    "unbroken_end_fold": "a: >\n  x\n  y",
    "unbroken_end_blank_tail": "a: |+\n  x\n ",
    "unbroken_end_blank_tail_after_fold": "a: >\n  x\n   spaced\n  y\n  ",
    "block_then_blank_tail_deeper": "a: |\n  x\n    \n",
    "colon_without_space_in_key": "x:y: z\nhttp://a: b\n",
}


@pytest.mark.parametrize("name", sorted(fixture_texts()))
def test_c1_fixture_matches_oracle(name):
    text = fixture_texts()[name]
    assert parse_workflow(text) == oracle(text)


@pytest.mark.parametrize("name", sorted(fixture_texts()))
def test_c1_fixture_matches_oracle_with_crlf_and_bom(name):
    text = fixture_texts()[name]
    variant = "\ufeff" + text.replace("\n", "\r\n")
    assert parse_workflow(variant.encode("utf-8")) == oracle(variant)


@pytest.mark.parametrize("name", sorted(SNIPPETS))
def test_c1_snippet_matches_oracle(name):
    text = SNIPPETS[name]
    assert parse_workflow(text) == oracle(text)


def test_c1_repo_workflows_match_oracle():
    paths = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    assert paths, "the repo's own workflow files are the real-world oracle corpus"
    for path in paths:
        text = path.read_text(encoding="utf-8")
        assert parse_workflow(text) == oracle(text), path.name


def test_c1_mid_scalar_symbols_are_plain_strings():
    got = parse_workflow(SNIPPETS["plain_symbols"] + SNIPPETS["dollar_expr_not_null"])
    assert got == {"a": "a && b", "b": "17 3 * * 1", "c": "build & test", "d": "x != 'a*b'",
                   "if": "${{ !cancelled() }}"}


def test_c1_hash_inside_expression_truncates_like_pyyaml():
    assert parse_workflow(SNIPPETS["expr_hash_truncates"]) == {"if": "${{ a"}


def test_c1_plain_on_key_is_a_string():
    assert list(parse_workflow(SNIPPETS["plain_on_key"])) == ["on"]


def test_c1_returns_only_node_types():
    def check(node):
        if isinstance(node, dict):
            assert all(isinstance(k, str) for k in node)
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)
        else:
            assert node is None or isinstance(node, str), type(node)

    for text in list(fixture_texts().values()) + list(SNIPPETS.values()):
        try:
            check(parse_workflow(text))
        except ParseError:
            pass


def _nested_mappings(levels):
    lines = ["  " * depth + f"k{depth}:" for depth in range(levels)]
    lines.append("  " * levels + "leaf: x")
    return "\n".join(lines) + "\n"


C2_CASES = [
    ("", "empty_file"),
    ("# only a comment\n\n   \n", "empty_file"),
    ("- a\n", "not_a_mapping"),
    ("just text\n", "not_a_mapping"),
    ("[a, b]\n", "not_a_mapping"),
    (b"a: \xff\n", "bad_utf8"),
    ("a:\n\tb: 1\n", "tab_indent"),
    ("a: 1\na: 2\n", "duplicate_key"),
    ("jobs:\n  t: 1\n  t: 2\n", "duplicate_key"),
    ("a: &x 1\n", "unsupported_syntax"),
    ("a: *x\n", "unsupported_syntax"),
    ("a: !!str 1\n", "unsupported_syntax"),
    ("a:\n  <<: {k: 1}\n", "unsupported_syntax"),
    ("? k\n: v\n", "unsupported_syntax"),
    ("a:\n  - - x\n", "unsupported_syntax"),
    ("a:\n  - &x y\n", "unsupported_syntax"),
    ("a: [x,\n  y]\n", "unsupported_syntax"),
    ("a: {x: 1,\n  y: 2}\n", "unsupported_syntax"),
    ("---\na: 1\n---\nb: 2\n", "unsupported_syntax"),
    ("a: 1\n...\n", "unsupported_syntax"),
    ("%YAML 1.2\na: 1\n", "unsupported_syntax"),
    ("if: !cancelled()\n", "unsupported_syntax"),
    ("a: 'x\n", "bad_scalar"),
    ('a: "x\\q"\n', "bad_scalar"),
    ('a: "x\n', "bad_scalar"),
    ("a: 'x' y\n", "bad_scalar"),
    ("a: |x\n  y\n", "bad_scalar"),
    ("a: \x00\n", "bad_scalar"),
    ("a: \x85\n", "bad_scalar"),
    ("a:\n    b: 1\n  c: 2\n", "bad_indent"),
    ("a:\n  - x\n  b: 1\n", "bad_indent"),
    ("a:\n  b: 1\n  - x\n", "bad_indent"),
    ("a:\n  b:\n c: 1\n", "bad_indent"),
    ("a: x\n  y: 1\n", "unsupported_syntax"),
    ("a: x\ty\n", "unsupported_syntax"),
    ("a: |\n  x\ty\n  \n", "unsupported_syntax"),
    ("a: |\n  \tx\n", "tab_indent"),
    ("a: |\n   \n  x\n", "bad_indent"),
    ("k: [opened?]\n", "unsupported_syntax"),
    ("k: [:x]\n", "unsupported_syntax"),
    ("k: {a: :x}\n", "unsupported_syntax"),
    ("k: [a, - 3]\n", "unsupported_syntax"),
    ("k:\n  a:b\n", "unsupported_syntax"),
    ("a:b\n", "not_a_mapping"),
    ("a: b: c\n", "unsupported_syntax"),
    ("a: c:\n", "unsupported_syntax"),
]


@pytest.mark.parametrize(("text", "code"), C2_CASES)
def test_c2_unsupported_gives_its_code(text, code):
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    with pytest.raises(ParseError) as info:
        parse_workflow(data)
    assert info.value.code == code


def test_c2_error_reports_a_line_number():
    with pytest.raises(ParseError) as info:
        parse_workflow("a: 1\nb:\n\tc: 2\n")
    assert info.value.code == "tab_indent"
    assert info.value.line == 3


def test_c2_error_message_never_echoes_input():
    with pytest.raises(ParseError) as info:
        parse_workflow("secret-token-value: &x 1\n")
    assert "secret" not in str(info.value)
    assert "secret" not in info.value.code


def test_c2_depth_limit_boundary():
    assert parse_workflow(_nested_mappings(19))  # leaf container at depth 20
    with pytest.raises(ParseError) as info:
        parse_workflow(_nested_mappings(20))  # leaf container at depth 21
    assert info.value.code == "too_deep"


def test_c2_line_limit_boundary():
    def lines(count):
        return "".join(f"k{i}: 1\n" for i in range(count))

    assert len(parse_workflow(lines(5000))) == 5000
    with pytest.raises(ParseError) as info:
        parse_workflow(lines(5001))
    assert info.value.code == "too_many_lines"


def test_c2_size_limit_boundary():
    head = b"k: "
    assert parse_workflow(head + b"x" * (256 * 1024 - len(head)))["k"]  # exactly 256 KiB
    with pytest.raises(ParseError) as info:
        parse_workflow(head + b"x" * (256 * 1024 - len(head) + 1))
    assert info.value.code == "too_large"


def test_c2_accepts_str_and_bytes_alike():
    text = SNIPPETS["seq_same_indent"]
    assert parse_workflow(text) == parse_workflow(text.encode("utf-8"))


def _mutate(rng, text):
    kind = rng.randrange(5)
    if kind == 0:
        return text[: rng.randrange(len(text) + 1)]
    if kind == 1:
        pos = rng.randrange(len(text) + 1)
        return text[:pos] + rng.choice("'\"[]{}:#-&*!|>\t\r\n ~?%@`,\\") + text[pos + 1:]
    if kind == 2:
        lines = text.split("\n")
        rng.shuffle(lines)
        return "\n".join(lines)
    if kind == 3:
        lines = text.split("\n")
        return "\n".join(" " * rng.randrange(3) + line if rng.random() < 0.5 else line for line in lines)
    return text.encode("utf-8")[: rng.randrange(len(text) + 1)].decode("utf-8", "ignore") + "\xff"


def _fuzz_inputs(rng, texts):
    for text in texts:
        for _ in range(120):
            yield _mutate(rng, text).encode("utf-8", "surrogatepass")
        for _ in range(20):
            yield rng.randbytes(rng.randrange(1, 200))


def _mutate_text(rng, text):
    pool = "'\"[]{}:#-&*!|>\t ~?%@`,\\\n  a1x"
    for _ in range(rng.randrange(1, 4)):
        pos = rng.randrange(len(text) + 1)
        kind = rng.randrange(3)
        if kind == 0:
            text = text[:pos] + rng.choice(pool) + text[pos:]
        elif kind == 1:
            text = text[:pos] + text[pos + 1:]
        else:
            lines = text.split("\n")
            i = rng.randrange(len(lines))
            lines[i] = " " * rng.randrange(0, 5) + lines[i].lstrip(" ")
            text = "\n".join(lines)
    return text


def test_c1_accepted_mutants_equal_oracle():
    """Seeded differential check: whenever wfparse accepts a mutated text, PyYAML must accept it and agree."""
    rng = random.Random(139)
    texts = list(fixture_texts().values()) + list(SNIPPETS.values())
    accepted = 0
    for _ in range(1500):
        text = _mutate_text(rng, rng.choice(texts))
        try:
            got = parse_workflow(text)
        except ParseError:
            continue
        accepted += 1
        try:
            want = oracle(text)
        except yaml.YAMLError:
            pytest.fail(f"accepted but PyYAML rejects: {text!r}")
        assert got == want, repr(text)
    assert accepted > 100


def test_c3_fuzz_only_dict_or_parse_error():
    rng = random.Random(139)
    texts = list(fixture_texts().values()) + list(SNIPPETS.values())
    for data in _fuzz_inputs(rng, texts):
        started = time.monotonic()
        try:
            result = parse_workflow(data)
        except ParseError as err:
            assert isinstance(err.code, str)
        else:
            assert isinstance(result, dict)
        assert time.monotonic() - started < 1.0


def test_c3_fuzz_every_truncation_of_a_fixture():
    text = fixture_texts()["caller_basic.yml"]
    for end in range(len(text) + 1):
        try:
            assert isinstance(parse_workflow(text[:end].encode("utf-8")), dict)
        except ParseError:
            pass



# #151: gaps the mutation matrix found (each case was red-checked against a mutated copy of wfparse.py).
C2_CASES_151 = [
    ("- a: b\n", "not_a_mapping"),  # root sequence item that looks like a pair
    ("--- x\na: 1\n", "unsupported_syntax"),  # the first `---` must stand alone on its line
    ("... : 1\n", "unsupported_syntax"),  # a document end marker followed by a space
    ("a: -\n", "unsupported_syntax"),  # block indicator as a bare plain value
    ("a: ?\n", "unsupported_syntax"),
    ("a: x\n y: 1\n", "unsupported_syntax"),  # scalar continuation one column deeper
    ("a:\n  - k: v\n   - y\n", "bad_indent"),  # sequence item deeper than its siblings
    ("a:\n  - - k: v\n", "unsupported_syntax"),  # nested dash in a block item
    ("steps:\n  - {a: b}\n", "unsupported_syntax"),  # 序列項內單行流式映射不支援（PM 裁定 ①）
    ("steps:\n- {a: b}\n", "unsupported_syntax"),
    ("a: |22\n  x\n", "bad_scalar"),  # two indentation digits
    ("k: {a: 1, a: 2}\n", "duplicate_key"),
    ("k: [a #x]\n", "unsupported_syntax"),  # comment inside a flow collection
    ("a: 'x' y\n", "bad_scalar"),
]


@pytest.mark.parametrize(("text", "code"), C2_CASES_151)
def test_c2_gap_cases_give_their_code(text, code):
    with pytest.raises(ParseError) as info:
        parse_workflow(text.encode("utf-8"))
    assert info.value.code == code


def test_c2_error_without_own_line_reports_parser_line():
    with pytest.raises(ParseError) as info:
        parse_workflow("a: 1\nb: 'x' y\n")
    assert info.value.code == "bad_scalar"
    assert info.value.line == 2


def test_c2_sequence_depth_boundary():
    def chain(levels):
        # `levels` nested mappings, then a sequence of scalars as the value of the last key.
        head = "".join("  " * d + f"k{d}:\n" for d in range(levels))
        return head + "  " * levels + "- x\n"

    assert parse_workflow(chain(19))  # sequence at depth 20
    with pytest.raises(ParseError) as info:
        parse_workflow(chain(20))  # sequence at depth 21
    assert info.value.code == "too_deep"


def test_c2_flow_depth_boundary():
    def chain(levels):
        # `levels` nested mappings; the last key holds a one-line flow sequence.
        head = "".join("  " * d + f"k{d}:\n" for d in range(levels - 1))
        return head + "  " * (levels - 1) + f"k{levels - 1}: [x]\n"

    assert parse_workflow(chain(19))  # flow collection at depth 20
    with pytest.raises(ParseError) as info:
        parse_workflow(chain(20))  # flow collection at depth 21
    assert info.value.code == "too_deep"


def test_c2_size_limit_boundary_str_input():
    head = "k: "
    assert parse_workflow(head + "x" * (256 * 1024 - len(head)))["k"]  # exactly 256 KiB, as str
    with pytest.raises(ParseError) as info:
        parse_workflow(head + "x" * (256 * 1024 - len(head) + 1))
    assert info.value.code == "too_large"


def test_c2_single_line_flow_scan_is_linear():
    """Structural check (no wall clock): the flow splitter must touch O(n) characters, not O(n^2).

    The counting str records how many characters every slice returns; a splitter that re-slices the
    current element at each ':' or quote grows by the square of the input, so 10x input gives 100x work.
    """
    from mcqreport import wfparse

    class Counting(str):
        touched = 0

        def __getitem__(self, key):
            out = str.__getitem__(self, key)
            Counting.touched += len(out)
            return out

    def touched(n):
        Counting.touched = 0
        wfparse._flow_split(Counting("{" + "a:" * n + "}"), "}")
        return Counting.touched

    small, large = touched(5_000), touched(50_000)
    assert large <= 15 * small, (small, large)


# #184: quoted elements in one-line flow collections (the quote branch of the linear splitter).
# Expected values come from the oracle; the reject cases use the oracle for accept/reject and our code for the code.
QUOTED_FLOW_CASES = [
    'a: ["x" , "y"]\n',
    'a: ["x" ,"y"]\n',
    'a: [ "x" ]\n',
    'a: ["a,b", c]\n',
    'a: ["a]b", c]\n',
    'a: ["a:b", c]\n',
    'a: ["a: b", c]\n',
    'a: ["x:y"]\n',
    'a: [x"y, z]\n',  # a quote inside a plain scalar is plain text
    'a: [x"y", z]\n',
    'a: [a, b"c"]\n',
    'a: [a, "b" ,c]\n',
    'a: [a, "b, c" ]\n',
    'a: ["a", "b, c", \'d\']\n',
    'a: ["x\\"y", z]\n',
    "a: ['x''y', z]\n",
    'a: {"k": v}\n',  # a quoted key followed by ':'
    'a: {"k" : v}\n',
    "a: {'k': v}\n",
    'a: {"k,x": v}\n',
    'a: {"k": "v: w"}\n',
    'a: {"k": }\n',
    # #187: a quoted flow-map value may contain commas (the quote branch also starts right after a key's colon).
    'a: {"k": "v,w"}\n',
    "a: {'k': 'v,w'}\n",
    'a: {k: "v,w"}\n',
    "a: {k: 'v,w'}\n",
    'a: {"k,x": "v,y"}\n',
    'a: {"k": "v,w", "j": "x,y"}\n',
    'a: {"k": "v,w" , "j": x}\n',
    'a: {"k": "v: w,x"}\n',
    'a: {"k": "a,b", "j": "c:d,e"}\n',
    'a: {"k": "v\\",w"}\n',
    "a: {'k': 'it''s, ok'}\n",
    'a: ["v,w", "x:y,z"]\n',
    'a: {k: "v,w"}  # c\n',
    # #187 review: only a key/value separator (': ') opens a quoted value; a bare ':' stays in the plain
    # scalar, so the comma after it is still a separator and the trailing quote is plain text.
    'a: [x:"y,z"]\n',
    'a: [a:"]\n',
]


@pytest.mark.parametrize("text", QUOTED_FLOW_CASES)
def test_c1_quoted_flow_element_matches_oracle(text):
    assert parse_workflow(text) == oracle(text)


QUOTED_FLOW_REJECTS = [
    ('a: ["x"y]\n', "unsupported_syntax"),  # text right after a closing quote
    ('a: ["a" "b"]\n', "unsupported_syntax"),  # two quoted scalars without a comma
    ('a: [a, "b"c]\n', "unsupported_syntax"),
    ('a: ["x"]]\n', "unsupported_syntax"),
    ('a: ["x, y]\n', "bad_scalar"),  # the quote never closes
    # #187: an unclosed quoted flow value is still refused, and so is a comma-free run of two values.
    ('a: {"k": "v,w}\n', "bad_scalar"),
    ("a: {'k': 'v,w}\n", "bad_scalar"),
    ('a: {"k": "v,w" "j": x}\n', "unsupported_syntax"),
    # #187 review: 'a:","' is a plain scalar ending at the comma, leaving an unpaired quote, as PyYAML reads it.
    ('a: [a:","]\n', "bad_scalar"),
    # #207: a quote that follows a closed quoted scalar is plain text, not the start of another quoted scalar.
    # So `"""` is the quoted scalar `""` plus text, refused as text after a closing quote (unsupported_syntax),
    # not as an unterminated quote (bad_scalar).
    ('a: ["""]\n', "unsupported_syntax"),
    ('a: {"k": """}\n', "unsupported_syntax"),
]


@pytest.mark.parametrize(("text", "code"), QUOTED_FLOW_REJECTS)
def test_c2_quoted_flow_reject_gives_its_code(text, code):
    with pytest.raises(yaml.YAMLError):
        oracle(text)  # the oracle refuses it too
    with pytest.raises(ParseError) as info:
        parse_workflow(text)
    assert info.value.code == code


def test_c1_quoted_flow_value_with_comma_matches_oracle():
    """#187: the shape #184 found; the comma inside the quoted value is not a separator."""
    text = 'a: {"k": "v,w"}\n'
    assert parse_workflow(text) == oracle(text)


def test_c2_quoted_flow_scan_is_linear(monkeypatch):
    """Structural check (no wall clock), two parts.

    1) Every quoted element costs exactly one `_quoted` call: 50k quoted elements, 50k calls.
    2) A single long element with quote characters inside it (plain text, so no `_quoted` call) is scanned
       in O(n): a splitter that re-slices the current element at each quote grows by the square of the input.
    """
    from mcqreport import wfparse

    calls = []
    real_quoted = wfparse._quoted

    def counting_quoted(text, start):
        calls.append(start)
        return real_quoted(text, start)

    monkeypatch.setattr(wfparse, "_quoted", counting_quoted)
    n = 50_000
    parts, end = wfparse._flow_split("[" + ",".join(['"a"'] * n) + "]", "]")
    assert len(parts) == n and len(calls) == n

    class Counting(str):
        touched = 0

        def __getitem__(self, key):
            out = str.__getitem__(self, key)
            Counting.touched += len(out)
            return out

    def touched(count):
        Counting.touched = 0
        wfparse._flow_split(Counting("[" + 'a"' * count + "]"), "]")
        return Counting.touched

    small, large = touched(5_000), touched(50_000)
    assert large <= 15 * small, (small, large)
