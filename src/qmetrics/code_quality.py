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
    "not_applicable", "no_modules", "src_failures", "not_comparable", "rebase_merged",
})
TRANSIENT_REASONS = frozenset({"fetch_failed", "no_artifact"})
KNOWN_REASONS = STRUCTURAL_REASONS | TRANSIENT_REASONS


def _unavailable_reason(report: dict[str, Any]) -> str:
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
    """arch-score-v1 score for one repo report, or None when it is null (C-2)."""
    score = (report.get("arch_score") or {}).get("score")
    return None if score is None else float(score)


def pr_delta(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Per-PR Δ between two repo reports (after minus before), with the comparability guard (C-3).

    Returns legacy_delta, arch_delta (each None when not computable), the per-dimension reasons
    (legacy_reason, arch_reason), status, and tool_version (None when not comparable).
    """
    before_formula = (before.get("arch_score") or {}).get("formula_version")
    after_formula = (after.get("arch_score") or {}).get("formula_version")
    comparable = (
        before.get("tool_version") == after.get("tool_version")
        and before.get("schema_version") == after.get("schema_version")
        and before_formula == after_formula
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
    arch_before, arch_after = arch_quality(before), arch_quality(after)
    legacy_delta = None if legacy_before is None or legacy_after is None else legacy_after - legacy_before
    arch_delta = None if arch_before is None or arch_after is None else arch_after - arch_before
    legacy_reason = None if legacy_delta is not None else _reason_of_missing(before, after, "legacy")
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


def _reason_of_missing(before: dict[str, Any], after: dict[str, Any], dimension: str) -> str:
    """First unavailable reason of the two points for one dimension (before wins)."""
    reasons = []
    for report in (before, after):
        if dimension == "legacy":
            available = legacy_quality(report) is not None
        else:
            available = arch_quality(report) is not None
        if not available:
            reasons.append(_unavailable_reason(report))
    return reasons[0]


def _check_constants(constants: dict[str, Any]) -> None:
    """Reject floors and frozen scales that would produce inf or nan (C-4)."""
    for dim in DIMENSIONS:
        floor = constants["scale_floors"][dim]
        if not math.isfinite(floor) or floor <= 0:
            raise ValueError(f"scale floor for {dim} must be finite and > 0")
        frozen = constants["scales"][dim]
        if not math.isfinite(frozen) or frozen < 0:
            raise ValueError(f"frozen scale for {dim} must be finite and >= 0")
    weights = constants["weights"]
    if set(weights) != set(DIMENSIONS) or abs(sum(weights.values()) - 1.0) > 1e-9:
        raise ValueError("weights must cover legacy and arch and sum to 1")


def effective_scales(constants: dict[str, Any]) -> dict[str, float]:
    """The scales actually used: max(frozen, floor) per dimension (§4.4). A frozen 0 gives the floor."""
    _check_constants(constants)
    return {
        dim: max(constants["scales"][dim], constants["scale_floors"][dim])
        for dim in DIMENSIONS
    }


def _dimension_status(prs: list[dict[str, Any]], dim: str) -> tuple[str, Any, Any]:
    """Classify one dimension over the merged PRs (C-5 a/b/c).

    Returns (kind, sum, reason): kind is "full" (all PRs computable), "partial" (some are),
    "structural" (none computable, all structural) or "transient" (any PR's reason is transient).
    """
    key = f"{dim}_delta"
    reasons = [pr[f"{dim}_reason"] for pr in prs]
    if any(r in TRANSIENT_REASONS for r in reasons):
        return "transient", _partial_sum(prs, key), None
    values = [pr[key] for pr in prs]
    available = [v for v in values if v is not None]
    if len(available) == len(values):
        return "full", sum(values), None
    if available:
        return "partial", _partial_sum(prs, key), None
    return "structural", None, reasons[0]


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
    legacy_kind, legacy_sum, legacy_reason = _dimension_status(deltas, "legacy")
    arch_kind, arch_sum, arch_reason = _dimension_status(deltas, "arch")
    partial_sum = {"legacy_delta": _partial_sum(deltas, "legacy_delta"),
                   "arch_delta": _partial_sum(deltas, "arch_delta")}

    if legacy_kind == "transient" or arch_kind == "transient":
        return _ticket("partial", None, None, None, partial_sum, None, flags)
    if legacy_kind == "partial" or arch_kind == "partial":
        return _ticket("partial", None, None, None, partial_sum, None, flags)
    if legacy_kind == "structural":
        return _ticket(legacy_reason, None, None, None, partial_sum, None, flags)

    # legacy is fully computable; arch may be structurally unavailable (contributes 0, §4.4)
    arch_term = 0.0
    arch_status = "ok"
    if arch_kind == "structural":
        arch_status = arch_reason
        arch_sum = None
    else:
        arch_term = arch_sum / scales["arch"]
    weights = constants["weights"]
    delta = constants["k"] * (weights["legacy"] * legacy_sum / scales["legacy"] + weights["arch"] * arch_term)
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
