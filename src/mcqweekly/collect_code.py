"""mcq-weekly collect-code (#120): cross-repo code artifact collection, verification, and arch-weekly reporting."""

import datetime
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from mcqreport.arch_weekly import (
    build_arch_weekly,
    load_manifest,
    load_prev_report,
    load_task_table,
    parse_iso_week,
    render_md,
)
from mcqreport.common import ToolError, parse_utc, read_json_bytes
from mcqreport.names import REV_RE, check_target, code_artifact_pattern, repo_slug
from mcqweekly._artifacts import (
    SAFE_FILE_RE,
    ArtifactFail,
    _install_manifest,
    tighten,
    extract_zip,
    list_artifacts,
)
from mcqweekly.collect import manifest_key, utc
from mcqweekly.errors import TOOL_ERRORS
from mcqweekly.fsio import ensure_private_dir, fsync_dir, render, replace_atomically
from mcqweekly.pacing import Pacer, QuotaStop, RateLimitStop, default_bytes_runner
from mcqweekly.repos import load_repos
from mcqweekly.run import EXIT_INCOMPLETE, EXIT_OK
from mcqweekly.safety import private_location
from mcqweekly.shared import DEFAULT_MIN_INTERVAL, DEFAULT_MIN_REMAINING, Counting, next_run_dir
from taskquality.fetch import default_runner, invoke_runner

MANIFEST_KIND = "mcq-code-manifest"
ARTIFACTS_KIND = "mcq-code-artifacts"
DEFAULT_MAX_CANDIDATES_PER_WEEK = 5
MAX_CANDIDATES_PER_WEEK_CAP = 50
DEFAULT_MAX_TARGETS_PER_REPO = 8
MAX_TARGETS_PER_REPO_CAP = 50


def _validate_max_candidates_per_week(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= MAX_CANDIDATES_PER_WEEK_CAP):
        raise ToolError(
            "bad_arguments",
            f"--max-candidates-per-week must be an integer between 1 and {MAX_CANDIDATES_PER_WEEK_CAP}",
        )
    return value


def _validate_max_targets_per_repo(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= MAX_TARGETS_PER_REPO_CAP):
        raise ToolError(
            "bad_arguments",
            f"--max-targets-per-repo must be an integer between 1 and {MAX_TARGETS_PER_REPO_CAP}",
        )
    return value


def _parse_code_day(yyyymmdd: str, lo_date: datetime.date, hi_date: datetime.date) -> str | None:
    try:
        day = datetime.date(int(yyyymmdd[:4]), int(yyyymmdd[4:6]), int(yyyymmdd[6:8]))
    except ValueError:
        return None
    if not (lo_date <= day < hi_date):
        return None
    return yyyymmdd


def _keep_newest_per_week(non_expired: list[dict], max_candidates_per_week: int) -> tuple[list[dict], int]:
    """Group non-expired candidates by (target, ISO week) and keep at most `max_candidates_per_week` newest per group."""
    by_week: dict[tuple[str, int, int], list[dict]] = {}
    for row in non_expired:
        d = row["day"]
        iso = datetime.date(int(d[:4]), int(d[4:6]), int(d[6:8])).isocalendar()
        by_week.setdefault((row["target"], iso.year, iso.week), []).append(row)

    chosen: list[dict] = []
    skipped = 0
    for group in by_week.values():
        group.sort(key=lambda r: (-parse_utc(r["created_at"], "created_at").timestamp(), r["name"], r["id"]))
        chosen.extend(group[:max_candidates_per_week])
        if len(group) > max_candidates_per_week:
            skipped += len(group) - max_candidates_per_week

    chosen.sort(key=lambda r: (r["name"], r["id"]))
    return chosen, skipped


def choose_code_artifacts_detailed(
    repo: str,
    items: list[dict],
    lo: datetime.datetime,
    hi: datetime.datetime,
    max_candidates_per_week: int = DEFAULT_MAX_CANDIDATES_PER_WEEK,
    max_targets_per_repo: int = DEFAULT_MAX_TARGETS_PER_REPO,
) -> tuple[list[dict], bool, int, list[str]]:
    """Filter by name & date window, deduplicate by artifact_name (newest created_at),
    drop expired, keep at most `max_targets_per_repo` targets (by name order), and keep at most
    `max_candidates_per_week` newest per (target, ISO week).

    Returns (chosen_list, all_expired_flag, skipped_count, skipped_targets).
    """
    _validate_max_candidates_per_week(max_candidates_per_week)
    _validate_max_targets_per_repo(max_targets_per_repo)
    pat = code_artifact_pattern(repo)
    lo_date, hi_date = lo.date(), hi.date()
    by_name: dict[str, dict] = {}
    for item in items:
        m = pat.fullmatch(item["name"])
        if not m:
            continue
        target, yyyymmdd, _rev7 = m.groups()
        try:
            check_target(target)
        except ToolError:
            continue
        if _parse_code_day(yyyymmdd, lo_date, hi_date) is None:
            continue
        prev = by_name.get(item["name"])
        if prev is None or (parse_utc(item["created_at"], "created_at"), item["id"]) > (
            parse_utc(prev["created_at"], "created_at"),
            prev["id"],
        ):
            by_name[item["name"]] = {**item, "day": yyyymmdd, "target": target}

    if not by_name:
        return [], False, 0, []
    non_expired = [row for row in by_name.values() if not row["expired"]]
    if not non_expired:
        return [], True, 0, []

    targets = sorted({row["target"] for row in non_expired})
    kept_targets = set(targets[:max_targets_per_repo])
    skipped_targets = targets[max_targets_per_repo:]
    non_expired = [row for row in non_expired if row["target"] in kept_targets]

    chosen, skipped = _keep_newest_per_week(non_expired, max_candidates_per_week)
    # `target` 只供分組用；manifest 列形狀與 #174 之前相同（設計 §0 項 4、C-15）
    chosen = [{k: v for k, v in row.items() if k != "target"} for row in chosen]
    return chosen, False, skipped, skipped_targets


def choose_code_artifacts(
    repo: str,
    items: list[dict],
    lo: datetime.datetime,
    hi: datetime.datetime,
    max_candidates_per_week: int = DEFAULT_MAX_CANDIDATES_PER_WEEK,
) -> tuple[list[dict], bool, int]:
    """Three-value form of `choose_code_artifacts_detailed` (no target cap; kept for existing callers).

    注意：僅供既有測試使用。target 數 > 50 時會被 `MAX_TARGETS_PER_REPO_CAP` 截斷，
    與「無上限」的語意不符；正式程式碼請用 `choose_code_artifacts_detailed`。
    """
    chosen, all_expired, skipped, _skipped_targets = choose_code_artifacts_detailed(
        repo, items, lo, hi, max_candidates_per_week=max_candidates_per_week, max_targets_per_repo=MAX_TARGETS_PER_REPO_CAP
    )
    return chosen, all_expired, skipped


def _read_regular_json(path: Path, code: str) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ArtifactFail("verify", code)
    try:
        data = read_json_bytes(path.read_bytes(), path.name)
    except (OSError, ToolError):
        raise ArtifactFail("verify", code) from None
    if not isinstance(data, dict):
        raise ArtifactFail("verify", code)
    return data


# Public alias (#156 PR-2): the def keeps its private name so existing importers and the duplicate gate see no rename.
read_regular_json = _read_regular_json


def _verify_index_header(idx: dict, repo: str) -> tuple[str, list]:
    if idx.get("kind") != "mcq-report-index" or type(idx.get("schema_version")) is not int or idx["schema_version"] != 1:
        raise ArtifactFail("verify", "bad_index")
    if idx.get("report") != "code":
        raise ArtifactFail("verify", "bad_report")
    if not isinstance(idx.get("repo"), str) or idx["repo"].lower() != repo.lower():
        raise ArtifactFail("verify", "repo_mismatch")
    rev = idx.get("rev")
    if not isinstance(rev, str) or not REV_RE.fullmatch(rev):
        raise ArtifactFail("verify", "bad_rev")
    target = idx.get("target")
    if not isinstance(target, str):
        raise ArtifactFail("verify", "bad_target")
    try:
        check_target(target)
    except ToolError:
        raise ArtifactFail("verify", "bad_target") from None
    files = idx.get("files")
    if not isinstance(files, list) or not files:
        raise ArtifactFail("verify", "bad_files")
    return rev, files


def _verify_file_entry(path: Path, entry: object, seen_names: set[str], seen_kinds: set[str]) -> bool:
    if not isinstance(entry, dict):
        raise ArtifactFail("verify", "bad_files")
    name, kind, sha = entry.get("name"), entry.get("kind"), entry.get("sha256")
    if not isinstance(name, str) or not SAFE_FILE_RE.fullmatch(name) or name == "index.json" or name in seen_names:
        raise ArtifactFail("verify", "bad_files")
    if not isinstance(kind, str) or not kind or kind in seen_kinds:
        raise ArtifactFail("verify", "bad_files")
    if not isinstance(sha, str) or len(sha) != 64:
        raise ArtifactFail("verify", "bad_files")
    seen_names.add(name)
    seen_kinds.add(kind)
    is_qmetrics = name == "qmetrics-repo.json"
    if is_qmetrics and (kind != "qmetrics-repo" or type(entry.get("schema_version")) is not int or entry["schema_version"] != 1):
        raise ArtifactFail("verify", "bad_qmetrics_entry")
    fpath = path / name
    if fpath.is_symlink() or not fpath.is_file():
        raise ArtifactFail("verify", "missing_file")
    if hashlib.sha256(fpath.read_bytes()).hexdigest() != sha:
        raise ArtifactFail("verify", "sha_mismatch")
    return is_qmetrics


def _verify_files_table(path: Path, files: list) -> list[str]:
    seen_names: set[str] = set()
    seen_kinds: set[str] = set()
    has_qmetrics = False
    for entry in files:
        if _verify_file_entry(path, entry, seen_names, seen_kinds):
            has_qmetrics = True
    if not has_qmetrics:
        raise ArtifactFail("verify", "missing_qmetrics")
    actual = {e.name for e in os.scandir(path)}
    if actual != seen_names | {"index.json"}:
        raise ArtifactFail("verify", "extra_files")
    return sorted(seen_names | {"index.json"})


def verify_code_artifact(path: Path, repo: str) -> tuple[str, list[str]]:
    """Verify extracted code artifact directory using index.json only. Returns (rev, file_names)."""
    idx = _read_regular_json(path / "index.json", "bad_index")
    rev, files = _verify_index_header(idx, repo)
    file_names = _verify_files_table(path, files)
    _read_regular_json(path / "qmetrics-repo.json", "bad_qmetrics")
    return rev, file_names


def _normalize_commit_date(raw: str) -> str:
    if not isinstance(raw, str) or not raw:
        raise ArtifactFail("commit_date", "bad_commit_date")
    try:
        dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ArtifactFail("commit_date", "bad_commit_date")
        return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        raise ArtifactFail("commit_date", "bad_commit_date") from None


class CodeCollector:
    """Downloads, caches, verifies code artifacts and resolves commit dates."""

    def __init__(self, work_dir: Path, counting: Counting | None, offline: bool, cached_commits: dict | None = None):
        self.work_dir = work_dir
        self.artifacts_dir = work_dir / "artifacts"
        self.commits_dir = work_dir / "commits"
        self.counting = counting
        self.offline = offline
        self.downloads = 0
        self.cache_hits = 0
        self.commit_api_calls = 0
        self.commits: dict[str, str] = dict(cached_commits or {})

    def _download_and_extract(self, repo: str, aid: int, cache_dir: Path) -> None:
        if self.offline or self.counting is None:
            raise ArtifactFail("download", "offline_missing")
        try:
            data, _stderr, code = self.counting.run_bytes(["gh", "api", f"repos/{repo}/actions/artifacts/{aid}/zip"])
        except RateLimitStop:
            raise
        except (*TOOL_ERRORS, OSError):
            raise ArtifactFail("download", "gh_failed") from None
        if code != 0:
            raise ArtifactFail("download", "gh_failed")
        self.downloads += 1
        tmp = self.artifacts_dir / f".{aid}.tmp.{os.getpid()}"
        shutil.rmtree(tmp, ignore_errors=True)
        extract_zip(data, tmp)
        try:
            os.replace(tmp, cache_dir)
            fsync_dir(self.artifacts_dir)
        except OSError:
            shutil.rmtree(tmp, ignore_errors=True)
            raise ArtifactFail("download", "write_failed") from None

    def _cached_commit_date(self, key: str, cpath: Path) -> str | None:
        if key in self.commits:
            try:
                norm = _normalize_commit_date(self.commits[key])
                self.commits[key] = norm
                return norm
            except ArtifactFail:
                self.commits.pop(key, None)
                if self.offline:
                    raise
        if cpath.is_symlink():
            raise ToolError("unsafe_path", "commit cache contains a symlink")
        if cpath.exists():
            try:
                data = _read_regular_json(cpath, "bad_commit_cache")
                norm = _normalize_commit_date(data.get("committed_at", ""))
                self.commits[key] = norm
                return norm
            except ArtifactFail:
                if self.offline:
                    raise
                cpath.unlink(missing_ok=True)
        return None

    def _fetch_commit_date(self, repo: str, rev: str) -> str:
        key = f"{repo_slug(repo)}__{rev}"
        cpath = self.commits_dir / f"{key}.json"
        cached = self._cached_commit_date(key, cpath)
        if cached is not None:
            return cached
        if self.offline or self.counting is None:
            raise ArtifactFail("commit_date", "offline_missing")
        try:
            stdout, _stderr, code = invoke_runner(self.counting, ["gh", "api", f"repos/{repo}/commits/{rev}"])
        except RateLimitStop:
            raise
        except TOOL_ERRORS:
            raise ArtifactFail("commit_date", "gh_failed") from None
        if code != 0:
            raise ArtifactFail("commit_date", "gh_failed")
        self.commit_api_calls += 1
        try:
            obj = json.loads(stdout)
            raw = obj["commit"]["committer"]["date"]
        except (ValueError, KeyError, TypeError, RecursionError):
            raise ArtifactFail("commit_date", "gh_failed") from None
        committed_at = _normalize_commit_date(raw)
        replace_atomically(cpath, render({"repo": repo, "rev": rev, "committed_at": committed_at}))
        self.commits[key] = committed_at
        return committed_at

    def ensure_verified(self, repo: str, item: dict) -> tuple[str, list[str]]:
        """Cache hit or download, then verify (collect-code's rules). Returns (rev, file_names)."""
        aid = item["id"]
        cache_dir = self.artifacts_dir / str(aid)
        if cache_dir.is_symlink():
            raise ToolError("unsafe_path", "artifact cache contains a symlink")
        if cache_dir.exists():
            tighten(cache_dir)
            try:
                result = verify_code_artifact(cache_dir, repo)
                self.cache_hits += 1
            except ArtifactFail:
                if not self.offline:
                    shutil.rmtree(cache_dir, ignore_errors=True)
                raise
            return result
        self._download_and_extract(repo, aid, cache_dir)
        try:
            return verify_code_artifact(cache_dir, repo)
        except ArtifactFail:
            shutil.rmtree(cache_dir, ignore_errors=True)
            raise

    def get_verified(self, repo: str, item: dict) -> tuple[str, list[str]]:
        """Ensure artifact is cached, verified, and commit date resolved. Returns (committed_at, file_names)."""
        rev, file_names = self.ensure_verified(repo, item)
        committed_at = self._fetch_commit_date(repo, rev)
        if committed_at[:10].replace("-", "") != item["day"]:
            raise ArtifactFail("verify", "committed_at_mismatch")
        return committed_at, file_names


def _copy_artifact_to_run(src_dir: Path, dst_dir: Path, file_names: list[str]) -> None:
    try:
        os.mkdir(dst_dir, 0o700)
        os.chmod(dst_dir, 0o700)
        for name in file_names:
            src = src_dir / name
            dst = dst_dir / name
            fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(src.read_bytes())
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(dst, 0o600)
        fsync_dir(dst_dir)
    except OSError:
        shutil.rmtree(dst_dir, ignore_errors=True)
        raise ArtifactFail("copy", "write_failed") from None


def _validate_manifest_candidates(candidates: object) -> None:
    if not isinstance(candidates, dict):
        raise ToolError("bad_manifest", "invalid code manifest")
    for items in candidates.values():
        if not isinstance(items, list):
            raise ToolError("bad_manifest", "invalid code manifest candidates")
        for item in items:
            if not isinstance(item, dict):
                raise ToolError("bad_manifest", "invalid code manifest candidate item")
            aid = item.get("id")
            valid_id = (isinstance(aid, int) and not isinstance(aid, bool)) or isinstance(aid, str)
            if (
                not valid_id
                or not isinstance(item.get("day"), str)
                or not isinstance(item.get("name"), str)
                or not isinstance(item.get("created_at"), str)
            ):
                raise ToolError("bad_manifest", "invalid code manifest candidate item")


def _load_offline_manifest(manifest_path: Path) -> dict:
    if manifest_path.is_symlink():
        raise ToolError("unsafe_path", "manifest is a symlink")
    if not manifest_path.exists():
        raise ToolError("no_manifest", f"offline mode requires {manifest_path}")
    try:
        data = read_json_bytes(manifest_path.read_bytes(), str(manifest_path))
    except OSError as e:
        raise ToolError("bad_manifest", f"cannot read manifest: {e.strerror}") from None
    if (
        not isinstance(data, dict)
        or data.get("kind") != MANIFEST_KIND
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
    ):
        raise ToolError("bad_manifest", "invalid code manifest")
    _validate_manifest_candidates(data.get("candidates"))
    commits = data.get("commits")
    if commits is not None and (not isinstance(commits, dict) or any(not isinstance(v, str) for v in commits.values())):
        raise ToolError("bad_manifest", "invalid code manifest commits")
    repo_reasons = data.get("repo_reasons")
    if repo_reasons is not None and (
        not isinstance(repo_reasons, dict)
        or any(not isinstance(k, str) or not isinstance(v, str) for k, v in repo_reasons.items())
    ):
        raise ToolError("bad_manifest", "invalid code manifest repo_reasons")
    abort_reason = data.get("abort_reason")
    if abort_reason is not None and not isinstance(abort_reason, str):
        raise ToolError("bad_manifest", "invalid code manifest abort_reason")
    return data


def _keep_list_error(list_errors: dict[str, dict], repo: str, list_record: dict | None) -> None:
    """#130: a failed listing that carries a record goes to run.json's list_errors; a stop leaves no entry at all."""
    if list_record is not None:
        list_errors[repo] = list_record


def _collect_online(
    repos: list[str],
    collect_from: datetime.datetime,
    collect_to: datetime.datetime,
    collector: CodeCollector,
    counting: Counting,
    list_errors: dict[str, dict],
    max_candidates_per_week: int = DEFAULT_MAX_CANDIDATES_PER_WEEK,
    max_targets_per_repo: int = DEFAULT_MAX_TARGETS_PER_REPO,
) -> tuple[dict[str, list[dict]], dict[str, int], dict[str, str], str | None, dict[str, list[str]]]:
    """One pass over the repos. list_errors (#130) is filled in place in the caller's dict, so it is not handed back."""
    candidates: dict[str, list[dict]] = {}
    candidates_skipped: dict[str, int] = {repo: 0 for repo in repos}
    targets_skipped: dict[str, list[str]] = {}
    repo_reasons: dict[str, str] = {}
    abort_reason: str | None = None
    for idx, repo in enumerate(repos):
        try:
            items, err, list_record = list_artifacts(counting, repo)
            if err is not None:
                repo_reasons[repo] = err
                candidates[repo] = []
                _keep_list_error(list_errors, repo, list_record)
                continue
            chosen, all_expired, skipped, skipped_targets = choose_code_artifacts_detailed(
                repo,
                items,
                collect_from,
                collect_to,
                max_candidates_per_week=max_candidates_per_week,
                max_targets_per_repo=max_targets_per_repo,
            )
            if all_expired:
                repo_reasons[repo] = "expired"
            candidates[repo] = chosen
            candidates_skipped[repo] = skipped
            if skipped_targets:
                targets_skipped[repo] = skipped_targets
        except (RateLimitStop, QuotaStop) as e:
            abort_reason = "rate_limited" if isinstance(e, RateLimitStop) else "quota_unknown"
            for rem in repos[idx:]:
                repo_reasons[rem] = abort_reason
                candidates.setdefault(rem, [])
            break
    return candidates, candidates_skipped, repo_reasons, abort_reason, targets_skipped


def _mark_incomplete_repos(
    repos: list[str],
    candidates: dict[str, list[dict]],
    manifest_entries: list[dict],
    repo_reasons: dict[str, str],
    abort_reason: str,
) -> None:
    completed = {entry["repo"] for entry in manifest_entries}
    for repo in repos:
        if candidates.get(repo) and repo not in completed:
            repo_reasons.setdefault(repo, abort_reason)


def _materialize_candidates(
    repos: list[str],
    candidates: dict[str, list[dict]],
    collector: CodeCollector,
    run_artifacts_dir: Path,
    abort_reason: str | None,
    repo_reasons: dict[str, str],
    *,
    offline: bool = False,
) -> tuple[list[dict], list[dict], str | None]:
    manifest_entries: list[dict] = []
    failed: list[dict] = []
    if not offline and abort_reason is not None:
        _mark_incomplete_repos(repos, candidates, manifest_entries, repo_reasons, abort_reason)
        return manifest_entries, failed, abort_reason
    for repo in repos:
        for item in candidates.get(repo, []):
            try:
                committed_at, file_names = collector.get_verified(repo, item)
                _copy_artifact_to_run(collector.artifacts_dir / str(item["id"]), run_artifacts_dir / str(item["id"]), file_names)
                manifest_entries.append(
                    {
                        "repo": repo,
                        "artifact_name": item["name"],
                        "committed_at": committed_at,
                        "artifact_created_at": item["created_at"],
                        "path": str(item["id"]),
                    }
                )
            except ArtifactFail as e:
                failed.append({"repo": repo, "id": item["id"], "name": item["name"], "stage": e.stage, "code": e.code})
            except (RateLimitStop, QuotaStop) as e:
                abort_reason = "rate_limited" if isinstance(e, RateLimitStop) else "quota_unknown"
                repo_reasons.setdefault(repo, abort_reason)
                _mark_incomplete_repos(repos, candidates, manifest_entries, repo_reasons, abort_reason)
                return manifest_entries, failed, abort_reason
    return manifest_entries, failed, abort_reason


def _compute_exit_code(
    abort_reason: str | None,
    repo_reasons: dict[str, str],
    failed: list[dict],
    report: dict | None,
    targets_skipped: dict[str, list[str]] | None = None,
) -> int:
    any_target_skipped = any(bool(skipped) for skipped in (targets_skipped or {}).values())
    if abort_reason is not None or repo_reasons or failed or any_target_skipped:
        return EXIT_INCOMPLETE
    if report is not None:
        bad_statuses = {"missing_artifact", "invalid_artifact", "src_failures"}
        if any(row.get("status") in bad_statuses for row in report.get("repos", [])):
            return EXIT_INCOMPLETE
    return EXIT_OK


def _publish_run_and_manifest(
    work_dir: Path,
    run_dir: Path,
    manifest_path: Path,
    window: dict,
    repos: list[str],
    candidates: dict,
    repo_reasons: dict,
    abort_reason: str | None,
    collector: CodeCollector,
    offline: bool,
    collect_only: bool,
) -> None:
    if not offline:
        staged = manifest_path.with_name(f".{manifest_path.name}.tmp.{os.getpid()}")
        replace_atomically(
            staged,
            render(
                {
                    "kind": MANIFEST_KIND,
                    "schema_version": 1,
                    "week": window["iso_week"],
                    "repos": repos,
                    "candidates": candidates,
                    "repo_reasons": repo_reasons,
                    "abort_reason": abort_reason,
                    "commits": collector.commits,
                }
            ),
        )
        _install_manifest(staged, manifest_path)
    if not collect_only:
        replace_atomically(work_dir / "out.json", render({"current": f"runs/{run_dir.name}"}))


def _prepare_collection(
    offline: bool,
    manifest_path: Path,
    work_dir: Path,
    repos: list[str],
    collect_from: datetime.datetime,
    collect_to: datetime.datetime,
    runner,
    bytes_runner,
    min_interval: float,
    min_remaining: int,
    time_func,
    sleeper,
    list_errors: dict[str, dict],
    max_candidates_per_week: int = DEFAULT_MAX_CANDIDATES_PER_WEEK,
    max_targets_per_repo: int = DEFAULT_MAX_TARGETS_PER_REPO,
) -> tuple[Counting | None, CodeCollector, dict, dict[str, int], dict, str | None, dict[str, list[str]]]:
    """Build the runner, the collector and the candidate map for this run. list_errors (#130) is filled in place online."""
    if offline:
        mdata = _load_offline_manifest(manifest_path)
        return (
            None,
            CodeCollector(work_dir, None, offline=True, cached_commits=mdata.get("commits")),
            mdata["candidates"],
            {repo: 0 for repo in repos},
            dict(mdata.get("repo_reasons") or {}),
            mdata.get("abort_reason"),
            {},
        )
    t_fn = time_func if time_func is not None else time.time
    s_fn = sleeper if sleeper is not None else time.sleep
    text_r = runner if runner is not None else default_runner
    bin_r = bytes_runner if bytes_runner is not None else getattr(runner, "run_bytes", default_bytes_runner)
    pacer = Pacer(
        text_r,
        bin_r,
        min_interval=min_interval,
        min_remaining=min_remaining,
        stop_on_rate_limit=True,
        time_func=t_fn,
        sleeper=s_fn,
    )
    counting = Counting(pacer)
    collector = CodeCollector(work_dir, counting, offline=False)
    candidates, candidates_skipped, repo_reasons, abort_reason, targets_skipped = _collect_online(
        repos,
        collect_from,
        collect_to,
        collector,
        counting,
        list_errors,
        max_candidates_per_week=max_candidates_per_week,
        max_targets_per_repo=max_targets_per_repo,
    )
    return counting, collector, candidates, candidates_skipped, repo_reasons, abort_reason, targets_skipped


def run_collect_code(
    repos_path: str,
    week: str,
    work: str,
    *,
    prev_path: str | None = None,
    task_table_path: str | None = None,
    collect_only: bool = False,
    offline: bool = False,
    max_candidates_per_week: int = DEFAULT_MAX_CANDIDATES_PER_WEEK,
    max_targets_per_repo: int = DEFAULT_MAX_TARGETS_PER_REPO,
    min_interval: float = DEFAULT_MIN_INTERVAL,
    min_remaining: int = DEFAULT_MIN_REMAINING,
    runner=None,
    bytes_runner=None,
    sleeper=None,
    time_func=None,
) -> int:
    """Run `mcq-weekly collect-code` end-to-end. Returns 0 (ok), 2 (tool error), or 3 (incomplete)."""
    _validate_max_candidates_per_week(max_candidates_per_week)
    _validate_max_targets_per_repo(max_targets_per_repo)
    window = parse_iso_week(week)
    repos = load_repos(repos_path)
    work_dir = private_location(work, "--work")
    prev_report = load_prev_report(str(private_location(prev_path, "--prev")), window["prev_iso_week"]) if prev_path else None
    task_table = load_task_table(str(private_location(task_table_path, "--task-table"))) if task_table_path else None

    collect_from = window["from_dt"] if prev_report is not None else window["from_dt"] - datetime.timedelta(days=7)
    collect_to = window["to_dt"]

    ensure_private_dir(work_dir)
    for sub in ("artifacts", "commits", "manifests", "runs"):
        ensure_private_dir(work_dir / sub)
    manifest_path = work_dir / "manifests" / f"code-{manifest_key(collect_from, collect_to, repos)}.json"

    # #130: list_errors is filled in place by the online pass; --offline sends no gh call, so it stays empty there.
    list_errors: dict[str, dict] = {}
    counting, collector, candidates, candidates_skipped, repo_reasons, abort_reason, targets_skipped = _prepare_collection(
        offline, manifest_path, work_dir, repos, collect_from, collect_to,
        runner, bytes_runner, min_interval, min_remaining, time_func, sleeper, list_errors,
        max_candidates_per_week=max_candidates_per_week,
        max_targets_per_repo=max_targets_per_repo,
    )

    run_dir = next_run_dir(work_dir / "runs")
    run_artifacts_dir = run_dir / "artifacts"
    ensure_private_dir(run_artifacts_dir)
    manifest_entries, failed, abort_reason = _materialize_candidates(
        repos, candidates, collector, run_artifacts_dir, abort_reason, repo_reasons, offline=offline
    )

    replace_atomically(
        run_artifacts_dir / "artifacts.json",
        render({"kind": ARTIFACTS_KIND, "schema_version": 1, "artifacts": manifest_entries}),
    )

    report = None
    if not collect_only:
        loaded = load_manifest(str(run_artifacts_dir))
        report = build_arch_weekly(repos, loaded, window, prev_report=prev_report)
        md_text = render_md(report, task_table=task_table)
        replace_atomically(run_dir / "arch-weekly.json", render(report))
        replace_atomically(run_dir / "arch-weekly.md", md_text)

    exit_code = _compute_exit_code(abort_reason, repo_reasons, failed, report, targets_skipped)
    for repo, skipped_targets in targets_skipped.items():
        sys.stderr.write(
            f"warning: {repo} targets skipped by --max-targets-per-repo={max_targets_per_repo}: {','.join(skipped_targets)}\n"
        )
    run_meta = {
        "kind": "mcq-code-run",
        "schema_version": 1,
        "week": window["iso_week"],
        "collect_from": utc(collect_from),
        "collect_to": utc(collect_to),
        "offline": offline,
        "collect_only": collect_only,
        "gh_calls": counting.gh_calls if counting else 0,
        "gh_api_calls": counting.gh_api_calls if counting else 0,
        "downloads": collector.downloads,
        "cache_hits": collector.cache_hits,
        "commit_api_calls": collector.commit_api_calls,
        "candidates_skipped": candidates_skipped,
        "repo_reasons": repo_reasons,
        "failed": failed,
        "abort_reason": abort_reason,
        "exit_code": exit_code,
    }
    if targets_skipped:
        run_meta["targets_skipped"] = targets_skipped
    if list_errors:
        run_meta["list_errors"] = list_errors
    replace_atomically(run_dir / "run.json", render(run_meta))
    _publish_run_and_manifest(
        work_dir, run_dir, manifest_path, window, repos, candidates, repo_reasons, abort_reason, collector, offline, collect_only
    )
    return exit_code
