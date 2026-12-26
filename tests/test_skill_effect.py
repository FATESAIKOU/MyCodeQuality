"""#194 PR-1: contracts C-2..C-7, C-15, C-17 of the skill-effect pure functions.

Everything is synthetic: repos acme/widgets and acme/repo-b, workers w1 and w2.
"""

import copy

import pytest

from mcqreport import skill_effect as se
from mcqreport import table
from mcqreport.common import ToolError

ROSTER = {
    "schema": "mcq-worker-roster-v2",
    "workers": {"w1": {"repos": ["acme/widgets"]}, "w2": {"repos": ["acme/repo-b"]}},
}
CUTOVER = {
    "schema": "mcq-skill-cutover-v1",
    "workers": {"w1": {"skill_from": "2026-11-20T03:00:00Z"}, "w2": {"skill_from": None}},
}


def pr_entry(num, merged_at="2026-11-21T00:00:00Z", repo="acme/widgets", first=True, ci=True, verdicts=1,
             state="merged", **extra):
    return {"pr": f"{repo}#{num}", "state": state, "merged_at": merged_at, "first_review_pass": first,
            "ci_first_green": ci, "verdicts": verdicts, **extra}


def report(prs, ticket="acme/widgets#1", digest="cfg-1", metrics=None):
    return {"ticket": ticket, "config_digest": digest, "prs": prs, "metrics": metrics or {}}


def arch_row(num, arch=1.5, legacy=2.5, status="ok"):
    return {"pr": num, "arch_delta": arch, "legacy_delta": legacy, "status": status}


def arch_ticket(rows, ticket="acme/widgets#1"):
    return {"ticket": ticket, "prs": rows}


def meta_row(num, additions=10, deletions=3, repo="acme/widgets"):
    return {"pr": f"{repo}#{num}", "additions": additions, "deletions": deletions, "base_sha": None}


def scenario():
    """Three merged PRs on one ticket: two by w1 (one before and one after the cutover), one by a human."""
    reports = [report([
        pr_entry(10, merged_at="2026-11-20T02:59:59Z"),
        pr_entry(11, merged_at="2026-11-21T00:00:00Z"),
        pr_entry(12, merged_at="2026-11-21T00:00:00Z", repo="acme/other"),
    ])]
    arch = [arch_ticket([arch_row(10), arch_row(11), arch_row(12)])]
    meta = {"prs": [meta_row(10), meta_row(11), meta_row(12, repo="acme/other")]}
    return reports, arch, meta


def cutover_index():
    return se.load_cutover(CUTOVER)


# C-2: roster attribution

def test_C2_roster_maps_repos_and_rejects_v1():
    assert se.load_roster(ROSTER) == {"acme/widgets": "w1", "acme/repo-b": "w2"}
    with pytest.raises(ToolError, match="invalid roster"):
        se.load_roster({"schema": "mcq-worker-roster-v1", "workers": {}})


@pytest.mark.parametrize("workers,shared,expected", [
    ({"w1": {"repos": ["Acme/A", "acme/a", "ACME/A"]}}, [], "workers=['w1'] count=1"),
    ({"w1": {"repos": ["Acme/A"]}, "w2": {"repos": ["acme/a"]}}, [], "workers=['w1', 'w2'] count=1"),
    ({"w1": {"repos": ["acme/a"]}}, ["ACME/A"], "workers=['w1'] count=1"),
    ({}, ["acme/a", "ACME/A"], "workers=[] count=1"),
])
def test_C2_conflicts_count_distinct_repos_without_disclosure(workers, shared, expected):
    with pytest.raises(ToolError) as exc:
        se.load_roster({"schema": se.ROSTER_KIND, "workers": workers, "shared_repos": shared})
    assert exc.value.code == "roster_conflict" and expected in exc.value.message
    assert "acme/a" not in exc.value.message.lower()


@pytest.mark.parametrize("workers,shared", [({"": {"repos": []}}, []), ({"owner/repo": {"repos": []}}, []),
    ({"w1": {}}, []), ({"w1": {"repos": [4]}}, []), ({"w1": {"repos": ["a /b"]}}, []), ({}, ["a/b/c"])])
def test_C2_bad_roster_shape(workers, shared):
    with pytest.raises(ToolError) as exc:
        se.load_roster({"schema": se.ROSTER_KIND, "workers": workers, "shared_repos": shared})
    assert exc.value.code == "roster_bad_shape"


def test_C2_empty_and_shared_repos():
    assert se.load_roster({"schema": se.ROSTER_KIND, "workers": {"w1": {"repos": []}}}) == {}
    roster = se.load_roster({"schema": se.ROSTER_KIND, "workers": {}, "shared_repos": ["ACME/Shared"]})
    rows = [{"repo": "acme/shared"}, {"repo": "acme/other"}]
    groups = se.attribute(rows, roster, {})
    assert groups["shared"] == rows[:1] and groups["unattributed"] == rows[1:]


def test_C2_unlisted_repo_is_unattributed():
    reports, arch, meta = scenario()
    rows, _ = se.join_population(reports, arch, meta)
    groups = se.attribute(rows, se.load_roster(ROSTER), cutover_index())
    assert [r["pr"] for r in groups["unattributed"]] == ["acme/other#12"]
    assert len(groups["with"]) + len(groups["without"]) == 2


# C-3: grouping uses merged_at and skill_from only

def test_C3_merged_at_at_or_after_skill_from_is_with_and_before_is_without():
    reports, arch, meta = scenario()
    rows, _ = se.join_population(reports, arch, meta)
    groups = se.attribute(rows, se.load_roster(ROSTER), cutover_index())
    assert [r["pr"] for r in groups["without"]] == ["acme/widgets#10"]
    assert [r["pr"] for r in groups["with"]] == ["acme/widgets#11"]


def test_C3_boundary_is_inclusive_and_created_at_is_ignored():
    reports = [report([pr_entry(20, merged_at="2026-11-20T03:00:00Z", created_at="2026-11-19T00:00:00Z")])]
    rows, _ = se.join_population(reports, [arch_ticket([arch_row(20)])],
                                 {"prs": [meta_row(20)]})
    groups = se.attribute(rows, se.load_roster(ROSTER), cutover_index())
    assert [r["pr"] for r in groups["with"]] == ["acme/widgets#20"]


def test_C3_null_skill_from_puts_every_pr_of_that_worker_in_without():
    reports = [report([pr_entry(30, merged_at="2099-01-01T00:00:00Z", repo="acme/repo-b")])]
    rows, _ = se.join_population(reports, [arch_ticket([arch_row(30)])], {"prs": [meta_row(30, repo="acme/repo-b")]})
    groups = se.attribute(rows, se.load_roster(ROSTER), cutover_index())
    assert [r["pr"] for r in groups["without"]] == ["acme/repo-b#30"]
    assert groups["with"] == []


def test_C3_worker_missing_from_cutover_is_an_error_not_a_guess():
    reports, arch, meta = scenario()
    rows, _ = se.join_population(reports, arch, meta)
    cutover = {"w2": None}
    with pytest.raises(ToolError) as exc:
        se.attribute(rows, se.load_roster(ROSTER), cutover)
    assert exc.value.code == "cutover_missing"


# C-4: null never counts as false

def test_C4_null_is_in_neither_num_nor_den():
    result = se.ratio([True, False, None])
    assert (result["num"], result["den"], result["null_rows"]) == (1, 2, 1)


def test_C4_null_is_counted_by_reason_in_summary():
    reports = [report([pr_entry(40, first=None, ci=None)])]
    rows, _ = se.join_population(reports, [arch_ticket([arch_row(40)])], {"prs": [meta_row(40)]})
    summary = se.summarize(rows)
    assert summary["first_review_pass"] == {"n": 0, "num": 0, "den": 0, "null_rows": 1, "sample_sufficient": False}
    assert summary["null_by_reason"]["first_review_pass"] == {"report_null": 1}


# C-5: per-PR sums reconcile with the ticket level

def test_C5_matching_ticket_level_passes():
    prs = [pr_entry(50, first=True, ci=True), pr_entry(51, first=False, ci=None)]
    metrics = {"review_first_pass": {"num": 1, "den": 2}, "ci_first_green": {"num": 1, "den": 1}}
    se.reconcile_tickets([report(prs, metrics=metrics)])


def test_C5_review_subset_skips_zero_verdict_prs():
    # score.py gives verdicts == 0 a null flag, so this row is not real output: it carries a flag on purpose,
    # so the subset rule (verdicts != 0) is what decides. Without the rule the per-PR sum would be 2/2.
    prs = [pr_entry(52, first=True, verdicts=1), pr_entry(53, first=True, verdicts=0)]
    se.reconcile_tickets([report(prs, metrics={"review_first_pass": {"num": 1, "den": 1}})])


def test_C5_ticket_with_null_ci_level_is_not_checked():
    prs = [pr_entry(54, ci=True), pr_entry(55, ci=None)]
    se.reconcile_tickets([report(prs, metrics={"ci_first_green": None})])


def test_C5_mismatch_is_a_reconcile_error():
    prs = [pr_entry(56, first=True), pr_entry(57, first=False)]
    with pytest.raises(ToolError) as exc:
        se.reconcile_tickets([report(prs, metrics={"review_first_pass": {"num": 2, "den": 2}})])
    assert exc.value.code == "reconcile_mismatch"


# C-6: sample threshold comes from mcqreport.table

def test_C6_sample_min_is_the_table_constant():
    assert se.SAMPLE_MIN is table.SAMPLE_MIN
    assert table.SAMPLE_MIN == 20


def test_C6_ratio_sufficiency_is_by_den_against_table_min():
    assert se.ratio([True] * 19)["sample_sufficient"] is False
    assert se.ratio([True] * 20)["sample_sufficient"] is True


def test_C6_median_and_p90_are_nearest_rank_values():
    result = se.dist(list(range(1, 21)))
    assert (result["median"], result["p90"]) == (10, 18)


def test_C6_dist_has_table_shape_for_the_same_values():
    for values in (list(range(19)), list(range(1, 21)), [3, None, 1, 7, 9] * 5):
        expected = table._summarize_dist([{"x": v} for v in values], "x")
        assert se.dist(values) == expected


def test_C6_distribution_hides_median_below_min():
    below = se.dist(list(range(19)))
    assert (below["n"], below["median"], below["p90"], below["sample_sufficient"]) == (19, None, None, False)
    enough = se.dist(list(range(20)))
    assert enough["sample_sufficient"] is True and enough["median"] is not None


# C-7: every report carries a non-empty config_digest; repos may differ, so the digests are counted, not compared

def test_C7_distinct_digests_are_counted_not_rejected():
    assert se.config_digest_count([report([], digest="cfg-1"), report([], digest="cfg-1")]) == 1
    assert se.config_digest_count([report([], digest="cfg-1"), report([], digest="cfg-2")]) == 2
    assert se.config_digest_count([report([], digest=d) for d in ("a", "b", "a")]) == 2


@pytest.mark.parametrize("digests", [["cfg-1", None], ["cfg-1", ""], ["cfg-1", 7]])
def test_C7_missing_empty_or_non_string_digest_is_config_mismatch(digests):
    reports = [report([], digest=d) for d in digests]
    with pytest.raises(ToolError) as exc:
        se.config_digest_count(reports)
    assert exc.value.code == "config_mismatch"


def test_C7_no_reports_is_no_reports():
    with pytest.raises(ToolError) as exc:
        se.config_digest_count([])
    assert exc.value.code == "no_reports"


# C-15: cutover times are strict UTC

def test_C15_cutover_accepts_utc_z_and_null():
    assert se.load_cutover(CUTOVER)["w1"].tzinfo is not None
    assert se.load_cutover(CUTOVER)["w2"] is None


@pytest.mark.parametrize("value", ["2026-11-20T03:00:00", "2026-11-20T03:00:00+00:00", "2026-11-20 03:00:00Z",
                                   "2026-11-20T03:00Z"])
def test_C15_non_utc_z_time_is_bad_time(value):
    cutover = {"schema": CUTOVER["schema"], "workers": {"w1": {"skill_from": value}}}
    with pytest.raises(ToolError) as exc:
        se.load_cutover(cutover)
    assert exc.value.code == "bad_time"


# C-17: PR join rules

def test_C17_owner_repo_case_is_normalised_before_joining():
    reports = [report([pr_entry(10, repo="Acme/Widgets")])]
    rows, unjoined = se.join_population(reports, [arch_ticket([arch_row(10)])],
                                        {"prs": [meta_row(10, repo="Acme/Widgets")]})
    assert rows[0]["arch_delta"] == 1.5 and unjoined == 0


def test_C17_arch_pr_outside_population_is_unjoined_and_population_pr_without_row_is_no_arch_row():
    reports = [report([pr_entry(10), pr_entry(11)])]
    arch = [arch_ticket([arch_row(10), arch_row(99)])]
    rows, unjoined = se.join_population(reports, arch, {"prs": [meta_row(10), meta_row(11)]})
    assert unjoined == 1
    by_pr = {r["pr"]: r for r in rows}
    assert by_pr["acme/widgets#11"]["arch_delta"] is None
    assert by_pr["acme/widgets#11"]["arch_delta_reason"] == "no_arch_row"


def test_C17_null_arch_value_keeps_the_row_status_as_reason():
    reports = [report([pr_entry(12)])]
    arch = [arch_ticket([arch_row(12, arch=None, legacy=None, status="transient")])]
    rows, _ = se.join_population(reports, arch, {"prs": [meta_row(12)]})
    assert rows[0]["legacy_delta_reason"] == "transient"


def test_C17_pr_meta_keys_must_equal_the_population():
    reports = [report([pr_entry(13), pr_entry(14)])]
    arch = [arch_ticket([arch_row(13), arch_row(14)])]
    missing = {"prs": [meta_row(13)]}
    extra = {"prs": [meta_row(13), meta_row(14), meta_row(15)]}
    for meta in (missing, extra):
        with pytest.raises(ToolError) as exc:
            se.join_population(reports, arch, meta)
        assert exc.value.code == "population_mismatch"


def test_C17_same_pr_in_two_tickets_selects_smallest_ticket_independent_of_order():
    reports = [report([pr_entry(16, first=False)], ticket="ACME/widgets#2"),
               report([pr_entry(16, first=True)], ticket="acme/widgets#10")]
    arch = [arch_ticket([arch_row(16, arch=99)], ticket="acme/widgets#2"),
            arch_ticket([arch_row(16, arch=7)], ticket="ACME/widgets#10")]
    meta = {"prs": [meta_row(16)]}
    for rs, ar in ((reports, arch), (reports[::-1], arch[::-1])):
        rows, unjoined = se.join_population(rs, ar, meta)
        assert len(rows) == 1 and rows[0]["first_review_pass"] is True
        assert rows[0]["arch_delta"] == 7 and unjoined == 0
    rows, _ = se.join_population(reports, arch[:1], meta)
    assert rows[0]["arch_delta_reason"] == "no_arch_row"



@pytest.mark.parametrize("reverse", [False, True])
def test_C17_nonwinning_ticket_without_report_pr_is_unjoined(reverse):
    reports = [report([pr_entry(7, repo="acme/b")], ticket="acme/a#1"),
               report([], ticket="acme/b#2")]
    arch = [arch_ticket([arch_row(7)], ticket="ACME/b#2")]
    rows, unjoined = se.join_population(reports[::-1] if reverse else reports, arch,
                                       {"prs": [meta_row(7, repo="acme/b")]})
    assert unjoined == 1
    assert rows[0]["arch_delta_reason"] == "no_arch_row"

def test_C17_same_integer_pr_twice_on_one_arch_ticket_is_duplicate_pr():
    reports = [report([pr_entry(17)])]
    arch = [arch_ticket([arch_row(17), arch_row(17)])]
    with pytest.raises(ToolError) as exc:
        se.join_population(reports, arch, {"prs": [meta_row(17)]})
    assert exc.value.code == "duplicate_pr"


def test_C17_open_prs_are_not_in_the_population():
    reports = [report([pr_entry(18, state="open", merged_at=None)])]
    rows, unjoined = se.join_population(reports, [], {"prs": []})
    assert rows == [] and unjoined == 0


@pytest.mark.parametrize("status", [["transient"], {"why": "x"}, 7, ""])
def test_C17_non_string_arch_status_is_unknown_and_never_crashes(status):
    reports = [report([pr_entry(22)])]
    arch = [arch_ticket([arch_row(22, arch=None, legacy=None, status=status)])]
    rows, _ = se.join_population(reports, arch, {"prs": [meta_row(22)]})
    assert rows[0]["arch_delta_reason"] == "unknown"
    assert se.summarize(rows)["null_by_reason"]["arch_delta"] == {"unknown": 1}


# M-3: type guards for verdict flags and numbers

@pytest.mark.parametrize("value", ["yes", "true", 1, 0, [True]])
def test_M3_non_bool_verdict_flag_is_unknown(value):
    assert se._flag(value) is None


@pytest.mark.parametrize("value", ["10", True, False, None])
def test_M3_non_number_is_none(value):
    assert se._number(value) is None


def test_M3_bool_additions_make_diff_lines_null():
    reports = [report([pr_entry(23)])]
    meta = {"prs": [{**meta_row(23), "additions": True}]}
    rows, _ = se.join_population(reports, [arch_ticket([arch_row(23)])], meta)
    assert rows[0]["diff_lines"] is None


# L-3: NaN and infinity are not numbers

@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_L3_non_finite_number_is_none(value):
    assert se._number(value) is None
    assert se._number(2.5) == 2.5


def test_C17_diff_lines_are_the_sum_of_additions_and_deletions():
    reports = [report([pr_entry(24)])]
    rows, _ = se.join_population(reports, [arch_ticket([arch_row(24)])], {"prs": [meta_row(24)]})
    assert rows[0]["diff_lines"] == 13


def test_C17_diff_lines_null_when_either_side_is_missing():
    reports = [report([pr_entry(19)])]
    meta = {"prs": [{**meta_row(19), "deletions": None}]}
    rows, _ = se.join_population(reports, [arch_ticket([arch_row(19)])], meta)
    assert rows[0]["diff_lines"] is None
    assert se.summarize(rows)["null_by_reason"]["diff_lines"] == {"pr_meta_null": 1}


@pytest.mark.parametrize("merged_at", ["2026-11-21T00:00:00Z", "2026-11-28T00:00:00Z", "2027-01-01T00:00:00Z"])
def test_C2_shared_reassignment_and_outside_window_are_counted_only(merged_at):
    reports = [report([pr_entry(101, merged_at=merged_at, repo="Acme/Shared")])]
    rows, _ = se.join_population(reports, [], {"prs": [meta_row(101, additions=None, repo="ACME/SHARED")]})
    index = se.load_roster({"schema": se.ROSTER_KIND, "workers": {}, "shared_repos": ["acme/shared"]})
    groups = se.attribute(rows, index, {})
    assert len(groups["shared"]) == 1 and not groups["with"] and not groups["without"]
    assert se.summarize(rows)["null_by_reason"]["diff_lines"] == {"pr_meta_null": 1}


def test_C2_shape_errors_precede_conflict():
    roster = {"schema": se.ROSTER_KIND, "workers": {"w1": {"repos": ["acme/a", "ACME/A", "invalid"]}}}
    with pytest.raises(ToolError) as exc:
        se.load_roster(roster)
    assert exc.value.code == "roster_bad_shape"


def test_C15_invalid_cutover_worker_is_not_echoed():
    with pytest.raises(ToolError) as exc:
        se.load_cutover({"schema": se.CUTOVER_KIND, "workers": {"acme/repo-a": {"skill_from": None}}})
    assert "acme/repo-a" not in exc.value.message

# #235: arch-delta full PR identities

def _i235_data():
    reports = [report([pr_entry(7), pr_entry(7, repo="acme/gadgets")])]
    arch = [arch_ticket([{**arch_row(7, 1, 2), "id": "acme/widgets#7"},
                         {**arch_row(7, 3, 4), "id": "acme/gadgets#7"}])]
    meta = {"prs": [meta_row(7), meta_row(7, repo="acme/gadgets")]}
    return reports, arch, meta


def test_i235_C2_cross_repo_same_number_joins_own_values():
    rows, unjoined = se.join_population(*_i235_data())
    assert {r["pr"]: (r["arch_delta"], r["legacy_delta"]) for r in rows} == {
        "acme/widgets#7": (1, 2), "acme/gadgets#7": (3, 4)}
    assert unjoined == 0


def test_i235_C3_cross_repo_does_not_attach_to_other_ticket_same_number():
    reports = [report([pr_entry(7, repo="acme/gadgets")]), report([pr_entry(7)], ticket="acme/widgets#2")]
    arch = [arch_ticket([{**arch_row(7), "id": "acme/gadgets#7"}])]
    rows, unjoined = se.join_population(reports, arch, {"prs": [meta_row(7), meta_row(7, repo="acme/gadgets")]})
    values = {r["pr"]: r["arch_delta"] for r in rows}
    assert values == {"acme/gadgets#7": 1.5, "acme/widgets#7": None} and unjoined == 0


def test_i235_C4_legacy_cross_repo_is_unjoined():
    reports = [report([pr_entry(7, repo="acme/gadgets")])]
    rows, unjoined = se.join_population(reports, [arch_ticket([arch_row(7)])], {"prs": [meta_row(7, repo="acme/gadgets")]})
    assert rows[0]["arch_delta"] is None and unjoined == 1


def test_i235_C5_mixed_rows_join_independently():
    reports, arch, meta = _i235_data()
    del arch[0]["prs"][0]["id"]
    rows, unjoined = se.join_population(reports, arch, meta)
    assert {r["pr"]: r["arch_delta"] for r in rows} == {"acme/widgets#7": 1, "acme/gadgets#7": 3}
    assert unjoined == 0


def test_i235_C6_mixed_duplicate_and_error_order():
    reports, arch, meta = _i235_data()
    arch[0]["prs"] = [arch[0]["prs"][0], arch_row(7), {**arch_row(8), "id": None}]
    with pytest.raises(ToolError) as exc:
        se.join_population(reports, arch, meta)
    assert exc.value.code == "duplicate_pr"


def test_i235_C7_case_insensitive_join_and_duplicate():
    reports, arch, meta = _i235_data()
    arch[0]["prs"][0]["id"] = "ACME/Widgets#7"
    rows, _ = se.join_population(reports, arch, meta)
    assert next(r for r in rows if r["pr"] == "acme/widgets#7")["arch_delta"] == 1
    arch[0]["prs"][1]["id"] = "acme/widgets#7"
    with pytest.raises(ToolError) as exc:
        se.join_population(reports, arch, meta)
    assert exc.value.code == "duplicate_pr"


@pytest.mark.parametrize("value", [None, 7, "", "#7", "widgets#7", "acme/widgets#007", "acme/widgets#0", "acme/widgets#1234567890", "acme /widgets#7"])
def test_i235_C8_invalid_id(value):
    reports, arch, meta = _i235_data()
    arch[0]["prs"][0]["id"] = value
    with pytest.raises(ToolError) as exc:
        se.join_population(reports, arch, meta)
    assert (exc.value.code, exc.value.message) == ("bad_shape", "arch-delta row id must be owner/repo#n matching pr")


@pytest.mark.parametrize("outside", [False, True])
def test_i235_C9_mismatched_id_even_outside_population(outside):
    reports, arch, meta = _i235_data()
    arch[0]["prs"][0]["id"] = "acme/other#8" if outside else "acme/widgets#8"
    with pytest.raises(ToolError) as exc:
        se.join_population(reports, arch, meta)
    assert (exc.value.code, exc.value.message) == ("bad_shape", "arch-delta row id must be owner/repo#n matching pr")
