"""mcq-weekly collect-arch-delta (#156 PR-2): per-ticket arch and legacy Δ, rebase detection, offline replay.

All tests are synthetic: a fake gh runner (text and bytes), synthetic zips and snapshots written under tmp_path.
Zero network calls, and no git call (C-6). Design: docs/design-notes/156-task-score-arch.md §9.4 (C-6, C-7, C-10, C-11, C-12).
"""

import hashlib
import io
import json
import subprocess
import zipfile
from pathlib import Path

import pytest

from mcqreport.skill_effect import join_population
from mcqreport.table import build_table
from mcqweekly.cli import main
from mcqweekly.collect_arch_delta import _fmt, _newest_by_target
from mcqweekly.shared import snapshot_name
from qmetrics.code_quality import ARCH_VERSION, LEGACY_RATIO_KEYS
from taskquality.conventions import DEFAULT_CONFIG
from taskquality.score import score_ticket

REPO = "acme/alpha"
TICKET = "acme/alpha#10"
WINDOW = {"from": "2026-11-16T00:00:00Z", "to": "2026-11-23T00:00:00Z"}
AUTHOR_DATE = "2026-11-18T10:00:00Z"
FORMULA = {
    "kind": "mcq-arch-delta-formula",
    "schema_version": 1,
    "weights": {"legacy": 0.5, "arch": 0.5},
    "scales": {"legacy": 0.3, "arch": 0.8},
    "scale_floors": {"legacy": 0.05, "arch": 0.10},
    "k": 1,
}


def sha(tag: str) -> str:
    return hashlib.sha1(tag.encode("utf-8")).hexdigest()


def _commit(s: str, parents: list[str], name: str = "dev", date: str = AUTHOR_DATE, msg: str = "change") -> dict:
    return {"sha": s, "parents": [{"sha": p} for p in parents], "commit": {"author": {"name": name, "date": date}, "message": msg}}


def _zip(rev: str, legacy_num: int, arch: float, formula: str = ARCH_VERSION, tool: str = "0.1.0") -> bytes:
    """A code artifact: index.json plus qmetrics-repo.json with six ratios (num/10 each) and an arch score."""
    payload = {
        "kind": "qmetrics-repo", "schema_version": 1, "repo": REPO, "rev": rev, "target": "src",
        "applicable": True, "tool_version": tool, "counts": {"files": 1},
        "ratios": {key: {"num": legacy_num, "den": 10} for key in LEGACY_RATIO_KEYS},
        "arch_score": {"status": "ok", "formula_version": formula, "score": arch},
    }
    qm = json.dumps(payload, sort_keys=True, indent=2).encode("utf-8")
    index = {
        "kind": "mcq-report-index", "schema_version": 1, "report": "code", "repo": REPO, "rev": rev, "target": "src",
        "files": [{"name": "qmetrics-repo.json", "kind": "qmetrics-repo", "schema_version": 1,
                   "sha256": hashlib.sha256(qm).hexdigest()}],
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("index.json", json.dumps(index, sort_keys=True, indent=2))
        zf.writestr("qmetrics-repo.json", qm)
    return buf.getvalue()


class FakeGh:
    """Synthetic gh runner for the collect-arch-delta endpoints. Records every argv."""

    def __init__(self, *, commits=(), pr_commits=None, artifacts=None, zips=None, fail_shas=(), rate_limit_at=None):
        self.commits = {c["sha"]: c for c in commits}
        self.pr_commits = pr_commits or {}
        self.artifacts = artifacts or {}
        self.zips = zips or {}
        self.fail_shas = set(fail_shas)
        self.rate_limit_at = rate_limit_at
        self.calls: list[list[str]] = []

    def commit_calls(self) -> list[str]:
        return [a[2] for a in self.calls if len(a) >= 3 and a[1] == "api" and "/commits/" in a[2]]

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv == ["gh", "api", "rate_limit"]:
            return json.dumps({"resources": {"core": {"remaining": 5000, "reset": 100}}}), "", 0
        if self.rate_limit_at is not None and len(self.calls) >= self.rate_limit_at:
            return "", "gh: API rate limit exceeded (HTTP 429)", 1
        if argv[:3] == ["gh", "api", "--paginate"]:
            repo = "/".join(argv[3].split("/")[1:3])
            return json.dumps({"artifacts": self.artifacts.get(repo, [])}), "", 0
        parts = argv[2].split("?")[0].split("/")
        if parts[3] == "pulls" and parts[5] == "commits":
            repo, number = "/".join(parts[1:3]), int(parts[4])
            if (repo, number) not in self.pr_commits:
                return "", "HTTP 404 Not Found", 1
            per_page = int(argv[2].split("per_page=")[1]) if "per_page=" in argv[2] else 30  # the real default
            return json.dumps(self.pr_commits[(repo, number)][:per_page]), "", 0
        if parts[3] == "commits":
            if parts[4] in self.fail_shas:
                return "", "HTTP 500 Internal Server Error", 1
            obj = self.commits.get(parts[4])
            if obj is None:
                return "", "HTTP 404 Not Found", 1
            return json.dumps(obj), "", 0
        return "", "unexpected argv", 1

    def run_bytes(self, argv):
        self.calls.append(list(argv))
        if len(argv) >= 3 and argv[1] == "api" and argv[2].endswith("/zip"):
            data = self.zips.get(int(argv[2].split("/")[-2]))
            return (data, "", 0) if data is not None else (b"", "HTTP 404", 1)
        return b"", "unexpected bytes argv", 1


def _pr(number: int, merge_sha: str) -> dict:
    return {
        "id": f"{REPO}#{number}", "title": "t", "body": "b", "state": "closed", "draft": False,
        "created_at": "2026-11-17T08:00:00Z", "merged_at": "2026-11-18T09:00:00Z", "closed_at": "2026-11-18T09:00:00Z",
        "head_sha": sha(f"head-{number}"), "merge_commit_sha": merge_sha,
        "comments": [], "reviews": [], "ci_runs": [],
    }


def _work(tmp_path: Path, *, prs: list[dict], points: dict[str, tuple[int, float]], commits=(), pr_commits=None, **fake_kw):
    """A `collect` run in --work: out.json → runs/001 (run.json, reports/), snapshots/, and the artifacts for `points`.

    points: commit sha → (legacy ratio numerator out of 10, arch score). Every point is a `src` artifact."""
    arts = [("src", point, legacy_num, arch, "2026-11-18T10:05:00Z") for point, (legacy_num, arch) in points.items()]
    return _work_arts(tmp_path, prs=prs, arts=arts, commits=commits, pr_commits=pr_commits, **fake_kw)


def _work_arts(tmp_path: Path, *, prs: list[dict], arts: list, commits=(), pr_commits=None, report_prs=None, **fake_kw):
    """Like _work, but each artifact names its own target and creation time.

    arts: (target, rev, legacy numerator out of 10, arch score, created_at[, formula, tool_version]); artifact ids are 100, 101, … in order.
    report_prs: the run's ticket report `prs` rows; default lists every merged snapshot PR as merged (#211)."""
    work = tmp_path / "work"
    run = work / "runs" / "001"
    (run / "reports").mkdir(parents=True)
    (work / "out.json").write_text(json.dumps({"current": "runs/001"}), encoding="utf-8")
    (run / "run.json").write_text(json.dumps({"window": WINDOW}), encoding="utf-8")
    if report_prs is None:
        report_prs = [{"pr": p["id"], "state": "merged"} for p in prs if p.get("merged_at")]
    (run / "reports" / "acme.alpha__10.json").write_text(json.dumps({"ticket": TICKET, "prs": report_prs}), encoding="utf-8")
    (work / "snapshots").mkdir()
    snap = {"kind": "taskquality-snapshot", "schema_version": 1, "ticket": TICKET, "prs": prs}
    (work / "snapshots" / f"{snapshot_name(TICKET)}.json").write_text(json.dumps(snap), encoding="utf-8")
    artifacts, zips = [], {}
    for i, (target, rev, legacy_num, arch, created, *extra) in enumerate(arts):
        aid = 100 + i
        artifacts.append({"id": aid, "name": f"mcq-code--acme.alpha--{target}--20261118--{rev[:7]}",
                          "created_at": created, "expired": False})
        zips[aid] = _zip(rev, legacy_num, arch, *extra)
    fake = FakeGh(commits=commits, pr_commits=pr_commits, artifacts={REPO: artifacts}, zips=zips, **fake_kw)
    return work, fake


def _formula(tmp_path: Path, **overrides) -> Path:
    data = {**FORMULA, **overrides}
    path = tmp_path / "formula.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _run(work: Path, fake, formula: Path, *extra: str) -> int:
    return main(["collect-arch-delta", "--work", str(work), "--formula", str(formula), "--min-interval", "0", *extra], runner=fake)


def _out(work: Path) -> dict:
    return json.loads((work / "runs" / "001" / "arch-delta.json").read_text(encoding="utf-8"))


# A plain squash-style PR: one commit, merge commit with one parent (the base).
BASE, MERGE = sha("base-1"), sha("merge-1")
SINGLE = [_commit(MERGE, [BASE], msg="one")]


def _single_pr_work(tmp_path, **kw):
    return _work(
        tmp_path,
        prs=[_pr(11, MERGE)],
        points={BASE: (2, 80.0), MERGE: (1, 84.0)},
        commits=[_commit(MERGE, [BASE], msg="one"), _commit(BASE, [sha("older")])],
        pr_commits={(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")]},
        **kw,
    )


# ---- C-6 ----------------------------------------------------------------------------------------

def test_c6_single_commit_pr_is_ok_with_no_chain_walk(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, fake, _formula(tmp_path)) == 0
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "ok"
    assert pr["source"] == ["artifact:src", "artifact:src"]
    assert "note" not in pr  # the note key appears only when a status needs explaining
    # only the merge commit is read; N = 1 is not checked
    assert fake.commit_calls() == [f"repos/{REPO}/commits/{MERGE}"]


def test_c6_merge_commit_two_parents_is_ok_with_zero_extra_chain_calls(tmp_path):
    second = sha("main-tip")
    merge_commit = _commit(MERGE, [BASE, second], msg="merge")
    commits = [merge_commit, _commit(BASE, [sha("older")])]
    pr_commits = {(REPO, 11): [_commit(sha("c1"), [BASE], msg="one"), _commit(sha("c2"), [sha("c1")], msg="two")]}
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, 80.0), MERGE: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits)
    assert _run(work, fake, _formula(tmp_path)) == 0
    assert _out(work)["tickets"][0]["prs"][0]["status"] == "ok"
    assert fake.commit_calls() == [f"repos/{REPO}/commits/{MERGE}"]


def _rebase_case(n: int, *, squash: bool = False):
    """A PR of N commits whose merge commit has one parent (the base), so the detection path runs.

    rebase: the merge commit and N−1 rebased copies form the first-parent chain, newest first; each copy carries the
            (author, date, subject) of the PR commit it came from. squash: the merge commit's parent is main, whose
            commits carry other subjects, so no chain step matches.
    """
    keys = [{"name": "dev", "date": f"2026-11-18T10:{i:02d}:00Z", "msg": f"step {i}"} for i in range(n)]  # old→new
    pr_list = [_commit(sha(f"pr-{i}"), [], **keys[i]) for i in range(n)]
    pr_commits = {(REPO, 11): pr_list}
    if squash:
        main_line = [BASE] + [sha(f"main-{k}") for k in range(1, 60)]
        commits = [_commit(MERGE, [BASE], msg="squashed")]
        commits += [_commit(main_line[k], [main_line[k + 1]], msg=f"main {k}") for k in range(len(main_line) - 1)]
        commits.append(_commit(main_line[-1], []))
        return commits, pr_commits
    chain = [MERGE] + [sha(f"rebased-{k}") for k in range(1, n)]
    commits = [_commit(s, [chain[k + 1] if k + 1 < n else BASE], **keys[n - 1 - k]) for k, s in enumerate(chain)]
    commits.append(_commit(BASE, [sha("older")], msg="main"))
    return commits, pr_commits


def test_c6_rebase_two_commits_is_rebase_merged_with_null_delta(tmp_path):
    commits, pr_commits = _rebase_case(2)
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, 80.0), MERGE: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits)
    # rebase_merged is structural (nothing is missing), so the run is complete: exit 0
    assert _run(work, fake, _formula(tmp_path)) == 0
    pr = _out(work)["tickets"][0]
    assert pr["prs"][0]["status"] == "rebase_merged"
    assert pr["prs"][0]["legacy_delta"] is None and pr["prs"][0]["arch_delta"] is None
    assert pr["status"] == "rebase_merged"


def test_c6_rebase_three_commits_reversed_order_is_detected(tmp_path):
    """The chain is new→old and the PR list old→new: only the reversed comparison matches (§2.1 direction)."""
    commits, pr_commits = _rebase_case(3)
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, 80.0), MERGE: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits)
    _run(work, fake, _formula(tmp_path))
    assert _out(work)["tickets"][0]["prs"][0]["status"] == "rebase_merged"
    assert len(fake.commit_calls()) == 1 + 2  # merge commit, then N−1 = 2 chain steps


def test_c6_squash_two_commits_single_parent_is_ok(tmp_path):
    commits, pr_commits = _rebase_case(2, squash=True)
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, 80.0), MERGE: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits)
    assert _run(work, fake, _formula(tmp_path)) == 0
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "ok" and pr["arch_delta"] is not None


def test_c6_fifty_one_commits_is_rebase_unchecked_with_no_chain_walk(tmp_path):
    pr_list = [_commit(sha(f"many-{i}"), [], msg=f"m{i}") for i in range(51)]
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, 80.0), MERGE: (1, 84.0)},
                       commits=[_commit(MERGE, [BASE], msg="m50")], pr_commits={(REPO, 11): pr_list})
    assert _run(work, fake, _formula(tmp_path)) == 0
    out = _out(work)
    pr = out["tickets"][0]["prs"][0]
    assert pr["status"] == "rebase_unchecked"
    assert pr["arch_delta"] is not None  # Δ is still computed (design §2.3)
    assert out["tickets"][0]["flags"] == ["rebase_unchecked"]
    assert out["summary"]["rebase_unchecked_prs"] == 1
    assert fake.commit_calls() == [f"repos/{REPO}/commits/{MERGE}"]


def test_c6_fifty_commits_is_still_checked(tmp_path):
    commits, pr_commits = _rebase_case(50, squash=True)
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, 80.0), MERGE: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits)
    _run(work, fake, _formula(tmp_path))
    assert _out(work)["tickets"][0]["prs"][0]["status"] == "ok"
    assert len(fake.commit_calls()) == 1 + 49  # merge commit, then N−1 chain steps


def test_c6_chain_reaching_a_root_is_not_rebase(tmp_path):
    root_merge = _commit(MERGE, [sha("rooted")], msg="x")
    pr_commits = {(REPO, 11): [_commit(sha(f"r{i}"), [], msg=f"r{i}") for i in range(3)]}
    commits = [root_merge, _commit(sha("rooted"), [])]  # rooted has no parents: the 3-step walk ends at step 3
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={sha("rooted"): (2, 80.0), MERGE: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits)
    assert _run(work, fake, _formula(tmp_path)) == 0
    assert _out(work)["tickets"][0]["prs"][0]["status"] == "ok"
    assert fake.commit_calls() == [f"repos/{REPO}/commits/{MERGE}", f"repos/{REPO}/commits/{sha('rooted')}"]


def test_c6_detection_api_failure_is_fetch_failed_not_ok(tmp_path):
    commits, pr_commits = _rebase_case(2)
    chain_step = commits[1]["sha"]
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, 80.0), MERGE: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits, fail_shas=[chain_step])
    assert _run(work, fake, _formula(tmp_path)) == 3
    ticket = _out(work)["tickets"][0]
    assert ticket["prs"][0]["status"] == "fetch_failed"
    assert ticket["status"] == "partial" and ticket["code_quality"] is None


def test_c6_v1_makes_no_git_call(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("v1 must not run git or any subprocess")
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, fake, _formula(tmp_path)) == 0


def test_c6_missing_artifact_is_no_artifact_and_partial(tmp_path):
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={MERGE: (1, 84.0)},
                       commits=SINGLE + [_commit(BASE, [sha("older")])],
                       pr_commits={(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")]})
    assert _run(work, fake, _formula(tmp_path)) == 3
    ticket = _out(work)["tickets"][0]
    assert ticket["prs"][0]["status"] == "no_artifact"
    assert ticket["status"] == "partial"


@pytest.mark.parametrize("expired,source", [
    ((BASE,), ["none", "artifact"]), ((MERGE,), ["artifact", "none"]), ((BASE, MERGE), ["none", "none"]),
])
def test_r2_expired_artifact_is_no_artifact_not_zero(tmp_path, expired, source):
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, 80.0), MERGE: (1, 84.0)},
                       commits=SINGLE + [_commit(BASE, [sha("older")])],
                       pr_commits={(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")]})
    for item in fake.artifacts[REPO]:
        if any(rev[:7] in item["name"] for rev in expired):
            item["expired"] = True
    assert _run(work, fake, _formula(tmp_path)) == 3
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "no_artifact"
    assert pr["legacy_delta"] is None
    assert pr["arch_delta"] is None
    assert pr["source"] == source


# ---- C-10 ---------------------------------------------------------------------------------------

def test_c10_offline_replays_the_online_bytes_with_zero_gh_calls(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, fake, _formula(tmp_path)) == 0
    online = (work / "runs" / "001" / "arch-delta.json").read_bytes()
    silent = FakeGh()
    assert _run(work, silent, _formula(tmp_path), "--offline") == 0
    assert silent.calls == []
    assert (work / "runs" / "001" / "arch-delta.json").read_bytes() == online


def test_c10_offline_without_cache_is_fetch_failed_not_a_crash(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, FakeGh(), _formula(tmp_path), "--offline") == 3
    assert fake.calls == []
    assert _out(work)["tickets"][0]["prs"][0]["status"] == "fetch_failed"


def test_c10_one_pr_failure_does_not_stop_the_others(tmp_path):
    second_merge, second_base = sha("merge-2"), sha("base-2")
    commits = [_commit(MERGE, [BASE], msg="one"), _commit(second_merge, [second_base], msg="two")]
    pr_commits = {(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")]}  # PR 12 has no commit list: a 404
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE), _pr(12, second_merge)],
                       points={BASE: (2, 80.0), MERGE: (1, 84.0), second_base: (2, 80.0), second_merge: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits)
    assert _run(work, fake, _formula(tmp_path)) == 3
    statuses = [pr["status"] for pr in _out(work)["tickets"][0]["prs"]]
    assert statuses == ["ok", "fetch_failed"]


def test_c10_rate_limit_stops_the_run_and_marks_the_rest_fetch_failed(tmp_path):
    second_merge, second_base = sha("merge-2"), sha("base-2")
    commits = [_commit(MERGE, [BASE], msg="one"), _commit(second_merge, [second_base], msg="two")]
    pr_commits = {(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")],
                  (REPO, 12): [_commit(sha("c2"), [second_base], msg="two")]}
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE), _pr(12, second_merge)],
                       points={BASE: (2, 80.0), MERGE: (1, 84.0), second_base: (2, 80.0), second_merge: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits, rate_limit_at=3)
    assert _run(work, fake, _formula(tmp_path)) == 3
    statuses = [pr["status"] for pr in _out(work)["tickets"][0]["prs"]]
    assert statuses == ["fetch_failed", "fetch_failed"]
    # after the stop the run makes no further gh call for the later PR
    assert not [c for c in fake.calls if "pulls/12" in " ".join(c) or second_merge in " ".join(c)]


def test_c10_no_published_run_is_exit_2(tmp_path, capsys):
    work = tmp_path / "work"
    work.mkdir()
    assert _run(work, FakeGh(), _formula(tmp_path)) == 2
    assert "no_run" in capsys.readouterr().err


def test_c10_missing_snapshot_is_exit_2_not_an_empty_file(tmp_path, capsys):
    work, fake = _single_pr_work(tmp_path)
    (work / "snapshots" / f"{snapshot_name(TICKET)}.json").unlink()
    assert _run(work, fake, _formula(tmp_path)) == 2
    assert "no_snapshot" in capsys.readouterr().err
    assert not (work / "runs" / "001" / "arch-delta.json").exists()


@pytest.mark.parametrize("override", [
    {"weights": {"legacy": True, "arch": 0.0}},
    {"weights": {"legacy": float("nan"), "arch": 1.0}},
    {"k": float("inf")},
    {"scale_floors": {"legacy": 0.0, "arch": 0.1}},
    {"scales": {"legacy": -1.0, "arch": 0.8}},
])
def test_c4_bad_formula_constants_are_exit_2(tmp_path, capsys, override):
    work, fake = _single_pr_work(tmp_path)
    path = tmp_path / "bad.json"
    data = {**FORMULA, **override}
    path.write_text(json.dumps(data, allow_nan=True), encoding="utf-8")
    assert _run(work, fake, path) == 2
    assert "bad_formula" in capsys.readouterr().err
    assert fake.calls == []


def test_c4_frozen_zero_scale_uses_the_floor(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, fake, _formula(tmp_path, scales={"legacy": 0.0, "arch": 0.0})) == 0
    out = _out(work)
    assert out["formula"]["scales"] == {"legacy": 0.05, "arch": 0.1}


# ---- C-7 ----------------------------------------------------------------------------------------

def test_c7_top_level_keys_and_formula_block(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    _run(work, fake, _formula(tmp_path))
    out = _out(work)
    assert set(out) == {"kind", "schema_version", "window", "formula", "qmetrics", "summary", "tickets"}
    assert out["kind"] == "mcq-task-arch-delta" and out["schema_version"] == 1
    assert out["window"] == WINDOW
    assert out["formula"] == {
        "code_quality": "code-quality-v1", "legacy": "legacy-quality-v1", "arch": "arch-score-v2",
        "weights": {"legacy": 0.5, "arch": 0.5}, "scales": {"legacy": 0.3, "arch": 0.8},
        "scale_floors": {"legacy": 0.05, "arch": 0.1}, "k": 1.0,
    }
    assert out["qmetrics"] == {"tool_versions": ["0.1.0"]}
    assert out["summary"] == {"arch_unavailable_by_reason": {}, "rebase_unchecked_prs": 0}


def test_c7_ticket_numbers_follow_the_frozen_formula(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    _run(work, fake, _formula(tmp_path))
    ticket = _out(work)["tickets"][0]
    assert ticket["status"] == "ok"
    # legacy: 80 → 90 (ΔL = 10); arch: 80 → 84 (ΔA = 4); delta = 0.5·10/0.3 + 0.5·4/0.8
    assert ticket["code_quality"] == {"delta": 19.17, "legacy_delta": 10.0, "arch_delta": 4.0, "arch_status": "ok"}
    pr = ticket["prs"][0]
    assert pr["base"] == BASE and pr["head"] == MERGE
    assert pr["tool_version"] == "0.1.0"


def test_c7_same_input_is_byte_identical_and_has_no_timestamp(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    _run(work, fake, _formula(tmp_path))
    first = (work / "runs" / "001" / "arch-delta.json").read_bytes()
    _run(work, fake, _formula(tmp_path))
    assert (work / "runs" / "001" / "arch-delta.json").read_bytes() == first
    assert first.endswith(b"\n") and b"generated" not in first and b"_at" not in first


def test_c7_structural_arch_unavailable_is_counted_and_arch_zero(tmp_path):
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={BASE: (2, None), MERGE: (1, None)},
                       commits=SINGLE + [_commit(BASE, [sha("older")])],
                       pr_commits={(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")]})
    assert _run(work, fake, _formula(tmp_path)) == 0
    out = _out(work)
    ticket = out["tickets"][0]
    assert ticket["code_quality"]["arch_status"] == "no_modules"
    assert ticket["code_quality"]["arch_delta"] is None
    assert out["summary"]["arch_unavailable_by_reason"] == {"no_modules": 1}


# ---- C-11 / C-12 --------------------------------------------------------------------------------

def test_c11_output_has_no_token_or_private_path(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    _run(work, fake, _formula(tmp_path))
    text = (work / "runs" / "001" / "arch-delta.json").read_text(encoding="utf-8")
    for needle in ("token", "secret", str(tmp_path)):
        assert needle not in text


def test_c12_taskquality_does_not_import_the_code_quality_module():
    root = Path(__file__).resolve().parent.parent / "src" / "taskquality"
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "code_quality" not in text, path.name


# ---- review fix (#156 PR-2 fix): target rule, notes, pagination, formula numbers, dedup ----------

def _targets_case(tmp_path, arts, commits=None, pr_commits=None):
    commits = SINGLE + [_commit(BASE, [sha("older")])] if commits is None else commits
    pr_commits = {(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")]} if pr_commits is None else pr_commits
    return _work_arts(tmp_path, prs=[_pr(11, MERGE)], arts=arts, commits=commits, pr_commits=pr_commits)


def test_high1_target_is_shared_by_both_points_even_when_a_newer_other_target_is_after(tmp_path):
    """Before has only `src`; after has `src` and a newer `lib`. The shared target is `src`, so Δ is src's (+4), not lib's."""
    arts = [
        ("src", BASE, 2, 80.0, "2026-11-18T10:05:00Z"),
        ("src", MERGE, 1, 84.0, "2026-11-18T10:05:00Z"),
        ("lib", MERGE, 9, 10.0, "2026-11-19T10:05:00Z"),
    ]
    work, fake = _targets_case(tmp_path, arts)
    assert _run(work, fake, _formula(tmp_path)) == 0
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "ok"
    assert pr["source"] == ["artifact:src", "artifact:src"]
    assert pr["arch_delta"] == 4.0


def test_high1_two_shared_targets_is_not_comparable_with_a_note_and_no_delta(tmp_path):
    arts = [
        ("src", BASE, 2, 80.0, "2026-11-18T10:05:00Z"),
        ("lib", BASE, 2, 80.0, "2026-11-18T10:05:00Z"),
        ("src", MERGE, 1, 84.0, "2026-11-18T10:05:00Z"),
        ("lib", MERGE, 1, 84.0, "2026-11-18T10:05:00Z"),
    ]
    work, fake = _targets_case(tmp_path, arts)
    assert _run(work, fake, _formula(tmp_path)) == 0  # not_comparable is structural: complete
    ticket = _out(work)["tickets"][0]
    pr = ticket["prs"][0]
    assert pr["status"] == "not_comparable"
    assert pr["legacy_delta"] is None and pr["arch_delta"] is None
    assert pr["note"] == "multi_target"
    assert pr["source"] == ["artifact", "artifact"]
    assert ticket["status"] == "not_comparable" and ticket["code_quality"] is None


def test_high1_disjoint_targets_are_no_artifact(tmp_path):
    arts = [("src", BASE, 2, 80.0, "2026-11-18T10:05:00Z"), ("lib", MERGE, 1, 84.0, "2026-11-18T10:05:00Z")]
    work, fake = _targets_case(tmp_path, arts)
    assert _run(work, fake, _formula(tmp_path)) == 3
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "no_artifact"
    assert pr["source"] == ["artifact", "artifact"]
    assert "note" not in pr


def test_high1_single_target_repo_keeps_the_plain_path(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, fake, _formula(tmp_path)) == 0
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "ok" and pr["arch_delta"] == 4.0


def test_m34_newest_by_target_skips_expired_and_takes_the_newest_live_one(tmp_path):
    rev = sha("x")
    name = f"mcq-code--acme.alpha--src--20261118--{rev[:7]}"
    items = [
        {"id": 1, "name": name, "created_at": "2026-11-18T10:00:00Z", "expired": False},
        {"id": 2, "name": name, "created_at": "2026-11-19T10:00:00Z", "expired": True},
    ]
    assert _newest_by_target(REPO, items, rev)["src"]["id"] == 1
    items.append({"id": 3, "name": name, "created_at": "2026-11-20T10:00:00Z", "expired": False})
    assert _newest_by_target(REPO, items, rev)["src"]["id"] == 3


def test_m35_rev_mismatch_is_no_artifact_with_artifact_invalid_note_and_base_kept(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    fake.zips[100] = _zip(sha("some-other-commit"), 2, 80.0)  # artifact 100 is the base point
    assert _run(work, fake, _formula(tmp_path)) == 3
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "no_artifact"
    assert pr["note"] == "artifact_invalid"
    assert pr["base"] == BASE and pr["head"] == MERGE  # L-1: a failed PR keeps what it already read
    assert _out(work)["tickets"][0]["status"] == "partial"


def test_l2_broken_zip_is_no_artifact_with_artifact_invalid_note(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    fake.zips[100] = b"not a zip"
    assert _run(work, fake, _formula(tmp_path)) == 3
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "no_artifact" and pr["note"] == "artifact_invalid"


def test_m21_fifty_one_commits_still_flagged_when_the_list_would_be_cut_to_fifty(tmp_path):
    """A real rebase of 51 commits: with per_page=50 the list would be cut and the PR read as N=50 and rebase_merged."""
    commits, pr_commits = _rebase_case(51)
    base = sha("rebased-1")  # in a rebase the merge commit's parent is the previous rebased copy
    work, fake = _work(tmp_path, prs=[_pr(11, MERGE)], points={base: (2, 80.0), MERGE: (1, 84.0)},
                       commits=commits, pr_commits=pr_commits)
    assert _run(work, fake, _formula(tmp_path)) == 0
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "rebase_unchecked"
    assert fake.commit_calls() == [f"repos/{REPO}/commits/{MERGE}"]


def test_m15_formula_constants_follow_the_file_and_integers_stay_integers(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    formula = _formula(tmp_path, k=2, weights={"legacy": 1, "arch": 0})
    assert _run(work, fake, formula) == 0
    text = (work / "runs" / "001" / "arch-delta.json").read_text(encoding="utf-8")
    assert '"k": 2,' in text and '"k": 2.0' not in text
    assert '"legacy": 1\n' in text and '"legacy": 1.0' not in text
    assert '"arch": 0,' in text
    assert _out(work)["formula"]["k"] == 2


def test_m17_negative_zero_is_written_as_zero():
    assert json.dumps(_fmt(-0.00001, 4)) == "0.0"
    assert json.dumps(_fmt(-0.0, 4)) == "0.0"


def test_m18_exact_half_rounds_up_not_to_even():
    assert _fmt(0.125, 2) == 0.13  # Python's round() gives 0.12
    assert _fmt(2.5, 0) == 3.0


def test_m33_unmerged_pr_is_not_in_the_ticket(tmp_path):
    unmerged = _pr(11, MERGE)
    unmerged["merged_at"] = None
    work, fake = _work(tmp_path, prs=[unmerged], points={BASE: (2, 80.0), MERGE: (1, 84.0)},
                       commits=SINGLE + [_commit(BASE, [sha("older")])],
                       pr_commits={(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")]})
    assert _run(work, fake, _formula(tmp_path)) == 0
    ticket = _out(work)["tickets"][0]
    assert ticket["prs"] == []
    assert ticket["status"] == "no_merged_pr"
    assert fake.commit_calls() == []


def test_m36_consecutive_prs_download_each_point_once(tmp_path):
    """Three chained PRs have four points; after(P_k) is before(P_k+1), so only four zip downloads happen."""
    b0, m1, m2, m3 = sha("d0"), sha("d1"), sha("d2"), sha("d3")
    commits = [_commit(m1, [b0], msg="a"), _commit(m2, [m1], msg="b"), _commit(m3, [m2], msg="c")]
    pr_commits = {
        (REPO, 11): [_commit(sha("a1"), [b0], msg="a")],
        (REPO, 12): [_commit(sha("b1"), [m1], msg="b")],
        (REPO, 13): [_commit(sha("c1"), [m2], msg="c")],
    }
    work, fake = _work(tmp_path, prs=[_pr(11, m1), _pr(12, m2), _pr(13, m3)],
                       points={b0: (2, 80.0), m1: (1, 84.0), m2: (1, 85.0), m3: (1, 86.0)},
                       commits=commits, pr_commits=pr_commits)
    assert _run(work, fake, _formula(tmp_path)) == 0
    statuses = [pr["status"] for pr in _out(work)["tickets"][0]["prs"]]
    assert statuses == ["ok", "ok", "ok"]
    downloads = [c for c in fake.calls if len(c) >= 3 and c[1] == "api" and c[2].endswith("/zip")]
    assert len(downloads) == 4


# ---- #130 C-9: the listing cache and run.json are untouched here ----------------------------------

def test_c130_listing_cache_keeps_only_items_and_error(tmp_path):
    """C-9: collect-arch-delta drops the third value; its cache stays {"items", "error"} and its run.json gains no key."""
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, fake, _formula(tmp_path)) == 0
    caches = list((work / "arch-delta-cache").glob("artifacts-*.json"))
    assert len(caches) == 1
    doc = json.loads(caches[0].read_text(encoding="utf-8"))
    assert set(doc) == {"items", "error"}
    assert doc["error"] is None
    assert "list_errors" not in json.loads((work / "runs" / "001" / "run.json").read_text(encoding="utf-8"))


# ---- C-13 (#118) formula_mismatch: a point scored by another arch formula than the collector's ----------------------

def _pair_work(tmp_path, before: tuple, after: tuple):
    """The single-PR case with each point's (formula_version, tool_version) given."""
    arts = [
        ("src", BASE, 2, 80.0, "2026-11-18T10:05:00Z", *before),
        ("src", MERGE, 1, 84.0, "2026-11-18T10:05:00Z", *after),
    ]
    return _work_arts(
        tmp_path,
        prs=[_pr(11, MERGE)],
        arts=arts,
        commits=[_commit(MERGE, [BASE], msg="one"), _commit(BASE, [sha("older")])],
        pr_commits={(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")]},
    )


@pytest.mark.parametrize("formula", ["arch-score-v1", "arch-score-v3"])
def test_c13_both_points_on_a_foreign_formula_are_formula_mismatch(tmp_path, formula):
    work, fake = _pair_work(tmp_path, (formula, "0.1.0"), (formula, "0.1.0"))
    assert _run(work, fake, _formula(tmp_path)) == 0
    out = _out(work)
    assert out["formula"]["arch"] == ARCH_VERSION == "arch-score-v2"
    assert out["summary"]["arch_unavailable_by_reason"] == {"not_comparable": 1}
    ticket = out["tickets"][0]
    assert ticket["status"] == "ok"
    assert ticket["code_quality"]["arch_delta"] is None
    assert ticket["code_quality"]["arch_status"] == "not_comparable"
    assert ticket["code_quality"]["legacy_delta"] is not None
    pr = ticket["prs"][0]
    assert pr["status"] == "not_comparable"
    assert pr["note"] == "formula_mismatch"
    assert pr["tool_version"] == "0.1.0"
    assert pr["legacy_delta"] is not None and pr["arch_delta"] is None


@pytest.mark.parametrize("points", [
    (("arch-score-v1", "0.1.0"), (ARCH_VERSION, "0.1.0")),  # before foreign, after current
    ((ARCH_VERSION, "0.1.0"), ("arch-score-v1", "0.1.0")),  # before current, after foreign
], ids=["before-foreign", "after-foreign"])
def test_c13_one_point_on_a_foreign_formula_is_formula_mismatch(tmp_path, points):
    work, fake = _pair_work(tmp_path, *points)
    assert _run(work, fake, _formula(tmp_path)) == 0
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "not_comparable" and pr["note"] == "formula_mismatch"
    assert pr["tool_version"] == "0.1.0"
    assert pr["legacy_delta"] is not None and pr["arch_delta"] is None


def test_c13_mixed_ticket_one_comparable_one_formula_mismatch_is_partial(tmp_path):
    merge2 = sha("m2")
    arts = [
        ("src", BASE, 2, 80.0, "2026-11-18T10:05:00Z", ARCH_VERSION, "0.1.0"),
        ("src", MERGE, 1, 84.0, "2026-11-18T10:05:00Z", ARCH_VERSION, "0.1.0"),
        ("src", merge2, 1, 86.0, "2026-11-18T10:05:00Z", "arch-score-v1", "0.1.0"),
    ]
    work, fake = _work_arts(
        tmp_path,
        prs=[_pr(11, MERGE), _pr(12, merge2)],
        arts=arts,
        commits=[_commit(MERGE, [BASE], msg="one"), _commit(merge2, [MERGE], msg="two"), _commit(BASE, [sha("older")])],
        pr_commits={(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")],
                    (REPO, 12): [_commit(sha("c2"), [MERGE], msg="two")]},
    )
    assert _run(work, fake, _formula(tmp_path)) == 0
    ticket = _out(work)["tickets"][0]
    assert ticket["status"] == "partial"
    assert ticket["code_quality"] is None
    assert ticket["partial_sum"]["arch_delta"] == 4.0
    assert ticket["prs"][0]["status"] == "ok"
    assert ticket["prs"][1]["status"] == "not_comparable"
    assert ticket["prs"][1]["note"] == "formula_mismatch"
    assert ticket["prs"][1]["legacy_delta"] is not None and ticket["prs"][1]["arch_delta"] is None


def test_c13_n_over_max_with_formula_mismatch_preserves_both(tmp_path):
    arts = [
        ("src", BASE, 2, 80.0, "2026-11-18T10:05:00Z", "arch-score-v1", "0.1.0"),
        ("src", MERGE, 1, 84.0, "2026-11-18T10:05:00Z", "arch-score-v1", "0.1.0"),
    ]
    work, fake = _work_arts(
        tmp_path,
        prs=[_pr(11, MERGE)],
        arts=arts,
        commits=[_commit(MERGE, [BASE], msg="squash"), _commit(BASE, [sha("older")])],
        pr_commits={(REPO, 11): [_commit(sha(f"c{i}"), [BASE], msg=f"m{i}") for i in range(51)]},
    )
    assert _run(work, fake, _formula(tmp_path)) == 0
    out = _out(work)
    assert out["summary"]["rebase_unchecked_prs"] == 1
    ticket = out["tickets"][0]
    assert ticket["flags"] == ["rebase_unchecked"]
    assert ticket["status"] == "ok"
    assert ticket["code_quality"]["arch_delta"] is None
    assert ticket["code_quality"]["arch_status"] == "not_comparable"
    pr = ticket["prs"][0]
    assert pr["status"] == "rebase_unchecked"
    assert pr["note"] == "formula_mismatch"
    assert pr["tool_version"] == "0.1.0"
    assert pr["legacy_delta"] is not None and pr["arch_delta"] is None


def test_c13_tool_version_only_difference_has_no_formula_note(tmp_path):
    work, fake = _pair_work(tmp_path, (ARCH_VERSION, "0.1.0"), (ARCH_VERSION, "0.2.0"))
    assert _run(work, fake, _formula(tmp_path)) == 0
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "not_comparable"
    assert "note" not in pr


def test_c13_current_formula_on_both_points_is_still_ok(tmp_path):
    work, fake = _pair_work(tmp_path, (ARCH_VERSION, "0.1.0"), (ARCH_VERSION, "0.1.0"))
    assert _run(work, fake, _formula(tmp_path)) == 0
    pr = _out(work)["tickets"][0]["prs"][0]
    assert pr["status"] == "ok" and "note" not in pr


# ---- C-9 (#118) frozen versions: the formula bump does not touch the schema or the code-quality constants ----------

def test_c9_frozen_versions_after_the_formula_bump():
    from qmetrics import REPO_SCHEMA_VERSION
    from qmetrics.arch_score import SCORE_FORMULA_VERSION
    from qmetrics.code_quality import FORMULA_VERSION
    from mcqweekly.collect_arch_delta import DELTA_SCHEMA_VERSION

    assert SCORE_FORMULA_VERSION == ARCH_VERSION == "arch-score-v2"
    assert REPO_SCHEMA_VERSION == 1
    assert FORMULA_VERSION == "code-quality-v1"
    assert DELTA_SCHEMA_VERSION == 1


# ---- #211: a ticket's PRs are the merged PRs its own report lists (REPORT-i211-arch.md §4, C-1..C-10) ------------
# The test names say i211 because C-1..C-10 above are #156's contract numbers.

FOREIGN = 12  # a merged PR of the same repo that the ticket's report does not list
FOREIGN_BASE, FOREIGN_MERGE = sha("foreign-base-1"), sha("foreign-merge-1")


def _report_row(number: int, state: str = "merged") -> dict:
    return {"pr": f"{REPO}#{number}", "state": state}


def _two_pr_work(tmp_path: Path, *, prs=None, points=None, **kw):
    """PR 11 and PR 12, both merged in the snapshot, both with artifacts unless `points` leaves PR 12 out."""
    prs = prs if prs is not None else [_pr(11, MERGE), _pr(FOREIGN, FOREIGN_MERGE)]
    if points is None:
        points = {BASE: (2, 80.0), MERGE: (1, 84.0), FOREIGN_BASE: (2, 80.0), FOREIGN_MERGE: (5, 60.0)}
    return _work(
        tmp_path, prs=prs, points=points,
        commits=[_commit(MERGE, [BASE], msg="one"), _commit(FOREIGN_MERGE, [FOREIGN_BASE], msg="two"),
                 _commit(BASE, [sha("older")]), _commit(FOREIGN_BASE, [sha("older")])],
        pr_commits={(REPO, 11): [_commit(sha("c1"), [BASE], msg="one")],
                    (REPO, FOREIGN): [_commit(sha("c12"), [FOREIGN_BASE], msg="two")]},
        **kw,
    )


def _add_ticket(work: Path, number: int, prs: list[dict], report_prs: list[dict]) -> None:
    """Write (or overwrite) the report and snapshot of ticket acme/alpha#<number> in the published run."""
    ticket = f"acme/alpha#{number}"
    (work / "runs" / "001" / "reports" / f"acme.alpha__{number}.json").write_text(
        json.dumps({"ticket": ticket, "prs": report_prs}), encoding="utf-8")
    snap = {"kind": "taskquality-snapshot", "schema_version": 1, "ticket": ticket, "prs": prs}
    (work / "snapshots" / f"{snapshot_name(ticket)}.json").write_text(json.dumps(snap), encoding="utf-8")


def _scored(prs: list[dict]) -> dict:
    """The report `collect` writes for this snapshot: scored by the real score_ticket."""
    return score_ticket({"kind": "taskquality-snapshot", "schema_version": 1, "ticket": TICKET, "prs": prs}, None, DEFAULT_CONFIG)


def test_i211_c1_report_limits_the_ticket_to_the_prs_it_lists(tmp_path):
    work, fake = _two_pr_work(tmp_path, report_prs=[_report_row(11)])
    assert _run(work, fake, _formula(tmp_path)) == 0
    ticket = _out(work)["tickets"][0]
    assert [p["pr"] for p in ticket["prs"]] == [11]
    solo, solo_fake = _single_pr_work(tmp_path / "solo")
    assert _run(solo, solo_fake, _formula(tmp_path)) == 0
    assert ticket["code_quality"] == _out(solo)["tickets"][0]["code_quality"]


def test_i211_c2_an_excluded_pr_is_never_fetched(tmp_path):
    work, fake = _two_pr_work(tmp_path, report_prs=[_report_row(11)])
    assert _run(work, fake, _formula(tmp_path)) == 0
    assert not [c for c in fake.calls if f"pulls/{FOREIGN}" in " ".join(c) or FOREIGN_MERGE in " ".join(c)]


def test_i211_c3_an_excluded_pr_without_artifact_does_not_make_the_ticket_partial(tmp_path):
    work, fake = _two_pr_work(tmp_path, report_prs=[_report_row(11)], points={BASE: (2, 80.0), MERGE: (1, 84.0)})
    assert _run(work, fake, _formula(tmp_path)) == 0
    assert _out(work)["tickets"][0]["status"] == "ok"


def test_i211_c4_snapshot_merged_but_report_lists_none_is_no_merged_pr_and_null_in_the_table(tmp_path):
    prs = [{**_pr(FOREIGN, FOREIGN_MERGE), "title": "unrelated change", "body": ""}]
    report = _scored(prs)
    assert report["prs"] == []
    work, fake = _work(tmp_path, prs=prs, points={FOREIGN_BASE: (2, 80.0), FOREIGN_MERGE: (5, 60.0)},
                       commits=[_commit(FOREIGN_MERGE, [FOREIGN_BASE])],
                       pr_commits={(REPO, FOREIGN): [_commit(sha("c12"), [FOREIGN_BASE], msg="two")]}, report_prs=[])
    (work / "runs" / "001" / "reports" / "acme.alpha__10.json").write_text(json.dumps(report), encoding="utf-8")
    assert _run(work, fake, _formula(tmp_path)) == 0
    delta = _out(work)
    assert delta["tickets"][0]["status"] == "no_merged_pr"
    assert delta["tickets"][0]["code_quality"] is None and delta["tickets"][0]["prs"] == []
    summary = build_table([report], WINDOW, arch_delta=delta)["summary"]
    assert summary["code_quality_delta_null_rows"] == 1
    assert summary["arch_delta_sum"] is None


def test_i211_c5_the_report_decides_not_the_title(tmp_path):
    prs = [{**_pr(11, MERGE), "title": "unrelated change"}, {**_pr(FOREIGN, FOREIGN_MERGE), "title": "feat: closes #10"}]
    work, fake = _two_pr_work(tmp_path, prs=prs, report_prs=[_report_row(11)])
    assert _run(work, fake, _formula(tmp_path)) == 0
    assert [p["pr"] for p in _out(work)["tickets"][0]["prs"]] == [11]


def test_i211_c6_a_pr_counts_only_for_tickets_whose_report_lists_it(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    _add_ticket(work, 10, [_pr(11, MERGE)], [])
    _add_ticket(work, 11, [_pr(11, MERGE)], [_report_row(11)])
    assert _run(work, fake, _formula(tmp_path)) == 0
    by_ticket = {t["ticket"]: t for t in _out(work)["tickets"]}
    assert by_ticket[TICKET]["prs"] == [] and by_ticket[TICKET]["status"] == "no_merged_pr"
    assert [p["pr"] for p in by_ticket["acme/alpha#11"]["prs"]] == [11]
    _add_ticket(work, 10, [_pr(11, MERGE)], [_report_row(11)])
    assert _run(work, fake, _formula(tmp_path)) == 0
    assert [[p["pr"] for p in t["prs"]] for t in _out(work)["tickets"]] == [[11], [11]]


def test_i211_c7_only_merged_rows_of_the_report_count(tmp_path):
    closed = {**_pr(13, sha("closed-13")), "merged_at": None, "state": "closed"}
    prs = [_pr(11, MERGE), _pr(FOREIGN, FOREIGN_MERGE), closed]
    report = [_report_row(11), _report_row(FOREIGN, state="open"), _report_row(13, state="closed_unmerged")]
    work, fake = _two_pr_work(tmp_path, prs=prs, report_prs=report)
    assert _run(work, fake, _formula(tmp_path)) == 0
    assert [p["pr"] for p in _out(work)["tickets"][0]["prs"]] == [11]
    assert not [c for c in fake.calls if "pulls/13" in " ".join(c)]


def test_i211_c11_same_number_in_another_repo_is_not_the_reports_pr(tmp_path):
    beta = {**_pr(11, sha("beta-merge-11")), "id": "acme/beta#11"}
    work, fake = _two_pr_work(tmp_path, prs=[_pr(11, MERGE), beta], report_prs=[_report_row(11)])
    assert _run(work, fake, _formula(tmp_path)) == 0
    assert [p["pr"] for p in _out(work)["tickets"][0]["prs"]] == [11]
    assert not [c for c in fake.calls if "acme/beta" in " ".join(c) or sha("beta-merge-11") in " ".join(c)]


def test_i211_c8_report_merged_but_snapshot_not_is_no_snapshot_and_no_file_is_written(tmp_path, capsys):
    prs = [_pr(11, MERGE), {**_pr(FOREIGN, FOREIGN_MERGE), "merged_at": None}]
    work, fake = _two_pr_work(tmp_path, prs=prs, report_prs=[_report_row(11), _report_row(FOREIGN)])
    assert _run(work, fake, _formula(tmp_path)) == 2
    assert "no_snapshot" in capsys.readouterr().err
    assert not (work / "runs" / "001" / "arch-delta.json").exists()


def test_i211_c8_exit_2_leaves_an_earlier_arch_delta_byte_for_byte(tmp_path):
    prs = [_pr(11, MERGE), {**_pr(FOREIGN, FOREIGN_MERGE), "merged_at": None}]
    work, fake = _two_pr_work(tmp_path, prs=prs, report_prs=[_report_row(11), _report_row(FOREIGN)])
    previous = b'{"kept": true}\n'
    (work / "runs" / "001" / "arch-delta.json").write_bytes(previous)
    assert _run(work, fake, _formula(tmp_path)) == 2
    assert (work / "runs" / "001" / "arch-delta.json").read_bytes() == previous


@pytest.mark.parametrize("body", [
    {"ticket": TICKET},
    {"ticket": TICKET, "prs": "11"},
    {"ticket": TICKET, "prs": [{"state": "merged"}]},
    {"ticket": TICKET, "prs": [{"pr": f"{REPO}#11"}]},
], ids=["no-prs", "prs-not-a-list", "row-without-pr", "row-without-state"])
def test_i211_c9_a_report_without_a_valid_prs_list_is_no_run_exit_2(tmp_path, capsys, body):
    work, fake = _single_pr_work(tmp_path)
    (work / "runs" / "001" / "reports" / "acme.alpha__10.json").write_text(json.dumps(body), encoding="utf-8")
    assert _run(work, fake, _formula(tmp_path)) == 2
    err = capsys.readouterr().err
    assert "no_run" in err and "prs" in err


def test_i211_c10_a_scored_report_joins_with_no_unjoined_row(tmp_path):
    prs = [{**_pr(11, MERGE), "title": "feat: x, closes #10", "body": ""},
           {**_pr(FOREIGN, FOREIGN_MERGE), "title": "unrelated change", "body": ""}]
    report = _scored(prs)
    work, fake = _two_pr_work(tmp_path, prs=prs)
    (work / "runs" / "001" / "reports" / "acme.alpha__10.json").write_text(json.dumps(report), encoding="utf-8")
    assert _run(work, fake, _formula(tmp_path)) == 0
    delta = _out(work)
    population = [{"pr": p["pr"], "additions": 1, "deletions": 1} for p in report["prs"] if p["state"] == "merged"]
    _rows, unjoined = join_population([report], delta["tickets"], {"prs": population})
    assert unjoined == 0
