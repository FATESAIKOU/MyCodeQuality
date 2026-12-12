"""mcq-weekly collect-code (#174 PR-0): per (repo, target, ISO week) candidate cap and --max-targets-per-repo.

Synthetic only (FakeGh, fake clock, synthetic zips from test_weekly_collect_code). Zero network calls.
"""

import datetime
import json

import pytest
from mcqreport.common import ToolError
from mcqreport.names import repo_slug
from mcqweekly.collect_code import (
    DEFAULT_MAX_TARGETS_PER_REPO,
    choose_code_artifacts,
    choose_code_artifacts_detailed,
    run_collect_code,
)
from test_weekly_collect_code import FakeGh, _run_cli, make_code_zip
from weekly_helpers import write_repos

R1 = "acme/alpha"
WEEK = "2026-W47"
DAY = "20261118"
COMMIT = "2026-11-18T10:00:00Z"
LO = datetime.datetime(2026, 11, 16, tzinfo=datetime.timezone.utc)
HI = datetime.datetime(2026, 11, 23, tzinfo=datetime.timezone.utc)


def _full_rev(tag: str) -> str:
    return tag + "0" * (40 - len(tag))


def _item(art_id: int, target: str, rev7: str, created_at: str) -> dict:
    return {
        "id": art_id,
        "name": f"mcq-code--{repo_slug(R1)}--{target}--{DAY}--{rev7}",
        "created_at": created_at,
        "expired": False,
    }


def _e2e(tmp_path, specs):
    """specs: (art_id, target, rev7, created_at, committed_at). Returns (repos_file, work, gh)."""
    repos_file = write_repos(tmp_path / "repos.json", [R1])
    work = tmp_path / "work"
    arts: list[dict] = []
    zips: dict[int, bytes] = {}
    commits: dict[tuple[str, str], str] = {}
    for art_id, target, rev7, created_at, committed_at in specs:
        full = _full_rev(rev7)
        arts.append(_item(art_id, target, rev7, created_at))
        zips[art_id] = make_code_zip(R1, full, target=target)
        commits[(R1, full)] = committed_at
    return repos_file, work, FakeGh({R1: arts}, zips, commits)


def _manifest_names(work, run: str = "001") -> list[str]:
    arts = json.loads((work / "runs" / run / "artifacts" / "artifacts.json").read_text())["artifacts"]
    return sorted(a["artifact_name"] for a in arts)


def _run_meta(work, run: str = "001") -> dict:
    return json.loads((work / "runs" / run / "run.json").read_text())


# --- C-13: the cap is per (repo, target, ISO week) ----------------------------------------------------

def test_c13_quiet_target_survives_busy_target_cap():
    # core pushed 6 times this week, plugins once; K=5 must not drop plugins.
    items = [_item(i, "core", f"{i:07x}", f"2026-11-18T1{i}:00:00Z") for i in range(1, 7)]
    items.append(_item(7, "plugins", "9999999", "2026-11-18T01:00:00Z"))
    chosen, all_expired, skipped = choose_code_artifacts(R1, items, LO, HI, max_candidates_per_week=5)
    assert not all_expired
    assert skipped == 1
    names = {c["name"] for c in chosen}
    assert f"mcq-code--{repo_slug(R1)}--plugins--{DAY}--9999999" in names
    assert sum(1 for c in chosen if c["name"].split("--")[2] == "core") == 5


def test_c13_k1_keeps_one_per_target():
    items = [_item(i, "core", f"{i:07x}", f"2026-11-18T1{i}:00:00Z") for i in range(1, 4)]
    items.append(_item(7, "plugins", "9999999", "2026-11-18T01:00:00Z"))
    items.append(_item(8, "plugins", "8888888", "2026-11-18T02:00:00Z"))
    chosen, _, skipped = choose_code_artifacts(R1, items, LO, HI, max_candidates_per_week=1)
    assert skipped == 3  # core 2 + plugins 1
    per_target = sorted(c["name"].split("--")[2] for c in chosen)
    assert per_target == ["core", "plugins"]


def test_c13_e2e_plugins_reaches_manifest(tmp_path):
    specs = [(i, "core", f"{i:07x}", f"2026-11-18T1{i}:00:00Z", COMMIT) for i in range(1, 7)]
    specs.append((7, "plugins", "9999999", "2026-11-18T01:00:00Z", COMMIT))
    repos_file, work, gh = _e2e(tmp_path, specs)
    rc = _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"],
        gh,
    )
    assert rc == 0
    meta = _run_meta(work)
    assert meta["candidates_skipped"] == {R1: 1}
    assert f"mcq-code--{repo_slug(R1)}--plugins--{DAY}--9999999" in _manifest_names(work)


# --- C-15: single target unchanged across K ----------------------------------------------------------

@pytest.mark.parametrize("k", [1, 2, 3, 4, 5])
def test_c15_single_target_truncation_matches_previous_rule(k):
    items = [_item(i, "main", f"{i:07x}", f"2026-11-18T1{i}:00:00Z") for i in range(6)]
    chosen, _, skipped = choose_code_artifacts(R1, items, LO, HI, max_candidates_per_week=k)
    assert skipped == 6 - k
    # previous rule: keep the K newest by created_at
    assert sorted(c["id"] for c in chosen) == sorted(range(6 - k, 6))


# --- C-18: known limitation (174 D-0 / W-1) — truncation keys on created_at, not committed_at -------

def test_c18_known_limitation_created_at_truncation_drops_newest_commit(tmp_path):
    # 6 candidates in one (repo, target, week); id 100 is the oldest by created_at but has the newest commit.
    specs = [(100, "main", "0000000", "2026-11-18T10:00:00Z", "2026-11-18T23:00:00Z")]
    specs += [(i, "main", f"{i:07x}", f"2026-11-18T1{i}:00:00Z", "2026-11-18T09:00:00Z") for i in range(1, 6)]
    repos_file, work, gh = _e2e(tmp_path, specs)
    rc = _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"],
        gh,
    )
    assert rc == 0
    assert _run_meta(work)["candidates_skipped"] == {R1: 1}
    assert f"mcq-code--{repo_slug(R1)}--main--{DAY}--0000000" not in _manifest_names(work)


# --- C-19 / W-3: --max-targets-per-repo ---------------------------------------------------------------

def test_c19_targets_over_limit_are_skipped_by_name_order_and_exit_3(tmp_path, capsys):
    specs = [(i, f"t{i:02d}", f"{i:07x}", "2026-11-18T10:00:00Z", COMMIT) for i in range(1, 11)]
    repos_file, work, gh = _e2e(tmp_path, specs)
    rc = _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"],
        gh,
    )
    assert rc == 3
    report = json.loads((work / "runs" / "001" / "arch-weekly.json").read_text())
    # #174 v2: one row per (repo, target); the 8 kept targets are all ok; the cap alone gives exit 3.
    assert sorted((r["repo"], r["target"], r["status"]) for r in report["repos"]) == [
        (R1, f"t{i:02d}", "ok") for i in range(1, 9)
    ]
    meta = _run_meta(work)
    assert meta["targets_skipped"] == {R1: ["t09", "t10"]}
    assert meta["exit_code"] == 3
    assert meta["schema_version"] == 1
    assert meta["candidates_skipped"] == {R1: 0}
    names = _manifest_names(work)
    assert len(names) == 8
    assert all(f"--{t}--" not in n for n in names for t in ("t09", "t10"))
    err = capsys.readouterr().err
    assert f"warning: {R1} targets skipped by --max-targets-per-repo={DEFAULT_MAX_TARGETS_PER_REPO}: t09,t10" in err


def test_c19_eight_targets_within_default_limit_exit_0(tmp_path):
    specs = [(i, f"t{i:02d}", f"{i:07x}", "2026-11-18T10:00:00Z", COMMIT) for i in range(1, 9)]
    repos_file, work, gh = _e2e(tmp_path, specs)
    rc = _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"],
        gh,
    )
    assert rc == 0
    meta = _run_meta(work)
    assert "targets_skipped" not in meta
    assert meta["exit_code"] == 0
    assert meta["schema_version"] == 1
    assert len(_manifest_names(work)) == 8


def test_c12_multi_target_all_ok_exit_0_and_missing_download_exit_3(tmp_path):
    specs = [
        (1, "core", "1111111", "2026-11-18T10:00:00Z", COMMIT),
        (2, "plugins", "2222222", "2026-11-18T10:00:00Z", COMMIT),
    ]
    repos_file, work, gh = _e2e(tmp_path, specs)
    rc = _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"],
        gh,
    )
    assert rc == 0
    report = json.loads((work / "runs" / "001" / "arch-weekly.json").read_text())
    # #174 v2: one row per (repo, target); both targets ok, so exit 0.
    assert sorted((r["repo"], r["target"], r["status"]) for r in report["repos"]) == [
        (R1, "core", "ok"),
        (R1, "plugins", "ok"),
    ]
    assert "targets_skipped" not in _run_meta(work)

    # A candidate whose zip cannot be downloaded is an incomplete run (exit 3), as before.
    (tmp_path / "b").mkdir()
    repos_file, work2, gh2 = _e2e(tmp_path / "b", specs)
    del gh2.zips_by_id[2]
    rc2 = _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work2), "--min-interval", "0"],
        gh2,
    )
    assert rc2 == 3


def test_c19_offline_does_not_retruncate_targets(tmp_path):
    specs = [(i, f"t{i:02d}", f"{i:07x}", "2026-11-18T10:00:00Z", COMMIT) for i in range(1, 11)]
    repos_file, work, gh = _e2e(tmp_path, specs)
    rc = _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"],
        gh,
    )
    assert rc == 3
    rc2 = _run_cli(
        [
            "collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work),
            "--collect-only", "--offline", "--max-targets-per-repo", "1", "--min-interval", "0",
        ],
        FakeGh({}, {}, {}),
    )
    assert rc2 == 0
    meta2 = _run_meta(work, "002")
    assert "targets_skipped" not in meta2
    assert len(_manifest_names(work, "002")) == 8


def test_c19_flag_bounds_are_bad_arguments(tmp_path):
    repos_file = write_repos(tmp_path / "repos.json", [R1])
    for bad in ("0", "51"):
        assert _run_cli(
            ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(tmp_path / "w"),
             "--max-targets-per-repo", bad, "--min-interval", "0"],
            FakeGh(),
        ) == 2
    for bad in (0, 51, True):
        with pytest.raises(ToolError) as exc:
            choose_code_artifacts_detailed(R1, [], LO, HI, max_targets_per_repo=bad)
        assert exc.value.code == "bad_arguments"
        with pytest.raises(ToolError):
            run_collect_code(str(repos_file), WEEK, str(tmp_path / "w2"), max_targets_per_repo=bad)


def test_c19_detailed_returns_sorted_skipped_targets():
    items = [_item(i, f"t{i:02d}", f"{i:07x}", "2026-11-18T10:00:00Z") for i in range(1, 11)]
    chosen, all_expired, skipped, skipped_targets = choose_code_artifacts_detailed(
        R1, items, LO, HI, max_targets_per_repo=8
    )
    assert not all_expired
    assert skipped == 0
    assert skipped_targets == ["t09", "t10"]
    assert sorted({c["name"].split("--")[2] for c in chosen}) == [f"t{i:02d}" for i in range(1, 9)]


# --- 高-1 guard: candidate rows keep the pre-#174 shape (design §0 項 4, C-15) -----------------------

def _manifest_candidates(work) -> dict:
    (path,) = (work / "manifests").glob("code-*.json")
    return json.loads(path.read_text())["candidates"]


def test_c15_single_target_row_matches_pre_174_shape_literal():
    items = [_item(1, "main", "0000001", "2026-11-18T10:00:00Z")]
    chosen, _, _, _ = choose_code_artifacts_detailed(R1, items, LO, HI)
    assert chosen == [
        {
            "id": 1,
            "name": f"mcq-code--{repo_slug(R1)}--main--{DAY}--0000001",
            "created_at": "2026-11-18T10:00:00Z",
            "expired": False,
            "day": DAY,
        }
    ]


def test_c15_manifest_rows_have_no_target_key_single_and_multi(tmp_path):
    specs = [(1, "main", "0000001", "2026-11-18T10:00:00Z", COMMIT)]
    repos_file, work, gh = _e2e(tmp_path, specs)
    assert _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"],
        gh,
    ) == 0
    rows = _manifest_candidates(work)[R1]
    assert [sorted(r) for r in rows] == [["created_at", "day", "expired", "id", "name"]]

    specs = [(1, "core", "0000001", "2026-11-18T10:00:00Z", COMMIT), (2, "plugins", "0000002", "2026-11-18T11:00:00Z", COMMIT)]
    (tmp_path / "multi").mkdir()
    repos_file, work2, gh = _e2e(tmp_path / "multi", specs)
    assert _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work2), "--collect-only", "--min-interval", "0"],
        gh,
    ) == 0
    rows = _manifest_candidates(work2)[R1]
    assert len(rows) == 2
    assert all("target" not in r for r in rows)


# --- 中-1: non-default --max-targets-per-repo must reach _collect_online end-to-end -----------------

def test_c19_non_default_target_cap_e2e_keeps_first_two_and_exit_3(tmp_path, capsys):
    specs = [(i, f"t{i:02d}", f"{i:07x}", "2026-11-18T10:00:00Z", COMMIT) for i in range(1, 4)]
    repos_file, work, gh = _e2e(tmp_path, specs)
    rc = _run_cli(
        [
            "collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work),
            "--max-targets-per-repo", "2", "--min-interval", "0",
        ],
        gh,
    )
    assert rc == 3
    meta = _run_meta(work)
    assert meta["targets_skipped"] == {R1: ["t03"]}
    assert meta["exit_code"] == 3
    names = _manifest_names(work)
    assert names == sorted(f"mcq-code--{repo_slug(R1)}--{t}--{DAY}--{i:07x}" for i, t in ((1, "t01"), (2, "t02")))
    assert "warning: " + R1 + " targets skipped by --max-targets-per-repo=2: t03" in capsys.readouterr().err
