"""taskquality fetch: retrieve PR and issue data from GitHub API to build a taskquality snapshot."""

import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable
import urllib.parse

from taskquality.formats import (
    ToolError,
    parse_iso_utc,
    parse_pr_id,
    render_json,
    validate_snapshot,
)

# Ticket label events (§4.1). Own query so it costs one more paginated request per ticket.
# Only the label name and time are requested: no actor, so no operator is stored.
GRAPHQL_LABEL_QUERY = """query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      timelineItems(first: 100, after: $cursor, itemTypes: [LABELED_EVENT, UNLABELED_EVENT]) {
        pageInfo {
          hasNextPage
          endCursor
        }
        nodes {
          __typename
          ... on LabeledEvent {
            createdAt
            label {
              name
            }
          }
          ... on UnlabeledEvent {
            createdAt
            label {
              name
            }
          }
        }
      }
    }
  }
}"""

LABEL_EVENT_ACTIONS = {"LabeledEvent": "labeled", "UnlabeledEvent": "unlabeled"}

GRAPHQL_TIMELINE_QUERY = """query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      timelineItems(first: 100, after: $cursor, itemTypes: [CONNECTED_EVENT, CROSS_REFERENCED_EVENT]) {
        pageInfo {
          hasNextPage
          endCursor
        }
        nodes {
          __typename
          ... on ConnectedEvent {
            subject {
              __typename
              ... on PullRequest {
                number
                repository {
                  nameWithOwner
                }
              }
            }
          }
          ... on CrossReferencedEvent {
            source {
              __typename
              ... on PullRequest {
                number
                repository {
                  nameWithOwner
                }
              }
            }
          }
        }
      }
    }
  }
}"""


def default_runner(argv: list[str]) -> tuple[str, str, int]:
    """Default runner invoking the real gh executable via subprocess."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True)
        return proc.stdout, proc.stderr, proc.returncode
    except FileNotFoundError as e:
        raise ToolError("gh_unavailable", f"gh command not found: {e}") from e
    except OSError as e:
        raise ToolError("gh_failed", f"failed to execute gh: {e}") from e


def normalize_runner_result(res: Any) -> tuple[str, str, int]:
    """Normalize return value from an injected runner into (stdout, stderr, exit_code)."""
    if isinstance(res, (tuple, list)):
        if len(res) == 3:
            return str(res[0]), str(res[1]), int(res[2])
        elif len(res) == 2:
            return str(res[0]), "", int(res[1])
        elif len(res) == 1:
            return str(res[0]), "", 0
    if hasattr(res, "stdout") and (hasattr(res, "returncode") or hasattr(res, "exit_code")):
        stdout = str(getattr(res, "stdout", ""))
        stderr = str(getattr(res, "stderr", ""))
        code = getattr(res, "returncode", None)
        if code is None:
            code = getattr(res, "exit_code", 0)
        return stdout, stderr, int(code)
    if isinstance(res, str):
        return res, "", 0
    raise ValueError(f"unrecognized runner return value: {res!r}")


def invoke_runner(runner: Callable[[list[str]], Any], argv: list[str]) -> tuple[str, str, int]:
    """Invoke runner and map FileNotFoundError to gh_unavailable ToolError."""
    try:
        res = runner(argv)
        return normalize_runner_result(res)
    except FileNotFoundError as e:
        raise ToolError("gh_unavailable", f"gh command not found: {e}") from e
    except ToolError:
        raise
    except Exception as e:
        raise ToolError("gh_failed", f"error invoking gh runner: {e}") from e


def parse_retry_headers(combined: str) -> tuple[int | None, int | None]:
    """Extract Retry-After and x-ratelimit-reset values from text."""
    m_ra = re.search(r"(?i)retry-after:\s*(\d+)", combined)
    m_reset = re.search(r"(?i)x-ratelimit-reset:\s*(\d+)", combined)
    retry_after = int(m_ra.group(1)) if m_ra else None
    reset_epoch = int(m_reset.group(1)) if m_reset else None
    return retry_after, reset_epoch


def check_rate_limit(stdout: str, stderr: str, code: int) -> tuple[bool, int | None, int | None]:
    """Check if response indicates HTTP 403 or 429 rate limit.

    Rate limit is only checked when code != 0.
    Under real gh, failures output stderr in the form: `gh: <message> (HTTP <code>)`.
    Returns (is_rate_limited, retry_after_seconds, reset_epoch).
    """
    if code == 0:
        return False, None, None

    combined = f"{stderr}\n{stdout}"

    # Extract HTTP status code from stderr `(HTTP <code>)` or exit code or HTTP status line
    m_http = re.search(r"\(HTTP\s+(\d+)\)", stderr)
    if m_http:
        http_code = int(m_http.group(1))
    elif code in (403, 429):
        http_code = code
    else:
        m_status = re.search(r"HTTP/\d+(?:\.\d+)?\s+(\d+)", combined)
        http_code = int(m_status.group(1)) if m_status else code

    is_429 = (http_code == 429)
    is_403 = (http_code == 403) and bool(re.search(r"rate\s*limit", combined, re.IGNORECASE))

    if not (is_429 or is_403):
        return False, None, None

    retry_after, reset_epoch = parse_retry_headers(combined)
    return True, retry_after, reset_epoch


def check_graphql_rate_limit(stdout: str) -> bool:
    """Check if GraphQL response JSON contains errors with type RATE_LIMITED."""
    body = strip_http_headers(stdout).strip()
    if not body.startswith("{"):
        return False
    try:
        data = json.loads(body)
        if isinstance(data, dict) and "errors" in data and isinstance(data["errors"], list):
            for err in data["errors"]:
                if isinstance(err, dict):
                    if err.get("type") == "RATE_LIMITED" or "rate limit" in str(err.get("message", "")).lower():
                        return True
    except Exception:
        pass
    return False


def execute_with_retry(
    argv: list[str],
    runner: Callable[[list[str]], Any],
    sleeper: Callable[[float], None],
    time_func: Callable[[], float],
    max_retries: int = 3,
) -> tuple[str, str, int]:
    """Execute command with runner, retrying up to max_retries on 403/429 rate limits or GraphQL RATE_LIMITED."""
    for attempt in range(max_retries + 1):
        stdout, stderr, code = invoke_runner(runner, argv)
        is_rl, retry_after, reset_epoch = check_rate_limit(stdout, stderr, code)
        if not is_rl and check_graphql_rate_limit(stdout):
            is_rl = True
            combined = f"{stderr}\n{stdout}"
            retry_after, reset_epoch = parse_retry_headers(combined)

        if is_rl:
            if attempt < max_retries:
                if retry_after is not None:
                    wait_sec = min(max(0, retry_after), 60)
                elif reset_epoch is not None:
                    wait_sec = min(max(0, reset_epoch - int(time_func())), 60)
                else:
                    wait_sec = 60
                sleeper(wait_sec)
                continue
            else:
                raise ToolError("rate_limited", f"GitHub API rate limit exceeded after {max_retries} retries")
        return stdout, stderr, code


def strip_http_headers(raw: str) -> str:
    """Strip HTTP response status line and headers if present."""
    if raw.startswith("HTTP/"):
        parts = re.split(r"\r?\n\r?\n", raw, maxsplit=1)
        if len(parts) == 2:
            return parts[1]
    return raw


def parse_paginated_pages(raw: str) -> list[Any]:
    """Parse concatenated top-level JSON values (one per page) without flattening or filtering."""
    body = strip_http_headers(raw).strip()
    if not body:
        return []
    decoder = json.JSONDecoder()
    pos = 0
    pages: list[Any] = []
    while pos < len(body):
        while pos < len(body) and body[pos].isspace():
            pos += 1
        if pos >= len(body):
            break
        try:
            obj, end_pos = decoder.raw_decode(body, pos)
        except json.JSONDecodeError as e:
            raise ToolError("incomplete_pagination", f"invalid JSON in paginated output: {e}") from e
        pos = end_pos
        pages.append(obj)
    return pages


def parse_paginated_json(raw: str) -> list[Any]:
    """Parse paginated JSON output (potentially multiple concatenated JSON arrays/objects)."""
    items: list[Any] = []
    for obj in parse_paginated_pages(raw):
        if isinstance(obj, list):
            items.extend(obj)
        elif isinstance(obj, dict):
            if "workflow_runs" in obj and isinstance(obj["workflow_runs"], list):
                items.extend(obj["workflow_runs"])
            else:
                items.append(obj)
        else:
            items.append(obj)
    return items


def fetch_run_jobs(
    pr_repo: str,
    run_id: int,
    attempt: int,
    runner: Callable[[list[str]], Any],
    sleeper: Callable[[float], None],
    time_func: Callable[[], float],
) -> tuple[list[dict], int | None]:
    """Fetch one attempt's jobs, returning four-key job dicts sorted by id and the max total_count.

    Each page must be an object with a jobs array. Duplicate job ids, bad page shapes and
    non-zero gh exits raise incomplete_pagination; malformed single jobs raise gh_failed (§2.2).
    """
    argv = [
        "gh",
        "api",
        "--paginate",
        f"/repos/{pr_repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100",
    ]
    stdout, _stderr, code = execute_with_retry(argv, runner, sleeper, time_func)
    if code != 0:
        raise ToolError(
            "incomplete_pagination",
            f"jobs pagination failed for run {run_id} attempt {attempt}",
        )

    jobs_by_id: dict[int, dict] = {}
    total_count: int | None = None
    try:
        pages = parse_paginated_pages(stdout)
    except ToolError as e:
        if e.code == "incomplete_pagination":
            raise ToolError(
                "incomplete_pagination",
                f"jobs pagination failed for run {run_id} attempt {attempt}: {e.message}",
            ) from e
        raise
    if not pages:
        raise ToolError(
            "incomplete_pagination",
            f"jobs pagination failed for run {run_id} attempt {attempt}",
        )
    for page in pages:
        if not isinstance(page, dict):
            raise ToolError(
                "incomplete_pagination",
                f"jobs page is not an object for run {run_id} attempt {attempt}",
            )
        page_jobs = page.get("jobs")
        if not isinstance(page_jobs, list):
            raise ToolError(
                "incomplete_pagination",
                f"jobs page missing jobs array for run {run_id} attempt {attempt}",
            )
        page_total = page.get("total_count")
        if "total_count" in page:
            if isinstance(page_total, bool) or not isinstance(page_total, int) or page_total < 0:
                raise ToolError(
                    "incomplete_pagination",
                    f"invalid total_count for run {run_id} attempt {attempt}",
                )
            total_count = page_total if total_count is None else max(total_count, page_total)
        for job in page_jobs:
            if not isinstance(job, dict):
                raise ToolError("gh_failed", f"job is not an object for run {run_id} attempt {attempt}")
            job_id = job.get("id")
            if isinstance(job_id, bool) or not isinstance(job_id, int):
                raise ToolError("gh_failed", f"job missing integer id for run {run_id} attempt {attempt}")
            status = job.get("status")
            if not isinstance(status, str) or not status:
                raise ToolError("gh_failed", f"job missing status for run {run_id} attempt {attempt}")
            conclusion = job.get("conclusion")
            if conclusion is not None and not isinstance(conclusion, str):
                raise ToolError(
                    "gh_failed",
                    f"job conclusion must be a string or null for run {run_id} attempt {attempt}",
                )
            if job_id in jobs_by_id:
                raise ToolError(
                    "incomplete_pagination",
                    f"duplicate job id {job_id} for run {run_id} attempt {attempt}",
                )
            jobs_by_id[job_id] = {
                "status": status,
                "conclusion": conclusion,
                "started_at": job.get("started_at"),
                "completed_at": job.get("completed_at"),
            }
    ordered_jobs = [jobs_by_id[job_id] for job_id in sorted(jobs_by_id)]
    return ordered_jobs, total_count


def parse_single_json(raw: str, err_code: str = "gh_failed") -> dict:
    """Parse a single JSON object response."""
    body = strip_http_headers(raw).strip()
    try:
        obj = json.loads(body)
    except json.JSONDecodeError as e:
        raise ToolError(err_code, f"invalid JSON: {e}") from e
    if not isinstance(obj, dict):
        raise ToolError(err_code, "expected JSON object")
    return obj


def fetch_ticket_labels(
    ticket_owner: str,
    ticket_repo: str,
    ticket_num: int,
    runner: Callable[[list[str]], Any],
    sleeper: Callable[[float], None],
    time_func: Callable[[], float],
) -> list[dict[str, str]]:
    """Collect LabeledEvent/UnlabeledEvent for the ticket, sorted by (at, action, label)."""
    events: list[dict[str, str]] = []
    cursor = None
    page = 1
    while True:
        argv = [
            "gh",
            "api",
            "graphql",
            "-f",
            f"query={GRAPHQL_LABEL_QUERY}",
            "-F",
            f"owner={ticket_owner}",
            "-F",
            f"name={ticket_repo}",
            "-F",
            f"number={ticket_num}",
        ]
        if cursor:
            argv.extend(["-F", f"cursor={cursor}"])

        stdout, stderr, code = execute_with_retry(argv, runner, sleeper, time_func)
        if code != 0:
            if page == 1:
                raise ToolError("gh_failed", f"GraphQL label query failed: {stderr.strip()}")
            raise ToolError("incomplete_pagination", f"GraphQL label pagination failed on page {page}: {stderr.strip()}")

        try:
            data = json.loads(strip_http_headers(stdout).strip())
        except json.JSONDecodeError as e:
            if page > 1:
                raise ToolError("incomplete_pagination", f"invalid JSON on label page {page}: {e}") from e
            raise ToolError("gh_failed", f"invalid JSON from GraphQL label query: {e}") from e

        if not isinstance(data, dict):
            if page > 1:
                raise ToolError("incomplete_pagination", f"non-object JSON on label page {page}")
            raise ToolError("gh_failed", "GraphQL label query returned a non-object JSON value")

        if data.get("errors"):
            err_msgs = " ".join(str(e.get("message", "")) for e in data["errors"] if isinstance(e, dict))
            if page > 1:
                raise ToolError("incomplete_pagination", f"GraphQL error on label page {page}: {err_msgs}")
            raise ToolError("gh_failed", f"GraphQL label query error: {err_msgs}")

        data_obj = data.get("data")
        repo_obj = data_obj.get("repository") if isinstance(data_obj, dict) else None
        issue_obj = repo_obj.get("issue") if isinstance(repo_obj, dict) else None
        if not isinstance(issue_obj, dict):
            if page > 1:
                raise ToolError("incomplete_pagination", f"issue missing on label page {page}: {ticket_owner}/{ticket_repo}#{ticket_num}")
            raise ToolError("not_found", f"issue not found: {ticket_owner}/{ticket_repo}#{ticket_num}")

        timeline = issue_obj.get("timelineItems") or {}
        for node in timeline.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            action = LABEL_EVENT_ACTIONS.get(node.get("__typename"))
            label = node.get("label")
            name = label.get("name") if isinstance(label, dict) else None
            at = node.get("createdAt")
            if action is None or not isinstance(name, str) or not name or not isinstance(at, str):
                continue
            events.append({"at": at, "action": action, "label": name})

        page_info = timeline.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        if not cursor:
            break
        page += 1

    events.sort(key=lambda ev: (ev["at"], ev["action"], ev["label"]))
    return events


def _positive_int(value: Any) -> int | None:
    """Return value if it is a positive int (excluding bool), else None."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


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


def _evaluate_rule3_candidates(
    unmatched_runs: list[dict[str, Any]],
    pr_data: dict[str, Any],
    head_ref: str,
    pr_head_repo_id: int | None,
    output_pr_id: str,
) -> tuple[list[tuple[dict[str, Any], datetime.datetime]], set[tuple[str, tuple[int, int], str, str]]]:
    """Classify unmatched runs for rule 3 (rebased PR CI attribution).

    Returns (candidates, diagnostics) where diagnostics entries are
    (output_pr_id, run_id_sort_key, run_id_text, reason).
    """
    candidates: list[tuple[dict[str, Any], datetime.datetime]] = []
    diagnostics: set[tuple[str, tuple[int, int], str, str]] = set()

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
        run_head_repo_id = _positive_int(run_head_repo.get("id")) if run_head_repo is not None else None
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


def _resolve_rule3_with_competing(
    candidates: list[tuple[dict[str, Any], datetime.datetime]],
    competing_prs: list[Any],
    pr_num: int,
    head_ref: str,
    pr_head_repo_id: int,
    output_pr_id: str,
) -> tuple[list[dict[str, Any]], set[tuple[str, tuple[int, int], str, str]]]:
    """Filter rule-3 candidates against competing PRs for the same head repo/ref."""
    accepted: list[dict[str, Any]] = []
    diagnostics: set[tuple[str, tuple[int, int], str, str]] = set()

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
                _positive_int(other_head_repo.get("id")) if other_head_repo is not None else None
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


def _emit_ci_match_diagnostics(
    diagnostics: set[tuple[str, tuple[int, int], str, str]],
) -> None:
    """Emit sorted, deduplicated ci_match_skipped diagnostic lines to stderr."""
    for pr_id, _rid_key, rid_text, reason in sorted(
        diagnostics, key=lambda item: (item[0], item[1], item[3])
    ):
        print(f"ci_match_skipped: {pr_id} run {rid_text}: {reason}", file=sys.stderr)


def fetch_snapshot(
    ticket: str,
    out_path: str | Path,
    search_repos: list[str] | None = None,
    explicit_prs: list[str] | None = None,
    runner: Callable[[list[str]], Any] | None = None,
    sleeper: Callable[[float], None] | None = None,
    time_func: Callable[[], float] | None = None,
) -> dict:
    """Fetch ticket candidate PRs and details to produce a snapshot, atomically writing to out_path."""
    actual_runner = runner if runner is not None else default_runner
    actual_sleeper = sleeper if sleeper is not None else time.sleep
    actual_time = time_func if time_func is not None else time.time

    ticket_owner_repo, ticket_num = parse_pr_id(ticket, "bad_arguments")
    ticket_owner, ticket_repo = ticket_owner_repo.split("/", 1)

    if explicit_prs:
        for pid in explicit_prs:
            parse_pr_id(pid, "bad_arguments")

    if search_repos:
        for r in search_repos:
            if not isinstance(r, str) or "/" not in r:
                raise ToolError("bad_arguments", f"invalid search repo format: {r!r}")

    out = Path(out_path).resolve()
    if out.is_dir():
        raise ToolError("out_unwritable", f"--out is a directory: {out}")
    out_dir = out.parent
    if not out_dir.exists():
        raise ToolError("out_unwritable", f"parent directory does not exist: {out_dir}")

    # 1. Candidate PRs via GraphQL timelineItems
    cursor = None
    page = 1
    candidate_prs: set[str] = set()

    while True:
        argv = [
            "gh",
            "api",
            "graphql",
            "-f",
            f"query={GRAPHQL_TIMELINE_QUERY}",
            "-F",
            f"owner={ticket_owner}",
            "-F",
            f"name={ticket_repo}",
            "-F",
            f"number={ticket_num}",
        ]
        if cursor:
            argv.extend(["-F", f"cursor={cursor}"])

        stdout, stderr, code = execute_with_retry(argv, actual_runner, actual_sleeper, actual_time)
        if code != 0:
            combined = f"{stdout}\n{stderr}".lower()
            if page == 1:
                if (
                    "could not resolve to an issue" in combined
                    or "not_found" in combined
                    or "404" in combined
                    or "not found" in combined
                ):
                    raise ToolError("not_found", f"issue not found: {ticket}")
                raise ToolError("gh_failed", f"GraphQL query failed: {stderr.strip()}")
            else:
                raise ToolError(
                    "incomplete_pagination",
                    f"GraphQL pagination failed on page {page}: {stderr.strip()}",
                )

        body = strip_http_headers(stdout).strip()
        try:
            data = json.loads(body)
        except json.JSONDecodeError as e:
            if page > 1:
                raise ToolError("incomplete_pagination", f"invalid JSON on page {page}: {e}") from e
            raise ToolError("gh_failed", f"invalid JSON from GraphQL: {e}") from e

        if "errors" in data and data["errors"]:
            err_msgs = " ".join(e.get("message", "") for e in data["errors"])
            combined = err_msgs.lower()
            if (
                "could not resolve to an issue" in combined
                or "not_found" in combined
                or "not found" in combined
            ):
                raise ToolError("not_found", f"issue not found: {ticket}: {err_msgs}")
            if page > 1:
                raise ToolError("incomplete_pagination", f"GraphQL error on page {page}: {err_msgs}")
            raise ToolError("gh_failed", f"GraphQL error: {err_msgs}")

        repo_obj = data.get("data", {}).get("repository")
        if repo_obj is None:
            raise ToolError("not_found", f"repository or issue not found: {ticket}")
        issue_obj = repo_obj.get("issue")
        if issue_obj is None:
            raise ToolError("not_found", f"issue not found: {ticket}")

        timeline = issue_obj.get("timelineItems", {})
        nodes = timeline.get("nodes", [])
        for node in nodes:
            pr_target = None
            if node.get("__typename") == "ConnectedEvent" or "subject" in node:
                pr_target = node.get("subject")
            elif node.get("__typename") == "CrossReferencedEvent" or "source" in node:
                pr_target = node.get("source")

            if (
                isinstance(pr_target, dict)
                and pr_target.get("__typename") == "PullRequest"
                and "number" in pr_target
            ):
                p_num = pr_target["number"]
                r_info = pr_target.get("repository", {})
                r_name = None
                if isinstance(r_info, dict):
                    r_name = r_info.get("nameWithOwner")
                    if not r_name and "owner" in r_info and "name" in r_info:
                        owner_val = r_info["owner"]
                        owner_str = owner_val.get("login", "") if isinstance(owner_val, dict) else str(owner_val)
                        r_name = f"{owner_str}/{r_info['name']}"
                if r_name:
                    candidate_prs.add(f"{r_name}#{p_num}")

        page_info = timeline.get("pageInfo", {})
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        if not cursor:
            break
        page += 1

    # Filter by search_repos (if specified) and deduplicate candidate PRs by (repo.lower(), number)
    candidate_map: dict[tuple[str, int], str] = {}
    if search_repos:
        search_repos_lower = {s.lower() for s in search_repos}
        for pr_id in candidate_prs:
            repo_part, num_part = parse_pr_id(pr_id)
            if repo_part.lower() in search_repos_lower:
                candidate_map[(repo_part.lower(), num_part)] = pr_id
    else:
        for pr_id in candidate_prs:
            repo_part, num_part = parse_pr_id(pr_id)
            candidate_map[(repo_part.lower(), num_part)] = pr_id

    # Explicit PRs are ALWAYS included (exempt from search-repo filtering)
    if explicit_prs:
        for pid in explicit_prs:
            r_part, num_part = parse_pr_id(pid, "bad_arguments")
            key = (r_part.lower(), num_part)
            if key not in candidate_map:
                candidate_map[key] = pid

    # Sort candidate PRs deterministically by (owner/repo lowercase string, number int)
    sorted_candidate_prs = sorted(
        candidate_map.values(),
        key=lambda pid: (parse_pr_id(pid)[0].lower(), parse_pr_id(pid)[1]),
    )

    prs: list[dict[str, Any]] = []
    jobs_cache: dict[tuple[str, int, int], tuple[list[dict], int | None]] = {}
    competing_prs_cache: dict[tuple[str, str, str], list[Any]] = {}
    ci_match_diagnostics: set[tuple[str, tuple[int, int], str, str]] = set()
    jobs_calls = 0
    for pr_id in sorted_candidate_prs:
        pr_repo, pr_num = parse_pr_id(pr_id)

        # PR details
        pr_argv = ["gh", "api", f"/repos/{pr_repo}/pulls/{pr_num}"]
        pr_out, pr_err, pr_code = execute_with_retry(pr_argv, actual_runner, actual_sleeper, actual_time)
        if pr_code != 0:
            combined = f"{pr_out}\n{pr_err}".lower()
            if "not found" in combined or "404" in combined:
                raise ToolError("not_found", f"PR not found: {pr_id}")
            raise ToolError("gh_failed", f"failed to fetch PR {pr_id}: {pr_err.strip()}")
        pr_data = parse_single_json(pr_out)

        # Canonical output PR ID from API response if present
        base_obj = pr_data.get("base") if isinstance(pr_data.get("base"), dict) else {}
        base_repo_obj = base_obj.get("repo") if isinstance(base_obj.get("repo"), dict) else {}
        canonical_repo = base_repo_obj.get("full_name")
        if not canonical_repo:
            repo_obj = pr_data.get("repository") if isinstance(pr_data.get("repository"), dict) else {}
            canonical_repo = repo_obj.get("full_name") or repo_obj.get("nameWithOwner")
        if not canonical_repo:
            canonical_repo = pr_repo

        output_pr_id = f"{canonical_repo}#{pr_num}"

        head_obj = pr_data.get("head") if isinstance(pr_data.get("head"), dict) else {}
        head_sha = str(head_obj.get("sha") or "")
        head_ref = str(head_obj.get("ref") or "")
        title = str(pr_data.get("title") or "")
        body = str(pr_data.get("body") or "")
        state = str(pr_data.get("state", "closed"))
        draft = bool(pr_data.get("draft", False))
        created_at = pr_data.get("created_at")
        if not created_at:
            raise ToolError("gh_failed", f"PR {pr_id} missing created_at in API response")
        merged_at = pr_data.get("merged_at")
        closed_at = pr_data.get("closed_at")
        merge_commit_sha = pr_data.get("merge_commit_sha")

        # Comments
        com_argv = ["gh", "api", "--paginate", f"/repos/{pr_repo}/issues/{pr_num}/comments"]
        com_out, com_err, com_code = execute_with_retry(com_argv, actual_runner, actual_sleeper, actual_time)
        if com_code != 0:
            raise ToolError("incomplete_pagination", f"pagination failed for comments of {pr_id}: {com_err.strip()}")
        raw_comments = parse_paginated_json(com_out)
        comments = []
        for c in raw_comments:
            if isinstance(c, dict) and "id" in c and "created_at" in c:
                c_body = c.get("body") or ""
                lines = c_body.splitlines()
                first_line = lines[0] if lines else ""
                comments.append({
                    "id": int(c["id"]),
                    "created_at": c["created_at"],
                    "first_line": first_line,
                })
        comments.sort(key=lambda item: (item["created_at"], item["id"]))

        # Reviews
        rev_argv = ["gh", "api", "--paginate", f"/repos/{pr_repo}/pulls/{pr_num}/reviews"]
        rev_out, rev_err, rev_code = execute_with_retry(rev_argv, actual_runner, actual_sleeper, actual_time)
        if rev_code != 0:
            raise ToolError("incomplete_pagination", f"pagination failed for reviews of {pr_id}: {rev_err.strip()}")
        raw_reviews = parse_paginated_json(rev_out)
        reviews = []
        for r in raw_reviews:
            if isinstance(r, dict) and "id" in r and r.get("submitted_at") is not None:
                reviews.append({
                    "id": int(r["id"]),
                    "submitted_at": r["submitted_at"],
                    "state": str(r.get("state", "")),
                    "commit_id": str(r.get("commit_id") or ""),
                })
        reviews.sort(key=lambda item: (item["submitted_at"], item["id"]))

        # Commits
        cmt_argv = ["gh", "api", "--paginate", f"/repos/{pr_repo}/pulls/{pr_num}/commits"]
        cmt_out, cmt_err, cmt_code = execute_with_retry(cmt_argv, actual_runner, actual_sleeper, actual_time)
        if cmt_code != 0:
            raise ToolError("incomplete_pagination", f"pagination failed for commits of {pr_id}: {cmt_err.strip()}")
        raw_commits = parse_paginated_json(cmt_out)
        pr_commit_shas = {c["sha"] for c in raw_commits if isinstance(c, dict) and "sha" in c}
        if head_sha:
            pr_commit_shas.add(head_sha)

        # Actions runs
        runs_endpoint = f"/repos/{pr_repo}/actions/runs?event=pull_request"
        if head_ref:
            runs_endpoint += f"&branch={urllib.parse.quote(head_ref, safe='')}"
        run_argv = ["gh", "api", "--paginate", runs_endpoint]
        run_out, run_err, run_code = execute_with_retry(run_argv, actual_runner, actual_sleeper, actual_time)
        if run_code != 0:
            raise ToolError("incomplete_pagination", f"pagination failed for workflow runs of {pr_id}: {run_err.strip()}")
        raw_runs = parse_paginated_json(run_out)

        matching_runs = []
        unmatched_runs = []
        for r in raw_runs:
            if not isinstance(r, dict):
                continue
            raw_prs = r.get("pull_requests", [])
            if isinstance(raw_prs, list):
                in_prs = any(
                    isinstance(p, dict) and p.get("number") == pr_num
                    for p in raw_prs
                )
            else:
                in_prs = False
            in_commits = r.get("head_sha") in pr_commit_shas
            if in_prs or in_commits:
                matching_runs.append(r)
            else:
                unmatched_runs.append(r)

        if head_ref and unmatched_runs:
            pr_head_repo = head_obj.get("repo") if isinstance(head_obj.get("repo"), dict) else {}
            pr_head_repo_id = _positive_int(pr_head_repo.get("id"))
            rule3_candidates, rule3_diags = _evaluate_rule3_candidates(
                unmatched_runs, pr_data, head_ref, pr_head_repo_id, output_pr_id
            )
            ci_match_diagnostics.update(rule3_diags)
            if rule3_candidates and pr_head_repo_id is not None:
                owner_obj = pr_head_repo.get("owner") if isinstance(pr_head_repo.get("owner"), dict) else {}
                head_owner = owner_obj.get("login")
                if not isinstance(head_owner, str) or not head_owner:
                    for r, _dt in rule3_candidates:
                        rid_text, rid_key = _run_id_display(r)
                        ci_match_diagnostics.add((output_pr_id, rid_key, rid_text, "missing_data"))
                else:
                    comp_key = (pr_repo.lower(), head_owner, head_ref)
                    if comp_key not in competing_prs_cache:
                        head_param = urllib.parse.quote(f"{head_owner}:{head_ref}", safe="")
                        comp_endpoint = f"/repos/{pr_repo}/pulls?head={head_param}&state=all&per_page=100"
                        comp_argv = ["gh", "api", "--paginate", comp_endpoint]
                        comp_out, comp_err, comp_code = execute_with_retry(
                            comp_argv, actual_runner, actual_sleeper, actual_time
                        )
                        if comp_code != 0:
                            raise ToolError(
                                "incomplete_pagination",
                                f"pagination failed for competing PRs of {pr_id}: {comp_err.strip()}",
                            )
                        competing_prs_cache[comp_key] = parse_paginated_json(comp_out)
                    accepted_runs, comp_diags = _resolve_rule3_with_competing(
                        rule3_candidates,
                        competing_prs_cache[comp_key],
                        pr_num,
                        head_ref,
                        pr_head_repo_id,
                        output_pr_id,
                    )
                    matching_runs.extend(accepted_runs)
                    ci_match_diagnostics.update(comp_diags)

        ci_runs_dict = {}
        for r in matching_runs:
            if "id" not in r:
                raise ToolError("gh_failed", "workflow run missing id in API response")
            try:
                run_id = int(r["id"])
            except (ValueError, TypeError) as e:
                raise ToolError("gh_failed", f"invalid workflow run id {r.get('id')!r}: {e}")
            try:
                run_attempt = int(r.get("run_attempt", 1))
            except (ValueError, TypeError) as e:
                raise ToolError("gh_failed", f"invalid workflow run_attempt {r.get('run_attempt')!r}: {e}")

            if run_attempt > 1:
                for k in range(1, run_attempt):
                    att_argv = ["gh", "api", f"/repos/{pr_repo}/actions/runs/{run_id}/attempts/{k}"]
                    att_out, att_err, att_code = execute_with_retry(att_argv, actual_runner, actual_sleeper, actual_time)
                    if att_code != 0:
                        raise ToolError("gh_failed", f"failed to fetch attempt {k} for run {run_id}: {att_err.strip()}")
                    att_data = parse_single_json(att_out)
                    ci_runs_dict[(run_id, k)] = {
                        "run_id": run_id,
                        "workflow": str(att_data.get("name") or r.get("name") or ""),
                        "event": str(att_data.get("event") or r.get("event") or "pull_request"),
                        "head_sha": str(att_data.get("head_sha") or r.get("head_sha") or ""),
                        "run_attempt": k,
                        "created_at": str(att_data.get("created_at") or r.get("created_at")),
                        "status": str(att_data.get("status") or ""),
                        "conclusion": att_data.get("conclusion"),
                    }

            ci_runs_dict[(run_id, run_attempt)] = {
                "run_id": run_id,
                "workflow": str(r.get("name") or ""),
                "event": str(r.get("event") or "pull_request"),
                "head_sha": str(r.get("head_sha") or ""),
                "run_attempt": run_attempt,
                "created_at": str(r.get("created_at")),
                "status": str(r.get("status") or ""),
                "conclusion": r.get("conclusion"),
            }

        ci_runs = list(ci_runs_dict.values())
        ci_runs.sort(key=lambda item: (item["created_at"], item["run_id"], item["run_attempt"]))

        for ci_run in ci_runs:
            cache_key = (pr_repo.lower(), ci_run["run_id"], ci_run["run_attempt"])
            if cache_key not in jobs_cache:
                run_jobs, jobs_total = fetch_run_jobs(
                    pr_repo,
                    ci_run["run_id"],
                    ci_run["run_attempt"],
                    actual_runner,
                    actual_sleeper,
                    actual_time,
                )
                jobs_cache[cache_key] = (run_jobs, jobs_total)
                jobs_calls += 1
            run_jobs, jobs_total = jobs_cache[cache_key]
            ci_run["jobs"] = run_jobs
            if jobs_total is not None:
                ci_run["jobs_total_count"] = jobs_total

        prs.append({
            "id": output_pr_id,
            "title": title,
            "body": body,
            "state": state,
            "draft": draft,
            "created_at": created_at,
            "merged_at": merged_at,
            "closed_at": closed_at,
            "head_sha": head_sha,
            "merge_commit_sha": merge_commit_sha,
            "comments": comments,
            "reviews": reviews,
            "ci_runs": ci_runs,
        })

    ticket_labels = fetch_ticket_labels(
        ticket_owner, ticket_repo, ticket_num, actual_runner, actual_sleeper, actual_time
    )

    snapshot = {
        "kind": "taskquality-snapshot",
        "schema_version": 1,
        "ticket": ticket,
        "ticket_labels": ticket_labels,
        "prs": prs,
    }

    validate_snapshot(snapshot)
    rendered = render_json(snapshot)

    try:
        tmp = tempfile.NamedTemporaryFile("w", dir=out_dir, delete=False, encoding="utf-8")
        tmp_path = Path(tmp.name)
        try:
            tmp.write(rendered)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(tmp_path, out)
        except Exception:
            try:
                tmp.close()
            except Exception:
                pass
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass
            raise
    except OSError as e:
        raise ToolError("out_unwritable", f"cannot write to {out}: {e}") from e

    _emit_ci_match_diagnostics(ci_match_diagnostics)
    sys.stderr.write(f"jobs calls: {jobs_calls}\n")
    return snapshot
