"""Multi-target delta contract (#255), using the existing synthetic runner."""
import json
from pathlib import Path

import pytest

from mcqweekly._artifacts import ArtifactFail
from mcqweekly.collect_arch_delta import _Engine, _ticket_out
from qmetrics.code_quality import ARCH_VERSION, LEGACY_RATIO_KEYS, merge_target_deltas
from test_collect_arch_delta import BASE, MERGE, _formula, _out, _run, _targets_case

DATE = "2026-11-18T10:05:00Z"


def arts(before=("a", "b", "c"), after=("a", "b", "c")):
    return [(target, rev, 2, 80., DATE) for rev, targets in ((BASE, before), (MERGE, after)) for target in targets]


def point(modules=1, score=80, tool="v1", schema=1, formula=ARCH_VERSION):
    return {"tool_version": tool, "schema_version": schema, "applicable": True,
            "counts": {}, "ratios": {key: {"num": 2, "den": 10} for key in LEGACY_RATIO_KEYS},
            "arch": {"modules": modules}, "arch_score": {"score": score, "formula_version": formula}}


def setup_case(tmp_path, monkeypatch, before=("a", "b", "c"), after=("a", "b", "c"), change=None):
    entries = arts(before, after)
    work, fake = _targets_case(tmp_path, entries)
    lookup = {}
    for i, (target, rev, *_) in enumerate(entries):
        value = point(modules=8 if target == "a" else 1, score=81 if rev == MERGE and target == "a" else 80)
        lookup[100 + i] = value
    if change:
        change(lookup)
    def get_point(self, repo, item, sha):
        value = lookup[item["id"]]
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(_Engine, "_point", get_point)
    code = _run(work, fake, _formula(tmp_path))
    return code, _out(work)["tickets"][0], fake


@pytest.mark.parametrize("all_changed,expected", [(False, 0.8), (True, 1.0)])
def test_c1_weighted_and_ticket(tmp_path, monkeypatch, all_changed, expected):
    def change(points):
        if all_changed:
            for i in (103, 104, 105):
                points[i]["arch_score"]["score"] = 81
    code, ticket, _ = setup_case(tmp_path, monkeypatch, change=change)
    assert code == 0
    assert ticket["prs"][0]["arch_delta"] == expected
    assert ticket["code_quality"]["delta"] == (0.5 if expected == 0.8 else 0.63)


@pytest.mark.parametrize("name,entries", [
    ("success", [("src", BASE, 2, 80., DATE), ("src", MERGE, 1, 84., DATE)]),
    ("missing", [("src", BASE, 2, 80., DATE)]), ("empty", []),
    ("version", [("src", BASE, 2, 80., DATE, ARCH_VERSION, "v1"), ("src", MERGE, 1, 84., DATE, ARCH_VERSION, "v2")]),
    ("formula", [("src", BASE, 2, 80., DATE), ("src", MERGE, 1, 84., DATE, "foreign")]),
])
def test_c2_original_golden(tmp_path, name, entries):
    golden = json.loads((Path(__file__).parent / "arch_delta_single_golden.json").read_text())
    work, fake = _targets_case(tmp_path, entries)
    _run(work, fake, _formula(tmp_path))
    actual = json.loads((work / "runs/001/arch-delta.json").read_text())
    expected = json.loads(golden[name])
    if actual["tickets"][0]["code_quality"] is not None:
        expected["tickets"][0].setdefault("flags", []).append("scope_unknown")
    assert actual == expected


@pytest.mark.parametrize("before,after,source", [
    (("a", "b"), ("a",), ["artifact:a,b", "artifact:a"]),
    (("a",), ("a", "b"), ["artifact:a", "artifact:a,b"]),
    (("a",), ("b",), ["artifact:a", "artifact:b"]),
])
def test_c3_missing_target(tmp_path, monkeypatch, before, after, source):
    code, ticket, fake = setup_case(tmp_path, monkeypatch, before, after)
    assert code == 3 and ticket["status"] == "partial"
    assert ticket["prs"][0]["source"] == source
    assert ticket["prs"][0]["status"] == "no_artifact"
    assert not any("/zip" in str(call) for call in fake.calls)


def test_c4_failure_priority(tmp_path, monkeypatch):
    def change(points):
        points[100] = ArtifactFail("verify", "bad_qmetrics")
        points[101] = ArtifactFail("api", "gh_failed")
    code, ticket, _ = setup_case(tmp_path, monkeypatch, change=change)
    assert code == 3 and ticket["status"] == "partial"
    assert ticket["prs"][0]["status"] == "fetch_failed"
    assert ticket["prs"][0]["source"] == ["artifact:a,b,c"] * 2


@pytest.mark.parametrize("field,value", [("tool_version", "v2"), ("schema_version", 2)])
def test_c5_versions(tmp_path, monkeypatch, field, value):
    code, ticket, _ = setup_case(tmp_path, monkeypatch, change=lambda p: p[100].update({field: value}))
    pr = ticket["prs"][0]
    assert code == 0 and pr["status"] == "not_comparable" and pr["tool_version"] is None


def test_c5_formula(tmp_path, monkeypatch):
    code, ticket, _ = setup_case(tmp_path, monkeypatch, change=lambda p: p[100]["arch_score"].update(formula_version="foreign"))
    assert code == 0 and ticket["code_quality"]["arch_status"] == "not_comparable"
    assert ticket["prs"][0]["note"] == "formula_mismatch"


def test_c6_zero_modules(tmp_path, monkeypatch):
    code, ticket, _ = setup_case(tmp_path, monkeypatch, change=lambda p: p[100]["arch"].update(modules=0))
    assert code == 0 and ticket["prs"][0]["status"] == "no_modules"
    assert ticket["prs"][0]["legacy_delta"] is None


def test_c6_structural_dimension_keeps_first_target_reason():
    from qmetrics.code_quality import pr_delta
    a_before = point(); a_before["applicable"] = False; a_before["arch_score"]["score"] = None
    b_before = point(); b_before["counts"] = None; b_before["arch_score"]["score"] = None
    merged = merge_target_deltas([("b", pr_delta(b_before, point()), 1),
                                  ("a", pr_delta(a_before, point()), 1)])
    assert merged["legacy_delta"] is None and merged["legacy_reason"] == "src_failures"
    assert merged["arch_delta"] is None and merged["arch_reason"] == "not_applicable"


def test_c6_transient_beats_structural(tmp_path, monkeypatch):
    def change(points):
        points[100]["arch_score"]["score"] = None
        points[100]["applicable"] = False
        points[101] = ArtifactFail("api", "gh_failed")
    code, ticket, _ = setup_case(tmp_path, monkeypatch, change=change)
    pr = ticket["prs"][0]
    assert code == 3 and ticket["status"] == "partial" and ticket["code_quality"] is None
    assert pr["status"] == "fetch_failed"
    assert pr["legacy_delta"] is None and pr["arch_delta"] is None


def test_c7_source_names_and_empty_side(tmp_path, monkeypatch):
    code, ticket, _ = setup_case(tmp_path, monkeypatch, ("a--b", "a-b"), ())
    assert code == 3 and ticket["prs"][0]["source"] == ["artifact:a--b,a-b", "none"]
    assert set(ticket["prs"][0]) == {"pr", "base", "head", "source", "tool_version", "legacy_delta", "arch_delta", "status", "id"}


def test_c7_real_artifact_offline_and_consumers(tmp_path):
    from mcqreport.skill_effect import join_population
    from mcqreport.table import build_table
    from test_collect_arch_delta import FakeGh, WINDOW, _pr, _scored
    report = _scored([{**_pr(11, MERGE), "title": "feat: x, closes #10", "body": ""}])
    work, fake = _targets_case(tmp_path, arts(("a-b", "a--b"), ("a-b", "a--b")))
    (work / "runs/001/reports/acme.alpha__10.json").write_text(json.dumps(report))
    formula = _formula(tmp_path)
    assert _run(work, fake, formula) == 0
    online = (work / "runs/001/arch-delta.json").read_bytes()
    delta = _out(work)
    assert delta["schema_version"] == 1
    assert delta["tickets"][0]["prs"][0]["source"] == ["artifact:a--b,a-b"] * 2
    build_table([report], WINDOW, arch_delta=delta)
    population = [{"pr": p["pr"], "additions": 1, "deletions": 1} for p in report["prs"] if p["state"] == "merged"]
    _, unjoined = join_population([report], delta["tickets"], {"prs": population})
    assert unjoined == 0
    offline = FakeGh()
    assert _run(work, offline, formula, "--offline") == 0
    assert not offline.calls
    assert (work / "runs/001/arch-delta.json").read_bytes() == online


@pytest.mark.parametrize("count,name", [(2, "rebase"), (51, "unchecked")])
def test_c2_rebase_original_golden(tmp_path, count, name):
    from test_collect_arch_delta import _pr, _rebase_case, _work
    golden = json.loads((Path(__file__).parent / "arch_delta_single_golden.json").read_text())
    if count == 51:
        from test_collect_arch_delta import REPO, _commit, sha
        commits = [_commit(MERGE, [BASE], msg="m50")]
        pr_commits = {(REPO, 11): [_commit(sha(f"many-{i}"), [], msg=f"m{i}") for i in range(51)]}
    else:
        commits, pr_commits = _rebase_case(count)
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, 80.), MERGE: (1, 84.)},
                       commits=commits, pr_commits=pr_commits)
    _run(work, fake, _formula(tmp_path))
    actual = json.loads((work / "runs/001/arch-delta.json").read_text())
    expected = json.loads(golden[name])
    if actual["tickets"][0]["code_quality"] is not None:
        expected["tickets"][0].setdefault("flags", []).append("scope_unknown")
    assert actual == expected


@pytest.mark.parametrize("field,value", [("tool_version", "v2"), ("schema_version", 2)])
def test_c5_cross_target_versions_within_pair_equal(tmp_path, monkeypatch, field, value):
    def change(points):
        points[100][field] = points[103][field] = value
    code, ticket, _ = setup_case(tmp_path, monkeypatch, change=change)
    pr = ticket["prs"][0]
    assert code == 0 and pr["status"] == "not_comparable" and pr["tool_version"] is None
    assert pr["legacy_delta"] is None and pr["arch_delta"] is None


def test_c4_download_rate_limit_preserves_source_and_aborts(tmp_path):
    from test_collect_arch_delta import REPO, _commit, _pr, _work_arts, sha
    second_base, second_head = sha("second-base"), sha("second-head")
    commits = [_commit(MERGE, [BASE]), _commit(second_head, [second_base])]
    prs = [_pr(11, MERGE), _pr(12, second_head)]
    pr_commits = {(REPO, 11): [_commit(sha("c1"), [BASE])],
                  (REPO, 12): [_commit(sha("c2"), [second_base])]}
    work, fake = _work_arts(tmp_path, prs=prs, arts=arts(), commits=commits, pr_commits=pr_commits)
    def rate_limit(argv):
        fake.calls.append(list(argv))
        return b"", "gh: API rate limit exceeded (HTTP 429)", 1
    fake.run_bytes = rate_limit
    assert _run(work, fake, _formula(tmp_path)) == 3
    first, second = _out(work)["tickets"][0]["prs"]
    assert first["status"] == "fetch_failed" and first["source"] == ["artifact:a,b,c"] * 2
    assert second["status"] == "fetch_failed" and second["source"] == ["none", "none"]
    assert not any("pulls/12" in " ".join(call) for call in fake.calls)
    assert len([call for call in fake.calls if "/zip" in " ".join(call)]) == 1


@pytest.mark.parametrize("failure,online_reason", [("download", "fetch_failed"), ("invalid", "no_artifact")])
def test_c7_failure_offline_and_consumers(tmp_path, failure, online_reason):
    from mcqreport.skill_effect import join_population
    from mcqreport.table import build_table
    from test_collect_arch_delta import FakeGh, WINDOW, _pr, _scored
    report = _scored([{**_pr(11, MERGE), "title": "feat: x, closes #10", "body": ""}])
    work, fake = _targets_case(tmp_path, arts(("a", "b"), ("a", "b")))
    (work / "runs/001/reports/acme.alpha__10.json").write_text(json.dumps(report))
    if failure == "download":
        del fake.zips[100]
    else:
        fake.zips[100] = b"invalid zip"
    formula = _formula(tmp_path)
    assert _run(work, fake, formula) == 3
    online = _out(work)
    assert online["tickets"][0]["prs"][0]["status"] == online_reason
    assert online["tickets"][0]["prs"][0]["source"] == ["artifact:a,b"] * 2
    offline_fake = FakeGh()
    assert _run(work, offline_fake, formula, "--offline") == 3
    offline = _out(work)
    assert offline_fake.calls == []
    assert offline["tickets"][0]["prs"][0]["status"] == "fetch_failed"
    assert offline["tickets"][0]["prs"][0]["source"] == ["artifact:a,b"] * 2
    population = [{"pr": p["pr"], "additions": 1, "deletions": 1} for p in report["prs"] if p["state"] == "merged"]
    for delta in (online, offline):
        assert delta["schema_version"] == 1 and delta["tickets"][0]["status"] == "partial"
        build_table([report], WINDOW, arch_delta=delta)
        _, unjoined = join_population([report], delta["tickets"], {"prs": population})
        assert unjoined == 0
