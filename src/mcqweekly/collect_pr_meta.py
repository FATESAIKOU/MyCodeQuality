"""Collect private per-PR metadata for the current published weekly run (#194)."""

import json
import os
import re
import time
from pathlib import Path

from mcqreport.common import ToolError, parse_utc
from mcqweekly.errors import TOOL_ERRORS
from mcqweekly.fsio import fsync_dir, render, write_new_file
from mcqweekly.pacing import Pacer, QuotaStop, RateLimitStop
from mcqweekly.safety import private_location
from mcqweekly.shared import DEFAULT_MIN_INTERVAL, DEFAULT_MIN_REMAINING
from taskquality.fetch import default_runner, invoke_runner
from taskquality.formats import parse_pr_id

PR_META_KIND = "mcq-task-pr-meta"
PR_META_SCHEMA_VERSION = 2


def _publish(path: Path, text: str):
    tmp = path.with_name(path.name + ".tmp")
    try:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        write_new_file(tmp, text)
        os.replace(tmp, path)
    except (*TOOL_ERRORS, OSError):
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    try:
        fsync_dir(path.parent)
    except OSError:
        pass  # The replacement is already published; directory durability is best-effort.


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        raise ToolError("no_run", "cannot read published run or report") from None


def _population(work: Path):
    out = _read(work / "out.json")
    current = out.get("current") if isinstance(out, dict) else None
    if not isinstance(current, str) or not re.fullmatch(r"runs/[0-9]+", current):
        raise ToolError("no_run", "no published run")
    run_dir = work / current
    run = _read(run_dir / "run.json")
    window = run.get("window") if isinstance(run, dict) else None
    if not isinstance(window, dict) or not all(isinstance(window.get(k), str) for k in ("from", "to")):
        raise ToolError("no_run", "run has no window")
    try:
        lo, hi = (parse_utc(window[k], "run window") for k in ("from", "to"))
        if lo >= hi:
            raise ValueError
    except (*TOOL_ERRORS, ValueError):
        raise ToolError("no_run", "invalid run window") from None
    paths = sorted((run_dir / "reports").glob("*.json"))
    if not paths:
        raise ToolError("no_run", "run has no reports")
    population = {}
    for path in paths:
        report = _read(path)
        if not isinstance(report, dict) or not isinstance(report.get("ticket"), str) or not isinstance(report.get("prs"), list):
            raise ToolError("no_run", "invalid report")
        ticket = report["ticket"].lower()
        for row in report["prs"]:
            if not isinstance(row, dict) or "state" not in row:
                raise ToolError("no_run", "invalid report PR")
            if row["state"] != "merged":
                continue
            try:
                repo, number = parse_pr_id(row.get("pr"))
            except TOOL_ERRORS:
                raise ToolError("no_run", "invalid report PR") from None
            key = f"{repo.lower()}#{number}"
            if key in population and population[key] != ticket:
                raise ToolError("duplicate_pr", "PR appears in multiple tickets")
            population[key] = ticket
    return {k: window[k] for k in ("from", "to")}, sorted(population)


def run_collect_pr_meta(work, *, window_from=None, window_to=None, offline=False,
                        min_interval=DEFAULT_MIN_INTERVAL, min_remaining=DEFAULT_MIN_REMAINING,
                        runner=None, sleeper=None, time_func=None, bytes_runner=None):
    work_dir = private_location(work, "--work")
    output = private_location(str(work_dir / "pr-meta.json"), "output")
    window, population = _population(work_dir)
    if (window_from is None) != (window_to is None):
        raise ToolError("bad_window", "--from and --to must be supplied together")
    if window_from is not None:
        try:
            supplied = [parse_utc(v, "window") for v in (window_from, window_to)]
            actual = [parse_utc(window[k], "run window") for k in ("from", "to")]
        except TOOL_ERRORS:
            raise ToolError("bad_window", "invalid window") from None
        if supplied != actual:
            raise ToolError("window_mismatch", "window differs from published run")
    rows = []
    stopped = offline
    pacer = None
    if not offline and population:
        pacer = Pacer(runner or default_runner, bytes_runner, min_interval=min_interval,
                      min_remaining=min_remaining, stop_on_rate_limit=True,
                      time_func=time_func or time.time, sleeper=sleeper or time.sleep)
        try:
            pacer.ensure_quota()
        except (RateLimitStop, QuotaStop):
            stopped = True
    for key in population:
        if stopped:
            break
        repo, number = key.rsplit("#", 1)
        try:
            stdout, _, code = invoke_runner(pacer, ["gh", "api", f"repos/{repo}/pulls/{number}"])
            if code:
                continue
            data = json.loads(stdout)
            if not isinstance(data, dict):
                continue
        except (RateLimitStop, QuotaStop):
            stopped = True
            break
        except (*TOOL_ERRORS, ValueError, TypeError):
            continue
        def count(name):
            value = data.get(name)
            return value if type(value) is int and value >= 0 else None
        base = data.get("base")
        sha = base.get("sha") if isinstance(base, dict) else None
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            sha = None
        rows.append({"pr": key, "additions": count("additions"), "deletions": count("deletions"), "base_sha": sha})
    result = {"kind": PR_META_KIND, "schema_version": PR_META_SCHEMA_VERSION, "window": window, "prs": rows}
    try:
        _publish(output, render(result))
    except (*TOOL_ERRORS, OSError):
        raise ToolError("write_failed", "cannot write pr-meta") from None
    return 0 if len(rows) == len(population) else 3
