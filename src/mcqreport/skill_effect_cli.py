"""`mcq-report skill-effect` (#194 PR-2'): input checks, the output shapes and the Markdown.

The computation lives in mcqreport.skill_effect (PR-1). This module checks the files (C-1a, C-11, C-13), joins them,
and writes the output from explicit whitelists, so no repo name can reach it (C-9, C-14). Stdlib only.
The design is docs/design-notes/194-skill-effect.md; the example is docs/examples/skill-effect/.
"""

from mcqreport import skill_effect as se
from mcqreport.common import UTC_FORMAT, ToolError, parse_utc, read_json_file, render_json
from mcqreport.private_path import private_location
from mcqreport.table import ARCH_DELTA_KIND, SAMPLE_MIN

PR_META_KIND = "mcq-task-pr-meta"
PR_META_SCHEMA_VERSION = 2
PR_META_KEYS = frozenset({"kind", "schema_version", "window", "prs"})
PR_META_ROW_KEYS = frozenset({"pr", "additions", "deletions", "base_sha"})
PR_META_COUNT_KEYS = ("additions", "deletions")  # the numeric fields the diff-lines metric reads
OUT_KIND = "mcq-skill-effect"
OUT_SCHEMA_VERSION = 2
GROUP_LABELS = {"with": "with（有技能）", "without": "without（無技能）"}
METRIC_COLUMNS = (
    ("first_review_pass", "審查一次過"), ("ci_first_green", "CI 首綠"), ("arch_delta", "arch_delta"),
    ("legacy_delta", "legacy_delta"), ("diff_lines", "diff 行數"),
)
CONCLUSION = "本表只報數與 n，不做顯著性判斷。"
LIMITATION = "限制：只比較可歸屬的整體組別；不調整票的規模與類型，時間、模型、任務與審查者也可能改變，組間比較只能描述，不能歸因給技能。各 repo 的 CI／評分設定可能不同（見 config_digest_count），組間差異含設定差異。"


def window_times(from_text, to_text) -> dict:
    return {"from": parse_utc(from_text, "--from"), "to": parse_utc(to_text, "--to")}


def check_private_paths(args) -> None:
    """Private inputs and both outputs are checked before anything is read or written (C-13)."""
    for path, label in ((args.roster, "--roster"), (args.cutover, "--cutover"), (args.pr_meta, "--pr-meta"),
                        (args.out, "--out")):
        private_location(path, label)
    if args.md is not None:
        private_location(args.md, "--md")


def _same_window(found, window, label) -> None:
    """An input's window must be the command's window (same instants), or the sets would be mixed (C-11)."""
    if not isinstance(found, dict):
        raise ToolError("window_mismatch", f"{label} window must be an object")
    for key in ("from", "to"):
        if parse_utc(found.get(key), f"{label} window.{key}") != window[key]:
            raise ToolError("window_mismatch", f"{label} window.{key} differs from --{key}")


def _list(value, label) -> list:
    if not isinstance(value, list):
        raise ToolError("bad_shape", f"{label} must be a list")
    return value


def load_arch_delta(obj, window) -> dict:
    if not isinstance(obj, dict) or obj.get("kind") != ARCH_DELTA_KIND:
        raise ToolError("bad_arch_delta", f"--arch-delta is not a {ARCH_DELTA_KIND}")
    _same_window(obj.get("window"), window, "--arch-delta")
    _list(obj.get("tickets"), "arch-delta tickets")
    return obj


def _count_ok(value) -> bool:
    """additions/deletions are a count or null (not available): no strings, bools, fractions or negatives (§2.1).

    The collector writes `type(value) is int and value >= 0`, else null; that is the whole legal set here too.
    """
    return value is None or (type(value) is int and value >= 0)


def load_pr_meta(obj, window) -> dict:
    """Top-level and per-PR keys must equal the whitelist (C-1a). A null value is legal: it means not available."""
    if not isinstance(obj, dict) or set(obj) != PR_META_KEYS:
        raise ToolError("pr_meta_bad_shape", f"--pr-meta top-level keys must be exactly {sorted(PR_META_KEYS)}")
    version = obj["schema_version"]
    if obj["kind"] != PR_META_KIND or type(version) is not int or version != PR_META_SCHEMA_VERSION:
        raise ToolError("pr_meta_bad_shape", f"--pr-meta must be {PR_META_KIND} with schema_version {PR_META_SCHEMA_VERSION}")
    _same_window(obj["window"], window, "--pr-meta")
    for row in _list(obj["prs"], "pr-meta prs"):
        if not isinstance(row, dict) or set(row) != PR_META_ROW_KEYS:
            raise ToolError("pr_meta_bad_shape", f"each pr-meta row must have exactly {sorted(PR_META_ROW_KEYS)}")
        if not all(_count_ok(row[key]) for key in PR_META_COUNT_KEYS):
            raise ToolError("pr_meta_bad_shape", "pr-meta additions and deletions must be non-negative integers or null")
    return obj


def _utc_text(moment):
    return None if moment is None else moment.strftime(UTC_FORMAT)


def _fixed(obj):
    """Floats are written at 4 decimal places (design §5.4); everything else is kept as it is."""
    if isinstance(obj, float):
        return round(obj, 4)
    if isinstance(obj, dict):
        return {key: _fixed(value) for key, value in obj.items()}
    if isinstance(obj, list):
        return [_fixed(value) for value in obj]
    return obj


def _groups_out(groups) -> dict:
    out = {name: se.summarize(groups[name]) for name in ("with", "without")}
    out["shared"] = {"n": len(groups["shared"])}
    out["unattributed"] = {"n": len(groups["unattributed"])}
    return out


def _workers_out(cutover, groups) -> dict:
    """Per worker: counts; for a worker with a cutover, its own before/after metrics (the main comparison, C-9).

    All of a worker's PRs come from its own repos, so one taskquality config covers them unless config_digest changed
    inside the window; then its metrics are left out (config_changed true) and it stays out of the main comparison.
    """
    out = {worker: {"skill_from": _utc_text(cutover[worker]), "n_with": 0, "n_without": 0} for worker in cutover}
    for row in groups["with"]:
        out[row["worker"]]["n_with"] += 1
    for row in groups["without"]:
        out[row["worker"]]["n_without"] += 1
    for worker, entry in out.items():
        if cutover[worker] is None:
            continue
        before = [r for r in groups["without"] if r["worker"] == worker]
        after = [r for r in groups["with"] if r["worker"] == worker]
        changed = len({r["config_digest"] for r in before + after}) > 1
        entry["config_changed"] = changed
        if not changed:
            entry["with"] = se.summarize(after)
            entry["without"] = se.summarize(before)
    return dict(sorted(out.items()))


def _summary_out(rows, groups, unjoined, duplicates) -> dict:
    return {
        "merged_prs": len(rows),
        "with_n": len(groups["with"]),
        "without_n": len(groups["without"]),
        "shared_n": len(groups["shared"]),
        "unattributed_n": len(groups["unattributed"]),
        "unjoined_prs": unjoined,
        "duplicate_prs": duplicates,
        "null_by_reason": se.summarize(rows)["null_by_reason"],
    }


def build_output(reports, arch, pr_meta, roster, cutover, window_text) -> dict:
    for index, report in enumerate(reports):
        _list(report.get("prs"), f"report {index} prs")
    digest_count = se.config_digest_count(reports)
    se.reconcile_tickets(reports)
    rows, unjoined = se.join_population(reports, arch["tickets"], pr_meta)
    cutover_map = se.load_cutover(cutover)
    groups = se.attribute(rows, se.load_roster(roster), cutover_map)
    return _fixed({
        "kind": OUT_KIND,
        "schema_version": OUT_SCHEMA_VERSION,
        "window": window_text,
        "formula": {"config_digest_count": digest_count, "sample_min": SAMPLE_MIN},
        "groups": _groups_out(groups),
        "workers": _workers_out(cutover_map, groups),
        "summary": _summary_out(rows, groups, unjoined, sum(p.get("state") == "merged" for r in reports for p in r["prs"]) - len(rows)),
    })


def _cell(stats) -> str:
    if "den" in stats:
        text = f"{stats['num']}/{stats['den']}"
        return text if stats["sample_sufficient"] else f"{text} 樣本不足"
    if not stats["sample_sufficient"]:
        return f"樣本不足（n={stats['n']}）"
    return f"{float(stats['median']):.4f} (n={stats['n']})"


def _metric_row(label, stats) -> str:
    cells = [label, str(stats["n"])] + [_cell(stats[metric]) for metric, _ in METRIC_COLUMNS]
    return "| " + " | ".join(cells) + " |"


def _table(rows) -> list:
    header = ["組", "n"] + [label for _, label in METRIC_COLUMNS]
    return ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * len(header)) + " |"] + rows


def _main_lines(out) -> list:
    """Same-repo before/after per worker with a cutover; a worker whose config changed in the window is listed, not compared."""
    lines = ["## 主要比較（同 repo 切點前後）", ""]
    workers = [(w, e) for w, e in out["workers"].items() if e["skill_from"] is not None]
    if not workers:
        return lines + ["沒有設定切點的 worker。", ""]
    rows = []
    for worker, entry in workers:
        if entry["config_changed"]:
            lines.append(f"- {worker}：窗內 config_digest 有變動（config_changed），前後指標不計入主要比較。")
            continue
        rows.append(_metric_row(f"{worker} 切點前（without）", entry["without"]))
        rows.append(_metric_row(f"{worker} 切點後（with）", entry["with"]))
    if rows:
        lines += [""] + _table(rows)
    return lines + [""]


def render_md(out) -> str:
    window, summary = out["window"], out["summary"]
    lines = [
        f"# 技能效果量測（{window['from']} 至 {window['to']}）",
        "",
        f"- 母體（merged PR）：{summary['merged_prs']}；共用：{summary['shared_n']}；未歸屬：{summary['unattributed_n']}；接合不上：{summary['unjoined_prs']}",
        f"- 樣本門檻：{out['formula']['sample_min']}；不足的格子只列數，不出中位數與比率的結論。",
        "",
    ]
    lines += _main_lines(out)
    lines += ["## 參考（跨 repo 合計）", "", "跨 repo 合計含設定差異，僅供參考。", ""]
    lines += _table([_metric_row(GROUP_LABELS[name], out["groups"][name]) for name in ("with", "without")])
    lines += ["", LIMITATION, "", CONCLUSION, ""]
    return "\n".join(lines)


def _write_text(path, text) -> None:
    """A write error is one fixed label: neither the path nor the OSError text can reach stderr (C-14)."""
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    except OSError:
        raise ToolError("write_failed", "cannot write output") from None


def write_outputs(args, reports) -> None:
    """Every input is read and checked before the first write, so a failed check leaves no file (C-11)."""
    window = window_times(args.window_from, args.window_to)
    arch = load_arch_delta(read_json_file(args.arch_delta, "arch-delta"), window)
    pr_meta = load_pr_meta(read_json_file(args.pr_meta, "pr-meta"), window)
    roster = read_json_file(args.roster, "roster")
    cutover = read_json_file(args.cutover, "cutover")
    out = build_output(reports, arch, pr_meta, roster, cutover, {"from": args.window_from, "to": args.window_to})
    _write_text(args.out, render_json(out))
    if args.md is not None:
        _write_text(args.md, render_md(out))
