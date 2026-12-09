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
            return "", "HTTP 429 API rate limit exceeded", 1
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
    assert run_meta["abort_reason"] == "rate_limited" or run_meta["repo_reasons"]
    assert (work / "out.json").exists()
