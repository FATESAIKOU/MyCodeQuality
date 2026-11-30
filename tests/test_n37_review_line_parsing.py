"""Tests for N37 review line parsing changes (Decisions 1, 2, 3, 4).

All data is synthetic (acme/widgets, vendor/model-x).
"""

import copy
import json
import re

from taskquality.conventions import DEFAULT_CONFIG, evaluate_review_line, extract_verdicts_detailed
from taskquality.score import score_ticket

TICKET = "acme/widgets#11"


def comment(i, created_at, first_line):
    return {"id": i, "created_at": created_at, "first_line": first_line}


def make_pr(
    n,
    *,
    state="closed",
    merged_at="2030-01-02T05:00:00Z",
    comments=(),
    reviews=(),
    ci_runs=(),
    title="Closes #11",
):
    return {
        "id": f"acme/widgets#{n}",
        "title": title,
        "body": "",
        "state": state,
        "created_at": "2030-01-02T03:00:00Z",
        "merged_at": merged_at,
        "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "comments": list(comments),
        "reviews": list(reviews),
        "ci_runs": list(ci_runs),
    }


def snapshot(*prs):
    return {
        "kind": "taskquality-snapshot",
        "schema_version": 1,
        "ticket": TICKET,
        "prs": list(prs),
    }


def test_decision3_verdicts_before_at_and_after_merged_at():
    """Decision 3: merged PR only keeps verdicts with at <= merged_at (same second included).

    Later verdicts are counted in post_merge_verdicts and do not affect review metrics.
    """
    merged_at = "2030-01-02T05:00:00Z"
    pr = make_pr(
        21,
        merged_at=merged_at,
        comments=[
            comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：要修（head 0000000）"),
            comment(2, "2030-01-02T05:00:00Z", "審查：vendor/model-x 結論：可以 merge（head 1111111）"),
            comment(3, "2030-01-02T05:00:01Z", "審查：vendor/model-x 結論：要修（head 1111111）"),
        ],
    )
    snap = snapshot(pr)
    rep = score_ticket(snap, None, DEFAULT_CONFIG)

    pr_res = rep["prs"][0]
    assert pr_res["verdicts"] == 2
    assert pr_res["post_merge_verdicts"] == 1
    # Comment 2 (at == merged_at) counts as the final verdict: pass on head 1111111.
    # Comment 3 (after merged_at) is separate, so fix_rounds is 1 (not 2).
    assert pr_res["fix_rounds"] == 1
    assert pr_res["re_reviews"] == 1
    assert pr_res["approved_head_stale"] is False

    assert rep["metrics"]["post_merge_verdicts"] == 1

    # Open PRs and closed_unmerged PRs are not filtered by merged_at
    pr_open = make_pr(
        22,
        state="open",
        merged_at=None,
        comments=[
            comment(4, "2030-01-02T06:00:00Z", "審查：vendor/model-x 結論：可以 merge（head 1111111）"),
        ],
    )
    rep_open = score_ticket(snapshot(pr_open), None, DEFAULT_CONFIG)
    assert rep_open["prs"][0]["post_merge_verdicts"] == 0
    assert rep_open["prs"][0]["verdicts"] == 1

    # Input override verdicts also apply decision 3
    input_data = {
        "kind": "taskquality-input",
        "schema_version": 1,
        "ticket": TICKET,
        "prs": {
            "acme/widgets#21": {
                "verdicts": [
                    {
                        "at": "2030-01-02T04:59:59Z",
                        "role": "審查",
                        "model": "vendor/model-x",
                        "verdict": "pass",
                        "head": "1111111",
                    },
                    {
                        "at": "2030-01-02T05:00:01Z",
                        "role": "審查",
                        "model": "vendor/model-x",
                        "verdict": "pass",
                        "head": "1111111",
                    },
                ]
            }
        },
    }
    rep_in = score_ticket(snapshot(pr), input_data, DEFAULT_CONFIG)
    assert rep_in["prs"][0]["verdicts"] == 1
    assert rep_in["prs"][0]["post_merge_verdicts"] == 1


def test_decision3_post_merge_verdict_only_keeps_unreviewed_merged():
    """Decision 3: review lines added after merge keep the PR as unreviewed_merged_prs."""
    pr = make_pr(
        21,
        merged_at="2030-01-02T05:00:00Z",
        comments=[
            comment(1, "2030-01-02T05:00:01Z", "審查：vendor/model-x 結論：可以 merge（head 1111111）"),
        ],
    )
    snap = snapshot(pr)
    rep = score_ticket(snap, None, DEFAULT_CONFIG)

    pr_res = rep["prs"][0]
    assert pr_res["verdicts"] == 0
    assert pr_res["post_merge_verdicts"] == 1
    assert pr_res["first_review_pass"] is None
    assert pr_res["fix_rounds"] is None

    assert rep["metrics"]["unreviewed_merged_prs"] == 1
    assert rep["metrics"]["post_merge_verdicts"] == 1
    assert rep["clean"] is False


def test_decision1_acceptance_pm_cases():
    """PM acceptance criteria for Decision 1 with built-in DEFAULT_CONFIG:

    1. '審查：vendor/model-x（管道，high） 結論：可以 merge（head 1234567）' recognized:
       model='vendor/model-x', note='管道，high'
    2. '審查：vendor/model-x（架構師結構審） 結論：通過（head 1234567）' does not enter review metrics,
       counted in structure_note_verdicts
    3. '審查：vendor/model-x（x） 結論：可以 merge（head 1234567）' recognized:
       model='vendor/model-x', note='x'
    """
    pat = re.compile(DEFAULT_CONFIG["verdict_pattern"])

    # 1. Note with comma and space
    line1 = "審查：vendor/model-x（管道，high） 結論：可以 merge（head 1234567）"
    m1 = pat.match(line1)
    assert m1 is not None, line1
    assert m1.group("role") == "審查"
    assert m1.group("model") == "vendor/model-x"
    assert m1.group("note") == "管道，high"
    assert m1.group("verdict") == "可以 merge"
    assert m1.group("head") == "1234567"

    # 2. Architecture note
    line2 = "審查：vendor/model-x（架構師結構審） 結論：通過（head 1234567）"
    m2 = pat.match(line2)
    assert m2 is not None, line2
    assert m2.group("role") == "審查"
    assert m2.group("model") == "vendor/model-x"
    assert m2.group("note") == "架構師結構審"
    assert m2.group("verdict") == "通過"
    assert m2.group("head") == "1234567"

    # 3. Old syntax with full-width brackets but no space
    line3 = "審查：vendor/model-x（x） 結論：可以 merge（head 1234567）"
    m3 = pat.match(line3)
    assert m3 is not None, line3
    assert m3.group("role") == "審查"
    assert m3.group("model") == "vendor/model-x"
    assert m3.group("note") == "x"
    assert m3.group("verdict") == "可以 merge"
    assert m3.group("head") == "1234567"

    # Verify score behavior with built-in config
    pr = make_pr(
        21,
        comments=[
            comment(1, "2030-01-02T04:00:00Z", line1),
            comment(2, "2030-01-02T04:10:00Z", line2),
            comment(3, "2030-01-02T04:20:00Z", line3),
        ],
    )
    rep = score_ticket(snapshot(pr), None, DEFAULT_CONFIG)
    pr_res = rep["prs"][0]
    # line1 and line3 enter V -> 2 verdicts
    # line2 has architecture note -> structure_note_verdicts
    assert pr_res["verdicts"] == 2
    assert pr_res["structure_note_verdicts"] == 1
    assert rep["metrics"]["structure_note_verdicts"] == 1


def test_decision2_structure_note_excluded_with_pattern():
    """Decision 2: if pattern has a 'note' group, role in review_roles, and note contains

    '架構' or '結構' -> excluded from V, counted in structure_note_verdicts.
    If pattern does not have 'note' group, rule is a no-op.
    """
    pr = make_pr(
        21,
        comments=[
            comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x（架構審查） 結論：通過（head 1111111）"),
            comment(2, "2030-01-02T04:05:00Z", "審查：vendor/model-x（結構檢驗） 結論：通過（head 1111111）"),
            comment(3, "2030-01-02T04:10:00Z", "審查：vendor/model-x（一般註記） 結論：可以 merge（head 1111111）"),
            comment(4, "2030-01-02T04:15:00Z", "結構審查：vendor/model-x 結論：通過（head 1111111）"),
        ],
    )
    snap = snapshot(pr)

    # Built-in config has 'note' group: Decision 2 activates
    rep_default = score_ticket(snap, None, DEFAULT_CONFIG)
    pr_res = rep_default["prs"][0]
    assert pr_res["structure_note_verdicts"] == 2
    assert pr_res["verdicts"] == 1
    assert rep_default["metrics"]["structure_note_verdicts"] == 2

    # Custom config WITHOUT note group: Decision 2 does not activate
    cfg_no_note = copy.deepcopy(DEFAULT_CONFIG)
    cfg_no_note["verdict_pattern"] = (
        r"^(?P<role>\S*審查)：(?P<model>\S+) 結論：(?P<verdict>[^（]+)（head (?P<head>[0-9a-f]{7,40})）"
    )
    rep_no_note = score_ticket(snap, None, cfg_no_note)
    assert rep_no_note["prs"][0]["structure_note_verdicts"] == 0


def test_halfwidth_paren_text_is_part_of_model_not_a_note():
    """§2.2: model tokens may hold half-width parens and spaces; only full-width （）is a note."""
    line = "審查：vendor/model-x (custom note) 結論：可以 merge（head 1111111）"
    pr = make_pr(21, comments=[comment(1, "2030-01-02T04:00:00Z", line)])
    info = extract_verdicts_detailed(pr, None, DEFAULT_CONFIG)
    assert [(v["model"], v["verdict"]) for v in info["verdicts"]] == [("vendor/model-x (custom note)", "pass")]
    assert info["unparsed_verdict_lines"] == 0


def test_decision4_unparsed_verdict_lines_and_warning():
    """Decision 4: comment first lines matching ^\\S*審查： but not verdict_pattern

    are counted in unparsed_verdict_lines and emit a warning when N > 0.
    The warning never contains the comment text.
    """
    pr = make_pr(
        21,
        comments=[
            # head text right after the SHA fails pattern (§2.2: no separator)
            comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：可以 merge（head 1111111說明）"),
            # Regular comment does not match ^\S*審查：
            comment(2, "2030-01-02T04:05:00Z", "一般留言：這是一則普通討論"),
            # Valid verdict line
            comment(3, "2030-01-02T04:10:00Z", "審查：vendor/model-x 結論：可以 merge（head 1111111）"),
        ],
    )
    snap = snapshot(pr)
    rep = score_ticket(snap, None, DEFAULT_CONFIG)

    pr_res = rep["prs"][0]
    assert pr_res["unparsed_verdict_lines"] == 1
    assert pr_res["verdicts"] == 1
    assert rep["metrics"]["unparsed_verdict_lines"] == 1

    expected_warning = (
        "unparsed_verdict_lines: 1 verdict-like line(s) did not produce a usable verdict "
        "(pattern mismatch or conclusion not in pass_verdicts/fail_verdicts)"
    )
    assert rep["warnings"] == [expected_warning]
    assert "custom note" not in rep["warnings"][0]

    # Under legacy pattern without note group, note containing spaces is unparsed
    cfg_legacy = copy.deepcopy(DEFAULT_CONFIG)
    cfg_legacy["verdict_pattern"] = (
        r"^(?P<role>\S*審查)：(?P<model>\S+) 結論：(?P<verdict>[^（]+)（head (?P<head>[0-9a-f]{7,40})）"
    )
    pr_legacy = make_pr(
        21,
        comments=[
            comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x（某管道 high） 結論：可以 merge（head 1111111）"),
            comment(2, "2030-01-02T04:10:00Z", "審查：vendor/model-x 結論：可以 merge（head 1111111）"),
        ],
    )
    rep_legacy = score_ticket(snapshot(pr_legacy), None, cfg_legacy)
    assert rep_legacy["prs"][0]["unparsed_verdict_lines"] == 1
    assert rep_legacy["warnings"] == [expected_warning]


def test_no_special_cases_zero_new_fields():
    """When none of the special cases occur, new fields are 0 and other fields match."""
    pr = make_pr(
        21,
        comments=[
            comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：要修（head 0000000）"),
            comment(2, "2030-01-02T04:50:00Z", "審查：vendor/model-x 結論：可以 merge（head 1111111）"),
        ],
    )
    snap = snapshot(pr)
    rep = score_ticket(snap, None, DEFAULT_CONFIG)

    pr_res = rep["prs"][0]
    assert pr_res["nonstandard_verdict_lines"] == 0
    assert pr_res["post_merge_verdicts"] == 0
    assert pr_res["structure_note_verdicts"] == 0
    assert pr_res["unparsed_verdict_lines"] == 0

    m = rep["metrics"]
    assert m["nonstandard_verdict_lines"] == 0
    assert m["post_merge_verdicts"] == 0
    assert m["structure_note_verdicts"] == 0
    assert m["unparsed_verdict_lines"] == 0

    assert rep["warnings"] == []


def test_decision_addition2_head_note_tolerance():
    """PM 追加 2 acceptance tests:

    - Positive cases: full-width semicolon (；) and half-width semicolon (;) inside head parens.
      Both are parsed, enter V, and increment nonstandard_verdict_lines.
    - Negative case: directly appending text to head SHA without semicolon is not parsed.
      It increments unparsed_verdict_lines and does not increment nonstandard_verdict_lines.
    """
    # 1. Full-width semicolon in head section
    line_full = "審查：vendor/model-x（註記） 結論：可以 merge（head 1234567；低 2 皆措辭）"
    # 2. Half-width semicolon in head section
    line_half = "審查：vendor/model-x 結論：可以 merge（head 2345678;說明）"
    # 3. Negative case: text directly without semicolon
    line_neg = "審查：vendor/model-x 結論：可以 merge（head 3456789說明）"

    pr = make_pr(
        21,
        comments=[
            comment(1, "2030-01-02T04:00:00Z", line_full),
            comment(2, "2030-01-02T04:10:00Z", line_half),
            comment(3, "2030-01-02T04:20:00Z", line_neg),
        ],
    )
    rep = score_ticket(snapshot(pr), None, DEFAULT_CONFIG)
    pr_res = rep["prs"][0]

    # line_full and line_half enter V (head captured as 1234567 and 2345678)
    assert pr_res["verdicts"] == 2
    assert pr_res["nonstandard_verdict_lines"] == 2
    assert pr_res["unparsed_verdict_lines"] == 1
    assert rep["metrics"]["nonstandard_verdict_lines"] == 2
    assert rep["metrics"]["unparsed_verdict_lines"] == 1


def test_m1_builtin_config_note_with_half_width_space():
    """M-1: note containing half-width space is parsed under built-in config.

    Mutating note group to [^）\\s]* must fail this test.
    """
    line = "審查：vendor/model-x（pipe a, high） 結論：可以 merge（head 1234567）"
    pat = re.compile(DEFAULT_CONFIG["verdict_pattern"])
    m = pat.match(line)
    assert m is not None, line
    assert m.group("role") == "審查"
    assert m.group("model") == "vendor/model-x"
    assert m.group("note") == "pipe a, high"
    assert m.group("verdict") == "可以 merge"
    assert m.group("head") == "1234567"

    pr = make_pr(
        21,
        comments=[comment(1, "2030-01-02T04:00:00Z", line)],
    )
    rep = score_ticket(snapshot(pr), None, DEFAULT_CONFIG)
    pr_res = rep["prs"][0]
    assert pr_res["verdicts"] == 1
    assert pr_res["unparsed_verdict_lines"] == 0
    assert rep["metrics"]["unparsed_verdict_lines"] == 0
    assert rep["warnings"] == []


def test_m6_metrics_unparsed_verdict_lines_only_counts_merged_prs():
    """M-6 (L-1): metrics and warning for unparsed_verdict_lines only count merged PRs.

    Open and closed-unmerged PRs do not contribute to metrics or warning unparsed counts.
    """
    # Merged PR: 1 valid verdict line, 0 unparsed
    pr_merged = make_pr(
        21,
        comments=[
            comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：可以 merge（head 1111111）"),
        ],
    )
    # Open PR: 1 unparsed line
    pr_open = make_pr(
        22,
        state="open",
        merged_at=None,
        comments=[
            comment(2, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：可以 merge（head 1111111說明）"),
        ],
    )
    # Closed unmerged PR: 1 unparsed line
    pr_closed = make_pr(
        23,
        state="closed",
        merged_at=None,
        comments=[
            comment(3, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：可以 merge（head 1111111說明）"),
        ],
    )
    snap = snapshot(pr_merged, pr_open, pr_closed)
    rep = score_ticket(snap, None, DEFAULT_CONFIG)

    assert rep["prs"][0]["unparsed_verdict_lines"] == 0
    assert rep["prs"][1]["unparsed_verdict_lines"] == 1
    assert rep["prs"][2]["unparsed_verdict_lines"] == 1

    # metrics and warning only count merged PRs
    assert rep["metrics"]["unparsed_verdict_lines"] == 0
    assert rep["warnings"] == []


def test_m7_structure_review_prefix_unparsed_verdict_line():
    """M-7: comment first line starting with 結構審查： but not matching verdict_pattern

    is counted in unparsed_verdict_lines (VERDICT_LINE_PREFIX_RE is ^\\S*審查：).
    """
    pr = make_pr(
        21,
        comments=[
            comment(1, "2030-01-02T04:00:00Z", "結構審查：vendor/model-x 結論：通過（head 1111111說明）"),
        ],
    )
    snap = snapshot(pr)
    rep = score_ticket(snap, None, DEFAULT_CONFIG)

    pr_res = rep["prs"][0]
    assert pr_res["unparsed_verdict_lines"] == 1
    assert rep["metrics"]["unparsed_verdict_lines"] == 1
    assert rep["warnings"] == [
        "unparsed_verdict_lines: 1 verdict-like line(s) did not produce a usable verdict "
        "(pattern mismatch or conclusion not in pass_verdicts/fail_verdicts)"
    ]


def test_m15_empty_note_not_counted_as_structure_note():
    """M-15: empty note （） matches pattern and is not treated as a structure note."""
    line = "審查：vendor/model-x（） 結論：可以 merge（head 1234567）"
    pat = re.compile(DEFAULT_CONFIG["verdict_pattern"])
    m = pat.match(line)
    assert m is not None, line
    assert m.group("note") == ""

    pr = make_pr(
        21,
        comments=[comment(1, "2030-01-02T04:00:00Z", line)],
    )
    rep = score_ticket(snapshot(pr), None, DEFAULT_CONFIG)
    pr_res = rep["prs"][0]
    assert pr_res["structure_note_verdicts"] == 0
    assert pr_res["verdicts"] == 1
    assert rep["metrics"]["structure_note_verdicts"] == 0


def test_l2_nonstandard_head_checks_only_after_head_and_in_v():
    """L-2: nonstandard_verdict_lines checks semicolon immediately after head group,

    and only counts on verdicts that actually enter V.
    """
    # 1. Fake head paren inside note group, but standard head
    line1 = "審查：vendor/model-x（（head 1234567；x） 結論：通過（head 1234567）"
    # 2. 結構審查 has head with semicolon, but role is not in review_roles -> not in V
    line2 = "結構審查：vendor/model-z 結論：通過（head 1234567；說明）"
    # 3. Structure note excluded from V -> nonstandard not counted
    line3 = "審查：vendor/model-x（架構師結構審） 結論：通過（head 1234567；說明）"
    # 4. Standard review with head semicolon enters V -> nonstandard counted
    line4 = "審查：vendor/model-x 結論：通過（head 1234567；說明）"

    pr = make_pr(
        21,
        comments=[
            comment(1, "2030-01-02T04:00:00Z", line1),
            comment(2, "2030-01-02T04:05:00Z", line2),
            comment(3, "2030-01-02T04:10:00Z", line3),
            comment(4, "2030-01-02T04:15:00Z", line4),
        ],
    )
    rep = score_ticket(snapshot(pr), None, DEFAULT_CONFIG)
    pr_res = rep["prs"][0]
    # line1 enters V (standard head -> nonstd=0)
    # line2 does not enter V (role not in review_roles)
    # line3 does not enter V (structure note)
    # line4 enters V (nonstd=1)
    assert pr_res["verdicts"] == 2
    assert pr_res["structure_note_verdicts"] == 1
    assert pr_res["nonstandard_verdict_lines"] == 1
    assert rep["metrics"]["nonstandard_verdict_lines"] == 1


def test_l4_decision3_reviews_source_and_merged_open_scope():
    """L-4: decision 3 with reviews source, and merged + open PRs existing simultaneously."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["verdict_sources"] = ["comments", "reviews"]

    pr_merged = make_pr(
        21,
        merged_at="2030-01-02T05:00:00Z",
        reviews=[
            {"id": 1, "submitted_at": "2030-01-02T04:00:00Z", "state": "CHANGES_REQUESTED", "commit_id": "0000000"},
            {"id": 2, "submitted_at": "2030-01-02T05:00:00Z", "state": "APPROVED", "commit_id": "1111111"},
            {"id": 3, "submitted_at": "2030-01-02T05:00:02Z", "state": "APPROVED", "commit_id": "1111111"},
        ],
        comments=[
            # 1 unparsed line in merged PR
            comment(10, "2030-01-02T04:30:00Z", "審查：vendor/model-x 結論：通過（head 1111111說明）"),
        ],
    )
    pr_open = make_pr(
        22,
        state="open",
        merged_at=None,
        reviews=[
            {"id": 4, "submitted_at": "2030-01-02T06:00:00Z", "state": "APPROVED", "commit_id": "1111111"},
        ],
        comments=[
            # 1 unparsed line in open PR
            comment(11, "2030-01-02T06:30:00Z", "審查：vendor/model-x 結論：通過（head 1111111說明）"),
        ],
    )

    snap = snapshot(pr_merged, pr_open)
    rep = score_ticket(snap, None, cfg)

    # Merged PR: review 1 & 2 <= merged_at count; review 3 is post_merge
    res_m = rep["prs"][0]
    assert res_m["verdicts"] == 2
    assert res_m["post_merge_verdicts"] == 1
    assert res_m["fix_rounds"] == 1
    assert res_m["unparsed_verdict_lines"] == 1

    # Open PR: review 4 counts, post_merge is 0
    res_o = rep["prs"][1]
    assert res_o["verdicts"] == 1
    assert res_o["post_merge_verdicts"] == 0
    assert res_o["unparsed_verdict_lines"] == 1

    # Metrics and warnings only count merged PR
    assert rep["metrics"]["post_merge_verdicts"] == 1
    assert rep["metrics"]["unparsed_verdict_lines"] == 1
    assert rep["warnings"] == [
        "unparsed_verdict_lines: 1 verdict-like line(s) did not produce a usable verdict "
        "(pattern mismatch or conclusion not in pass_verdicts/fail_verdicts)"
    ]




# ---- verdict whitelist and pre-merge guard (design 93 §4, contracts C-12, C-15, C-16, C-20, C-25) ----

GREEN_CI = [{
    "run_id": 1,
    "workflow": "ci",
    "event": "pull_request",
    "head_sha": "1" * 40,
    "run_attempt": 1,
    "created_at": "2030-01-02T03:10:00Z",
    "status": "completed",
    "conclusion": "success",
}]


def _score(*prs):
    return score_ticket(snapshot(*prs), None, copy.deepcopy(DEFAULT_CONFIG))


def test_c12_custom_verdict_pattern_keeps_v0_7_1_behaviour():
    """C-12: a verdict_pattern that is not byte-equal to the built-in one gets no whitelist.

    `other` stays in V and nothing is unrecognized. The v0.7.1-string-vs-new-builtin half is in
    test_c12_v0_7_1_pattern_string_is_not_builtin_and_keeps_old_behaviour.
    """
    line = "審查：vendor/model-x 結論：可以（head 4cac21d）"
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["verdict_pattern"] = "(?:" + DEFAULT_CONFIG["verdict_pattern"] + ")"
    pr = {"id": "acme/widgets#1", "comments": [comment(1, "2030-01-01T00:00:00Z", line)]}
    info = extract_verdicts_detailed(pr, None, cfg)
    assert [(v["role"], v["verdict"]) for v in info["verdicts"]] == [("審查", "other")]
    assert info["unparsed_verdict_lines"] == 0
    assert info["unrecognized_verdict_lines"] == 0

    # the built-in pattern for the same line: not a usable verdict
    info_b = extract_verdicts_detailed(pr, None, copy.deepcopy(DEFAULT_CONFIG))
    assert info_b["verdicts"] == []
    assert info_b["unrecognized_verdict_lines"] == 1


V0_7_1_VERDICT_PATTERN = (
    r"^(?P<role>\S*審查)：(?P<model>[^\s（）]+)(?:（(?P<note>[^）]*)）)? 結論：(?P<verdict>[^（]+)（head (?P<head>[0-9a-f]{7,40})(?:[；;][^）]*)?）"
)


def test_c12_v0_7_1_pattern_string_is_not_builtin_and_keeps_old_behaviour():
    """C-12 (second half, commit 1b): the v0.7.1 pattern string differs from the new built-in,
    so the old string gets v0.7.1 behaviour (other stays in V); the built-in string does not."""
    line = "審查：vendor/model-x 結論：可以（head 4cac21d）"
    cfg_old = copy.deepcopy(DEFAULT_CONFIG)
    cfg_old["verdict_pattern"] = V0_7_1_VERDICT_PATTERN
    assert cfg_old["verdict_pattern"] != DEFAULT_CONFIG["verdict_pattern"]
    pr = {"id": "acme/widgets#1", "comments": [comment(1, "2030-01-01T00:00:00Z", line)]}
    info_old = extract_verdicts_detailed(pr, None, cfg_old)
    assert [(v["role"], v["verdict"]) for v in info_old["verdicts"]] == [("審查", "other")]
    assert info_old["unrecognized_verdict_lines"] == 0

    info_new = extract_verdicts_detailed(pr, None, copy.deepcopy(DEFAULT_CONFIG))
    assert info_new["verdicts"] == []
    assert info_new["unparsed_verdict_lines"] == 1
    assert info_new["unrecognized_verdict_lines"] == 1


def test_c15_unrecognized_count_is_internal_and_pre_merge_only():
    """C-15: the internal count is pre-merge only for merged PRs; unparsed still counts every line."""
    merged_at = "2030-01-02T05:00:00Z"
    pr = {
        "id": "acme/widgets#1",
        "merged_at": merged_at,
        "comments": [
            comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：可以（head 4cac21d）"),
            comment(2, "2030-01-02T06:00:00Z", "審查：vendor/model-x 結論：好（head 4cac21d）"),
        ],
    }
    info = extract_verdicts_detailed(pr, None, DEFAULT_CONFIG)
    assert info["unrecognized_verdict_lines"] == 1
    assert info["unparsed_verdict_lines"] == 2
    assert info["verdicts"] == []

    # the internal count never reaches the report: not a top-level key, not in metrics or pr rows
    rep = _score(make_pr(1, comments=pr["comments"]))
    assert "unrecognized_verdict_lines" not in rep
    assert "unrecognized_verdict_lines" not in rep["metrics"]
    assert "unrecognized_verdict_lines" not in rep["prs"][0]


def test_c16_only_free_narrative_merged_pr_is_unreviewed_and_guarded():
    rep = _score(make_pr(1, comments=[
        comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：可以（head 1111111）"),
    ], ci_runs=GREEN_CI))
    assert rep["metrics"]["unreviewed_merged_prs"] == 1
    assert rep["metrics"]["unparsed_verdict_lines"] == 1
    assert rep["metrics"]["review_first_pass"] is None
    assert rep["metrics"]["fix_rounds"] is None
    assert rep["metrics"]["approved_head_stale"] is None
    assert rep["metrics"]["first_review_head_stale_prs"] is None
    assert rep["clean"] is None
    missing = {(m["field"], m["reason"]) for m in rep["missing"]}
    assert ("clean", "unrecognized_verdict") in missing
    assert ("metrics.review_first_pass", "unrecognized_verdict") in missing
    assert ("metrics.first_review_head_stale_prs", "unrecognized_verdict") in missing


def test_c16_mixed_sequence_nulls_metrics_and_re_reviews_uses_remaining_verdicts():
    rep = _score(make_pr(1, comments=[
        comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：通過（head 1111111）"),
        comment(2, "2030-01-02T04:30:00Z", "審查：vendor/model-x 結論：可以（head 2222222）"),
    ], ci_runs=GREEN_CI))
    pr = rep["prs"][0]
    assert pr["verdicts"] == 1
    assert pr["first_review_pass"] is None
    assert pr["fix_rounds"] is None
    assert pr["approved_head_stale"] is None
    assert pr["re_reviews"] == 0
    assert rep["clean"] is None


def test_c16_post_merge_free_narrative_does_not_trigger_guard():
    rep = _score(make_pr(1, comments=[
        comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：通過（head 1111111）"),
        comment(2, "2030-01-02T06:00:00Z", "審查：vendor/model-x 結論：可以（head 1111111）"),
    ], ci_runs=GREEN_CI))
    pr = rep["prs"][0]
    assert pr["first_review_pass"] is True
    assert pr["fix_rounds"] == 0
    assert pr["unparsed_verdict_lines"] == 1
    assert rep["metrics"]["unparsed_verdict_lines"] == 1
    assert rep["metrics"]["review_first_pass"] == {"num": 1, "den": 1}


def test_c16_per_pr_first_review_head_stale_has_missing_reason():
    rep = _score(make_pr(1, comments=[
        comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：通過（head 1111111）"),
        comment(2, "2030-01-02T04:30:00Z", "審查：vendor/model-x 結論：好（head 1111111）"),
    ], ci_runs=GREEN_CI))
    assert rep["prs"][0]["first_review_head_stale"] is None
    assert {"field": "prs[acme/widgets#1].first_review_head_stale", "reason": "unrecognized_verdict"} in rep["missing"]
    assert rep["metrics"]["first_review_head_stale_prs"] is None


def test_c20_non_countable_pattern_failure_does_not_trigger_guard():
    """C-20 / H2-2: pattern failures on countable roles stay v0.7.1 (no guard)."""
    for second in ("審查：vendor/model-x 結論：要修（head abc1234說明）", "審查：vendor/model-x 結論：要修"):
        rep = _score(make_pr(1, comments=[
            comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：通過（head 1111111）"),
            comment(2, "2030-01-02T04:30:00Z", second),
        ], ci_runs=GREEN_CI))
        pr = rep["prs"][0]
        assert pr["unparsed_verdict_lines"] == 1, second
        assert pr["first_review_pass"] is True, second
        assert pr["fix_rounds"] == 0, second
        assert rep["clean"] is True, second


def test_c25_halfwidth_paren_conclusion_triggers_guard():
    """C-25: pattern matches, conclusion `要修 (輕)` is not whitelisted -> guard fires."""
    rep = _score(make_pr(1, comments=[
        comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：通過（head 1111111）"),
        comment(2, "2030-01-02T04:30:00Z", "審查：vendor/model-x 結論：要修 (輕)（head abc1234）"),
    ], ci_runs=GREEN_CI))
    pr = rep["prs"][0]
    assert pr["unparsed_verdict_lines"] == 1
    assert pr["first_review_pass"] is None
    assert pr["fix_rounds"] is None
    assert rep["metrics"]["unparsed_verdict_lines"] == 1
    assert rep["clean"] is None


def test_c25_two_group_paren_conclusion_does_not_trigger_guard():
    rep = _score(make_pr(1, comments=[
        comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：通過（head 1111111）"),
        comment(2, "2030-01-02T04:30:00Z", "審查：vendor/model-x 結論：要修（輕）（補充）（head abc1234）"),
    ], ci_runs=GREEN_CI))
    pr = rep["prs"][0]
    assert pr["unparsed_verdict_lines"] == 1
    assert pr["first_review_pass"] is True
    assert pr["fix_rounds"] == 0
    assert rep["clean"] is True


def test_c16_definite_rework_false_is_not_turned_into_null():
    """A known rework false (c7) stays false when the guard is active: the guard only nulls unknowns."""
    snap = snapshot(make_pr(1, comments=[
        comment(1, "2030-01-02T04:00:00Z", "審查：vendor/model-x 結論：可以（head 1111111）"),
    ], ci_runs=GREEN_CI))
    inp = {
        "kind": "taskquality-input",
        "schema_version": 1,
        "ticket": TICKET,
        "prs": {"acme/widgets#1": {"rework": True}},
    }
    rep = score_ticket(snap, inp, copy.deepcopy(DEFAULT_CONFIG))
    assert rep["metrics"]["rework_prs"] == 1
    assert rep["clean"] is False


# ---- architecture / structure review role lines (design 93 §2.1, §2.3, §3; contracts C-6..C-8, C-12) ----

def test_c6_arch_role_is_parsed_not_counted_and_role_is_narrow():
    """C-6: 架構審查 with a model is parsed but not counted; 資料結構審查 stays on the general pattern."""
    r = evaluate_review_line("架構審查：vendor/model-z 結論：核准（head 7c3e45b）", DEFAULT_CONFIG)
    assert (r["parsed"], r["role"], r["model"], r["verdict_class"]) == (True, "架構審查", "vendor/model-z", "other")
    assert (r["counts_as_review"], r["unparsed"], r["structure_note"]) == (False, False, False)

    r2 = evaluate_review_line("資料結構審查：vendor/model-x 結論：通過（head 1234567）", DEFAULT_CONFIG)
    assert (r2["parsed"], r2["role"], r2["model"], r2["verdict_class"]) == (True, "資料結構審查", "vendor/model-x", "pass")
    assert r2["counts_as_review"] is False

    r3 = evaluate_review_line("資料結構審查：結論：通過（head 1234567）", DEFAULT_CONFIG)
    assert (r3["parsed"], r3["unparsed"]) == (False, True)


def test_c7_arch_role_without_model_has_empty_string_model():
    """C-7: a 結構審查 / 架構師結構審查 line may omit the model; model is "" (not null)."""
    for line, vc in (
        ("結構審查：結論：通過（head 7c3e45b）", "pass"),
        ("架構師結構審查：結論：通過（head 7c3e45b）", "pass"),
        ("架構審查：結論：核准（head 7c3e45b）", "other"),
    ):
        r = evaluate_review_line(line, DEFAULT_CONFIG)
        assert r["parsed"] is True, line
        assert r["model"] == "", line
        assert r["verdict_class"] == vc, line
        assert r["counts_as_review"] is False and r["unparsed"] is False, line


def test_c8_arch_role_without_head_is_unparsed():
    r = evaluate_review_line("架構審查：結論：核准", DEFAULT_CONFIG)
    assert (r["parsed"], r["unparsed"]) == (False, True)


def test_c9_general_role_without_model_stays_unparsed_even_if_arch_pattern_exists():
    r = evaluate_review_line("審查：結論：通過（head 1234567）", DEFAULT_CONFIG)
    assert (r["parsed"], r["unparsed"]) == (False, True)


def test_c12_arch_dispatch_only_for_builtin_pattern():
    """C-12: a custom verdict_pattern gets no arch dispatch; the arch line follows that pattern only."""
    line = "架構審查：結論：核准（head 7c3e45b）"
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["verdict_pattern"] = "(?:" + DEFAULT_CONFIG["verdict_pattern"] + ")"
    r = evaluate_review_line(line, cfg)
    assert (r["parsed"], r["unparsed"]) == (False, True)


# Snapshot-level check for the loosened grammar (review f1f3137, low-1): the per-line vectors only
# pin "parsed"; these pin what a merged PR with one such review line does to the metrics.
# Each line is the only review of a merged PR. Under the built-in grammar it is a usable pass:
# clean, no unreviewed PR, review_first_pass 1/1, fix_rounds 0. The v0.7.1 pattern does not
# accept the same line (model with a space / no space before 結論 / head prefix), so the PR
# stays unreviewed and clean is False. (v0.7.1 pattern: V0_7_1_VERDICT_PATTERN below.)
LOOSENED_SINGLE_LINES = [
    # R1: model with a halfwidth space and halfwidth parens
    "審查：Vendor Model X (Medium) 結論：可以 merge（head 1111111）",
    # R2: full-width note with no space before 結論
    "審查：vendor/model-x（pipe a）結論：可以 merge（head 1111111）",
    # R3: head prefix before the SHA
    "審查：vendor/model-x 結論：可以 merge（原審 head 1111111）",
]


def test_loosened_single_review_line_counts_at_snapshot_level():
    for line in LOOSENED_SINGLE_LINES:
        pr = make_pr(31, comments=[comment(1, "2030-01-02T04:00:00Z", line)], ci_runs=GREEN_CI)
        rep = score_ticket(snapshot(pr), None, DEFAULT_CONFIG)
        assert rep["clean"] is True, line
        assert rep["metrics"]["unreviewed_merged_prs"] == 0, line
        assert rep["metrics"]["review_first_pass"] == {"num": 1, "den": 1}, line
        assert rep["metrics"]["fix_rounds"] == 0, line


def test_loosened_single_review_line_v0_7_1_comparison():
    # Same snapshot scored with the v0.7.1 pattern: each line is unparsed, the PR is unreviewed.
    cfg_old = copy.deepcopy(DEFAULT_CONFIG)
    cfg_old["verdict_pattern"] = V0_7_1_VERDICT_PATTERN
    for line in LOOSENED_SINGLE_LINES:
        pr = make_pr(31, comments=[comment(1, "2030-01-02T04:00:00Z", line)], ci_runs=GREEN_CI)
        rep = score_ticket(snapshot(pr), None, cfg_old)
        assert rep["clean"] is False, line
        assert rep["metrics"]["unreviewed_merged_prs"] == 1, line
        assert rep["metrics"]["unparsed_verdict_lines"] == 1, line
