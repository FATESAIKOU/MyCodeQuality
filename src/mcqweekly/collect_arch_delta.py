"""mcq-weekly collect-arch-delta (#156 PR-2): per-ticket code-quality Δ from each merged PR's before and after points.

Input is the run that `mcq-weekly collect` published under the same --work (out.json → runs/<n>: run.json gives the
window, reports/ gives the tickets and each ticket's merged PRs, #211) and the task snapshots (snapshots/). For each
such merged PR it asks GitHub for the merge commit, its first parent and the PR's commit list (rebase detection, design
§2.1), takes the two qmetrics points from the code artifacts (design §2.2, v1: artifacts only), and combines them with
qmetrics.code_quality. Writes arch-delta.json next to the run.
No git call; the formula constants come from --formula, never from this module.

Design: docs/design-notes/156-task-score-arch.md §2, §5.2–§5.3, §9.4 (C-6, C-7, C-10, C-11, C-12).
Exit codes: 0 complete; 2 usage, input or privacy error; 3 incomplete (a PR lacks data, or the run was stopped by a rate limit).
"""

import json
import math
import re
import time
from pathlib import Path

from mcqreport.common import ToolError, parse_utc, read_json_bytes, read_json_file
from mcqreport.names import TICKET_RE, code_artifact_pattern, repo_slug
from mcqweekly.arch_scope import classify
from mcqweekly._artifacts import ArtifactFail, list_artifacts
from mcqweekly.collect_code import CodeCollector, read_regular_json
from mcqweekly.errors import TOOL_ERRORS
from mcqweekly.fsio import ensure_private_dir, render, replace_atomically
from mcqweekly.pacing import Pacer, QuotaStop, RateLimitStop, default_bytes_runner
from mcqweekly.run import EXIT_INCOMPLETE, EXIT_OK, load_valid_snapshot
from mcqweekly.safety import private_location
from mcqweekly.shared import DEFAULT_MIN_INTERVAL, DEFAULT_MIN_REMAINING, Counting, snapshot_name, ticket_key
from qmetrics.code_quality import (
    ARCH_VERSION, FORMULA_VERSION, LEGACY_VERSION, combine, effective_scales, merge_target_deltas, pr_delta,
)
from qmetrics.cohesion import round_half_up
from taskquality.fetch import default_runner, invoke_runner
from taskquality.formats import parse_pr_id

DELTA_KIND = "mcq-task-arch-delta"
DELTA_SCHEMA_VERSION = 1
FORMULA_KIND = "mcq-arch-delta-formula"
FORMULA_SCHEMA_VERSION = 1
N_MAX = 50  # PR commits above this are not checked for rebase (design §2.1 ④)
PR_COMMITS_PAGE = N_MAX + 1  # one call tells "N ≤ N_max" from "N > N_max" without paging
SHA_RE = re.compile(r"[0-9a-f]{40}")
TRANSIENT_CODES = frozenset({"gh_failed", "offline_missing"})
TRANSIENT_REASONS = frozenset({"fetch_failed", "no_artifact"})
CACHE_DIR_NAME = "arch-delta-cache"
OUT_NAME = "arch-delta.json"


def load_formula(path: str) -> dict:
    """Read the frozen constants (--formula). The file carries every constant; nothing is defaulted here."""
    data = read_json_file(path, "--formula")
    if (
        not isinstance(data, dict)
        or data.get("kind") != FORMULA_KIND
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != FORMULA_SCHEMA_VERSION
    ):
        raise ToolError("bad_formula", f"--formula must be a {FORMULA_KIND} schema_version {FORMULA_SCHEMA_VERSION} object")
    constants = {key: data.get(key) for key in ("weights", "scales", "scale_floors", "k")}
    try:
        effective_scales(constants)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise ToolError("bad_formula", f"--formula constants rejected: {e}") from None
    return constants


def _current_run(work_dir: Path) -> tuple[Path, dict, list[tuple[str, frozenset[str]]]]:
    """The run `collect` published last: its dir, its run.json, and each ticket with its report's merged PR ids."""
    out_path = work_dir / "out.json"
    if not out_path.is_file():
        raise ToolError("no_run", "--work has no published collect run; run `mcq-weekly collect` with this --work first")
    current = read_json_file(str(out_path), "out.json").get("current")
    if not isinstance(current, str) or not re.fullmatch(r"runs/[0-9]+", current):
        raise ToolError("no_run", "out.json does not point at a run")
    run_dir = work_dir / current
    run = read_json_file(str(run_dir / "run.json"), "run.json")
    window = run.get("window")
    if not isinstance(window, dict) or not isinstance(window.get("from"), str) or not isinstance(window.get("to"), str):
        raise ToolError("no_run", "run.json has no window")
    tickets = []
    for path in sorted((run_dir / "reports").glob("*.json")):
        report = read_json_file(str(path), "report")
        if not isinstance(report.get("ticket"), str):
            raise ToolError("no_run", "a report has no ticket")
        # the report is the one attribution source (#211): its merged PRs are the ticket's PRs
        rows = report.get("prs")
        if not isinstance(rows, list) or not all(
            isinstance(row, dict) and isinstance(row.get("pr"), str) and isinstance(row.get("state"), str) for row in rows
        ):
            raise ToolError("no_run", "a report has no valid prs list; run `mcq-weekly collect` again")
        merged = frozenset(row["pr"] for row in rows if row["state"] == "merged")
        tickets.append((report["ticket"], merged))
    return run_dir, window, tickets


def _commit_key(obj) -> tuple[str, str, str]:
    """(author name, author date, subject): what a rebase keeps and a squash rewrites (design §2.1)."""
    try:
        commit = obj["commit"]
        key = (commit["author"]["name"], commit["author"]["date"], commit["message"].split("\n", 1)[0])
    except (KeyError, TypeError, AttributeError):
        raise ArtifactFail("api", "bad_shape") from None
    if not all(isinstance(part, str) for part in key):
        raise ArtifactFail("api", "bad_shape")
    return key


def _parents(obj) -> list[str]:
    parents = obj.get("parents") if isinstance(obj, dict) else None
    if not isinstance(parents, list):
        raise ArtifactFail("api", "bad_shape")
    shas = []
    for parent in parents:
        sha = parent.get("sha") if isinstance(parent, dict) else None
        if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
            raise ArtifactFail("api", "bad_shape")
        shas.append(sha)
    return shas


def _row(status: str, pr: int, base, head, source: list[str], tool_version=None,
         legacy_delta=None, arch_delta=None, legacy_reason=None, arch_reason=None, note=None) -> dict:
    """One PR's result. The delta keys match what qmetrics.code_quality.combine reads; `note` explains a status (optional)."""
    return {
        "pr": pr, "base": base, "head": head, "source": source, "tool_version": tool_version, "status": status,
        "legacy_delta": legacy_delta, "arch_delta": arch_delta,
        "legacy_reason": legacy_reason, "arch_reason": arch_reason, "note": note,
    }


def _src_failure(point):
    failures = point.get("parse_failures")
    return (point.get("arch", False) is None and point.get("counts", False) is None
            and point.get("ratios", False) is None and isinstance(failures, list)
            and any(isinstance(item, dict) and item.get("scope") == "src" for item in failures))


def _failure_reason(e):
    return "fetch_failed" if e.stage == "api" or e.code in TRANSIENT_CODES else "no_artifact"


def _delta_row(number, base, head, source, delta, status_hint, note):
    status = delta["status"]
    if status_hint and (status == "ok" or (note and delta["legacy_delta"] is not None)):
        status = status_hint
    return _row(status, number, base, head, source, tool_version=delta["tool_version"],
                legacy_delta=delta["legacy_delta"], arch_delta=delta["arch_delta"],
                legacy_reason=delta["legacy_reason"], arch_reason=delta["arch_reason"], note=note)


def _unavailable(status: str, pr: int, base, head, source: list[str], note=None) -> dict:
    """A PR whose both Δ are missing for one reason. Structural and transient both go through combine unchanged."""
    return _row(status, pr, base, head, source, legacy_reason=status, arch_reason=status, note=note)


def _newest_by_target(repo: str, items: list, sha: str) -> dict[str, dict]:
    """Per target, the newest non-expired artifact whose name carries this commit's rev7 (same pattern as collect-code)."""
    pattern = code_artifact_pattern(repo)
    best: dict[str, tuple] = {}
    for item in items:
        match = pattern.fullmatch(item["name"]) if isinstance(item.get("name"), str) else None
        if match is None or item.get("expired") or match.group(3) != sha[:7]:
            continue
        key = (parse_utc(item["created_at"], "created_at"), item["id"])
        target = match.group(1)
        if target not in best or key > best[target][0]:
            best[target] = (key, item)
    return {target: item for target, (_key, item) in best.items()}


class _Engine:
    """Talks to GitHub (through the paced runner, or the saved cache when offline) and builds the per-PR rows."""

    def __init__(self, work_dir: Path, cache_dir: Path, counting: Counting | None, offline: bool):
        self.cache_dir = cache_dir
        self.counting = counting
        self.offline = offline
        self.collector = CodeCollector(work_dir, counting, offline=offline)
        self.listings: dict[str, tuple[list | None, str | None]] = {}
        self.aborted: str | None = None

    def _read_cache(self, key: str):
        path = self.cache_dir / f"{key}.json"
        if path.is_symlink() or not path.is_file():
            raise ArtifactFail("api", "offline_missing")
        try:
            return read_json_bytes(path.read_bytes(), path.name)
        except (OSError, ToolError):
            raise ArtifactFail("api", "bad_cache") from None

    def _api(self, key: str, argv: list[str]):
        """One GET, saved under the cache dir so `--offline` replays it with no gh call."""
        if self.offline:
            return self._read_cache(key)
        try:
            stdout, _stderr, code = invoke_runner(self.counting, argv)
        except (RateLimitStop, QuotaStop):
            raise
        except TOOL_ERRORS:
            raise ArtifactFail("api", "gh_failed") from None
        if code != 0:
            raise ArtifactFail("api", "gh_failed")
        try:
            obj = json.loads(stdout)
        except (ValueError, RecursionError):
            raise ArtifactFail("api", "bad_json") from None
        replace_atomically(self.cache_dir / f"{key}.json", render(obj))
        return obj

    def _listing(self, repo: str) -> tuple[list | None, str | None]:
        """The repo's artifact list, listed once per run (online) or read from the cache (offline)."""
        if repo not in self.listings:
            key = f"artifacts-{repo_slug(repo)}"
            if self.offline:
                saved = self._read_cache(key)
                if not isinstance(saved, dict) or not isinstance(saved.get("items"), list):
                    raise ArtifactFail("api", "bad_cache")
                self.listings[repo] = (saved["items"], saved.get("error"))
            else:
                items, err, _list_record = list_artifacts(self.counting, repo)
                replace_atomically(self.cache_dir / f"{key}.json", render({"items": items, "error": err}))
                self.listings[repo] = (items, err)
        return self.listings[repo]

    def _is_rebase(self, repo: str, slug: str, merge: dict, commits: list) -> bool:
        """Walk the first-parent chain N steps and compare with the PR's N commits (C-6, §2.1 direction: reversed)."""
        expected = [_commit_key(c) for c in reversed(commits)]
        chain = [merge]
        cur = merge
        for _ in range(len(commits) - 1):
            parents = _parents(cur)
            if not parents:
                return False
            cur = self._api(f"commit-{slug}-{parents[0]}", ["gh", "api", f"repos/{repo}/commits/{parents[0]}"])
            chain.append(cur)
        return [_commit_key(c) for c in chain] == expected

    def _point(self, repo: str, item: dict, sha: str) -> dict:
        """The verified qmetrics-repo.json for one commit: collect-code's cache and verify, then the rev check (C-6)."""
        rev, _files = self.collector.ensure_verified(repo, item)
        if rev != sha:
            raise ArtifactFail("verify", "rev_mismatch")
        return read_regular_json(self.collector.artifacts_dir / str(item["id"]) / "qmetrics-repo.json", "bad_qmetrics")

    def _target_points(self, repo, base, head, before, after, known):
        """Read every candidate point and collect artifact failures."""
        points, failures = {}, []
        for target in sorted(before):
            pair = []
            for items, sha in ((before, base), (after, head)):
                try:
                    point = self._point(repo, items[target], sha)
                    known.setdefault("points", []).append(point)
                    arch = point.get("arch")
                    modules = arch.get("modules") if isinstance(arch, dict) else None
                    if _src_failure(point):
                        pair.append(point)
                        continue
                    if isinstance(modules, bool) or not isinstance(modules, (int, float)):
                        raise ArtifactFail("verify", "bad_qmetrics")
                    pair.append(point)
                except ArtifactFail as e:
                    failures.append((_failure_reason(e), e))
            if len(pair) == 2:
                points[target] = pair
        return points, failures

    def _target_guard(self, points):
        """Return the global version or module guard failure, if any."""
        all_points = [point for pair in points.values() for point in pair]
        first = all_points[0]
        if any(point.get("tool_version") != first.get("tool_version")
               or point.get("schema_version") != first.get("schema_version") for point in all_points):
            return "not_comparable"
        if any(not math.isfinite(point["arch"]["modules"]) or point["arch"]["modules"] <= 0
               for point in all_points):
            return "no_modules"
        return None

    def _multi_target(self, repo, number, base, head, before, after, status_hint, known):
        source = ["artifact:" + ",".join(sorted(items)) if items else "none" for items in (before, after)]
        known["source"] = source
        if set(before) != set(after):
            return _unavailable("no_artifact", number, base, head, source)
        points, failures = self._target_points(repo, base, head, before, after, known)
        if failures:
            reason = "fetch_failed" if any(r == "fetch_failed" for r, _ in failures) else "no_artifact"
            note = "artifact_invalid" if reason == "no_artifact" and any(e.stage in ("download", "verify") for _, e in failures) else None
            return _unavailable(reason, number, base, head, source, note=note)
        known["points"] = [p for pair in points.values() for p in pair]
        known["scope_complete"] = len(points) == len(before)
        first = known["points"][0]
        if any(p.get("tool_version") != first.get("tool_version") or p.get("schema_version") != first.get("schema_version")
               for p in known["points"]):
            return _unavailable("not_comparable", number, base, head, source)
        if any(_src_failure(p) for p in known["points"]):
            return _unavailable("src_failures", number, base, head, source)
        guard = self._target_guard(points)
        if guard:
            return _unavailable(guard, number, base, head, source)
        results = [(target, pr_delta(*pair), sum(p["arch"]["modules"] / 2 for p in pair)) for target, pair in points.items()]
        delta = merge_target_deltas(results)
        note = "formula_mismatch" if delta["arch_reason"] == "not_comparable" else None
        return _delta_row(number, base, head, source, delta, status_hint, note)

    def pr_result(self, repo: str, number: int, merge_sha, known: dict) -> dict:
        """Δ of one merged PR: rebase check (C-6), then the two points and pr_delta (C-3).

        `known` receives the base sha as soon as it is read, so a later failure can still report it (L-1)."""
        if not isinstance(merge_sha, str) or not SHA_RE.fullmatch(merge_sha):
            return _unavailable("fetch_failed", number, None, None, ["none", "none"])
        slug = repo_slug(repo)
        commits = self._api(f"pr-commits-{slug}-{number}", ["gh", "api", f"repos/{repo}/pulls/{number}/commits?per_page={PR_COMMITS_PAGE}"])
        if not isinstance(commits, list):
            raise ArtifactFail("api", "bad_shape")
        merge = self._api(f"commit-{slug}-{merge_sha}", ["gh", "api", f"repos/{repo}/commits/{merge_sha}"])
        known["files"] = merge.get("files") if isinstance(merge, dict) else None
        parents = _parents(merge)
        if not parents:
            raise ArtifactFail("api", "bad_shape")
        base = parents[0]
        known["base"] = base

        status_hint = None
        if len(parents) == 1 and len(commits) > 1:
            if len(commits) > N_MAX:
                status_hint = "rebase_unchecked"
            elif self._is_rebase(repo, slug, merge, commits):
                return _unavailable("rebase_merged", number, base, merge_sha, ["none", "none"])

        items, err = self._listing(repo)
        if err is not None or items is None:
            return _unavailable("fetch_failed", number, base, merge_sha, ["none", "none"])
        before = _newest_by_target(repo, items, base)
        after = _newest_by_target(repo, items, merge_sha)
        if len(set(before) | set(after)) > 1:
            return self._multi_target(repo, number, base, merge_sha, before, after, status_hint, known)
        shared = sorted(set(before) & set(after))
        if not shared:
            source = ["artifact" if before else "none", "artifact" if after else "none"]
            return _unavailable("no_artifact", number, base, merge_sha, source)
        target = shared[0]
        before_point = self._point(repo, before[target], base)
        known["points"] = [before_point]
        after_point = self._point(repo, after[target], merge_sha)
        known["points"] = [before_point, after_point]
        known["scope_complete"] = set(before) == set(after)
        delta = pr_delta(before_point, after_point)
        note = "formula_mismatch" if delta["arch_reason"] == "not_comparable" and delta["tool_version"] is not None else None
        return _delta_row(number, base, merge_sha, [f"artifact:{target}", f"artifact:{target}"], delta, status_hint, note)

    def pr_guarded(self, repo: str, number: int, merge_sha) -> dict:
        """One PR's failure stays on that PR (C-10 isolation); a rate-limit or quota stop ends the run for every later PR."""
        head = merge_sha if isinstance(merge_sha, str) else None
        if self.aborted is not None:
            return _unavailable("fetch_failed", number, None, head, ["none", "none"])
        known: dict = {}
        try:
            row = self.pr_result(repo, number, merge_sha, known)
            row["scope"] = classify(known.get("files"), known.get("points", []), known.get("scope_complete", False))
            return row
        except (RateLimitStop, QuotaStop) as e:
            self.aborted = "rate_limited" if isinstance(e, RateLimitStop) else "quota_unknown"
            return _unavailable("fetch_failed", number, known.get("base"), head, known.get("source", ["none", "none"]))
        except ArtifactFail as e:
            if _failure_reason(e) == "fetch_failed":
                return _unavailable("fetch_failed", number, known.get("base"), head, known.get("source", ["none", "none"]))
            # the artifact exists but is broken (bad zip, wrong rev): still no_artifact; the note tells the two apart
            note = "artifact_invalid" if e.stage in ("download", "verify") else None
            return _unavailable("no_artifact", number, known.get("base"), head, known.get("source", ["none", "none"]), note=note)


def _fmt(value, places: int):
    """JSON number at fixed places; -0.0 is written as 0.0 (design §5.3)."""
    if value is None:
        return None
    rounded = round_half_up(value, places)
    return 0.0 if rounded == 0 else rounded


def _ticket_out(ticket: str, rows: list[dict], constants: dict) -> dict:
    result = combine(rows, constants)
    cq = result["code_quality"]
    out = {
        "ticket": ticket,
        "status": result["status"],
        "code_quality": None if cq is None else {
            "delta": _fmt(cq["delta"], 2),
            "legacy_delta": _fmt(cq["legacy_delta"], 4),
            "arch_delta": _fmt(cq["arch_delta"], 4),
            "arch_status": cq["arch_status"],
        },
        "prs": [_pr_out(row) for row in rows],
    }
    if result["status"] == "partial":
        partial = result["partial_sum"]
        out["partial_sum"] = {"legacy_delta": _fmt(partial["legacy_delta"], 4), "arch_delta": _fmt(partial["arch_delta"], 4)}
    if result.get("flags"):
        out["flags"] = result["flags"]
    return out


def _pr_out(row: dict) -> dict:
    out = {
        "pr": row["pr"], "base": row["base"], "head": row["head"], "source": row["source"],
        "tool_version": row["tool_version"], "legacy_delta": _fmt(row["legacy_delta"], 4),
        "arch_delta": _fmt(row["arch_delta"], 4), "status": row["status"],
    }
    if row["note"] is not None:
        out["note"] = row["note"]
    if "id" in row:
        out["id"] = row["id"]
    return out


def _num(value) -> int | float:
    """A formula constant as JSON: 1 stays 1 (not 1.0), 0.5 stays 0.5 (design §5.3)."""
    number = float(value)
    return int(number) if number.is_integer() else number


def build_arch_delta(engine: _Engine, work_dir: Path, tickets: list[tuple[str, frozenset[str]]], window: dict,
                     constants: dict) -> dict:
    snapshots = work_dir / "snapshots"
    out_tickets = []
    for ticket, report_ids in sorted(tickets, key=lambda t: ticket_key(t[0])):
        snap = load_valid_snapshot(snapshots / f"{snapshot_name(ticket)}.json", ticket)
        if snap is None:
            raise ToolError("no_snapshot", f"no valid snapshot for a ticket in the run; run `mcq-weekly collect` again: {ticket}")
        merged_ids = {p["id"] for p in snap["prs"] if p.get("merged_at")}
        missing = sorted(report_ids - merged_ids)
        if missing:
            # the report and the snapshot disagree: skipping the PR would under-count silently (#211)
            raise ToolError("no_snapshot",
                            f"report lists PR {missing[0]} as merged but the snapshot does not; "
                            f"run `mcq-weekly collect` again: {ticket}")
        rows = []
        for pr in sorted((p for p in snap["prs"] if p["id"] in report_ids),
                         key=lambda p: parse_pr_id(p["id"], "snapshot_bad_shape")[1]):
            owner_repo, number = parse_pr_id(pr["id"], "snapshot_bad_shape")
            row = engine.pr_guarded(owner_repo, number, pr.get("merge_commit_sha"))
            if TICKET_RE.fullmatch(pr["id"]):
                row["id"] = pr["id"]
            rows.append(row)
        out_tickets.append(_ticket_out(ticket, rows, constants))

    unavailable: dict[str, int] = {}
    unchecked = 0
    versions: set[str] = set()
    for ticket in out_tickets:
        cq = ticket["code_quality"]
        if cq is not None and cq["arch_status"] != "ok":
            unavailable[cq["arch_status"]] = unavailable.get(cq["arch_status"], 0) + 1
        for pr in ticket["prs"]:
            unchecked += pr["status"] == "rebase_unchecked"
            if pr["tool_version"] is not None:
                versions.add(pr["tool_version"])
    scales = effective_scales(constants)
    return {
        "kind": DELTA_KIND,
        "schema_version": DELTA_SCHEMA_VERSION,
        "window": {"from": window["from"], "to": window["to"]},
        "formula": {
            "code_quality": FORMULA_VERSION,
            "legacy": LEGACY_VERSION,
            "arch": ARCH_VERSION,
            "weights": {dim: _num(constants["weights"][dim]) for dim in ("legacy", "arch")},
            "scales": {dim: _num(scales[dim]) for dim in ("legacy", "arch")},
            "scale_floors": {dim: _num(constants["scale_floors"][dim]) for dim in ("legacy", "arch")},
            "k": _num(constants["k"]),
        },
        "qmetrics": {"tool_versions": sorted(versions)},
        "summary": {"arch_unavailable_by_reason": dict(sorted(unavailable.items())), "rebase_unchecked_prs": unchecked},
        "tickets": out_tickets,
    }


def _incomplete(out: dict, aborted: str | None) -> bool:
    if aborted is not None:
        return True
    return any(pr["status"] in TRANSIENT_REASONS for ticket in out["tickets"] for pr in ticket["prs"])


def run_collect_arch_delta(
    work: str,
    formula_path: str,
    *,
    offline: bool = False,
    min_interval: float = DEFAULT_MIN_INTERVAL,
    min_remaining: int = DEFAULT_MIN_REMAINING,
    runner=None,
    bytes_runner=None,
    sleeper=None,
    time_func=None,
) -> int:
    """Run `mcq-weekly collect-arch-delta`. Returns 0 (complete) or 3 (incomplete); raises ToolError for exit 2."""
    constants = load_formula(formula_path)
    work_dir = private_location(work, "--work")
    run_dir, window, tickets = _current_run(work_dir)
    cache_dir = ensure_private_dir(work_dir / CACHE_DIR_NAME)
    ensure_private_dir(work_dir / "artifacts")

    counting = None
    if not offline:
        t_fn = time_func if time_func is not None else time.time
        s_fn = sleeper if sleeper is not None else time.sleep
        text_r = runner if runner is not None else default_runner
        bin_r = bytes_runner if bytes_runner is not None else getattr(runner, "run_bytes", default_bytes_runner)
        pacer = Pacer(text_r, bin_r, min_interval=min_interval, min_remaining=min_remaining,
                      stop_on_rate_limit=True, time_func=t_fn, sleeper=s_fn)
        pacer.ensure_quota()
        counting = Counting(pacer)

    engine = _Engine(work_dir, cache_dir, counting, offline)
    out = build_arch_delta(engine, work_dir, tickets, window, constants)
    replace_atomically(run_dir / OUT_NAME, render(out))
    return EXIT_INCOMPLETE if _incomplete(out, engine.aborted) else EXIT_OK
