"""Task-level code quality delta (code-quality-v1): pure functions over qmetrics-repo reports.

Nothing here reads files, runs git, calls the network or reads the clock. Callers pass in the
repo reports (the dicts `qmetrics repo` writes) and the frozen constants; the module only
combines them. Design: docs/design-notes/156-task-score-arch.md §2–§4, §9.4 (C-1 … C-5).
"""

from __future__ import annotations

import math
from typing import Any

from qmetrics.arch_score import SCORE_FORMULA_VERSION

FORMULA_VERSION = "code-quality-v1"
LEGACY_VERSION = "legacy-quality-v1"
ARCH_VERSION = SCORE_FORMULA_VERSION

# The six ratios that make up legacy-quality-v1 (C-1). Each is {num, den} or null.
LEGACY_RATIO_KEYS = (
    "long_files",
    "long_functions",
    "deep_functions",
    "ast_dup_functions",
    "complex_functions",
    "dup_lines",
)

DIMENSIONS = ("legacy", "arch")

# Unavailable-reason classes (§2.3). Structural reasons do not change on retry; transient ones may.
STRUCTURAL_REASONS = frozenset({
    "not_applicable", "no_modules", "src_failures", "not_comparable", "rebase_merged", "repo_not_configured",
})
TRANSIENT_REASONS = frozenset({"fetch_failed", "no_artifact", "commit_missing"})
KNOWN_REASONS = STRUCTURAL_REASONS | TRANSIENT_REASONS


def unavailable_reason(report: dict[str, Any]) -> str:
    """Why a report has no score: not applicable, src failures, or no modules (§2.3)."""
    if not report.get("applicable", True):
        return "not_applicable"
    if report.get("counts") is None or report.get("ratios") is None:
        return "src_failures"
    return "no_modules"


def legacy_quality(report: dict[str, Any]) -> float | None:
    """legacy-quality-v1 for one repo report, or None when it cannot be computed (C-1)."""
    if report.get("counts") is None or report.get("ratios") is None:
        return None
    ratios = report["ratios"]
    usable = []
    for key in LEGACY_RATIO_KEYS:
        item = ratios.get(key)
        if item is None or item["den"] <= 0:
            continue
        usable.append(item["num"] / item["den"])
    if not usable:
        return None
    mean = sum(usable) / len(usable)
    return min(100.0, max(0.0, 100.0 * (1.0 - mean)))


def arch_quality(report: dict[str, Any]) -> float | None:
    """arch-score-v2 score for one repo report, or None when it is null (C-2)."""
    score = (report.get("arch_score") or {}).get("score")
    return None if score is None else float(score)


def foreign_formula(report: dict[str, Any]) -> bool:
    """True when the report names an arch formula version other than ARCH_VERSION."""
    return (report.get("arch_score") or {}).get("formula_version") not in (None, ARCH_VERSION)


def pr_delta(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Per-PR Δ between two repo reports (after minus before), with the comparability guard (C-3).

    Returns legacy_delta, arch_delta (each None when not computable), the per-dimension reasons
    (legacy_reason, arch_reason), status, and tool_version (None when not comparable).
    """
    comparable = (
        before.get("tool_version") == after.get("tool_version")
        and before.get("schema_version") == after.get("schema_version")
    )
    if not comparable:
        return {
            "status": "not_comparable",
            "tool_version": None,
            "legacy_delta": None,
            "arch_delta": None,
            "legacy_reason": "not_comparable",
            "arch_reason": "not_comparable",
        }

    legacy_before, legacy_after = legacy_quality(before), legacy_quality(after)
    legacy_delta = None if legacy_before is None or legacy_after is None else legacy_after - legacy_before
    legacy_reason = None if legacy_delta is not None else _reason_of_missing(before, after, "legacy")

    before_formula = (before.get("arch_score") or {}).get("formula_version")
    after_formula = (after.get("arch_score") or {}).get("formula_version")
    if before_formula != after_formula or foreign_formula(before):
        arch_delta = None
        arch_reason = "not_comparable"
    else:
        arch_before, arch_after = arch_quality(before), arch_quality(after)
        arch_delta = None if arch_before is None or arch_after is None else arch_after - arch_before
        arch_reason = None if arch_delta is not None else _reason_of_missing(before, after, "arch")
    status = "ok"
    if legacy_delta is None:
        status = legacy_reason
    elif arch_delta is None:
        status = arch_reason
    return {
        "status": status,
        "tool_version": before.get("tool_version"),
        "legacy_delta": legacy_delta,
        "arch_delta": arch_delta,
        "legacy_reason": legacy_reason,
        "arch_reason": arch_reason,
    }


def merge_target_deltas(results: list[tuple[str, dict[str, Any], float]]) -> dict[str, Any]:
    """Combine sorted target results using one shared set of module weights."""
    results = sorted(results, key=lambda item: item[0])
    reasons = {}
    values = {}
    total_weight = sum(weight for _, _, weight in results)
    for dim in DIMENSIONS:
        missing = [delta[f"{dim}_reason"] for _, delta, _ in results
                   if delta[f"{dim}_delta"] is None]
        reasons[dim] = missing[0] if missing else None
        values[dim] = None
        if not missing:
            values[dim] = sum(delta[f"{dim}_delta"] * weight
                              for _, delta, weight in results) / total_weight
    return {
        "status": reasons["legacy"] or reasons["arch"] or "ok",
        "tool_version": results[0][1]["tool_version"],
        **{f"{dim}_delta": values[dim] for dim in DIMENSIONS},
        **{f"{dim}_reason": reasons[dim] for dim in DIMENSIONS},
    }


def _reason_of_missing(before: dict[str, Any], after: dict[str, Any], dimension: str) -> str:
    """Reason for one dimension's missing Δ: the before point's reason wins when both points are missing.

    Only called when the Δ is None, so at least one point is unavailable. Before first is the rule
    (locked by tests): with both points unavailable, the reason is the before point's.
    """
    for report in (before, after):
        available = legacy_quality(report) if dimension == "legacy" else arch_quality(report)
        if available is None:
            return unavailable_reason(report)
    raise AssertionError("both points available but the Δ is None")


def _real(value: Any, label: str) -> float:
    """A finite real number, not a bool (bool is an int in Python, so it must be refused by type)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number, not bool, nan or inf")
    return float(value)


def _check_constants(constants: dict[str, Any]) -> None:
    """Reject constants that would produce inf or nan, or a weight pair that is not a split (C-4)."""
    for dim in DIMENSIONS:
        if _real(constants["scale_floors"][dim], f"scale floor for {dim}") <= 0:
            raise ValueError(f"scale floor for {dim} must be > 0")
        if _real(constants["scales"][dim], f"frozen scale for {dim}") < 0:
            raise ValueError(f"frozen scale for {dim} must be >= 0")
    weights = constants["weights"]
    if set(weights) != set(DIMENSIONS):
        raise ValueError("weights must cover legacy and arch")
    for dim in DIMENSIONS:
        if _real(weights[dim], f"weight for {dim}") < 0:
            raise ValueError(f"weight for {dim} must be >= 0")
    if abs(sum(weights.values()) - 1.0) > 1e-9:
        raise ValueError("weights must sum to 1")
    _real(constants["k"], "k")


def effective_scales(constants: dict[str, Any]) -> dict[str, float]:
    """The scales actually used: max(frozen, floor) per dimension (§4.4). A frozen 0 gives the floor."""
    _check_constants(constants)
    return {
        dim: max(float(constants["scales"][dim]), float(constants["scale_floors"][dim]))
        for dim in DIMENSIONS
    }


def _dimension_status(prs: list[dict[str, Any]], dim: str) -> tuple[str, Any]:
    """Classify one dimension over the merged PRs (C-5 a/b/c).

    Returns (kind, value): kind is "full" (all PRs computable, value is the sum), "partial" (some
    are, value is their sum), "structural" (none computable and all structural; value None; the
    reason comes from _first_reason) or "transient" (any PR's reason is transient; value is the partial sum).
    """
    key = f"{dim}_delta"
    reasons = [pr[f"{dim}_reason"] for pr in prs]
    if any(r in TRANSIENT_REASONS for r in reasons):
        return "transient", _partial_sum(prs, key)
    values = [pr[key] for pr in prs]
    available = [v for v in values if v is not None]
    if len(available) == len(values):
        return "full", sum(values)
    if available:
        return "partial", _partial_sum(prs, key)
    return "structural", None


def _first_reason(prs: list[dict[str, Any]], dim: str) -> str:
    """The first PR's reason for a structurally unavailable dimension (C-5 b)."""
    return prs[0][f"{dim}_reason"]


def _partial_sum(prs: list[dict[str, Any]], key: str) -> float | None:
    available = [pr[key] for pr in prs if pr[key] is not None]
    return sum(available) if available else None


def _check_reasons(deltas: list[dict[str, Any]]) -> None:
    """Reject any missing reason or unknown reason string on a dimension whose Δ is None.

    An unknown string is not silently treated as structural (that would turn an unexplained gap
    into arch 0). Raises ValueError; the PR-2 caller maps it to a tool error.
    """
    for pr in deltas:
        for dim in DIMENSIONS:
            if pr.get(f"{dim}_delta") is not None:
                continue
            reason = pr.get(f"{dim}_reason")
            if reason not in KNOWN_REASONS:
                raise ValueError(f"unknown {dim} reason: {reason!r}")


def combine(deltas: list[dict[str, Any]], constants: dict[str, Any]) -> dict[str, Any]:
    """Ticket-level code quality from per-PR deltas (C-4 F3, C-5 票層合成).

    `deltas` are the merged PRs' pr_delta-shaped dicts (keys: status, legacy_delta, arch_delta,
    legacy_reason, arch_reason). Unmerged PRs must not be passed in. An unknown reason on a
    missing Δ raises ValueError.
    """
    scales = effective_scales(constants)
    if not deltas:
        return _ticket("no_merged_pr", None, None, None, None, None, [])
    _check_reasons(deltas)

    flags = ["rebase_unchecked"] if any(pr.get("status") == "rebase_unchecked" for pr in deltas) else []
    legacy_kind, legacy_sum = _dimension_status(deltas, "legacy")
    arch_kind, arch_sum = _dimension_status(deltas, "arch")
    partial_sum = {"legacy_delta": _partial_sum(deltas, "legacy_delta"),
                   "arch_delta": _partial_sum(deltas, "arch_delta")}

    # Missing data (transient) or a partly computable dimension: the ticket is partial (C-5 c).
    if {legacy_kind, arch_kind} & {"transient", "partial"}:
        return _ticket("partial", None, None, None, partial_sum, None, flags)
    if legacy_kind == "structural":
        return _ticket(_first_reason(deltas, "legacy"), None, None, None, partial_sum, None, flags)

    # legacy is fully computable; arch may be structurally unavailable (contributes 0, §4.4)
    arch_term = 0.0
    arch_status = "ok"
    if arch_kind == "structural":
        arch_status = _first_reason(deltas, "arch")
        arch_sum = None
    else:
        arch_term = arch_sum / scales["arch"]
    weights = constants["weights"]
    delta = constants["k"] * (weights["legacy"] * legacy_sum / scales["legacy"] + weights["arch"] * arch_term)
    scopes = [pr.get("scope", "unknown") for pr in deltas]
    if "in" not in scopes:
        flags.append("scope_unknown" if "unknown" in scopes else "out_of_scope")
    return _ticket("ok", delta, legacy_sum, arch_sum, partial_sum, arch_status, flags)


def _ticket(status: str, delta, legacy_delta, arch_delta, partial_sum, arch_status, flags: list[str]) -> dict[str, Any]:
    """Shape the ticket result. code_quality is null unless the ticket is ok (§5.3)."""
    code_quality = None
    if status == "ok":
        code_quality = {
            "delta": delta,
            "legacy_delta": legacy_delta,
            "arch_delta": arch_delta,
            "arch_status": arch_status,
        }
    out: dict[str, Any] = {
        "status": status,
        "code_quality": code_quality,
        "partial_sum": partial_sum,
    }
    if flags:
        out["flags"] = flags
    return out
