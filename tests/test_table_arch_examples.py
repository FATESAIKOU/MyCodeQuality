"""#156 PR-3 (C-8, C-9): `mcq-report table --arch-delta`, and compare's boundary with the new keys.

docs/examples/weekly-table/arch/ is synthetic (acme/widgets). Its table is produced by the CLI, not written by hand;
test_table_examples.py keeps the no-flag golden files, this file keeps the --arch-delta example and its checks.
"""

import copy
import json
from pathlib import Path

import pytest

from mcqreport import cli
from mcqreport.common import ToolError, read_json_file
from mcqreport.compare import compare_tables
from mcqreport.table import (
    ARCH_DELTA_KEYS,
    ARCH_DELTA_KIND,
    ARCH_DELTA_SCHEMA_VERSION,
    CODE_QUALITY_KEYS,
    _exact_sum,
    build_table,
    render_md,
)
from mcqweekly.collect_arch_delta import DELTA_KIND, DELTA_SCHEMA_VERSION
from qmetrics.code_quality import combine
from test_collect_arch_delta import _formula, _out, _run, _single_pr_work

ARCH = Path(__file__).resolve().parent.parent / "docs" / "examples" / "weekly-table" / "arch"
WINDOW = {"from": "2026-11-21T00:00:00Z", "to": "2026-11-28T00:00:00Z"}
CQ_SUMMARY_KEYS = {
    "code_quality_delta", "code_quality_delta_null_rows", "arch_delta_sum", "legacy_delta_sum",
    "arch_unavailable_by_reason",
}
# the 13 columns of the table without --arch-delta (docs/weekly-table.md §1.3); code_quality is appended after them
MD_HEADER = (
    "| 單 | 模型 | 角色 | 成本 | 審查輪數 | 一次過 | CI 首綠 | 未審先合 | 無 CI 合併 | 首審過期（Q-8） | 7 天內修正（Q-9） | CI 秒 | CI 計費分 |"
)
# compare's metric names (C-9): the list is pinned here, so adding a metric to compare turns this red
EXPECTED_COMPARE_METRICS = [
    "tickets", "prs_merged", "review_rounds", "fix_rounds", "unreviewed_merged_prs", "prs_without_ci",
    "unparsed_verdict_lines", "post_merge_verdicts", "first_review_head_stale_prs", "fix_prs_within_7d",
    "ci_runner_seconds", "ci_billable_minutes", "ci_jobs_incomplete", "review_first_pass", "ci_first_green",
    "review_rounds_dist", "cycle_seconds_dist", "flags.merged_without_review", "flags.merged_without_ci",
    "flags.verdict_format_mismatch", "flags_null_prs",
]
# the PR-level reasons the example's rows carry (a missing dimension's reason; the other one is None)
PR_REASONS = {321: (None, "no_modules"), 331: ("fetch_failed", "fetch_failed")}


def _reports():
    return [read_json_file(str(p), p.name) for p in sorted((ARCH / "reports").glob("*.json"))]


def _arch():
    return read_json_file(str(ARCH / "arch-delta.json"), "arch-delta.json")


def _by_ticket(table, ticket):
    return [row for row in table["rows"] if row["ticket"] == ticket][0]


def test_C8_example_bytes_match_a_fresh_cli_run(tmp_path):
    out, md = tmp_path / "table.json", tmp_path / "table.md"
    rc = cli.main([
        "table", "--reports", str(ARCH / "reports"), "--from", WINDOW["from"], "--to", WINDOW["to"],
        "--arch-delta", str(ARCH / "arch-delta.json"), "--out", str(out), "--md", str(md),
    ])
    assert rc == 0
    assert out.read_bytes() == (ARCH / "table.json").read_bytes()
    assert md.read_bytes() == (ARCH / "table.md").read_bytes()


def test_C8_example_code_quality_is_what_combine_gives():
    """The fixture's numbers are the F3 combine of its PR rows (not hand-typed guesses)."""
    arch = _arch()
    constants = {"weights": arch["formula"]["weights"], "scales": arch["formula"]["scales"],
                 "scale_floors": arch["formula"]["scale_floors"], "k": arch["formula"]["k"]}
    for item in arch["tickets"]:
        rows = []
        for pr in item["prs"]:
            legacy_reason, arch_reason = PR_REASONS.get(pr["pr"], (None, None))
            rows.append({
                "status": pr["status"], "legacy_delta": pr["legacy_delta"], "arch_delta": pr["arch_delta"],
                "legacy_reason": legacy_reason, "arch_reason": arch_reason,
            })
        result = combine(rows, constants)
        assert result["status"] == item["status"], item["ticket"]
        if item["code_quality"] is None:
            assert result["code_quality"] is None, item["ticket"]
            continue
        cq = result["code_quality"]
        assert round(cq["delta"], 2) == item["code_quality"]["delta"], item["ticket"]
        assert cq["arch_status"] == item["code_quality"]["arch_status"], item["ticket"]


def test_C8_without_the_flag_there_are_no_new_keys_or_columns():
    table = build_table(_reports(), WINDOW)
    assert "formula" not in table
    assert all("code_quality" not in row for row in table["rows"])
    assert not (CQ_SUMMARY_KEYS & set(table["summary"]))
    header = render_md(table).splitlines()[4]
    assert header == MD_HEADER


def test_C8_with_the_flag_every_row_has_code_quality_and_the_summary_has_five_keys():
    table = build_table(_reports(), WINDOW, arch_delta=_arch())
    assert table["schema_version"] == 2
    assert table["formula"] == _arch()["formula"]
    assert all("code_quality" in row for row in table["rows"])
    assert CQ_SUMMARY_KEYS <= set(table["summary"])
    assert _by_ticket(table, "acme/widgets#204")["code_quality"] is None
    assert _by_ticket(table, "acme/widgets#203")["code_quality"] is None


def test_C8_md_adds_the_code_quality_column_and_keeps_the_others():
    md = render_md(build_table(_reports(), WINDOW, arch_delta=_arch())).splitlines()
    assert md[4] == MD_HEADER[:-2] + " | code_quality |"
    assert md[5] == "| --- " * 13 + "| --- |"


def test_C8_arch_status_not_ok_is_annotated_and_counted():
    table = build_table(_reports(), WINDOW, arch_delta=_arch())
    assert _by_ticket(table, "acme/widgets#202")["code_quality"]["arch_status"] == "no_modules"
    assert table["summary"]["arch_unavailable_by_reason"] == {"no_modules": 1}
    md = render_md(table)
    assert "| -1.5 [arch0:no_modules] |" in md
    assert "> 架構項 0（算不出，貢獻 0）：no_modules 1 列。" in md


def test_C8_flags_are_annotated_in_the_md_cell():
    md = render_md(build_table(_reports(), WINDOW, arch_delta=_arch()))
    assert "| 1.01 [rebase_unchecked] |" in md


def test_C8_summary_nulls_and_sums_follow_the_contract():
    table = build_table(_reports(), WINDOW, arch_delta=_arch())
    s = table["summary"]
    assert s["code_quality_delta"] == -0.49
    assert s["code_quality_delta_null_rows"] == 2
    assert s["arch_delta_sum"] == 0.8125
    assert s["legacy_delta_sum"] == -0.6


def test_C8_sums_are_decimal_exact_and_never_negative_zero():
    arch = _arch()
    arch["tickets"] = [
        {"ticket": "acme/widgets#1", "status": "ok",
         "code_quality": {"delta": 0.1, "legacy_delta": 0.1, "arch_delta": 0.1, "arch_status": "ok"}, "prs": []},
        {"ticket": "acme/widgets#2", "status": "ok",
         "code_quality": {"delta": 0.2, "legacy_delta": 0.2, "arch_delta": 0.2, "arch_status": "ok"}, "prs": []},
        {"ticket": "acme/widgets#3", "status": "ok",
         "code_quality": {"delta": -0.3, "legacy_delta": -0.3, "arch_delta": -0.3, "arch_status": "ok"}, "prs": []},
    ]
    reports = [{"kind": "taskquality-report", "schema_version": 2, "ticket": f"acme/widgets#{n}", "status": "ok"}
               for n in (1, 2, 3)]
    s = build_table(reports, WINDOW, arch_delta=arch)["summary"]
    # a float sum would give 0.30000000000000004 here
    assert s["code_quality_delta"] == 0.0 and repr(s["code_quality_delta"]) == "0.0"
    assert repr(s["legacy_delta_sum"]) == "0.0"
    assert repr(s["arch_delta_sum"]) == "0.0"


def test_C8_the_sum_is_decimal_not_a_float_sum():
    """A written value may carry more decimals than the column's places (a hand-edited or foreign arch-delta).

    `_exact_sum` rounds the decimal sum; these are cases where a float sum lands on the other side of the boundary:
    0.015 at 2 places is 0.02 half-up, `round(sum(...), 2)` gives 0.01 (0.015 is held just below the boundary).
    """
    assert _exact_sum([0.015], 2) == 0.02
    assert _exact_sum([0.00015], 4) == 0.0002
    # 0.005 + 0.015 + 0.025 is 0.045 in decimals, and half-up at 2 places is 0.05. The float 0.045 sits just below
    # the decimal 0.045, so a float implementation (round(sum(values), 2)) gives 0.04 here.
    assert _exact_sum([0.005, 0.015, 0.025], 2) == 0.05


def test_C8_the_sum_rounds_half_up_not_half_even():
    """0.125 at 2 places is 0.13 half-up; half-even would give 0.12. 0.045 is the same boundary at the next digit."""
    assert _exact_sum([0.125], 2) == 0.13
    assert _exact_sum([0.045], 2) == 0.05


def test_C8_a_negative_zero_sum_is_written_as_positive_zero():
    """-0.001 rounds to zero at 2 places; the sign must not survive into the JSON (`-0.0`)."""
    value = _exact_sum([-0.001], 2)
    assert value == 0.0
    assert repr(value) == "0.0"


def test_C8_a_row_whose_rounded_sum_is_negative_zero_gives_zero():
    arch = _arch()
    arch["tickets"] = [{
        "ticket": "acme/widgets#1", "status": "ok", "prs": [],
        "code_quality": {"delta": -0.00001, "legacy_delta": -0.00001, "arch_delta": -0.00001, "arch_status": "ok"},
    }]
    reports = [{"kind": "taskquality-report", "schema_version": 2, "ticket": "acme/widgets#1", "status": "ok"}]
    s = build_table(reports, WINDOW, arch_delta=arch)["summary"]
    assert repr(s["code_quality_delta"]) == "0.0"
    assert repr(s["legacy_delta_sum"]) == "0.0"
    assert repr(s["arch_delta_sum"]) == "0.0"


def test_C8_two_arch_entries_for_one_ticket_are_rejected():
    """A duplicated ticket would silently drop one entry (§5.3: one entry per ticket)."""
    arch = copy.deepcopy(_arch())
    arch["tickets"][1]["ticket"] = arch["tickets"][0]["ticket"]
    with pytest.raises(ToolError) as err:
        build_table(_reports(), WINDOW, arch_delta=arch)
    assert err.value.code == "duplicate_ticket"


def test_C8_the_reader_key_sets_are_the_keys_collect_arch_delta_writes(tmp_path):
    """ARCH_DELTA_KEYS / CODE_QUALITY_KEYS are reader-side copies; a key added or dropped on either side turns this red."""
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, fake, _formula(tmp_path)) == 0
    written = _out(work)
    assert set(written) == ARCH_DELTA_KEYS
    qualities = [item["code_quality"] for item in written["tickets"] if item["code_quality"] is not None]
    assert qualities  # a null-only run would make the second check vacuous
    assert {frozenset(cq) for cq in qualities} == {CODE_QUALITY_KEYS}
    # the frozen example comes from the same command, so it has the same keys
    assert set(_arch()) == ARCH_DELTA_KEYS
    assert {frozenset(item["code_quality"]) for item in _arch()["tickets"] if item["code_quality"] is not None} == {
        CODE_QUALITY_KEYS
    }


def test_C8_null_rows_are_not_summed_into_the_totals():
    arch = _arch()
    arch["tickets"][0]["code_quality"] = None
    arch["tickets"][0]["status"] = "partial"
    s = build_table(_reports(), WINDOW, arch_delta=arch)["summary"]
    assert s["code_quality_delta_null_rows"] == 3
    assert s["code_quality_delta"] == -1.5
    assert s["legacy_delta_sum"] == -0.9
    assert s["arch_delta_sum"] is None


def test_C8_no_row_with_a_value_gives_null_sums():
    arch = _arch()
    for item in arch["tickets"]:
        item["code_quality"] = None
    s = build_table(_reports(), WINDOW, arch_delta=arch)["summary"]
    assert s["code_quality_delta"] is None
    assert s["legacy_delta_sum"] is None
    assert s["arch_delta_sum"] is None
    assert s["code_quality_delta_null_rows"] == 4


def test_C8_window_mismatch_is_exit_2_and_writes_nothing(tmp_path, capsys):
    other = dict(WINDOW, to="2026-12-05T00:00:00Z")
    out, md = tmp_path / "table.json", tmp_path / "table.md"
    rc = cli.main([
        "table", "--reports", str(ARCH / "reports"), "--from", WINDOW["from"], "--to", other["to"],
        "--arch-delta", str(ARCH / "arch-delta.json"), "--out", str(out), "--md", str(md),
    ])
    assert rc == 2
    assert "window_mismatch" in capsys.readouterr().err
    assert not out.exists() and not md.exists()


def test_C8_window_mismatch_at_the_start_is_also_exit_2(tmp_path):
    with pytest.raises(ToolError) as err:
        build_table(_reports(), dict(WINDOW, **{"from": "2026-11-14T00:00:00Z"}), arch_delta=_arch())
    assert err.value.code == "window_mismatch"


@pytest.mark.parametrize("mutate", [
    lambda a: a.update(kind="mcq-weekly-table"),
    lambda a: a.update(schema_version=2),
    lambda a: a.update(schema_version=True),
    lambda a: a.update(extra=1),
    lambda a: a.pop("summary"),
    lambda a: a["tickets"][0]["code_quality"].update(arch_status="no_modules"),
    lambda a: a["tickets"][0]["code_quality"].update(delta=float("nan")),
    lambda a: a["tickets"][0].update(code_quality={"delta": 1.0}),
])
def test_C8_bad_arch_delta_is_rejected(mutate):
    arch = copy.deepcopy(_arch())
    mutate(arch)
    with pytest.raises(ToolError) as err:
        build_table(_reports(), WINDOW, arch_delta=arch)
    assert err.value.code in {"bad_arch_delta", "window_mismatch", "bad_time"}


def test_C8_the_writer_constants_match_the_reader_constants():
    assert ARCH_DELTA_KIND == DELTA_KIND == "mcq-task-arch-delta"
    assert ARCH_DELTA_SCHEMA_VERSION == DELTA_SCHEMA_VERSION == 1


def test_C9_compare_does_not_read_the_new_keys():
    plain = build_table(_reports(), WINDOW)
    with_cq = build_table(_reports(), WINDOW, arch_delta=_arch())
    out = compare_tables(plain, with_cq)
    assert [m["name"] for m in out["metrics"]] == EXPECTED_COMPARE_METRICS
    # same reports, so the same numbers: the new keys change nothing compare reads
    assert out["metrics"] == compare_tables(plain, plain)["metrics"]
    assert "code_quality" not in json.dumps(out)
    assert "formula" not in json.dumps(out)


def test_C9_compare_accepts_two_tables_with_the_new_keys():
    with_cq = build_table(_reports(), WINDOW, arch_delta=_arch())
    out = compare_tables(with_cq, with_cq)
    assert [m["name"] for m in out["metrics"]] == EXPECTED_COMPARE_METRICS
