"""Collect, evaluate, snapshot, and publish weekly merge-compliance reports (#222).

Reuses the external rules repo's official evaluate_pr/fetch_pr_data/fetch_pr_files
via rules_source and builds all records via compliance.build_record_from_evaluation.
No classification or rule logic lives here.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import time
from typing import Any, Callable

from mcqreport.common import ToolError, parse_utc, read_json_file
from mcqweekly.compliance import (
    ComplianceRecord,
    REPORT_KIND,
    REPORT_SCHEMA_VERSION,
    build_record_from_evaluation,
    classify_and_build_report,
    lookup_owner_approval,
    match_excluded,
    parse_config,
    parse_owner_approvals,
    render_markdown,
)
from mcqweekly.fsio import ensure_private_dir, render, replace_atomically, write_new_file
from mcqweekly.pacing import Pacer, QuotaStop, RateLimitStop
from mcqweekly.repos import load_repos
from mcqweekly.rules_source import (
    HistoricalModelsLoader,
    all_rule_check_keys,
    derive_counted_keys,
    load_rules_source,
)
from mcqweekly.run import EXIT_INCOMPLETE, EXIT_OK
from mcqweekly.safety import private_location
from mcqweekly.shared import DEFAULT_MIN_INTERVAL, DEFAULT_MIN_REMAINING, next_run_dir
from taskquality.fetch import default_runner, normalize_runner_result

INPUT_KIND = "mcq-merge-compliance-input"
INPUT_SCHEMA_VERSION = 1
SEARCH_LIMIT = 1000
CI_RUN_LIMIT = 100


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_file_paths(pr_files: Any) -> list[str]:
    """Extract current and rename-source paths from pr_files entries."""
    paths: list[str] = []
    if not isinstance(pr_files, list):
        return paths
    for item in pr_files:
        if isinstance(item, str):
            if item:
                paths.append(item)
        elif isinstance(item, dict):
            for key in ("filename", "path", "previous_filename"):
                val = item.get(key)
                if isinstance(val, str) and val:
                    paths.append(val)
    return paths


def _check_work_not_in_use(work: Path) -> None:
    out_path = work / "out.json"
    if not out_path.exists():
        return
    data = read_json_file(str(out_path), "out.json")
    if not isinstance(data, dict) or data.get("kind") != REPORT_KIND:
        raise ToolError("work_in_use", "--work out.json belongs to a different command")


def _make_gh_runner(pacer: Pacer) -> Callable[..., Any]:
    def _runner(argv: list[str], **_kwargs: Any) -> Any:
        cmd = list(argv)
        if not cmd or cmd[0] != "gh":
            cmd = ["gh", *cmd]
        res = pacer.run_text(cmd)
        out, err, code = normalize_runner_result(res)
        if code != 0:
            raise RuntimeError(err or f"gh exited {code}")
        return json.loads(out)

    return _runner


def _list_repo_merged_prs(
    pacer: Pacer,
    repo: str,
    lo_dt: datetime,
    hi_dt: datetime,
) -> tuple[list[dict[str, Any]], bool, str | None]:
    """List merged PRs for one repo in [lo_dt, hi_dt), bisecting on SEARCH_LIMIT."""
    seen: dict[int, dict[str, Any]] = {}
    truncated = False

    def _recurse(start: datetime, end: datetime) -> str | None:
        nonlocal truncated
        query = f"merged:{_format_utc(start)}..{_format_utc(end)}"
        argv = [
            "gh", "pr", "list",
            "--repo", repo,
            "--state", "merged",
            "--search", query,
            "--limit", str(SEARCH_LIMIT),
            "--json", "number,mergedAt,baseRefName,headRefName,headRefOid,author,mergedBy,changedFiles",
        ]
        res = pacer.run_text(argv)
        out, _err, code = normalize_runner_result(res)
        if code != 0:
            return "list_failed"
        try:
            items = json.loads(out)
        except json.JSONDecodeError:
            return "list_failed"
        if not isinstance(items, list):
            return "list_failed"

        if len(items) >= SEARCH_LIMIT:
            span = int((end - start).total_seconds())
            if span <= 1:
                truncated = True
                return _absorb(items)
            mid = start + timedelta(seconds=span // 2)
            err_left = _recurse(start, mid)
            if err_left is not None:
                return err_left
            return _recurse(mid, end)

        return _absorb(items)

    def _absorb(items: list[Any]) -> str | None:
        for item in items:
            if not isinstance(item, dict):
                return "list_failed"
            num = item.get("number")
            merged_at = item.get("mergedAt")
            if type(num) is not int or not isinstance(merged_at, str):
                return "list_failed"
            try:
                mdt = parse_utc(merged_at, "mergedAt")
            except ToolError:
                return "list_failed"
            if not (lo_dt <= mdt < hi_dt):
                continue
            author_obj = item.get("author")
            author = author_obj.get("login") if isinstance(author_obj, dict) else (author_obj if isinstance(author_obj, str) else None)
            seen[num] = {
                "repo": repo,
                "pr": num,
                "merged_at": _format_utc(mdt),
                "base_ref": str(item.get("baseRefName") or ""),
                "head_ref_oid": str(item.get("headRefOid") or ""),
                "head_ref": item.get("headRefName"),
                "merged_by": item.get("mergedBy", {}).get("login") if isinstance(item.get("mergedBy"), dict) else None,
                "author": author,
                "changed_files": item.get("changedFiles"),
            }
        return None

    err = _recurse(lo_dt, hi_dt)
    return [seen[k] for k in sorted(seen)], truncated, err


def _build_ci_run_entry(
    *,
    run_id: Any,
    name: Any,
    created_at: Any,
    status: Any,
    conclusion: Any,
    updated_raw: Any,
    attempt: Any,
    merged_dt: datetime,
    force_in_progress: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    in_progress = force_in_progress or status != "completed"
    if not in_progress and isinstance(updated_raw, str):
        try:
            if parse_utc(updated_raw, "updatedAt") > merged_dt:
                in_progress = True
        except ToolError:
            return None, "ci_fetch_failed"
    return (
        {
            "databaseId": run_id,
            "name": name,
            "status": "in_progress" if in_progress else status,
            "conclusion": None if in_progress else conclusion,
            "createdAt": created_at,
            "updatedAt": updated_raw,
            "attempt": attempt,
        },
        None,
    )


def _fetch_pre_merge_ci(
    pacer: Pacer,
    repo: str,
    head_ref_oid: str,
    merged_at: str,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Fetch CI runs for head_ref_oid and filter/truncate to pre-merge state (C-3)."""
    merged_dt = parse_utc(merged_at, "merged_at")
    argv = [
        "gh", "run", "list",
        "--repo", repo,
        "--commit", head_ref_oid,
        "--limit", str(CI_RUN_LIMIT),
        "--json", "databaseId,name,status,conclusion,createdAt,attempt,startedAt,updatedAt",
    ]
    res = pacer.run_text(argv)
    out, _err, code = normalize_runner_result(res)
    if code != 0:
        return None, "ci_fetch_failed"
    try:
        raw_runs = json.loads(out)
    except json.JSONDecodeError:
        return None, "ci_fetch_failed"
    if not isinstance(raw_runs, list):
        return None, "ci_fetch_failed"
    if len(raw_runs) >= CI_RUN_LIMIT:
        return None, "ci_truncated"

    result: list[dict[str, Any]] = []
    for run in raw_runs:
        if not isinstance(run, dict):
            continue
        created_raw = run.get("createdAt")
        if isinstance(created_raw, str):
            try:
                created_dt = parse_utc(created_raw, "createdAt")
            except ToolError:
                return None, "ci_fetch_failed"
            if created_dt >= merged_dt:
                continue

        attempt = run.get("attempt", 1)
        if not isinstance(attempt, int) or attempt <= 1:
            entry, entry_err = _build_ci_run_entry(
                run_id=run.get("databaseId"),
                name=run.get("name"),
                created_at=run.get("createdAt"),
                status=run.get("status"),
                conclusion=run.get("conclusion"),
                updated_raw=run.get("updatedAt"),
                attempt=1,
                merged_dt=merged_dt,
            )
            if entry_err is not None:
                return None, entry_err
            assert entry is not None
            result.append(entry)
            continue

        run_id = run.get("databaseId")
        if run_id is None:
            return None, "ci_fetch_failed"
        chosen: dict[str, Any] | None = None
        for att_num in range(1, attempt + 1):
            att_argv = ["gh", "api", f"repos/{repo}/actions/runs/{run_id}/attempts/{att_num}"]
            att_res = pacer.run_text(att_argv)
            att_out, _att_err, att_code = normalize_runner_result(att_res)
            if att_code != 0:
                return None, "ci_fetch_failed"
            try:
                att_data = json.loads(att_out)
            except json.JSONDecodeError:
                return None, "ci_fetch_failed"
            if not isinstance(att_data, dict):
                return None, "ci_fetch_failed"
            started_raw = att_data.get("run_started_at") or att_data.get("started_at")
            if not isinstance(started_raw, str):
                return None, "ci_fetch_failed"
            try:
                started_dt = parse_utc(started_raw, "run_started_at")
            except ToolError:
                return None, "ci_fetch_failed"
            if started_dt < merged_dt:
                chosen = att_data
        if chosen is None:
            entry, entry_err = _build_ci_run_entry(
                run_id=run_id,
                name=run.get("name"),
                created_at=run.get("createdAt"),
                status="in_progress",
                conclusion=None,
                updated_raw=run.get("updatedAt"),
                attempt=attempt,
                merged_dt=merged_dt,
                force_in_progress=True,
            )
        else:
            entry, entry_err = _build_ci_run_entry(
                run_id=run_id,
                name=run.get("name"),
                created_at=run.get("createdAt"),
                status=chosen.get("status"),
                conclusion=chosen.get("conclusion"),
                updated_raw=chosen.get("updated_at"),
                attempt=chosen.get("run_attempt", attempt),
                merged_dt=merged_dt,
            )
        if entry_err is not None:
            return None, entry_err
        assert entry is not None
        result.append(entry)
    return result, None


def _collect_snapshot(
    *,
    repos: list[str],
    lo_dt: datetime,
    hi_dt: datetime,
    pacer: Pacer,
    module: Any,
) -> dict[str, Any]:
    gh_runner = _make_gh_runner(pacer)
    repo_errors: dict[str, str] = {}
    truncated = False
    prs_out: list[dict[str, Any]] = []

    for repo in repos:
        pacer.ensure_quota()
        items, repo_trunc, err = _list_repo_merged_prs(pacer, repo, lo_dt, hi_dt)
        if repo_trunc:
            truncated = True
        if err is not None:
            repo_errors[repo] = err
            continue
        for item in items:
            pacer.ensure_quota()
            pr_num = item["pr"]
            merged_at = item["merged_at"]
            head_ref_oid = item["head_ref_oid"]
            changed_files = item.get("changed_files")

            pr_data: dict[str, Any] | None = None
            fetch_error: str | None = None
            try:
                pr_data = module.fetch_pr_data(repo, pr_num, gh_runner=gh_runner)
            except (RateLimitStop, QuotaStop):
                raise
            except Exception:
                fetch_error = "pr_fetch_failed"

            pr_files: list[Any] | None = None
            files_error: str | None = None
            files_complete = False
            try:
                pr_files = module.fetch_pr_files(repo, pr_num, gh_runner=gh_runner)
                if not isinstance(pr_files, list):
                    files_error = "files_fetch_failed"
                elif not isinstance(changed_files, int) or isinstance(changed_files, bool) or len(pr_files) != changed_files:
                    files_error = "files_truncated"
                else:
                    files_complete = True
            except (RateLimitStop, QuotaStop):
                raise
            except Exception:
                files_error = "files_fetch_failed"

            ci_runs: list[dict[str, Any]] | None = None
            ci_error: str | None = None
            if head_ref_oid:
                ci_runs, ci_error = _fetch_pre_merge_ci(pacer, repo, head_ref_oid, merged_at)
            else:
                ci_error = "ci_fetch_failed"

            prs_out.append(
                {
                    **item,
                    "fetch_error": fetch_error,
                    "pr_data": pr_data,
                    "pr_files": pr_files,
                    "files_complete": files_complete,
                    "files_error": files_error,
                    "ci_runs": ci_runs,
                    "ci_error": ci_error,
                }
            )

    return {
        "kind": INPUT_KIND,
        "schema_version": INPUT_SCHEMA_VERSION,
        "window": {"from": _format_utc(lo_dt), "to": _format_utc(hi_dt)},
        "repos": list(repos),
        "repo_errors": repo_errors,
        "truncated": truncated,
        "prs": prs_out,
    }


def _load_offline_snapshot(work: Path, window_from: str, window_to: str, repos: list[str]) -> dict[str, Any]:
    out_path = work / "out.json"
    if not out_path.exists():
        raise ToolError("offline_missing_snapshot", "no published out.json in --work for --offline")
    pointer = read_json_file(str(out_path), "out.json")
    if not isinstance(pointer, dict) or pointer.get("kind") != REPORT_KIND:
        raise ToolError("work_in_use", "--work out.json belongs to a different command")
    rel_input = pointer.get("input")
    if not isinstance(rel_input, str) or not rel_input:
        raise ToolError("offline_missing_snapshot", "out.json does not point to an input snapshot")
    snapshot = read_json_file(str(work / rel_input), "input.json")
    if not isinstance(snapshot, dict) or snapshot.get("kind") != INPUT_KIND:
        raise ToolError("offline_invalid_snapshot", "invalid input.json kind")
    snap_win = snapshot.get("window")
    if snap_win != {"from": window_from, "to": window_to}:
        raise ToolError("offline_mismatch", "snapshot window does not match --from/--to")
    snap_repos = snapshot.get("repos")
    if snap_repos != repos:
        raise ToolError("offline_mismatch", "snapshot repos do not match --repos")
    return snapshot


def _stats_exemption(entry: dict[str, Any], source: Any) -> tuple[Any, str | None]:
    """Check file completeness and apply the optional statistics rule."""
    files, count = entry.get("pr_files"), entry.get("changed_files")
    if entry.get("files_error") or not entry.get("files_complete"):
        return None, None
    if not isinstance(files, list) or type(count) is not int or count < 0 or len(files) != count:
        return None, "files_truncated"
    merged_by, head = entry.get("merged_by"), entry.get("head_ref")
    rule = getattr(source.module, "stats_exemption", None)
    if not callable(rule) or not isinstance(merged_by, str) or not merged_by or not isinstance(head, str) or not head:
        return None, None
    try:
        result = rule(entry["repo"], merged_by, entry.get("base_ref") or "", head, files, count, source.rules_data)
    except Exception:
        return None, "evaluate_error"
    if result is None:
        return None, None
    if not isinstance(result, str) or not result:
        return None, "evaluate_error"
    return result, None


def _evaluate_snapshot(
    *,
    snapshot: dict[str, Any],
    source: Any,
    models_loader: HistoricalModelsLoader,
    config: dict[str, Any] | None,
    owner_approvals: dict[str, dict[str, str]] | None,
    known_rule_keys: set[str],
) -> list[ComplianceRecord]:
    records: list[ComplianceRecord] = []
    for entry in snapshot.get("prs", []):
        repo = entry["repo"]
        pr = entry["pr"]
        merged_at = entry["merged_at"]
        head_ref_oid = entry.get("head_ref_oid") or ""
        base_ref = entry.get("base_ref") or ""
        author = entry.get("author")
        pr_files = entry.get("pr_files")
        files_complete = bool(entry.get("files_complete"))

        file_paths = _extract_file_paths(pr_files) if pr_files is not None else None
        matched_rule, indeterminate = match_excluded(
            config,
            repo,
            base_ref,
            files_complete=files_complete,
            author=author,
            pr_files=file_paths,
        )
        if matched_rule is not None:
            records.append(
                {
                    "repo": repo,
                    "pr": pr,
                    "merged_at": merged_at,
                    "head_ref_oid": head_ref_oid,
                    "base_ref": base_ref,
                    "excluded_reason": matched_rule["reason"],
                }
            )
            continue
        if indeterminate:
            records.append(
                {
                    "repo": repo,
                    "pr": pr,
                    "merged_at": merged_at,
                    "head_ref_oid": head_ref_oid,
                    "base_ref": base_ref,
                    "unverified_reason": "files_incomplete",
                }
            )
            continue

        exemption_id, stats_error = _stats_exemption(entry, source)
        if stats_error is not None or exemption_id is not None:
            record: ComplianceRecord = {
                "repo": repo,
                "pr": pr,
                "merged_at": merged_at,
                "head_ref_oid": head_ref_oid,
                "base_ref": base_ref,
            }
            if stats_error is not None:
                record["unverified_reason"] = stats_error
            else:
                record["exemption_type"] = "stats_exemption"
                record["exemption_id"] = exemption_id
            records.append(record)
            continue

        reason = (
            entry.get("fetch_error")
            or entry.get("files_error")
            or (None if files_complete else "files_incomplete")
            or entry.get("ci_error")
            or (None if entry.get("ci_runs") is not None else "ci_fetch_failed")
        )
        if reason is not None:
            records.append(
                {
                    "repo": repo,
                    "pr": pr,
                    "merged_at": merged_at,
                    "head_ref_oid": head_ref_oid,
                    "base_ref": base_ref,
                    "unverified_reason": reason,
                }
            )
            continue

        models_data, models_err = models_loader.get_for_merged_at(merged_at)
        if models_err is not None:
            records.append(
                {
                    "repo": repo,
                    "pr": pr,
                    "merged_at": merged_at,
                    "head_ref_oid": head_ref_oid,
                    "base_ref": base_ref,
                    "unverified_reason": models_err,
                }
            )
            continue

        current_date = merged_at[:10]
        pr_counted_keys, _ = derive_counted_keys(
            source.rules_data,
            source.module.is_rule_active,
            current_date,
        )
        approval_id = lookup_owner_approval(owner_approvals, repo, pr, head_ref_oid)
        try:
            evaluation = source.module.evaluate_pr(
                repo,
                pr,
                entry["pr_data"],
                entry["ci_runs"],
                models_data,
                rules_data=source.rules_data,
                current_date=current_date,
                owner_approval=approval_id,
                pr_files=pr_files,
            )
        except Exception:
            records.append(
                {
                    "repo": repo,
                    "pr": pr,
                    "merged_at": merged_at,
                    "head_ref_oid": head_ref_oid,
                    "base_ref": base_ref,
                    "unverified_reason": "evaluate_error",
                }
            )
            continue

        records.append(
            build_record_from_evaluation(
                repo=repo,
                pr=pr,
                merged_at=merged_at,
                head_ref_oid=head_ref_oid,
                evaluation=evaluation,
                counted_check_keys=pr_counted_keys,
                known_rule_keys=known_rule_keys,
            )
        )
    return records


def run_merge_compliance(
    repos_path: str,
    rules_repo: str,
    window_from: str,
    window_to: str,
    work_path: str,
    *,
    config_path: str | None = None,
    owner_approvals_path: str | None = None,
    offline: bool = False,
    min_interval: float = DEFAULT_MIN_INTERVAL,
    min_remaining: int = DEFAULT_MIN_REMAINING,
    runner: Any = None,
    sleeper: Any = None,
    time_func: Any = None,
) -> tuple[int, dict[str, Any] | None]:
    """Run merge-compliance collection/evaluation and publish atomically.

    Returns (exit_code, report_or_none). report is None only on rate-limit/quota stop.
    """
    lo_dt = parse_utc(window_from, "--from")
    hi_dt = parse_utc(window_to, "--to")
    if not lo_dt < hi_dt:
        raise ToolError("bad_window", "--from must be before --to")
    norm_from = _format_utc(lo_dt)
    norm_to = _format_utc(hi_dt)

    try:
        repos = load_repos(repos_path)
    except ToolError as exc:
        raise ToolError(exc.code, "invalid repos file") from None
    work = private_location(work_path, "--work")
    _check_work_not_in_use(work)

    config = parse_config(read_json_file(config_path, "config")) if config_path else None
    owner_approvals = (
        parse_owner_approvals(read_json_file(owner_approvals_path, "owner-approvals"))
        if owner_approvals_path
        else None
    )

    source = load_rules_source(Path(rules_repo))
    to_prev_date = (hi_dt - timedelta(seconds=1)).strftime("%Y-%m-%d")
    counted_check_keys, inactive_rules = derive_counted_keys(
        source.rules_data,
        source.module.is_rule_active,
        to_prev_date,
    )
    known_rule_keys = all_rule_check_keys(source.rules_data)
    models_loader = HistoricalModelsLoader(source.repo_path)

    if offline:
        snapshot = _load_offline_snapshot(work, norm_from, norm_to, repos)
    else:
        pacer = Pacer(
            runner if runner is not None else default_runner,
            None,
            min_interval=min_interval,
            min_remaining=min_remaining,
            time_func=time_func if time_func is not None else time.time,
            sleeper=sleeper if sleeper is not None else time.sleep,
            stop_on_rate_limit=True,
            stop_on_stderr_rate_limit=True,
        )
        try:
            snapshot = _collect_snapshot(
                repos=repos,
                lo_dt=lo_dt,
                hi_dt=hi_dt,
                pacer=pacer,
                module=source.module,
            )
        except (RateLimitStop, QuotaStop):
            return EXIT_INCOMPLETE, None

    records = _evaluate_snapshot(
        snapshot=snapshot,
        source=source,
        models_loader=models_loader,
        config=config,
        owner_approvals=owner_approvals,
        known_rule_keys=known_rule_keys,
    )

    report = classify_and_build_report(
        window_from=norm_from,
        window_to=norm_to,
        repos=repos,
        rules_version=source.rules_version,
        rules_schema_version=source.rules_schema_version,
        rules_repo_commit=source.rules_repo_commit,
        rules_repo_committed_at=source.rules_repo_committed_at,
        counted_check_keys=counted_check_keys,
        records=records,
        inactive_rules=inactive_rules,
        owner_approval_unverified=True,
        repo_errors=snapshot.get("repo_errors"),
        truncated=bool(snapshot.get("truncated")),
    )

    ensure_private_dir(work, parents=True)
    runs_dir = ensure_private_dir(work / "runs")
    run_dir = next_run_dir(runs_dir)
    rel_run = f"runs/{run_dir.name}"

    write_new_file(run_dir / "input.json", render(snapshot))
    write_new_file(run_dir / "compliance.json", render(report))
    write_new_file(run_dir / "compliance.md", render_markdown(report))

    pointer = {
        "kind": REPORT_KIND,
        "schema_version": REPORT_SCHEMA_VERSION,
        "run": rel_run,
        "report": f"{rel_run}/compliance.json",
        "input": f"{rel_run}/input.json",
        "markdown": f"{rel_run}/compliance.md",
    }
    replace_atomically(work / "out.json", render(pointer))

    incomplete = (not report["complete"]) or (report["summary"]["unverified_total"] > 0)
    return (EXIT_INCOMPLETE if incomplete else EXIT_OK), report
