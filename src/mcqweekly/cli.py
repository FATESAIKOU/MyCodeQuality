"""mcq-weekly CLI: `collect` (artifacts → table, #80), `select` (online population), `run` (offline-capable table build).

Exit codes: 0 complete; 2 usage, config, privacy or write error; 3 failed tickets or incomplete population (output still written).
"""

import argparse
import math
import sys
import time
from types import SimpleNamespace

from mcqreport.common import ToolError, parse_utc
from mcqweekly._table import load_table_api
from mcqweekly.collect import run_collect
from mcqweekly.collect_arch_delta import run_collect_arch_delta
from mcqweekly.collect_pr_meta import run_collect_pr_meta
from mcqweekly.collect_callers import run_collect_callers
from mcqweekly.collect_code import (
    DEFAULT_MAX_CANDIDATES_PER_WEEK,
    DEFAULT_MAX_TARGETS_PER_REPO,
    MAX_CANDIDATES_PER_WEEK_CAP,
    MAX_TARGETS_PER_REPO_CAP,
    run_collect_code,
)
from mcqweekly.collect_compliance import run_merge_compliance
from mcqweekly.errors import TOOL_ERRORS
from mcqweekly.fsio import render, replace_atomically
from mcqweekly.pacing import Pacer
from mcqweekly.repos import load_repos
from mcqweekly.run import EXIT_INCOMPLETE, EXIT_OK, run_weekly
from mcqweekly.safety import private_location
from mcqweekly.select import DEFAULT_MAX_TICKETS, MAX_TICKETS_CAP, build_population
from mcqweekly.shared import DEFAULT_MIN_INTERVAL, DEFAULT_MIN_REMAINING
from taskquality.fetch import default_runner

EXIT_TOOL_ERROR = 2


class WeeklyArgumentParser(argparse.ArgumentParser):
    """Argument errors become ToolError so they exit 2 with the one-line stderr format."""

    def error(self, message: str):
        raise ToolError("bad_arguments", message)


def min_interval_value(text: str) -> float:
    """--min-interval: a finite number of seconds, 0 or more (C-1)."""
    try:
        value = float(text)
    except ValueError:
        raise ToolError("bad_arguments", f"--min-interval must be a number of seconds: {text!r}") from None
    if not math.isfinite(value) or value < 0:
        raise ToolError("bad_arguments", "--min-interval must be a finite number of seconds, 0 or more")
    return value


def min_remaining_value(text: str) -> int:
    """--min-remaining: a whole number of core requests, 0 or more (C-1)."""
    try:
        value = int(text)
    except ValueError:
        raise ToolError("bad_arguments", f"--min-remaining must be a whole number: {text!r}") from None
    if value < 0:
        raise ToolError("bad_arguments", "--min-remaining must be 0 or more")
    return value


def add_pacing(parser) -> None:
    parser.add_argument("--min-interval", type=min_interval_value, default=DEFAULT_MIN_INTERVAL,
                        help="seconds between gh calls (default 3, about 20 per minute)")
    parser.add_argument("--min-remaining", type=min_remaining_value, default=DEFAULT_MIN_REMAINING,
                        help="pause until reset when core remaining is below this (default 2500)")


def build_parser() -> argparse.ArgumentParser:
    p = WeeklyArgumentParser(prog="mcq-weekly", description="Weekly quality table driver for closed tickets.")
    sub = p.add_subparsers(dest="cmd", required=True)

    col = sub.add_parser("collect", help="fetch published task artifacts, verify, rescore offline and publish the table (default path)")
    col.add_argument("--repos", required=True, help="repos JSON (kind mcq-weekly-repos)")
    col.add_argument("--from", dest="window_from", required=True, help="window start, UTC YYYY-MM-DDT00:00:00Z (included)")
    col.add_argument("--to", dest="window_to", required=True, help="window end, UTC YYYY-MM-DDT00:00:00Z (excluded)")
    col.add_argument("--work", required=True, help="private work directory (must be outside git worktrees)")
    col.add_argument("--costs", default=None, help="cost-export directory (<owner>__<repo>__<n>.json or .taskquality-input.json)")
    col.add_argument("--offline", action="store_true", help="no gh call at all: use the saved manifest and cached artifacts")
    col.add_argument("--no-missing-check", action="store_true", help="skip the closed-ticket list (no no_artifact reasons)")
    add_pacing(col)

    cc = sub.add_parser("collect-code", help="fetch published code artifacts, verify, and build arch-weekly report")
    cc.add_argument("--repos", required=True, help="repos JSON (kind mcq-weekly-repos)")
    cc.add_argument("--week", required=True, help="target ISO week (YYYY-Www)")
    cc.add_argument("--work", required=True, help="private work directory (must be outside git worktrees)")
    cc.add_argument("--prev", default=None, help="previous week's mcq-arch-weekly JSON (optional)")
    cc.add_argument("--task-table", default=None, help="same-week mcq-weekly-table JSON for combined markdown (optional)")
    cc.add_argument("--collect-only", action="store_true", help="collect, verify, and build artifacts.json without running arch-weekly")
    cc.add_argument("--offline", action="store_true", help="no gh call at all: use the saved manifest and cached artifacts")
    cc.add_argument(
        "--max-candidates-per-week",
        type=int,
        default=DEFAULT_MAX_CANDIDATES_PER_WEEK,
        help=f"per repo target per ISO week, 1..{MAX_CANDIDATES_PER_WEEK_CAP}",
    )
    cc.add_argument(
        "--max-targets-per-repo",
        type=int,
        default=DEFAULT_MAX_TARGETS_PER_REPO,
        help=f"per repo, collect at most N targets by name order (extra targets are skipped, exit 3), 1..{MAX_TARGETS_PER_REPO_CAP}",
    )
    add_pacing(cc)

    cad = sub.add_parser("collect-arch-delta", help="per-ticket code-quality delta (arch and legacy) from the run `collect` published in this --work (#156)")
    cad.add_argument("--work", required=True, help="private work directory of a `collect` run (must be outside git worktrees)")
    cad.add_argument("--formula", required=True, help="frozen constants JSON (kind mcq-arch-delta-formula); keep it outside git worktrees")
    cad.add_argument("--offline", action="store_true", help="no gh call at all: replay the saved GitHub answers and cached artifacts")
    cad.add_argument("--clones", metavar="DIR", help="measure from local git clones under DIR (needs --config): no artifact is listed or downloaded")
    cad.add_argument("--config", metavar="FILE", help="daily config (kind qmetrics-daily-config) naming each repo's clone dir (needs --clones)")
    add_pacing(cad)

    pm = sub.add_parser("collect-pr-meta", help="collect private per-PR metadata from the published run")
    pm.add_argument("--work", required=True)
    pm.add_argument("--from", dest="window_from")
    pm.add_argument("--to", dest="window_to")
    pm.add_argument("--offline", action="store_true")
    add_pacing(pm)

    cl = sub.add_parser("collect-callers", help="read each repo's MCQ caller workflows, check them against the template and policy (drift report, #139)")
    cl.add_argument("--repos", required=True, help="repos JSON (kind mcq-weekly-repos)")
    cl.add_argument("--policy", required=True, help="caller policy JSON (kind mcq-caller-policy); keep it outside git worktrees")
    cl.add_argument("--latest-ref", required=True, help="MCQ release tag or 40-character SHA to compare the pins against (not guessed)")
    cl.add_argument("--work", required=True, help="private work directory (must be outside git worktrees)")
    cl.add_argument("--collect-only", action="store_true", help="collect and write the snapshot only (no drift report, no out.json switch)")
    cl.add_argument("--fail-on", default="warn", choices=["warn", "error"], help="severity that counts as drift (exit 4)")
    cl.add_argument("--max-files-per-repo", type=int, default=20, help="workflow files per repo, 1..50 (more is read_failed)")
    cl.add_argument("--max-bytes", type=int, default=262144, help="bytes per workflow file, 1024..262144 (bigger is too_large)")
    add_pacing(cl)

    sel = sub.add_parser("select", help="query GitHub once and freeze the population of eligible tickets (fallback)")
    sel.add_argument("--repos", required=True, help="repos JSON (kind mcq-weekly-repos)")
    sel.add_argument("--from", dest="window_from", required=True, help="window start, UTC YYYY-MM-DDTHH:MM:SSZ (included)")
    sel.add_argument("--to", dest="window_to", required=True, help="window end, UTC YYYY-MM-DDTHH:MM:SSZ (excluded)")
    sel.add_argument("--as-of", required=True, help="caller's label for the data cut-off (a marker only; gh always reads the current state)")
    sel.add_argument("--max-tickets", type=int, default=DEFAULT_MAX_TICKETS, help=f"per repo, 1..{MAX_TICKETS_CAP}")
    sel.add_argument("--out", required=True, help="population JSON to write (must be outside git worktrees)")
    add_pacing(sel)

    run = sub.add_parser("run", help="build snapshots, reports and the weekly table from a frozen population (fallback)")
    run.add_argument("--population", required=True, help="population JSON written by select")
    run.add_argument("--work", required=True, help="private work directory (must be outside git worktrees)")
    run.add_argument("--costs", default=None, help="cost-export directory with <owner>__<repo>__<n>.json inputs (optional)")
    run.add_argument("--configs", default=None, help="per-repo taskquality-config JSON (kind mcq-weekly-run-configs, optional)")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--refetch", action="store_true", help="re-fetch snapshots instead of reusing them")
    mode.add_argument("--offline", action="store_true", help="never call gh; missing snapshots become failed tickets")
    add_pacing(run)

    mc = sub.add_parser("merge-compliance", help="collect and report weekly merge compliance using an external rules repo (#222)")
    mc.add_argument("--repos", required=True, help="repos JSON (kind mcq-weekly-repos)")
    mc.add_argument("--rules-repo", dest="rules_repo", required=True, help="local non-shallow read-only clone of the rules repo")
    mc.add_argument("--from", dest="window_from", required=True, help="window start, UTC YYYY-MM-DDTHH:MM:SSZ (included)")
    mc.add_argument("--to", dest="window_to", required=True, help="window end, UTC YYYY-MM-DDTHH:MM:SSZ (excluded)")
    mc.add_argument("--work", required=True, help="private work directory (must be outside git worktrees)")
    mc.add_argument("--config", default=None, help="caller exclusion config JSON (optional)")
    mc.add_argument("--owner-approvals", dest="owner_approvals", default=None, help="owner approvals JSON (optional)")
    mc.add_argument("--offline", action="store_true", help="no gh call at all: replay the saved input snapshot")
    add_pacing(mc)
    return p


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def _sleeper(deps):
    return deps.sleeper if deps.sleeper is not None else time.sleep


def cmd_collect(args, deps) -> int:
    table_api = deps.table_api if deps.table_api is not None else load_table_api()
    code = run_collect(
        args.repos, args.window_from, args.window_to, args.work, args.costs,
        offline=args.offline, missing_check=not args.no_missing_check,
        min_interval=args.min_interval, min_remaining=args.min_remaining,
        table_api=table_api, runner=deps.runner, bytes_runner=deps.bytes_runner,
        sleeper=deps.sleeper, time_func=deps.time_func,
    )
    sys.stderr.write(f"mcq-weekly: collect exit={code}\n")
    return code


def cmd_collect_code(args, deps) -> int:
    code = run_collect_code(
        args.repos, args.week, args.work,
        prev_path=args.prev, task_table_path=args.task_table,
        collect_only=args.collect_only, offline=args.offline,
        max_candidates_per_week=args.max_candidates_per_week,
        max_targets_per_repo=args.max_targets_per_repo,
        min_interval=args.min_interval, min_remaining=args.min_remaining,
        runner=deps.runner, bytes_runner=deps.bytes_runner,
        sleeper=deps.sleeper, time_func=deps.time_func,
    )
    sys.stderr.write(f"mcq-weekly: collect-code exit={code}\n")
    return code


def cmd_collect_arch_delta(args, deps) -> int:
    code = run_collect_arch_delta(
        args.work, args.formula, offline=args.offline, clones=args.clones, config=args.config,
        min_interval=args.min_interval, min_remaining=args.min_remaining,
        runner=deps.runner, bytes_runner=deps.bytes_runner,
        sleeper=deps.sleeper, time_func=deps.time_func,
    )
    sys.stderr.write(f"mcq-weekly: collect-arch-delta exit={code}\n")
    return code


def cmd_collect_pr_meta(args, deps) -> int:
    code = run_collect_pr_meta(args.work, window_from=args.window_from, window_to=args.window_to,
                               offline=args.offline, min_interval=args.min_interval, min_remaining=args.min_remaining,
                               runner=deps.runner, bytes_runner=deps.bytes_runner, sleeper=deps.sleeper, time_func=deps.time_func)
    sys.stderr.write(f"mcq-weekly: collect-pr-meta exit={code}\n")
    return code


def cmd_collect_callers(args, deps) -> int:
    code = run_collect_callers(
        args.repos, args.policy, args.latest_ref, args.work,
        collect_only=args.collect_only, fail_on=args.fail_on,
        max_files_per_repo=args.max_files_per_repo, max_bytes=args.max_bytes,
        min_interval=args.min_interval, min_remaining=args.min_remaining,
        runner=deps.runner, bytes_runner=deps.bytes_runner,
        sleeper=deps.sleeper, time_func=deps.time_func,
    )
    sys.stderr.write(f"mcq-weekly: collect-callers exit={code}\n")
    return code


def cmd_select(args, deps) -> int:
    lo = parse_utc(args.window_from, "--from")
    hi = parse_utc(args.window_to, "--to")
    if not lo < hi:
        raise ToolError("bad_window", "--from must be before --to")
    parse_utc(args.as_of, "--as-of")
    if not 1 <= args.max_tickets <= MAX_TICKETS_CAP:
        raise ToolError("bad_arguments", f"--max-tickets must be 1..{MAX_TICKETS_CAP}")
    repos = load_repos(args.repos)
    out = private_location(args.out, "--out")
    time_func = deps.time_func if deps.time_func is not None else time.time
    pacer = Pacer(deps.runner if deps.runner is not None else default_runner, None,
                  min_interval=args.min_interval, min_remaining=args.min_remaining,
                  time_func=time_func, sleeper=_sleeper(deps))
    population = build_population(
        repos, lo, hi, args.as_of, args.max_tickets,
        runner=pacer, sleeper=deps.sleeper, time_func=deps.time_func, ensure_quota=pacer.ensure_quota,
    )
    replace_atomically(out, render(population))
    truncated = sum(1 for r in population["repos"] if r["status"] == "truncated")
    failed = sum(1 for r in population["repos"] if r["status"] == "list_failed")
    sys.stderr.write(
        f"mcq-weekly: select repos={len(repos)} tickets={len(population['tickets'])} "
        f"truncated={truncated} list_failed={failed}\n"
    )
    return EXIT_INCOMPLETE if truncated or failed else EXIT_OK


def cmd_run(args, deps) -> int:
    table_api = deps.table_api if deps.table_api is not None else load_table_api()
    code = run_weekly(
        args.population, args.work, args.costs,
        refetch=args.refetch, offline=args.offline, table_api=table_api,
        runner=deps.runner, sleeper=deps.sleeper, time_func=deps.time_func,
        min_interval=args.min_interval, min_remaining=args.min_remaining,
        configs_path=args.configs,
    )
    sys.stderr.write(f"mcq-weekly: run exit={code}\n")
    return code


def cmd_merge_compliance(args, deps) -> int:
    code, report = run_merge_compliance(
        args.repos,
        args.rules_repo,
        args.window_from,
        args.window_to,
        args.work,
        config_path=args.config,
        owner_approvals_path=args.owner_approvals,
        offline=args.offline,
        min_interval=args.min_interval,
        min_remaining=args.min_remaining,
        runner=deps.runner,
        sleeper=deps.sleeper,
        time_func=deps.time_func,
    )
    if report is None:
        sys.stderr.write(f"mcq-weekly: merge-compliance rate_limited exit={code}\n")
    else:
        s = report["summary"]
        sys.stderr.write(
            f"mcq-weekly: merge-compliance total={s['total_merged']} "
            f"population={s['population']} non_compliant={s['non_compliant']} "
            f"exempt={s['exempt_total']} excluded={s['excluded_total']} "
            f"unverified={s['unverified_total']} complete={str(report['complete']).lower()} "
            f"exit={code}\n"
        )
    return code


def main(argv=None, *, runner=None, sleeper=None, time_func=None, table_api=None, bytes_runner=None) -> int:
    """Injection points (tests and callers): gh runner (and its run_bytes), sleeper, clock, table API."""
    deps = SimpleNamespace(runner=runner, sleeper=sleeper, time_func=time_func, table_api=table_api, bytes_runner=bytes_runner)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        if args.cmd == "collect":
            return cmd_collect(args, deps)
        if args.cmd == "collect-code":
            return cmd_collect_code(args, deps)
        if args.cmd == "collect-arch-delta":
            return cmd_collect_arch_delta(args, deps)
        if args.cmd == "collect-pr-meta":
            return cmd_collect_pr_meta(args, deps)
        if args.cmd == "collect-callers":
            return cmd_collect_callers(args, deps)
        if args.cmd == "select":
            return cmd_select(args, deps)
        if args.cmd == "merge-compliance":
            return cmd_merge_compliance(args, deps)
        return cmd_run(args, deps)
    except TOOL_ERRORS as e:
        sys.stderr.write(f"mcq-weekly: error {e.code}: {_one_line(e.message)}\n")
        return EXIT_TOOL_ERROR
    except Exception as e:
        sys.stderr.write(f"mcq-weekly: error internal_error: {type(e).__name__}\n")
        return EXIT_TOOL_ERROR
