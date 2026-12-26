"""Skill-effect measurement (#194 PR-1): pure functions for PR attribution, grouping, ratios and distributions.

Pure functions: no I/O, no clock, no network. The design is docs/design-notes/194-skill-effect.md.
Public API:
- load_roster(roster) -> dict: lowercased repo -> worker, or None for shared (C-2).
- load_cutover(cutover) -> dict: worker -> datetime or None (C-15; skill_from must be UTC ...Z).
- config_digest_count(reports) -> int: how many distinct config_digest values the reports carry (C-7).
- normalize_pr(pr) -> str: "owner/repo#N" with owner/repo lowercased (C-17).
- join_population(reports, arch_tickets, pr_meta) -> (rows, unjoined_prs): merged PRs of the window joined to
  arch-delta and pr-meta (C-17).
- reconcile_tickets(reports) -> None: per-PR sums must match the ticket-level ratios (C-5).
- attribute(rows, repo_index, cutover) -> dict: with, without, shared and unattributed lists (C-2, C-3).
- summarize(rows) -> dict: n, ratios, distributions, null_by_reason (C-4, C-6).

mcqreport does not import taskquality or mcqweekly. SAMPLE_MIN and the nearest-rank helper come from mcqreport.table.
"""

import math
import re

from mcqreport.common import ToolError, parse_utc
from mcqreport.names import TICKET_RE

# 刻意共用 table 的 nearest-rank 與樣本門檻（C-6）；test_C6_dist_has_table_shape 鎖住同形。
from mcqreport.table import SAMPLE_MIN, _nearest_rank

ROSTER_KIND = "mcq-worker-roster-v2"
CUTOVER_KIND = "mcq-skill-cutover-v1"
PR_RE = re.compile(r"([^/#\s]+)/([^/#\s]+)#([0-9]{1,18})")
REPORT_NULL = "report_null"
PR_META_NULL = "pr_meta_null"
RATIO_METRICS = ("first_review_pass", "ci_first_green")
DIST_METRICS = ("arch_delta", "legacy_delta", "diff_lines")


def _req(obj, key, label):
    """A required key of a parsed object; anything else is a bad_shape tool error."""
    if not isinstance(obj, dict) or key not in obj:
        raise ToolError("bad_shape", f"{label} is missing {key!r}")
    return obj[key]


def _number(value):
    """A finite JSON number (not a bool); anything else, including NaN and inf, is None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value if not isinstance(value, float) or math.isfinite(value) else None


def _flag(value):
    """A verdict flag: true, false, or None. Anything else counts as unknown (None)."""
    return value if isinstance(value, bool) else None


def load_roster(roster) -> dict:
    if not isinstance(roster, dict) or roster.get("schema") != ROSTER_KIND or not isinstance(roster.get("workers"), dict):
        raise ToolError("roster_bad_shape", "invalid roster")
    entries = []
    for worker, value in roster["workers"].items():
        if not isinstance(worker, str) or not re.fullmatch(r"w[0-9]+", worker) or not isinstance(value, dict) or not isinstance(value.get("repos"), list):
            raise ToolError("roster_bad_shape", "invalid roster worker")
        entries.extend((repo, worker) for repo in value["repos"])
    shared = roster.get("shared_repos", [])
    if not isinstance(shared, list):
        raise ToolError("roster_bad_shape", "invalid shared repos")
    entries.extend((repo, None) for repo in shared)
    if any(not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repo) for repo, _ in entries):
        raise ToolError("roster_bad_shape", "invalid roster repo")
    owners = {}
    for repo, worker in entries:
        owners.setdefault(repo.lower(), []).append(worker)
    conflicts = [values for values in owners.values() if len(values) > 1]
    if conflicts:
        involved = sorted({w for values in conflicts for w in values if w is not None})
        raise ToolError("roster_conflict", f"roster_conflict workers={involved} count={len(conflicts)}")
    return {repo: values[0] for repo, values in owners.items()}


def load_cutover(cutover) -> dict:
    if not isinstance(cutover, dict) or cutover.get("schema") != CUTOVER_KIND:
        raise ToolError("bad_cutover", f"cutover must have schema {CUTOVER_KIND!r}")
    workers = cutover.get("workers")
    if not isinstance(workers, dict):
        raise ToolError("bad_cutover", "cutover workers must be an object")
    out = {}
    for worker in sorted(workers):
        if not isinstance(worker, str) or not re.fullmatch(r"w[0-9]+", worker):
            raise ToolError("bad_cutover", "invalid cutover worker")
        value = _req(workers[worker], "skill_from", "cutover worker")
        out[worker] = None if value is None else parse_utc(value, f"cutover {worker} skill_from")
    return out


def config_digest_count(reports) -> int:
    """Distinct config_digest values. Each report must carry a non-empty string; repos may differ (C-7)."""
    digests = [r.get("config_digest") if isinstance(r, dict) else None for r in reports]
    if not digests:
        raise ToolError("no_reports", "no taskquality report in the window")
    if any(not isinstance(d, str) or not d for d in digests):
        raise ToolError("config_mismatch", "every taskquality report must carry a non-empty config_digest")
    return len(set(digests))


def normalize_pr(pr) -> str:
    match = PR_RE.fullmatch(pr) if isinstance(pr, str) else None
    if match is None:
        raise ToolError("bad_pr", "pr must look like owner/repo#N")
    owner, repo, number = match.groups()
    return f"{owner.lower()}/{repo.lower()}#{int(number)}"


def _arch_key(ticket, row) -> str:
    """Use a validated full identity when present, otherwise the legacy ticket repo."""
    pr = _req(row, "pr", "arch-delta row")
    if not isinstance(ticket, str) or isinstance(pr, bool) or not isinstance(pr, int):
        raise ToolError("bad_shape", "arch-delta ticket must be a string and pr an integer")
    if "id" in row:
        value = row["id"]
        match = TICKET_RE.fullmatch(value) if isinstance(value, str) else None
        if match is None or int(match.group(3)) != pr:
            raise ToolError("bad_shape", "arch-delta row id must be owner/repo#n matching pr")
        return normalize_pr(value)
    return normalize_pr(f"{ticket.split('#')[0]}#{pr}")


def _merged_population(reports) -> dict:
    population = {}
    for index, report in enumerate(reports):
        ticket = _req(report, "ticket", f"report {index}")
        if not isinstance(ticket, str):
            raise ToolError("bad_shape", "report ticket must be a string")
        ticket = ticket.lower()
        for pr in _req(report, "prs", f"report {index}"):
            if _req(pr, "state", "report pr") != "merged":
                continue
            key = normalize_pr(_req(pr, "pr", "report pr"))
            if key not in population or ticket < population[key][0]:
                population[key] = (ticket, pr, report.get("config_digest"))
    return population


def _arch_rows(arch_tickets, population, report_prs) -> tuple[dict, int]:
    rows = {}
    seen = set()
    unjoined = 0
    for ticket in arch_tickets:
        name = _req(ticket, "ticket", "arch-delta ticket")
        for row in _req(ticket, "prs", "arch-delta ticket"):
            key = _arch_key(name, row)
            identity = (name.lower(), key)
            if identity in seen:
                raise ToolError("duplicate_pr", "the same PR appears twice in arch-delta ticket")
            seen.add(identity)
            if key not in population:
                unjoined += 1
            elif name.lower() == population[key][0]:
                rows[key] = row
            elif (name.lower(), key) not in report_prs:
                unjoined += 1
    return rows, unjoined


def _pr_meta_index(pr_meta, population) -> dict:
    listed = _req(pr_meta, "prs", "pr-meta")
    meta = {normalize_pr(_req(row, "pr", "pr-meta row")): row for row in listed}
    if len(meta) != len(listed) or set(meta) != set(population):
        raise ToolError("population_mismatch", "pr-meta PR keys must equal the merged PR population")
    return meta


def _diff_lines(meta):
    added, removed = _number(meta.get("additions")), _number(meta.get("deletions"))
    return None if added is None or removed is None else added + removed


def _arch_fields(arch_row) -> dict:
    """arch_delta and legacy_delta with their null reasons: no row → no_arch_row, else the PR's status."""
    if arch_row is None:
        return {
            "arch_delta": None, "legacy_delta": None,
            "arch_delta_reason": "no_arch_row", "legacy_delta_reason": "no_arch_row",
        }
    status = arch_row.get("status")
    status = status if isinstance(status, str) and status else "unknown"
    fields = {}
    for metric in ("arch_delta", "legacy_delta"):
        value = _number(arch_row.get(metric))
        fields[metric] = value
        fields[f"{metric}_reason"] = None if value is not None else status
    return fields


def _joined_row(key, pr, arch_row, meta, digest) -> dict:
    merged_at = parse_utc(_req(pr, "merged_at", "report pr"), "report pr merged_at")
    row = {
        "pr": key,
        "merged_at": merged_at,
        "config_digest": digest,
        "first_review_pass": _flag(pr.get("first_review_pass")),
        "ci_first_green": _flag(pr.get("ci_first_green")),
        "repo": key.split("#")[0],
        "diff_lines": _diff_lines(meta),
    }
    row.update(_arch_fields(arch_row))
    return row


def join_population(reports, arch_tickets, pr_meta) -> tuple[list[dict], int]:
    population = _merged_population(reports)
    report_prs = {(report["ticket"].lower(), normalize_pr(pr["pr"]))
                  for report in reports for pr in report["prs"] if pr["state"] == "merged"}
    arch, unjoined = _arch_rows(arch_tickets, population, report_prs)
    meta = _pr_meta_index(pr_meta, population)
    rows = [_joined_row(key, population[key][1], arch.get(key), meta[key], population[key][2]) for key in sorted(population)]
    return rows, unjoined


def _pair(values) -> tuple[int, int]:
    """(num, den) of true/false/None flags: num counts true, den counts non-null."""
    known = [v for v in values if v is not None]
    return sum(1 for v in known if v), len(known)


def reconcile_tickets(reports) -> None:
    for index, report in enumerate(reports):
        prs = _req(report, "prs", f"report {index}")
        merged = [p for p in prs if _req(p, "state", "report pr") == "merged"]
        metrics = report.get("metrics") or {}
        review_level = metrics.get("review_first_pass")
        if isinstance(review_level, dict):
            subset = [_flag(p.get("first_review_pass")) for p in merged if p.get("verdicts") != 0]
            _check_ticket(index, "review_first_pass", subset, review_level)
        ci_level = metrics.get("ci_first_green")
        if isinstance(ci_level, dict):
            subset = [_flag(p.get("ci_first_green")) for p in merged if _flag(p.get("ci_first_green")) is not None]
            _check_ticket(index, "ci_first_green", subset, ci_level)


def _check_ticket(index, name, values, level) -> None:
    if _pair(values) != (level.get("num"), level.get("den")):
        raise ToolError("reconcile_mismatch", f"report {index}: per-PR {name} does not add up to the ticket level")


def attribute(rows, repo_index, cutover) -> dict:
    groups = {"with": [], "without": [], "shared": [], "unattributed": []}
    for row in rows:
        repo = row["repo"]
        if repo not in repo_index:
            groups["unattributed"].append(row)
            continue
        worker = repo_index[repo]
        if worker is None:
            groups["shared"].append(row)
            continue
        if worker not in cutover:
            raise ToolError("cutover_missing", f"no skill_from listed for worker {worker}")
        skill_from = cutover[worker]
        has_skill = skill_from is not None and row["merged_at"] >= skill_from
        groups["with" if has_skill else "without"].append({**row, "worker": worker})
    return groups


def ratio(values) -> dict:
    num, den = _pair(values)
    return {"n": den, "num": num, "den": den, "null_rows": len(values) - den, "sample_sufficient": den >= SAMPLE_MIN}


def dist(values) -> dict:
    known = sorted(v for v in values if v is not None)
    n = len(known)
    sufficient = n >= SAMPLE_MIN
    return {
        "n": n,
        "median": _nearest_rank(known, 1, 2) if sufficient else None,
        "p90": _nearest_rank(known, 9, 10) if sufficient else None,
        "sample_sufficient": sufficient,
    }


def _reason(row, metric):
    if metric in ("arch_delta", "legacy_delta"):
        return row[f"{metric}_reason"]
    return PR_META_NULL if metric == "diff_lines" else REPORT_NULL


def _null_by_reason(rows) -> dict:
    out = {}
    for metric in RATIO_METRICS + DIST_METRICS:
        counts = {}
        for row in rows:
            if row[metric] is None:
                reason = _reason(row, metric)
                counts[reason] = counts.get(reason, 0) + 1
        out[metric] = dict(sorted(counts.items()))
    return out


def summarize(rows) -> dict:
    out = {"n": len(rows), "null_by_reason": _null_by_reason(rows)}
    for metric in RATIO_METRICS:
        out[metric] = ratio([row[metric] for row in rows])
    for metric in DIST_METRICS:
        out[metric] = dist([row[metric] for row in rows])
    return out
