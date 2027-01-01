"""#261 daily scores: contracts C-1 … C-21 of docs/design-notes/261-daily-scores.md.

Every repo is synthetic (tmp_path) and every commit has a fixed committer date, so nothing here
reads the wall clock or the network.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from qmetrics import code_quality, daily, repo

GIT_ENV = {
    "GIT_AUTHOR_NAME": "qc-test", "GIT_AUTHOR_EMAIL": "qc-test@example.invalid",
    "GIT_COMMITTER_NAME": "qc-test", "GIT_COMMITTER_EMAIL": "qc-test@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
}

# Same files, date and message as tests/golden/repo_report_before.json (C-18 rebuilds them).
FILES = {
    "src/acme/__init__.py": "",
    "src/acme/core.py": "from acme import util\n\n\ndef add(a, b):\n    return util.plus(a, b)\n\n\n"
                        "def total(xs):\n    s = 0\n    for x in xs:\n        if x > 0:\n            s += x\n    return s\n",
    "src/acme/util.py": "def plus(a, b):\n    return a + b\n",
    "tests/test_core.py": "from acme import core\n\n\ndef test_add():\n    assert core.add(1, 2) == 3\n",
}
GOLDEN = Path(__file__).parent / "golden" / "repo_report_before.json"
VOLATILE = ("tool_version", "python_version", "git_version")


def git(cwd, *args, date=None):
    env = {**os.environ, **GIT_ENV}
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    proc = subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=cwd, env=env,
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(f"git {args} failed: {proc.stderr}")
    return proc.stdout.strip()


def new_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    return path


def commit(path, files, date, msg="init", delete=()):
    for rel, text in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    for rel in delete:
        (path / rel).unlink()
    git(path, "add", "-A")
    git(path, "commit", "-q", "--allow-empty", "-m", msg, date=date)
    return git(path, "rev-parse", "HEAD")


def target(name, src, tests=("tests",)):
    return {"name": name, "src": src, "tests": list(tests)}


def repo_entry(name, dir_, targets, branch="main"):
    return {"name": name, "dir": dir_, "branch": branch, "targets": targets}


def config(repos):
    return {"kind": "qmetrics-daily-config", "schema_version": 1, "repos": repos}


def run_daily(tmp_path, cfg, start, end, env=None, clones=None, args=()):
    cfg_path = tmp_path / "daily.json"
    cfg_path.write_text(json.dumps(cfg) if not isinstance(cfg, str) else cfg)
    cmd = [sys.executable, "-m", "qmetrics", "daily", "--config", str(cfg_path),
           "--clones", str(clones or tmp_path / "clones"), "--start", start, "--end", end, *args]
    return subprocess.run(cmd, capture_output=True, text=True,
                          env={**os.environ, **(env or {})})


def daily_ok(tmp_path, cfg, start, end, **kw):
    proc = run_daily(tmp_path, cfg, start, end, **kw)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def cell(report, date, repo_name, target_name):
    return next(r for r in report["rows"]
                if r["date"] == date and r["repo"] == repo_name and r["target"] == target_name)


def total(report, date, repo_name):
    return next(t for t in report["totals"] if t["date"] == date and t["repo"] == repo_name)


def assert_tool_error(proc, code):
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert proc.stdout == ""
    assert f"qmetrics: error {code}:" in proc.stderr, proc.stderr


@pytest.fixture
def clones(tmp_path):
    path = tmp_path / "clones"
    path.mkdir()
    return path


@pytest.fixture
def app(clones):
    """acme/app, base commit on 2026-12-24 (JST noon) with FILES."""
    path = new_repo(clones / "app")
    commit(path, FILES, "2026-12-24T12:00:00+09:00")
    return path


CORE = [target("core", "src/acme")]


# C-1 日界線
def test_c1_day_boundary_is_jst_midnight(tmp_path, clones):
    app = new_repo(clones / "app")
    commit(app, FILES, "2026-12-24T12:00:00+09:00")
    a = commit(app, {"src/acme/util.py": "def plus(a, b):\n    return a - b\n"}, "2026-12-25T23:59:59+09:00")
    b = commit(app, {"src/acme/util.py": "def plus(a, b):\n    return a * b\n"}, "2026-12-26T00:00:00+09:00")
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", CORE)]), "2026-12-25", "2026-12-26")
    assert cell(rep, "2026-12-25", "acme/app", "core")["rev"] == a
    assert cell(rep, "2026-12-26", "acme/app", "core")["rev"] == b


# C-2 first-parent
def test_c2_merge_counts_by_its_first_parent(tmp_path, clones, app):
    git(app, "switch", "-q", "-c", "feature")
    commit(app, {"src/acme/core.py": FILES["src/acme/core.py"] + "\nX = 1\n"}, "2026-12-25T10:00:00+09:00")
    git(app, "switch", "-q", "main")
    m1 = commit(app, {"src/acme/util.py": "def plus(a, b):\n    return a - b\n"}, "2026-12-25T09:00:00+09:00")
    git(app, "merge", "-q", "--no-ff", "-m", "merge", "feature", date="2026-12-26T01:00:00+09:00")
    merge = git(app, "rev-parse", "HEAD")
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", CORE)]), "2026-12-25", "2026-12-26")
    assert cell(rep, "2026-12-25", "acme/app", "core")["rev"] == m1
    assert cell(rep, "2026-12-26", "acme/app", "core")["rev"] == merge


# C-3 沿用, C-10 changed (N-5: the first window day is compared with the day before the window)
@pytest.mark.parametrize("start, changed_on_start", [("2026-12-25", True), ("2026-12-26", False)])
def test_c3_c10_carry_forward_and_changed(tmp_path, clones, app, start, changed_on_start):
    a = commit(app, {"src/acme/util.py": "def plus(a, b):\n    return a - b\n"}, "2026-12-25T10:00:00+09:00")
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", CORE)]), start, "2026-12-27")
    first = cell(rep, start, "acme/app", "core")
    assert first["rev"] == a
    assert first["changed"] is changed_on_start
    for later in ("2026-12-26", "2026-12-27"):
        if later > start:
            assert cell(rep, later, "acme/app", "core")["rev"] == a
            assert cell(rep, later, "acme/app", "core")["changed"] is False


# C-4 窗口前無 commit
def test_c4_no_commit_before_window_is_null_and_not_counted(tmp_path, clones):
    app = new_repo(clones / "app")
    base = commit(app, FILES, "2026-12-26T10:00:00+09:00")
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", CORE)]), "2026-12-25", "2026-12-26")
    early = cell(rep, "2026-12-25", "acme/app", "core")
    assert early["rev"] is None and early["changed"] is False
    assert early["quality_reason"] == "no_commit" and early["arch_reason"] == "no_commit"
    assert early["quality_score"] is None
    assert early["lines"] == 0 and early["modules"] == 0  # N-1
    for t in (total(rep, "2026-12-25", "acme/app"), total(rep, "2026-12-25", None)):
        assert t["quality_score"] is None and t["quality_reason"] == "no_commit"
        assert t["targets"] == []
    assert cell(rep, "2026-12-26", "acme/app", "core")["rev"] == base


# C-5 沒有 .py
def test_c5_no_py_is_not_applicable_and_not_counted(tmp_path, clones, app):
    commit(app, {"docs/README.md": "# docs\n", "pkg/test_a.py": "def test_a():\n    pass\n"},
           "2026-12-25T10:00:00+09:00")
    targets = [target("core", "src/acme"), target("missing", "nope"), target("docs", "docs"),
               target("excluded", "pkg", tests=["pkg/test_a.py"])]
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", targets)]), "2026-12-25", "2026-12-25")
    for name in ("missing", "docs", "excluded"):
        r = cell(rep, "2026-12-25", "acme/app", name)
        assert r["quality_reason"] == "not_applicable" and r["arch_reason"] == "not_applicable"
        assert r["quality_score"] is None and r["arch_score"] is None
    t = total(rep, "2026-12-25", "acme/app")
    assert t["targets"] == ["core"]


# C-6 Σlines = 0
def test_c6_zero_lines_total_is_null_not_applicable(tmp_path, clones):
    pkg = new_repo(clones / "empty")
    commit(pkg, {"pkg0/__init__.py": ""}, "2026-12-25T10:00:00+09:00")
    rep = daily_ok(tmp_path, config([repo_entry("acme/empty", "empty", [target("p", "pkg0")])]),
                   "2026-12-25", "2026-12-25")
    row = cell(rep, "2026-12-25", "acme/empty", "p")
    assert row["quality_score"] == 100.0 and row["lines"] == 0
    t = total(rep, "2026-12-25", "acme/empty")
    assert t["quality_score"] is None and t["quality_reason"] == "not_applicable"
    assert t["arch_score"] is None and t["arch_reason"] == "not_applicable"
    assert t["lines"] == 0 and t["targets"] == ["p"]


# C-7 src_failures
def test_c7_syntax_error_dir_nulls_its_total_only(tmp_path, clones, app):
    commit(app, {"bad/x.py": "def f(:\n"}, "2026-12-25T10:00:00+09:00")
    targets = [target("core", "src/acme"), target("bad", "bad")]
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", targets)]), "2026-12-25", "2026-12-25")
    bad = cell(rep, "2026-12-25", "acme/app", "bad")
    assert bad["quality_reason"] == "src_failures" and bad["arch_reason"] == "src_failures"
    assert bad["modules"] is None and bad["lines"] > 0
    assert cell(rep, "2026-12-25", "acme/app", "core")["quality_score"] is not None
    for t in (total(rep, "2026-12-25", "acme/app"), total(rep, "2026-12-25", None)):
        assert t["quality_score"] is None and t["quality_reason"] == "src_failures"
        assert t["arch_score"] is None and t["arch_reason"] == "src_failures"


# C-8 no_modules
def test_c8_root_only_init_has_legacy_but_no_arch(tmp_path, clones):
    root = new_repo(clones / "rootonly")
    # one line, not empty: an empty root __init__.py has Σlines 0, and C-6 makes that total null
    commit(root, {"__init__.py": "X = 1\n", "tests/test_x.py": "def test_x():\n    pass\n"},
           "2026-12-25T10:00:00+09:00")
    rep = daily_ok(tmp_path, config([repo_entry("acme/root", "rootonly", [target("r", ".")])]),
                   "2026-12-25", "2026-12-25")
    row = cell(rep, "2026-12-25", "acme/root", "r")
    assert row["quality_score"] == 100.0 and row["arch_score"] is None and row["arch_reason"] == "no_modules"
    t = total(rep, "2026-12-25", "acme/root")
    assert t["quality_score"] == 100.0 and t["arch_score"] is None and t["arch_reason"] == "no_modules"


# C-9 名單與 scope_changed
def test_c9_scope_changed_when_the_counted_set_changes(tmp_path, clones, app):
    commit(app, {"extra/m.py": "x = 1\n"}, "2026-12-25T10:00:00+09:00")
    targets = [target("core", "src/acme"), target("extra", "extra")]
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", targets)]), "2026-12-25", "2026-12-26")
    assert total(rep, "2026-12-25", "acme/app")["scope_changed"] is True
    assert total(rep, "2026-12-25", None)["scope_changed"] is True
    assert total(rep, "2026-12-26", "acme/app")["scope_changed"] is False
    assert total(rep, "2026-12-26", None)["scope_changed"] is False


# C-11 測試排除
def test_c11_excluded_tests_equal_tests_moved_out_of_src(tmp_path, clones):
    inside = new_repo(clones / "inside")
    commit(inside, {**{k: v for k, v in FILES.items() if k.startswith("src/")},
                    "src/acme/tests/test_core.py": FILES["tests/test_core.py"]},
           "2026-12-25T10:00:00+09:00")
    outside = new_repo(clones / "outside")
    commit(outside, FILES, "2026-12-25T10:00:00+09:00")
    cfg = config([
        repo_entry("acme/inside", "inside", [target("core", "src/acme", tests=["src/acme/tests"])]),
        repo_entry("acme/outside", "outside", [target("core", "src/acme")]),
    ])
    rep = daily_ok(tmp_path, cfg, "2026-12-25", "2026-12-25")
    a = cell(rep, "2026-12-25", "acme/inside", "core")
    b = cell(rep, "2026-12-25", "acme/outside", "core")
    for key in ("quality_score", "arch_score", "lines", "modules"):
        assert a[key] == b[key], key


# C-12 路徑驗證
@pytest.mark.parametrize("src, tests", [
    ("./src", ["tests"]),
    ("src/", ["tests"]),
    ("src//acme", ["tests"]),
    ("../x", ["tests"]),
    ("/abs", ["tests"]),
    ("src/acme", ["src"]),
    ("src/acme", ["./tests"]),
    ("src/acme", ["."]),  # N-4
    ("src/acme", ["a\x00"]),
])
def test_c12_bad_or_overlapping_paths_exit_2(tmp_path, clones, app, src, tests):
    cfg = config([repo_entry("acme/app", "app", [target("core", src, tests=tests)])])
    assert_tool_error(run_daily(tmp_path, cfg, "2026-12-24", "2026-12-24"), "bad_config")


# C-13 加權
def test_c13_total_is_lines_weighted_not_a_plain_mean(tmp_path, clones, app):
    long_body = "".join("    v = 1\n" for _ in range(55))  # a >50-line function lowers tools' legacy score
    commit(app, {"tools/x.py": "def a():\n" + long_body + "    return v\n"}, "2026-12-25T10:00:00+09:00")
    targets = [target("core", "src/acme"), target("tools", "tools")]
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", targets)]), "2026-12-25", "2026-12-25")
    rows = [cell(rep, "2026-12-25", "acme/app", n) for n in ("core", "tools")]
    expected_q = sum(r["quality_score"] * r["lines"] for r in rows) / sum(r["lines"] for r in rows)
    expected_a = sum(r["arch_score"] * r["lines"] for r in rows) / sum(r["lines"] for r in rows)
    t = total(rep, "2026-12-25", "acme/app")
    assert t["quality_score"] == pytest.approx(expected_q, abs=1e-9)
    assert t["arch_score"] == pytest.approx(expected_a, abs=1e-9)
    assert abs(expected_q - (rows[0]["quality_score"] + rows[1]["quality_score"]) / 2) > 1e-6


# C-14 全體合計
@pytest.mark.parametrize("other_files, expect_null", [
    ({"docs/README.md": "# docs\n"}, False),
    ({"bad/x.py": "def f(:\n"}, True),
])
def test_c14_global_total_follows_counted_rows_of_all_repos(tmp_path, clones, app, other_files, expect_null):
    other = new_repo(clones / "other")
    commit(other, other_files, "2026-12-24T12:00:00+09:00")
    cfg = config([
        repo_entry("acme/app", "app", CORE),
        repo_entry("acme/other", "other", [target("x", "docs" if "docs/README.md" in other_files else "bad")]),
    ])
    rep = daily_ok(tmp_path, cfg, "2026-12-25", "2026-12-25")
    own = total(rep, "2026-12-25", "acme/app")
    glob = total(rep, "2026-12-25", None)
    if expect_null:
        assert glob["quality_score"] is None and glob["quality_reason"] == "src_failures"
    else:
        assert glob["quality_score"] == pytest.approx(own["quality_score"], abs=1e-9)
        assert glob["quality_reason"] is None
    expected_targets = ["acme/app:core", "acme/other:x"] if expect_null else ["acme/app:core"]
    assert glob["targets"] == expected_targets


# C-15 可重現
def test_c15_same_input_same_bytes_whatever_the_timezone(tmp_path, clones, app):
    commit(app, {"src/acme/util.py": "def plus(a, b):\n    return a - b\n"}, "2026-12-25T23:30:00+09:00")
    cfg = config([repo_entry("acme/app", "app", CORE)])
    first = run_daily(tmp_path, cfg, "2026-12-24", "2026-12-26", env={"TZ": "UTC"})
    second = run_daily(tmp_path, cfg, "2026-12-24", "2026-12-26", env={"TZ": "America/New_York"})
    third = run_daily(tmp_path, cfg, "2026-12-24", "2026-12-26", env={"TZ": "Asia/Tokyo"})
    assert first.returncode == second.returncode == third.returncode == 0
    assert first.stdout == second.stdout == third.stdout


# C-16 單日一致
def test_c16_single_day_matches_repo_report_on_the_same_commit(tmp_path, clones, app):
    rev = commit(app, {"src/acme/util.py": "def plus(a, b):\n" + "    v = 1\n" * 55 + "    return v\n"}, "2026-12-25T10:00:00+09:00")
    commit(app, {"src/acme/util.py": "def plus(a, b):\n    return a * b * 9\n"}, "2027-01-02T10:00:00+09:00")
    cfg = config([repo_entry("acme/app", "app", [target("core", "src/acme", tests=["notests"])])])
    row = cell(daily_ok(tmp_path, cfg, "2026-12-25", "2026-12-25"), "2026-12-25", "acme/app", "core")
    proc = subprocess.run([sys.executable, "-m", "qmetrics", "repo", "--repo", str(app), "--rev", rev,
                           "--src", "src/acme", "--tests", "notests", "--json"],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    previous = subprocess.run([sys.executable, "-m", "qmetrics", "repo", "--repo", str(app), "--rev", rev + "~1", "--src", "src/acme", "--tests", "notests", "--json"], capture_output=True, text=True, check=True)
    assert code_quality.legacy_quality(report) != code_quality.legacy_quality(json.loads(previous.stdout))
    assert row["quality_score"] == code_quality.legacy_quality(report)
    assert row["arch_score"] == code_quality.arch_quality(report)


# C-17 記憶表
def test_c17_same_tree_is_analyzed_once_across_days(tmp_path, clones, app, monkeypatch):
    commit(app, {"README.md": "hello\n"}, "2026-12-25T10:00:00+09:00")
    commit(app, {"tests/test_core.py": "def test_more():\n    pass\n"}, "2026-12-26T10:00:00+09:00")
    calls = []
    real = repo.analyze
    monkeypatch.setattr(repo, "analyze", lambda *a, **k: (calls.append(a[2]), real(*a, **k))[1])
    cfg = config([repo_entry("acme/app", "app", CORE)])
    daily.run(cfg, str(clones), "2026-12-25", "2026-12-26")
    assert len(calls) == 1


def test_c17_same_tree_at_another_path_is_recomputed(tmp_path, clones, app, monkeypatch):
    commit(app, {"x/m.py": "def f():\n    return 1\n", "y/m.py": "def f():\n    return 1\n"},
           "2026-12-25T10:00:00+09:00")
    calls = []
    real = repo.analyze
    monkeypatch.setattr(repo, "analyze", lambda *a, **k: (calls.append(a[2]), real(*a, **k))[1])
    cfg = config([repo_entry("acme/app", "app", [target("x", "x"), target("y", "y")])])
    daily.run(cfg, str(clones), "2026-12-25", "2026-12-25")
    assert sorted(calls) == ["x", "y"]


# C-18 既有輸出不變
def test_c18_repo_report_unchanged_for_the_golden_repo(tmp_path):
    golden_repo = new_repo(tmp_path / "golden")
    commit(golden_repo, FILES, "2026-12-25T12:00:00+09:00")
    proc = subprocess.run([sys.executable, "-m", "qmetrics", "repo", "--repo", str(golden_repo),
                           "--rev", "HEAD", "--json"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr

    def normal(text):
        d = json.loads(text)
        for k in VOLATILE:
            d.pop(k)
        return d

    assert normal(proc.stdout) == normal(GOLDEN.read_text())


# C-19 unmeasured
def test_c19_unmeasured_counts_non_py_blobs_by_extension(tmp_path, clones, app):
    files = {"README.md": "hello\n", "docs/a.MD": "# a\n", "LICENSE": "MIT\n"}
    commit(app, files, "2026-12-25T10:00:00+09:00")
    git(app, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},vendor/sub")
    git(app, "commit", "-q", "-m", "submodule", date="2026-12-25T11:00:00+09:00")
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", CORE)]), "2026-12-24", "2026-12-25")
    got = rep["repos"][0]["unmeasured"]
    assert got == [
        {"ext": "(none)", "files": 1, "bytes": 4},
        {"ext": ".md", "files": 2, "bytes": len("hello\n") + len("# a\n")},
    ]
    assert not any(e["ext"] == ".py" for e in got)


def test_c19_window_without_commit_has_no_unmeasured(tmp_path, clones, app):
    rep = daily_ok(tmp_path, config([repo_entry("acme/app", "app", CORE)]), "2026-12-01", "2026-12-02")
    assert rep["repos"][0]["unmeasured"] == []


# C-20 branch
@pytest.mark.parametrize("branch, expect_new", [("origin/main", True), ("main", False)])
def test_c20_branch_decides_which_commit_is_measured(tmp_path, clones, branch, expect_new):
    upstream = new_repo(tmp_path / "upstream")
    commit(upstream, FILES, "2026-12-25T10:00:00+09:00")
    git(tmp_path, "clone", "-q", str(upstream), str(clones / "app"))
    new = commit(upstream, {"src/acme/util.py": "def plus(a, b):\n    return a - b\n"},
                 "2026-12-26T10:00:00+09:00")
    git(clones / "app", "fetch", "-q")
    old = git(clones / "app", "rev-parse", "main")
    cfg = config([repo_entry("acme/app", "app", CORE, branch=branch)])
    rep = daily_ok(tmp_path, cfg, "2026-12-26", "2026-12-26")
    assert cell(rep, "2026-12-26", "acme/app", "core")["rev"] == (new if expect_new else old)


def test_c20_unknown_branch_exit_2(tmp_path, clones, app):
    cfg = config([repo_entry("acme/app", "app", CORE, branch="origin/nope")])
    assert_tool_error(run_daily(tmp_path, cfg, "2026-12-24", "2026-12-24"), "unknown_revision")


# C-21 日期與設定
@pytest.mark.parametrize("start, end", [("2026-12-27", "2026-12-26"), ("2026-1-5", "2026-12-26"),
                                        ("2026-02-30", "2026-12-26"), ("2026/12/26", "2026-12-26")])
def test_c21_bad_dates_exit_2(tmp_path, clones, app, start, end):
    cfg = config([repo_entry("acme/app", "app", CORE)])
    assert_tool_error(run_daily(tmp_path, cfg, start, end), "bad_date")


@pytest.mark.parametrize("mutate", [
    lambda c: {**c, "extra": 1},
    lambda c: {**c, "kind": "other"},
    lambda c: {**c, "schema_version": 2},
    lambda c: {**c, "repos": c["repos"] + c["repos"]},
    lambda c: {**c, "repos": [{**c["repos"][0], "targets": [{"name": "c", "src": "src/acme", "tests": ["tests"],
                                                           "x": 1}]}]},
    lambda c: {**c, "repos": [{**c["repos"][0], "dir": "nope"}]},
])
def test_c21_bad_config_exit_2(tmp_path, clones, app, mutate):
    cfg = mutate(config([repo_entry("acme/app", "app", CORE)]))
    assert_tool_error(run_daily(tmp_path, cfg, "2026-12-24", "2026-12-24"),
                      "clone_missing" if cfg["repos"][0]["dir"] == "nope" else "bad_config")


def test_c21_unreadable_config_exit_2(tmp_path, clones):
    assert_tool_error(run_daily(tmp_path, "{not json", "2026-12-24", "2026-12-24"), "bad_config")


# N-3 daily reads full history: a shallow clone is refused, not read as "no_commit"
def test_n3_shallow_clone_exit_2(tmp_path, clones, app):
    shallow = clones / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", f"file://{app}", str(shallow))
    cfg = config([repo_entry("acme/app", "shallow", CORE)])
    assert_tool_error(run_daily(tmp_path, cfg, "2026-12-24", "2026-12-24"), "shallow_repository")


# N-6 no counted row anywhere: not_applicable when some row has a commit, no_commit when none does
def test_n6_global_total_without_counted_rows(tmp_path, clones):
    docs = new_repo(clones / "docs")
    commit(docs, {"docs/README.md": "# docs\n"}, "2026-12-25T10:00:00+09:00")
    empty = new_repo(clones / "empty")
    commit(empty, {"docs/README.md": "# docs\n"}, "2026-12-26T10:00:00+09:00")
    cfg = config([
        repo_entry("acme/docs", "docs", [target("d", "docs")]),
        repo_entry("acme/empty", "empty", [target("d", "docs")]),
    ])
    rep = daily_ok(tmp_path, cfg, "2026-12-25", "2026-12-26")
    assert total(rep, "2026-12-25", None)["quality_reason"] == "not_applicable"
    assert total(rep, "2026-12-25", "acme/empty")["quality_reason"] == "no_commit"
    assert total(rep, "2026-12-26", None)["arch_reason"] == "not_applicable"


def test_c17_changed_tree_is_recomputed(tmp_path, clones, app):
    commit(app, {"src/acme/util.py": "def f():\n" + "    v = 1\n" * 55 + "    return v\n"}, "2026-12-25T10:00:00+09:00")
    rep = daily_ok(tmp_path, config([repo_entry("app", "app", CORE)]), "2026-12-24", "2026-12-25")
    a, b = (cell(rep, d, "app", "core") for d in ("2026-12-24", "2026-12-25"))
    assert a["lines"] != b["lines"]
    assert a["quality_score"] != b["quality_score"]


def test_c17_same_tree_different_exclusions(tmp_path, clones):
    files = {"pkg/a.py": "x = 1\n", "pkg/long.py": "def f():\n" + "    v = 1\n" * 55 + "    return v\n"}
    for name in ("a", "b"):
        commit(new_repo(clones / name), files, "2026-12-25T10:00:00+09:00")
    cfg = config([repo_entry("a", "a", [target("p", "pkg", ["pkg/long.py"])]), repo_entry("b", "b", [target("p", "pkg", ["other"])])])
    rep = daily_ok(tmp_path, cfg, "2026-12-25", "2026-12-25")
    a, b = (cell(rep, "2026-12-25", n, "p") for n in ("a", "b"))
    assert a["lines"] == 1 and b["lines"] > 50
    assert a["quality_score"] != b["quality_score"]


def test_c15_repos_are_sorted(tmp_path, clones):
    for name in ("z", "a"):
        commit(new_repo(clones / name), FILES, "2026-12-25T10:00:00+09:00")
    cfg = config([repo_entry(n, n, CORE) for n in ("z", "a")])
    rep = daily_ok(tmp_path, cfg, "2026-12-25", "2026-12-25")
    assert [r["name"] for r in rep["repos"]] == ["a", "z"]
    assert [r["repo"] for r in rep["rows"]] == ["a", "z"]


def test_load_config_validates(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"kind": "wrong", "schema_version": 1, "repos": []}))
    with pytest.raises(Exception, match="kind"):
        daily.load_config(path)


@pytest.mark.parametrize("field,value", [
    ("src", "x\x00"), ("branch", "x\x00"),
    ("src", "x\ud800"), ("branch", "x\ud800"), ("branch", "x" * 200000),
])
def test_c21_invalid_text_exit_2(tmp_path, field, value):
    entry = repo_entry("app", "app", [target("core", "src")])
    if field == "src":
        entry["targets"][0]["src"] = value
    else:
        entry[field] = value
    assert_tool_error(run_daily(tmp_path, config([entry]), "2026-12-24", "2026-12-24"), "bad_config")


def test_c21_deep_json_exit_2(tmp_path):
    assert_tool_error(run_daily(tmp_path, "[" * 100000 + "]" * 100000,
                                "2026-12-24", "2026-12-24"), "bad_config")


@pytest.mark.parametrize("start,end", [("0001-01-01", "2026-12-24"),
                                        ("2026-12-24", "9999-12-31")])
def test_c21_unshiftable_dates_exit_2(tmp_path, start, end):
    cfg = config([repo_entry("app", "app", CORE)])
    assert_tool_error(run_daily(tmp_path, cfg, start, end), "bad_date")
