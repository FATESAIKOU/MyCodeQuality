"""#139 PR-2b: gate normalisation and analysis (design section 2.4, contract C-10), with adversarial variants and fuzz.

Every expected value is written out here; the design's variant table (rows 1-31) is the source of ROW_CASES.
The template's own `if` is the reference: T(roles, cron) builds the three-clause OR with those slots filled in.
Unicode and control characters are written as escapes so the file itself stays plain ASCII.
"""

import random

import pytest

from mcqreport.drift_gate import (
    GATE_CLAUSES, ROLES, analyze_gate, normalize_if, schedule_crons, sha256_text,
)

ROLE_JSON = '["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR"]'
R4 = frozenset(ROLES)
CRON = "41 2 * * *"
NBSP = "\u00a0"
IDEOGRAPHIC_SPACE = "\u3000"
ZERO_WIDTH_SPACE = "\u200b"
FULLWIDTH_LPAREN = "\uff08"
FULLWIDTH_RPAREN = "\uff09"


def G(roles=ROLE_JSON):
    return f"(github.event_name == 'issues' && contains(fromJSON('{roles}'), github.event.issue.author_association))"


def G_DQ(inner):
    """The issues clause with a double-quoted fromJSON argument (the argument is passed in already quoted)."""
    return f"(github.event_name == 'issues' && contains(fromJSON({inner}), github.event.issue.author_association))"


def S(cron=CRON):
    return f"github.event.schedule == '{cron}'"


def D():
    return "(github.event_name == 'workflow_dispatch' && inputs.tickets != '')"


def T(roles=ROLE_JSON, cron=CRON):
    return f"{G(roles)} || {S(cron)} || {D()}"


def gate(text, has_issues=True, allowed=R4):
    return analyze_gate(text, has_issues, frozenset(allowed))


# ---- C-10(a): the design's variant table, each row one expected result ---------------------------------

ROW_CASES = [
    # (row, if text, policy roles, expected state, expected reason)
    (1, T(), R4, "ok", None),
    (2, f"({T()})", R4, "ok", None),
    (2, "${{ " + T() + " }}", R4, "ok", None),
    (2, "${{ (" + T() + ") }}", R4, "ok", None),
    (2, "((" + T() + "))", R4, "ok", None),
    (3, f"{D()} || {S()} || {G()}", R4, "ok", None),
    (3, f"{G()} || {D()} || {S()}", R4, "ok", None),
    (3, f"({G()}) || ({S()}) || ({D()})", R4, "ok", None),
    (3, f"{G()} || {S()} || github.event_name == 'workflow_dispatch' && inputs.tickets != ''", R4, "ok", None),
    (4, T(cron="17 3 * * 1"), R4, "ok", None),
    (4, f"{T()} || {S('17 3 * * 1')}", R4, "ok", None),
    (5, T(roles='["CONTRIBUTOR","OWNER","OWNER","MEMBER","COLLABORATOR"]'), R4, "ok", None),
    (5, T(roles='["\\u004fWNER","MEMBER","COLLABORATOR","CONTRIBUTOR"]'), R4, "ok", None),
    (6, G_DQ('"[\\"CONTRIBUTOR\\",\\"OWNER\\",\\"MEMBER\\",\\"COLLABORATOR\\",\\"OWNER\\"]"') + f" || {S()} || {D()}",
     R4, "ok", None),
    (7, T(roles='["OWNER","MEMBER","COLLABORATOR"]'), R4, "ok", None),
    (8, T(roles='["MEMBER","COLLABORATOR","CONTRIBUTOR"]'), R4, "nonstandard", "roles_missing"),
    (9, T(), frozenset({"OWNER", "MEMBER"}), "nonstandard", "roles_extra"),
    (10, T(roles='["OWNER","MEMBER","COLLABORATOR","NONE"]'), R4, "nonstandard", "roles_invalid"),
    (10, T(roles='["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR","NONE"]'), R4, "nonstandard", "roles_invalid"),
    (11, T(roles='["OWNER","MEMBER","COLLABORATOR","none"]'), R4, "nonstandard", "roles_invalid"),
    (11, T(roles='["OWNER","MEMBER","COLLABORATOR"," none"]'), R4, "nonstandard", "roles_invalid"),
    (11, T(roles='["OWNER","MEMBER","COLLABORATOR","NONE1"]'), R4, "nonstandard", "roles_invalid"),
    (11, T(roles='["OWNER","MEMBER","COLLABORATOR","FIRST_TIME_CONTRIBUTOR"]'), R4, "nonstandard", "roles_invalid"),
    (11, T(roles='["OWNER","MEMBER","COLLABORATOR",""]'), R4, "nonstandard", "roles_invalid"),
    (11, T(roles='["OWNER","MEMBER","COLLABORATOR",1]'), R4, "nonstandard", "roles_invalid"),
    (11, T(roles='["OWNER","MEMBER","COLLABORATOR",null]'), R4, "nonstandard", "roles_invalid"),
    (11, T(roles='["OWNER","MEMBER","COLLABORATOR",["NONE"]]'), R4, "nonstandard", "roles_invalid"),
    (11, T(roles="[]"), R4, "nonstandard", "roles_invalid"),
    (12, T(roles="[CONTRIBUTOR]"), R4, "nonstandard", "roles_unparseable"),
    (12, T(roles='{"a":1}'), R4, "nonstandard", "roles_unparseable"),
    (13, f"{G()} && contains(fromJSON('[\"NONE\"]'), github.event.issue.author_association) || {S()} || {D()}",
     R4, "nonstandard", "not_exact"),
    (13, f"{G()} || {G('[\"NONE\"]')} || {S()} || {D()}", R4, "nonstandard", "not_exact"),
    # Without the outer parentheses the clause starts with G_PREFIX, so the G-6 literal check is what refuses it.
    (13, G()[1:-1] + " && contains(fromJSON('[\"NONE\"]'), github.event.issue.author_association) || "
         f"{S()} || {D()}", R4, "nonstandard", "not_exact"),
    (14, f"{G()} || {S()}", R4, "nonstandard", "not_exact"),
    (14, f"{G()} || {D()}", R4, "nonstandard", "not_exact"),
    (14, G(), R4, "nonstandard", "not_exact"),
    (14, f"{G()} || {S()} || {D().replace('!=', '==')}", R4, "nonstandard", "not_exact"),
    (14, f"{G()} || {S()} || (github.event_name == 'workflow_dispatch')", R4, "nonstandard", "not_exact"),
    (15, f"{T()} || github.event_name == 'push'", R4, "nonstandard", "not_exact"),
    (16, f"{T()} || github.event.actor != ''", R4, "nonstandard", "not_exact"),
    (17, f"{T()} && github.event.issue.title != ''", R4, "nonstandard", "not_exact"),
    (18, f"always() && {T()}", R4, "nonstandard", "not_exact"),
    (18, f"!({T()})", R4, "nonstandard", "not_exact"),
    (18, f"{G()} && {S()} && {D()}", R4, "nonstandard", "not_exact"),
    (18, G().replace("== 'issues'", "!= 'issues'") + f" || {S()} || {D()}", R4, "nonstandard", "not_exact"),
    (19, "github.event_name == 'issues' && (github.event.issue.author_association == 'OWNER' || "
         f"github.event.issue.author_association == 'NONE') || {S()} || {D()}", R4, "nonstandard", "not_exact"),
    (20, "github.event_name == 'issues' && (github.event.issue.author_association != 'OWNER' || "
         f"github.event.issue.title == 'x') || {S()} || {D()}", R4, "nonstandard", "not_exact"),
    (21, "github.event_name == 'issues' && github.event.issue.author_association != 'OWNER'",
     R4, "nonstandard", "not_exact"),
    (21, "github.event.issue.author_association == 'NONE'", R4, "nonstandard", "not_exact"),
    (22, f"({G()} || github.event_name == 'push') || {S()} || {D()}", R4, "nonstandard", "not_exact"),
    (22, f"({G()} || true) || {S()} || {D()}", R4, "nonstandard", "not_exact"),
    (23, f"{G()} || 'a||b' == 'a||b' || {S()} || {D()}", R4, "nonstandard", "not_exact"),
    (24, f"contains(github.event.issue.author_association, fromJSON('{ROLE_JSON}')) || {S()} || {D()}",
     R4, "nonstandard", "not_exact"),
    (24, T().replace("'issues'", "'iss''ues'"), R4, "nonstandard", "not_exact"),
    (24, T().replace("'issues'", '"issues"'), R4, "nonstandard", "not_exact"),
    (25, T(cron="41 2 * * a"), R4, "nonstandard", "not_exact"),
    (25, T(cron="1" * 101), R4, "nonstandard", "not_exact"),
    (26, T().replace(" && ", NBSP + "&&" + NBSP), R4, "nonstandard", "non_ascii_in_expr"),
    (26, T().replace(" && ", IDEOGRAPHIC_SPACE + "&&" + IDEOGRAPHIC_SPACE), R4, "nonstandard", "non_ascii_in_expr"),
    (26, T().replace(" && ", ZERO_WIDTH_SPACE + "&&" + ZERO_WIDTH_SPACE), R4, "nonstandard", "non_ascii_in_expr"),
    (26, T().replace(" && ", "\x0b&&\x0b"), R4, "nonstandard", "non_ascii_in_expr"),
    (26, T().replace(" && ", "\x00&&\x00"), R4, "nonstandard", "non_ascii_in_expr"),
    (26, FULLWIDTH_LPAREN + T() + FULLWIDTH_RPAREN, R4, "nonstandard", "non_ascii_in_expr"),
    (27, T().replace("'issues'", "'iss" + NBSP + "ues'"), R4, "nonstandard", "not_exact"),
    (28, G_DQ('"[\\"O\'X\\"]"') + f" || {S()} || {D()}", R4, "nonstandard", "quote_rewrite_unsafe"),
    (28, G_DQ('"[OWNER]"') + f" || {S()} || {D()}", R4, "nonstandard", "quote_rewrite_unsafe"),
    (28, G_DQ('"[\\"OWNER\\"]') + f" || {S()} || {D()}", R4, "nonstandard", "quote_rewrite_unsafe"),
    (28, G_DQ('"[\\"OWNER\\"]" )') + f" || {S()} || {D()}", R4, "nonstandard", "quote_rewrite_unsafe"),
    (29, "${{ " + T(), R4, "nonstandard", "unparseable_if"),
    (29, T() + " }}", R4, "nonstandard", "unparseable_if"),
    (29, f"({T()}", R4, "nonstandard", "unparseable_if"),
    (29, f"{T()})", R4, "nonstandard", "unparseable_if"),
    (29, T().replace("'workflow_dispatch'", "'workflow_dispatch"), R4, "nonstandard", "unparseable_if"),
    (29, "${{ " + G() + " }} || ${{ " + S() + " }} || ${{ " + D() + " }}", R4, "nonstandard", "unparseable_if"),
    (30, "", R4, "nonstandard", "unparseable_if"),
    (30, "${{ }}", R4, "nonstandard", "unparseable_if"),
    (30, T() + " ||", R4, "nonstandard", "unparseable_if"),
    (30, f"{G()} || || {S()} || {D()}", R4, "nonstandard", "unparseable_if"),
]


@pytest.mark.parametrize(("row", "text", "allowed", "state", "reason"), ROW_CASES,
                         ids=[f"row{c[0]}-{i}" for i, c in enumerate(ROW_CASES)])
def test_c10_variant_table_gives_one_result(row, text, allowed, state, reason):
    result = gate(text, allowed=allowed)
    assert result["state"] == state
    assert result["reason"] == reason


def test_c10_row_31_no_issues_and_missing():
    assert gate(T(), has_issues=False)["state"] == "no_issues"
    assert gate(None, has_issues=False)["state"] == "no_issues"
    assert gate(None, has_issues=True)["state"] == "missing"


def test_c10_ok_roles_are_the_sorted_set_and_subset_is_ok():
    result = gate(T(roles='["CONTRIBUTOR","OWNER","OWNER","MEMBER","COLLABORATOR"]'))
    assert result["roles"] == sorted(ROLES)
    subset = gate(T(roles='["OWNER","MEMBER","COLLABORATOR"]'))
    assert subset["state"] == "ok" and subset["roles"] == ["COLLABORATOR", "MEMBER", "OWNER"]


def test_c10_roles_extra_and_missing_carry_their_lists():
    extra = gate(T(), allowed={"OWNER", "MEMBER"})
    assert extra["extra"] == ["COLLABORATOR", "CONTRIBUTOR"] and extra["roles"] == sorted(ROLES)
    missing = gate(T(roles='["MEMBER","COLLABORATOR","CONTRIBUTOR"]'))
    assert missing["missing"] == ["OWNER"] and missing["extra"] is None


def test_c10_crons_are_collected_from_every_schedule_clause():
    assert gate(f"{T()} || {S('17 3 * * 1')}")["crons"] == ["17 3 * * 1", "41 2 * * *"]


def test_c10_if_sha256_is_the_normal_form_digest_or_the_raw_text_when_unnormalisable():
    assert gate(T())["if_sha256"] == sha256_text(normalize_if(T()).n1)
    assert gate("${{ " + T())["if_sha256"] == sha256_text("${{ " + T())


# ---- C-10(b): each step of section 2.4 has its own inputs ---------------------------------------------


@pytest.mark.parametrize("char", [NBSP, IDEOGRAPHIC_SPACE, ZERO_WIDTH_SPACE, "\x0b", "\x0c", "\x00", "\x7f"])
def test_c10_n1_rejects_each_non_ascii_or_control_character_in_expression_position(char):
    assert normalize_if(f"a{char}== 'b'").reason == "non_ascii_in_expr"


def test_c10_n1_accepts_ascii_whitespace_in_expression_position():
    assert normalize_if("a\t==\r\n'b'").n1 == "a == 'b'"


@pytest.mark.parametrize(("text", "reason"), [
    ('fromJSON("[\\"O\'X\\"]")', "quote_rewrite_unsafe"),
    ('fromJSON("[OWNER]")', "quote_rewrite_unsafe"),
    ('fromJSON("[\\"OWNER\\"]', "quote_rewrite_unsafe"),
    ('fromJSON("[\\"OWNER\\"]" )', "quote_rewrite_unsafe"),
])
def test_c10_n2_refuses_each_unsafe_double_quoted_form(text, reason):
    assert normalize_if(text).reason == reason


def test_c10_n2_rewrites_a_safe_double_quoted_form_to_single_quotes():
    assert normalize_if('fromJSON("[\\"OWNER\\"]")').n1 == "fromJSON('[\"OWNER\"]')"


def test_c10_n3_folds_expression_whitespace_but_never_literal_whitespace():
    assert normalize_if("a   ==    'b'").n1 == "a == 'b'"
    assert normalize_if("x == 'a  b'").n1 != normalize_if("x == 'a b'").n1


def test_c10_n4_rejects_unbalanced_parentheses_and_ignores_literal_ones():
    assert normalize_if("(a").reason == "unparseable_if"
    assert normalize_if("a)").reason == "unparseable_if"
    assert normalize_if("x == ')('").n1 == "x == ')('"


def test_c10_n5_strips_wrappers_until_nothing_changes_and_flags_residue():
    assert normalize_if("${{ ((a == 'x')) }}").n1 == "a == 'x'"
    assert normalize_if("${{ a }} || ${{ b }}").reason == "unparseable_if"
    assert normalize_if("${{ }}").reason == "unparseable_if"


def test_c10_n6_flattens_depth_zero_or_and_keeps_literal_or():
    assert normalize_if("a || (b || c)").n1 == "a || b || c"
    assert normalize_if("a == 'x||y' || b").n1 == "a == 'x||y' || b"
    # `|||` splits as `||` plus a residual `|` that starts the next piece (non-empty, so not a failure)
    assert normalize_if("a ||| b").n1 == "a || | b"
    assert normalize_if("a || || b").reason == "unparseable_if"


def test_c10_n7_clauses_are_deduplicated_sorted_and_joined():
    result = normalize_if("b || a || a || (b)")
    assert result.clauses == ("a", "b") and result.n1 == "a || b"


def test_c10_n_steps_are_idempotent():
    for text in [T(), f"({T()})", T(roles='["CONTRIBUTOR","OWNER","OWNER"]'), "a || (b || c)"]:
        once = normalize_if(text).n1
        assert normalize_if(once).n1 == once


def test_c10_g6_decoded_role_escapes_are_compared_by_value():
    assert gate(T(roles='["\\u004eONE","OWNER","MEMBER","COLLABORATOR"]'))["reason"] == "roles_invalid"
    assert gate(T(roles='["\\u004fWNER","MEMBER","COLLABORATOR","CONTRIBUTOR"]'))["state"] == "ok"


def test_c10_g6_lowercase_role_is_invalid():
    assert gate(T(roles='["owner","MEMBER","COLLABORATOR","CONTRIBUTOR"]'))["reason"] == "roles_invalid"


def test_c10_g4_clause_not_in_the_three_forms_is_not_exact():
    assert gate(f"{T()} || {S()}x")["reason"] == "not_exact"


def test_c10_s_clause_cron_reader_matches_the_schedule_clauses_only():
    assert schedule_crons(f"{T()} || {S('17 3 * * 1')}") == ["17 3 * * 1", "41 2 * * *"]
    assert schedule_crons(f"{T()} || 'x' == 'y'") == ["41 2 * * *"]
    assert schedule_crons("${{ a") == []


def test_c10_gate_constants_match_the_template_task_if():
    assert set(normalize_if(T()).clauses) == {
        f"{GATE_CLAUSES['G_PREFIX']}{ROLE_JSON}{GATE_CLAUSES['G_SUFFIX']}",
        f"{GATE_CLAUSES['S_PREFIX']}{CRON}'",
        GATE_CLAUSES["D_FIXED"],
    }


# ---- C-10(c): properties over random mutations, fixed seed -------------------------------------------

FUZZ_ALPHABET = list(" \t()|&!'\"${}=,-*/0123456789abcdefGOWNER\x0b\x00\\") + [
    NBSP, IDEOGRAPHIC_SPACE, ZERO_WIDTH_SPACE, "||", "&&", "'", "''", "fromJSON(", "contains(", "${{", "}}", '"', "x",
]


def _mutate(rng: random.Random, text: str) -> str:
    out = text
    for _ in range(rng.randint(1, 3)):
        op = rng.randrange(4)
        at = rng.randrange(len(out) + 1)
        if op == 0:
            out = out[:at] + rng.choice(FUZZ_ALPHABET) + out[at:]
        elif op == 1 and out:
            out = out[:at] + out[at + 1:]
        elif op == 2 and out:
            out = out[:at] + out[at: at + rng.randint(1, 12)] + out[at:]
        elif out:
            out = out[:at] + out[at + 1:] + rng.choice(FUZZ_ALPHABET)
    return out


def _canonical(clauses) -> str:
    """Put the template's role list and cron back into the G and S clauses; equal forms mean the same gate."""
    g_clause = G()[1:-1]  # the normalised clause has no outer parentheses
    fixed = []
    for clause in clauses:
        if clause.startswith(GATE_CLAUSES["G_PREFIX"]) and clause.endswith(GATE_CLAUSES["G_SUFFIX"]):
            fixed.append(g_clause)
        elif clause.startswith(GATE_CLAUSES["S_PREFIX"]):
            fixed.append(S())
        else:
            fixed.append(clause)
    return " || ".join(sorted(set(fixed)))


def test_c10_fuzz_ok_only_for_template_form_up_to_roles_and_cron():
    template_n1 = normalize_if(T()).n1
    assert _canonical(normalize_if(T()).clauses) == template_n1
    rng = random.Random(139)
    seen_ok = 0
    for _ in range(2000):
        text = _mutate(rng, T())
        result = gate(text)
        norm = normalize_if(text)
        if norm.n1 is not None:
            assert normalize_if(norm.n1).n1 == norm.n1
        if result["state"] != "ok":
            continue
        seen_ok += 1
        assert set(result["roles"]) <= R4
        assert _canonical(norm.clauses) == template_n1
    assert seen_ok >= 1


# ---- adversarial variants (the design's variant table, plus the extra shapes from the review brief) -----

ADVERSARIAL_OK = [
    T(roles='["OWNER","OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR"]'),
    T(roles='["COLLABORATOR","CONTRIBUTOR","MEMBER","OWNER"]'),
    T(roles='["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR","CONTRIBUTOR"]'),
    T(roles='["OWNER","MEMBER","COLLABORATOR"]'),
    T(roles='["\\u004fWNER","\\u004dEMBER","COLLABORATOR","CONTRIBUTOR"]'),
    "  " + T() + "  ",
    "\n  " + T() + "\n",
    "(" + T() + ")",
    "((" + T() + "))",
    "${{" + T() + "}}",
    "${{ " + T() + " }}",
    f"{D()} || {S()} || {G()}",
    f"{S()} || {D()} || {G()}",
    f"{G()} || {D()} || {S()} || {S()}",
    f"({G()}) || {S()} || {D()}",
    f"{G()}||{S()}||{D()}",
    f"{G()}   ||   {S()}   ||   {D()}",
    f"{G()} || {S()} || ({D()})",
    f"{G()} || {S()} || {D().replace('(', '((').replace(')', '))')}",
    f"{G()} || {S()} || {D()} || {D()}",
    f"{G()} || {S('17 3 * * 1')} || {S()} || {D()}",
    f"{G()} || {S('0 0 * * *')} || {S()} || {D()}",
    f"({G()} || {S()}) || {D()}",
    f"{G()} || ({S()} || {D()})",
    f"{G(roles=ROLE_JSON.replace(',', ' , '))} || {S()} || {D()}",
    f"{G(roles='[\"OWNER\", \"MEMBER\", \"COLLABORATOR\", \"CONTRIBUTOR\"]')} || {S()} || {D()}",
    f"{G()} || {S()} || {D()}".replace(" || ", " ||\n"),
]


@pytest.mark.parametrize("text", ADVERSARIAL_OK, ids=[f"ok{i}" for i in range(len(ADVERSARIAL_OK))])
def test_adversarial_ok_variants_normalise_to_the_template(text):
    result = gate(text)
    assert result["state"] == "ok", text
    assert _canonical(normalize_if(text).clauses) == normalize_if(T()).n1


ADVERSARIAL_NOT_OK = [
    f"{T()} || github.event_name == 'push'",
    f"{T()} || github.event_name == \"push\"",
    f"{T()} && github.event.issue.title != ''",
    f"always() && {T()}",
    f"!({T()})",
    f"{G()} && {S()} && {D()}",
    G().replace("'issues'", "'pull_request'") + f" || {S()} || {D()}",
    G().replace("== ", "!= ") + f" || {S()} || {D()}",
    f"{G()} || {S()} || {D()} || github.event.schedule == ''",
    f"{G()} || {S()} || {D().replace('!=', '==')}",
    f"{G()} || {S()} || {D().replace(chr(39) + 'workflow_dispatch' + chr(39), chr(39) + 'push' + chr(39))}",
    f"{G()} || {S()}",
    f"{G()} || {D()}",
    f"{S()} || {D()}",
    f"{G()} || {S()} || {D()} || {G('[\"NONE\"]')}",
    f"{G()} && contains(fromJSON('[\"NONE\"]'), github.event.issue.author_association) || {S()} || {D()}",
    T(roles='["OWNER","MEMBER","COLLABORATOR","NONE"]'),
    T(roles='["OWNER","MEMBER","COLLABORATOR","none"]'),
    T(roles='["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR","FIRST_TIME_CONTRIBUTOR"]'),
    T(roles='["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR",""]'),
    T(roles='["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR",0]'),
    T(roles='["OWNER",["MEMBER"]]'),
    T(roles='["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR"'),
    T(roles='{"OWNER":1}'),
    T(roles="OWNER"),
    T(roles='["OWNER","MEMBER"]'),
    T(roles='["MEMBER","COLLABORATOR"]'),
    f"{G()} || {S()} || {D()}".replace(" || ", " or "),
    f"{G()} || {S()} || {D()}".replace("'", '"'),
    f"github.event_name == 'issues' && contains(fromJSON('[\"OWNER\"]'), github.event.issue.author_association) || {S()} || {D()}",
    f"{G()} || {S()} || {D()}".replace("github.event.issue.author_association", "github.event.issue.user"),
    f"({G()}) || ({S()}) || ({D()} && github.actor != 'x')",
    f"{G()} || {S()} || {D()}" + IDEOGRAPHIC_SPACE,
    f"{G()} || " + ZERO_WIDTH_SPACE + f"{S()} || {D()}",
    f"{G()} ||\x0b{S()} || {D()}",
    FULLWIDTH_LPAREN + G() + f") || {S()} || {D()}",
    f"{G()} || {S()} || {D()}".replace("(github", FULLWIDTH_LPAREN + "github", 1),
    f"{G()} || 'x||y' == 'x||y' || {S()} || {D()}",
    f"{G()} || {S()} || {D()} || 'a' == 'a'",
    f"{G()} || {S()} || {D()}".replace("!= ''", "!= ' '"),
    f"{G()} || {S()} || {D()}".replace("inputs.tickets", "inputs.Tickets"),
    f"{G()} || {S()} || {D()}".replace("author_association", "author_association2"),
    f"{G()} || {S('41 2 * * a')} || {D()}",
    "${{ " + T(),
    T() + " }}",
    T() + " ||",
    "|| " + T(),
    f"{G()} || || {S()} || {D()}",
    "",
    "   ",
    "${{ }}",
    'fromJSON("[\\"OWNER\\"]") || ' + S(),
    f"{G()} || {S()} || {D()}".replace('["OWNER"', '["OWNER\\"]'),
]


@pytest.mark.parametrize("text", ADVERSARIAL_NOT_OK, ids=[f"bad{i}" for i in range(len(ADVERSARIAL_NOT_OK))])
def test_adversarial_variants_that_change_the_gate_are_never_ok(text):
    assert gate(text)["state"] != "ok", text


def test_adversarial_count_meets_the_brief():
    assert len(ADVERSARIAL_OK) + len(ADVERSARIAL_NOT_OK) >= 60


# ---- #154: N-4 rejects a close before its open (`)(` form); G-4 takes the D clause only by exact text ----------


@pytest.mark.parametrize("text", [")(", "a)(b", "a) || (b", "x == 'y' )( z"])
def test_c10_n4_a_close_before_its_open_is_unparseable(text):
    assert normalize_if(text).reason == "unparseable_if"


@pytest.mark.parametrize("tail", [" && github.ref == 'refs/heads/main'", " && inputs.dry_run == 'true'"])
def test_c10_d_clause_with_a_tail_is_not_the_template_d_clause(tail):
    text = f"{G()} || {S()} || {GATE_CLAUSES['D_FIXED']}{tail}"
    result = gate(text)
    assert result["state"] == "nonstandard" and result["reason"] == "not_exact"
