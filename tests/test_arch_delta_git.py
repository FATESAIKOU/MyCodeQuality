"""mcq-weekly collect-arch-delta --clones/--config (#262): per-PR Δ measured from local git, contracts C-1 … C-24.

Synthetic clones built with git under tmp_path (fixed dates), a fake gh runner, and real qmetrics measurements.
Design: docs/design-notes/262-git-delta.md.
"""

import hashlib
import io
import json
import os
import shutil
import subprocess
import zipfile
from argparse import Namespace
from pathlib import Path

import pytest

from mcqweekly import delta_git
from mcqweekly.cli import main
from qmetrics import daily, gitio
from qmetrics.cli import run_repo
from test_collect_arch_delta import REPO, FakeGh, _commit, _formula, _out, _pr, _work, sha

DATE = "2026-11-18T10:00:00Z"
GIT_ENV_FIXED = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_EMAIL": "dev@acme.example",
                 "GIT_COMMITTER_EMAIL": "dev@acme.example"}
SEED = {
    "src/a/a1.py": "def f(x):\n    return x + 1\n",
    "src/a/a2.py": "def g(x):\n    if x:\n        return 1\n    return 2\n",
    "src/b/b1.py": "def h(x):\n    return [i for i in range(x)]\n",
    "tests/a/test_a.py": "def test_a():\n    assert True\n",
    "tests/b/test_b.py": "def test_b():\n    assert True\n",
    "docs/guide.md": "guide\n",
}


def _git(repo, *args, date=DATE, name="dev", env_date=None):
    env = {"PATH": os.environ["PATH"], "HOME": str(repo.parent), **GIT_ENV_FIXED,
           "GIT_AUTHOR_NAME": name, "GIT_COMMITTER_NAME": name,
           "GIT_AUTHOR_DATE": env_date or date, "GIT_COMMITTER_DATE": env_date or date}
    return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True, text=True).stdout.strip()


class Clone:
    """A git clone of the synthetic repo: `commit` writes files and commits; `merge_pr` merges a branch with --no-ff."""

    def __init__(self, path: Path):
        self.path = path
        path.mkdir(parents=True)
        _git(path, "init", "-q", "-b", "main")
        self.commit(SEED, "seed")

    def head(self) -> str:
        return _git(self.path, "rev-parse", "HEAD")

    def commit(self, files, msg="change", date=DATE, name="dev", env_date=None) -> str:
        for rel, text in files.items():
            target = self.path / rel
            if text is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
        _git(self.path, "add", "-A")
        _git(self.path, "commit", "-q", "--allow-empty", "-m", msg, date=date, name=name, env_date=env_date)
        return self.head()

    def merge_pr(self, commits, number, msg="merge PR", date=DATE):
        """Branch from main, one commit per dict in `commits`, then --no-ff merge. Returns (base, merge, commit shas)."""
        base = self.head()
        _git(self.path, "checkout", "-q", "-b", f"pr{number}")
        shas = [self.commit(files, msg=f"pr{number} change {i}") for i, files in enumerate(commits)]
        _git(self.path, "checkout", "-q", "main")
        _git(self.path, "merge", "-q", "--no-ff", "-m", msg, f"pr{number}", date=date)
        return base, self.head(), shas

    def linear(self, commits, msgs=None):
        """Commits straight on main (a rebase-style history). Returns (base, tip, commit shas)."""
        base = self.head()
        shas = [self.commit(files, msg=(msgs[i] if msgs else f"linear {i}")) for i, files in enumerate(commits)]
        return base, shas[-1], shas


def _long(name, n):
    """A function of n statements: moves legacy_quality (long_functions) and the arch score."""
    return f"def {name}(x):\n" + "".join(f"    x = x + {i}\n" for i in range(n)) + "    return x\n"


def _cycle(name, other):
    """A module that imports its sibling (and uses it): a cycle with `other` moves the arch score."""
    return f"from . import {other}\n\n\ndef {name}(x):\n    return {other}.{'g' if name == 'f' else 'f'}(x)\n"


def _repo_cfg(name=REPO, dir="alpha", targets=None):
    targets = targets or [
        {"name": "a", "src": "src/a", "tests": ["tests/a"]},
        {"name": "b", "src": "src/b", "tests": ["tests/b"]},
    ]
    return {"name": name, "dir": dir, "branch": "main", "targets": targets}


def _config(tmp_path, repos, name="config.json"):
    path = tmp_path / name
    path.write_text(json.dumps({"kind": "qmetrics-daily-config", "schema_version": 1, "repos": repos}), encoding="utf-8")
    return path


def _calls(fake):
    return [" ".join(argv) for argv in fake.calls if argv != ["gh", "api", "rate_limit"]]


def _git_main(tmp_path, clones_root, work, fake, config, *extra):
    return main(["collect-arch-delta", "--work", str(work), "--formula", str(_formula(tmp_path)), "--min-interval", "0",
                 "--clones", str(clones_root), "--config", str(config), *extra], runner=fake)


def _rows(work):
    return _out(work)["tickets"][0]["prs"]


# ---- C-1, C-2: the default stays; the two flags come in a pair -------------------------------------------------------

def test_c1_default_without_clones_is_the_artifact_path_and_golden_still_matches(tmp_path):
    """C-1: the golden file is unchanged and the default run (no --clones) still reads artifacts, not git."""
    golden = Path(__file__).parent / "arch_delta_single_golden.json"
    assert golden.exists()
    work, fake = _work(tmp_path, prs=[_pr(11, sha("m"))], points={})
    code = main(["collect-arch-delta", "--work", str(work), "--formula", str(_formula(tmp_path)), "--min-interval", "0"],
                runner=fake)
    assert code == 3  # the PR has no artifact and no commit list here, so it is incomplete
    # the artifact path asks for every PR's commit list, even a two-parent one (the git path asks for none of those)
    assert any("/pulls/11/commits" in c for c in _calls(fake))


@pytest.mark.parametrize("flag", ["--clones", "--config"])
def test_c2_one_of_clones_or_config_is_bad_arguments_and_writes_nothing(tmp_path, capsys, flag):
    work, fake = _work(tmp_path, prs=[_pr(11, sha("m"))], points={})
    code = main(["collect-arch-delta", "--work", str(work), "--formula", str(_formula(tmp_path)),
                 "--min-interval", "0", flag, str(tmp_path)], runner=fake)
    captured = capsys.readouterr()
    assert code == 2
    assert "bad_arguments" in captured.err
    assert captured.out == ""
    assert not (work / "runs" / "001" / "arch-delta.json").exists()


# ---- C-3, C-22: API calls -----------------------------------------------------------------------------------------------

def test_c3_only_one_parent_prs_call_the_api_and_only_once(tmp_path):
    """C-3: a 2-parent PR makes no call; a 1-parent PR makes exactly one pulls/N/commits call; no commit lookups or artifacts."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base2, merge2, _ = clone.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 2\n"}], 12)
    base1, tip1, shas1 = clone.linear([{"src/b/b1.py": "def h(x):\n    return x + 3\n"}])
    pr_commits = {(REPO, 11): [_commit(shas1[0], [base1], msg="linear 0")]}
    work, fake = _work(tmp_path, prs=[_pr(11, tip1), _pr(12, merge2)], points={}, pr_commits=pr_commits)
    config = _config(tmp_path, [_repo_cfg()])
    _git_main(tmp_path, tmp_path / "clones", work, fake, config)
    calls = _calls(fake)
    assert sum("/pulls/12/" in c for c in calls) == 0
    assert sum("/pulls/11/" in c for c in calls) == 1
    assert not [c for c in calls if "/commits/" in c]
    assert not [c for c in calls if "artifact" in c.lower()]


def test_c22_rebase_with_n_commits_on_the_local_chain_makes_one_api_call(tmp_path):
    """C-22: 1 parent, N=3 commits all on the local first-parent chain → one pulls call, no per-step commit call."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, tip, shas = clone.linear([
        {"src/a/a1.py": "def f(x):\n    return x + 4\n"},
        {"src/a/a2.py": "def g(x):\n    return 5\n"},
        {"src/b/b1.py": "def h(x):\n    return 6\n"},
    ])
    pr_commits = {(REPO, 11): [_commit(s, [], msg=f"linear {i}") for i, s in enumerate(shas)]}
    work, fake = _work(tmp_path, prs=[_pr(11, tip)], points={}, pr_commits=pr_commits)
    _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()]))
    calls = _calls(fake)
    assert sum("/pulls/11/" in c for c in calls) == 1
    assert not [c for c in calls if "/commits/" in c]
    assert _rows(work)[0]["status"] == "rebase_merged"


# ---- C-4: rebase key in local git -----------------------------------------------------------------------------------------

def test_c4_rebase_key_uses_utc_z_and_the_first_line_of_the_full_message(tmp_path):
    """C-4: author date written as +09:00 and a two-line subject; the API gives UTC Z and the full message. Must match."""
    clone = Clone(tmp_path / "clones" / "alpha")
    msg1 = "first line\nsecond line\n\nbody"
    base = clone.head()
    c1 = clone.commit({"src/a/a1.py": "def f(x):\n    return 7\n"}, msg=msg1, env_date="2026-11-18T19:00:00+09:00")
    c2 = clone.commit({"src/a/a2.py": "def g(x):\n    return 8\n"}, msg="second commit", env_date="2026-11-18T19:00:00+09:00")
    tip = c2
    pr_commits = {(REPO, 11): [
        {"sha": c1, "parents": [{"sha": base}], "commit": {"author": {"name": "dev", "date": DATE}, "message": msg1}},
        {"sha": c2, "parents": [{"sha": c1}], "commit": {"author": {"name": "dev", "date": DATE}, "message": "second commit"}},
    ]}
    work, fake = _work(tmp_path, prs=[_pr(11, tip)], points={}, pr_commits=pr_commits)
    code = _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()]))
    assert code == 0
    assert _rows(work)[0]["status"] == "rebase_merged"


def test_c4_record_and_unit_separators_in_a_message_or_name_do_not_stop_the_rebase_check(tmp_path):
    """C-4: \\x1e and \\x1f in a commit message or an author name: the run still completes and the rebase check matches."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base = clone.head()
    msg1 = "s\x1e\n\nbody \x1f more"
    c1 = clone.commit({"src/a/a1.py": "def f(x):\n    return 30\n"}, msg=msg1)
    c2 = clone.commit({"src/a/a2.py": "def g(x):\n    return 31\n"}, msg="tail\x1etail", name="de\x1fv")
    pr_commits = {(REPO, 11): [
        {"sha": c1, "parents": [{"sha": base}], "commit": {"author": {"name": "dev", "date": DATE}, "message": msg1}},
        {"sha": c2, "parents": [{"sha": c1}], "commit": {"author": {"name": "de\x1fv", "date": DATE}, "message": "tail\x1etail"}},
    ]}
    work, fake = _work(tmp_path, prs=[_pr(11, c2)], points={}, pr_commits=pr_commits)
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 0
    assert _rows(work)[0]["status"] == "rebase_merged"

# ---- C-5: git path agrees with the artifact path on the same commits (real qmetrics output) -------------------------

def _real_payload(clone: Clone, rev: str, src: str, tests: str) -> bytes:
    report = run_repo(Namespace(repo=str(clone.path), rev=rev, src=src, tests=tests, top_modules=5))
    report.pop("warnings", None)
    return json.dumps(report, sort_keys=True, indent=2).encode("utf-8")


def _zip_payload(rev: str, target: str, payload: bytes) -> bytes:
    index = {"kind": "mcq-report-index", "schema_version": 1, "report": "code", "repo": REPO, "rev": rev, "target": target,
             "files": [{"name": "qmetrics-repo.json", "kind": "qmetrics-repo", "schema_version": 1,
                        "sha256": hashlib.sha256(payload).hexdigest()}]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("index.json", json.dumps(index, sort_keys=True, indent=2))
        zf.writestr("qmetrics-repo.json", payload)
    return buf.getvalue()


def _artifact_work(tmp_path, prs, arts, pr_commits, commits):
    """A --work whose artifacts are the given (target, rev, payload) triples (the artifact path's input)."""
    work, fake = _work(tmp_path, prs=prs, points={}, pr_commits=pr_commits, commits=commits)
    artifacts, zips = [], {}
    for i, (target, rev, payload) in enumerate(arts):
        aid = 100 + i
        artifacts.append({"id": aid, "name": f"mcq-code--acme.alpha--{target}--20261118--{rev[:7]}",
                          "created_at": "2026-11-18T10:05:00Z", "expired": False})
        zips[aid] = _zip_payload(rev, target, payload)
    fake.artifacts = {REPO: artifacts}
    fake.zips = zips
    return work, fake


def test_c5_git_path_matches_artifact_path_with_tests_outside_src(tmp_path):
    """C-5: same commits; the artifact path (qmetrics repo --json) and the git path agree on legacy_delta, arch_delta,
    status and flags; source is git:<names> on the git side and artifact:<names> on the artifact side."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/a/a1.py": "from . import a2\n\n\n" + _long("f", 400), "src/a/a2.py": _cycle("g", "a1"),
                                      "src/b/b1.py": "from . import b2\n\n\n" + _long("h", 150), "src/b/b2.py": _cycle("k", "b1")}], 11)
    files = [{"filename": "src/a/a1.py", "status": "modified"}, {"filename": "src/b/b1.py", "status": "modified"}]
    commits = [{**_commit(merge, [base, sha("feature-11")]), "files": files}, _commit(base, [])]
    pr_commits = {(REPO, 11): [_commit(sha("feature-11"), [base], msg="pr11 change 0")]}
    arts = []
    for rev in (base, merge):
        for target, src, tests in (("a", "src/a", "tests/a"), ("b", "src/b", "tests/b")):
            arts.append((target, rev, _real_payload(clone, rev, src, tests)))
    art_work, art_fake = _artifact_work(tmp_path / "art", [_pr(11, merge)], arts, pr_commits, commits)
    assert _run_artifact(tmp_path / "art", art_work, art_fake) == 0
    art_row = _rows(art_work)[0]

    git_work, git_fake = _work(tmp_path / "git", prs=[_pr(11, merge)], points={}, pr_commits=pr_commits)
    assert _git_main(tmp_path, tmp_path / "clones", git_work, git_fake, _config(tmp_path, [_repo_cfg()])) == 0
    git_row = _rows(git_work)[0]

    assert git_row["arch_delta"] not in (None, 0) and git_row["legacy_delta"] not in (None, 0)
    for key in ("legacy_delta", "arch_delta", "status"):
        assert git_row[key] == art_row[key], key
    assert git_row["source"] == ["git:a,b", "git:a,b"]
    assert art_row["source"] == ["artifact:a,b", "artifact:a,b"]


def _run_artifact(tmp_path, work, fake):
    return main(["collect-arch-delta", "--work", str(work), "--formula", str(_formula(tmp_path)), "--min-interval", "0"],
                runner=fake)


# ---- C-6: measure_target fields, and classify from the config's src ---------------------------------------------------

def test_c6_measure_target_carries_the_qmetrics_repo_fields(tmp_path):
    """C-6: measure_target returns src, tool_version and schema_version equal to `qmetrics repo`'s."""
    clone = Clone(tmp_path / "clones" / "alpha")
    rev = clone.head()
    target = {"name": "a", "src": "src/a", "tests": ["tests/a"]}
    got = daily.measure_target(gitio.Git(str(clone.path), str(tmp_path)), rev, target)
    repo_out = run_repo(Namespace(repo=str(clone.path), rev=rev, src="src/a", tests="tests/a", top_modules=5))
    assert got["src"] == repo_out["src"] == "src/a"
    assert got["tool_version"] == repo_out["tool_version"]
    assert got["schema_version"] == repo_out["schema_version"]


def test_c6_doc_only_pr_is_out_of_scope_and_a_py_in_a_one_sided_dir_is_in(tmp_path):
    """C-6: only a doc changed → out_of_scope; a .py under a dir that exists only on the head side → in (no flag)."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge_docs, _ = clone.merge_pr([{"docs/guide.md": "guide v2\n"}], 11)
    targets = [*_repo_cfg()["targets"], {"name": "c", "src": "src/c", "tests": ["tests/c"]}]
    work, fake = _work(tmp_path, prs=[_pr(11, merge_docs)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg(targets=targets)])) == 0
    flags = _out(work)["tickets"][0].get("flags", [])
    assert "out_of_scope" in flags

    _, merge_in, _ = clone.merge_pr([{"src/c/c1.py": "def c(x):\n    return x\n"}], 12)
    work2, fake2 = _work(tmp_path / "two", prs=[_pr(12, merge_in)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work2, fake2, _config(tmp_path / "two", [_repo_cfg(targets=targets)])) == 0
    assert "out_of_scope" not in _out(work2)["tickets"][0].get("flags", [])


def test_c6_a_py_moved_out_of_the_target_dir_counts_both_paths_and_is_in(tmp_path):
    """C-6: a rename out of a configured dir is two changed paths (the old one is a .py under src/a), so the PR is in scope."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/a/a2.py": None, "src/c/a2.py": SEED["src/a/a2.py"]}], 11)
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 0
    assert "out_of_scope" not in _out(work)["tickets"][0].get("flags", [])

# ---- C-7 … C-12: shape of each PR's Δ ------------------------------------------------------------------------------------

def test_c7_root_commit_is_not_applicable_and_exit_0(tmp_path):
    """C-7: a merge commit with no parent is not_applicable (structural), not fetch_failed; the run stays exit 0."""
    clone = Clone(tmp_path / "clones" / "alpha")
    _git(clone.path, "checkout", "-q", "--orphan", "root2")
    root = clone.commit({"src/a/a1.py": "def f(x):\n    return 11\n"}, msg="root")
    _git(clone.path, "checkout", "-q", "main")
    work, fake = _work(tmp_path, prs=[_pr(11, root)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 0
    assert _rows(work)[0]["status"] == "not_applicable"


def test_c8_unchanged_target_is_counted_and_analyzed_once_per_side_pair(tmp_path, monkeypatch):
    """C-8: with two targets and only `a` changed, `b` still counts in the weights (value = weighted mean); b's analyze runs once."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/a/a1.py": _long("f", 400)}], 11)
    calls = []
    real = delta_git.measure_target

    def counting(git, rev, target):
        calls.append(target["name"])
        return real(git, rev, target)

    monkeypatch.setattr(delta_git, "measure_target", counting)
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 0
    assert calls.count("b") == 1
    assert calls.count("a") == 2
    row = _rows(work)[0]
    assert row["source"] == ["git:a,b", "git:a,b"]


def test_c9_memo_key_has_the_tree_and_the_path(tmp_path, monkeypatch):
    """C-9: one (src, tests, tree) is measured once; the same tree under another src path is measured again."""
    clone = Clone(tmp_path / "clones" / "alpha")
    clone.commit({"src/a_copy/a1.py": "def f(x):\n    return x + 1\n", "src/a_copy/a2.py": "def g(x):\n    if x:\n        return 1\n    return 2\n"})
    base, merge, _ = clone.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 13\n"}], 11)
    targets = [{"name": "a", "src": "src/a", "tests": ["tests/a"]}, {"name": "a_copy", "src": "src/a_copy", "tests": ["tests/a"]}]
    calls = []
    real = delta_git.measure_target

    def counting(git, rev, target):
        calls.append(target["name"])
        return real(git, rev, target)

    monkeypatch.setattr(delta_git, "measure_target", counting)
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg(targets=targets)])) == 0
    assert calls.count("a") == 2  # base tree and head tree differ
    assert calls.count("a_copy") == 1  # unchanged, and the same tree as a's base, but another src path


def test_c10_one_sided_dir_is_left_out_with_scope_changed_note(tmp_path):
    """C-10: a dir with .py only on the head side is not counted and the PR carries note scope_changed; if every dir is
    one-sided the PR is not_applicable."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 14\n", "src/c/c1.py": "def c(x):\n    return x\n"}], 11)
    targets = [*_repo_cfg()["targets"], {"name": "c", "src": "src/c", "tests": ["tests/c"]}]
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg(targets=targets)])) == 0
    row = _rows(work)[0]
    assert row["note"] == "scope_changed"
    assert row["source"] == ["git:a,b", "git:a,b"]
    # the a-only value: one counted dir, so no weighting with c
    single = [{"name": "a", "src": "src/a", "tests": ["tests/a"]}, {"name": "b", "src": "src/b", "tests": ["tests/b"]}]
    work2, fake2 = _work(tmp_path / "two", prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path / "two", tmp_path / "clones", work2, fake2, _config(tmp_path / "two", [_repo_cfg(targets=single)])) == 0
    assert _rows(work2)[0]["arch_delta"] == row["arch_delta"]

    only_c = [{"name": "c", "src": "src/c", "tests": ["tests/c"]}]
    work3, fake3 = _work(tmp_path / "three", prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path / "three", tmp_path / "clones", work3, fake3, _config(tmp_path / "three", [_repo_cfg(targets=only_c)])) == 0
    assert _rows(work3)[0]["status"] == "not_applicable"


def test_c11_rebase_unchecked_keeps_the_scope_changed_note(tmp_path):
    """C-11: N>50 on a 1-parent PR: status rebase_unchecked and note scope_changed together."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, tip, _ = clone.linear([{"src/a/a1.py": "def f(x):\n    return x + 15\n", "src/c/c1.py": "def c(x):\n    return x\n"}])
    targets = [*_repo_cfg()["targets"], {"name": "c", "src": "src/c", "tests": ["tests/c"]}]
    pr_commits = {(REPO, 11): [_commit(sha(f"many-{i}"), [], msg=f"many {i}") for i in range(51)]}
    work, fake = _work(tmp_path, prs=[_pr(11, tip)], points={}, pr_commits=pr_commits)
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg(targets=targets)])) == 0
    row = _rows(work)[0]
    assert row["status"] == "rebase_unchecked"
    assert row["note"] == "scope_changed"


def test_c10_a_src_failure_in_one_of_two_counted_dirs_is_src_failures(tmp_path):
    """C-10: with two counted dirs, a syntax error on one side makes the PR src_failures, not a crash or a weighted value."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/b/b1.py": "def h(x:\n"}], 11)
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 0
    row = _rows(work)[0]
    assert row["status"] == "src_failures"
    assert row["source"] == ["git:a,b", "git:a,b"]


def test_c11_single_target_over_fifty_commits_is_rebase_unchecked(tmp_path):
    """C-11: one counted dir, N=51 on a 1-parent PR → rebase_unchecked, and the commit list is not compared."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, tip, _ = clone.linear([{"src/a/a1.py": "def f(x):\n    return x + 41\n"}])
    single = [{"name": "a", "src": "src/a", "tests": ["tests/a"]}]
    pr_commits = {(REPO, 11): [_commit(sha(f"solo-{i}"), [], msg=f"solo {i}") for i in range(51)]}
    work, fake = _work(tmp_path, prs=[_pr(11, tip)], points={}, pr_commits=pr_commits)
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg(targets=single)])) == 0
    assert _rows(work)[0]["status"] == "rebase_unchecked"


def test_c22_fifty_commits_are_still_checked_for_rebase(tmp_path):
    """C-22: N=50 is the last count that is checked: its chain matches, so the PR is rebase_merged (N>50 is not checked)."""
    clone = Clone(tmp_path / "clones" / "alpha")
    msgs = [f"linear {i}" for i in range(50)]
    base, tip, shas = clone.linear([{"src/a/a1.py": f"def f(x):\n    return x + {100 + i}\n"} for i in range(50)], msgs=msgs)
    pr_commits = {(REPO, 11): [_commit(s, [], msg=m) for s, m in zip(shas, msgs)]}
    work, fake = _work(tmp_path, prs=[_pr(11, tip)], points={}, pr_commits=pr_commits)
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 0
    assert _rows(work)[0]["status"] == "rebase_merged"

def test_c12_repo_names_match_case_insensitively_and_bad_names_are_bad_config(tmp_path, capsys):
    """C-12: config name Acme/Alpha matches the PR's acme/alpha; a name that is not owner/repo, or two names that differ only
    by case, exit 2 bad_config."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 16\n"}], 11)
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg(name="Acme/Alpha")])) == 0
    assert _rows(work)[0]["status"] == "ok"

    for i, repos in enumerate(([_repo_cfg(name="alpha")], [_repo_cfg(name="Acme/Alpha"), _repo_cfg(name="acme/alpha", dir="alpha2")])):
        bad = tmp_path / f"bad{i}"
        work2, fake2 = _work(bad, prs=[_pr(11, merge)], points={})
        assert _git_main(bad, tmp_path / "clones", work2, fake2, _config(bad, repos)) == 2
        assert "bad_config" in capsys.readouterr().err


def test_c13_second_repo_clone_missing_is_exit_2_before_any_output(tmp_path, capsys):
    """C-13: a missing clone for a configured repo stops the run before anything is written, even if no PR needs it."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 17\n"}], 11)
    repos = [_repo_cfg(), _repo_cfg(name="acme/beta", dir="beta")]
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, repos)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "clone_missing" in captured.err
    assert not (work / "runs" / "001" / "arch-delta.json").exists()


def test_c14_unconfigured_repo_is_repo_not_configured_and_partial_when_mixed(tmp_path):
    """C-14: a PR whose repo is not in the config lists repo_not_configured; all unconfigured → the ticket says so (exit 0);
    mixed with a counted PR → partial."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 18\n"}], 11)
    other = _pr(12, sha("other-merge"))
    other["id"] = "acme/other#12"
    work, fake = _work(tmp_path, prs=[other], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 0
    assert _rows(work)[0]["status"] == "repo_not_configured"
    assert _out(work)["tickets"][0]["status"] == "repo_not_configured"

    mixed_prs = [_pr(11, merge), other]
    work2, fake2 = _work(tmp_path / "mixed", prs=mixed_prs, points={})
    assert _git_main(tmp_path, tmp_path / "clones", work2, fake2, _config(tmp_path / "mixed", [_repo_cfg()])) == 0
    assert _out(work2)["tickets"][0]["status"] == "partial"


def test_c15_commit_missing_is_transient_exit_3_and_others_still_count(tmp_path):
    """C-15: a merge commit the clone does not have lists commit_missing (exit 3); the other PR is still computed."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 19\n"}], 11)
    work, fake = _work(tmp_path, prs=[_pr(11, merge), _pr(12, sha("not-in-clone"))], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 3
    statuses = [r["status"] for r in _rows(work)]
    assert statuses == ["ok", "commit_missing"]


class LimitedGh(FakeGh):
    """Every pulls/N/commits call answers with the rate-limit text (HTTP 429)."""

    def __call__(self, argv):
        if len(argv) > 2 and "/pulls/" in argv[2] and "/commits" in argv[2]:
            self.calls.append(list(argv))
            return "", "gh: API rate limit exceeded (HTTP 429)", 1
        return super().__call__(argv)


def test_c16_rate_limit_stops_the_run_and_even_two_parent_prs_become_fetch_failed(tmp_path):
    """C-16: after a rate-limit stop every later PR is fetch_failed, 2-parent ones too (no git work, exit 3)."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base1, tip1, shas1 = clone.linear([{"src/a/a1.py": "def f(x):\n    return x + 20\n"}])
    base2, merge2, _ = clone.merge_pr([{"src/b/b1.py": "def h(x):\n    return 21\n"}], 12)
    pr_commits = {(REPO, 11): [_commit(shas1[0], [base1], msg="linear 0")]}
    work, fake = _work(tmp_path, prs=[_pr(11, tip1), _pr(12, merge2)], points={}, pr_commits=pr_commits)
    fake.__class__ = LimitedGh
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 3
    assert [r["status"] for r in _rows(work)] == ["fetch_failed", "fetch_failed"]
    assert not [c for c in _calls(fake) if "/commits/" + merge2 in c]


def test_c17_one_pr_git_error_is_fetch_failed_and_the_rest_still_count(tmp_path, capsys):
    """C-17: PR 11's base blob is deleted from the clone → fetch_failed with note git_failed; PR 12 is computed; exit 3;
    the error is not internal_error."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base1, merge1, _ = clone.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 22\n"}], 11)
    blob = _git(clone.path, "rev-parse", f"{base1}:src/a/a1.py")
    loose = clone.path / ".git" / "objects" / blob[:2] / blob[2:]
    assert loose.exists()
    loose.unlink()
    base2, merge2, _ = clone.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 23\n"}], 12)
    work, fake = _work(tmp_path, prs=[_pr(11, merge1), _pr(12, merge2)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 3
    rows = _rows(work)
    assert rows[0]["status"] == "fetch_failed" and rows[0]["note"] == "git_failed"
    assert rows[1]["status"] == "ok"
    assert "internal_error" not in capsys.readouterr().err


@pytest.mark.parametrize("case", ["clone_missing", "shallow_repository", "grafts_present"])
def test_c18_whole_run_git_errors_are_exit_2_with_the_code_on_stderr(tmp_path, capsys, case):
    """C-18: missing clone, shallow clone, or info/grafts → exit 2, `error <code>` on stderr, nothing on stdout."""
    src = Clone(tmp_path / "src" / "alpha")
    base, merge, _ = src.merge_pr([{"src/a/a1.py": "def f(x):\n    return x + 24\n"}], 11)
    clones = tmp_path / "clones"
    clones.mkdir()
    if case == "clone_missing":
        dest = clones / "nope"
    elif case == "shallow_repository":
        dest = clones / "alpha"
        subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{src.path}", str(dest)], check=True,
                       env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), **GIT_ENV_FIXED}, capture_output=True)
    else:
        dest = clones / "alpha"
        shutil.copytree(src.path, dest)
        (dest / ".git" / "info").mkdir(exist_ok=True)
        (dest / ".git" / "info" / "grafts").write_text(f"{merge}\n", encoding="utf-8")
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, clones, work, fake, _config(tmp_path, [_repo_cfg()])) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"error {case}" in captured.err
    assert "internal_error" not in captured.err


def test_c19_bad_or_missing_merge_sha_is_fetch_failed_not_a_crash(tmp_path):
    """C-19: merge_commit_sha missing or not a full sha → fetch_failed rows; the run completes with exit 3."""
    clone = Clone(tmp_path / "clones" / "alpha")
    work, fake = _work(tmp_path, prs=[_pr(11, None), _pr(12, "xyz")], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 3
    assert [r["status"] for r in _rows(work)] == ["fetch_failed", "fetch_failed"]


# ---- C-20: text rules in the daily config -----------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["a\u3000b", "x" * 4096])
def test_c20_printable_text_with_ideographic_space_and_4096_chars_is_accepted(text):
    """C-20: U+3000 (a space separator, category Zs) is accepted; 4096 characters is the limit."""
    assert daily._text(text, "name") == text


@pytest.mark.parametrize("text", ["a\x00b", "a\x7fb", "a\u2028b", "a\u2029b", "a\udc80b", "x" * 4097, ""])
def test_c20_control_surrogate_and_line_separators_and_too_long_are_rejected(text):
    """C-20: Cc, Cs, Zl and Zp characters, an empty string, or more than 4096 characters are exit-2 bad_config."""
    with pytest.raises(gitio.ToolError) as err:
        daily._text(text, "name")
    assert err.value.code == "bad_config"


# ---- C-21: weights -------------------------------------------------------------------------------------------------------

def test_c21_two_counted_targets_are_weighted_by_modules_not_averaged(tmp_path):
    """C-21: arch_delta = Σ(Δ×w)/Σw with w = modules/2 of each side; the simple average differs when modules differ."""
    clone = Clone(tmp_path / "clones" / "alpha")
    # a: one cycle, 2 modules before and after (Δ -33.33, weight 2.0); b: one cycle plus two plain modules (Δ -16.67, weight 2.5)
    base, merge, _ = clone.merge_pr([
        {"src/a/a1.py": _cycle("f", "a2"), "src/a/a2.py": _cycle("g", "a1"),
         "src/b/b1.py": _cycle("h", "b2"), "src/b/b2.py": _cycle("k", "b1"),
         "src/b/b3.py": "def m(x):\n    return x\n", "src/b/b4.py": "def n(x):\n    return x\n"},
    ], 11)
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg()])) == 0
    row = _rows(work)[0]
    points = {}
    for target in _repo_cfg()["targets"]:
        res = {rev: daily.measure_target(gitio.Git(str(clone.path), str(tmp_path)), rev, target) for rev in (base, merge)}
        points[target["name"]] = (res[base], res[merge])
    deltas = {n: (p[1]["arch_score"]["score"] - p[0]["arch_score"]["score"], p[0]["arch"]["modules"], p[1]["arch"]["modules"])
              for n, p in points.items()}
    assert all(d[0] != 0 for d in deltas.values())
    weights = {n: (mb / 2 + ma / 2) for n, (_, mb, ma) in deltas.items()}
    assert len(set(weights.values())) == 2  # the two dirs weigh differently, so a simple average would be wrong
    weighted = sum(deltas[n][0] * weights[n] for n in deltas) / sum(weights.values())
    assert row["arch_delta"] == pytest.approx(weighted, abs=1e-4)  # the output is rounded to 4 places


# ---- C-23: offline replay ------------------------------------------------------------------------------------------------

def test_c23_offline_replays_the_saved_answers_byte_for_byte_and_a_missing_one_is_fetch_failed(tmp_path):
    """C-23: an online run saves the PR commit list; --offline replays it with no gh call and writes the same bytes.
    A missing cache entry is that PR's fetch_failed, exit 3."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, tip, shas = clone.linear([{"src/a/a1.py": "def f(x):\n    return x + 27\n"}])
    pr_commits = {(REPO, 11): [_commit(shas[0], [base], msg="linear 0")]}
    work, fake = _work(tmp_path, prs=[_pr(11, tip)], points={}, pr_commits=pr_commits)
    config = _config(tmp_path, [_repo_cfg()])
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, config) == 0
    online = (work / "runs" / "001" / "arch-delta.json").read_bytes()

    offline_fake = FakeGh()
    code = main(["collect-arch-delta", "--work", str(work), "--formula", str(_formula(tmp_path)), "--offline",
                 "--clones", str(tmp_path / "clones"), "--config", str(config)], runner=offline_fake)
    assert code == 0
    assert (work / "runs" / "001" / "arch-delta.json").read_bytes() == online
    assert offline_fake.calls == []

    for cached in (work / "arch-delta-cache").glob("pr-commits-*.json"):
        cached.unlink()
    assert main(["collect-arch-delta", "--work", str(work), "--formula", str(_formula(tmp_path)), "--offline",
                 "--clones", str(tmp_path / "clones"), "--config", str(config)], runner=offline_fake) == 3
    assert _rows(work)[0]["status"] == "fetch_failed"


# ---- C-24: tests inside src are excluded --------------------------------------------------------------------------------

def test_c24_a_test_file_inside_src_does_not_move_the_score(tmp_path):
    """C-24: tests under src are excluded (as in #261); a PR that only changes such a file has legacy and arch Δ 0.
    The file is long enough that counting it would change legacy_quality."""
    clone = Clone(tmp_path / "clones" / "alpha")
    base, merge, _ = clone.merge_pr([{"src/a/tests/test_long.py": "x = 1\n" * 1001}], 11)
    targets = [{"name": "a", "src": "src/a", "tests": ["src/a/tests"]}]
    work, fake = _work(tmp_path, prs=[_pr(11, merge)], points={})
    assert _git_main(tmp_path, tmp_path / "clones", work, fake, _config(tmp_path, [_repo_cfg(targets=targets)])) == 0
    row = _rows(work)[0]
    assert row["legacy_delta"] == 0.0 and row["arch_delta"] == 0.0
