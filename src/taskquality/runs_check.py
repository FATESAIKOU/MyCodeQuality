"""Workflow run list completeness check and GraphQL checkSuites backfill."""

import re
import sys
from typing import Any, Callable
import urllib.parse

from taskquality.ci_match import matches_head_identity, positive_int
from taskquality.formats import ToolError

RUN_LIST_CAP = 1000
RUN_LIST_RETRY_BACKOFF = (2, 5)

GRAPHQL_CHECK_SUITES_QUERY = """query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      commits(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes { commit { checkSuites(first: 50) {
          pageInfo { hasNextPage }
          nodes { workflowRun { databaseId event } }
        } } }
      }
    }
  }
}"""


class _BadShapeError(Exception):
    """Raised when GraphQL checkSuites payload does not match expected shape."""


def _non_negative_int(value: Any) -> int | None:
    """Return value if it is a non-negative int (excluding bool), else None."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _is_not_found(stderr: str, stdout: str) -> bool:
    """Return True if gh output indicates HTTP 404 Not Found."""
    combined = f"{stderr}\n{stdout}"
    return bool(re.search(r"\(HTTP\s+404\)|HTTP/\d+(?:\.\d+)?\s+404", combined))


def parse_workflow_run_pages(pages: list[Any], pr_id: str) -> tuple[list[dict[str, Any]], int | None]:
    """Validate workflow run pages, deduplicate by integer id, and return (runs, max_total_count)."""
    if not pages:
        raise ToolError("incomplete_pagination", f"empty workflow runs response for {pr_id}")

    runs: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    max_total: int | None = None

    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("workflow_runs"), list):
            raise ToolError("incomplete_pagination", f"invalid workflow runs page shape for {pr_id}")

        has_total = "total_count" in page
        if has_total:
            tc = _non_negative_int(page["total_count"])
            if tc is None:
                raise ToolError(
                    "incomplete_pagination",
                    f"invalid total_count {page['total_count']!r} in workflow runs for {pr_id}",
                )
            max_total = tc if max_total is None else max(max_total, tc)

        for item in page["workflow_runs"]:
            if not isinstance(item, dict):
                raise ToolError("incomplete_pagination", f"non-object workflow run item for {pr_id}")
            item_id = item.get("id")
            if isinstance(item_id, int) and not isinstance(item_id, bool):
                if item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
            elif has_total:
                raise ToolError("incomplete_pagination", f"workflow run missing integer id for {pr_id}")
            runs.append(item)

    return runs, max_total


def _extract_commit_run_ids(node: Any) -> tuple[set[int], bool]:
    """Extract pull_request workflow run IDs and overflow flag from one commit node."""
    if not isinstance(node, dict):
        raise _BadShapeError()
    commit = node.get("commit")
    if not isinstance(commit, dict):
        raise _BadShapeError()
    check_suites = commit.get("checkSuites")
    if not isinstance(check_suites, dict):
        raise _BadShapeError()
    cs_page_info = check_suites.get("pageInfo")
    if not isinstance(cs_page_info, dict) or not isinstance(cs_page_info.get("hasNextPage"), bool):
        raise _BadShapeError()
    cs_nodes = check_suites.get("nodes")
    if not isinstance(cs_nodes, list):
        raise _BadShapeError()

    run_ids: set[int] = set()
    for cs_node in cs_nodes:
        if not isinstance(cs_node, dict):
            raise _BadShapeError()
        wf_run = cs_node.get("workflowRun")
        if wf_run is None:
            continue
        if not isinstance(wf_run, dict):
            raise _BadShapeError()
        if wf_run.get("event") == "pull_request":
            db_id = positive_int(wf_run.get("databaseId"))
            if db_id is not None:
                run_ids.add(db_id)

    return run_ids, cs_page_info["hasNextPage"]


def extract_check_suite_run_ids(data: Any) -> tuple[set[int], bool, str | None, bool]:
    """Extract pull_request workflow run IDs from a GraphQL checkSuites data payload.

    Returns (run_ids, has_next_commits, end_cursor, suites_overflow).
    Raises _BadShapeError if required structure is missing or malformed.
    """
    if not isinstance(data, dict):
        raise _BadShapeError()
    repo = data.get("repository")
    if not isinstance(repo, dict):
        raise _BadShapeError()
    pr = repo.get("pullRequest")
    if not isinstance(pr, dict):
        raise _BadShapeError()
    commits = pr.get("commits")
    if not isinstance(commits, dict):
        raise _BadShapeError()

    page_info = commits.get("pageInfo")
    if not isinstance(page_info, dict) or not isinstance(page_info.get("hasNextPage"), bool):
        raise _BadShapeError()
    has_next = page_info["hasNextPage"]
    end_cursor = page_info.get("endCursor")
    if end_cursor is not None and not isinstance(end_cursor, str):
        raise _BadShapeError()
    if has_next and (not isinstance(end_cursor, str) or not end_cursor):
        raise _BadShapeError()

    nodes = commits.get("nodes")
    if not isinstance(nodes, list):
        raise _BadShapeError()

    run_ids: set[int] = set()
    suites_overflow = False
    for node in nodes:
        node_ids, node_overflow = _extract_commit_run_ids(node)
        run_ids.update(node_ids)
        if node_overflow:
            suites_overflow = True

    return run_ids, has_next, end_cursor, suites_overflow


def _fetch_runs_with_total_check(
    *,
    pr_repo: str,
    pr_id: str,
    output_pr_id: str,
    head_ref: str,
    runner: Callable[[list[str]], Any],
    sleeper: Callable[[float], None],
    time_func: Callable[[], float],
    execute_with_retry: Callable[..., tuple[str, str, int]],
    parse_paginated_pages: Callable[[str], list[Any]],
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch paginated workflow runs, verifying total_count with backoff retries."""
    runs_endpoint = f"/repos/{pr_repo}/actions/runs?event=pull_request"
    if head_ref:
        runs_endpoint += f"&branch={urllib.parse.quote(head_ref, safe='')}"
    run_argv = ["gh", "api", "--paginate", runs_endpoint]

    for attempt in range(len(RUN_LIST_RETRY_BACKOFF) + 1):
        run_out, run_err, run_code = execute_with_retry(run_argv, runner, sleeper, time_func)
        if run_code != 0:
            raise ToolError(
                "incomplete_pagination",
                f"pagination failed for workflow runs of {pr_id}: {run_err.strip()}",
            )
        pages = parse_paginated_pages(run_out)
        raw_runs, max_total = parse_workflow_run_pages(pages, pr_id)
        unique = len(raw_runs)

        if max_total is None:
            return raw_runs, False
        if max_total > RUN_LIST_CAP:
            if unique >= RUN_LIST_CAP:
                print(
                    f"ci_runs_capped: {output_pr_id} total_count={max_total} fetched={unique} (cap={RUN_LIST_CAP})",
                    file=sys.stderr,
                )
                return raw_runs, True
        elif unique == max_total:
            return raw_runs, False

        if attempt < len(RUN_LIST_RETRY_BACKOFF):
            sleeper(RUN_LIST_RETRY_BACKOFF[attempt])
            continue
        raise ToolError(
            "incomplete_pagination",
            f"incomplete workflow runs for {pr_id}: total_count={max_total} fetched={unique}",
        )

    return [], False


def _collect_check_suite_ids(
    pr_repo: str,
    pr_num: int,
    output_pr_id: str,
    runner: Callable[[list[str]], Any],
    sleeper: Callable[[float], None],
    time_func: Callable[[], float],
    execute_with_retry: Callable[..., tuple[str, str, int]],
    parse_single_json: Callable[[str], Any],
) -> set[int]:
    """Collect pull_request workflow run IDs from GraphQL checkSuites, degrading on error."""
    owner, name = pr_repo.split("/", 1)
    expected_ids: set[int] = set()
    suites_overflow = False
    cursor: str | None = None
    while True:
        gql_argv = ["gh", "api", "graphql", "-f", f"query={GRAPHQL_CHECK_SUITES_QUERY}",
                    "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={pr_num}"]
        if cursor is not None:
            gql_argv.extend(["-f", f"cursor={cursor}"])
        gql_out, _gql_err, gql_code = execute_with_retry(gql_argv, runner, sleeper, time_func)
        if gql_code != 0:
            print(f"ci_runs_unverified: {output_pr_id}: graphql_failed", file=sys.stderr)
            break
        try:
            payload = parse_single_json(gql_out)
        except ToolError:
            print(f"ci_runs_unverified: {output_pr_id}: bad_shape", file=sys.stderr)
            break
        if not isinstance(payload, dict):
            print(f"ci_runs_unverified: {output_pr_id}: bad_shape", file=sys.stderr)
            break
        if payload.get("errors"):
            print(f"ci_runs_unverified: {output_pr_id}: graphql_errors", file=sys.stderr)
            break
        try:
            page_ids, has_next, end_cursor, page_overflow = extract_check_suite_run_ids(payload.get("data"))
        except _BadShapeError:
            print(f"ci_runs_unverified: {output_pr_id}: bad_shape", file=sys.stderr)
            break
        expected_ids.update(page_ids)
        suites_overflow = suites_overflow or page_overflow
        if has_next and end_cursor is not None:
            cursor = end_cursor
        else:
            break
    if suites_overflow:
        print(f"ci_runs_unverified: {output_pr_id}: suites_overflow", file=sys.stderr)
    return expected_ids


def _backfill_missing_runs(
    *,
    pr_repo: str,
    pr_id: str,
    output_pr_id: str,
    head_ref: str,
    pr_head_repo_id: int,
    missing_ids: list[int],
    runner: Callable[[list[str]], Any],
    sleeper: Callable[[float], None],
    time_func: Callable[[], float],
    execute_with_retry: Callable[..., tuple[str, str, int]],
    parse_single_json: Callable[[str], Any],
) -> list[dict[str, Any]]:
    """Fetch individual missing runs, verify head identity, and ignore 404 responses."""
    backfilled: list[dict[str, Any]] = []
    for run_id in missing_ids:
        single_argv = ["gh", "api", f"/repos/{pr_repo}/actions/runs/{run_id}"]
        s_out, s_err, s_code = execute_with_retry(single_argv, runner, sleeper, time_func)
        if s_code != 0:
            if _is_not_found(s_err, s_out):
                continue
            raise ToolError(
                "gh_failed",
                f"failed to fetch workflow run {run_id} for {pr_id}: {s_err.strip()}",
            )
        try:
            run_obj = parse_single_json(s_out)
        except ToolError as e:
            raise ToolError("gh_failed", f"invalid JSON for workflow run {run_id} of {pr_id}: {e}") from e
        if not isinstance(run_obj, dict):
            raise ToolError("gh_failed", f"invalid workflow run payload for {run_id} of {pr_id}")

        if matches_head_identity(run_obj, head_ref, pr_head_repo_id):
            backfilled.append(run_obj)
            print(f"ci_runs_backfilled: {output_pr_id} run {run_id}", file=sys.stderr)

    return backfilled


def fetch_and_verify_workflow_runs(
    *,
    pr_repo: str,
    pr_num: int,
    pr_id: str,
    output_pr_id: str,
    head_ref: str,
    pr_head_repo_id: int | None,
    runner: Callable[[list[str]], Any],
    sleeper: Callable[[float], None],
    time_func: Callable[[], float],
    execute_with_retry: Callable[..., tuple[str, str, int]],
    parse_single_json: Callable[[str], Any],
    parse_paginated_pages: Callable[[str], list[Any]],
) -> list[dict[str, Any]]:
    """Fetch PR workflow runs with total_count verification and GraphQL checkSuites backfill."""
    raw_runs, capped = _fetch_runs_with_total_check(
        pr_repo=pr_repo, pr_id=pr_id, output_pr_id=output_pr_id, head_ref=head_ref,
        runner=runner, sleeper=sleeper, time_func=time_func,
        execute_with_retry=execute_with_retry, parse_paginated_pages=parse_paginated_pages,
    )
    if capped or not head_ref or pr_head_repo_id is None:
        return raw_runs
    expected_ids = _collect_check_suite_ids(
        pr_repo, pr_num, output_pr_id, runner, sleeper, time_func, execute_with_retry, parse_single_json,
    )
    fetched_ids = {
        r["id"] for r in raw_runs
        if isinstance(r, dict) and isinstance(r.get("id"), int) and not isinstance(r.get("id"), bool)
    }
    missing = sorted(expected_ids - fetched_ids)
    if missing:
        raw_runs.extend(_backfill_missing_runs(
            pr_repo=pr_repo, pr_id=pr_id, output_pr_id=output_pr_id,
            head_ref=head_ref, pr_head_repo_id=pr_head_repo_id, missing_ids=missing,
            runner=runner, sleeper=sleeper, time_func=time_func,
            execute_with_retry=execute_with_retry, parse_single_json=parse_single_json,
        ))
    return raw_runs
