"""Per-PR Δ rows shared by the artifact path (collect_arch_delta) and the git path (delta_git) (#262)."""

import math
import re

from mcqweekly._artifacts import ArtifactFail
from qmetrics.code_quality import merge_target_deltas, pr_delta

N_MAX = 50  # PR commits above this are not checked for rebase (design §2.1 ④)
PR_COMMITS_PAGE = N_MAX + 1  # one call tells "N ≤ N_max" from "N > N_max" without paging
SHA_RE = re.compile(r"[0-9a-f]{40}")


def _commit_key(obj) -> tuple[str, str, str]:
    """(author name, author date, subject): what a rebase keeps and a squash rewrites (design §2.1)."""
    try:
        commit = obj["commit"]
        key = (commit["author"]["name"], commit["author"]["date"], commit["message"].split("\n", 1)[0])
    except (KeyError, TypeError, AttributeError):
        raise ArtifactFail("api", "bad_shape") from None
    if not all(isinstance(part, str) for part in key):
        raise ArtifactFail("api", "bad_shape")
    return key


def _src_failure(point):
    failures = point.get("parse_failures")
    return (point.get("arch", False) is None and point.get("counts", False) is None
            and point.get("ratios", False) is None and isinstance(failures, list)
            and any(isinstance(item, dict) and item.get("scope") == "src" for item in failures))


def _row(status: str, pr: int, base, head, source: list[str], tool_version=None,
         legacy_delta=None, arch_delta=None, legacy_reason=None, arch_reason=None, note=None) -> dict:
    """One PR's result. The delta keys match what qmetrics.code_quality.combine reads; `note` explains a status (optional)."""
    return {
        "pr": pr, "base": base, "head": head, "source": source, "tool_version": tool_version, "status": status,
        "legacy_delta": legacy_delta, "arch_delta": arch_delta,
        "legacy_reason": legacy_reason, "arch_reason": arch_reason, "note": note,
    }


def _delta_row(number, base, head, source, delta, status_hint, note):
    status = delta["status"]
    if status_hint and (status == "ok" or (note and delta["legacy_delta"] is not None)):
        status = status_hint
    return _row(status, number, base, head, source, tool_version=delta["tool_version"],
                legacy_delta=delta["legacy_delta"], arch_delta=delta["arch_delta"],
                legacy_reason=delta["legacy_reason"], arch_reason=delta["arch_reason"], note=note)


def _unavailable(status: str, pr: int, base, head, source: list[str], note=None) -> dict:
    """A PR whose both Δ are missing for one reason. Structural and transient both go through combine unchanged."""
    return _row(status, pr, base, head, source, legacy_reason=status, arch_reason=status, note=note)


def target_guard(points):
    """Return the global version or module guard failure, if any."""
    all_points = [point for pair in points.values() for point in pair]
    first = all_points[0]
    if any(point.get("tool_version") != first.get("tool_version")
           or point.get("schema_version") != first.get("schema_version") for point in all_points):
        return "not_comparable"
    if any(not math.isfinite(point["arch"]["modules"]) or point["arch"]["modules"] <= 0
           for point in all_points):
        return "no_modules"
    return None


def merged_row(number, base, head, source, points, status_hint):
    """One row from several targets' (before, after) point pairs, weighted by modules (C-21)."""
    results = [(target, pr_delta(*pair), sum(p["arch"]["modules"] / 2 for p in pair)) for target, pair in points.items()]
    delta = merge_target_deltas(results)
    note = "formula_mismatch" if delta["arch_reason"] == "not_comparable" else None
    return _delta_row(number, base, head, source, delta, status_hint, note)
