"""#158: compare output schema_version 2. The metrics list (names and order) is the contract.

The v2 list is pinned here, read back from docs/weekly-compare.md, and compared with what `compare_tables` emits.
"""

import copy
import json
import re
from pathlib import Path

from mcqreport.compare import compare_tables

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "docs" / "examples" / "weekly-compare"
DOC = ROOT / "docs" / "weekly-compare.md"

CI_COLUMNS = ("ci_runner_seconds", "ci_billable_minutes", "ci_jobs_incomplete")

V2_NAMES = (
    "tickets",
    "prs_merged",
    "review_rounds",
    "fix_rounds",
    "unreviewed_merged_prs",
    "prs_without_ci",
    "unparsed_verdict_lines",
    "post_merge_verdicts",
    "first_review_head_stale_prs",
    "fix_prs_within_7d",
    "ci_runner_seconds",
    "ci_billable_minutes",
    "ci_jobs_incomplete",
    "review_first_pass",
    "ci_first_green",
    "review_rounds_dist",
    "cycle_seconds_dist",
    "flags.merged_without_review",
    "flags.merged_without_ci",
    "flags.verdict_format_mismatch",
    "flags_null_prs",
)


def load(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def doc_v2_names():
    """The numbered list under 「v2（21 個，現行）」 in the doc."""
    text = DOC.read_text(encoding="utf-8")
    section = text.split("- **v2（21 個，現行）**", 1)[1].split("- **v1", 1)[0]
    return tuple(re.findall(r"^  \d+\. `([^`]+)`$", section, flags=re.MULTILINE))


def doc_v1_line():
    text = DOC.read_text(encoding="utf-8")
    return next(line for line in text.splitlines() if line.startswith("- **v1（18 個"))


def test_N158_a_v2_metric_names_and_order_match_the_doc_and_the_program():
    out = compare_tables(load("before.json"), load("after.json"))
    assert out["schema_version"] == 2
    assert tuple(m["name"] for m in out["metrics"]) == V2_NAMES
    assert doc_v2_names() == V2_NAMES


def test_N158_b_output_schema_version_is_2_for_both_examples():
    for before, after in (("before.json", "after.json"), ("before-small.json", "after-small.json")):
        assert compare_tables(load(before), load(after))["schema_version"] == 2


def test_N158_c_v1_and_v2_input_tables_both_compare_and_output_2():
    for version in (1, 2):
        before, after = load("before.json"), load("after.json")
        before["schema_version"] = after["schema_version"] = version
        out = compare_tables(before, after)
        assert out["schema_version"] == 2
        assert out["before"]["schema_version"] == version
        assert out["after"]["schema_version"] == version
        assert tuple(m["name"] for m in out["metrics"]) == V2_NAMES


def test_N158_d_doc_v1_list_is_v2_minus_the_three_ci_columns():
    v1 = tuple(name for name in doc_v2_names() if name not in CI_COLUMNS)
    assert len(v1) == 18
    line = doc_v1_line()
    assert "18 個" in line
    named = tuple(re.findall(r"`([^`]+)`", line.split("：", 1)[1]))
    assert named == CI_COLUMNS
    assert len(doc_v2_names()) - len(CI_COLUMNS) == len(v1)
