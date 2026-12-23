"""mcq-report CLI: `mcq-report index`, `mcq-report name {code,task}`, `mcq-report select`, `mcq-report table`, `mcq-report compare`,
`mcq-report arch-weekly`, `mcq-report drift`, `mcq-report skill-effect`.

Stdlib only. Does not import qmetrics or taskquality, and does not read the clock: times come from --now and friends.
"""

import argparse
import json
import os
import re
import sys

from mcqreport.arch_weekly import (
    build_arch_weekly,
    load_manifest,
    load_prev_report,
    load_repos,
    load_task_table,
    parse_iso_week,
    render_md as render_arch_md,
)
from mcqreport.common import ToolError, parse_utc, read_json_file, render_json
from mcqreport.compare import compare_tables, render_md as render_compare_md
from mcqreport.drift import build_drift, exit_code as drift_exit_code, render_md as render_drift_md
from mcqreport.drift_policy import read_policy
from mcqreport.index import build_index
from mcqreport.names import code_name, task_name
from mcqreport.private_path import private_location
from mcqreport.selection import EVENTS, select_tickets, summary_text
from mcqreport import skill_effect_cli
from mcqreport.table import REPORT_SCHEMA_VERSION, build_table, render_md
from mcqreport.wfparse import MAX_BYTES as TEMPLATE_MAX_BYTES

EXIT_OK = 0
EXIT_TOOL_ERROR = 2


class MCQArgumentParser(argparse.ArgumentParser):
    """Argument errors become ToolError so they exit with code 2 like every other tool error."""

    def error(self, message: str):
        raise ToolError("bad_arguments", message)


def build_parser() -> argparse.ArgumentParser:
    p = MCQArgumentParser(prog="mcq-report", description="Artifact index, names, and ticket selection for periodic quality reports.")
    sub = p.add_subparsers(dest="cmd", required=True)

    # index
    ix = sub.add_parser("index", help="write index.json for one artifact")
    ix.add_argument("--report", required=True, choices=["code", "task"])
    ix.add_argument("--repo", required=True, help="OWNER/REPO the artifact belongs to")
    ix.add_argument("--qmetrics-ref", required=True)
    ix.add_argument("--python-version", required=True)
    ix.add_argument("--rev", default=None, help="code: commit SHA")
    ix.add_argument("--target", default=None, help="code: target path")
    ix.add_argument("--ticket", default=None, help="task: OWNER/REPO#N")
    ix.add_argument("--search-repo", action="append", default=[], help="task: repo searched by fetch (repeatable)")
    ix.add_argument("--file", action="append", required=True, help="file to list in the index (repeatable)")
    ix.add_argument("--out", required=True, help="output path for index.json")

    # name
    nm = sub.add_parser("name", help="print the artifact name")
    nm_sub = nm.add_subparsers(dest="kind", required=True)

    nc = nm_sub.add_parser("code", help="code report name")
    nc.add_argument("--repo", required=True)
    nc.add_argument("--target", required=True)
    nc.add_argument("--committed-at", required=True, help="committer date of the commit, UTC YYYY-MM-DDTHH:MM:SSZ")
    nc.add_argument("--rev", required=True)

    nt = nm_sub.add_parser("task", help="task report name")
    nt.add_argument("--ticket", required=True, help="OWNER/REPO#N")
    nt.add_argument("--closed-at", required=True, help="ticket closedAt, UTC")
    nt.add_argument("--run-at", required=True, help="time this run computes the name (UTC)")
    nt.add_argument("--report", required=True, help="taskquality-report.json (status and missing are read from it)")
    nt.add_argument("--snapshot", required=True, help="taskquality-snapshot.json (its bytes are hashed)")
    nt.add_argument("--settle-days", type=int, default=2)

    # select
    sl = sub.add_parser("select", help="choose tickets for the task-quality workflow")
    sl.add_argument("--event", required=True, choices=list(EVENTS))
    sl.add_argument("--repo", required=True, help="OWNER/REPO of the calling repository")
    sl.add_argument("--now", required=True, help="current time, UTC (from the workflow; this command never reads the clock)")
    sl.add_argument("--backfill-days", type=int, default=7)
    sl.add_argument("--max-tickets", type=int, default=20)
    sl.add_argument("--gh-issues", default=None, help="schedule: gh issue list JSON; issues: gh issue view JSON")
    sl.add_argument("--gh-artifacts", default=None, help="gh api --paginate --slurp artifacts JSON (schedule and issues)")
    sl.add_argument("--tickets", default=None, help="workflow_dispatch: space-separated ticket numbers")
    sl.add_argument("--summary", default=None, help="write the job summary text here (default: stderr)")

    # table
    tb = sub.add_parser("table", help="weekly table from a directory of taskquality reports")
    tb.add_argument("--reports", required=True, help="directory of taskquality-report *.json (one per ticket)")
    tb.add_argument("--from", dest="window_from", required=True, help="window start, UTC (written to the output only)")
    tb.add_argument("--to", dest="window_to", required=True, help="window end, UTC (written to the output only)")
    tb.add_argument("--costs", default=None, help="cost export directory (not supported yet)")
    tb.add_argument("--population", default=None, help="mcq-weekly-population JSON: closed_at per ticket")
    tb.add_argument("--arch-delta", default=None, help="mcq-task-arch-delta JSON (collect-arch-delta): adds code_quality per row; its window must equal --from/--to")
    tb.add_argument("--out", required=True, help="output table JSON")
    tb.add_argument("--md", default=None, help="output Markdown table")
    # compare
    cp = sub.add_parser("compare", help="compare two mcq-weekly-table files (before, after)")
    cp.add_argument("before", help="mcq-weekly-table JSON for the earlier window")
    cp.add_argument("after", help="mcq-weekly-table JSON for the later window")
    cp.add_argument("--out", required=True, help="output path for compare JSON")
    cp.add_argument("--md", default=None, help="optional human-readable Markdown table")

    # skill-effect
    se_ = sub.add_parser("skill-effect", help="skill effect: PR quality with and without a skill (#194); private inputs stay outside git worktrees")
    se_.add_argument("--reports", required=True, help="directory of taskquality-report *.json (one per ticket)")
    se_.add_argument("--arch-delta", required=True, help="mcq-task-arch-delta JSON (collect-arch-delta); its window must equal --from/--to")
    se_.add_argument("--pr-meta", required=True, help="mcq-task-pr-meta JSON (private: PR metadata); its window must equal --from/--to")
    se_.add_argument("--roster", required=True, help="mcq-worker-roster-v2 JSON (private: repos per worker)")
    se_.add_argument("--cutover", required=True, help="mcq-skill-cutover-v1 JSON (private: skill_from per worker)")
    se_.add_argument("--from", dest="window_from", required=True, help="window start, UTC (written to the output only)")
    se_.add_argument("--to", dest="window_to", required=True, help="window end, UTC (written to the output only)")
    se_.add_argument("--out", required=True, help="output path for mcq-skill-effect JSON (must be outside git worktrees)")
    se_.add_argument("--md", default=None, help="optional Markdown report (must be outside git worktrees)")

    # arch-weekly
    aw = sub.add_parser("arch-weekly", help="weekly architecture score report from code artifacts")
    aw.add_argument("--repos", required=True, help="mcq-weekly-repos JSON file")
    aw.add_argument("--week", required=True, help="target ISO week (YYYY-Www)")
    aw.add_argument("--artifacts", required=True, help="directory of unpacked code artifacts with artifacts.json")
    aw.add_argument("--out", required=True, help="output path for mcq-arch-weekly JSON")
    aw.add_argument("--prev", default=None, help="optional previous ISO week mcq-arch-weekly JSON")
    aw.add_argument("--md", default=None, help="optional Markdown report output path")
    aw.add_argument("--task-table", default=None, help="optional mcq-weekly-table JSON to juxtapose in Markdown")

    # drift
    dr = sub.add_parser("drift", help="caller workflow drift report from a snapshot directory (offline; never reads the network)")
    dr.add_argument("--snapshot", required=True, help="snapshot directory written by collect-callers (snapshot.json and files/)")
    dr.add_argument("--policy", required=True, help="mcq-caller-policy JSON file")
    dr.add_argument("--out", required=True, help="output path for mcq-caller-drift JSON (must be outside git worktrees)")
    dr.add_argument("--md", default=None, help="optional Markdown report (must be outside git worktrees)")
    dr.add_argument("--template", default=None, help="override the template caller (default: the one in the snapshot)")
    dr.add_argument("--fail-on", default="warn", choices=["warn", "error"], help="severity that counts as drift (exit 4)")

    return p


def _one_line(text: str) -> str:
    """Tool errors are one stderr line: escape control characters."""
    return re.sub(r"[\x00-\x1f\x7f]", lambda m: repr(m.group())[1:-1], text)


def _run_index(args) -> int:
    index = build_index(
        args.report,
        repo=args.repo,
        qmetrics_ref=args.qmetrics_ref,
        python_version=args.python_version,
        file_paths=args.file,
        rev=args.rev,
        target=args.target,
        ticket=args.ticket,
        search_repos=args.search_repo or None,
    )
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_json(index))
    return EXIT_OK


def _run_name(args) -> int:
    if args.kind == "code":
        name = code_name(args.repo, args.target, args.committed_at, args.rev)
    else:
        report = read_json_file(args.report, "report")
        if not isinstance(report, dict) or not isinstance(report.get("status"), str):
            raise ToolError("bad_report", "report needs a string status")
        missing = report.get("missing", [])
        if not isinstance(missing, list):
            raise ToolError("bad_report", "report missing must be a list")
        reasons = [m.get("reason") for m in missing if isinstance(m, dict)]
        with open(args.snapshot, "rb") as fh:
            snapshot = fh.read()
        name = task_name(args.ticket, args.closed_at, args.run_at, report["status"], reasons, snapshot, args.settle_days)
    sys.stdout.write(name + "\n")
    return EXIT_OK


def _read_required(path, label):
    if path is None:
        raise ToolError("bad_arguments", f"{label} is required for this event")
    return read_json_file(path, label)


def _run_select(args) -> int:
    gh_issues = gh_artifacts = None
    if args.event != "workflow_dispatch":
        gh_issues = _read_required(args.gh_issues, "gh-issues")
        gh_artifacts = _read_required(args.gh_artifacts, "gh-artifacts")
    result = select_tickets(
        args.event,
        repo=args.repo,
        now=args.now,
        gh_issues=gh_issues,
        gh_artifacts=gh_artifacts,
        tickets=args.tickets,
        backfill_days=args.backfill_days,
        max_tickets=args.max_tickets,
    )
    sys.stdout.write(json.dumps(result, sort_keys=True, allow_nan=False) + "\n")
    text = summary_text(args.event, result, args.max_tickets)
    if args.summary:
        with open(args.summary, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    else:
        sys.stderr.write(text)
    return EXIT_OK


def _load_reports(directory, private_labels=False):
    """Every *.json in the directory: a taskquality-report, one per ticket. Sorted by file name."""
    if not os.path.isdir(directory):
        raise ToolError("bad_reports_dir", "reports directory unavailable" if private_labels else f"not a directory: {directory}")
    reports, seen = [], set()
    for name in sorted(os.listdir(directory)):
        path = os.path.join(directory, name)
        if not name.endswith(".json") or not os.path.isfile(path):
            continue
        label = "report" if private_labels else name
        report = read_json_file(path, label)
        if not isinstance(report, dict) or report.get("kind") != "taskquality-report":
            raise ToolError("bad_report", f"{label} is not a taskquality-report")
        version = report.get("schema_version")
        if type(version) is not int or version != REPORT_SCHEMA_VERSION:
            raise ToolError("bad_schema_version", f"{label} schema_version must be {REPORT_SCHEMA_VERSION}" if private_labels else f"{name} schema_version {version!r} must be {REPORT_SCHEMA_VERSION}")
        ticket = report.get("ticket")
        if not isinstance(ticket, str):
            raise ToolError("bad_report", f"{label} needs a string ticket")
        if ticket.lower() in seen:
            raise ToolError("duplicate_ticket", "more than one report for ticket")
        seen.add(ticket.lower())
        reports.append(report)
    return reports


def _load_population(path):
    """closed_at per ticket from an mcq-weekly-population file. Other fields are not read here."""
    population = read_json_file(path, "population")
    if not isinstance(population, dict) or population.get("kind") != "mcq-weekly-population":
        raise ToolError("bad_population", "population is not an mcq-weekly-population")
    tickets = population.get("tickets")
    if not isinstance(tickets, list):
        raise ToolError("bad_population", "population tickets must be a list")
    closed = {}
    for item in tickets:
        if not isinstance(item, dict) or not isinstance(item.get("ticket"), str):
            raise ToolError("bad_population", "each population ticket needs a string ticket")
        value = item.get("closed_at")
        if value is not None:
            parse_utc(value, "closed_at")
        closed[item["ticket"]] = value
    return closed


def _run_table(args) -> int:
    if args.costs is not None:
        raise ToolError("not_supported", "--costs is not supported yet")
    parse_utc(args.window_from, "--from")
    parse_utc(args.window_to, "--to")
    window = {"from": args.window_from, "to": args.window_to}
    reports = _load_reports(args.reports)
    closed_at = _load_population(args.population) if args.population is not None else None
    # build_table checks the arch-delta window before anything is written (C-8: a wrong week writes no file)
    arch_delta = read_json_file(args.arch_delta, "arch-delta") if args.arch_delta is not None else None
    table = build_table(reports, window, closed_at=closed_at, arch_delta=arch_delta)
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_json(table))
    if args.md is not None:
        with open(args.md, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_md(table))
    return EXIT_OK


def _run_compare(args) -> int:
    out = compare_tables(read_json_file(args.before, "before"), read_json_file(args.after, "after"))
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_json(out))
    if args.md:
        with open(args.md, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_compare_md(out))
    return EXIT_OK


def _run_skill_effect(args) -> int:
    """The inputs are private, so every error that leaves this path has a fixed label (C-14)."""
    try:
        skill_effect_cli.check_private_paths(args)
        reports = _load_reports(args.reports, private_labels=True)
        skill_effect_cli.write_outputs(args, reports)
    except ToolError as e:
        if e.code == "bad_time":
            raise ToolError(e.code, "invalid timestamp") from None
        raise
    except OSError:
        raise ToolError("unreadable", "file error") from None
    except (ValueError, OverflowError, RecursionError):
        raise ToolError("bad_input", "invalid input") from None
    return EXIT_OK


def _run_arch_weekly(args) -> int:
    window = parse_iso_week(args.week)
    repos = load_repos(args.repos)
    entries = load_manifest(args.artifacts)
    prev_report = load_prev_report(args.prev, window["prev_iso_week"]) if args.prev is not None else None
    task_table = load_task_table(args.task_table) if args.task_table is not None else None
    report = build_arch_weekly(repos, entries, window, prev_report=prev_report)
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_json(report))
    if args.md is not None:
        with open(args.md, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_arch_md(report, task_table=task_table))
    return EXIT_OK


def _read_template(path: str) -> bytes:
    try:
        with open(path, "rb") as fh:
            data = fh.read(TEMPLATE_MAX_BYTES + 1)
    except OSError as e:
        raise ToolError("unreadable", f"template: {e.strerror}") from None
    if len(data) > TEMPLATE_MAX_BYTES:
        raise ToolError("bad_template", "template is larger than the workflow byte limit")
    return data


def _write_text(path: str, text: str) -> None:
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    except OSError as e:
        raise ToolError("write_failed", f"{path}: {e.strerror}") from None


def _run_drift(args) -> int:
    """Both output paths are checked before anything is read or written (design #139 H-C, C-33)."""
    private_location(args.out, "--out")
    if args.md is not None:
        private_location(args.md, "--md")
    policy, policy_sha = read_policy(args.policy)
    template = _read_template(args.template) if args.template is not None else None
    report = build_drift(args.snapshot, policy, policy_sha256=policy_sha, template_bytes=template, fail_on=args.fail_on)
    _write_text(args.out, render_json(report))
    if args.md is not None:
        _write_text(args.md, render_drift_md(report))
    return drift_exit_code(report)


def main(argv=None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        if args.cmd == "index":
            return _run_index(args)
        if args.cmd == "name":
            return _run_name(args)
        if args.cmd == "table":
            return _run_table(args)
        if args.cmd == "compare":
            return _run_compare(args)
        if args.cmd == "arch-weekly":
            return _run_arch_weekly(args)
        if args.cmd == "drift":
            return _run_drift(args)
        if args.cmd == "skill-effect":
            return _run_skill_effect(args)
        return _run_select(args)
    except ToolError as e:
        sys.stderr.write(f"mcq-report: error {e.code}: {_one_line(e.message)}\n")
        return EXIT_TOOL_ERROR
    except OSError as e:
        sys.stderr.write(f"mcq-report: error unreadable: {_one_line(str(e))}\n")
        return EXIT_TOOL_ERROR
    except (ValueError, OverflowError, RecursionError) as e:
        # Last line of defence for input that slips past the explicit checks: still one line, still exit 2.
        sys.stderr.write(f"mcq-report: error bad_input: {_one_line(str(e))}\n")
        return EXIT_TOOL_ERROR


if __name__ == "__main__":
    sys.exit(main())
