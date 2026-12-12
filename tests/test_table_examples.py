"""#97: docs/examples/weekly-table is pinned. Each example is produced again by running
`mcqweekly.collect` with a fake gh and synthetic artifacts; the bytes must match the files.

Everything in the examples is synthetic (`acme/widgets`).
"""

import json

import pytest

import mcqreport
from weekly_table_examples import EXAMPLES, GROUPS, REPO, build_examples

TABLE_KEYS = {
    "kind", "schema_version", "tool_version", "window", "incomplete", "incomplete_reasons",
    "rows", "summary", "flags", "failed_tickets", "provisional_tickets", "notes",
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return build_examples(tmp_path_factory.mktemp("weekly-table-examples"))


def load(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("group", sorted(GROUPS))
def test_N97_example_bytes_match_a_fresh_collect(group, built):
    json_name, md_name, expected_exit = GROUPS[group]
    assert built[group]["exit"] == expected_exit
    for name in (json_name, md_name):
        assert built[group]["files"][name] == (EXAMPLES / name).read_bytes(), name


@pytest.mark.parametrize("name", ["table.json", "table-small.json"])
def test_N97_top_level_keys_and_versions(name):
    table = load(name)
    assert set(table) == TABLE_KEYS
    assert table["kind"] == "mcq-weekly-table"
    assert table["schema_version"] == 2
    assert table["tool_version"] == mcqreport.__version__
    assert table["window"] == {"from": "2026-11-21T00:00:00Z", "to": "2026-11-28T00:00:00Z"}
    assert all(row["tool_version"] == "0.11.0" for row in table["rows"])


def test_N97_big_example_is_incomplete_with_a_failed_ticket_and_a_provisional():
    table = load("table.json")
    assert [row["ticket"] for row in table["rows"]] == [f"{REPO}#101", f"{REPO}#102", f"{REPO}#103"]
    assert table["incomplete"] is True
    assert table["failed_tickets"] == [{"ticket": f"{REPO}#104", "stage": "verify", "code": "file_sha256"}]
    assert table["incomplete_reasons"] == [
        {"ticket": f"{REPO}#104", "reason": "verify:file_sha256"},
        {"ticket": f"{REPO}#105", "reason": "no_artifact"},
    ]
    assert table["provisional_tickets"] == 1
    assert table["notes"] == [
        "1 ticket with artifacts were outside the c/d population and skipped",
        "cross-repo PRs are not counted (search_repos = own repo)",
        "tickets closed before workflow adoption have no artifact",
    ]
    assert all(row["closed_at"] == "2026-11-22T10:00:00Z" for row in table["rows"])


def test_N97_big_example_has_a_null_review_metric_from_the_whitelist_guard():
    table = load("table.json")
    guarded = [row for row in table["rows"] if row["ticket"] == f"{REPO}#103"][0]
    assert guarded["review_first_pass"] is None
    assert guarded["fix_rounds"] is None
    assert guarded["first_review_head_stale_prs"] is None
    assert guarded["unparsed_verdict_lines"] == 1
    assert table["summary"]["review_first_pass"] == {"num": 1, "den": 2, "null_rows": 1, "sample_sufficient": False}
    assert table["flags"]["verdict_format_mismatch"] == [
        {"ticket": f"{REPO}#103", "pr": f"{REPO}#1003", "state": "merged", "lines": 1}
    ]
    md = (EXAMPLES / "table.md").read_text(encoding="utf-8")
    assert f"| {REPO}#103 | — | — | — | 0 | — | 1/1 |" in md
    assert md.rstrip("\n").endswith("> 不完整：2 項（見 table.json 的 incomplete_reasons）")


def test_N97_small_example_is_complete_and_short():
    table = load("table-small.json")
    assert [row["ticket"] for row in table["rows"]] == [f"{REPO}#201", f"{REPO}#202"]
    assert table["incomplete"] is False
    assert table["incomplete_reasons"] == []
    assert table["failed_tickets"] == []
    assert table["provisional_tickets"] == 1
    assert table["notes"] == ["cross-repo PRs are not counted (search_repos = own repo)"]
    md = (EXAMPLES / "table-small.md").read_text(encoding="utf-8")
    assert "不完整" not in md


@pytest.mark.parametrize("name", ["table.json", "table-small.json"])
def test_N97_examples_hold_only_synthetic_tickets(name):
    table = load(name)
    assert {row["ticket"].split("#")[0] for row in table["rows"]} == {REPO}
    assert all(row["ticket"].startswith(f"{REPO}#") for row in table["rows"])
    assert all(f["ticket"].startswith(f"{REPO}#") for f in table["failed_tickets"])
    assert all(r["ticket"].startswith(f"{REPO}#") for r in table["incomplete_reasons"] if "ticket" in r)
