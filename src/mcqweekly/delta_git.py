"""Per-PR Δ measured from local git clones (#262). Design: docs/design-notes/262-git-delta.md.

The PR list and the merge commits come from the snapshot. Only a one-parent merge calls GitHub (its commit list, for the
rebase check), through the same paced `api` the artifact path uses. Nothing here reads the clock or the network.
"""

import datetime as dt
import re
from contextlib import contextmanager

from mcqreport.common import ToolError
from mcqreport.names import repo_slug
from mcqweekly._artifacts import ArtifactFail
from mcqweekly._delta_rows import (
    N_MAX, PR_COMMITS_PAGE, SHA_RE, _commit_key, _delta_row, _src_failure, _unavailable, merged_row, target_guard,
)
from mcqweekly.arch_scope import classify
from mcqweekly.pacing import QuotaStop, RateLimitStop
from qmetrics import gitio
from qmetrics.code_quality import pr_delta
from qmetrics.daily import load_config as _load_config, measure_target, open_clone, tree_sha
from qmetrics.repo import source_blobs

NAME_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
POINT_KEYS = ("applicable", "arch", "arch_score", "counts", "parse_failures", "ratios", "schema_version", "tool_version")


@contextmanager
def _boundary():
    """qmetrics' ToolErrors leave this module as mcqreport's, the only place that converts them."""
    try:
        yield
    except gitio.ToolError as e:
        raise ToolError(e.code, e.message) from None


def load_config(path):
    with _boundary():
        return _load_config(path)


def _local_keys(text):
    """(author name, UTC author date, subject) per record of the `git log` output (design §2.1)."""
    keys = []
    for rec in text.split("\x1e"):
        rec = rec.removeprefix("\n")  # --format= ends each record with a newline
        if rec:
            name, at, message = rec.split("\x1f", 2)
            when = dt.datetime.fromtimestamp(int(at), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            keys.append((name, when, message.split("\n", 1)[0]))
    return keys


class GitEngine:
    """Builds the per-PR rows from the configured clones. `api` is the artifact engine's paced `_api`."""

    def __init__(self, config, clones, home, api):
        self.api = api
        self.aborted: str | None = None
        self.memo = {}
        self.repos = {}
        with _boundary():
            for r in config["repos"]:
                key = r["name"].casefold()
                if not NAME_RE.fullmatch(r["name"]):
                    raise ToolError("bad_config", f"repo name must be owner/repo: {r['name']}")
                if key in self.repos:
                    raise ToolError("bad_config", f"repo names differ only by case: {r['name']}")
                git = open_clone(clones, r, home)
                gitio.preflight(git)
                self.repos[key] = (r, git)

    def _measured(self, git, rev, target):
        """measure_target once per (src, tests, src tree) (C-9); only the fields pr_delta and the guards read are kept."""
        key = (target["src"], tuple(target["tests"]), tree_sha(git, rev, target["src"]))
        if key not in self.memo:
            res = measure_target(git, rev, target)
            self.memo[key] = {k: res[k] for k in POINT_KEYS}
        return self.memo[key]

    def _is_rebase(self, git, merge, commits):
        """The PR's N commits against the first-parent chain of the merge, N steps of local git log (C-4, C-22)."""
        expected = [_commit_key(c) for c in reversed(commits)]
        out = git.out("log", "--first-parent", "--no-show-signature", "-n", str(len(commits)),
                      "--format=%an%x1f%at%x1f%B%x1e", merge)
        return _local_keys(out.decode("utf-8", "replace")) == expected

    def _counted(self, number, git, base, merge, targets, status_hint):
        """The row for one PR's counted targets: a target counts when both sides have .py (C-10); unchanged ones too (C-8)."""
        counted = {}
        one_sided = False
        for t in targets:
            sides = [bool(source_blobs(git, rev, t["src"], tuple(t["tests"]))) for rev in (base, merge)]
            one_sided = one_sided or sides[0] != sides[1]
            if all(sides):
                counted[t["name"]] = (self._measured(git, base, t), self._measured(git, merge, t))
        names = sorted(counted)
        source = [f"git:{','.join(names)}"] * 2 if names else ["none", "none"]
        if not names:
            row = _unavailable("not_applicable", number, base, merge, source)
        elif any(_src_failure(p) for pair in counted.values() for p in pair):
            row = _unavailable("src_failures", number, base, merge, source)
        elif len(names) == 1:
            row = _delta_row(number, base, merge, source, pr_delta(*counted[names[0]]), status_hint, None)
        elif guard := target_guard(counted):
            row = _unavailable(guard, number, base, merge, source)
        else:
            row = merged_row(number, base, merge, source, counted, status_hint)
        if one_sided:
            row["note"] = "scope_changed"
        return row

    def pr_result(self, repo, number, merge_sha, known):
        """Δ of one merged PR. `known` receives the base, the changed files and the points as soon as they are read."""
        if not isinstance(merge_sha, str) or not SHA_RE.fullmatch(merge_sha):
            return _unavailable("fetch_failed", number, None, None, ["none", "none"])
        entry = self.repos.get(repo.casefold())
        if entry is None:
            return _unavailable("repo_not_configured", number, None, merge_sha, ["none", "none"])
        cfg, git = entry
        known["points"] = [{"src": t["src"]} for t in cfg["targets"]]
        known["scope_complete"] = True
        if git.run("cat-file", "-e", merge_sha + "^{commit}", check=False).returncode != 0:
            return _unavailable("commit_missing", number, None, merge_sha, ["none", "none"])
        parents = git.text("rev-list", "--parents", "-n1", merge_sha).split()[1:]
        if not parents:
            return _unavailable("not_applicable", number, None, merge_sha, ["none", "none"])
        base = parents[0]
        known["base"] = base
        if git.run("cat-file", "-e", base + "^{commit}", check=False).returncode != 0:
            return _unavailable("commit_missing", number, base, merge_sha, ["none", "none"])
        names = gitio.split_z(git.out("diff", "--name-only", "--no-renames", "-z", base, merge_sha))
        known["files"] = [{"filename": name, "status": "changed"} for name in names]

        status_hint = None
        if len(parents) == 1:
            commits = self.api(f"pr-commits-{repo_slug(repo)}-{number}",
                               ["gh", "api", f"repos/{repo}/pulls/{number}/commits?per_page={PR_COMMITS_PAGE}"])
            if not isinstance(commits, list):
                raise ArtifactFail("api", "bad_shape")
            if len(commits) > 1:
                if len(commits) > N_MAX:
                    status_hint = "rebase_unchecked"
                elif self._is_rebase(git, merge_sha, commits):
                    return _unavailable("rebase_merged", number, base, merge_sha, ["none", "none"])
        return self._counted(number, git, base, merge_sha, cfg["targets"], status_hint)

    def pr_guarded(self, repo, number, merge_sha):
        """One PR's failure stays on that PR; a rate-limit or quota stop ends the run for every later PR (C-16, C-17)."""
        head = merge_sha if isinstance(merge_sha, str) else None
        if self.aborted is not None:
            return _unavailable("fetch_failed", number, None, head, ["none", "none"])
        known: dict = {}
        try:
            row = self.pr_result(repo, number, merge_sha, known)
        except (RateLimitStop, QuotaStop) as e:
            self.aborted = "rate_limited" if isinstance(e, RateLimitStop) else "quota_unknown"
            return _unavailable("fetch_failed", number, known.get("base"), head, ["none", "none"])
        except ArtifactFail:
            return _unavailable("fetch_failed", number, known.get("base"), head, ["none", "none"])
        except gitio.ToolError:
            return _unavailable("fetch_failed", number, known.get("base"), head, ["none", "none"], note="git_failed")
        row["scope"] = classify(known.get("files"), known.get("points", []), known.get("scope_complete", False))
        return row
