"""mcq-weekly collect-code (#120): cross-repo code artifact collection, verification, and arch-weekly.

All tests are synthetic (FakeGh text & binary runner, fake clock, synthetic zips). Zero network calls.
"""

import hashlib
import io
import json
import os
import stat
import zipfile
from pathlib import Path

from mcqreport.names import repo_slug
from mcqweekly.cli import main
from weekly_helpers import write_repos

R1 = "acme/alpha"
R2 = "acme/beta"
WEEK = "2026-W47"  # 2026-11-16 .. 2026-11-23
PREV_WEEK = "2026-W46"  # 2026-11-09 .. 2026-11-16
DAY_CURR = "20261118"
DAY_PREV = "20261111"
REV1 = "a1b2c3d" + "0" * 33
REV2 = "b2c3d4e" + "0" * 33
COMMIT_CURR = "2026-11-18T10:00:00Z"
COMMIT_PREV = "2026-11-11T10:00:00Z"
CREATED_CURR = "2026-11-18T10:05:00Z"
CREATED_PREV = "2026-11-11T10:05:00Z"


def _dump(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, indent=2).encode("utf-8")


def _qmetrics_payload(repo: str, rev: str, score: float = 88.5, status: str = "ok") -> dict:
    applicable = status != "not_applicable"
    base = {
        "kind": "qmetrics-repo",
        "schema_version": 1,
        "repo": repo,
        "rev": rev,
        "target": "src",
        "applicable": applicable,
        "scoring_version": "1",
        "tool_version": "0.1.0",
        "languages": ["python"],
        "modules_scored": 5,
        "src_failures": 0,
        "arch_score": {
            "status": status,
            "formula_version": "1",
            "score": score if status == "ok" else None,
            "raw_score": score if status == "ok" else None,
            "grade": "B" if status == "ok" else None,
            "components": {
                "cohesion": 90.0,
                "cycle": 85.0,
                "coupling": 88.0,
                "complexity": 91.0,
            }
            if status == "ok"
            else None,
            "weights": {
                "cohesion": 0.25,
                "cycle": 0.25,
                "coupling": 0.25,
                "complexity": 0.25,
            }
            if status == "ok"
            else None,
            "worst_modules": [],
        },
    }
    if status == "src_failures":
        base["src_failures"] = 1
        base["parse_failures"] = [{"scope": "src", "file": "src/bad.py", "error": "SyntaxError"}]
    return base


def make_code_zip(
    repo: str,
    rev: str,
    *,
    target: str = "src",
    score: float = 88.5,
    status: str = "ok",
    report: str = "code",
    tamper_sha: bool = False,
    extra_file: str | None = None,
    zip_entries: list[tuple[str, bytes]] | None = None,
    symlink_entry: str | None = None,
    duplicate_entry: bool = False,
) -> bytes:
    qm_bytes = _dump(_qmetrics_payload(repo, rev, score=score, status=status))
    sha = hashlib.sha256(qm_bytes).hexdigest()
    if tamper_sha:
        sha = "0" * 64
    idx_obj = {
        "kind": "mcq-report-index",
        "schema_version": 1,
        "report": report,
        "repo": repo,
        "rev": rev,
        "target": target,
        "qmetrics_ref": "main",
        "python_version": "3.12",
        "files": [{"name": "qmetrics-repo.json", "kind": "qmetrics-repo", "schema_version": 1, "sha256": sha}],
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        if zip_entries is not None:
            for name, content in zip_entries:
                zf.writestr(name, content)
        else:
            zf.writestr("index.json", _dump(idx_obj))
            zf.writestr("qmetrics-repo.json", qm_bytes)
            if duplicate_entry:
                zf.writestr("qmetrics-repo.json", qm_bytes)
            if extra_file:
                zf.writestr(extra_file, b"{}")
            if symlink_entry:
                zi = zipfile.ZipInfo(symlink_entry)
                zi.create_system = 3
                zi.external_attr = (0o120777 << 16)
                zf.writestr(zi, b"/etc/passwd")
    return buf.getvalue()


class FakeGh:
    """Synthetic gh text & bytes runner for collect-code."""

    def __init__(self, artifacts_by_repo=None, zips_by_id=None, commits=None, rate_limit_at=None, list_fail_repos=None):
        self.artifacts_by_repo = artifacts_by_repo or {}
        self.zips_by_id = zips_by_id or {}
        self.commits = commits or {}
        self.rate_limit_at = rate_limit_at
        self.list_fail_repos = set(list_fail_repos or ())
        self.calls: list[list[str]] = []
        self.remaining = 5000

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv == ["gh", "api", "rate_limit"]:
            return json.dumps({"resources": {"core": {"remaining": self.remaining, "reset": 100}}}), "", 0
        if self.rate_limit_at is not None and len(self.calls) >= self.rate_limit_at:
            return "", "gh: API rate limit exceeded (HTTP 429)", 1
        if len(argv) >= 4 and argv[2] == "--paginate" and argv[3].startswith("repos/"):
            repo = argv[3].split("/")[1] + "/" + argv[3].split("/")[2]
            if repo in self.list_fail_repos:
                return "", "HTTP 403 Forbidden", 1
            return json.dumps({"artifacts": self.artifacts_by_repo.get(repo, [])}), "", 0
        if len(argv) >= 3 and argv[1] == "api" and "/commits/" in argv[2]:
            parts = argv[2].split("/")
            repo, rev = f"{parts[1]}/{parts[2]}", parts[4]
            date = self.commits.get((repo, rev))
            if date is None:
                return "", "HTTP 404 Not Found", 1
            return json.dumps({"sha": rev, "commit": {"committer": {"date": date}}}), "", 0
        return "", "unexpected argv", 1

    def run_bytes(self, argv):
        self.calls.append(list(argv))
        if len(argv) >= 3 and argv[1] == "api" and argv[2].endswith("/zip"):
            aid = int(argv[2].split("/")[-2])
            data = self.zips_by_id.get(aid)
            if data is None:
                return b"", "HTTP 404", 1
            return data, "", 0
        return b"", "unexpected bytes argv", 1


class FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.slept: list[float] = []

    def time(self):
        return self.t

    def sleep(self, s: float):
        self.slept.append(s)
        self.t += s


def _run_cli(argv, gh=None, clock=None):
    c = clock or FakeClock()
    return main(
        argv,
        runner=gh,
        bytes_runner=gh.run_bytes if gh else None,
        sleeper=c.sleep,
        time_func=c.time,
    )


def _setup_two_repo_env(tmp_path: Path, *, include_prev: bool = True):
    repos_file = write_repos(tmp_path / "repos.json", [R1, R2])
    work = tmp_path / "work"
    arts = {
        R1: [
            {"id": 101, "name": f"mcq-code--{repo_slug(R1)}--src--{DAY_CURR}--{REV1[:7]}", "created_at": CREATED_CURR, "expired": False},
        ],
        R2: [
            {"id": 201, "name": f"mcq-code--{repo_slug(R2)}--src--{DAY_CURR}--{REV2[:7]}", "created_at": CREATED_CURR, "expired": False},
        ],
    }
    zips = {
        101: make_code_zip(R1, REV1, score=90.0),
        201: make_code_zip(R2, REV2, score=80.0),
    }
    commits = {(R1, REV1): COMMIT_CURR, (R2, REV2): COMMIT_CURR}
    if include_prev:
        arts[R1].append({"id": 100, "name": f"mcq-code--{repo_slug(R1)}--src--{DAY_PREV}--{REV1[:7]}", "created_at": CREATED_PREV, "expired": False})
        arts[R2].append({"id": 200, "name": f"mcq-code--{repo_slug(R2)}--src--{DAY_PREV}--{REV2[:7]}", "created_at": CREATED_PREV, "expired": False})
        zips[100] = make_code_zip(R1, REV1, score=85.0)
        zips[200] = make_code_zip(R2, REV2, score=75.0)
        commits[(R1, REV1)] = COMMIT_CURR  # same rev or different; let's use distinct prev rev
    return repos_file, work, arts, zips, commits


# --- C-1: Pre-flight validation --------------------------------------------------------------------

def test_c1_bad_args_and_privacy_exit_2_zero_gh(tmp_path, capsys):
    repos_file = write_repos(tmp_path / "repos.json", [R1])
    gh = FakeGh()
    # Invalid --week
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", "2026-W99", "--work", str(tmp_path / "w")], gh) == 2
    assert "mcq-weekly: error" in capsys.readouterr().err
    # Invalid --min-interval
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(tmp_path / "w"), "--min-interval", "-1"], gh) == 2
    assert "mcq-weekly: error" in capsys.readouterr().err
    # --work inside git repo
    git_dir = tmp_path / "repo"
    (git_dir / ".git").mkdir(parents=True)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(git_dir / "w")], gh) == 2
    assert len(gh.calls) == 0


# --- C-2: Filtering, dedup by artifact_name, keep all in-window, expired ---------------------------

def test_c2_dedup_by_name_keeps_all_in_window_and_expired(tmp_path):
    repos_file = write_repos(tmp_path / "repos.json", [R1, R2])
    work = tmp_path / "work"
    same_name = f"mcq-code--{repo_slug(R1)}--src--{DAY_CURR}--{REV1[:7]}"
    other_target = f"mcq-code--{repo_slug(R1)}--lib--{DAY_CURR}--{REV2[:7]}"
    gh = FakeGh(
        artifacts_by_repo={
            R1: [
                {"id": 10, "name": same_name, "created_at": "2026-11-18T08:00:00Z", "expired": False},
                {"id": 11, "name": same_name, "created_at": "2026-11-18T09:00:00Z", "expired": False},  # newer wins
                {"id": 12, "name": other_target, "created_at": "2026-11-18T09:30:00Z", "expired": False},
            ],
            R2: [
                {"id": 20, "name": f"mcq-code--{repo_slug(R2)}--src--{DAY_CURR}--{REV2[:7]}", "created_at": CREATED_CURR, "expired": True},
            ],
        },
        zips_by_id={
            11: make_code_zip(R1, REV1, target="src", score=92.0),
            12: make_code_zip(R1, REV2, target="lib", score=81.0),
        },
        commits={(R1, REV1): COMMIT_CURR, (R1, REV2): "2026-11-18T11:00:00Z"},
    )
    code = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh)
    assert code == 3  # R2 all expired
    run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert run_meta["repo_reasons"][R2] == "expired"
    arts = json.loads((work / "runs" / "001" / "artifacts" / "artifacts.json").read_text())["artifacts"]
    paths = {a["path"] for a in arts}
    assert paths == {"11", "12"}  # 10 deduped out, both targets kept


# --- C-3: Zip security & cache hygiene -------------------------------------------------------------

def test_c3_zip_slip_symlink_duplicate_and_cache_symlink(tmp_path):
    repos_file = write_repos(tmp_path / "repos.json", [R1])
    work = tmp_path / "work"
    name = f"mcq-code--{repo_slug(R1)}--src--{DAY_CURR}--{REV1[:7]}"
    for bad_zip in (
        make_code_zip(R1, REV1, zip_entries=[("../evil.json", b"{}")]),
        make_code_zip(R1, REV1, symlink_entry="link.json"),
        make_code_zip(R1, REV1, duplicate_entry=True),
    ):
        gh = FakeGh({R1: [{"id": 31, "name": name, "created_at": CREATED_CURR, "expired": False}]}, {31: bad_zip})
        w = tmp_path / f"w_{len(os.listdir(tmp_path))}"
        assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(w), "--min-interval", "0"], gh) == 3
        run_meta = json.loads((w / "runs" / "001" / "run.json").read_text())
        assert len(run_meta["failed"]) == 1

    # Cache symlink -> exit 2
    (work / "artifacts").mkdir(parents=True)
    os.symlink("/tmp/nowhere", work / "artifacts" / "31")
    gh2 = FakeGh({R1: [{"id": 31, "name": name, "created_at": CREATED_CURR, "expired": False}]})
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh2) == 2


# --- C-4: Verification & failure isolation ---------------------------------------------------------

def test_c4_verify_failures_isolated_and_exit_3(tmp_path):
    repos_file = write_repos(tmp_path / "repos.json", [R1, R2])
    work = tmp_path / "work"
    gh = FakeGh(
        artifacts_by_repo={
            R1: [{"id": 41, "name": f"mcq-code--{repo_slug(R1)}--src--{DAY_CURR}--{REV1[:7]}", "created_at": CREATED_CURR, "expired": False}],
            R2: [{"id": 42, "name": f"mcq-code--{repo_slug(R2)}--src--{DAY_CURR}--{REV2[:7]}", "created_at": CREATED_CURR, "expired": False}],
        },
        zips_by_id={
            41: make_code_zip(R1, REV1, tamper_sha=True),
            42: make_code_zip(R2, REV2, score=84.0),
        },
        commits={(R2, REV2): COMMIT_CURR},
    )
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 3
    report = json.loads((work / "runs" / "001" / "arch-weekly.json").read_text())
    by_repo = {r["repo"]: r for r in report["repos"]}
    assert by_repo[R1]["status"] == "missing_artifact"
    assert by_repo[R2]["status"] == "ok"


# --- C-5: committed_at UTC normalization, mismatch, & cache ----------------------------------------

def test_c5_committed_at_tz_normalization_and_cache(tmp_path):
    repos_file = write_repos(tmp_path / "repos.json", [R1])
    work = tmp_path / "work"
    name = f"mcq-code--{repo_slug(R1)}--src--{DAY_CURR}--{REV1[:7]}"
    gh = FakeGh(
        artifacts_by_repo={R1: [{"id": 51, "name": name, "created_at": CREATED_CURR, "expired": False}]},
        zips_by_id={51: make_code_zip(R1, REV1)},
        commits={(R1, REV1): "2026-11-19T02:30:00+08:00"},  # UTC is 2026-11-18T18:30:00Z -> matches DAY_CURR
    )
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 0
    arts = json.loads((work / "runs" / "001" / "artifacts" / "artifacts.json").read_text())["artifacts"]
    assert arts[0]["committed_at"] == "2026-11-18T18:30:00Z"

    # Second run hits commit cache (0 commit API calls)
    gh2 = FakeGh(
        artifacts_by_repo={R1: [{"id": 51, "name": name, "created_at": CREATED_CURR, "expired": False}]},
    )
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh2) == 0
    assert json.loads((work / "runs" / "002" / "run.json").read_text())["commit_api_calls"] == 0


# --- C-6: End-to-end, --prev, no --prev, --collect-only, exit 3 status rule ------------------------

def test_c6_e2e_no_prev_and_collect_only(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=True)
    # Give prev artifacts a distinct rev so scores differ
    rev1_p = "c3d4e5f" + "0" * 33
    rev2_p = "d4e5f6a" + "0" * 33
    arts[R1][1]["name"] = f"mcq-code--{repo_slug(R1)}--src--{DAY_PREV}--{rev1_p[:7]}"
    arts[R2][1]["name"] = f"mcq-code--{repo_slug(R2)}--src--{DAY_PREV}--{rev2_p[:7]}"
    zips[100] = make_code_zip(R1, rev1_p, score=85.0)
    zips[200] = make_code_zip(R2, rev2_p, score=75.0)
    commits[(R1, rev1_p)] = COMMIT_PREV
    commits[(R2, rev2_p)] = COMMIT_PREV

    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 0
    out = json.loads((work / "out.json").read_text())
    assert out["current"] == "runs/001"
    report = json.loads((work / "runs" / "001" / "arch-weekly.json").read_text())
    assert all(r["status"] == "ok" for r in report["repos"])
    assert all("delta_status" in r for r in report["repos"])
    assert (work / "runs" / "001" / "arch-weekly.md").exists()

    # --collect-only: does not write arch-weekly.json or update out.json
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 0
    assert not (work / "runs" / "002" / "arch-weekly.json").exists()
    assert json.loads((work / "out.json").read_text())["current"] == "runs/001"


def test_c6_exit_0_on_not_applicable(tmp_path):
    repos_file = write_repos(tmp_path / "repos.json", [R1])
    work = tmp_path / "work"
    gh = FakeGh(
        artifacts_by_repo={R1: [{"id": 61, "name": f"mcq-code--{repo_slug(R1)}--src--{DAY_CURR}--{REV1[:7]}", "created_at": CREATED_CURR, "expired": False}]},
        zips_by_id={61: make_code_zip(R1, REV1, status="not_applicable")},
        commits={(R1, REV1): COMMIT_CURR},
    )
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 0


# --- C-7: Offline mode -----------------------------------------------------------------------------

def test_c7_offline_rebuilds_identically_and_missing_manifest_exits_2(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 0
    gh_off = FakeGh()
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--offline", "--min-interval", "0"], gh_off) == 0
    assert len(gh_off.calls) == 0
    assert (work / "runs" / "001" / "arch-weekly.json").read_bytes() == (work / "runs" / "002" / "arch-weekly.json").read_bytes()

    # Missing manifest -> exit 2
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(tmp_path / "empty_w"), "--offline"], gh_off) == 2


# --- C-8: Pacing & RateLimitStop -------------------------------------------------------------------

def test_c8_rate_limit_aborts_and_publishes_partial(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = FakeGh(arts, zips, commits, rate_limit_at=2)  # rate limit on R1 list_artifacts
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 3
    run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert run_meta["abort_reason"] == "rate_limited"
    assert run_meta["repo_reasons"].get(R2) == "rate_limited"
    assert (work / "out.json").exists()


# --- H2, H3, H4: Isolation of OverflowError, RecursionError, and Corrupt Commit Cache ---------------

def test_h2_commit_date_overflow_isolated(tmp_path):
    for bad_date in ("9999-12-31T23:00:00-05:00", "0001-01-01T00:00:00+01:00"):
        sub = tmp_path / f"w_{bad_date[:4]}"
        sub.mkdir()
        repos_file, work, arts, zips, commits = _setup_two_repo_env(sub, include_prev=False)
        commits[(R1, REV1)] = bad_date
        gh = FakeGh(arts, zips, commits)
        assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 3
        run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
        assert len(run_meta["failed"]) == 1
        assert run_meta["failed"][0]["stage"] == "commit_date"
        assert run_meta["failed"][0]["code"] == "bad_commit_date"


def test_h3_deep_nested_json_list_isolated(tmp_path):
    import pytest
    from mcqweekly._artifacts import parse_artifact_pages
    from mcqweekly.pacing import ToolError
    with pytest.raises(ToolError) as exc_info:
        parse_artifact_pages("[" * 200000)
    assert exc_info.value.code == "bad_json"

    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    class DeepJsonGh(FakeGh):
        def __call__(self, argv):
            if len(argv) >= 4 and argv[2] == "--paginate" and f"repos/{R1}/" in argv[3]:
                self.calls.append(list(argv))
                return "[" * 200000, "", 0
            return super().__call__(argv)
    gh = DeepJsonGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 3
    run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert run_meta["repo_reasons"][R1] == "list_failed"


def test_h4_corrupt_commit_cache_self_heals_online_and_isolates_offline(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 0

    cfile = next((work / "commits").glob("*.json"))
    # 1) Invalid committed_at (no tz) -> deleted & refetched online
    cfile.write_text(json.dumps({"repo": R1, "rev": REV1, "committed_at": "2026-11-18T18:00:00"}), encoding="utf-8")
    gh2 = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh2) == 0
    assert json.loads(cfile.read_text())["committed_at"] == COMMIT_CURR

    # 2) Non-JSON commit cache -> deleted & refetched online
    cfile.write_text("{not-json", encoding="utf-8")
    gh3 = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh3) == 0
    assert json.loads(cfile.read_text())["committed_at"] == COMMIT_CURR

    # 3) Offline manifest with bad committed_at -> isolated to that artifact (exit 3), not overall exit 2
    mpath = next((work / "manifests").glob("code-*.json"))
    mdata = json.loads(mpath.read_text())
    first_key = next(iter(mdata["commits"]))
    mdata["commits"][first_key] = "not-a-date"
    mpath.write_text(json.dumps(mdata), encoding="utf-8")
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--offline", "--min-interval", "0"], FakeGh()) == 3


# --- Medium & Low: Contract & Isolation Tests -------------------------------------------------------

def test_c2_window_boundary_exact(tmp_path):
    repos_file, work, _arts, _zips, _commits = _setup_two_repo_env(tmp_path, include_prev=False)
    # WEEK = 2026-W47 -> collect_from=2026-11-09, collect_to=2026-11-23
    z_in1 = make_code_zip(R1, REV1)
    z_in2 = make_code_zip(R1, REV2)
    arts = {
        R1: [
            {"id": 1, "name": f"mcq-code--acme.alpha--src--20261108--{REV1[:7]}", "created_at": "2026-11-08T10:00:00Z", "expired": False},
            {"id": 2, "name": f"mcq-code--acme.alpha--src--20261109--{REV1[:7]}", "created_at": "2026-11-09T10:00:00Z", "expired": False},
            {"id": 3, "name": f"mcq-code--acme.alpha--src--20261122--{REV2[:7]}", "created_at": "2026-11-22T10:00:00Z", "expired": False},
            {"id": 4, "name": f"mcq-code--acme.alpha--src--20261123--{REV2[:7]}", "created_at": "2026-11-23T10:00:00Z", "expired": False},
        ],
        R2: [],
    }
    commits = {(R1, REV1): "2026-11-09T10:00:00Z", (R1, REV2): "2026-11-22T10:00:00Z"}
    gh = FakeGh(arts, {2: z_in1, 3: z_in2}, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 0
    loaded = json.loads((work / "runs" / "001" / "artifacts" / "artifacts.json").read_text())["artifacts"]
    days = sorted(a["committed_at"][:10] for a in loaded)
    assert days == ["2026-11-09", "2026-11-22"]


def test_c3_single_file_size_limit_and_duplicate_code(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    # 1) Single file > 16 MiB (compressed so zip raw size is small)
    big_bytes = b"{" + b" " * (16 * 1024 * 1024 + 10) + b"}"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("index.json", b"{}")
        zf.writestr("qmetrics-repo.json", big_bytes)
    zips[101] = buf.getvalue()
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 3
    run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert run_meta["failed"][0]["code"] == "zip_too_large"

    # 2) Duplicate entry in zip -> code == "duplicate_entry"
    work2 = tmp_path / "w_dup"
    zips[101] = make_code_zip(R1, REV1, duplicate_entry=True)
    gh2 = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work2), "--collect-only", "--min-interval", "0"], gh2) == 3
    run_meta2 = json.loads((work2 / "runs" / "001" / "run.json").read_text())
    assert run_meta2["failed"][0]["code"] == "zip_duplicate"


def test_c4_index_field_validation_and_sha_mismatch(tmp_path):
    cases = [
        ("bad_report", {"report": "task"}),
        ("repo_mismatch", {"repo": "other/repo"}),
        ("bad_rev", {"rev": "not-a-sha"}),
        ("extra_files", {"extra_file": "extra.txt"}),
        ("sha_mismatch", {"tamper_sha": True}),
    ]
    for idx, (expected_code, kwargs) in enumerate(cases):
        sub = tmp_path / f"case_{idx}"
        sub.mkdir()
        repos_file, work, arts, zips, commits = _setup_two_repo_env(sub, include_prev=False)
        zips[101] = make_code_zip(kwargs.pop("repo", R1), kwargs.pop("rev", REV1), **kwargs)
        gh = FakeGh(arts, zips, commits)
        assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 3
        run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
        assert run_meta["failed"][0]["stage"] == "verify"
        assert run_meta["failed"][0]["code"] == expected_code


def test_c5_committed_at_day_mismatch_rejected(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    commits[(R1, REV1)] = "2026-11-17T10:00:00Z"  # artifact name day is 20261118
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 3
    run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert run_meta["failed"][0]["stage"] == "verify"
    assert run_meta["failed"][0]["code"] == "committed_at_mismatch"


def test_c6_prev_vs_no_prev_windows_and_delta_status(tmp_path):
    # 1) Without --prev and only curr week -> missing_prev_week
    sub2 = tmp_path / "no_prev_1w"
    sub2.mkdir()
    repos_file2, work2, arts2, zips2, commits2 = _setup_two_repo_env(sub2, include_prev=False)
    gh2 = FakeGh(arts2, zips2, commits2)
    assert _run_cli(["collect-code", "--repos", str(repos_file2), "--week", WEEK, "--work", str(work2), "--min-interval", "0"], gh2) == 0
    rep2 = json.loads((work2 / "runs" / "001" / "arch-weekly.json").read_text())
    assert all(r["delta_status"] == "missing_prev_week" for r in rep2["repos"])

    # 3) With --prev -> comparable even with 1-week collection
    prev_path = tmp_path / "prev.json"
    prev_rep = json.loads(json.dumps(rep2))
    prev_rep["iso_week"] = "2026-W46"
    if isinstance(prev_rep.get("window"), dict):
        prev_rep["window"]["iso_week"] = "2026-W46"
    prev_path.write_text(json.dumps(prev_rep), encoding="utf-8")
    sub3 = tmp_path / "with_prev"
    sub3.mkdir()
    repos_file3, work3, arts3, zips3, commits3 = _setup_two_repo_env(sub3, include_prev=False)
    gh3 = FakeGh(arts3, zips3, commits3)
    assert _run_cli(["collect-code", "--repos", str(repos_file3), "--week", WEEK, "--work", str(work3), "--prev", str(prev_path), "--min-interval", "0"], gh3) == 0
    rep3 = json.loads((work3 / "runs" / "001" / "arch-weekly.json").read_text())
    assert all(r["delta_status"] != "missing_prev_week" for r in rep3["repos"])


def test_c6_task_table_integration(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    task_table = tmp_path / "task.json"
    task_table.write_text(
        json.dumps({
            "kind": "mcq-weekly-table",
            "schema_version": 2,
            "iso_week": WEEK,
            "window": {"from": "2026-11-16", "to": "2026-11-23"},
            "summary": {
                "tickets": {"total": 1, "completed": 1},
                "usage_by_role_model": {},
                "review_rounds_dist": {"median": 1, "p90": 1, "sample_sufficient": True},
                "review_first_pass": {"num": 1, "den": 1, "sample_sufficient": True},
                "ci_first_green": {"num": 1, "den": 1, "sample_sufficient": True},
                "unreviewed_merged_prs": 0,
                "prs_without_ci": 0,
                "first_review_head_stale_prs": 0,
                "fix_prs_within_7d": {"fixed": 0, "total": 0},
                "ci_runner_seconds": 10,
                "ci_jobs_incomplete": 0,
                "ci_runner_seconds_null_rows": 0,
                "ci_billable_minutes": 1,
            },
            "rows": [],
        }),
        encoding="utf-8",
    )
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--task-table", str(task_table), "--min-interval", "0"], gh) == 0
    assert (work / "runs" / "001" / "arch-weekly.md").exists()


def test_c6_publish_order_manifest_failure_preserves_out_json(tmp_path, monkeypatch):
    import pytest
    from mcqweekly import collect_code
    from mcqweekly.pacing import ToolError

    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 0
    assert json.loads((work / "out.json").read_text())["current"] == "runs/001"

    def fail_install(_staged, _dst):
        raise ToolError("write_failed", "injected manifest install failure")

    monkeypatch.setattr(collect_code, "_install_manifest", fail_install)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], FakeGh(arts, zips, commits)) == 2
    assert json.loads((work / "out.json").read_text())["current"] == "runs/001"


def test_c7_offline_corrupt_manifest_bad_manifest_exit_2(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], FakeGh(arts, zips, commits)) == 0
    mpath = next((work / "manifests").glob("code-*.json"))
    orig = json.loads(mpath.read_text())
    for mutator in [
        lambda d: d["candidates"].__setitem__(R1, "not-a-list"),
        lambda d: d["candidates"][R1][0].pop("day"),
        lambda d: d.__setitem__("commits", [1, 2]),
    ]:
        bad = json.loads(json.dumps(orig))
        mutator(bad)
        mpath.write_text(json.dumps(bad), encoding="utf-8")
        assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--offline"], FakeGh()) == 2


def test_exit_codes_no_modules_0_src_failures_3_list_failed_3(tmp_path):
    # 1) no_modules -> exit 0
    sub1 = tmp_path / "no_mod"
    sub1.mkdir()
    repos_file, work1, arts, zips, commits = _setup_two_repo_env(sub1, include_prev=False)
    zips[101] = make_code_zip(R1, REV1, status="no_modules")
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work1), "--min-interval", "0"], FakeGh(arts, zips, commits)) == 0

    # 2) list_failed -> exit 3
    sub3 = tmp_path / "list_fail"
    sub3.mkdir()
    repos_file3, work3, arts3, zips3, commits3 = _setup_two_repo_env(sub3, include_prev=False)
    assert _run_cli(["collect-code", "--repos", str(repos_file3), "--week", WEEK, "--work", str(work3), "--min-interval", "0"], FakeGh(arts3, zips3, commits3, list_fail_repos={R1})) == 3


def test_l2_l3_download_oserror_and_copy_oserror_isolated(tmp_path, monkeypatch):
    from mcqweekly import collect_code

    # L2: run_bytes raises OSError -> isolated to artifact
    sub1 = tmp_path / "l2"
    sub1.mkdir()
    repos_file, work1, arts, zips, commits = _setup_two_repo_env(sub1, include_prev=False)
    class OsErrGh(FakeGh):
        def run_bytes(self, argv):
            if f"repos/{R1}/" in argv[2]:
                raise OSError("disk/net error")
            return super().run_bytes(argv)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work1), "--collect-only", "--min-interval", "0"], OsErrGh(arts, zips, commits)) == 3
    meta1 = json.loads((work1 / "runs" / "001" / "run.json").read_text())
    assert meta1["failed"][0]["stage"] == "download"
    assert meta1["failed"][0]["code"] == "gh_failed"

    # L3: _copy_artifact_to_run raises OSError -> isolated to artifact
    sub2 = tmp_path / "l3"
    sub2.mkdir()
    repos_file2, work2, arts2, zips2, commits2 = _setup_two_repo_env(sub2, include_prev=False)
    orig_mkdir = collect_code.os.mkdir
    def fail_mkdir(path, mode=0o777):
        if Path(path).name == "101" and "artifacts" in str(path):
            raise OSError("ENOSPC")
        return orig_mkdir(path, mode)
    monkeypatch.setattr(collect_code.os, "mkdir", fail_mkdir)
    assert _run_cli(["collect-code", "--repos", str(repos_file2), "--week", WEEK, "--work", str(work2), "--collect-only", "--min-interval", "0"], FakeGh(arts2, zips2, commits2)) == 3
    meta2 = json.loads((work2 / "runs" / "001" / "run.json").read_text())
    assert meta2["failed"][0]["stage"] == "copy"
    assert meta2["failed"][0]["code"] == "write_failed"


def test_c2_dedup_and_per_week_truncation(tmp_path):
    # W47: 2026-11-16..2026-11-22, W46: 2026-11-09..2026-11-15
    repos_file = tmp_path / "repos.json"
    repos_file.write_text(json.dumps({"kind": "mcq-weekly-repos", "schema_version": 1, "repos": [R1]}))
    work = tmp_path / "work"
    arts = {
        R1: [
            # Duplicate artifact_name: keep newest created_at (id=2)
            {"id": 1, "name": f"mcq-code--{repo_slug(R1)}--main--20261118--aaaa111", "created_at": "2026-11-18T01:00:00Z", "expired": False},
            {"id": 2, "name": f"mcq-code--{repo_slug(R1)}--main--20261118--aaaa111", "created_at": "2026-11-18T02:00:00Z", "expired": False},
            # Tie on created_at (03:00:00Z) between bbbb222 and cccc333 -> artifact_name ascending wins (bbbb222)
            {"id": 3, "name": f"mcq-code--{repo_slug(R1)}--main--20261119--cccc333", "created_at": "2026-11-18T03:00:00Z", "expired": False},
            {"id": 4, "name": f"mcq-code--{repo_slug(R1)}--main--20261119--bbbb222", "created_at": "2026-11-18T03:00:00Z", "expired": False},
            # Different ISO week (W46): should not be affected by W47 truncation
            {"id": 5, "name": f"mcq-code--{repo_slug(R1)}--main--20261112--dddd444", "created_at": "2026-11-12T01:00:00Z", "expired": False},
        ]
    }
    zips = {
        2: make_code_zip(R1, "aaaa111"),
        4: make_code_zip(R1, "bbbb222"),
        5: make_code_zip(R1, "dddd444"),
    }
    commits = {
        (R1, "aaaa111"): "2026-11-18T02:00:00Z",
        (R1, "bbbb222"): "2026-11-19T03:00:00Z",
        (R1, "dddd444"): "2026-11-12T01:00:00Z",
    }
    gh = FakeGh(arts, zips, commits)
    # K=1: W47 keeps only 1 (bbbb222, id=4), skips 2 (aaaa111 and cccc333); W46 keeps 1 (dddd444, id=5)
    rc = _run_cli(
        ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--max-candidates-per-week", "1", "--min-interval", "0"],
        gh,
    )
    assert rc == 0
    run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert run_meta["candidates_skipped"] == {R1: 2}
    assert run_meta["downloads"] == 2
    assert run_meta["commit_api_calls"] == 2
    manifest_arts = json.loads((work / "runs" / "001" / "artifacts" / "artifacts.json").read_text())["artifacts"]
    kept_names = sorted(a["artifact_name"] for a in manifest_arts)
    assert kept_names == [
        f"mcq-code--{repo_slug(R1)}--main--20261112--dddd444",
        f"mcq-code--{repo_slug(R1)}--main--20261119--bbbb222",
    ]


def test_c2_max_candidates_per_week_invalid_and_offline_no_retruncate(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    # Add a 2nd artifact for R1 in the same week
    arts[R1].append(
        {"id": 103, "name": f"mcq-code--{repo_slug(R1)}--main--20261119--cccc333", "created_at": "2026-11-19T12:00:00Z", "expired": False}
    )
    zips[103] = make_code_zip(R1, "cccc333")
    commits[(R1, "cccc333")] = "2026-11-19T12:00:00Z"
    gh = FakeGh(arts, zips, commits)

    # Invalid values -> exit 2 (bad_arguments)
    for bad in ("0", "-1", "51"):
        assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--max-candidates-per-week", bad, "--min-interval", "0"], gh) == 2

    # Online run with default K=5 keeps both R1 artifacts
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 0

    # Offline run with --max-candidates-per-week 1 must NOT re-truncate saved manifest
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--offline", "--max-candidates-per-week", "1", "--min-interval", "0"], FakeGh({}, {}, {})) == 0
    run_meta = json.loads((work / "runs" / "002" / "run.json").read_text())
    assert run_meta["candidates_skipped"] == {R1: 0, R2: 0}
    manifest_arts = json.loads((work / "runs" / "002" / "artifacts" / "artifacts.json").read_text())["artifacts"]
    assert len(manifest_arts) == 3


def test_n1_rate_limit_no_further_gh_calls_text_and_bytes(tmp_path):
    # Case 1: rate limit during list on R2 (text path) -> R1 candidates must NOT be downloaded (0 calls after rate limit)
    sub1 = tmp_path / "list_rl"
    sub1.mkdir()
    repos_file1, work1, arts1, zips1, commits1 = _setup_two_repo_env(sub1, include_prev=False)
    gh1 = FakeGh(arts1, zips1, commits1, rate_limit_at=2)  # list R1(1), list R2(2 -> rate_limited)
    rc1 = _run_cli(["collect-code", "--repos", str(repos_file1), "--week", WEEK, "--work", str(work1), "--collect-only", "--min-interval", "0"], gh1)
    assert rc1 == 3
    meta1 = json.loads((work1 / "runs" / "001" / "run.json").read_text())
    assert meta1["abort_reason"] == "rate_limited"
    assert meta1["downloads"] == 0
    assert meta1["commit_api_calls"] == 0
    assert meta1["repo_reasons"][R2] == "rate_limited"

    # Case 2: rate limit during bytes download on R1 -> R2 must NOT be downloaded
    sub2 = tmp_path / "bytes_rl"
    sub2.mkdir()
    repos_file2, work2, arts2, zips2, commits2 = _setup_two_repo_env(sub2, include_prev=False)
    gh2 = FakeGh(arts2, zips2, commits2, rate_limit_at=3)  # list R1(1), list R2(2), download R1(3 -> rate_limited)
    rc2 = _run_cli(["collect-code", "--repos", str(repos_file2), "--week", WEEK, "--work", str(work2), "--collect-only", "--min-interval", "0"], gh2)
    assert rc2 == 3
    meta2 = json.loads((work2 / "runs" / "001" / "run.json").read_text())
    assert meta2["abort_reason"] == "rate_limited"
    assert meta2["repo_reasons"][R1] == "rate_limited"
    # No download or commit call for R2 after R1 rate limit
    assert not any(f"repos/{R2}/actions/artifacts" in " ".join(c) and "/zip" in " ".join(c) for c in gh2.calls)


def test_n2_commit_api_recursion_error_isolated(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)

    class DeepCommitGh(FakeGh):
        def __call__(self, argv):
            if len(argv) >= 3 and argv[1] == "api" and f"repos/{R1}/commits/" in argv[2]:
                self.calls.append(list(argv))
                deep = "[" * 10000 + "1" + "]" * 10000
                return deep, "", 0
            return super().__call__(argv)

    gh = DeepCommitGh(arts, zips, commits)
    rc = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh)
    assert rc == 3
    meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert len(meta["failed"]) == 1
    assert meta["failed"][0]["repo"] == R1
    assert meta["failed"][0]["stage"] == "commit_date"
    assert meta["failed"][0]["code"] == "gh_failed"


def test_n3_c7_offline_manifest_validation_bad_manifest(tmp_path, capsys):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 0
    mpath = next((work / "manifests").glob("code-*.json"))
    valid = json.loads(mpath.read_text())

    bad_cases = []
    for key in ("id", "name", "created_at", "day"):
        bad = json.loads(json.dumps(valid))
        del bad["candidates"][R1][0][key]
        bad_cases.append(bad)
    for bad_commits in (123, {"k": 123}):
        bad = json.loads(json.dumps(valid))
        bad["commits"] = bad_commits
        bad_cases.append(bad)
    for bad_rr in (5, "abc", {"r": 1}):
        bad = json.loads(json.dumps(valid))
        bad["repo_reasons"] = bad_rr
        bad_cases.append(bad)
    bad_ar = json.loads(json.dumps(valid))
    bad_ar["abort_reason"] = 123
    bad_cases.append(bad_ar)

    for bad in bad_cases:
        mpath.write_text(json.dumps(bad), encoding="utf-8")
        capsys.readouterr()
        rc = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--offline", "--min-interval", "0"], FakeGh({}, {}, {}))
        err = capsys.readouterr().err
        assert rc == 2
        assert "bad_manifest" in err
        assert "internal_error" not in err


def test_c3_single_file_size_limit_monkeypatched(tmp_path, monkeypatch):
    import mcqweekly._artifacts as artifacts_mod
    monkeypatch.setattr(artifacts_mod, "MAX_MEMBER_BYTES", 50)
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = FakeGh(arts, zips, commits)
    rc = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh)
    assert rc == 3
    meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert len(meta["failed"]) == 2


def test_c6_task_table_and_src_failures_exit_3(tmp_path):
    # --task-table renders combined markdown
    sub1 = tmp_path / "tt"
    sub1.mkdir()
    repos_file, work, arts, zips, commits = _setup_two_repo_env(sub1, include_prev=False)
    tt = sub1 / "table.json"
    tt.write_text(json.dumps({
        "kind": "mcq-weekly-table",
        "schema_version": 2,
        "iso_week": WEEK,
        "window": {"from": "2026-11-16", "to": "2026-11-23"},
        "summary": {
            "tickets": {"total": 1, "completed": 1},
            "usage_by_role_model": {},
            "review_rounds_dist": {"median": 1, "p90": 1, "sample_sufficient": True},
            "review_first_pass": {"num": 1, "den": 1, "sample_sufficient": True},
            "ci_first_green": {"num": 1, "den": 1, "sample_sufficient": True},
            "unreviewed_merged_prs": 0,
            "prs_without_ci": 0,
            "first_review_head_stale_prs": 0,
            "fix_prs_within_7d": {"fixed": 0, "total": 0},
            "ci_runner_seconds": 10,
            "ci_jobs_incomplete": 0,
            "ci_runner_seconds_null_rows": 0,
            "ci_billable_minutes": 1,
        },
        "rows": [],
    }), encoding="utf-8")
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--task-table", str(tt), "--min-interval", "0"], gh) == 0
    md = (work / "runs" / "001" / "arch-weekly.md").read_text()
    assert "每週表（mcq-weekly-table）" in md

    # src_failures -> exit 3
    sub2 = tmp_path / "sf"
    sub2.mkdir()
    repos_file2, work2, arts2, zips2, commits2 = _setup_two_repo_env(sub2, include_prev=False)
    # Build zip with status="src_failures" in qmetrics-repo.json
    import io, zipfile, hashlib
    zbuf = io.BytesIO()
    repo_payload = json.dumps({
        "kind": "qmetrics-repo",
        "schema_version": 2,
        "repo": R1,
        "rev": REV1,
        "status": "src_failures",
        "modules": [],
        "findings": [],
        "summary": {"arch_score": None, "modules_total": 0, "modules_ok": 0, "files_total": 0, "files_failed": 1},
    }).encode("utf-8")
    with zipfile.ZipFile(io.BytesIO(zips2[101]), "r") as zf_in:
        old_idx = json.loads(zf_in.read("index.json"))
    for f in old_idx["files"]:
        if f.get("name") == "qmetrics-repo.json" or f.get("path") == "qmetrics-repo.json":
            f["sha256"] = hashlib.sha256(repo_payload).hexdigest()
            if "size" in f:
                f["size"] = len(repo_payload)
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("index.json", json.dumps(old_idx).encode("utf-8"))
        zf.writestr("qmetrics-repo.json", repo_payload)
    zips2[101] = zbuf.getvalue()
    gh2 = FakeGh(arts2, zips2, commits2)
    assert _run_cli(["collect-code", "--repos", str(repos_file2), "--week", WEEK, "--work", str(work2), "--min-interval", "0"], gh2) == 3
    meta2 = json.loads((work2 / "runs" / "001" / "run.json").read_text())
    assert meta2["repo_reasons"] == {}
    assert meta2["failed"] == []
    assert meta2["abort_reason"] is None


def _art_item(art_id: int, repo: str, day: str, rev7: str, created_at: str) -> dict:
    slug = repo.replace("/", ".")
    return {"id": art_id, "name": f"mcq-code--{slug}--src--{day}--{rev7}", "expired": False, "created_at": created_at}


def test_h1_offline_after_rate_limit_rebuilds_cached_entries(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    # 1: list R1, 2: list R2, 3: download R1, 4: commit R1, 5: download R2 -> 429
    gh = FakeGh(arts, zips, commits, rate_limit_at=5)
    rc1 = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh)
    assert rc1 == 3
    online_arts = (work / "runs" / "001" / "artifacts" / "artifacts.json").read_bytes()
    assert [e["repo"] for e in json.loads(online_arts)["artifacts"]] == [R1]

    gh_off = FakeGh({}, {}, {})
    rc2 = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--offline", "--min-interval", "0"], gh_off)
    assert rc2 == 3
    assert len(gh_off.calls) == 0
    offline_arts = (work / "runs" / "002" / "artifacts" / "artifacts.json").read_bytes()
    assert offline_arts == online_arts


def test_m1_rate_limit_marks_all_incomplete_repos_and_stops_gh_calls(tmp_path):
    R3 = "acme/gamma"
    REV3 = "c" * 40
    # 1) bytes 429 on R1: R2 and R3 have candidates but must be marked rate_limited, 0 gh calls after 429
    sub1 = tmp_path / "bytes429"
    sub1.mkdir()
    repos_file, work, arts, zips, commits = _setup_two_repo_env(sub1, include_prev=False)
    arts[R3] = [_art_item(301, R3, "20261118", REV3[:7], "2026-11-18T12:00:00Z")]
    zips[301] = b"unused"
    commits[(R3, REV3[:7])] = "2026-11-18T10:00:00Z"
    repos_file.write_text(json.dumps({"kind": "mcq-weekly-repos", "schema_version": 1, "repos": [R1, R2, R3]}), encoding="utf-8")

    gh1 = FakeGh(arts, zips, commits, rate_limit_at=4)  # 3 list calls + 1st download -> 429
    rc1 = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh1)
    assert rc1 == 3
    meta1 = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert meta1["repo_reasons"] == {R1: "rate_limited", R2: "rate_limited", R3: "rate_limited"}
    # 3 list calls + 1 download + 1 commit (429) = 5 total
    assert meta1["gh_calls"] == 5
    assert len(gh1.calls) == 5

    # 2) list 429 on R2 (of 3 repos): R1 (listed with candidates), R2, R3 all marked rate_limited; 0 calls after 429
    sub2 = tmp_path / "list429"
    sub2.mkdir()
    repos_file2, work2, arts2, zips2, commits2 = _setup_two_repo_env(sub2, include_prev=False)
    arts2[R3] = [_art_item(301, R3, "20261118", REV3[:7], "2026-11-18T12:00:00Z")]
    repos_file2.write_text(json.dumps({"kind": "mcq-weekly-repos", "schema_version": 1, "repos": [R1, R2, R3]}), encoding="utf-8")

    gh2 = FakeGh(arts2, zips2, commits2, rate_limit_at=2)  # list R1 ok, list R2 -> 429
    rc2 = _run_cli(["collect-code", "--repos", str(repos_file2), "--week", WEEK, "--work", str(work2), "--collect-only", "--min-interval", "0"], gh2)
    assert rc2 == 3
    meta2 = json.loads((work2 / "runs" / "001" / "run.json").read_text())
    assert meta2["repo_reasons"] == {R1: "rate_limited", R2: "rate_limited", R3: "rate_limited"}
    # 2 list calls (R1 ok, R2 429), R3 never called, no downloads
    assert meta2["gh_calls"] == 2
    assert len(gh2.calls) == 2


def test_c2_tie_break_name_asc_against_id_desc():
    import datetime
    from mcqweekly.collect_code import choose_code_artifacts
    lo = datetime.datetime(2026, 11, 16, tzinfo=datetime.timezone.utc)
    hi = datetime.datetime(2026, 11, 23, tzinfo=datetime.timezone.utc)
    # id=10 has smaller name ("aaaaaaa"), id=11 has larger name ("bbbbbbb"); same created_at
    items = [
        _art_item(11, R1, "20261118", "bbbbbbb", "2026-11-18T12:00:00Z"),
        _art_item(10, R1, "20261118", "aaaaaaa", "2026-11-18T12:00:00Z"),
    ]
    chosen, all_exp, skipped = choose_code_artifacts(R1, items, lo, hi, max_candidates_per_week=1)
    assert not all_exp
    assert skipped == 1
    assert [c["id"] for c in chosen] == [10]


def test_c1_default_k_is_5(tmp_path):
    from mcqweekly.collect_code import DEFAULT_MAX_CANDIDATES_PER_WEEK
    assert DEFAULT_MAX_CANDIDATES_PER_WEEK == 5
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    arts[R1] = [
        _art_item(101 + i, R1, "20261118", f"{i:07x}", f"2026-11-18T{10+i:02d}:00:00Z")
        for i in range(6)
    ]
    for i in range(6):
        zips[101 + i] = zips[101]
        commits[(R1, f"{i:07x}")] = f"2026-11-18T{10+i:02d}:00:00Z"
    gh = FakeGh(arts, zips, commits)
    rc = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh)
    assert rc == 0
    meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert meta["candidates_skipped"][R1] == 1


def test_c1_k_rejects_bool():
    import datetime
    import pytest
    from mcqweekly.collect_code import choose_code_artifacts
    from mcqweekly.pacing import ToolError
    lo = datetime.datetime(2026, 11, 16, tzinfo=datetime.timezone.utc)
    hi = datetime.datetime(2026, 11, 23, tzinfo=datetime.timezone.utc)
    with pytest.raises(ToolError):
        choose_code_artifacts(R1, [], lo, hi, max_candidates_per_week=True)


def test_c3_extract_zip_precheck_and_stream_limit_independent(tmp_path, monkeypatch):
    import io, zipfile
    import pytest
    import mcqweekly._artifacts as artifacts_mod
    from mcqweekly._artifacts import extract_zip
    from mcqweekly.collect_code import ArtifactFail

    monkeypatch.setattr(artifacts_mod, "MAX_MEMBER_BYTES", 50)

    # 1) Precheck: info.file_size > 50
    zbuf1 = io.BytesIO()
    with zipfile.ZipFile(zbuf1, "w") as zf:
        zf.writestr("big.txt", b"x" * 60)
    with pytest.raises(ArtifactFail) as exc1:
        extract_zip(zbuf1.getvalue(), tmp_path / "out1")
    assert exc1.value.code == "zip_too_large"

    # 2) Stream limit: _read_member enforces limit independently of ZipInfo.file_size
    from mcqweekly._artifacts import _read_member
    class _FakeZf:
        def open(self, _info):
            return io.BytesIO(b"y" * 60)
    with pytest.raises(ArtifactFail) as exc2:
        _read_member(_FakeZf(), None)
    assert exc2.value.code == "zip_too_large"


def test_offline_bad_cache_not_unlinked(tmp_path):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 0
    cached_json = work / "artifacts" / "101" / "qmetrics-repo.json"
    assert cached_json.is_file()
    cached_json.write_bytes(b"{bad json")
    rc = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--offline", "--collect-only", "--min-interval", "0"], FakeGh({}, {}, {}))
    assert rc == 3
    assert cached_json.is_file()


def test_src_failures_alone_triggers_exit_3_while_no_modules_and_not_applicable_stay_0(tmp_path):
    for status, expected_rc in (("src_failures", 3), ("no_modules", 0), ("not_applicable", 0)):
        sub = tmp_path / status
        sub.mkdir()
        repos_file, work, arts, zips, commits = _setup_two_repo_env(sub, include_prev=False)
        zips[101] = make_code_zip(R1, REV1, status=status)
        rc = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], FakeGh(arts, zips, commits))
        assert rc == expected_rc, status
        report = json.loads((work / "runs" / "001" / "arch-weekly.json").read_text())
        r1_row = next(row for row in report["repos"] if row["repo"] == R1)
        assert r1_row["status"] == status


def test_collect_code_extract_zip_file_size_precheck(tmp_path, monkeypatch):
    from mcqweekly import _artifacts
    monkeypatch.setattr(_artifacts, "MAX_MEMBER_BYTES", 50)
    monkeypatch.setattr(_artifacts, "_read_member", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("precheck bypassed")))
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    rc = _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], FakeGh(arts, zips, commits))
    assert rc == 3
    run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert run_meta["failed"][0]["code"] == "zip_too_large"


def test_corrupt_commit_cache_unlinked_and_rewritten(tmp_path, monkeypatch):
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], FakeGh(arts, zips, commits)) == 0
    cfile = next((work / "commits").glob("*.json"))
    cfile.write_text("{not-json", encoding="utf-8")

    unlinked = []
    orig_unlink = Path.unlink

    def spy_unlink(self, missing_ok=False):
        unlinked.append(self)
        return orig_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", spy_unlink)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], FakeGh(arts, zips, commits)) == 0
    assert cfile in unlinked
    assert json.loads(cfile.read_text())["committed_at"] == COMMIT_CURR


# ---- #130 C-1..C-3, C-9: run.json's list_errors for collect-code -----------------------------------

class MissingGh(FakeGh):
    """R1's artifact listing raises FileNotFoundError, as a runner with no gh on PATH would."""

    def __call__(self, argv):
        if len(argv) >= 4 and argv[2] == "--paginate" and f"repos/{R1}/" in argv[3]:
            self.calls.append(list(argv))
            raise FileNotFoundError(2, "No such file or directory", "gh")
        return super().__call__(argv)


def test_c130f_a_runner_error_is_one_entry_with_the_self_coded_summary(tmp_path):
    """C-3: an exception out of the listing is runner_error, carries no exit code, and keeps gh_unavailable."""
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = MissingGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 3
    run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert run_meta["list_errors"] == {R1: {"kind": "runner_error", "exit_code": None, "summary": "gh_unavailable"}}
    assert run_meta["repo_reasons"][R1] == "list_failed"
    report = json.loads((work / "runs" / "001" / "arch-weekly.json").read_text())
    assert next(r for r in report["repos"] if r["repo"] == R1)["status"] == "missing_artifact"


def test_c130g_a_fully_successful_collect_code_has_no_list_errors_key(tmp_path):
    """C-1: absent (not {}) on a clean run, with and without --collect-only."""
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = FakeGh(arts, zips, commits)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 0
    assert "list_errors" not in json.loads((work / "runs" / "001" / "run.json").read_text())
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--collect-only", "--min-interval", "0"], gh) == 0
    assert "list_errors" not in json.loads((work / "runs" / "002" / "run.json").read_text())


def test_c130h_a_rate_limit_stop_leaves_no_entry_and_keeps_its_reason(tmp_path):
    """C-3: RateLimitStop propagates instead of becoming list_failed, so no repo gets an entry."""
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    gh = FakeGh(arts, zips, commits, rate_limit_at=2)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], gh) == 3
    run_meta = json.loads((work / "runs" / "001" / "run.json").read_text())
    assert "list_errors" not in run_meta
    assert run_meta["repo_reasons"][R2] == "rate_limited"


def test_c130l_offline_replay_after_a_failed_listing_has_no_list_errors(tmp_path):
    """C-8: --offline sends no gh call at all, so it cannot report the listing failure the online run saw."""
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    online = ["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"]
    assert _run_cli(online, MissingGh(arts, zips, commits)) == 3
    assert json.loads((work / "runs" / "001" / "run.json").read_text())["list_errors"]  # the online run did record one
    silent = FakeGh()
    assert _run_cli([*online, "--offline"], silent) == 3
    assert silent.calls == []
    run_meta = json.loads((work / "runs" / "002" / "run.json").read_text())
    assert "list_errors" not in run_meta
    assert run_meta["gh_calls"] == 0 and run_meta["gh_api_calls"] == 0
    assert run_meta["repo_reasons"][R1] == json.loads((work / "runs" / "001" / "run.json").read_text())["repo_reasons"][R1]


def test_c130m_list_errors_never_leaves_run_json(tmp_path):
    """C-9: the manifest, artifacts.json, arch-weekly.json/md and out.json never carry the key."""
    repos_file, work, arts, zips, commits = _setup_two_repo_env(tmp_path, include_prev=False)
    assert _run_cli(["collect-code", "--repos", str(repos_file), "--week", WEEK, "--work", str(work), "--min-interval", "0"], MissingGh(arts, zips, commits)) == 3
    run = work / "runs" / "001"
    manifests = sorted((work / "manifests").glob("*.json"))
    assert manifests
    paths = [*manifests, run / "artifacts" / "artifacts.json", run / "arch-weekly.json", run / "arch-weekly.md", work / "out.json"]
    for path in paths:
        assert "list_errors" not in path.read_text(encoding="utf-8"), path
