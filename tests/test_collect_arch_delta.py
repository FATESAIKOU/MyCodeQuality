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

from mcqweekly.cli import main
from mcqweekly.shared import snapshot_name
from qmetrics.code_quality import LEGACY_RATIO_KEYS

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


def _zip(rev: str, legacy_num: int, arch: float) -> bytes:
    """A code artifact: index.json plus qmetrics-repo.json with six ratios (num/10 each) and an arch score."""
    payload = {
        "kind": "qmetrics-repo", "schema_version": 1, "repo": REPO, "rev": rev, "target": "src",
        "applicable": True, "tool_version": "0.1.0", "counts": {"files": 1},
        "ratios": {key: {"num": legacy_num, "den": 10} for key in LEGACY_RATIO_KEYS},
        "arch_score": {"status": "ok", "formula_version": "1", "score": arch},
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
            return json.dumps(self.pr_commits[(repo, number)]), "", 0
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

    points: commit sha → (legacy ratio numerator out of 10, arch score)."""
    work = tmp_path / "work"
    run = work / "runs" / "001"
    (run / "reports").mkdir(parents=True)
    (work / "out.json").write_text(json.dumps({"current": "runs/001"}), encoding="utf-8")
    (run / "run.json").write_text(json.dumps({"window": WINDOW}), encoding="utf-8")
    (run / "reports" / "acme.alpha__10.json").write_text(json.dumps({"ticket": TICKET}), encoding="utf-8")
    (work / "snapshots").mkdir()
    snap = {"kind": "taskquality-snapshot", "schema_version": 1, "ticket": TICKET, "prs": prs}
    (work / "snapshots" / f"{snapshot_name(TICKET)}.json").write_text(json.dumps(snap), encoding="utf-8")
    artifacts, zips = [], {}
    for i, (point, (legacy_num, arch)) in enumerate(points.items()):
        aid = 100 + i
        artifacts.append({"id": aid, "name": f"mcq-code--acme.alpha--src--20261118--{point[:7]}",
                          "created_at": "2026-11-18T10:05:00Z", "expired": False})
        zips[aid] = _zip(point, legacy_num, arch)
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
    assert pr["source"] == ["artifact", "artifact"]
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
        "code_quality": "code-quality-v1", "legacy": "legacy-quality-v1", "arch": "arch-score-v1",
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
