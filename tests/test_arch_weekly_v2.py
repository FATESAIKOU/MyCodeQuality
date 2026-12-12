"""#174 PR-2: arch-weekly schema v2 (one row per (repo, target)). Contracts C-1..C-17 of design §4.

Synthetic only: tmp_path artifacts, no network. C-10 lives in tests/test_names_code_target.py.
"""

import json
from pathlib import Path

import pytest

from arch_golden_fixture import REV40, SHA40_A, TARGET, make_qmetrics, write_scenario
from mcqreport.arch_weekly import (
    SCHEMA_VERSION,
    _row_sort_key,
    build_arch_weekly,
    compute_delta,
    load_prev_report,
    parse_iso_week,
    render_md,
)
from mcqreport.cli import main as cli_main
from mcqreport.common import ToolError, render_json
from mcqreport.index import build_index
from mcqreport.names import code_name, code_target
from mcqweekly.collect_code import _compute_exit_code
from test_weekly_collect_code import _run_cli
from test_weekly_collect_code_targets import _e2e
from mcqreport.arch_weekly import load_manifest

GOLDEN = Path(__file__).resolve().parent / "golden"
R = "acme/widgets"
W48 = "2026-W48"
W49 = "2026-W49"
SUMMARY_KEYS = (
    "total_repos", "total_rows", "scored_rows", "null_rows", "null_by_reason", "comparable_deltas",
    "mean_score", "min_score", "max_score", "incomplete", "dropped_targets",
)


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def _art(arts: Path, rel: str, repo: str, name: str, committed: str, score, index_target: str | None = None, drop_target: bool = False, qm: dict | None = None, null_target: bool = False) -> dict:
    """One artifact. The index target defaults to the name's target so the name/index check passes."""
    sub = arts / rel
    qm_path = sub / "qmetrics-repo.json"
    _write_json(qm_path, qm if qm is not None else make_qmetrics(score))
    if index_target is None:
        index_target = code_target(repo, name) or TARGET
    idx = build_index(
        "code", repo=repo, qmetrics_ref=SHA40_A, python_version="3.12",
        file_paths=[str(qm_path)], rev=REV40, target=index_target,
    )
    if drop_target:
        idx.pop("target")
    if null_target:  # #174 PM ruling 5: index.json target null is treated as not present
        idx["target"] = None
    _write_json(sub / "index.json", idx)
    return {
        "repo": repo,
        "artifact_name": name,
        "committed_at": committed,
        "artifact_created_at": committed[:-3] + "05Z",
        "path": rel,
    }


def _cname(target: str, committed: str, repo: str = R) -> str:
    return code_name(repo, target, committed, REV40)


def _run(tmp: Path, entries_fn, week: str, prev: Path | None = None, repos=(R,)):
    """entries_fn(arts) -> manifest entries. Returns (doc, md_text)."""
    arts = tmp / "arts"
    entries = entries_fn(arts)
    _write_json(arts / "artifacts.json", {"kind": "mcq-code-artifacts", "schema_version": 1, "artifacts": entries})
    repos_p = tmp / "repos.json"
    _write_json(repos_p, {"kind": "mcq-weekly-repos", "schema_version": 1, "repos": list(repos)})
    out, md = tmp / "out.json", tmp / "out.md"
    args = ["arch-weekly", "--repos", str(repos_p), "--week", week, "--artifacts", str(arts), "--out", str(out), "--md", str(md)]
    if prev is not None:
        args += ["--prev", str(prev)]
    assert cli_main(args) == 0
    return json.loads(out.read_text(encoding="utf-8")), md.read_text(encoding="utf-8")


def _rows(doc) -> dict:
    return {(r["repo"], r["target"]): r for r in doc["repos"]}


W48_DAY = "2026-11-25T10:00:00Z"
W49_DAY1 = "2026-12-02T10:00:00Z"
W49_DAY2 = "2026-12-03T10:00:00Z"


# C-1: one row per (repo, target); order (repo.lower(), target); committed_at order does not drop a row
def test_c1_two_targets_two_rows_ordered_and_commit_order_free(tmp_path):
    def specs_a(arts):
        return [
            _art(arts, "c", R, _cname("core", W49_DAY1), W49_DAY1, 80.0),
            _art(arts, "p", R, _cname("plugins", W49_DAY2), W49_DAY2, 60.0),
        ]

    def specs_b(arts):  # same artifacts, committed times swapped between the two targets
        return [
            _art(arts, "c", R, _cname("core", W49_DAY2), W49_DAY2, 80.0),
            _art(arts, "p", R, _cname("plugins", W49_DAY1), W49_DAY1, 60.0),
        ]

    doc_a, _ = _run(tmp_path / "a", specs_a, W49)
    doc_b, _ = _run(tmp_path / "b", specs_b, W49)
    assert [(r["repo"], r["target"]) for r in doc_a["repos"]] == [(R, "core"), (R, "plugins")]
    assert [(r["target"], r["status"], r["score"]) for r in doc_a["repos"]] == [
        (r["target"], r["status"], r["score"]) for r in doc_b["repos"]
    ]


# C-2: two-week comparable per target; prev matched on (repo, target); committed order does not change rows
def test_c2_multi_target_comparable_per_target_and_commit_order_free(tmp_path):
    def w48(arts):
        return [
            _art(arts, "c48", R, _cname("core", W48_DAY), W48_DAY, 70.0),
            _art(arts, "p48", R, _cname("plugins", W48_DAY), W48_DAY, 50.0),
        ]

    prev_doc, _ = _run(tmp_path / "prev", w48, W48)
    prev_p = tmp_path / "prev.json"
    _write_json(prev_p, prev_doc)

    def w49(arts):
        return [
            _art(arts, "c", R, _cname("core", W49_DAY1), W49_DAY1, 80.0),
            _art(arts, "p", R, _cname("plugins", W49_DAY2), W49_DAY2, 60.0),
        ]

    def w49_swapped(arts):
        return [
            _art(arts, "c", R, _cname("core", W49_DAY2), W49_DAY2, 80.0),
            _art(arts, "p", R, _cname("plugins", W49_DAY1), W49_DAY1, 60.0),
        ]

    doc, _ = _run(tmp_path / "cur", w49, W49, prev=prev_p)
    doc_s, _ = _run(tmp_path / "cur_s", w49_swapped, W49, prev=prev_p)
    rows = _rows(doc)
    assert rows[(R, "core")]["delta_status"] == "comparable"
    assert rows[(R, "core")]["delta_vs_prev_week"] == 10.0
    assert rows[(R, "plugins")]["delta_status"] == "comparable"
    assert rows[(R, "plugins")]["delta_vs_prev_week"] == 10.0
    strip = lambda d: [(r["target"], r["score"], r["prev_week_score"], r["delta_status"]) for r in d["repos"]]  # noqa: E731
    assert strip(doc) == strip(doc_s)


# C-3: previous week has only plugins, this week only core -> core is missing_prev_week (never plugins' score)
def test_c3_other_targets_prev_score_is_never_borrowed(tmp_path):
    def w48(arts):
        return [_art(arts, "p48", R, _cname("plugins", W48_DAY), W48_DAY, 50.0)]

    prev_doc, _ = _run(tmp_path / "prev", w48, W48)
    prev_p = tmp_path / "prev.json"
    _write_json(prev_p, prev_doc)

    def w49(arts):
        return [_art(arts, "c", R, _cname("core", W49_DAY1), W49_DAY1, 80.0)]

    doc, _ = _run(tmp_path / "cur", w49, W49, prev=prev_p)
    core = _rows(doc)[(R, "core")]
    assert core["delta_status"] == "missing_prev_week"
    assert core["prev_week_score"] is None
    assert core["delta_vs_prev_week"] is None


# C-4: same (repo, target) with several candidates -> the select_repo_artifact rule still picks one
def test_c4_same_target_still_picks_one_by_committed_at(tmp_path):
    def specs(arts):
        return [
            _art(arts, "old", R, _cname("core", W49_DAY1), W49_DAY1, 60.0),
            _art(arts, "new", R, _cname("core", W49_DAY2), W49_DAY2, 90.0),
        ]

    doc, _ = _run(tmp_path, specs, W49)
    assert [(r["target"], r["score"]) for r in doc["repos"]] == [("core", 90.0)]


# C-5: no candidate -> one target-null missing_artifact row; unparseable name -> target-null group
def test_c5_repo_absent_is_target_null_missing_and_unparseable_name_is_target_null(tmp_path):
    def specs(arts):
        return [
            _art(arts, "n", R, "plain-name", W49_DAY1, 80.0),
        ]

    doc, _ = _run(tmp_path, specs, W49, repos=(R, "acme/gone"))
    rows = _rows(doc)
    assert rows[(R, None)]["status"] == "ok"
    assert rows[("acme/gone", None)]["status"] == "missing_artifact"
    assert [k for k in rows if k[0] == "acme/gone"] == [("acme/gone", None)]


# C-6: index.json target disagrees with the name -> invalid_artifact; index without target key -> not affected
def test_c6_index_target_mismatch_is_invalid_and_missing_key_is_ignored(tmp_path):
    def specs(arts):
        return [
            _art(arts, "bad", R, _cname("core", W49_DAY1), W49_DAY1, 80.0, index_target="plugins"),
            _art(arts, "nokey", "acme/other", _cname("core", W49_DAY1, "acme/other"), W49_DAY1, 70.0, drop_target=True),
            _art(arts, "nullkey", "acme/third", _cname("core", W49_DAY1, "acme/third"), W49_DAY1, 60.0, null_target=True),
        ]

    doc, _ = _run(tmp_path, specs, W49, repos=(R, "acme/other", "acme/third"))
    rows = _rows(doc)
    assert rows[(R, "core")]["status"] == "invalid_artifact"
    assert rows[(R, "core")]["null_reason"] == "invalid_artifact"
    assert rows[("acme/other", "core")]["status"] == "ok"
    assert rows[("acme/third", "core")]["status"] == "ok"  # null index target: nothing to contradict


# C-7: single target: v2 with target removed, summary renamed back, schema 1 == the v1 golden, byte for byte
def _project_v1(doc: dict) -> dict:
    out = json.loads(json.dumps(doc))
    out.pop("migration", None)
    out["schema_version"] = 1
    for row in out["repos"]:
        row.pop("target")
    s = out["summary"]
    s["total_repos"] = s.pop("total_rows")
    s["scored_repos"] = s.pop("scored_rows")
    s["null_repos"] = s.pop("null_rows")
    s.pop("dropped_targets")
    return out


def test_c7_single_target_projection_equals_v1_golden(tmp_path):
    repos48, arts48 = write_scenario(tmp_path / "w48", W48, TARGET)
    out48 = tmp_path / "w48.json"
    assert cli_main(["arch-weekly", "--repos", str(repos48), "--week", W48, "--artifacts", str(arts48), "--out", str(out48)]) == 0
    got48 = render_json(_project_v1(json.loads(out48.read_text(encoding="utf-8"))))
    assert got48.encode("utf-8") == (GOLDEN / "arch_weekly_v1_w48.json").read_bytes()

    repos49, arts49 = write_scenario(tmp_path / "w49", W49, TARGET)
    out49 = tmp_path / "w49.json"
    v1_prev = GOLDEN / "arch_weekly_v1_w48.json"
    assert cli_main(["arch-weekly", "--repos", str(repos49), "--week", W49, "--artifacts", str(arts49), "--out", str(out49), "--prev", str(v1_prev)]) == 0
    doc49 = json.loads(out49.read_text(encoding="utf-8"))
    assert "migration" in doc49  # migration week is marked in the real output
    got49 = render_json(_project_v1(doc49))
    assert got49.encode("utf-8") == (GOLDEN / "arch_weekly_v1_w49_prev_w48.json").read_bytes()


# C-8: schema_version 2 and the summary key list is locked
def test_c8_schema_version_and_summary_keys_locked(tmp_path):
    assert SCHEMA_VERSION == 2
    report = build_arch_weekly([R], [], parse_iso_week(W49))
    assert report["schema_version"] == 2
    assert tuple(report["summary"]) == SUMMARY_KEYS


# C-9: --prev v1 derives target from provenance.artifact_name: same target comparable, other target missing_prev_week
def test_c9_v1_prev_target_recovered_from_provenance(tmp_path):
    A = "acme/a"  # golden v1 W48 acme/a is target main with score 70

    def main_w49(arts):
        return [_art(arts, "m", A, _cname("main", W49_DAY1, A), W49_DAY1, 80.0)]

    doc, _ = _run(tmp_path / "same", main_w49, W49, prev=GOLDEN / "arch_weekly_v1_w48.json", repos=(A,))
    row = _rows(doc)[(A, "main")]
    assert row["delta_status"] == "comparable"
    assert row["delta_vs_prev_week"] == 10.0

    def core_w49(arts):
        return [_art(arts, "c", A, _cname("core", W49_DAY1, A), W49_DAY1, 80.0)]

    doc2, _ = _run(tmp_path / "other", core_w49, W49, prev=GOLDEN / "arch_weekly_v1_w48.json", repos=(A,))
    assert _rows(doc2)[(A, "core")]["delta_status"] == "missing_prev_week"


def test_c9_v1_prev_provenance_null_row_is_target_null_key(tmp_path):
    prev = tmp_path / "prev.json"
    _write_json(prev, {
        "kind": "mcq-arch-weekly", "schema_version": 1,
        "window": {"iso_week": W48, "from": "2026-11-23T00:00:00Z", "to": "2026-11-30T00:00:00Z"},
        "repos": [{"repo": R, "status": "invalid_artifact", "score": None, "raw_score": None,
                   "components": None, "weights": None, "provenance": None}],
    })

    def specs(arts):
        return [_art(arts, "n", R, "plain-name", W49_DAY1, None)]

    doc, _ = _run(tmp_path / "cur", specs, W49, prev=prev)
    row = _rows(doc)[(R, None)]
    assert row["delta_reason"] == ["curr_score_null", "prev_score_null"]


def test_c9_prev_schema_and_shape_are_checked(tmp_path):
    base = {"kind": "mcq-arch-weekly", "window": {"iso_week": W48, "from": "a", "to": "b"}}
    p = tmp_path / "p.json"
    for sv in (3, True, None):
        doc = dict(base, repos=[], **({} if sv is None else {"schema_version": sv}))
        _write_json(p, doc)
        with pytest.raises(ToolError) as exc:
            load_prev_report(str(p), W48)
        assert exc.value.code == "bad_prev_report"
    # schema 2 rows must carry a target key (string or null)
    _write_json(p, dict(base, schema_version=2, repos=[{"repo": R, "status": "ok", "score": 80.0, "raw_score": 80.0,
                                                          "components": None, "weights": None, "provenance": None}]))
    with pytest.raises(ToolError) as exc:
        load_prev_report(str(p), W48)
    assert exc.value.code == "bad_prev_report"


# C-11: Markdown header has a Target column; Worst Modules heading names the target
def test_c11_markdown_target_column_and_worst_heading(tmp_path):
    worst = [{"path": "m.py", "score": 60.0, "reasons": ["lcom4"], "lcom4_max": 3, "fan_out": 2, "complex_functions": 1}]

    def specs(arts):
        return [_art(arts, "c", R, _cname("core", W49_DAY1), W49_DAY1, 80.0, qm=make_qmetrics(80.0, worst_modules=worst))]

    doc, md = _run(tmp_path, specs, W49)
    header = [line for line in md.splitlines() if line.startswith("| Repo |")][0]
    assert header.endswith("| Target |")
    assert f"### {R} / core" in md
    assert "- Rows: 1/1 scored (repos: 1)" in md


# Migration marker: v1 prev -> report.migration + Markdown line; v2 prev -> no marker
def test_migration_marker_only_for_v1_prev(tmp_path):
    doc1, md1 = _run(tmp_path / "v1", lambda arts: [_art(arts, "c", R, _cname("main", W49_DAY1), W49_DAY1, 80.0)],
                     W49, prev=GOLDEN / "arch_weekly_v1_w48.json")
    assert doc1["migration"]["from_schema_version"] == 1
    assert doc1["migration"]["to_schema_version"] == 2
    assert "遷移週" in md1
    prev_doc, _ = _run(tmp_path / "pv2", lambda arts: [_art(arts, "p", R, _cname("main", W48_DAY), W48_DAY, 70.0)], W48)
    prev_p = tmp_path / "prev2.json"
    _write_json(prev_p, prev_doc)
    doc2, md2 = _run(tmp_path / "v2", lambda arts: [_art(arts, "c", R, _cname("main", W49_DAY1), W49_DAY1, 80.0)],
                     W49, prev=prev_p)
    assert "migration" not in doc2
    assert "遷移週" not in md2


# C-16: None and str targets in one repo sort without TypeError; None first
def test_c16_none_and_string_targets_sort_without_typeerror(tmp_path):
    def specs(arts):
        return [
            _art(arts, "c", R, _cname("core", W49_DAY1), W49_DAY1, 80.0),
            _art(arts, "n", R, "plain-name", W49_DAY2, 70.0),
        ]

    doc, _ = _run(tmp_path, specs, W49)
    assert [r["target"] for r in doc["repos"]] == [None, "core"]
    rows = [{"repo": R, "target": None}, {"repo": R, "target": "core"}]
    assert sorted(rows, key=_row_sort_key) == [rows[0], rows[1]]


# C-17: target absent this week -> no row, listed in dropped_targets, exit 0; repo absent -> missing row, exit 3
def test_c17_dropped_target_is_informational_and_repo_absence_is_exit_3(tmp_path):
    def w48(arts):
        return [
            _art(arts, "p48", R, _cname("plugins", W48_DAY), W48_DAY, 50.0),
            _art(arts, "g48", "acme/gone", _cname("plugins", W48_DAY, "acme/gone"), W48_DAY, 40.0),
        ]

    prev_doc, _ = _run(tmp_path / "prev", w48, W48, repos=(R, "acme/gone"))
    prev_p = tmp_path / "prev.json"
    _write_json(prev_p, prev_doc)

    def w49(arts):
        return [_art(arts, "c", R, _cname("core", W49_DAY1), W49_DAY1, 80.0)]

    doc, _ = _run(tmp_path / "cur", w49, W49, prev=prev_p, repos=(R, "acme/gone"))
    assert doc["summary"]["dropped_targets"] == [{"repo": R, "target": "plugins"}]
    assert ("acme/gone", None) in _rows(doc)  # repo-level absence keeps its missing row, not a dropped target
    # #174 PM ruling 3: the repo-level missing row takes the repo's single previous row (40.0), as v1 did.
    assert _rows(doc)[("acme/gone", None)]["prev_week_score"] == 40.0
    assert _compute_exit_code(None, {}, [], {"repos": [r for r in doc["repos"] if r["repo"] == R]}) == 0
    assert _compute_exit_code(None, {}, [], doc) == 3


# compute_delta: a target mismatch is never comparable even when provenance matches
def test_delta_target_mismatch_is_not_comparable():
    prov = {"qmetrics_ref": SHA40_A, "python_version": "3.12", "formula_version": "arch-score-v1"}
    curr = {"score": 80.0, "provenance": prov, "target": "core"}
    prev = {"score": 70.0, "provenance": prov, "target": "plugins", "status": "ok"}
    _, _, status, reasons = compute_delta(curr, prev)
    assert status == "not_comparable"
    assert "target_differs" in reasons


# C-14: collect-code manifest (multi-target fixture) feeds build_arch_weekly; repos[] has the plugins row
def test_c14_collect_code_manifest_reaches_arch_weekly_rows(tmp_path):
    from test_weekly_collect_code_targets import COMMIT, WEEK, R1 as CR1

    specs = [(i, "core", f"{i:07x}", f"2026-11-18T1{i}:00:00Z", COMMIT) for i in range(1, 7)]
    specs.append((7, "plugins", "9999999", "2026-11-18T01:00:00Z", COMMIT))
    repos_file, work, gh = _e2e(tmp_path, specs)
    rc = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh)
    assert rc == 0
    loaded = load_manifest(str(work / "runs" / "001" / "artifacts"))
    report = build_arch_weekly([CR1], loaded, parse_iso_week(WEEK))
    targets = sorted(r["target"] for r in report["repos"] if r["repo"] == CR1)
    assert targets == ["core", "plugins"]


# Review 174c2 中-1: repo absent this week, previous week had TWO targets -> no borrowing (D-6: only a single previous row is used)
def test_c18_repo_absent_with_two_prev_targets_takes_no_prev_score(tmp_path):
    def w48(arts):
        return [
            _art(arts, "c48", R, _cname("core", W48_DAY), W48_DAY, 70.0),
            _art(arts, "p48", R, _cname("plugins", W48_DAY), W48_DAY, 50.0),
        ]

    prev_doc, _ = _run(tmp_path / "prev", w48, W48)
    prev_p = tmp_path / "prev.json"
    _write_json(prev_p, prev_doc)

    doc, _ = _run(tmp_path / "cur", lambda arts: [], W49, prev=prev_p)
    row = _rows(doc)[(R, None)]
    assert row["status"] == "missing_artifact"
    assert row["prev_week_score"] is None


# Review 174c2 中-2: summary counts distinct repos (total_repos) separately from rows (total_rows)
def test_c19_multi_target_summary_counts_distinct_repos_and_rows(tmp_path):
    def specs(arts):
        return [
            _art(arts, "c", R, _cname("core", W49_DAY1), W49_DAY1, 80.0),
            _art(arts, "p", R, _cname("plugins", W49_DAY2), W49_DAY2, 60.0),
        ]

    doc, _ = _run(tmp_path, specs, W49)
    assert doc["summary"]["total_repos"] == 1
    assert doc["summary"]["total_rows"] == 2
    assert doc["summary"]["scored_rows"] == 2


# Review 174c2 低-1: v1 prev row with provenance null (target None) must not appear in dropped_targets
def test_c20_v1_prev_null_target_is_not_listed_as_dropped(tmp_path):
    prev = tmp_path / "prev.json"
    _write_json(prev, {
        "kind": "mcq-arch-weekly", "schema_version": 1,
        "window": {"iso_week": W48, "from": "2026-11-23T00:00:00Z", "to": "2026-11-30T00:00:00Z"},
        "repos": [{"repo": R, "status": "invalid_artifact", "score": None, "raw_score": None,
                   "components": None, "weights": None, "provenance": None}],
    })

    def specs(arts):
        return [
            _art(arts, "c", R, _cname("core", W49_DAY1), W49_DAY1, 80.0),
            _art(arts, "p", R, _cname("plugins", W49_DAY2), W49_DAY2, 60.0),
        ]

    doc, _ = _run(tmp_path / "cur", specs, W49, prev=prev)
    assert doc["summary"]["dropped_targets"] == []
    assert doc["migration"]["from_schema_version"] == 1
    assert [(r["target"], r["status"]) for r in doc["repos"]] == [("core", "ok"), ("plugins", "ok")]
