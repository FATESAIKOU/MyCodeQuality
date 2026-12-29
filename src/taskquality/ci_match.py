"""Pure rule-3 (rebased PR CI attribution) matching and stderr diagnostics."""

import datetime
import sys
from typing import Any

from taskquality.formats import ToolError, parse_iso_utc

Candidate = tuple[dict[str, Any], datetime.datetime]
Diagnostic = tuple[str, tuple[int, int], str, str]
Diagnostics = set[Diagnostic]


def positive_int(value: Any) -> int | None:
    """Return value if it is a positive int (excluding bool), else None."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def matches_head_identity(run: dict[str, Any], head_ref: str, pr_head_repo_id: int) -> bool:
    """Return True if run strictly matches pull_request event, head_branch, and head_repository.id."""
    head_repo = run.get("head_repository") if isinstance(run.get("head_repository"), dict) else {}
    return (
        run.get("event") == "pull_request"
        and run.get("head_branch") == head_ref
        and positive_int(head_repo.get("id")) == pr_head_repo_id
    )


def _parse_iso_optional(value: Any) -> datetime.datetime | None:
    """Parse an ISO-8601 UTC timestamp via formats.parse_iso_utc, returning None on ToolError."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return parse_iso_utc(value)
    except ToolError:
        return None


def _pr_time_window(pr_obj: dict[str, Any]) -> tuple[datetime.datetime, datetime.datetime | None] | None:
    """Return inclusive [created_at, merged_at or closed_at] window, or None if indeterminate.

    An open PR without end time uses [created_at, +inf).
    A closed PR without a valid end time returns None.
    A non-empty but invalid merged_at does NOT fall back to closed_at.
    """
    start_dt = _parse_iso_optional(pr_obj.get("created_at"))
    if start_dt is None:
        return None

    merged_raw = pr_obj.get("merged_at")
    if merged_raw is not None and merged_raw != "":
        end_dt = _parse_iso_optional(merged_raw)
        if end_dt is None:
            return None
        return (start_dt, end_dt)

    closed_raw = pr_obj.get("closed_at")
    if closed_raw is not None and closed_raw != "":
        end_dt = _parse_iso_optional(closed_raw)
        if end_dt is None:
            return None
        return (start_dt, end_dt)

    if pr_obj.get("state") == "open":
        return (start_dt, None)
    return None


def _in_time_window(
    ts_dt: datetime.datetime,
    window: tuple[datetime.datetime, datetime.datetime | None],
) -> bool:
    """Return True if ts_dt is within the inclusive window."""
    start_dt, end_dt = window
    if ts_dt < start_dt:
        return False
    if end_dt is not None and ts_dt > end_dt:
        return False
    return True


def _run_id_display(run: dict[str, Any]) -> tuple[str, tuple[int, int]]:
    """Return (display_text, sort_key) for a workflow run id."""
    if "id" in run and not isinstance(run["id"], bool):
        try:
            rid = int(run["id"])
            return (str(rid), (0, rid))
        except (ValueError, TypeError):
            pass
    return ("unknown", (1, 0))


def evaluate_rule3_candidates(
    unmatched_runs: list[dict[str, Any]],
    pr_data: dict[str, Any],
    head_ref: str,
    pr_head_repo_id: int | None,
    output_pr_id: str,
) -> tuple[list[Candidate], Diagnostics]:
    """Classify unmatched runs for rule 3 (rebased PR CI attribution).

    Returns (candidates, diagnostics) where diagnostics entries are
    (output_pr_id, run_id_sort_key, run_id_text, reason).
    """
    candidates: list[Candidate] = []
    diagnostics: Diagnostics = set()

    if not head_ref:
        return candidates, diagnostics

    pr_window = _pr_time_window(pr_data)

    for r in unmatched_runs:
        missing = False

        # pull_requests: non-empty list pointing to other PR(s) -> silently skip
        if "pull_requests" not in r:
            missing = True
        else:
            raw_prs = r["pull_requests"]
            if isinstance(raw_prs, list):
                if len(raw_prs) > 0:
                    continue
            else:
                missing = True

        # event: explicitly different -> silently skip
        if "event" in r and r["event"] is not None:
            if r["event"] != "pull_request":
                continue
        else:
            missing = True

        # head_branch: case-sensitive exact match; explicitly different -> silently skip
        if "head_branch" in r and r["head_branch"] is not None:
            if not isinstance(r["head_branch"], str):
                missing = True
            elif r["head_branch"] != head_ref:
                continue
        else:
            missing = True

        # head_repository.id vs PR head.repo.id
        run_head_repo = r.get("head_repository") if isinstance(r.get("head_repository"), dict) else None
        run_head_repo_id = positive_int(run_head_repo.get("id")) if run_head_repo is not None else None
        if run_head_repo_id is not None and pr_head_repo_id is not None:
            if run_head_repo_id != pr_head_repo_id:
                continue
        else:
            missing = True

        # run created_at vs PR time window
        run_created_dt = _parse_iso_optional(r.get("created_at"))
        if run_created_dt is not None and pr_window is not None:
            if not _in_time_window(run_created_dt, pr_window):
                continue
        else:
            missing = True

        if missing or run_created_dt is None:
            rid_text, rid_key = _run_id_display(r)
            diagnostics.add((output_pr_id, rid_key, rid_text, "missing_data"))
            continue

        candidates.append((r, run_created_dt))

    return candidates, diagnostics


def resolve_rule3_with_competing(
    candidates: list[Candidate],
    competing_prs: list[Any],
    pr_num: int,
    head_ref: str,
    pr_head_repo_id: int,
    output_pr_id: str,
) -> tuple[list[dict[str, Any]], Diagnostics]:
    """Filter rule-3 candidates against competing PRs for the same head repo/ref."""
    accepted: list[dict[str, Any]] = []
    diagnostics: Diagnostics = set()

    for r, run_created_dt in candidates:
        skip_reason: str | None = None
        for other in competing_prs:
            if not isinstance(other, dict):
                skip_reason = "missing_data"
                continue
            other_num = other.get("number")
            if isinstance(other_num, int) and not isinstance(other_num, bool) and other_num == pr_num:
                continue

            other_head = other.get("head") if isinstance(other.get("head"), dict) else None
            other_head_ref = other_head.get("ref") if other_head is not None else None
            other_head_repo = (
                other_head.get("repo")
                if other_head is not None and isinstance(other_head.get("repo"), dict)
                else None
            )
            other_head_repo_id = (
                positive_int(other_head_repo.get("id")) if other_head_repo is not None else None
            )

            # Explicitly different ref or source repo does not compete
            if isinstance(other_head_ref, str) and other_head_ref and other_head_ref != head_ref:
                continue
            if other_head_repo_id is not None and other_head_repo_id != pr_head_repo_id:
                continue

            # Missing identity fields: cannot rule out competition
            if not isinstance(other_head_ref, str) or not other_head_ref or other_head_repo_id is None:
                skip_reason = "missing_data"
                continue

            other_window = _pr_time_window(other)
            if other_window is None:
                skip_reason = "missing_data"
                continue

            if _in_time_window(run_created_dt, other_window):
                skip_reason = "ambiguous_pr"
                break

        if skip_reason is not None:
            rid_text, rid_key = _run_id_display(r)
            diagnostics.add((output_pr_id, rid_key, rid_text, skip_reason))
        else:
            accepted.append(r)

    return accepted, diagnostics


def missing_data_diagnostics(candidates: list[Candidate], output_pr_id: str) -> Diagnostics:
    """Return missing_data diagnostics for rule-3 candidates (e.g. missing PR owner)."""
    diagnostics: Diagnostics = set()
    for r, _dt in candidates:
        rid_text, rid_key = _run_id_display(r)
        diagnostics.add((output_pr_id, rid_key, rid_text, "missing_data"))
    return diagnostics


def emit_ci_match_diagnostics(diagnostics: Diagnostics) -> None:
    """Emit sorted, deduplicated ci_match_skipped diagnostic lines to stderr."""
    for pr_id, _rid_key, rid_text, reason in sorted(
        diagnostics, key=lambda item: (item[0], item[1], item[3])
    ):
        print(f"ci_match_skipped: {pr_id} run {rid_text}: {reason}", file=sys.stderr)
