"""mcq-weekly collect-callers (design #139 §5–§6): read the MCQ caller workflows of each project repo, write a snapshot,
run the drift engine (mcqreport.drift) and publish runs/<NNN>.

Read-only: every gh call is a GET (design §5.1, C-21). The snapshot and the report carry workflow text and private repo
names, so they live only under --work, which must sit outside every git worktree (checked before any gh call, C-22).
Exit codes follow §4.5: 0 clean, 2 usage or input error, 3 incomplete read, 4 drift at --fail-on.
"""

import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from mcqreport.common import ToolError, render_json
from mcqreport.drift import (
    FULL_SHA_RE, INVALID, MAX_INT, MAX_REPO_FILES, SNAPSHOT_KIND, SNAPSHOT_SCHEMA_VERSION, build_drift, build_template,
    check_file, check_ref, exit_code, extract_jobs, read_policy, render_md, repo_names,
)
from mcqreport.wfparse import MAX_BYTES, ParseError, parse_workflow
from mcqweekly.fsio import ensure_private_dir, fsync_dir, render, replace_atomically, write_new_bytes
from mcqweekly.pacing import Pacer, QuotaStop, RateLimitStop, default_bytes_runner
from mcqweekly.repos import load_repos
from mcqweekly.safety import private_location
from mcqweekly.shared import DEFAULT_MIN_INTERVAL, DEFAULT_MIN_REMAINING, Counting
from taskquality.fetch import default_runner, invoke_runner

EXIT_OK = 0
EXIT_INCOMPLETE = 3
MAX_COMPARE = 30  # distinct pins compared per run (design §3.1); the rest are recorded as unavailable
MIN_MAX_BYTES = 1024
WORKFLOWS = ".github/workflows"
RAW_ACCEPT = "Accept: application/vnd.github.raw+json"
BLOB_SHA_RE = re.compile(r"[0-9a-f]{40}")
HEX_ONLY_RE = re.compile(r"[0-9a-f]+")
TEMPLATE_NAMES = {"caller": "quality-report.yml", "code": "code-quality-report.yml", "task": "task-quality-report.yml"}
UNAVAILABLE = {"status": "unavailable", "behind_by": None}


class _RepoFail(Exception):
    """One repo's read failed with a design §5.5 reason. The other repos go on."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _http_status(stderr) -> int | None:
    match = re.search(r"HTTP (\d{3})", stderr or "")
    return int(match.group(1)) if match else None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dir_name(repo: str) -> str:
    owner, name = repo.split("/", 1)
    return f"{owner}__{name}".lower()


def _is_count(value) -> bool:
    return type(value) is int and 0 <= value <= MAX_INT


def _repeats_a_name(items: list) -> bool:
    """A listing that names the same entry twice cannot be trusted; the repo is read_failed, the run goes on (R-1)."""
    names = [item.get("name") for item in items if isinstance(item, dict) and isinstance(item.get("name"), str)]
    return len(set(names)) != len(names)


def _abort_reason(error) -> str:
    return "rate_limited" if isinstance(error, RateLimitStop) else "quota_unknown"


def _failed_row(repo: str, reason: str) -> dict:
    return {"repo": repo, "status": "read_failed", "error": reason, "files": []}


# ---- argument and policy checks (before any gh call, C-24) ------------------------------------------


def _check_limits(max_files: int, max_bytes: int, fail_on: str) -> None:
    if type(max_files) is not int or not 1 <= max_files <= MAX_REPO_FILES:
        raise ToolError("bad_arguments", f"--max-files-per-repo must be 1..{MAX_REPO_FILES}")
    if type(max_bytes) is not int or not MIN_MAX_BYTES <= max_bytes <= MAX_BYTES:
        raise ToolError("bad_arguments", f"--max-bytes must be {MIN_MAX_BYTES}..{MAX_BYTES}")
    if fail_on not in ("warn", "error"):
        raise ToolError("bad_arguments", "--fail-on must be warn or error")


def _check_latest_arg(latest_ref: str) -> None:
    """A 40-character lowercase SHA, or a tag name. A bare hex token of any other length is refused: it could be a
    short SHA, which the design does not accept (design #139 §4.3, §5)."""
    if FULL_SHA_RE.fullmatch(latest_ref):
        return
    refused = (
        check_ref(latest_ref) == INVALID or HEX_ONLY_RE.fullmatch(latest_ref) or latest_ref.startswith("-")
        or ".." in latest_ref
    )
    if refused:
        raise ToolError("bad_latest_ref", "--latest-ref must be a tag name or a 40-character lowercase SHA")


def _check_policy_repos(policy: dict, repos: list[str]) -> None:
    known = {repo.lower() for repo in repos}
    for name in repo_names(policy):
        if name.lower() not in known:
            raise ToolError("bad_policy", "policy repos has a key that is not in --repos")


def _make_counting(runner, bytes_runner, min_interval, min_remaining, time_func, sleeper):
    """Pacer is the single exit for gh calls (C-23); Counting wraps it for run.json."""
    pacer = Pacer(
        runner if runner is not None else default_runner,
        bytes_runner if bytes_runner is not None else getattr(runner, "run_bytes", default_bytes_runner),
        min_interval=min_interval,
        min_remaining=min_remaining,
        stop_on_rate_limit=True,
        time_func=time_func if time_func is not None else time.time,
        sleeper=sleeper if sleeper is not None else time.sleep,
    )
    return pacer, Counting(pacer)


# ---- template and latest ref (C-24: at most 4 calls before the run directory exists) ----------------


def _resolve_latest(counting, mcq_repo: str, latest_ref: str) -> tuple[str, str | None]:
    if FULL_SHA_RE.fullmatch(latest_ref):
        return latest_ref, None
    stdout, _stderr, code = invoke_runner(counting, ["gh", "api", f"repos/{mcq_repo}/commits/{latest_ref}", "--jq", ".sha"])
    sha = stdout.strip()
    if code != 0 or not FULL_SHA_RE.fullmatch(sha):
        raise ToolError("bad_latest_ref", "--latest-ref does not resolve to a commit in the MCQ repo")
    return sha, latest_ref


def _fetch_raw(counting, api_path: str) -> bytes | None:
    data, _stderr, code = counting.run_bytes(["gh", "api", "-H", RAW_ACCEPT, api_path])
    return data if code == 0 else None


def _fetch_template(counting, mcq_repo: str, latest_sha: str) -> dict[str, bytes]:
    template = {}
    for key, name in TEMPLATE_NAMES.items():
        data = _fetch_raw(counting, f"repos/{mcq_repo}/contents/{WORKFLOWS}/{name}?ref={latest_sha}")
        if data is None:
            raise ToolError("bad_template", f"cannot read the template workflow {name}")
        template[key] = data
    build_template(template["caller"], {"code": template["code"], "task": template["task"]}, mcq_repo)
    return template


# ---- per-repo reads (§5.1, C-31, C-32) -----------------------------------------------------------------


class _Reader:
    """Reads one project repo at a time into the snapshot directory. Tracks dropped listing names for run.json."""

    def __init__(self, counting, mcq_repo: str, snap_dir: Path, max_files: int, max_bytes: int):
        self.counting = counting
        self.mcq_repo = mcq_repo
        self.snap_dir = snap_dir
        self.max_files = max_files
        self.max_bytes = max_bytes
        self.dropped_names = 0

    def read_repo_row(self, repo: str) -> dict:
        try:
            entries = self._list(repo)
            if len(entries) > self.max_files:
                raise _RepoFail("too_many_files")
            files = [self._fetch(repo, entry) for entry in entries]
        except _RepoFail:
            shutil.rmtree(self.snap_dir / "files" / _dir_name(repo), ignore_errors=True)
            raise
        return {"repo": repo, "status": "ok", "error": None, "files": sorted(files, key=lambda f: f["name"])}

    def _list(self, repo: str) -> list[dict]:
        stdout, stderr, code = invoke_runner(self.counting, ["gh", "api", f"repos/{repo}/contents/{WORKFLOWS}"])
        if code != 0:
            return self._list_error(repo, _http_status(stderr))
        return self._entries(stdout)

    def _list_error(self, repo: str, status: int | None) -> list[dict]:
        """A 404 is ambiguous (missing or no access, §5.1): confirm the repo before calling it 'no workflows'."""
        if status == 404:
            _out, _err, code = invoke_runner(self.counting, ["gh", "api", f"repos/{repo}", "--jq", ".full_name"])
            if code == 0:
                return []
            raise _RepoFail("not_found_or_no_access")
        if status in (401, 403):
            raise _RepoFail("not_found_or_no_access")
        raise _RepoFail("list_failed")

    def _entries(self, stdout: str) -> list[dict]:
        try:
            items = json.loads(stdout)
        except (ValueError, RecursionError):
            raise _RepoFail("bad_listing") from None
        if not isinstance(items, list) or _repeats_a_name(items):
            raise _RepoFail("bad_listing")
        entries = [self._entry(item) for item in items]
        return [entry for entry in entries if entry is not None]

    def _entry(self, item) -> dict | None:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not isinstance(item.get("type"), str):
            raise _RepoFail("bad_listing")
        if item["type"] != "file":
            return None
        if check_file(item["name"]) == INVALID:
            self.dropped_names += 1
            return None
        size, sha = item.get("size"), item.get("sha")
        # Over MAX_INT is refused here too: the engine would reject the whole snapshot (bad_snapshot) and take every repo down.
        if not _is_count(size) or not isinstance(sha, str) or not BLOB_SHA_RE.fullmatch(sha):
            raise _RepoFail("bad_listing")
        return {"name": item["name"], "size": size}

    def _fetch(self, repo: str, entry: dict) -> dict:
        base = {"name": entry["name"], "status": "ok", "size": entry["size"], "path": None, "sha256": None}
        if entry["size"] > self.max_bytes:
            return {**base, "status": "too_large"}
        data = _fetch_raw(self.counting, f"repos/{repo}/contents/{WORKFLOWS}/{entry['name']}")
        if data is None:
            raise _RepoFail("fetch_failed")
        if len(data) > self.max_bytes:
            return {**base, "status": "too_large", "size": len(data)}
        rel = f"files/{_dir_name(repo)}/{entry['name']}"
        self._store(rel, data)
        return {**base, "size": len(data), "path": rel, "sha256": _sha256(data)}

    def _store(self, rel: str, data: bytes) -> None:
        target = self.snap_dir / rel
        if not os.path.realpath(target).startswith(os.path.realpath(self.snap_dir) + os.sep):
            raise _RepoFail("bad_listing")
        try:
            ensure_private_dir(self.snap_dir / "files")
            ensure_private_dir(target.parent)
            write_new_bytes(target, data)
        except ToolError as e:  # these messages name the repo dir or the workflow file, which are private (R-4)
            raise ToolError(e.code, "cannot store a snapshot file") from None


def _read_all(reader: _Reader, pacer: Pacer, repos: list[str]) -> tuple[list[dict], str | None]:
    """Rows in repo order. A rate limit or quota stop keeps what is done and marks the rest (C-23)."""
    rows, abort = [], None
    for idx, repo in enumerate(repos):
        try:
            pacer.ensure_quota()
            rows.append(reader.read_repo_row(repo))
        except _RepoFail as e:
            rows.append(_failed_row(repo, e.reason))
        except (RateLimitStop, QuotaStop) as e:
            abort = _abort_reason(e)
            rows.extend(_failed_row(rest, abort) for rest in repos[idx:])
            break
    return rows, abort


# ---- pins and compare (§3.1, C-21) ----------------------------------------------------------------------


def _file_pins(path: Path, mcq_repo: str) -> set[str]:
    data = path.read_bytes()
    if mcq_repo.lower().encode() not in data.lower():
        return set()
    try:
        doc = parse_workflow(data)
    except ParseError:
        return set()
    jobs, _errors = extract_jobs(doc, mcq_repo)
    refs = {job["uses_ref"] for job in jobs} | {job["qmetrics_ref"] for job in jobs}
    return {ref for ref in refs if isinstance(ref, str) and FULL_SHA_RE.fullmatch(ref)}


def _pins_of(snap_dir: Path, rows: list[dict], mcq_repo: str) -> set[str]:
    pins: set[str] = set()
    for row in rows:
        for item in row["files"]:
            if item["status"] == "ok":
                pins |= _file_pins(snap_dir / item["path"], mcq_repo)
    return pins


def _compare_row(stdout: str) -> dict:
    try:
        obj = json.loads(stdout)
    except (ValueError, RecursionError):
        return dict(UNAVAILABLE)
    if not isinstance(obj, dict):
        return dict(UNAVAILABLE)
    status = obj.get("status")
    if status == "identical":
        return {"status": "ok", "behind_by": 0}
    if status == "ahead" and _is_count(obj.get("ahead_by")):
        return {"status": "ok", "behind_by": obj["ahead_by"]}
    if status == "behind":
        return {"status": "ahead_of_latest", "behind_by": 0}
    if status == "diverged":
        return {"status": "not_ancestor", "behind_by": None}
    return dict(UNAVAILABLE)


def _compare(counting, mcq_repo: str, pin: str, latest_sha: str) -> dict:
    stdout, stderr, code = invoke_runner(
        counting, ["gh", "api", f"repos/{mcq_repo}/compare/{pin}...{latest_sha}", "--jq", "{status,ahead_by,behind_by}"]
    )
    if code != 0:
        status = "unknown_pin" if _http_status(stderr) in (404, 422) else "unavailable"
        return {"status": status, "behind_by": None}
    return _compare_row(stdout)


def _compare_all(counting, mcq_repo: str, latest_sha: str, pins: set[str], abort: str | None):
    behind, unavailable = {}, 0
    for idx, pin in enumerate(sorted(pins)):
        if abort is not None or idx >= MAX_COMPARE:
            behind[pin], unavailable = dict(UNAVAILABLE), unavailable + 1
            continue
        try:
            behind[pin] = _compare(counting, mcq_repo, pin, latest_sha)
        except (RateLimitStop, QuotaStop) as e:
            abort = _abort_reason(e)
            behind[pin], unavailable = dict(UNAVAILABLE), unavailable + 1
    return behind, abort, unavailable


# ---- snapshot, drift, publish (§4.3, §5.3, §6) ------------------------------------------------------------


def _write_snapshot(snap: Path, mcq_repo: str, latest: tuple, behind: dict, template: dict, rows: list[dict]) -> None:
    ensure_private_dir(snap / "template")
    entries = {}
    for key, name in TEMPLATE_NAMES.items():
        rel = f"template/{name}"
        write_new_bytes(snap / rel, template[key])
        entries[key] = {"path": rel, "sha256": _sha256(template[key])}
    obj = {
        "kind": SNAPSHOT_KIND, "schema_version": SNAPSHOT_SCHEMA_VERSION, "mcq_repo": mcq_repo,
        "latest": {"ref": latest[0], "name": latest[1]}, "behind": behind,
        "template": {"caller": entries["caller"], "reusables": {"code": entries["code"], "task": entries["task"]}},
        "repos": rows,
    }
    replace_atomically(snap / "snapshot.json", render(obj))


def _exit_code(rows: list[dict], report: dict | None, abort: str | None) -> int:
    if report is None:
        incomplete = abort is not None or any(row["status"] != "ok" for row in rows)
        return EXIT_INCOMPLETE if incomplete else EXIT_OK
    code = exit_code(report)
    if code == EXIT_OK and abort is not None:
        return EXIT_INCOMPLETE
    return code


def _new_partial(runs: Path) -> tuple[str, Path]:
    """Next run number (counting staged `.partial` directories too) and its staging directory, 0700."""
    numbers = []
    for entry in runs.iterdir():
        match = re.fullmatch(r"([0-9]+)(\.partial)?", entry.name)
        if match:
            numbers.append(int(match.group(1)))
    name = f"{max(numbers, default=0) + 1:03d}"
    partial = runs / f"{name}.partial"
    try:
        partial.mkdir(mode=0o700)
        os.chmod(partial, 0o700)
    except OSError as e:
        raise ToolError("write_failed", f"cannot create run directory: {e.strerror}") from None
    return name, partial


def _publish(work_dir: Path, runs: Path, name: str, partial: Path, collect_only: bool) -> None:
    try:
        os.replace(partial, runs / name)
        fsync_dir(runs)
    except OSError as e:
        raise ToolError("write_failed", f"cannot publish run {name}: {e.strerror}") from None
    if not collect_only:
        replace_atomically(work_dir / "out.json", render({"current": f"runs/{name}"}))


def _write_run_outputs(partial: Path, report: dict | None) -> None:
    if report is not None:
        replace_atomically(partial / "drift.json", render_json(report))
        replace_atomically(partial / "drift.md", render_md(report))


@dataclass
class _Plan:
    """Everything one run needs once the pre-checks and the template have passed."""

    work_dir: Path
    runs: Path
    name: str
    partial: Path
    mcq_repo: str
    latest: tuple[str, str | None]
    template: dict[str, bytes]
    policy: dict
    policy_sha: str
    repos: list[str]
    pacer: Pacer
    counting: Counting
    collect_only: bool
    fail_on: str
    max_files: int
    max_bytes: int


def _run_meta(plan: _Plan, reader: _Reader, rows: list[dict], pins: set[str], unavailable: int, abort, code: int) -> dict:
    counting = plan.counting
    return {
        "kind": "mcq-caller-run", "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "mcq_repo": plan.mcq_repo, "latest": {"ref": plan.latest[0], "name": plan.latest[1]},
        "collect_only": plan.collect_only, "fail_on": plan.fail_on,
        "gh_calls": counting.gh_calls, "gh_api_calls": counting.gh_api_calls,
        "repos": [{"repo": row["repo"], "status": row["status"], "error": row["error"]} for row in rows],
        "pins": len(pins), "unavailable_pins": unavailable,
        "dropped_names": reader.dropped_names, "abort_reason": abort, "exit_code": code,
    }


def _collect_and_check(plan: _Plan) -> int:
    snap = plan.partial / "snapshot"
    ensure_private_dir(snap)
    reader = _Reader(plan.counting, plan.mcq_repo, snap, plan.max_files, plan.max_bytes)
    rows, abort = _read_all(reader, plan.pacer, plan.repos)
    pins = _pins_of(snap, rows, plan.mcq_repo)
    behind, abort, unavailable = _compare_all(plan.counting, plan.mcq_repo, plan.latest[0], pins, abort)
    _write_snapshot(snap, plan.mcq_repo, plan.latest, behind, plan.template, rows)
    report = None if plan.collect_only else build_drift(
        str(snap), plan.policy, policy_sha256=plan.policy_sha, fail_on=plan.fail_on
    )
    code = _exit_code(rows, report, abort)
    _write_run_outputs(plan.partial, report)
    replace_atomically(plan.partial / "run.json", render(_run_meta(plan, reader, rows, pins, unavailable, abort, code)))
    _publish(plan.work_dir, plan.runs, plan.name, plan.partial, plan.collect_only)
    return code


def run_collect_callers(
    repos_path: str,
    policy_path: str,
    latest_ref: str,
    work: str,
    *,
    collect_only: bool = False,
    fail_on: str = "warn",
    max_files_per_repo: int = 20,
    max_bytes: int = MAX_BYTES,
    min_interval: float = DEFAULT_MIN_INTERVAL,
    min_remaining: int = DEFAULT_MIN_REMAINING,
    runner=None,
    bytes_runner=None,
    sleeper=None,
    time_func=None,
) -> int:
    """Run `mcq-weekly collect-callers` end-to-end. Returns 0, 2 (tool error, nothing published), 3 or 4 (see §4.5)."""
    _check_limits(max_files_per_repo, max_bytes, fail_on)
    repos = load_repos(repos_path)
    work_dir = private_location(work, "--work")
    policy, policy_sha = read_policy(policy_path)
    _check_policy_repos(policy, repos)
    _check_latest_arg(latest_ref)
    ensure_private_dir(work_dir)
    runs = ensure_private_dir(work_dir / "runs")
    pacer, counting = _make_counting(runner, bytes_runner, min_interval, min_remaining, time_func, sleeper)
    mcq_repo = policy["mcq_repo"]
    try:
        latest = _resolve_latest(counting, mcq_repo, latest_ref)
        template = _fetch_template(counting, mcq_repo, latest[0])
    except (RateLimitStop, QuotaStop):
        return EXIT_INCOMPLETE  # no snapshot to publish; out.json is left alone
    name, partial = _new_partial(runs)
    plan = _Plan(
        work_dir=work_dir, runs=runs, name=name, partial=partial, mcq_repo=mcq_repo, latest=latest, template=template,
        policy=policy, policy_sha=policy_sha, repos=repos, pacer=pacer, counting=counting, collect_only=collect_only,
        fail_on=fail_on, max_files=max_files_per_repo, max_bytes=max_bytes,
    )
    try:
        return _collect_and_check(plan)
    except Exception:
        shutil.rmtree(partial, ignore_errors=True)
        raise
