"""Weekly architecture score report (`mcq-report arch-weekly`).

Stdlib only. Does not import qmetrics, taskquality, or mcqweekly, and does not read the clock.
"""

import datetime
import hashlib
import math
import os
import re
from decimal import Decimal, ROUND_HALF_UP, localcontext

from mcqreport import __version__
from mcqreport.common import ToolError, parse_utc, read_json_bytes, read_json_file
from mcqreport.names import code_target, split_repo
from mcqreport.table import DASH, render_md as render_task_table_md

KIND = "mcq-arch-weekly"
SCHEMA_VERSION = 2
# --prev may be the previous week's v1 (no target key; target recovered from provenance) or v2 (D-6).
SUPPORTED_PREV_SCHEMA_VERSIONS = (1, 2)
# Written to report["migration"] when --prev is v1 (#174 D-6); also shown in the Markdown.
MIGRATION_NOTE = (
    "遷移週：--prev 為 mcq-arch-weekly schema_version 1（v1 列無 target）；"
    "無法對上同一 (repo, target) 的 v1 前期列者為 missing_prev_week，不比對。"
)

ISO_WEEK_RE = re.compile(r"([0-9]{4})-W([0-9]{2})")
SHA40_RE = re.compile(r"[0-9a-f]{40}")
SHA64_RE = re.compile(r"[0-9a-f]{64}")

NULL_REASONS = (
    "invalid_artifact",
    "missing_artifact",
    "no_modules",
    "not_applicable",
    "src_failures",
)

COMPONENT_KEYS = ("cohesion", "cycle", "coupling", "complexity")

# Value domains from design §3/§4: score, raw_score and components are 0-100;
# the effective weights qmetrics writes are normalised to 0-1 (evidence: real
# qmetrics-repo.json has weights 0.4/0.2/0.2/0.2 and null_result writes 0.0).
SCORE_MIN, SCORE_MAX = 0.0, 100.0
WEIGHT_MIN, WEIGHT_MAX = 0.0, 1.0


def _round2(value) -> float:
    # A large but finite float (e.g. 1e308) needs more digits than the default
    # context precision, and quantize would raise InvalidOperation.
    with localcontext() as ctx:
        ctx.prec = 400
        d = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return float(d)


def _finite_float(value):
    """Return `value` as a finite float, or None for bools, non-numbers, and huge ints.

    An int over ~308 digits cannot be converted to float at all (OverflowError); it is
    treated as an invalid number rather than failing the whole weekly report.
    """
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _is_int_or_none(value) -> bool:
    return value is None or (isinstance(value, int) and not isinstance(value, bool))


def _is_count_or_none(value) -> bool:
    """None, or a real int that is also representable as a finite float (no huge ints)."""
    if value is None:
        return True
    return _is_int_or_none(value) and _finite_float(value) is not None


def _in_range(value, low: float, high: float) -> bool:
    number = _finite_float(value)
    return number is not None and low <= number <= high


def _is_valid_worst_module(module) -> bool:
    if not isinstance(module, dict):
        return False
    path = module.get("path")
    if not isinstance(path, str) or not path:
        return False
    if not _in_range(module.get("score"), SCORE_MIN, SCORE_MAX):
        return False
    reasons = module.get("reasons")
    if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
        return False
    return all(_is_count_or_none(module.get(k)) for k in ("lcom4_max", "fan_out", "complex_functions"))


def _validate_worst_modules(worst_modules: list) -> bool:
    """qmetrics repo --json worst_modules[] must be renderable without crashing --md."""
    return all(_is_valid_worst_module(module) for module in worst_modules)


def parse_iso_week(week_str) -> dict:
    """Parse YYYY-Www strictly into UTC [from, to) window and previous ISO week."""
    m = ISO_WEEK_RE.fullmatch(week_str) if isinstance(week_str, str) else None
    if not m:
        raise ToolError("bad_week", f"week must match YYYY-Www: {week_str!r}")
    year, week = int(m.group(1)), int(m.group(2))
    try:
        monday = datetime.date.fromisocalendar(year, week, 1)
        start = datetime.datetime(monday.year, monday.month, monday.day, tzinfo=datetime.timezone.utc)
        end = start + datetime.timedelta(days=7)
        prev_monday = monday - datetime.timedelta(days=7)
    except (ValueError, OverflowError):
        # ValueError: no such ISO week. OverflowError: a real week whose Monday or the
        # following Monday falls outside datetime.date.min/max (e.g. 0001-W01, 9999-W52).
        raise ToolError("bad_week", f"invalid ISO week: {week_str!r}") from None
    prev_iso = prev_monday.isocalendar()
    return {
        "iso_week": week_str,
        "from": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "to": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "from_dt": start,
        "to_dt": end,
        "prev_iso_week": f"{prev_iso.year:04d}-W{prev_iso.week:02d}",
    }


def canonical_repos(repos: list[str]) -> list[str]:
    """Return repos sorted by lowercase name."""
    return sorted(repos, key=str.lower)


def load_repos(path: str) -> list[str]:
    """Load and validate mcq-weekly-repos v1 JSON without importing mcqweekly."""
    data = read_json_file(path, "repos")
    if not isinstance(data, dict):
        raise ToolError("bad_repos", "repos file must be a JSON object")
    if data.get("kind") != "mcq-weekly-repos" or data.get("schema_version") != 1 or isinstance(data.get("schema_version"), bool):
        raise ToolError("bad_repos", "repos file must have kind='mcq-weekly-repos' and schema_version=1")
    raw = data.get("repos")
    if not isinstance(raw, list) or not raw:
        raise ToolError("bad_repos", "repos must be a non-empty list")
    seen: set[str] = set()
    for item in raw:
        try:
            split_repo(item)
        except ToolError as e:
            raise ToolError("bad_repos", e.message) from None
        low = item.lower()
        if low in seen:
            raise ToolError("bad_repos", f"duplicate repo (case-insensitive): {item!r}")
        seen.add(low)
    return canonical_repos(raw)


def _check_safe_rel_path(artifacts_dir: str, rel_path) -> str:
    if not isinstance(rel_path, str) or not rel_path:
        raise ToolError("bad_manifest", f"entry path must be a non-empty string: {rel_path!r}")
    if os.path.isabs(rel_path) or rel_path.startswith(("/", "\\")):
        raise ToolError("bad_manifest", f"entry path must be relative: {rel_path!r}")
    parts = rel_path.replace("\\", "/").split("/")
    if ".." in parts:
        raise ToolError("bad_manifest", f"entry path must not contain '..': {rel_path!r}")
    cur = artifacts_dir
    for part in parts:
        if not part or part == ".":
            continue
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            raise ToolError("bad_manifest", f"entry path must not traverse symlink: {rel_path!r}")
    return os.path.join(artifacts_dir, *parts)


def _validate_manifest_entry(artifacts_dir: str, entry) -> dict:
    if not isinstance(entry, dict):
        raise ToolError("bad_manifest", "manifest entry must be an object")
    repo = entry.get("repo")
    try:
        split_repo(repo)
    except ToolError as e:
        raise ToolError("bad_manifest", e.message) from None
    artifact_name = entry.get("artifact_name")
    if not isinstance(artifact_name, str) or not artifact_name:
        raise ToolError("bad_manifest", f"invalid artifact_name: {artifact_name!r}")
    try:
        committed_dt = parse_utc(entry.get("committed_at"), "committed_at")
        created_dt = parse_utc(entry.get("artifact_created_at"), "artifact_created_at")
    except ToolError as e:
        raise ToolError("bad_manifest", e.message) from None
    full_path = _check_safe_rel_path(artifacts_dir, entry.get("path"))
    return {
        "repo": repo,
        "artifact_name": artifact_name,
        "committed_at": entry["committed_at"],
        "artifact_created_at": entry["artifact_created_at"],
        "path": entry["path"],
        "_full_path": full_path,
        "_committed_dt": committed_dt,
        "_created_dt": created_dt,
    }


def load_manifest(artifacts_dir: str) -> list[dict]:
    """Load and validate all entries in <artifacts_dir>/artifacts.json."""
    if not os.path.isdir(artifacts_dir):
        raise ToolError("bad_artifacts_dir", f"not a directory: {artifacts_dir}")
    manifest_path = os.path.join(artifacts_dir, "artifacts.json")
    if not os.path.isfile(manifest_path):
        raise ToolError("missing_manifest", f"missing artifacts.json in {artifacts_dir}")
    data = read_json_file(manifest_path, "artifacts.json")
    if not isinstance(data, dict):
        raise ToolError("bad_manifest", "artifacts.json must be a JSON object")
    if data.get("kind") != "mcq-code-artifacts" or data.get("schema_version") != 1 or isinstance(data.get("schema_version"), bool):
        raise ToolError("bad_manifest", "artifacts.json must have kind='mcq-code-artifacts' and schema_version=1")
    raw_entries = data.get("artifacts")
    if not isinstance(raw_entries, list):
        raise ToolError("bad_manifest", "artifacts.json 'artifacts' must be a list")
    return [_validate_manifest_entry(artifacts_dir, e) for e in raw_entries]


def _dt_desc_key(dt: datetime.datetime) -> tuple:
    return (-dt.year, -dt.month, -dt.day, -dt.hour, -dt.minute, -dt.second)


def select_repo_artifact(candidates: list[dict], window: dict):
    """Select the representative artifact for one repo in the given window."""
    in_win = [
        c for c in candidates
        if window["from_dt"] <= c["_committed_dt"] < window["to_dt"]
    ]
    if not in_win:
        return None
    in_win.sort(key=lambda c: (
        _dt_desc_key(c["_committed_dt"]),
        _dt_desc_key(c["_created_dt"]),
        c["artifact_name"],
        c["path"],
    ))
    return in_win[0]


def _find_qmetrics_sha(index_data: dict) -> str | None:
    files = index_data.get("files")
    if not isinstance(files, list):
        return None
    for f in files:
        if isinstance(f, dict) and f.get("name") == "qmetrics-repo.json":
            sha = f.get("sha256")
            if isinstance(sha, str) and SHA64_RE.fullmatch(sha):
                return sha
    return None


def _read_and_check_index(entry: dict) -> tuple[dict | None, str | None]:
    index_path = os.path.join(entry["_full_path"], "index.json")
    try:
        index_data = read_json_file(index_path, "index.json")
    except ToolError:
        return None, "missing or invalid index.json"
    if not isinstance(index_data, dict):
        return None, "index.json must be an object"
    if (
        index_data.get("kind") != "mcq-report-index"
        or index_data.get("schema_version") != 1
        or isinstance(index_data.get("schema_version"), bool)
        or index_data.get("report") != "code"
    ):
        return None, "index.json metadata mismatch"
    idx_repo = index_data.get("repo")
    if not isinstance(idx_repo, str):
        return None, "index.json missing repo"
    if idx_repo.lower() != entry["repo"].lower():
        raise ToolError("bad_manifest", f"index.json repo {idx_repo!r} != manifest repo {entry['repo']!r}")
    # D-6: a recorded index target must agree with the name. A null or missing index target, or a
    # name that does not parse as a code artifact, has nothing to contradict, so it is not checked.
    idx_target = index_data.get("target")
    name_target = code_target(entry["repo"], entry["artifact_name"])
    if idx_target is not None and name_target is not None and idx_target != name_target:
        return None, "index.json target != artifact_name target"
    return index_data, None


def _read_and_check_qmetrics(entry: dict, expected_sha: str) -> tuple[dict | None, str | None]:
    qm_path = os.path.join(entry["_full_path"], "qmetrics-repo.json")
    try:
        with open(qm_path, "rb") as fh:
            raw_bytes = fh.read()
    except OSError:
        return None, "missing qmetrics-repo.json"
    if hashlib.sha256(raw_bytes).hexdigest() != expected_sha:
        return None, "qmetrics-repo.json sha256 mismatch"
    try:
        qm_data = read_json_bytes(raw_bytes, "qmetrics-repo.json")
    except ToolError:
        return None, "invalid qmetrics-repo.json"
    if not isinstance(qm_data, dict):
        return None, "qmetrics-repo.json must be an object"
    if qm_data.get("kind") != "qmetrics-repo":
        return None, "qmetrics-repo.json kind must be 'qmetrics-repo'"
    sv = qm_data.get("schema_version")
    if sv != 1 or isinstance(sv, bool):
        return None, "qmetrics-repo.json schema_version must be 1"
    if not isinstance(qm_data.get("applicable"), bool):
        return None, "qmetrics-repo.json applicable must be a boolean"
    if not isinstance(qm_data.get("parse_failures", []), list):
        return None, "qmetrics-repo.json parse_failures must be a list"
    return qm_data, None


def _extract_provenance(entry: dict, index_data: dict, qm_data: dict) -> dict | None:
    qmetrics_ref = index_data.get("qmetrics_ref")
    python_version = index_data.get("python_version")
    rev = index_data.get("rev")
    arch_score = qm_data.get("arch_score")
    formula_version = arch_score.get("formula_version") if isinstance(arch_score, dict) else None
    if not all(isinstance(x, str) and x for x in (qmetrics_ref, python_version, rev, formula_version)):
        return None
    return {
        "qmetrics_ref": qmetrics_ref,
        "python_version": python_version,
        "formula_version": formula_version,
        "rev": rev,
        "committed_at": entry["committed_at"],
        "artifact_name": entry["artifact_name"],
    }


def _extract_ok_fields(arch_score: dict) -> tuple[dict | None, str | None]:
    score = arch_score.get("score")
    raw_score = arch_score.get("raw_score", score)
    components = arch_score.get("components")
    weights = arch_score.get("weights")
    worst_modules = arch_score.get("worst_modules", [])
    if not (_in_range(score, SCORE_MIN, SCORE_MAX) and _in_range(raw_score, SCORE_MIN, SCORE_MAX)):
        return None, "score out of range"
    if not isinstance(components, dict) or not isinstance(weights, dict) or not isinstance(worst_modules, list):
        return None, "invalid arch_score structure"
    if not _validate_worst_modules(worst_modules):
        return None, "invalid worst_modules structure"
    norm_comp = {}
    norm_weights = {}
    for k in COMPONENT_KEYS:
        comp = _finite_float(components.get(k))
        weight = _finite_float(weights.get(k))
        if comp is None or not SCORE_MIN <= comp <= SCORE_MAX:
            return None, f"invalid component: {k}"
        if weight is None or not WEIGHT_MIN <= weight <= WEIGHT_MAX:
            return None, f"invalid weight: {k}"
        norm_comp[k] = _round2(comp)
        norm_weights[k] = weight
    return {
        "score": _round2(score),
        "raw_score": _round2(raw_score),
        "components": norm_comp,
        "weights": norm_weights,
        "worst_modules": worst_modules,
    }, None


def validate_code_artifact(entry: dict) -> tuple[str, dict | str]:
    """Validate index.json and qmetrics-repo.json; return ('ok', data) or (null_reason, detail_or_data)."""
    index_data, err = _read_and_check_index(entry)
    if err is not None:
        return "invalid_artifact", err
    expected_sha = _find_qmetrics_sha(index_data)
    if expected_sha is None:
        return "invalid_artifact", "missing qmetrics-repo.json sha256 in index.json"
    qm_data, err = _read_and_check_qmetrics(entry, expected_sha)
    if err is not None:
        return "invalid_artifact", err
    provenance = _extract_provenance(entry, index_data, qm_data)
    if provenance is None:
        return "invalid_artifact", "missing provenance fields"
    if qm_data.get("applicable") is False:
        return "not_applicable", {"provenance": provenance}
    failures = qm_data.get("parse_failures", [])
    if any(isinstance(f, dict) and f.get("scope") == "src" for f in failures):
        return "src_failures", {"provenance": provenance}
    arch_score = qm_data.get("arch_score")
    if not isinstance(arch_score, dict):
        return "invalid_artifact", "missing arch_score"
    if arch_score.get("score") is None:
        return "no_modules", {"provenance": provenance}
    ok_fields, err = _extract_ok_fields(arch_score)
    if err is not None:
        return "invalid_artifact", err
    ok_fields["provenance"] = provenance
    return "ok", ok_fields


def _check_prov_comparable(curr_prov: dict, prev_prov: dict, curr_target, prev_target) -> list[str]:
    reasons = []
    # #174: a delta across different targets is a different module set, never comparable.
    if curr_target != prev_target:
        reasons.append("target_differs")
    if curr_prov.get("qmetrics_ref") != prev_prov.get("qmetrics_ref"):
        reasons.append("qmetrics_ref_differs")
    if curr_prov.get("python_version") != prev_prov.get("python_version"):
        reasons.append("python_version_differs")
    if curr_prov.get("formula_version") != prev_prov.get("formula_version"):
        reasons.append("formula_version_differs")
    c_ref = curr_prov.get("qmetrics_ref", "")
    p_ref = prev_prov.get("qmetrics_ref", "")
    if not (isinstance(c_ref, str) and SHA40_RE.fullmatch(c_ref) and isinstance(p_ref, str) and SHA40_RE.fullmatch(p_ref)):
        reasons.append("non_40char_qmetrics_ref")
    return reasons


def _prev_row_is_absent(prev_row: dict | None) -> bool:
    """Single rule for "no previous record".

    A literally missing row, or a previous-week `missing_artifact` row, is the same
    thing as the --artifacts auto path where select_repo_artifact returned None (F4).
    `_prev_rows_by_repo` and `compute_delta` both call this so the rule lives once.
    """
    return prev_row is None or prev_row.get("status") == "missing_artifact"


def compute_delta(curr_row: dict, prev_row: dict | None) -> tuple[float | None, float | None, str, list[str]]:
    """Compute (prev_week_score, delta_vs_prev_week, delta_status, delta_reason)."""
    prev_score = prev_row.get("score") if prev_row is not None else None
    if curr_row["score"] is None:
        reasons = ["curr_score_null"]
        if (
            not _prev_row_is_absent(prev_row)
            and (prev_row.get("score") is None or prev_row.get("provenance") is None)
        ):
            reasons.append("prev_score_null")
        return prev_score, None, "not_comparable", reasons

    if _prev_row_is_absent(prev_row):
        return None, None, "missing_prev_week", []

    if prev_row.get("provenance") is None:
        return None, None, "not_comparable", ["prev_score_null"]

    reasons = []
    if prev_score is None:
        reasons.append("prev_score_null")
    reasons.extend(_check_prov_comparable(curr_row["provenance"], prev_row["provenance"], curr_row.get("target"), prev_row.get("target")))
    if reasons:
        return prev_score, None, "not_comparable", reasons

    diff = Decimal(str(curr_row["score"])) - Decimal(str(prev_score))
    return prev_score, _round2(diff), "comparable", []


def _entry_target(entry: dict) -> str | None:
    return code_target(entry["repo"], entry["artifact_name"])


def _group_by_target(entries: list[dict]) -> dict[str | None, list[dict]]:
    groups: dict[str | None, list[dict]] = {}
    for entry in entries:
        groups.setdefault(_entry_target(entry), []).append(entry)
    return groups


def _select_per_target(entries: list[dict], window: dict) -> list[tuple[str | None, dict]]:
    """One representative per target that has a candidate in the window (D-1)."""
    picked = []
    for target, group in _group_by_target(entries).items():
        entry = select_repo_artifact(group, window)
        if entry is not None:
            picked.append((target, entry))
    return picked


def _target_key(target: str | None) -> tuple[bool, str]:
    # None sorts before any string and never meets a str in a comparison (C-16).
    return (target is not None, target or "")


def _row_sort_key(row: dict) -> tuple[str, bool, str]:
    """D-5 row order: (repo lower, target is not None, target). Single definition."""
    return (row["repo"].lower(), *_target_key(row["target"]))


def _build_repo_row(repo: str, entry: dict | None, target: str | None) -> dict:
    if entry is None:
        status, payload = "missing_artifact", {}
    else:
        status, payload = validate_code_artifact(entry)
    if status == "ok":
        return {
            "repo": repo,
            "target": target,
            "status": "ok",
            "null_reason": None,
            "score": payload["score"],
            "raw_score": payload["raw_score"],
            "components": payload["components"],
            "weights": payload["weights"],
            "worst_modules": payload["worst_modules"],
            "provenance": payload["provenance"],
        }
    prov = payload.get("provenance") if isinstance(payload, dict) else None
    return {
        "repo": repo,
        "target": target,
        "status": status,
        "null_reason": status,
        "score": None,
        "raw_score": None,
        "components": None,
        "weights": None,
        "worst_modules": [],
        "provenance": prov,
    }


def _build_summary(rows: list[dict], dropped_targets: list[dict]) -> dict:
    null_by_reason = {r: 0 for r in NULL_REASONS}
    ok_scores = []
    comparable = 0
    for row in rows:
        if row["status"] == "ok":
            ok_scores.append(row["score"])
        else:
            null_by_reason[row["null_reason"]] += 1
        if row["delta_status"] == "comparable":
            comparable += 1
    scored = len(ok_scores)
    total = len(rows)
    if scored == 0:
        mean_s = min_s = max_s = None
    else:
        total_dec = sum(Decimal(str(s)) for s in ok_scores)
        mean_s = _round2(total_dec / Decimal(scored))
        min_s = min(ok_scores)
        max_s = max(ok_scores)
    return {
        "total_repos": len({row["repo"].lower() for row in rows}),
        "total_rows": total,
        "scored_rows": scored,
        "null_rows": total - scored,
        "null_by_reason": null_by_reason,
        "comparable_deltas": comparable,
        "mean_score": mean_s,
        "min_score": min_s,
        "max_score": max_s,
        "incomplete": (total - scored) > 0,
        "dropped_targets": dropped_targets,
    }


def _prev_target(pr: dict) -> str | None:
    """v2 rows carry target; v1 rows recover it from provenance.artifact_name (D-6)."""
    if "target" in pr:
        return pr["target"]
    prov = pr.get("provenance")
    if isinstance(prov, dict) and isinstance(prov.get("artifact_name"), str):
        return code_target(pr["repo"], prov["artifact_name"])
    return None


def _prev_rows_by_repo(prev_report: dict) -> dict[str, list[dict]]:
    """Previous-week rows grouped by lowercase repo; each row carries its target (D-6)."""
    rows: dict[str, list[dict]] = {}
    for pr in prev_report.get("repos", []):
        # F4: the "missing_artifact means no previous record" rule lives in one place.
        if _prev_row_is_absent(pr):
            continue
        rows.setdefault(pr["repo"].lower(), []).append({**pr, "target": _prev_target(pr)})
    return rows


def _prev_row_for(row: dict, prev_by_repo: dict[str, list[dict]]) -> dict | None:
    """The previous row for this (repo, target). A repo-level missing row (target None) with exactly
    one previous row of the repo uses it, as v1 did, so its prev_week_score is kept."""
    prev_rows = prev_by_repo.get(row["repo"].lower(), [])
    for pr in prev_rows:
        if pr["target"] == row["target"]:
            return pr
    if row["status"] == "missing_artifact" and len(prev_rows) == 1:
        return prev_rows[0]
    return None


def _dropped_targets(rows: list[dict], prev_by_repo: dict[str, list[dict]], repos: list[str]) -> list[dict]:
    """Targets with a non-absent previous row and no current row. Repo-level absence is not listed (D-6)."""
    names = {r.lower(): r for r in repos}
    missing = {row["repo"].lower() for row in rows if row["status"] == "missing_artifact"}
    present: dict[str, set] = {}
    for row in rows:
        present.setdefault(row["repo"].lower(), set()).add(row["target"])
    dropped = []
    for low, prev_rows in prev_by_repo.items():
        if low not in names or low in missing:
            continue
        for pr in prev_rows:
            if pr["target"] is not None and pr["target"] not in present.get(low, set()):
                dropped.append({"repo": names[low], "target": pr["target"]})
    return sorted(dropped, key=lambda d: (d["repo"].lower(), d["target"]))


def _select_rows(repo: str, entries: list[dict], window: dict) -> list[dict]:
    return [_build_repo_row(repo, entry, target) for target, entry in _select_per_target(entries, window)]


def build_arch_weekly(repos: list[str], manifest_entries: list[dict], window: dict, prev_report: dict | None = None) -> dict:
    """Build the mcq-arch-weekly v2 report: one row per (repo, target) with a candidate in the window."""
    by_repo: dict[str, list[dict]] = {r.lower(): [] for r in repos}
    for entry in manifest_entries:
        low = entry["repo"].lower()
        if low in by_repo:
            by_repo[low].append(entry)

    if prev_report is not None:
        prev_by_repo = _prev_rows_by_repo(prev_report)
    else:
        prev_by_repo = {}
        prev_win = parse_iso_week(window["prev_iso_week"])
        for repo in repos:
            prev_rows = _select_rows(repo, by_repo[repo.lower()], prev_win)
            if prev_rows:
                prev_by_repo[repo.lower()] = prev_rows

    rows = []
    for repo in canonical_repos(repos):
        # A repo with no candidate in the window keeps the v1 shape: one target-null missing_artifact row.
        repo_rows = _select_rows(repo, by_repo[repo.lower()], window)
        rows.extend(repo_rows or [_build_repo_row(repo, None, None)])
    rows.sort(key=_row_sort_key)
    for row in rows:
        p_score, delta, d_status, d_reason = compute_delta(row, _prev_row_for(row, prev_by_repo))
        row["prev_week_score"] = p_score
        row["delta_vs_prev_week"] = delta
        row["delta_status"] = d_status
        row["delta_reason"] = d_reason

    report = {
        "kind": KIND,
        "schema_version": SCHEMA_VERSION,
        "tool_version": __version__,
        "window": {
            "iso_week": window["iso_week"],
            "from": window["from"],
            "to": window["to"],
        },
        "repos": rows,
        "summary": _build_summary(rows, _dropped_targets(rows, prev_by_repo, repos)),
    }
    if prev_report is not None and prev_report.get("schema_version") == 1:
        report["migration"] = {"from_schema_version": 1, "to_schema_version": SCHEMA_VERSION, "note": MIGRATION_NOTE}
    return report


_PREV_PROV_STR_KEYS = ("qmetrics_ref", "python_version", "formula_version", "rev", "committed_at", "artifact_name")


def _valid_prev_provenance(prov) -> bool:
    """None, or a dict whose scalar fields are strings (or None); otherwise a row is rejected."""
    if prov is None:
        return True
    if not isinstance(prov, dict):
        return False
    return all(prov.get(k) is None or isinstance(prov.get(k), str) for k in _PREV_PROV_STR_KEYS)


def _valid_prev_scalar(value, low: float, high: float) -> bool:
    """None (a non-ok prev row) or a finite number inside [low, high]."""
    return value is None or _in_range(value, low, high)


def _valid_prev_map(values, low: float, high: float) -> bool:
    """None (a non-ok prev row) or a dict whose component/weight values are all in [low, high].

    Same shape rule as `_extract_ok_fields` for the current week: every COMPONENT_KEYS
    entry must be present and finite.
    """
    if values is None:
        return True
    if not isinstance(values, dict):
        return False
    return all(_in_range(values.get(k), low, high) for k in COMPONENT_KEYS)


def _valid_prev_row(row, require_target: bool) -> bool:
    if not isinstance(row, dict):
        return False
    try:
        split_repo(row.get("repo"))
    except ToolError:
        return False
    if not isinstance(row.get("status"), str):
        return False
    # v1 rows have no target key; v2 rows must have one, a string or null.
    if "target" in row:
        if row["target"] is not None and not isinstance(row["target"], str):
            return False
    elif require_target:
        return False
    if not _valid_prev_scalar(row.get("score"), SCORE_MIN, SCORE_MAX):
        return False
    if not _valid_prev_scalar(row.get("raw_score"), SCORE_MIN, SCORE_MAX):
        return False
    if not _valid_prev_map(row.get("components"), SCORE_MIN, SCORE_MAX):
        return False
    if not _valid_prev_map(row.get("weights"), WEIGHT_MIN, WEIGHT_MAX):
        return False
    return _valid_prev_provenance(row.get("provenance"))


def load_prev_report(path: str, expected_prev_week: str) -> dict:
    """Load and validate --prev mcq-arch-weekly JSON, schema_version 1 or 2."""
    try:
        data = read_json_file(path, "prev")
    except ToolError as e:
        # L-d: a whole-file read/JSON failure for --prev is a bad_prev_report (exit 2, one line).
        raise ToolError("bad_prev_report", e.message) from None
    if not isinstance(data, dict):
        raise ToolError("bad_prev_report", "prev report must be a JSON object")
    sv = data.get("schema_version")
    if data.get("kind") != KIND or sv not in SUPPORTED_PREV_SCHEMA_VERSIONS or type(sv) is not int:
        raise ToolError("bad_prev_report", "prev report must be mcq-arch-weekly schema_version 1 or 2")
    win = data.get("window")
    if not isinstance(win, dict) or win.get("iso_week") != expected_prev_week:
        raise ToolError("bad_prev_report", f"prev report iso_week must be {expected_prev_week!r}")
    if not isinstance(data.get("repos"), list):
        raise ToolError("bad_prev_report", "prev report missing repos list")
    for row in data["repos"]:
        if not _valid_prev_row(row, require_target=sv == SCHEMA_VERSION):
            raise ToolError(
                "bad_prev_report",
                "prev report rows need a valid repo, a string status, finite score/raw_score/components/weights in range or null, and an object provenance or null",
            )
    return data


TASK_TABLE_SUMMARY_KEYS = (
    "tickets",
    "usage_by_role_model",
    "review_rounds_dist",
    "review_first_pass",
    "ci_first_green",
    "unreviewed_merged_prs",
    "prs_without_ci",
    "first_review_head_stale_prs",
    "fix_prs_within_7d",
    "ci_runner_seconds",
    "ci_jobs_incomplete",
    "ci_runner_seconds_null_rows",
    "ci_billable_minutes",
)
TASK_TABLE_ROW_KEYS = (
    "ticket",
    "usage",
    "review_rounds",
    "review_first_pass",
    "ci_first_green",
    "unreviewed_merged_prs",
    "prs_without_ci",
    "first_review_head_stale_prs",
    "fix_prs_within_7d",
    "ci_runner_seconds",
    "ci_jobs_incomplete",
    "ci_billable_minutes",
)
TASK_TABLE_NESTED_KEYS = {
    "review_rounds_dist": ("median", "p90", "sample_sufficient"),
    "review_first_pass": ("num", "den", "sample_sufficient"),
    "ci_first_green": ("num", "den", "sample_sufficient"),
}


def _missing(obj: dict, keys) -> bool:
    return any(k not in obj for k in keys)


def _valid_task_table_shape(data: dict) -> str | None:
    win = data.get("window")
    if not isinstance(win, dict) or not (isinstance(win.get("from"), str) and isinstance(win.get("to"), str)):
        return "task-table window must be an object with string from/to"
    summary = data.get("summary")
    if not isinstance(summary, dict) or _missing(summary, TASK_TABLE_SUMMARY_KEYS):
        return "task-table summary is missing required fields"
    for key, nested in TASK_TABLE_NESTED_KEYS.items():
        if not isinstance(summary[key], dict) or _missing(summary[key], nested):
            return f"task-table summary.{key} is missing required fields"
    rows = data.get("rows")
    if not isinstance(rows, list):
        return "task-table rows must be a list"
    for row in rows:
        if not isinstance(row, dict) or _missing(row, TASK_TABLE_ROW_KEYS):
            return "task-table rows[] is missing required fields"
    return None


def load_task_table(path: str) -> dict:
    """Load and validate --task-table mcq-weekly-table v1/v2 JSON."""
    try:
        data = read_json_file(path, "task-table")
    except ToolError as e:
        # L-d: a whole-file read/JSON failure for --task-table is a bad_task_table (exit 2, one line).
        raise ToolError("bad_task_table", e.message) from None
    if not isinstance(data, dict):
        raise ToolError("bad_task_table", "task-table must be a JSON object")
    sv = data.get("schema_version")
    if data.get("kind") != "mcq-weekly-table" or sv not in (1, 2) or isinstance(sv, bool):
        raise ToolError("bad_task_table", "task-table must be mcq-weekly-table schema_version 1 or 2")
    problem = _valid_task_table_shape(data)
    if problem is not None:
        raise ToolError("bad_task_table", problem)
    return data


def _fmt_score(val) -> str:
    return DASH if val is None else f"{val:.2f}"


def _fmt_delta(val) -> str:
    return DASH if val is None else f"{val:+.2f}"


def _status_note(row: dict) -> str:
    if row["status"] != "ok":
        return row["null_reason"]
    if row["delta_status"] == "comparable":
        return "ok"
    if row["delta_status"] == "missing_prev_week":
        return "missing_prev_week"
    return f"not_comparable ({', '.join(row['delta_reason'])})"


def _render_task_table_section(task_table: dict | None, win: dict) -> list[str]:
    if task_table is None:
        return []
    try:
        table_md = render_task_table_md(task_table).rstrip("\n")
    except (KeyError, TypeError, AttributeError, ValueError, IndexError):
        # Last line of defence: load_task_table already checks the shape; never traceback.
        raise ToolError("bad_task_table", "task-table cannot be rendered") from None
    lines = [table_md, ""]
    t_win = task_table["window"]
    if t_win.get("from") != win["from"] or t_win.get("to") != win["to"]:
        lines.append(
            f"> **Warning**: task-table window ({t_win.get('from')} .. {t_win.get('to')}) "
            f"differs from arch-weekly window ({win['from']} .. {win['to']})."
        )
        lines.append("")
    return lines


def _repo_table_row(row: dict) -> str:
    comp = row["components"] or {}
    prov = row["provenance"]
    ref_cell = f"{prov['formula_version']} / {prov['qmetrics_ref'][:7]}" if prov else DASH
    cells = [
        row["repo"],
        _fmt_score(row["score"]),
        _fmt_delta(row["delta_vs_prev_week"]),
        _status_note(row),
        _fmt_score(comp.get("cohesion")),
        _fmt_score(comp.get("cycle")),
        _fmt_score(comp.get("coupling")),
        _fmt_score(comp.get("complexity")),
        ref_cell,
        row["target"] or DASH,
    ]
    return "| " + " | ".join(cells) + " |"


def _render_worst_module_lines(modules: list) -> list[str]:
    if not modules:
        return ["無低於 100 分之模組"]
    lines = []
    for m in modules:
        reasons = ", ".join(m.get("reasons", []))
        lines.append(
            f"- `{m.get('path')}`: score={_fmt_score(m.get('score'))} "
            f"(lcom4_max={m.get('lcom4_max')}, fan_out={m.get('fan_out')}, "
            f"complex_functions={m.get('complex_functions')}; reasons: {reasons})"
        )
    return lines


def _render_worst_modules_section(report: dict) -> list[str]:
    lines = ["", "## Worst Modules", ""]
    for row in report["repos"]:
        if row["status"] != "ok":
            continue
        heading = row["repo"] if row["target"] is None else f"{row['repo']} / {row['target']}"
        lines.append(f"### {heading}")
        lines.extend(_render_worst_module_lines(row["worst_modules"]))
        lines.append("")
    return lines


def render_md(report: dict, task_table: dict | None = None) -> str:
    """Render mcq-arch-weekly as Markdown, optionally juxtaposed with task-table."""
    win = report["window"]
    s = report["summary"]
    lines = _render_task_table_section(task_table, win)
    lines.append(f"# Architecture Score Weekly ({win['iso_week']})")
    lines.append("")
    lines.append(f"- Window: `{win['from']}` .. `{win['to']}`")
    if "migration" in report:
        lines.append(f"- Migration week: {report['migration']['note']}")
    lines.append(
        f"- Rows: {s['scored_rows']}/{s['total_rows']} scored (repos: {s['total_repos']}) | "
        f"Mean: {_fmt_score(s['mean_score'])} | Min: {_fmt_score(s['min_score'])} | Max: {_fmt_score(s['max_score'])}"
    )
    lines.append("")
    lines.append("| Repo | 分數 | 週變化 | 狀態／說明 | 內聚 | 無循環 | 扇出 | 複雜度 | formula / qmetrics_ref | Target |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    lines.extend(_repo_table_row(row) for row in report["repos"])
    lines.extend(_render_worst_modules_section(report))
    return "\n".join(lines).rstrip("\n") + "\n"
