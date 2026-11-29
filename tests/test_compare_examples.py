"""#91: docs/examples/weekly-compare is pinned. Each pair of tables is compared again; the bytes must match.

compare.json and compare.md were written by `mcq-report compare`, not by hand. Everything is synthetic.
"""

import json
from pathlib import Path

import pytest

from mcqreport.common import render_json
from mcqreport.compare import compare_tables, render_md

EXAMPLES = Path(__file__).resolve().parent.parent / "docs" / "examples" / "weekly-compare"

# group → (before, after, compare.json, compare.md)
GROUPS = {
    "big": ("before.json", "after.json", "compare.json", "compare.md"),
    "small": ("before-small.json", "after-small.json", "compare-small.json", "compare-small.md"),
}


def load(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def metric(out, name):
    found = [m for m in out["metrics"] if m["name"] == name]
    assert len(found) == 1, name
    return found[0]


@pytest.mark.parametrize("group", sorted(GROUPS))
def test_N91_example_bytes_match_a_fresh_compare(group):
    before, after, json_name, md_name = GROUPS[group]
    out = compare_tables(load(before), load(after))
    assert render_json(out).encode("utf-8") == (EXAMPLES / json_name).read_bytes()
    assert render_md(out).encode("utf-8") == (EXAMPLES / md_name).read_bytes()


def test_N91_big_group_has_enough_rows_and_an_old_table_without_flags():
    before, after = load("before.json"), load("after.json")
    assert len(before["rows"]) >= 20 and len(after["rows"]) >= 20
    assert "flags" not in before
    assert "flags" in after


def test_N91_big_group_ratio_and_distribution_have_deltas_and_one_negative():
    out = compare_tables(load("before.json"), load("after.json"))
    ratio = metric(out, "review_first_pass")
    assert ratio["before"]["den"] >= 20 and ratio["after"]["den"] >= 20
    assert ratio["delta_ratio"] == "-0.1000"
    assert "conclusion" not in ratio
    assert metric(out, "ci_first_green")["delta_ratio"] == "0.0500"
    dist = metric(out, "cycle_seconds_dist")
    assert (dist["delta_median"], dist["delta_p90"]) == (-3000, -4600)
    assert "conclusion" not in dist


def test_N91_big_group_null_count_is_null_delta_not_zero():
    out = compare_tables(load("before.json"), load("after.json"))
    fix = metric(out, "fix_prs_within_7d")
    assert fix["before"] is None
    assert fix["after"] == 10
    assert fix["delta"] is None


def test_N91_big_group_flags_from_old_table_are_null_and_count_when_present():
    out = compare_tables(load("before.json"), load("after.json"))
    for name in ("flags.merged_without_review", "flags.merged_without_ci",
                 "flags.verdict_format_mismatch", "flags_null_prs"):
        m = metric(out, name)
        assert m["before"] is None and m["delta"] is None, name
    assert metric(out, "flags.merged_without_review")["after"] == 1
    assert metric(out, "flags.verdict_format_mismatch")["after"] == 1


def test_N91_big_group_warnings_are_config_digest_and_incomplete_after():
    out = compare_tables(load("before.json"), load("after.json"))
    assert out["warnings"] == ["after_incomplete", "config_digest_differs"]
    md = (EXAMPLES / "compare.md").read_text(encoding="utf-8")
    assert "注意：新舊不可直接比（config_digest_differs）" in md
    assert "注意：週表不完整（after_incomplete）" in md


def test_N91_small_group_sample_insufficient_and_zero_denominator_have_no_delta():
    out = compare_tables(load("before-small.json"), load("after-small.json"))
    ci = metric(out, "ci_first_green")
    assert ci["before"] == {"num": 0, "den": 0}
    assert ci["delta_ratio"] is None and ci["conclusion"] == "sample_insufficient"
    fp = metric(out, "review_first_pass")
    assert fp["delta_ratio"] is None and fp["conclusion"] == "sample_insufficient"
    cyc = metric(out, "cycle_seconds_dist")
    assert cyc["before"]["median"] is None and cyc["after"]["median"] is None
    assert cyc["delta_median"] is None and cyc["delta_p90"] is None
    assert cyc["conclusion"] == "sample_insufficient"


def test_N91_small_group_flags_null_prs_counted_and_warnings_listed():
    out = compare_tables(load("before-small.json"), load("after-small.json"))
    assert metric(out, "flags_null_prs")["after"] == 1
    assert out["warnings"] == ["before_incomplete", "tool_version_differs"]
    md = (EXAMPLES / "compare-small.md").read_text(encoding="utf-8")
    assert "樣本不足，不下結論" in md
    assert "注意：週表不完整（before_incomplete）" in md
    assert "注意：新舊不可直接比（tool_version_differs）" in md
