"""Tests for taskquality.runs_check (issue #248, contracts C-1 through C-7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from taskquality.fetch import execute_with_retry, fetch_snapshot, parse_paginated_pages, parse_single_json
from taskquality.formats import ToolError
from taskquality.runs_check import (
    _BadShapeError,
    extract_check_suite_run_ids,
    fetch_and_verify_workflow_runs,
    parse_workflow_run_pages,
)


def _run_obj(
    run_id: int,
    *,
    head_branch: str = "feat-1",
    head_repo_id: int | None = 100,
    event: str = "pull_request",
    head_sha: str = "sha1",
) -> dict[str, Any]:
    obj: dict[str, Any] = {
        "id": run_id,
        "event": event,
        "head_branch": head_branch,
        "head_sha": head_sha,
        "run_attempt": 1,
        "status": "completed",
        "conclusion": "success",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:01:00Z",
        "pull_requests": [],
    }
    if head_repo_id is not None:
        obj["head_repository"] = {"id": head_repo_id}
    return obj


def _gql_payload(
    run_entries: list[tuple[int, str]],
    *,
    has_next_commits: bool = False,
    end_cursor: str | None = None,
    suites_overflow: bool = False,
) -> dict[str, Any]:
    cs_nodes = [{"workflowRun": {"databaseId": rid, "event": ev}} for rid, ev in run_entries]
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "commits": {
                        "pageInfo": {"hasNextPage": has_next_commits, "endCursor": end_cursor},
                        "nodes": [
                            {
                                "commit": {
                                    "checkSuites": {
                                        "pageInfo": {"hasNextPage": suites_overflow},
                                        "nodes": cs_nodes,
                                    }
                                }
                            }
                        ],
                    }
                }
            }
        }
    }


def _call_verify(
    runner,
    *,
    sleeper=None,
    head_ref: str = "feat-1",
    pr_head_repo_id: int | None = 100,
    pr_repo: str = "acme/widgets",
    pr_num: int = 10,
) -> list[dict[str, Any]]:
    sleeps: list[float] = []
    actual_sleeper = sleeper if sleeper is not None else sleeps.append
    return fetch_and_verify_workflow_runs(
        pr_repo=pr_repo,
        pr_num=pr_num,
        pr_id=f"{pr_repo}#{pr_num}",
        output_pr_id=f"{pr_repo}#{pr_num}",
        head_ref=head_ref,
        pr_head_repo_id=pr_head_repo_id,
        runner=runner,
        sleeper=actual_sleeper,
        time_func=lambda: 1000.0,
        execute_with_retry=execute_with_retry,
        parse_single_json=parse_single_json,
        parse_paginated_pages=parse_paginated_pages,
    )


def _make_e2e_runner(
    *,
    runs_responses: list[tuple[str, str, int]],
    gql_response: tuple[str, str, int] | None = None,
    single_run_responses: dict[int, tuple[str, str, int]] | None = None,
    head_repo_id: int | None = 100,
    head_ref: str = "feat-1",
):
    runs_calls = 0
    single_calls: list[int] = []
    gql_calls = 0

    def runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal runs_calls, gql_calls
        cmd = " ".join(argv)
        if "issues/11" in cmd and "comments" not in cmd:
            return json.dumps({
                "number": 11,
                "title": "Issue 11",
                "state": "closed",
                "created_at": "2026-01-01T00:00:00Z",
                "closed_at": "2026-01-03T00:00:00Z",
                "labels": [],
            }), "", 0
        if "issues/11/comments" in cmd:
            return "[]", "", 0
        if "pulls/10" in cmd and "/comments" not in cmd and "/reviews" not in cmd and "/commits" not in cmd:
            head: dict[str, Any] = {"sha": "sha1", "ref": head_ref}
            if head_repo_id is not None:
                head["repo"] = {"id": head_repo_id, "owner": {"login": "acme"}}
            return json.dumps({
                "number": 10,
                "base": {"repo": {"full_name": "acme/widgets"}},
                "head": head,
                "title": "PR 10",
                "body": "closes #11",
                "state": "closed",
                "draft": False,
                "created_at": "2026-01-01T00:00:00Z",
                "merged_at": "2026-01-02T00:00:00Z",
                "closed_at": "2026-01-02T00:00:00Z",
            }), "", 0
        if "pulls/10/comments" in cmd or "pulls/10/reviews" in cmd:
            return "[]", "", 0
        if "pulls/10/commits" in cmd:
            return json.dumps([{"sha": "sha1"}]), "", 0
        if "graphql" in cmd:
            if any("timelineItems" in a for a in argv):
                return json.dumps({
                    "data": {
                        "repository": {
                            "issue": {
                                "timelineItems": {
                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                    "nodes": [],
                                }
                            }
                        }
                    }
                }), "", 0
            gql_calls += 1
            if gql_response is not None:
                return gql_response
            return json.dumps(_gql_payload([])), "", 0
        if "/actions/runs?event=pull_request" in cmd:
            idx = min(runs_calls, len(runs_responses) - 1)
            runs_calls += 1
            return runs_responses[idx]
        if "/actions/runs/" in cmd and "/jobs" in cmd:
            return json.dumps({"total_count": 0, "jobs": []}), "", 0
        if "/actions/runs/" in cmd:
            tail = argv[-1].rsplit("/", 1)[-1]
            rid = int(tail)
            single_calls.append(rid)
            if single_run_responses and rid in single_run_responses:
                return single_run_responses[rid]
            return "", "Not Found (HTTP 404)", 1
        return "[]", "", 0

    return runner, lambda: (runs_calls, gql_calls, single_calls)


# ---------------------------------------------------------------------------
# C-1: total_count mismatch retries 2 times then fails, never writes/overwrites
# ---------------------------------------------------------------------------


def test_c1_total_count_mismatch_retries_and_does_not_overwrite(tmp_path: Path):
    out_file = tmp_path / "snap.json"
    out_file.write_text('{"sentinel": true}\n', encoding="utf-8")

    body = json.dumps({"total_count": 3, "workflow_runs": [_run_obj(1), _run_obj(2)]})
    runner, counts = _make_e2e_runner(runs_responses=[(body, "", 0)])
    sleeps: list[float] = []

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot(
            ticket="acme/widgets#11",
            out_path=out_file,
            explicit_prs=["acme/widgets#10"],
            runner=runner,
            sleeper=sleeps.append,
            time_func=lambda: 1000.0,
        )

    assert exc_info.value.code == "incomplete_pagination"
    assert sleeps == [2, 5]
    assert counts()[0] == 3
    assert out_file.read_text(encoding="utf-8") == '{"sentinel": true}\n'


# ---------------------------------------------------------------------------
# C-2: duplicate IDs across pages / total_count drift recover on retry
# ---------------------------------------------------------------------------


def test_c2_duplicate_ids_and_total_count_drift_recover():
    page1 = json.dumps({"total_count": 2, "workflow_runs": [_run_obj(1), _run_obj(2)]})
    page2 = json.dumps({"total_count": 3, "workflow_runs": [_run_obj(2)]})
    attempt1 = f"{page1}\n{page2}"
    attempt2 = json.dumps({"total_count": 3, "workflow_runs": [_run_obj(1), _run_obj(2), _run_obj(3)]})

    calls = 0
    sleeps: list[float] = []

    def runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal calls
        if "graphql" in argv:
            return json.dumps(_gql_payload([])), "", 0
        calls += 1
        return (attempt1, "", 0) if calls == 1 else (attempt2, "", 0)

    runs = _call_verify(runner, sleeper=sleeps.append)
    assert [r["id"] for r in runs] == [1, 2, 3]
    assert sleeps == [2]
    assert calls == 2


# ---------------------------------------------------------------------------
# C-3: > 1000 cap succeeds when fetched >= 1000, still retries/fails when < 1000
# ---------------------------------------------------------------------------


def test_c3_over_cap_with_1000_fetched_succeeds_without_retry(capsys: pytest.CaptureFixture[str]):
    thousand_runs = [_run_obj(i) for i in range(1, 1001)]
    body = json.dumps({"total_count": 1200, "workflow_runs": thousand_runs})
    calls = 0
    gql_calls = 0
    sleeps: list[float] = []

    def runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal calls, gql_calls
        if "graphql" in argv:
            gql_calls += 1
            return json.dumps(_gql_payload([])), "", 0
        calls += 1
        return body, "", 0

    runs = _call_verify(runner, sleeper=sleeps.append)
    assert len(runs) == 1000
    assert calls == 1
    assert gql_calls == 0
    assert sleeps == []
    assert "ci_runs_capped: acme/widgets#10 total_count=1200 fetched=1000 (cap=1000)" in capsys.readouterr().err


def test_c3_over_cap_below_1000_fetched_retries_and_fails():
    runs_900 = [_run_obj(i) for i in range(1, 901)]
    body = json.dumps({"total_count": 1200, "workflow_runs": runs_900})
    sleeps: list[float] = []
    calls = 0

    def runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal calls
        calls += 1
        return body, "", 0

    with pytest.raises(ToolError) as exc_info:
        _call_verify(runner, sleeper=sleeps.append)

    assert exc_info.value.code == "incomplete_pagination"
    assert calls == 3
    assert sleeps == [2, 5]


# ---------------------------------------------------------------------------
# C-4: malformed pages or invalid total_count raise incomplete_pagination
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pages",
    [
        [],
        ["not-a-dict"],
        [{}],
        [{"workflow_runs": "not-a-list"}],
        [{"total_count": -1, "workflow_runs": []}],
        [{"total_count": True, "workflow_runs": []}],
        [{"total_count": "3", "workflow_runs": []}],
    ],
)
def test_c4_bad_page_shape_or_total_count(pages: list[Any]):
    with pytest.raises(ToolError) as exc_info:
        parse_workflow_run_pages(pages, "acme/widgets#10")
    assert exc_info.value.code == "incomplete_pagination"


# ---------------------------------------------------------------------------
# C-5: second source finds missing run -> single GET backfill, no list retry
# ---------------------------------------------------------------------------


def test_c5_second_source_backfills_missing_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    out_file = tmp_path / "snap.json"
    list_body = json.dumps({"total_count": 1, "workflow_runs": [_run_obj(1)]})
    gql_body = json.dumps(_gql_payload([(1, "pull_request"), (2, "pull_request"), (3, "push")]))
    run2 = json.dumps(_run_obj(2, head_branch="feat-1", head_repo_id=100))

    runner, counts = _make_e2e_runner(
        runs_responses=[(list_body, "", 0)],
        gql_response=(gql_body, "", 0),
        single_run_responses={2: (run2, "", 0)},
    )

    snap = fetch_snapshot(
        ticket="acme/widgets#11",
        out_path=out_file,
        explicit_prs=["acme/widgets#10"],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )

    assert counts()[0] == 1
    assert counts()[2] == [2]
    pr_runs = snap["prs"][0]["ci_runs"]
    assert {r["run_id"] for r in pr_runs} == {1, 2}
    assert "ci_runs_backfilled: acme/widgets#10 run 2" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# C-6: stacked PR mismatch / 404 silently ignored; other error / bad JSON -> gh_failed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "single_resp",
    [
        (json.dumps(_run_obj(2, head_branch="other-branch", head_repo_id=100)), "", 0),
        (json.dumps(_run_obj(2, head_branch="feat-1", head_repo_id=999)), "", 0),
        (json.dumps(_run_obj(2, head_branch="feat-1", head_repo_id=None)), "", 0),
        ("", "gh: Not Found (HTTP 404)", 1),
    ],
)
def test_c6_mismatched_or_404_ignored(single_resp: tuple[str, str, int], capsys: pytest.CaptureFixture[str]):
    list_body = json.dumps({"total_count": 1, "workflow_runs": [_run_obj(1)]})
    gql_body = json.dumps(_gql_payload([(2, "pull_request")]))

    def runner(argv: list[str]) -> tuple[str, str, int]:
        cmd = " ".join(argv)
        if "graphql" in cmd:
            return gql_body, "", 0
        if "/actions/runs?event=pull_request" in cmd:
            return list_body, "", 0
        return single_resp

    runs = _call_verify(runner)
    assert [r["id"] for r in runs] == [1]
    assert "ci_runs_backfilled:" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "bad_resp",
    [
        ("", "gh: Internal Server Error (HTTP 500)", 1),
        ("{bad json", "", 0),
    ],
)
def test_c6_non_404_or_bad_json_raises_gh_failed(bad_resp: tuple[str, str, int]):
    list_body = json.dumps({"total_count": 1, "workflow_runs": [_run_obj(1)]})
    gql_body = json.dumps(_gql_payload([(2, "pull_request")]))

    def runner(argv: list[str]) -> tuple[str, str, int]:
        cmd = " ".join(argv)
        if "graphql" in cmd:
            return gql_body, "", 0
        if "/actions/runs?event=pull_request" in cmd:
            return list_body, "", 0
        return bad_resp

    with pytest.raises(ToolError) as exc_info:
        _call_verify(runner)
    assert exc_info.value.code == "gh_failed"


def test_c6_missing_head_repo_skips_graphql():
    list_body = json.dumps({"total_count": 1, "workflow_runs": [_run_obj(1)]})
    gql_calls = 0

    def runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal gql_calls
        if "graphql" in argv:
            gql_calls += 1
        return list_body, "", 0

    runs = _call_verify(runner, pr_head_repo_id=None)
    assert [r["id"] for r in runs] == [1]
    assert gql_calls == 0


# ---------------------------------------------------------------------------
# C-7: GraphQL non-rate-limit failures degrade; rate_limited propagates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gql_resp", "expected_reason"),
    [
        (("", "boom", 1), "graphql_failed"),
        ((json.dumps({"errors": [{"message": "oops"}]}), "", 0), "graphql_errors"),
        ((json.dumps({"data": {"repository": {"pullRequest": None}}}), "", 0), "bad_shape"),
        ((json.dumps({"data": {}}), "", 0), "bad_shape"),
        ((json.dumps(_gql_payload([], suites_overflow=True)), "", 0), "suites_overflow"),
    ],
)
def test_c7_graphql_non_rate_limit_degrades(
    gql_resp: tuple[str, str, int],
    expected_reason: str,
    capsys: pytest.CaptureFixture[str],
):
    list_body = json.dumps({"total_count": 1, "workflow_runs": [_run_obj(1)]})

    def runner(argv: list[str]) -> tuple[str, str, int]:
        if "graphql" in argv:
            return gql_resp
        return list_body, "", 0

    runs = _call_verify(runner)
    assert [r["id"] for r in runs] == [1]
    assert f"ci_runs_unverified: acme/widgets#10: {expected_reason}" in capsys.readouterr().err


def test_c7_graphql_rate_limit_raises():
    list_body = json.dumps({"total_count": 1, "workflow_runs": [_run_obj(1)]})
    rl_body = json.dumps({"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]})

    def runner(argv: list[str]) -> tuple[str, str, int]:
        if "graphql" in argv:
            return rl_body, "", 0
        return list_body, "", 0

    with pytest.raises(ToolError) as exc_info:
        _call_verify(runner, sleeper=lambda _: None)
    assert exc_info.value.code == "rate_limited"


def test_c7_extract_check_suite_run_ids_bad_shape():
    with pytest.raises(_BadShapeError):
        extract_check_suite_run_ids({"repository": {"pullRequest": {}}})


@pytest.mark.parametrize("bad_cursor", [None, "", 123])
def test_c7_has_next_page_without_valid_cursor_degrades(
    bad_cursor: object,
    capsys: pytest.CaptureFixture[str],
):
    list_body = json.dumps({"total_count": 1, "workflow_runs": [_run_obj(1)]})
    gql_body = json.dumps(_gql_payload([(1, "pull_request")], has_next_commits=True, end_cursor=bad_cursor))  # type: ignore[arg-type]

    def runner(argv: list[str]) -> tuple[str, str, int]:
        if "graphql" in argv:
            return gql_body, "", 0
        return list_body, "", 0

    runs = _call_verify(runner)
    assert [r["id"] for r in runs] == [1]
    assert "ci_runs_unverified: acme/widgets#10: bad_shape" in capsys.readouterr().err


@pytest.mark.parametrize(
    "bad_item",
    [
        "not-a-dict",
        {"event": "pull_request"},
        {"id": "123"},
        {"id": True},
    ],
)
def test_parse_workflow_run_pages_invalid_items(bad_item: object):
    with pytest.raises(ToolError) as exc_info:
        parse_workflow_run_pages([{"total_count": 1, "workflow_runs": [bad_item]}], "acme/widgets#10")
    assert exc_info.value.code == "incomplete_pagination"


def test_graphql_pagination_follows_cursor_and_backfills(capsys: pytest.CaptureFixture[str]):
    list_body = json.dumps({"total_count": 1, "workflow_runs": [_run_obj(1)]})
    page1 = json.dumps(_gql_payload([(1, "pull_request")], has_next_commits=True, end_cursor="c2"))
    page2 = json.dumps(_gql_payload([(2, "pull_request")], has_next_commits=False, end_cursor=None))
    gql_calls: list[list[str]] = []

    def runner(argv: list[str]) -> tuple[str, str, int]:
        if "graphql" in argv:
            gql_calls.append(argv)
            return (page1 if len(gql_calls) == 1 else page2), "", 0
        if argv[-1] == "/repos/acme/widgets/actions/runs/2":
            return json.dumps(_run_obj(2)), "", 0
        return list_body, "", 0

    runs = _call_verify(runner)
    assert [r["id"] for r in runs] == [1, 2]
    assert len(gql_calls) == 2
    assert "cursor=c2" in gql_calls[1]
    assert "ci_runs_backfilled: acme/widgets#10 run 2" in capsys.readouterr().err


def test_c7_complete_path_no_new_stderr_and_deterministic(
    tmp_path: Any,
    capsys: pytest.CaptureFixture[str],
):
    from taskquality.fetch import fetch_snapshot

    pr_detail = {
        "number": 10,
        "title": "Test PR",
        "state": "closed",
        "created_at": "2026-01-01T00:00:00Z",
        "closed_at": "2026-01-02T00:00:00Z",
        "merged_at": "2026-01-02T00:00:00Z",
        "head": {"ref": "feat", "sha": "abc123", "repo": {"id": 42, "owner": {"login": "acme"}}},
        "base": {"ref": "main"},
        "user": {"login": "alice"},
    }
    list_body = json.dumps({"total_count": 1, "workflow_runs": [_run_obj(1)]})
    gql_check = json.dumps(_gql_payload([(1, "pull_request")]))
    gql_timeline = json.dumps({
        "data": {
            "repository": {
                "issue": {
                    "timelineItems": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [{
                            "__typename": "ConnectedEvent",
                            "subject": {
                                "__typename": "PullRequest",
                                "number": 10,
                                "repository": {"nameWithOwner": "acme/widgets"},
                            },
                        }],
                    }
                }
            }
        }
    })
    checksuites_calls = 0

    def runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal checksuites_calls
        if argv[:3] == ["gh", "api", "graphql"]:
            if any("checkSuites" in a for a in argv):
                checksuites_calls += 1
                return gql_check, "", 0
            return gql_timeline, "", 0
        cmd = " ".join(argv)
        if "/actions/runs?" in cmd:
            return list_body, "", 0
        if "/pulls/10/commits" in cmd:
            return json.dumps([{"sha": "abc123"}]), "", 0
        if "/pulls/10" in cmd and "--paginate" not in argv:
            return json.dumps(pr_detail), "", 0
        if "/issues/10/comments" in cmd or "/pulls/10/reviews" in cmd:
            return "[]", "", 0
        return "{}", "", 0

    out1 = tmp_path / "snap1.json"
    out2 = tmp_path / "snap2.json"
    fetch_snapshot(
        "acme/widgets#10",
        out1,
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 0.0,
    )
    err1 = capsys.readouterr().err
    fetch_snapshot(
        "acme/widgets#10",
        out2,
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 0.0,
    )
    err2 = capsys.readouterr().err

    assert checksuites_calls == 2
    assert err1 == "" or all(line.startswith("jobs calls:") for line in err1.splitlines() if line)
    assert err2 == err1
    assert out1.read_bytes() == out2.read_bytes()
    snap = json.loads(out1.read_text())
    assert snap["schema_version"] == 1
    assert len(snap["prs"]) == 1

