"""Weekly table (`mcq-weekly-table`, N10b): one row per ticket from taskquality reports, a summary, and flags.

Pure functions: no I/O and no clock. `mcq-report table` reads and validates the files; this module only computes.
Public API:
- build_table(reports, window, closed_at=None, incomplete_reasons=None, arch_delta=None) -> dict: the table as a plain dict
  (render_json-ready). arch_delta is the parsed mcq-task-arch-delta dict (#156 PR-3), checked here; None keeps the old table.
- render_md(table) -> str: the human-readable Markdown table.
"""

import json
import math
from decimal import ROUND_HALF_UP, Decimal

from mcqreport import __version__ as TOOL_VERSION
from mcqreport.common import ToolError, parse_utc
from mcqreport.names import TICKET_RE

KIND = "mcq-weekly-table"
SCHEMA_VERSION = 2
# Accepted input: a taskquality-report with this schema_version (D-13/D-14). A contract constant, not an
# import: mcqreport does not import taskquality. tests/ pin it to taskquality.SCHEMA_VERSION.
REPORT_SCHEMA_VERSION = 2
# Accepted --arch-delta input (#156 PR-3, design §5.3): the file mcq-weekly collect-arch-delta writes. Contract
# constants again (mcqreport does not import mcqweekly); tests/ pin them to mcqweekly.collect_arch_delta.
ARCH_DELTA_KIND = "mcq-task-arch-delta"
ARCH_DELTA_SCHEMA_VERSION = 1
ARCH_DELTA_KEYS = frozenset({"kind", "schema_version", "window", "formula", "qmetrics", "summary", "tickets"})
CODE_QUALITY_KEYS = frozenset({"delta", "legacy_delta", "arch_delta", "arch_status"})
# decimal places of each summed column (design §5.4): delta is written at 2, the two components at 4
CODE_QUALITY_SUM_PLACES = {"code_quality_delta": 2, "arch_delta_sum": 4, "legacy_delta_sum": 4}
SAMPLE_MIN = 20
WEEK_SECONDS = 7 * 86400
DASH = "—"

TOKEN_KEYS = [
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "cost_micro_usd",
]

# count columns: summary = sum of non-null rows, plus <name>_null_rows
COUNT_FIELDS = [
    "prs_merged",
    "review_rounds",
    "fix_rounds",
    "unreviewed_merged_prs",
    "prs_without_ci",
    "unparsed_verdict_lines",
    "post_merge_verdicts",
    "first_review_head_stale_prs",
    "fix_prs_within_7d",
    # #101 PR-2: CI cost counters; missing (old report) stays null, never 0
    "ci_runner_seconds",
    "ci_billable_minutes",
    "ci_jobs_incomplete",
]
# #101 PR-2: the three CI cost metrics are non-negative integers or null (bools/strings/floats/negatives -> null)
COST_FIELDS = ["ci_runner_seconds", "ci_billable_minutes", "ci_jobs_incomplete"]
# ratio columns: summary = {num, den, null_rows, sample_sufficient}
RATIO_FIELDS = ["review_first_pass", "ci_first_green"]
# distribution columns: summary = {n, median, p90, sample_sufficient}
DIST_FIELDS = ["review_rounds", "cycle_seconds"]

# report metrics copied one-to-one into the row (a missing key stays null, never 0)
METRIC_FIELDS = [
    "prs_merged",
    "fix_rounds",
    "review_first_pass",
    "ci_first_green",
    "unreviewed_merged_prs",
    "prs_without_ci",
    "unparsed_verdict_lines",
    "post_merge_verdicts",
    "first_review_head_stale_prs",
    "cycle_seconds",
    # #101 PR-2: copied from the report; a missing key is null
    "ci_runner_seconds",
    "ci_billable_minutes",
    "ci_jobs_incomplete",
]


def _number_or_none(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _cost_or_none(value):
    """#101 cost fields are non-negative integers or null: bools, other non-ints and negatives -> null."""
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return None
    return value


def _ratio_or_none(value):
    if not isinstance(value, dict):
        return None
    num, den = _number_or_none(value.get("num")), _number_or_none(value.get("den"))
    return None if num is None or den is None else {"num": num, "den": den}


def _fix_prs_within_7d(prs):
    """Merged PRs whose merged_at is after the earliest merged_at and at most 7 days after it (inclusive).

    No merged PR -> None.
    """
    merged_at = []
    for p in prs:
        if p.get("state") == "merged":
            merged_at.append(parse_utc(p.get("merged_at"), f"prs[{p.get('pr')}].merged_at"))
    if not merged_at:
        return None
    earliest = min(merged_at)
    return sum(1 for t in merged_at if 0 < (t - earliest).total_seconds() <= WEEK_SECONDS)


def _review_rounds(prs):
    """Sum of verdicts over merged PRs. Any null verdicts -> None; no merged PR -> None."""
    merged = [p for p in prs if p.get("state") == "merged"]
    if not merged:
        return None
    counts = [_number_or_none(p.get("verdicts")) for p in merged]
    return None if any(c is None for c in counts) else sum(counts)


def _merged_prs(prs, count):
    if not isinstance(prs, list) or type(count) is not int:
        return None
    ids = []
    for pr in prs:
        state = pr.get("state")
        if state not in ("merged", "open", "closed_unmerged"):
            return None
        if state == "merged":
            identity = pr.get("pr")
            if not isinstance(identity, str) or not TICKET_RE.fullmatch(identity):
                return None
            ids.append(identity)
    if len(ids) != count or len({identity.lower() for identity in ids}) != len(ids):
        return None
    return ids


def _row(report, closed_at):
    metrics = report.get("metrics") or {}
    prs = report.get("prs")
    usage = report.get("usage")
    row = {
        "ticket": report["ticket"],
        "status": report.get("status"),
        "tool_version": report.get("tool_version"),
        "config_digest": report.get("config_digest"),
        "closed_at": closed_at,
    }
    # #101 r5: the three CI cost fields describe one completion state; if any of them is present but
    # invalid (bool/non-int/negative), the whole row's cost is unknown, so all three are null. A missing
    # key (an old report with none of the three) keeps the old behaviour: three nulls.
    costs = {key: _cost_or_none(metrics.get(key)) for key in COST_FIELDS}
    if any(metrics.get(key) is not None and costs[key] is None for key in COST_FIELDS):
        costs = dict.fromkeys(COST_FIELDS)
    for key in METRIC_FIELDS:
        value = metrics.get(key)
        row[key] = costs[key] if key in COST_FIELDS else value
    if isinstance(prs, list):
        row["review_rounds"] = _review_rounds(prs)
        row["fix_prs_within_7d"] = _fix_prs_within_7d(prs)
    else:
        row["review_rounds"] = None
        row["fix_prs_within_7d"] = None
    row["fix_rounds"] = _number_or_none(metrics.get("fix_rounds"))
    row["review_first_pass"] = _ratio_or_none(metrics.get("review_first_pass"))
    row["ci_first_green"] = _ratio_or_none(metrics.get("ci_first_green"))
    row["usage"] = usage.get("by_role_model") if isinstance(usage, dict) else None
    merged_prs = _merged_prs(prs, metrics.get("prs_merged"))
    if merged_prs is not None:
        row["merged_prs"] = merged_prs
    return row


def _sum_or_none(values):
    """Sum of non-null values. None when all rows are null (or there are no rows)."""
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _summarize_counts(rows):
    out = {}
    for key in COUNT_FIELDS:
        vals = [r[key] for r in rows]
        out[key] = sum(v for v in vals if v is not None)
        out[key + "_null_rows"] = sum(1 for v in vals if v is None)
    return out


def _summarize_ratio(rows, key):
    vals = [r[key] for r in rows]
    num = sum(v["num"] for v in vals if v is not None)
    den = sum(v["den"] for v in vals if v is not None)
    return {
        "num": num,
        "den": den,
        "null_rows": sum(1 for v in vals if v is None),
        "sample_sufficient": den >= SAMPLE_MIN,
    }


def _nearest_rank(sorted_vals, p_num, p_den):
    """Nearest-rank percentile with integer arithmetic: the ceil(p*n)-th smallest value (1-based)."""
    n = len(sorted_vals)
    idx = -((-p_num * n) // p_den)  # ceil(p_num * n / p_den)
    return sorted_vals[idx - 1]


def _summarize_dist(rows, key):
    vals = sorted(r[key] for r in rows if r[key] is not None)
    n = len(vals)
    sufficient = n >= SAMPLE_MIN
    return {
        "n": n,
        "median": _nearest_rank(vals, 1, 2) if sufficient else None,
        "p90": _nearest_rank(vals, 9, 10) if sufficient else None,
        "sample_sufficient": sufficient,
    }


def _summarize_usage(rows):
    """Add by_role_model entries of all rows per (role, provider, model). None if no row has usage."""
    groups = {}
    any_usage = False
    for r in rows:
        if r["usage"] is None:
            continue
        any_usage = True
        for e in r["usage"]:
            groups.setdefault((e["role"], e["provider"], e["model"]), []).append(e)
    if not any_usage:
        return None
    out = []
    for role, provider, model in sorted(groups):
        items = groups[(role, provider, model)]
        entry = {"model": model, "provider": provider, "role": role}
        for t_k in TOKEN_KEYS:
            vals = [it.get(t_k) for it in items]
            entry[t_k] = None if any(v is None for v in vals) else sum(vals)
        # same rule as #61: weighted keys appear when any participating entry carries them
        if any("weighted_micro_units" in it for it in items):
            entry["weighted_micro_units"] = _sum_or_none(
                [it["weighted_micro_units"] for it in items if "weighted_micro_units" in it]
            )
            # an entry without the weighted key counts as one null row (no item count is kept in the report)
            entry["weighted_null_rows"] = sum(
                it["weighted_null_rows"] if "weighted_micro_units" in it else 1 for it in items
            )
        out.append(entry)
    return out


def _flags(reports):
    """Per-PR lists, sorted by (ticket, pr). flags_null_prs counts PRs whose flag could not be decided."""
    without_review, without_ci, mismatch = [], [], []
    null_prs = 0
    for report in sorted(reports, key=lambda r: r["ticket"]):
        ticket = report["ticket"]
        prs = report.get("prs")
        if not isinstance(prs, list):
            continue
        for pr in sorted(prs, key=lambda p: p.get("pr", "")):
            pr_id = pr.get("pr")
            state = pr.get("state")
            unknown = False
            if state == "merged":
                verdicts = _number_or_none(pr.get("verdicts"))
                ci_runs = _number_or_none(pr.get("ci_runs"))
                if verdicts is None:
                    unknown = True
                elif verdicts == 0:
                    without_review.append({"ticket": ticket, "pr": pr_id})
                if ci_runs is None:
                    unknown = True
                elif ci_runs == 0:
                    without_ci.append({"ticket": ticket, "pr": pr_id})
            unparsed = _number_or_none(pr.get("unparsed_verdict_lines"))
            if unparsed is None:
                unknown = True
            elif unparsed > 0:
                mismatch.append({"ticket": ticket, "pr": pr_id, "state": state, "lines": unparsed})
            if unknown:
                null_prs += 1
    return {
        "flags_null_prs": null_prs,
        "merged_without_ci": without_ci,
        "merged_without_review": without_review,
        "verdict_format_mismatch": mismatch,
    }


def _reason_key(item):
    """Total order (#63 r4): repo items before ticket items, then lowercase name, then reason."""
    if "repo" in item:
        return (0, str(item["repo"]).lower(), str(item.get("reason", "")))
    return (1, str(item.get("ticket", "")).lower(), str(item.get("reason", "")))


def _finite_number(value, field):
    """A code_quality number: a finite int or float (bools, NaN, Infinity and null are rejected)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ToolError("bad_arch_delta", f"{field} must be a finite number")
    return value


def _check_arch_window(arch_window, window):
    """The arch-delta window must be the table's window (same instants), or the two weeks would be mixed (C-8)."""
    if not isinstance(arch_window, dict):
        raise ToolError("bad_arch_delta", "--arch-delta window must be an object")
    for key in ("from", "to"):
        arch_time = parse_utc(arch_window.get(key), f"--arch-delta window.{key}")
        if arch_time != parse_utc(window[key], f"--{key}"):
            raise ToolError(
                "window_mismatch",
                f"--arch-delta window.{key} differs from the table window; pass the arch-delta of the same week",
            )


def _check_code_quality(cq, ticket):
    """One ticket's code_quality (design §5.3): null, or the four keys. arch_delta is null unless arch_status is ok."""
    if cq is None:
        return None
    if not isinstance(cq, dict) or set(cq) != CODE_QUALITY_KEYS:
        raise ToolError("bad_arch_delta", f"{ticket}: code_quality must have exactly {sorted(CODE_QUALITY_KEYS)}")
    arch_status = cq["arch_status"]
    if not isinstance(arch_status, str) or not arch_status:
        raise ToolError("bad_arch_delta", f"{ticket}: arch_status must be a non-empty string")
    arch_delta = None if cq["arch_delta"] is None else _finite_number(cq["arch_delta"], f"{ticket}: arch_delta")
    if (arch_status == "ok") != (arch_delta is not None):
        raise ToolError("bad_arch_delta", f"{ticket}: arch_delta is a number exactly when arch_status is ok")
    return {
        "delta": _finite_number(cq["delta"], f"{ticket}: delta"),
        "legacy_delta": _finite_number(cq["legacy_delta"], f"{ticket}: legacy_delta"),
        "arch_delta": arch_delta,
        "arch_status": arch_status,
    }


def _arch_index(arch_delta):
    """Shape-check an arch-delta and return {ticket: code_quality dict or None} (design §5.3).

    A ticket's optional flags go inside its code_quality dict, so the Markdown cell can show them.
    """
    if not isinstance(arch_delta, dict) or arch_delta.get("kind") != ARCH_DELTA_KIND:
        raise ToolError("bad_arch_delta", f"--arch-delta is not a {ARCH_DELTA_KIND}")
    version = arch_delta.get("schema_version")
    if type(version) is not int or version != ARCH_DELTA_SCHEMA_VERSION:
        raise ToolError("bad_arch_delta", f"--arch-delta schema_version {version!r} must be {ARCH_DELTA_SCHEMA_VERSION}")
    if set(arch_delta) != ARCH_DELTA_KEYS:
        raise ToolError("bad_arch_delta", f"--arch-delta top-level keys must be {sorted(ARCH_DELTA_KEYS)}")
    if not isinstance(arch_delta["formula"], dict):
        raise ToolError("bad_arch_delta", "--arch-delta formula must be an object")
    tickets = arch_delta["tickets"]
    if not isinstance(tickets, list):
        raise ToolError("bad_arch_delta", "--arch-delta tickets must be a list")
    index = {}
    for item in tickets:
        ticket = item.get("ticket") if isinstance(item, dict) else None
        if not isinstance(ticket, str) or "code_quality" not in item:
            raise ToolError("bad_arch_delta", "each --arch-delta ticket needs a string ticket and a code_quality key")
        if ticket in index:
            raise ToolError("duplicate_ticket", f"more than one --arch-delta entry for {ticket}")
        cq = _check_code_quality(item["code_quality"], ticket)
        if cq is not None and "flags" in item:
            flags = item["flags"]
            if not isinstance(flags, list) or not all(isinstance(f, str) for f in flags):
                raise ToolError("bad_arch_delta", f"{ticket}: flags must be a list of strings")
            cq["flags"] = list(flags)
        index[ticket] = cq
    return index


def _exact_sum(values, places):
    """Decimal sum of already-written values (each one's repr is its written decimal), rounded half-up to `places`.

    No value present -> None (unknown, not 0). A zero result is written as 0.0, never -0.0.
    """
    present = [v for v in values if v is not None]
    if not present:
        return None
    total = sum((Decimal(repr(v)) for v in present), Decimal(0))
    value = float(total.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))
    return 0.0 if value == 0 else value


def _summarize_code_quality(rows):
    """The five summary keys of a table with --arch-delta (C-8). Sums only count rows whose code_quality is not null."""
    present = [r["code_quality"] for r in rows if r["code_quality"] is not None]
    by_reason = {}
    for cq in present:
        if cq["arch_status"] != "ok":
            by_reason[cq["arch_status"]] = by_reason.get(cq["arch_status"], 0) + 1
    return {
        "code_quality_delta": _exact_sum([cq["delta"] for cq in present], CODE_QUALITY_SUM_PLACES["code_quality_delta"]),
        "code_quality_delta_null_rows": len(rows) - len(present),
        "arch_delta_sum": _exact_sum([cq["arch_delta"] for cq in present], CODE_QUALITY_SUM_PLACES["arch_delta_sum"]),
        "legacy_delta_sum": _exact_sum([cq["legacy_delta"] for cq in present], CODE_QUALITY_SUM_PLACES["legacy_delta_sum"]),
        "arch_unavailable_by_reason": dict(sorted(by_reason.items())),
    }


def build_table(reports, window, closed_at=None, incomplete_reasons=None, arch_delta=None):
    """Build the weekly table dict.

    reports: taskquality-report dicts (already read, with kind and schema_version checked; one per ticket).
    window: {"from": UTC, "to": UTC}; written to the output only, rows are not filtered by it.
    closed_at: optional {ticket: UTC string or None}; a missing ticket gives null.
    incomplete_reasons: optional [{"repo" or "ticket": ..., "reason": ...}] from the driver (#63).
        Any reason makes the table incomplete. None (standalone mcq-report table) gives [] and false.
    arch_delta: optional mcq-task-arch-delta dict (#156 PR-3). None keeps the table byte-identical to the old form;
        given, every row gets code_quality, the summary gets the five code_quality keys, and `formula` is added at the
        top. Its window must equal `window` (ToolError window_mismatch otherwise).
    """
    tickets = [r["ticket"] for r in reports]
    if len(set(tickets)) != len(tickets):
        raise ToolError("duplicate_ticket", "more than one report for the same ticket")
    if arch_delta is not None:
        arch_index = _arch_index(arch_delta)
        _check_arch_window(arch_delta["window"], window)
    rows = [_row(r, (closed_at or {}).get(r["ticket"])) for r in sorted(reports, key=lambda r: r["ticket"])]
    if arch_delta is not None:
        for row in rows:
            row["code_quality"] = arch_index.get(row["ticket"])

    summary = _summarize_counts(rows)
    for key in RATIO_FIELDS:
        summary[key] = _summarize_ratio(rows, key)
    for key in DIST_FIELDS:
        summary[key + "_dist"] = _summarize_dist(rows, key)
    summary["tickets"] = len(rows)
    summary["usage_null_rows"] = sum(1 for r in rows if r["usage"] is None)
    summary["usage_by_role_model"] = _summarize_usage(rows)
    if arch_delta is not None:
        summary.update(_summarize_code_quality(rows))

    unique = {json.dumps(item, sort_keys=True): dict(item) for item in (incomplete_reasons or [])}
    reasons = sorted(unique.values(), key=_reason_key)
    out = {
        "kind": KIND,
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "window": {"from": window["from"], "to": window["to"]},
        "incomplete": bool(reasons),
        "incomplete_reasons": reasons,
        "rows": rows,
        "summary": summary,
        "flags": _flags(reports),
    }
    if arch_delta is not None:
        out["formula"] = arch_delta["formula"]
    return out


# --- Markdown ----------------------------------------------------------------

def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def _join(values):
    return "、".join(_cell(v) for v in values) if values else DASH


def _ratio_text(ratio):
    return DASH if ratio is None or ratio["den"] == 0 else f"{ratio['num']}/{ratio['den']}"


def _count_text(value):
    return DASH if value is None else str(value)


def _cost_seconds_text(seconds, incomplete):
    """Seconds as a lower bound: N（未完成 M） when the row's job count is incomplete (#101 §4.3)."""
    if seconds is None:
        return DASH
    text = str(seconds)
    if incomplete is not None and incomplete > 0:
        text += f"（未完成 {incomplete}）"
    return text


def _row_cost(usage):
    if not usage:
        return DASH
    total = _sum_or_none([e.get("weighted_micro_units") for e in usage])
    return DASH if total is None else str(total)


def _md_row(cells):
    return "| " + " | ".join(cells) + " |"


def _code_quality_text(cq):
    """The code_quality cell: the delta, then [arch0:<reason>] when the architecture term is 0, then each flag."""
    if cq is None:
        return DASH
    text = str(cq["delta"])
    if cq["arch_status"] != "ok":
        text += f" [arch0:{_cell(cq['arch_status'])}]"
    for flag in cq.get("flags", []):
        text += f" [{_cell(flag)}]"
    return text


def _code_quality_total_text(s):
    """The 合計 cell for code_quality: the summed delta, and how many rows were not computed."""
    text = DASH if s["code_quality_delta"] is None else str(s["code_quality_delta"])
    if s["code_quality_delta_null_rows"] > 0:
        text += f"（{s['code_quality_delta_null_rows']} 列未算）"
    return text


def render_md(table):
    """Markdown table: one line per ticket, then a 合計 line from the summary. Null values show as —.

    A table with `formula` (built with --arch-delta) gets one more column, code_quality, and a note when some tickets
    have an architecture term of 0. Without `formula` the output is the same as before #156 PR-3.
    """
    s = table["summary"]
    usage_total = s["usage_by_role_model"]
    with_cq = "formula" in table
    header = ["單", "模型", "角色", "成本", "審查輪數", "一次過", "CI 首綠", "未審先合", "無 CI 合併", "首審過期（Q-8）", "7 天內修正（Q-9）", "CI 秒", "CI 計費分"]
    if with_cq:
        header.append("code_quality")
    lines = [
        "# 每週表（mcq-weekly-table）",
        "",
        f"窗：{table['window']['from']} ～ {table['window']['to']}；單數：{s['tickets']}",
        "",
        _md_row(header),
        _md_row(["---"] * len(header)),
    ]
    for r in table["rows"]:
        usage = r["usage"] or []
        models = [f"{e['provider']}/{e['model']}" for e in usage]
        roles = [e["role"] for e in usage]
        cells = [
            _cell(r["ticket"]),
            _join(models) if r["usage"] is not None else DASH,
            _join(roles) if r["usage"] is not None else DASH,
            _row_cost(usage),
            _count_text(r["review_rounds"]),
            _ratio_text(r["review_first_pass"]),
            _ratio_text(r["ci_first_green"]),
            _count_text(r["unreviewed_merged_prs"]),
            _count_text(r["prs_without_ci"]),
            _count_text(r["first_review_head_stale_prs"]),
            _count_text(r["fix_prs_within_7d"]),
            _cost_seconds_text(r["ci_runner_seconds"], r["ci_jobs_incomplete"]),
            _count_text(r["ci_billable_minutes"]),
        ]
        if with_cq:
            cells.append(_code_quality_text(r["code_quality"]))
        lines.append(_md_row(cells))

    rr = s["review_rounds_dist"]
    rr_text = f"中位 {_count_text(rr['median'])}、P90 {_count_text(rr['p90'])}"
    if not rr["sample_sufficient"]:
        rr_text += "（樣本不足）"
    rf, cf = s["review_first_pass"], s["ci_first_green"]
    rf_text = _ratio_text(rf) + ("" if rf["sample_sufficient"] or rf["den"] == 0 else "（樣本不足）")
    cf_text = _ratio_text(cf) + ("" if cf["sample_sufficient"] or cf["den"] == 0 else "（樣本不足）")
    total_models = [f"{e['provider']}/{e['model']}" for e in usage_total] if usage_total is not None else []
    total_roles = [e["role"] for e in usage_total] if usage_total is not None else []
    total_cells = [
        "合計",
        _join(total_models) if usage_total is not None else DASH,
        _join(total_roles) if usage_total is not None else DASH,
        _row_cost(usage_total or []),
        rr_text,
        rf_text,
        cf_text,
        str(s["unreviewed_merged_prs"]),
        str(s["prs_without_ci"]),
        str(s["first_review_head_stale_prs"]),
        str(s["fix_prs_within_7d"]),
        _cost_seconds_text(s["ci_runner_seconds"], s["ci_jobs_incomplete"]),
        _count_text(s["ci_billable_minutes"]),
    ]
    if with_cq:
        total_cells.append(_code_quality_total_text(s))
    lines.append(_md_row(total_cells))
    if with_cq:
        repos = {}
        for row in table["rows"]:
            count = row.get("prs_merged")
            ticket = row.get("ticket")
            if type(count) is int and count > 0 and isinstance(ticket, str) and "#" in ticket:
                repo = ticket.rsplit("#", 1)[0]
                repos.setdefault(repo, []).append(row.get("code_quality"))
        missing = sorted(repo for repo, values in repos.items() if all(value is None for value in values))
        if missing:
            lines.append("> 沒有程式碼分數的 repo：" + "、".join(_cell(repo).replace("_", "\\_") for repo in missing) + "。")
    if s["ci_runner_seconds_null_rows"] > 0:
        lines.append(
            f"> CI 成本：{s['ci_runner_seconds_null_rows']} 列沒有 job 時間資料（舊快照或資料不全），總計只含其餘列。"
        )
    if with_cq and s["arch_unavailable_by_reason"]:
        counts = "、".join(f"{_cell(reason)} {n} 列" for reason, n in s["arch_unavailable_by_reason"].items())
        lines.append(f"> 架構項 0（算不出，貢獻 0）：{counts}。")
    return "\n".join(lines) + "\n"
