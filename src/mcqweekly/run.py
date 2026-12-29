"""`run`: per-ticket snapshot reuse/fetch, cost input, score, then publish one run directory via out.json."""

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcqreport.common import ToolError, parse_utc, read_json_file
from taskquality.conventions import DEFAULT_CONFIG
from taskquality.fetch import default_runner, fetch_snapshot
from taskquality.formats import parse_pr_id, read_json_file as tq_read_json_file, validate_config, validate_snapshot
from taskquality.score import score_ticket
from mcqweekly import __version__ as TOOL_VERSION
from mcqweekly.errors import TOOL_ERRORS
from mcqweekly.fsio import ensure_private_dir, fsync_dir, private_existing_file, render, replace_atomically, write_new_file
from mcqweekly.pacing import Pacer
from mcqweekly.repos import check_repo, is_v1
from mcqweekly.safety import private_location
from mcqweekly.select import RULES
from mcqweekly.shared import (  # noqa: F401  (re-exported: run.py has always been the import point for these)
    DEFAULT_MIN_INTERVAL,
    DEFAULT_MIN_REMAINING,
    Counting,
    CountSleep,
    failed_record,
    incomplete_reasons,
    load_cost_input,
    next_run_dir,
    snapshot_name,
    ticket_key,
)

EXIT_OK = 0
EXIT_INCOMPLETE = 3
REPO_STATUSES = {"ok", "list_failed", "truncated"}
LEVELS = {"c", "d"}


def load_population(path: str) -> dict:
    data = read_json_file(path, "population")
    if not isinstance(data, dict):
        raise ToolError("bad_population", "population file must be a JSON object")
    if data.get("kind") != "mcq-weekly-population" or not is_v1(data.get("schema_version")):
        raise ToolError("bad_population", "population must have kind='mcq-weekly-population' and schema_version=1")
    if data.get("rules") != RULES:
        raise ToolError("bad_population", f"population rules must be {RULES!r}")
    window = data.get("window")
    if not isinstance(window, dict):
        raise ToolError("bad_population", "population window must be an object")
    lo = parse_utc(window.get("from"), "window.from")
    hi = parse_utc(window.get("to"), "window.to")
    if not lo < hi:
        raise ToolError("bad_window", "window.from must be before window.to")
    parse_utc(data.get("as_of"), "as_of")

    repos = data.get("repos")
    if not isinstance(repos, list):
        raise ToolError("bad_population", "population repos must be a list")
    names = {}
    for row in repos:
        if not isinstance(row, dict) or row.get("status") not in REPO_STATUSES:
            raise ToolError("bad_population", "population repo row is malformed")
        if type(row.get("tickets_seen")) is not int or row["tickets_seen"] < 0:
            raise ToolError("bad_population", "population tickets_seen must be a non-negative integer")
        check_repo(row.get("repo"), "bad_population")
        if row["repo"].lower() in names:
            raise ToolError("bad_population", "population repos repeat (case-insensitive)")
        names[row["repo"].lower()] = row["repo"]

    tickets = data.get("tickets")
    if not isinstance(tickets, list):
        raise ToolError("bad_population", "population tickets must be a list")
    seen = set()
    for t in tickets:
        if not isinstance(t, dict) or t.get("level") not in LEVELS:
            raise ToolError("bad_population", "population ticket row is malformed")
        owner_repo, _ = parse_pr_id(t.get("ticket"), "bad_population")
        if owner_repo.lower() not in names:
            raise ToolError("bad_population", "population ticket repo is not in population repos")
        parse_utc(t.get("closed_at"), "closed_at")
        key = ticket_key(t["ticket"])
        if key in seen:
            raise ToolError("bad_population", "population repeats a ticket")
        seen.add(key)
    return data


def load_valid_snapshot(path: Path, ticket: str) -> dict | None:
    """Reuse only a snapshot whose kind, schema, ticket and shape all check out; anything else means 'absent'."""
    try:
        snap = tq_read_json_file(str(path), "snapshot")
        if snap.get("kind") != "taskquality-snapshot" or not is_v1(snap.get("schema_version")):
            return None
        if snap.get("ticket") != ticket:
            return None
        validate_snapshot(snap)
    except TOOL_ERRORS:
        return None
    return snap


RUN_CONFIGS_KEYS = frozenset({"kind", "schema_version", "configs"})


def load_run_configs(path: str, population: dict) -> dict[str, dict]:
    """Load and validate a --configs JSON file; return {owner/repo (lower): validated config}."""
    data = read_json_file(path, "configs")
    if not isinstance(data, dict):
        raise ToolError("bad_configs", "configs file must be a JSON object")
    extra = set(data) - RUN_CONFIGS_KEYS
    if extra:
        raise ToolError("bad_configs", "configs file has unknown top-level keys")
    if data.get("kind") != "mcq-weekly-run-configs" or not is_v1(data.get("schema_version")):
        raise ToolError("bad_configs", "configs must have kind='mcq-weekly-run-configs' and schema_version=1")
    raw_configs = data.get("configs")
    if not isinstance(raw_configs, dict):
        raise ToolError("bad_configs", "configs field must be a JSON object")

    pop_repos = {row["repo"].lower() for row in population["repos"]}
    result: dict[str, dict] = {}
    for repo, cfg in raw_configs.items():
        try:
            check_repo(repo, "bad_configs")
        except ToolError:  # its message echoes the value; repo names stay out of stderr
            raise ToolError("bad_configs", "configs keys must be OWNER/REPO") from None
        key = repo.lower()
        if key in result:
            raise ToolError("bad_configs", "configs repos repeat (case-insensitive)")
        if key not in pop_repos:
            raise ToolError("unknown_config_repo", "config repo is not in population repos")
        validate_config(cfg)
        result[key] = cfg
    return result


def run_weekly(
    population_path: str,
    work: str,
    costs: str | None,
    refetch: bool,
    offline: bool,
    table_api: Any,
    runner: Callable[[list[str]], Any] | None = None,
    sleeper: Callable[[float], None] | None = None,
    time_func: Callable[[], float] | None = None,
    min_interval: float = DEFAULT_MIN_INTERVAL,
    min_remaining: int = DEFAULT_MIN_REMAINING,
    configs_path: str | None = None,
) -> int:
    """Run the weekly table. Returns 0 (complete) or 3 (failed tickets or incomplete population). Raises ToolError for exit 2."""
    if refetch and offline:
        raise ToolError("bad_arguments", "--offline and --refetch are mutually exclusive")
    population = load_population(population_path)
    run_configs = load_run_configs(configs_path, population) if configs_path is not None else {}
    work_dir = private_location(work, "--work")
    costs_dir = private_location(costs, "--costs") if costs is not None else None
    if costs_dir is not None and not costs_dir.is_dir():
        raise ToolError("costs_missing", "--costs must be an existing directory")
    ensure_private_dir(work_dir, parents=True)
    snapshots = ensure_private_dir(work_dir / "snapshots")
    runs = ensure_private_dir(work_dir / "runs")

    actual_sleeper = sleeper if sleeper is not None else time.sleep
    actual_time = time_func if time_func is not None else time.time
    pacer = Pacer(runner if runner is not None else default_runner, None, min_interval=min_interval,
                  min_remaining=min_remaining, time_func=actual_time, sleeper=actual_sleeper)
    counting = Counting(pacer)
    sleep_count = CountSleep(actual_sleeper)
    search_repos = [row["repo"] for row in population["repos"]]

    reports: list[tuple[str, dict]] = []
    failed: list[dict] = []
    fetched = 0
    reused = 0
    prs = 0
    tickets = sorted(population["tickets"], key=lambda t: ticket_key(t["ticket"]))
    for t in tickets:
        ticket = t["ticket"]
        name = snapshot_name(ticket)
        snap_path = snapshots / f"{name}.json"
        if os.path.islink(snap_path):
            raise ToolError("unsafe_path", "snapshot path is a symlink")

        snapshot = None
        if os.path.lexists(snap_path) and not refetch:
            snapshot = load_valid_snapshot(snap_path, ticket)
            if snapshot is not None:
                private_existing_file(snap_path)
                reused += 1
        if snapshot is None:
            if offline:
                failed.append(failed_record(ticket, "fetch", "offline_missing"))
                continue
            try:
                pacer.ensure_quota()  # #80 追加 2: a live fetch is preceded by the budget check; reuse makes no gh call
                snapshot = fetch_snapshot(
                    ticket, out_path=snap_path, search_repos=search_repos,
                    runner=counting, sleeper=sleep_count, time_func=actual_time,
                )
            except TOOL_ERRORS as e:
                failed.append(failed_record(ticket, "fetch", e.code))
                continue
            private_existing_file(snap_path)
            fetched += 1

        input_data = None
        if costs_dir is not None:
            try:
                input_data = load_cost_input(costs_dir, ticket)
            except TOOL_ERRORS as e:
                failed.append(failed_record(ticket, "cost_input", e.code))
                continue

        repo_config = run_configs.get(ticket_key(ticket)[0], DEFAULT_CONFIG)
        try:
            report = score_ticket(snapshot, input_data, repo_config)
        except TOOL_ERRORS as e:
            failed.append(failed_record(ticket, "score", e.code))
            continue
        reports.append((name, report))
        prs += len(snapshot["prs"])

    failed = sorted({(f["ticket"], f["stage"], f["code"]): f for f in failed}.values(),
                    key=lambda f: (f["ticket"], f["stage"], f["code"]))
    reasons = incomplete_reasons(population, failed)
    window = population["window"]
    closed_at = {t["ticket"]: t["closed_at"] for t in population["tickets"]}
    try:
        table = table_api.build_table(
            [report for _name, report in reports],
            {"from": window["from"], "to": window["to"]},
            closed_at=closed_at,
            incomplete_reasons=reasons,
        )
        table["failed_tickets"] = failed  # driver key (docs/weekly-driver.md); incomplete and incomplete_reasons come from build_table
        md = table_api.render_md(table)
    except Exception as e:
        raise ToolError("table_failed", f"table step failed: {type(e).__name__}") from None
    if reasons:
        md = md.rstrip("\n") + f"\n\n> 不完整：{len(reasons)} 項（見 table.json 的 incomplete_reasons）\n"
    else:
        md = md.rstrip("\n") + "\n"

    exit_code = EXIT_INCOMPLETE if (failed or reasons) else EXIT_OK
    run = {
        "kind": "mcq-weekly-run",
        "schema_version": 1,
        "tool_version": TOOL_VERSION,
        "window": window,
        "repos": search_repos,
        "tickets": len(tickets),
        "fetched": fetched,
        "reused": reused,
        "failed": failed,
        "prs": prs,
        "gh_calls": counting.gh_calls,
        "api_pages": None,  # unknown: fetch uses gh api --paginate (see gh_api_calls)
        "gh_api_calls": counting.gh_api_calls,
        "rate_limit_waits": sleep_count.waits + pacer.quota_pauses,
        "quota_checks": pacer.quota_checks,
        "min_interval": min_interval,
        "min_remaining": min_remaining,
        "exit_code": exit_code,
    }

    publish(work_dir, runs, population, reports, table, md, run)
    return exit_code


def publish(work_dir: Path, runs: Path, population: dict | None, reports, table: dict, md: str, run: dict) -> None:
    """Write everything into a fresh runs/<n>/ (fsync each file, then the directory), then switch out.json atomically.

    population None (collect has no frozen population) means population.json is not written."""
    try:
        run_dir = next_run_dir(runs)
        reports_dir = run_dir / "reports"
        reports_dir.mkdir(mode=0o700)
        os.chmod(reports_dir, 0o700)
        for name, report in reports:
            write_new_file(reports_dir / f"{name}.json", render(report))
        fsync_dir(reports_dir)
        if population is not None:
            write_new_file(run_dir / "population.json", render(population))
        write_new_file(run_dir / "table.json", render(table))
        write_new_file(run_dir / "table.md", md)
        write_new_file(run_dir / "run.json", render(run))
        fsync_dir(run_dir)
    except OSError as e:
        raise ToolError("write_failed", f"cannot write run: {e.strerror}") from None
    replace_atomically(work_dir / "out.json", render({"current": f"runs/{run_dir.name}"}))
