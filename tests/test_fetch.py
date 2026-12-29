"""Tests for taskquality fetch, GitHub API interactions, and contracts C-F1 through C-F6."""

import copy
import json
from pathlib import Path
import re
import pytest

from taskquality.cli import main
from taskquality.fetch import check_rate_limit, fetch_snapshot
from taskquality.formats import ToolError, read_json_file, validate_snapshot
from taskquality.score import score_ticket
from taskquality.conventions import DEFAULT_CONFIG


# Helper synthetic responses matching §3.1 golden scenario
def make_golden_runner(
    comment_delay: int | None = None,
    order_reversed: bool = False,
    fork_pr_style: bool = True,
):
    """Factory creating an injected mock runner simulating GitHub API responses for acme/widgets#11."""
    # Timeline GraphQL response
    nodes = [
        {
            "__typename": "ConnectedEvent",
            "subject": {
                "__typename": "PullRequest",
                "number": 21,
                "repository": {"nameWithOwner": "acme/widgets"},
            },
        },
        {
            "__typename": "CrossReferencedEvent",
            "source": {
                "__typename": "PullRequest",
                "number": 30,
                "repository": {"nameWithOwner": "acme/widgets"},
            },
        },
    ]
    if order_reversed:
        nodes = list(reversed(nodes))

    graphql_resp = {
        "data": {
            "repository": {
                "issue": {
                    "timelineItems": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": nodes,
                    }
                }
            }
        }
    }

    # PR #21 details
    pr21_resp = {
        "id": 2100,
        "number": 21,
        "title": "Add widget cache",
        "body": "Closes #11",
        "state": "closed",
        "draft": False,
        "created_at": "2030-01-02T03:00:00Z",
        "merged_at": "2030-01-02T05:00:00Z",
        "closed_at": "2030-01-02T05:00:00Z",
        "head": {
            "sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "ref": "feature-cache",
        },
        "merge_commit_sha": "2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    }

    # PR #21 comments
    pr21_comments = [
        {
            "id": 501,
            "created_at": "2030-01-02T04:00:00Z",
            "body": "審查：vendor/model-x 結論：要修（head 0000000）\n詳細說明第二行\n第三行",
            "user": {"login": "alice"},
        },
        {
            "id": 502,
            "created_at": "2030-01-02T04:50:00Z",
            "body": "審查：vendor/model-x 結論：可以 merge（head 1111111）",
            "user": {"login": "bob"},
        },
    ]
    if order_reversed:
        pr21_comments = list(reversed(pr21_comments))

    # PR #21 reviews
    pr21_reviews = [
        {
            "id": 601,
            "submitted_at": "2030-01-02T04:55:00Z",
            "state": "APPROVED",
            "commit_id": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "body": "Looks good to me!",
            "user": {"login": "charlie"},
        }
    ]

    # PR #21 commits
    pr21_commits = [
        {"sha": "0000000ccccccccccccccccccccccccccccccccc"},
        {"sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
    ]

    # PR #21 actions runs: run 9001 and run 9002
    # In fork_pr_style, pull_requests is empty, matching via head_sha in commits
    pull_reqs_field = [] if fork_pr_style else [{"number": 21}]
    pr21_runs = [
        {
            "id": 9001,
            "name": "ci",
            "event": "pull_request",
            "head_sha": "0000000ccccccccccccccccccccccccccccccccc",
            "run_attempt": 1,
            "created_at": "2030-01-02T03:01:00Z",
            "status": "completed",
            "conclusion": "failure",
            "pull_requests": pull_reqs_field,
        },
        {
            "id": 9002,
            "name": "ci",
            "event": "pull_request",
            "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "run_attempt": 1,
            "created_at": "2030-01-02T04:41:00Z",
            "status": "completed",
            "conclusion": "success",
            "pull_requests": pull_reqs_field,
        },
    ]
    if order_reversed:
        pr21_runs = list(reversed(pr21_runs))

    # PR #30 details
    pr30_resp = {
        "id": 3000,
        "number": 30,
        "title": "Bump deps",
        "body": "see #11",
        "state": "closed",
        "draft": False,
        "created_at": "2030-01-02T03:30:00Z",
        "merged_at": "2030-01-02T03:40:00Z",
        "closed_at": "2030-01-02T03:40:00Z",
        "head": {
            "sha": "4444444eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
            "ref": "deps-bump",
        },
        "merge_commit_sha": "5555555fffffffffffffffffffffffffffffffff",
    }

    call_counts = {}

    def runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        call_counts[cmd_str] = call_counts.get(cmd_str, 0) + 1

        if re.search(r"/actions/runs/\d+/attempts/\d+/jobs", cmd_str):
            return json.dumps({"total_count": 0, "jobs": []}), "", 0

        if "graphql" in argv:
            return json.dumps(graphql_resp), "", 0

        # REST endpoints
        if "/repos/acme/widgets/pulls/21" in cmd_str and "--paginate" not in argv:
            return json.dumps(pr21_resp), "", 0

        if "/repos/acme/widgets/issues/21/comments" in cmd_str:
            return json.dumps(pr21_comments), "", 0

        if "/repos/acme/widgets/pulls/21/reviews" in cmd_str:
            return json.dumps(pr21_reviews), "", 0

        if "/repos/acme/widgets/pulls/21/commits" in cmd_str:
            return json.dumps(pr21_commits), "", 0

        if "/repos/acme/widgets/actions/runs" in cmd_str and ("branch=feature-cache" in cmd_str or "branch=feature%2Dcache" in cmd_str or "branch=" in cmd_str):
            return json.dumps({"workflow_runs": pr21_runs}), "", 0

        if "/repos/acme/widgets/pulls/30" in cmd_str and "--paginate" not in argv:
            return json.dumps(pr30_resp), "", 0

        if "/repos/acme/widgets/issues/30/comments" in cmd_str:
            return "[]", "", 0

        if "/repos/acme/widgets/pulls/30/reviews" in cmd_str:
            return "[]", "", 0

        if "/repos/acme/widgets/pulls/30/commits" in cmd_str:
            return json.dumps([{"sha": "4444444eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"}]), "", 0

        if "/repos/acme/widgets/actions/runs" in cmd_str and "branch=deps-bump" in cmd_str:
            return json.dumps({"workflow_runs": []}), "", 0

        raise ValueError(f"unhandled mock gh call: {argv}")

    return runner


def test_c_f1_snapshot_format_and_determinism(tmp_path: Path):
    """C-F1: Injected runner returning synthetic responses generates §3.1 snapshot; arrays sorted deterministically; different response orders yield byte-identical output; fork PR CI matching via commit SHA works."""
    out_file1 = tmp_path / "snap1.json"
    out_file2 = tmp_path / "snap2.json"

    runner1 = make_golden_runner(order_reversed=False, fork_pr_style=True)
    snap1 = fetch_snapshot(
        ticket="acme/widgets#11",
        out_path=out_file1,
        runner=runner1,
    )

    runner2 = make_golden_runner(order_reversed=True, fork_pr_style=True)
    snap2 = fetch_snapshot(
        ticket="acme/widgets#11",
        out_path=out_file2,
        runner=runner2,
    )

    # 1. Byte-identical outputs regardless of upstream response order
    bytes1 = out_file1.read_bytes()
    bytes2 = out_file2.read_bytes()
    assert bytes1 == bytes2

    # 2. Conforms to §3.1 format
    validate_snapshot(snap1)
    assert snap1["kind"] == "taskquality-snapshot"
    assert snap1["schema_version"] == 1
    assert snap1["ticket"] == "acme/widgets#11"
    assert len(snap1["prs"]) == 2

    pr21 = snap1["prs"][0]
    assert pr21["id"] == "acme/widgets#21"
    assert pr21["title"] == "Add widget cache"
    assert pr21["body"] == "Closes #11"
    assert pr21["state"] == "closed"
    assert pr21["draft"] is False
    assert pr21["created_at"] == "2030-01-02T03:00:00Z"
    assert pr21["merged_at"] == "2030-01-02T05:00:00Z"
    assert pr21["closed_at"] == "2030-01-02T05:00:00Z"
    assert pr21["head_sha"] == "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    assert pr21["merge_commit_sha"] == "2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

    # Comments: only first_line, sorted by (created_at, id)
    assert len(pr21["comments"]) == 2
    assert pr21["comments"][0] == {
        "id": 501,
        "created_at": "2030-01-02T04:00:00Z",
        "first_line": "審查：vendor/model-x 結論：要修（head 0000000）",
    }
    assert pr21["comments"][1] == {
        "id": 502,
        "created_at": "2030-01-02T04:50:00Z",
        "first_line": "審查：vendor/model-x 結論：可以 merge（head 1111111）",
    }

    # Reviews: no body, sorted by (submitted_at, id)
    assert len(pr21["reviews"]) == 1
    assert pr21["reviews"][0] == {
        "id": 601,
        "submitted_at": "2030-01-02T04:55:00Z",
        "state": "APPROVED",
        "commit_id": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    }

    # CI runs: fork PR matched via commit SHA, sorted by (created_at, run_id, run_attempt)
    assert len(pr21["ci_runs"]) == 2
    assert pr21["ci_runs"][0] == {
        "run_id": 9001,
        "workflow": "ci",
        "event": "pull_request",
        "head_sha": "0000000ccccccccccccccccccccccccccccccccc",
        "run_attempt": 1,
        "created_at": "2030-01-02T03:01:00Z",
        "status": "completed",
        "conclusion": "failure",
        "jobs": [],
        "jobs_total_count": 0,
    }
    assert pr21["ci_runs"][1] == {
        "run_id": 9002,
        "workflow": "ci",
        "event": "pull_request",
        "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "run_attempt": 1,
        "created_at": "2030-01-02T04:41:00Z",
        "status": "completed",
        "conclusion": "success",
        "jobs": [],
        "jobs_total_count": 0,
    }

    # PR #30
    pr30 = snap1["prs"][1]
    assert pr30["id"] == "acme/widgets#30"
    assert pr30["comments"] == []
    assert pr30["reviews"] == []
    assert pr30["ci_runs"] == []

    # 3. Snapshot can be cleanly consumed by taskquality score
    report = score_ticket(snap1, input_data=None, config=DEFAULT_CONFIG)
    assert report["kind"] == "taskquality-report"
    assert report["ticket"] == "acme/widgets#11"
    assert report["metrics"]["prs_merged"] == 1
    assert report["metrics"]["review_first_pass"] == {"num": 0, "den": 1}


def test_c_f2_pagination_success_and_failure(tmp_path: Path):
    """C-F2: Pagination: runner returns 2 pages -> all collected in snapshot; page 2 failure -> exit 2 incomplete_pagination and --out not left / preserved."""
    out_file = tmp_path / "snap_page.json"
    sentinel_file = tmp_path / "sentinel.json"
    sentinel_content = b'{"sentinel": true}\n'
    sentinel_file.write_bytes(sentinel_content)

    page1_graphql = {
        "data": {
            "repository": {
                "issue": {
                    "timelineItems": {
                        "pageInfo": {"hasNextPage": True, "endCursor": "cursor_p2"},
                        "nodes": [
                            {
                                "__typename": "ConnectedEvent",
                                "subject": {
                                    "__typename": "PullRequest",
                                    "number": 21,
                                    "repository": {"nameWithOwner": "acme/widgets"},
                                },
                            }
                        ],
                    }
                }
            }
        }
    }

    page2_graphql = {
        "data": {
            "repository": {
                "issue": {
                    "timelineItems": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "__typename": "CrossReferencedEvent",
                                "source": {
                                    "__typename": "PullRequest",
                                    "number": 30,
                                    "repository": {"nameWithOwner": "acme/widgets"},
                                },
                            }
                        ],
                    }
                }
            }
        }
    }

    # Success case: 2 pages of GraphQL timeline
    def success_page_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        if "graphql" in argv:
            if "cursor=cursor_p2" in cmd_str:
                return json.dumps(page2_graphql), "", 0
            return json.dumps(page1_graphql), "", 0
        # Mock other calls using golden runner
        return make_golden_runner()(argv)

    snap = fetch_snapshot("acme/widgets#11", out_file, runner=success_page_runner)
    assert len(snap["prs"]) == 2
    assert {p["id"] for p in snap["prs"]} == {"acme/widgets#21", "acme/widgets#30"}
    assert out_file.exists()

    # Failure case 1: Page 2 of GraphQL fails -> ToolError incomplete_pagination and out file not written
    def fail_p2_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        if "graphql" in argv:
            if "cursor=cursor_p2" in cmd_str:
                return "", "network error on page 2", 1
            return json.dumps(page1_graphql), "", 0
        return make_golden_runner()(argv)

    non_existent_out = tmp_path / "never_created.json"
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", non_existent_out, runner=fail_p2_runner)
    assert exc_info.value.code == "incomplete_pagination"
    assert not non_existent_out.exists()

    # Failure case 2: Pre-existing file is NOT overwritten when pagination fails
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", sentinel_file, runner=fail_p2_runner)
    assert exc_info.value.code == "incomplete_pagination"
    assert sentinel_file.read_bytes() == sentinel_content


def test_c_f3_rate_limiting(tmp_path: Path):
    """C-F3: Rate limit: runner returns 429 with Retry-After: 1 then 200 -> succeeds, sleeper called once with arg 1; consecutive 4x 429 -> rate_limited, sleeper called 3 times."""
    out_file = tmp_path / "snap_rl.json"
    sleep_calls = []

    def mock_sleeper(seconds: float):
        sleep_calls.append(seconds)

    # 1. 429 then success
    rl_then_ok_calls = 0

    def rl_then_ok_runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal rl_then_ok_calls
        rl_then_ok_calls += 1
        if rl_then_ok_calls == 1:
            return "HTTP/1.1 429 Too Many Requests\nRetry-After: 1\n\nRate limit exceeded", "", 429
        return make_golden_runner()(argv)

    snap = fetch_snapshot(
        "acme/widgets#11",
        out_file,
        runner=rl_then_ok_runner,
        sleeper=mock_sleeper,
    )
    assert snap["ticket"] == "acme/widgets#11"
    assert sleep_calls == [1]

    # 2. 4 consecutive 429s -> ToolError rate_limited
    sleep_calls.clear()

    def always_rl_runner(argv: list[str]) -> tuple[str, str, int]:
        return "HTTP/1.1 429 Too Many Requests\nRetry-After: 5\n\nRate limit exceeded", "", 429

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot(
            "acme/widgets#11",
            out_file,
            runner=always_rl_runner,
            sleeper=mock_sleeper,
        )
    assert exc_info.value.code == "rate_limited"
    assert sleep_calls == [5, 5, 5]


def test_c_f4_no_private_info_and_filtered_fields(tmp_path: Path):
    """C-F4: Comments store only first line; review does not store body; snapshot contains no author names, accounts, fetch timestamps."""
    out_file = tmp_path / "snap_filtered.json"
    snap = fetch_snapshot("acme/widgets#11", out_file, runner=make_golden_runner())

    content = out_file.read_text(encoding="utf-8")
    # Verify no author accounts from the mock data leaked into JSON
    assert "alice" not in content
    assert "bob" not in content
    assert "charlie" not in content
    assert "Looks good to me!" not in content
    assert "詳細說明第二行" not in content
    assert "fetched_at" not in content
    assert "user" not in content
    assert "author" not in content

    pr21 = snap["prs"][0]
    # Comments only have id, created_at, first_line
    for c in pr21["comments"]:
        assert set(c.keys()) == {"id", "created_at", "first_line"}
        assert "\n" not in c["first_line"]

    # Reviews only have id, submitted_at, state, commit_id
    for r in pr21["reviews"]:
        assert set(r.keys()) == {"id", "submitted_at", "state", "commit_id"}


def test_c_f5_gh_unavailable_and_not_found(tmp_path: Path):
    """C-F5: gh not found -> gh_unavailable; issue not found -> not_found."""
    out_file = tmp_path / "snap_err.json"

    # 1. gh executable not found
    def missing_gh_runner(argv: list[str]):
        raise FileNotFoundError("gh")

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, runner=missing_gh_runner)
    assert exc_info.value.code == "gh_unavailable"

    # 2. Issue not found via GraphQL NOT_FOUND error
    def not_found_graphql_runner(argv: list[str]) -> tuple[str, str, int]:
        resp = {
            "data": {"repository": None},
            "errors": [
                {
                    "type": "NOT_FOUND",
                    "message": "Could not resolve to an Issue with the number of 11.",
                }
            ],
        }
        return json.dumps(resp), "", 0

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, runner=not_found_graphql_runner)
    assert exc_info.value.code == "not_found"

    # 3. Explicit PR not found (404)
    def pr_not_found_runner(argv: list[str]) -> tuple[str, str, int]:
        if "graphql" in argv:
            # issue exists, but has no PRs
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
        if "/pulls/999" in " ".join(argv):
            return "HTTP/1.1 404 Not Found\n\n{'message': 'Not Found'}", "Not Found", 1
        return make_golden_runner()(argv)

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot(
            "acme/widgets#11",
            out_file,
            explicit_prs=["acme/widgets#999"],
            runner=pr_not_found_runner,
        )
    assert exc_info.value.code == "not_found"


def test_c_f6_search_repo_filtering_and_explicit_pr(tmp_path: Path):
    """C-F6: --search-repo filters candidate PRs from other repos; --pr explicitly specified PR always included."""
    out_file = tmp_path / "snap_c_f6.json"

    # GraphQL timeline returns PRs from acme/widgets and other/repo
    def multi_repo_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        if "graphql" in argv:
            return json.dumps({
                "data": {
                    "repository": {
                        "issue": {
                            "timelineItems": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [
                                    {
                                        "__typename": "ConnectedEvent",
                                        "subject": {
                                            "__typename": "PullRequest",
                                            "number": 21,
                                            "repository": {"nameWithOwner": "acme/widgets"},
                                        },
                                    },
                                    {
                                        "__typename": "ConnectedEvent",
                                        "subject": {
                                            "__typename": "PullRequest",
                                            "number": 50,
                                            "repository": {"nameWithOwner": "other/repo"},
                                        },
                                    },
                                ],
                            }
                        }
                    }
                }
            }), "", 0

        if "/repos/other/repo/pulls/88" in cmd_str:
            return json.dumps({
                "id": 8800,
                "number": 88,
                "title": "Explicit PR from other repo",
                "body": "Fixes acme/widgets#11",
                "state": "closed",
                "draft": False,
                "created_at": "2030-01-02T02:00:00Z",
                "merged_at": "2030-01-02T02:30:00Z",
                "closed_at": "2030-01-02T02:30:00Z",
                "head": {"sha": "8888888888888888888888888888888888888888", "ref": "other-fix"},
                "merge_commit_sha": "9999999999999999999999999999999999999999",
            }), "", 0

        if "/repos/other/repo/issues/88/comments" in cmd_str:
            return "[]", "", 0
        if "/repos/other/repo/pulls/88/reviews" in cmd_str:
            return "[]", "", 0
        if "/repos/other/repo/pulls/88/commits" in cmd_str:
            return json.dumps([{"sha": "8888888888888888888888888888888888888888"}]), "", 0
        if "/repos/other/repo/actions/runs" in cmd_str:
            return json.dumps({"workflow_runs": []}), "", 0

        return make_golden_runner()(argv)

    # When search_repos=["acme/widgets"]:
    # other/repo#50 is excluded from candidate PRs
    # but other/repo#88 is explicitly given via explicit_prs, so it MUST be included!
    snap = fetch_snapshot(
        ticket="acme/widgets#11",
        out_path=out_file,
        search_repos=["acme/widgets"],
        explicit_prs=["other/repo#88"],
        runner=multi_repo_runner,
    )

    pr_ids = [p["id"] for p in snap["prs"]]
    assert "acme/widgets#21" in pr_ids
    assert "other/repo#50" not in pr_ids  # Filtered out by search_repo!
    assert "other/repo#88" in pr_ids      # Explicitly included!


def test_cli_fetch_bad_arguments_and_out_unwritable(tmp_path: Path, monkeypatch, capsys):
    """Test CLI error handling: bad arguments, invalid ticket / PR, unwritable out path, and successful CLI run."""
    monkeypatch.setattr("taskquality.fetch.default_runner", make_golden_runner())

    # 1. Invalid ticket format
    code = main(["fetch", "--ticket", "invalid_ticket", "--out", str(tmp_path / "out.json")])
    assert code == 2
    err = capsys.readouterr().err
    assert "error bad_arguments:" in err

    # 2. Invalid PR format
    code = main(["fetch", "--ticket", "acme/widgets#11", "--pr", "not_a_pr", "--out", str(tmp_path / "out.json")])
    assert code == 2
    err = capsys.readouterr().err
    assert "error bad_arguments:" in err

    # 3. Invalid search-repo format
    code = main(["fetch", "--ticket", "acme/widgets#11", "--search-repo", "not_a_repo", "--out", str(tmp_path / "out.json")])
    assert code == 2
    err = capsys.readouterr().err
    assert "error bad_arguments:" in err

    # 4. Out path is an existing directory
    out_dir = tmp_path / "dir_as_out"
    out_dir.mkdir()
    code = main(["fetch", "--ticket", "acme/widgets#11", "--out", str(out_dir)])
    assert code == 2
    err = capsys.readouterr().err
    assert "error out_unwritable:" in err

    # 5. Successful CLI run
    success_out = tmp_path / "cli_success.json"
    code = main(["fetch", "--ticket", "acme/widgets#11", "--out", str(success_out)])
    assert code == 0
    assert success_out.exists()
    snap = json.loads(success_out.read_text(encoding="utf-8"))
    assert snap["ticket"] == "acme/widgets#11"


# --- Tests for BRIEF-11b2-fix requirements (Items 1, 2, 3, 5) ---


def test_item1_check_rate_limit_code_zero_ignores_429_and_403(tmp_path: Path):
    """Item 1: check_rate_limit must not treat 429/403 in stdout as rate limit when code == 0; no sleep, no retry."""
    # 1. Unit tests on check_rate_limit
    assert check_rate_limit(stdout='{"body": "Fixes #429 and #403", "id": 429}', stderr="", code=0) == (False, None, None)
    assert check_rate_limit(stdout='429 403\nRetry-After: 60', stderr="warning 429", code=0) == (False, None, None)
    assert check_rate_limit(stdout='x-ratelimit-reset: 9999999999\n429\n403', stderr="", code=0) == (False, None, None)

    # 2. End-to-end fetch_snapshot where PR body/comment/id contain standalone 429 and 403 numbers
    sleep_calls = []

    def mock_sleeper(seconds: float):
        sleep_calls.append(seconds)

    golden = make_golden_runner()

    def code_zero_with_numbers_runner(argv: list[str]) -> tuple[str, str, int]:
        out, err, code = golden(argv)
        # Inject standalone 429 and 403 into PR body and comments
        if "/repos/acme/widgets/pulls/21" in " ".join(argv) and "--paginate" not in argv:
            data = json.loads(out)
            data["title"] = "Fix issue 429"
            data["body"] = "Resolves #429 and addresses 403 vulnerability"
            return json.dumps(data), err, 0
        if "/repos/acme/widgets/issues/21/comments" in " ".join(argv):
            data = json.loads(out)
            data.append({
                "id": 429,
                "created_at": "2030-01-02T04:15:00Z",
                "body": "Comment mentions error 429 and HTTP 403 code",
                "user": {"login": "eve"},
            })
            return json.dumps(data), err, 0
        return out, err, code

    out_file = tmp_path / "snap_code0.json"
    snap = fetch_snapshot(
        ticket="acme/widgets#11",
        out_path=out_file,
        runner=code_zero_with_numbers_runner,
        sleeper=mock_sleeper,
    )
    validate_snapshot(snap)
    assert len(sleep_calls) == 0  # Crucial: did NOT sleep or retry
    assert snap["prs"][0]["title"] == "Fix issue 429"
    assert "429 and addresses 403" in snap["prs"][0]["body"]
    comment_ids = [c["id"] for c in snap["prs"][0]["comments"]]
    assert 429 in comment_ids


def test_item2_run_attempt_supplement_and_ci_runs_sorting(tmp_path: Path):
    """Item 2: run_attempt > 1 fetches /actions/runs/{id}/attempts/{k} and sorts ci_runs by (created_at, run_id, run_attempt)."""
    attempt_endpoint_calls = []

    def multi_attempt_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        if re.search(r"/actions/runs/\d+/attempts/\d+/jobs", cmd_str):
            return json.dumps({"total_count": 0, "jobs": []}), "", 0
        if "/repos/acme/widgets/actions/runs/9001/attempts/" in cmd_str:
            attempt_endpoint_calls.append(cmd_str)
            # Return attempt 1 for run 9001
            att1 = {
                "id": 9001,
                "name": "ci",
                "event": "pull_request",
                "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "run_attempt": 1,
                "created_at": "2030-01-02T03:00:00Z",
                "status": "completed",
                "conclusion": "failure",
            }
            return json.dumps(att1), "", 0

        if "/repos/acme/widgets/actions/runs" in cmd_str:
            # Workflow runs list returns:
            # Run 9001 currently at attempt 2 (created at 03:30)
            # Run 9002 at attempt 1 (created at 03:15)
            runs = [
                {
                    "id": 9001,
                    "name": "ci",
                    "event": "pull_request",
                    "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "run_attempt": 2,
                    "created_at": "2030-01-02T03:30:00Z",
                    "status": "completed",
                    "conclusion": "success",
                    "pull_requests": [{"number": 21}],
                },
                {
                    "id": 9002,
                    "name": "ci",
                    "event": "pull_request",
                    "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "run_attempt": 1,
                    "created_at": "2030-01-02T03:15:00Z",
                    "status": "completed",
                    "conclusion": "failure",
                    "pull_requests": [{"number": 21}],
                },
            ]
            return json.dumps({"workflow_runs": runs}), "", 0

        return make_golden_runner()(argv)

    out_file = tmp_path / "snap_attempts.json"
    snap = fetch_snapshot(
        ticket="acme/widgets#11",
        out_path=out_file,
        runner=multi_attempt_runner,
    )
    validate_snapshot(snap)

    # 1. Verify attempt endpoint was called
    assert any("/actions/runs/9001/attempts/1" in c for c in attempt_endpoint_calls)

    # 2. Verify all attempts are collected in ci_runs
    pr21 = snap["prs"][0]
    ci_runs = pr21["ci_runs"]
    assert len(ci_runs) == 3

    # 3. Verify deterministic sorting: (created_at, run_id, run_attempt)
    # 03:00 -> run 9001, attempt 1
    # 03:15 -> run 9002, attempt 1
    # 03:30 -> run 9001, attempt 2
    assert ci_runs[0]["run_id"] == 9001
    assert ci_runs[0]["run_attempt"] == 1
    assert ci_runs[0]["created_at"] == "2030-01-02T03:00:00Z"
    assert ci_runs[0]["conclusion"] == "failure"

    assert ci_runs[1]["run_id"] == 9002
    assert ci_runs[1]["run_attempt"] == 1
    assert ci_runs[1]["created_at"] == "2030-01-02T03:15:00Z"
    assert ci_runs[1]["conclusion"] == "failure"

    assert ci_runs[2]["run_id"] == 9001
    assert ci_runs[2]["run_attempt"] == 2
    assert ci_runs[2]["created_at"] == "2030-01-02T03:30:00Z"
    assert ci_runs[2]["conclusion"] == "success"

    # 4. Verify score_ticket works with supplemented attempts
    report = score_ticket(snap, input_data=None, config=DEFAULT_CONFIG)
    assert report["kind"] == "taskquality-report"


def test_item2_rate_limit_403_and_x_ratelimit_reset_with_time_func_and_cap(tmp_path: Path):
    """Item 2: 403 + x-ratelimit-reset branch with injected time_func and 60-second single sleep cap."""
    # Subcase A: x-ratelimit-reset 25 seconds ahead -> sleep 25s, then succeeds
    sleep_calls = []

    def mock_sleeper(seconds: float):
        sleep_calls.append(seconds)

    current_simulated_time = 1_000_000.0

    def mock_time_func() -> float:
        return current_simulated_time

    attempt_count = 0

    def rl_403_runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count == 1:
            err_msg = "HTTP/1.1 403 Forbidden\nx-ratelimit-reset: 1000025\n\nRate limit exceeded"
            return "", err_msg, 403
        return make_golden_runner()(argv)

    out_file1 = tmp_path / "snap_rl_403.json"
    snap1 = fetch_snapshot(
        "acme/widgets#11",
        out_file1,
        runner=rl_403_runner,
        sleeper=mock_sleeper,
        time_func=mock_time_func,
    )
    assert snap1["ticket"] == "acme/widgets#11"
    assert sleep_calls == [25]  # 1000025 - 1000000 = 25s

    # Subcase B: x-ratelimit-reset 120 seconds ahead -> sleep capped at 60s
    sleep_calls.clear()
    attempt_count = 0

    def rl_403_cap_runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count == 1:
            err_msg = "HTTP/1.1 403 Forbidden\nx-ratelimit-reset: 1000120\n\nRate limit exceeded"
            return "", err_msg, 403
        return make_golden_runner()(argv)

    out_file2 = tmp_path / "snap_rl_cap.json"
    snap2 = fetch_snapshot(
        "acme/widgets#11",
        out_file2,
        runner=rl_403_cap_runner,
        sleeper=mock_sleeper,
        time_func=mock_time_func,
    )
    assert snap2["ticket"] == "acme/widgets#11"
    assert sleep_calls == [60]  # min(120, 60) = 60s

    # Subcase C: consecutive 403 + x-ratelimit-reset -> rate_limited error after 3 retries
    sleep_calls.clear()

    def always_403_runner(argv: list[str]) -> tuple[str, str, int]:
        return "", "HTTP/1.1 403 Forbidden\nx-ratelimit-reset: 1000080\n\nRate limit", 403

    out_file3 = tmp_path / "snap_rl_fail.json"
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot(
            "acme/widgets#11",
            out_file3,
            runner=always_403_runner,
            sleeper=mock_sleeper,
            time_func=mock_time_func,
        )
    assert exc_info.value.code == "rate_limited"
    assert sleep_calls == [60, 60, 60]  # capped at 60s each retry


def test_item3_rest_paginate_multiple_chunks_collected(tmp_path: Path):
    """Item 3: REST --paginate concatenates multiple JSON arrays and {"workflow_runs": [...]} chunks into snapshot."""
    # Chunked comments: two arrays
    chunk1_comments = [
        {"id": 501, "created_at": "2030-01-02T04:00:00Z", "body": "First page comment", "user": {"login": "alice"}}
    ]
    chunk2_comments = [
        {"id": 502, "created_at": "2030-01-02T04:30:00Z", "body": "Second page comment", "user": {"login": "bob"}}
    ]
    paginated_comments_raw = f"{json.dumps(chunk1_comments)}\n{json.dumps(chunk2_comments)}"

    # Chunked workflow runs: two {"workflow_runs": [...]} objects
    run1 = {
        "id": 9001,
        "name": "ci",
        "event": "pull_request",
        "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "run_attempt": 1,
        "created_at": "2030-01-02T03:01:00Z",
        "status": "completed",
        "conclusion": "failure",
        "pull_requests": [{"number": 21}],
    }
    run2 = {
        "id": 9002,
        "name": "ci",
        "event": "pull_request",
        "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "run_attempt": 1,
        "created_at": "2030-01-02T04:41:00Z",
        "status": "completed",
        "conclusion": "success",
        "pull_requests": [{"number": 21}],
    }
    paginated_runs_raw = f"{json.dumps({'workflow_runs': [run1]})}\n{json.dumps({'workflow_runs': [run2]})}"

    def paginate_chunks_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        if "/repos/acme/widgets/issues/21/comments" in cmd_str:
            return paginated_comments_raw, "", 0
        if "/repos/acme/widgets/actions/runs" in cmd_str and "branch=feature-cache" in cmd_str:
            return paginated_runs_raw, "", 0
        return make_golden_runner()(argv)

    out_file = tmp_path / "snap_paginated_chunks.json"
    snap = fetch_snapshot("acme/widgets#11", out_file, runner=paginate_chunks_runner)
    validate_snapshot(snap)

    pr21 = snap["prs"][0]
    # Verify both comments collected
    assert len(pr21["comments"]) == 2
    assert pr21["comments"][0]["id"] == 501
    assert pr21["comments"][1]["id"] == 502

    # Verify both workflow runs collected
    assert len(pr21["ci_runs"]) == 2
    assert pr21["ci_runs"][0]["run_id"] == 9001
    assert pr21["ci_runs"][1]["run_id"] == 9002


def test_item3_rest_paginate_truncated_and_bad_json_fails(tmp_path: Path):
    """Item 3: Truncated or malformed JSON in paginated output raises incomplete_pagination and --out is not created/modified."""
    # 1. Truncated comments output
    def truncated_comments_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        if "/repos/acme/widgets/issues/21/comments" in cmd_str:
            # Chunk 1 ok, chunk 2 truncated
            return '[{"id": 501, "created_at": "2030-01-02T04:00:00Z", "body": "ok"}]\n[{"id": 502', "", 0
        return make_golden_runner()(argv)

    out_file1 = tmp_path / "never_created_comments.json"
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file1, runner=truncated_comments_runner)
    assert exc_info.value.code == "incomplete_pagination"
    assert not out_file1.exists()

    # Pre-existing file is preserved
    sentinel_file = tmp_path / "sentinel_comments.json"
    sentinel_content = b'{"preserved": true}\n'
    sentinel_file.write_bytes(sentinel_content)
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", sentinel_file, runner=truncated_comments_runner)
    assert exc_info.value.code == "incomplete_pagination"
    assert sentinel_file.read_bytes() == sentinel_content

    # 2. Truncated workflow runs output
    def truncated_runs_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        if "/repos/acme/widgets/actions/runs" in cmd_str and "branch=feature-cache" in cmd_str:
            return '{"workflow_runs": [{"id": 9001}]}\n{"workflow_runs": [', "", 0
        return make_golden_runner()(argv)

    out_file2 = tmp_path / "never_created_runs.json"
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file2, runner=truncated_runs_runner)
    assert exc_info.value.code == "incomplete_pagination"
    assert not out_file2.exists()


def test_item5_fetch_snapshot_direct_bad_explicit_prs(tmp_path: Path):
    """Item 5: fetch_snapshot directly called with invalid explicit_prs or search_repos raises bad_arguments."""
    out_file = tmp_path / "snap_unused.json"

    # 1. Invalid PR format string
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, explicit_prs=["invalid_pr_string"])
    assert exc_info.value.code == "bad_arguments"

    # 2. Non-string PR identifier
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, explicit_prs=[123])
    assert exc_info.value.code == "bad_arguments"

    # 3. Invalid search-repo format
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, search_repos=["no_slash_repo"])
    assert exc_info.value.code == "bad_arguments"


# --- Regression tests for BRIEF-19 (H1, H2, L1, M1, M2, M3, L2, L3, L4) ---


def test_h1_timeline_issue_source_ignored(tmp_path: Path):
    """H1: Only timeline items with __typename == 'PullRequest' are collected; Issue sources are ignored and /pulls/<num> is never called."""
    out_file = tmp_path / "snap_h1.json"
    pulls_called = []

    def mock_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        if "graphql" in cmd_str:
            resp = {
                "data": {
                    "repository": {
                        "issue": {
                            "timelineItems": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [
                                    {
                                        "__typename": "ConnectedEvent",
                                        "subject": {
                                            "__typename": "PullRequest",
                                            "number": 21,
                                            "repository": {"nameWithOwner": "acme/widgets"},
                                        },
                                    },
                                    {
                                        "__typename": "CrossReferencedEvent",
                                        "source": {
                                            "__typename": "Issue",
                                            "number": 7,
                                            "repository": {"nameWithOwner": "acme/widgets"},
                                        },
                                    },
                                ],
                            }
                        }
                    }
                }
            }
            return json.dumps(resp), "", 0

        if "/repos/acme/widgets/pulls/7" in cmd_str:
            pulls_called.append(7)
            return "", "gh: Not Found (HTTP 404)", 1

        if "/repos/acme/widgets/pulls/21" in cmd_str and "--paginate" not in argv:
            pulls_called.append(21)

        return make_golden_runner()(argv)

    snap = fetch_snapshot("acme/widgets#11", out_file, runner=mock_runner)
    assert 7 not in pulls_called, "Should never call /pulls/7 for an Issue timeline source"
    assert 21 in pulls_called
    assert len(snap["prs"]) == 1
    assert snap["prs"][0]["id"] == "acme/widgets#21"


def test_h2_rate_limit_real_gh_stderr_403(tmp_path: Path):
    """H2: Real gh failure format `gh: <msg> (HTTP 403)` with 'rate limit' in msg and no headers waits 60s and retries."""
    out_file = tmp_path / "snap_h2_403.json"
    sleep_calls = []

    def mock_sleeper(sec: float):
        sleep_calls.append(sec)

    attempts = 0

    def mock_runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return "", "gh: API rate limit exceeded for user (HTTP 403)", 1
        return make_golden_runner()(argv)

    snap = fetch_snapshot("acme/widgets#11", out_file, runner=mock_runner, sleeper=mock_sleeper)
    assert snap["ticket"] == "acme/widgets#11"
    assert sleep_calls == [60]


def test_h2_rate_limit_real_gh_stderr_429(tmp_path: Path):
    """H2: Real gh failure format `gh: Too Many Requests (HTTP 429)` without headers waits 60s and retries."""
    out_file = tmp_path / "snap_h2_429.json"
    sleep_calls = []

    def mock_sleeper(sec: float):
        sleep_calls.append(sec)

    attempts = 0

    def mock_runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return "", "gh: Too Many Requests (HTTP 429)", 1
        return make_golden_runner()(argv)

    snap = fetch_snapshot("acme/widgets#11", out_file, runner=mock_runner, sleeper=mock_sleeper)
    assert snap["ticket"] == "acme/widgets#11"
    assert sleep_calls == [60]


def test_h2_forbidden_403_without_rate_limit_not_retried(tmp_path: Path):
    """H2: HTTP 403 error without 'rate limit' in message is treated as normal gh_failed and not retried."""
    out_file = tmp_path / "snap_h2_forbidden.json"
    sleep_calls = []

    def mock_sleeper(sec: float):
        sleep_calls.append(sec)

    def mock_runner(argv: list[str]) -> tuple[str, str, int]:
        if "/repos/acme/widgets/pulls/21" in " ".join(argv) and "--paginate" not in argv:
            return "", "gh: Forbidden (HTTP 403)", 1
        return make_golden_runner()(argv)

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, runner=mock_runner, sleeper=mock_sleeper)
    assert exc_info.value.code == "gh_failed"
    assert len(sleep_calls) == 0


def test_l1_rate_limit_429_code_no_headers_waits_60s(tmp_path: Path):
    """L1: HTTP 429 without headers waits fixed 60s instead of 1s."""
    out_file = tmp_path / "snap_l1.json"
    sleep_calls = []

    def mock_sleeper(sec: float):
        sleep_calls.append(sec)

    attempts = 0

    def mock_runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return "Too Many Requests", "", 429
        return make_golden_runner()(argv)

    snap = fetch_snapshot("acme/widgets#11", out_file, runner=mock_runner, sleeper=mock_sleeper)
    assert snap["ticket"] == "acme/widgets#11"
    assert sleep_calls == [60]


def test_m1_rest_pagination_failure_raises_incomplete_pagination(tmp_path: Path):
    """M1: REST pagination calls returning non-zero code raise incomplete_pagination regardless of error message."""
    endpoints = [
        "/repos/acme/widgets/issues/21/comments",
        "/repos/acme/widgets/pulls/21/reviews",
        "/repos/acme/widgets/pulls/21/commits",
        "/repos/acme/widgets/actions/runs",
    ]

    for ep in endpoints:
        out_file = tmp_path / f"snap_m1_{ep.split('/')[-1]}.json"

        def mock_runner(argv: list[str], failed_ep=ep) -> tuple[str, str, int]:
            if failed_ep in " ".join(argv):
                return "", "gh: Server Error (HTTP 502)", 1
            return make_golden_runner()(argv)

        with pytest.raises(ToolError) as exc_info:
            fetch_snapshot("acme/widgets#11", out_file, runner=mock_runner)
        assert exc_info.value.code == "incomplete_pagination", f"Expected incomplete_pagination for {ep}"
        assert not out_file.exists()


def test_m2_graphql_rate_limited_retry_success_and_exhausted(tmp_path: Path):
    """M2: GraphQL errors with type RATE_LIMITED trigger rate limit retries."""
    out_file = tmp_path / "snap_m2.json"
    sleep_calls = []

    def mock_sleeper(sec: float):
        sleep_calls.append(sec)

    # 1. Success on 2nd attempt
    attempts = 0

    def mock_runner_success(argv: list[str]) -> tuple[str, str, int]:
        nonlocal attempts
        if "graphql" in argv:
            attempts += 1
            if attempts == 1:
                rl_resp = {"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}
                return json.dumps(rl_resp), "", 0
        return make_golden_runner()(argv)

    snap = fetch_snapshot("acme/widgets#11", out_file, runner=mock_runner_success, sleeper=mock_sleeper)
    assert snap["ticket"] == "acme/widgets#11"
    assert sleep_calls == [60]

    # 2. Exhaustion after 3 retries (4 attempts)
    sleep_calls.clear()

    def mock_runner_exhaust(argv: list[str]) -> tuple[str, str, int]:
        if "graphql" in argv:
            rl_resp = {"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}
            return json.dumps(rl_resp), "", 0
        return make_golden_runner()(argv)

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, runner=mock_runner_exhaust, sleeper=mock_sleeper)
    assert exc_info.value.code == "rate_limited"
    assert sleep_calls == [60, 60, 60]


def test_m3_pr_id_case_insensitive_deduplication(tmp_path: Path):
    """M3: PR id deduplicated by (owner/repo.lower(), number) and output id uses canonical casing from API."""
    out_file = tmp_path / "snap_m3.json"
    fetch_counts = {"21": 0}

    def mock_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv)
        if "/repos/" in cmd_str and "/pulls/21" in cmd_str and "--paginate" not in argv:
            fetch_counts["21"] += 1
            golden_out, err, code = make_golden_runner()(argv)
            data = json.loads(golden_out)
            data["base"] = {"repo": {"full_name": "acme/widgets"}}
            return json.dumps(data), err, code
        return make_golden_runner()(argv)

    snap = fetch_snapshot(
        ticket="acme/widgets#11",
        out_path=out_file,
        explicit_prs=["ACME/Widgets#21", "acme/WIDGETS#21"],
        runner=mock_runner,
    )
    pr_ids = [p["id"] for p in snap["prs"]]
    assert pr_ids == ["acme/widgets#21", "acme/widgets#30"]
    assert fetch_counts["21"] == 1


def test_l2_atomic_write_failure_closes_before_unlink(tmp_path: Path, monkeypatch):
    """L2: In atomic write error path, temporary file is closed before unlinking."""
    import tempfile
    out_file = tmp_path / "snap_l2.json"
    events = []

    real_named_temp = tempfile.NamedTemporaryFile

    def spy_named_temp(*args, **kwargs):
        f = real_named_temp(*args, **kwargs)
        orig_close = f.close
        orig_unlink = Path.unlink

        def spy_close():
            events.append("close")
            return orig_close()

        def spy_unlink(self_path, *uargs, **ukwargs):
            events.append("unlink")
            return orig_unlink(self_path, *uargs, **ukwargs)

        f.close = spy_close
        monkeypatch.setattr(Path, "unlink", spy_unlink)
        return f

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", spy_named_temp)
    monkeypatch.setattr("os.fsync", lambda fd: (_ for _ in ()).throw(OSError("simulated disk error")))

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, runner=make_golden_runner())
    assert exc_info.value.code == "out_unwritable"
    assert events == ["close", "unlink"]


def test_l3_missing_fields_and_unrecognized_returns_converted_to_tool_error(tmp_path: Path, monkeypatch, capsys):
    """L3: Missing API fields or non-ToolError exceptions in runner become ToolError and exit 2 in CLI."""
    out_file = tmp_path / "snap_l3.json"

    # 1. Missing created_at in PR response
    def missing_created_at_runner(argv: list[str]) -> tuple[str, str, int]:
        out, err, code = make_golden_runner()(argv)
        if "/repos/acme/widgets/pulls/21" in " ".join(argv) and "--paginate" not in argv:
            data = json.loads(out)
            del data["created_at"]
            return json.dumps(data), err, code
        return out, err, code

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, runner=missing_created_at_runner)
    assert exc_info.value.code == "gh_failed"

    # 2. Missing id in actions run
    def missing_run_id_runner(argv: list[str]) -> tuple[str, str, int]:
        out, err, code = make_golden_runner()(argv)
        if "/repos/acme/widgets/actions/runs" in " ".join(argv):
            data = json.loads(out)
            del data["id"]
            return json.dumps([data]), err, code
        return out, err, code

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, runner=missing_run_id_runner)
    assert exc_info.value.code == "gh_failed"

    # 3. CLI exit code 2 on non-ToolError exception in fetch_snapshot
    def boom(*args, **kwargs):
        raise RuntimeError("line1\nline2")

    monkeypatch.setattr("taskquality.cli.fetch_snapshot", boom)
    rc = main(["fetch", "--ticket", "acme/widgets#11", "--out", str(out_file)])
    assert rc == 2
    err = capsys.readouterr().err
    assert err == "taskquality: error gh_failed: line1\\nline2\n"


def test_l4_out_parent_directory_not_exists_raises_out_unwritable(tmp_path: Path):
    """L4: If parent directory of --out does not exist, raises out_unwritable and does not create it."""
    nonexistent_dir = tmp_path / "no" / "such" / "dir"
    out_file = nonexistent_dir / "snapshot.json"

    assert not nonexistent_dir.exists()
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, runner=make_golden_runner())
    assert exc_info.value.code == "out_unwritable"
    assert "parent directory does not exist" in exc_info.value.message
    assert not nonexistent_dir.exists()


def test_explicit_pr_canonical_casing_from_api(tmp_path: Path):
    """Low 1: Explicit PR with non-canonical casing uses base.repo.full_name for output PR id."""
    out_file = tmp_path / "snap_canonical.json"

    def mock_runner(argv: list[str]) -> tuple[str, str, int]:
        cmd_str = " ".join(argv).lower()
        if "99" in cmd_str:
            if "pulls/99" in cmd_str and "--paginate" not in argv:
                pr_data = {
                    "base": {"repo": {"full_name": "acme/widgets"}},
                    "head": {"sha": "abc99", "ref": "feat-99"},
                    "title": "PR 99",
                    "body": "closes #11",
                    "state": "closed",
                    "draft": False,
                    "created_at": "2026-01-01T00:00:00Z",
                    "merged_at": "2026-01-02T00:00:00Z",
                    "closed_at": "2026-01-02T00:00:00Z",
                }
                return json.dumps(pr_data), "", 0
            if "actions/runs" in cmd_str:
                return json.dumps({"total_count": 0, "workflow_runs": []}), "", 0
            return "[]", "", 0
        return make_golden_runner()(argv)

    snap = fetch_snapshot(
        ticket="acme/widgets#11",
        out_path=out_file,
        explicit_prs=["ACME/WIDGETS#99"],
        runner=mock_runner,
    )
    pr_ids = [p["id"] for p in snap["prs"]]
    assert "acme/widgets#99" in pr_ids
    assert "ACME/WIDGETS#99" not in pr_ids


def test_retry_after_capped_at_60_seconds(tmp_path: Path):
    """Low 2: Retry-After greater than 60 seconds is capped at 60 seconds sleep."""
    out_file = tmp_path / "snap_ra_cap.json"
    sleep_calls = []
    attempt_count = 0

    def rl_runner(argv: list[str]) -> tuple[str, str, int]:
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count == 1:
            err_msg = "HTTP/1.1 429 Too Many Requests\nRetry-After: 120\n(HTTP 429)"
            return "", err_msg, 429
        return make_golden_runner()(argv)

    snap = fetch_snapshot(
        "acme/widgets#11",
        out_file,
        runner=rl_runner,
        sleeper=sleep_calls.append,
    )
    assert snap["ticket"] == "acme/widgets#11"
    assert sleep_calls == [60]


def test_invalid_run_attempt_raises_gh_failed(tmp_path: Path):
    """Low 3: Invalid non-integer run_attempt raises gh_failed ToolError."""
    out_file = tmp_path / "snap_bad_attempt.json"

    def bad_attempt_runner(argv: list[str]) -> tuple[str, str, int]:
        out, err, code = make_golden_runner()(argv)
        if "/repos/acme/widgets/actions/runs" in " ".join(argv):
            data = json.loads(out)
            data["workflow_runs"][0]["run_attempt"] = "not_an_int"
            return json.dumps(data), err, code
        return out, err, code

    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot("acme/widgets#11", out_file, runner=bad_attempt_runner)
    assert exc_info.value.code == "gh_failed"
    assert "invalid workflow run_attempt" in exc_info.value.message




# --- #101 PR-1: job snapshots (C-1..C-5, C-28) -------------------------------

HEAD_SHA = "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _fake_job(
    job_id: int,
    status: str = "completed",
    conclusion="success",
    started_at="2030-01-02T04:41:10Z",
    completed_at="2030-01-02T04:43:10Z",
) -> dict:
    """A GitHub-like job object carrying fields that must not reach the snapshot."""
    return {
        "id": job_id,
        "name": f"job-{job_id}",
        "status": status,
        "conclusion": conclusion,
        "started_at": started_at,
        "completed_at": completed_at,
        "runner_id": 9,
        "runner_name": "runner-x",
        "runner_group_name": "default",
        "labels": ["ubuntu-latest"],
        "steps": [{"name": "run", "status": "completed"}],
        "html_url": "https://example.invalid/job",
    }


def _fake_run(
    run_id: int,
    pr_num: int,
    attempt: int = 1,
    *,
    name: str = "ci",
    event: str = "pull_request",
    status: str = "completed",
    conclusion="success",
    created_at: str = "2030-01-02T03:01:00Z",
) -> dict:
    return {
        "id": run_id,
        "name": name,
        "event": event,
        "head_sha": HEAD_SHA,
        "run_attempt": attempt,
        "created_at": created_at,
        "status": status,
        "conclusion": conclusion,
        "pull_requests": [{"number": pr_num}],
    }


def make_snapshot_runner(prs, jobs_pages=None, attempt_meta=None, calls=None):
    """Minimal fake GitHub API runner for #101 fetch tests.

    prs: list of {"id": "owner/repo#num", "runs": [...], "head_ref": optional str}
    jobs_pages: {(repo, run_id, attempt): pages}; pages is a list of page dicts,
                a raw string, or (raw_string, exit_code).
    attempt_meta: {(repo, run_id, attempt): metadata dict}
    calls: optional dict counting each argv string (jobs pagination counts once).
    """
    jobs_pages = jobs_pages or {}
    attempt_meta = attempt_meta or {}
    calls = {} if calls is None else calls
    by_ref = {}
    for pr in prs:
        repo, num = pr["id"].split("#")
        by_ref[pr.get("head_ref") or f"pr-{num}"] = pr

    def runner(argv: list[str]) -> tuple[str, str, int]:
        cmd = " ".join(argv)
        calls[cmd] = calls.get(cmd, 0) + 1

        if "graphql" in argv:
            nodes = []
            for pr in prs:
                repo, num = pr["id"].split("#")
                nodes.append({
                    "__typename": "ConnectedEvent",
                    "subject": {
                        "__typename": "PullRequest",
                        "number": int(num),
                        "repository": {"nameWithOwner": repo},
                    },
                })
            return json.dumps({
                "data": {"repository": {"issue": {"timelineItems": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": nodes,
                }}}}
            }), "", 0

        m = re.search(r"/repos/([^/]+/[^/]+)/actions/runs/(\d+)/attempts/(\d+)/jobs", cmd)
        if m:
            key = (m.group(1), int(m.group(2)), int(m.group(3)))
            pages = jobs_pages[key]
            if isinstance(pages, tuple):
                return pages[0], "", pages[1]
            if isinstance(pages, str):
                return pages, "", 0
            return "\n".join(json.dumps(page) for page in pages), "", 0

        m = re.search(r"/repos/([^/]+/[^/]+)/actions/runs/(\d+)/attempts/(\d+)$", cmd)
        if m:
            key = (m.group(1), int(m.group(2)), int(m.group(3)))
            return json.dumps(attempt_meta[key]), "", 0

        m = re.search(r"/repos/([^/]+/[^/]+)/actions/runs\?", cmd)
        if m:
            branch = re.search(r"[?&]branch=([^&]+)", cmd)
            pr = by_ref[branch.group(1)]
            return json.dumps({"workflow_runs": pr.get("runs", [])}), "", 0

        m = re.search(r"/repos/([^/]+/[^/]+)/pulls/(\d+)$", cmd)
        if m and "--paginate" not in argv:
            repo, num = m.group(1), int(m.group(2))
            ref = f"pr-{num}"
            for candidate_ref, pr in by_ref.items():
                if pr["id"] == f"{repo}#{num}":
                    ref = candidate_ref
                    break
            return json.dumps({
                "id": num * 100,
                "number": num,
                "title": "Closes #11",
                "body": "",
                "state": "closed",
                "draft": False,
                "created_at": "2030-01-02T03:00:00Z",
                "merged_at": "2030-01-02T05:00:00Z",
                "closed_at": "2030-01-02T05:00:00Z",
                "head": {"sha": HEAD_SHA, "ref": ref},
                "merge_commit_sha": "2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                "base": {"repo": {"full_name": repo}},
            }), "", 0

        if "/comments" in cmd or "/reviews" in cmd or "/commits" in cmd:
            return "[]", "", 0

        raise ValueError(f"unhandled mock gh call: {argv}")

    return runner


def _jobs_url_calls(calls: dict) -> int:
    return sum(n for cmd, n in calls.items() if re.search(r"/actions/runs/\d+/attempts/\d+/jobs", cmd))


def _attempt_url_calls(calls: dict) -> dict:
    out = {}
    for cmd, n in calls.items():
        m = re.search(r"/actions/runs/(\d+)/attempts/(\d+)$", cmd)
        if m:
            out[(int(m.group(1)), int(m.group(2)))] = out.get((int(m.group(1)), int(m.group(2))), 0) + n
    return out


def test_i101_snapshot_jobs_shape(tmp_path: Path):
    """C-1: snapshot stores the four job keys plus jobs_total_count; extra job keys never appear."""
    calls = {}
    prs = [{
        "id": "acme/widgets#21",
        "runs": [_fake_run(9101, 21, created_at="2030-01-02T03:01:00Z"),
                 _fake_run(9102, 21, created_at="2030-01-02T03:02:00Z")],
    }]
    jobs_pages = {
        ("acme/widgets", 9101, 1): [{
            "total_count": 2,
            "jobs": [
                _fake_job(1, started_at="2030-01-02T04:41:10Z", completed_at="2030-01-02T04:43:10Z"),
                _fake_job(2, conclusion="failure",
                          started_at="2030-01-02T04:41:15Z", completed_at="2030-01-02T04:42:16Z"),
            ],
        }],
        ("acme/widgets", 9102, 1): [{"jobs": []}],
    }
    out_file = tmp_path / "snap_jobs.json"
    snap = fetch_snapshot(
        "acme/widgets#11", out_file,
        runner=make_snapshot_runner(prs, jobs_pages, calls=calls),
    )

    assert set(snap) == {"kind", "schema_version", "ticket", "ticket_labels", "prs"}
    assert snap["schema_version"] == 1

    ci_runs = snap["prs"][0]["ci_runs"]
    assert [r["run_id"] for r in ci_runs] == [9101, 9102]

    first = ci_runs[0]
    assert first["jobs_total_count"] == 2
    assert len(first["jobs"]) == 2
    for job in first["jobs"]:
        assert set(job) == {"status", "conclusion", "started_at", "completed_at"}
    assert first["jobs"][0] == {
        "status": "completed",
        "conclusion": "success",
        "started_at": "2030-01-02T04:41:10Z",
        "completed_at": "2030-01-02T04:43:10Z",
    }
    assert not any(key in out_file.read_text(encoding="utf-8")
                   for key in ("runner_id", "runner_name", "runner_group_name", "steps", "html_url", "job-"))

    # No total_count in any page -> the key is absent.
    assert "jobs_total_count" not in ci_runs[1]
    assert ci_runs[1]["jobs"] == []


def test_i101_jobs_calls_deduped_per_fetch(tmp_path: Path):
    """C-2: one attempt shared by two PRs is fetched once and both ci_runs carry the same jobs."""
    calls = {}
    shared = _fake_run(9001, 21)
    prs = [
        {"id": "acme/widgets#21", "runs": [shared]},
        {"id": "acme/widgets#22", "runs": [dict(shared, pull_requests=[{"number": 22}])]},
    ]
    jobs_pages = {("acme/widgets", 9001, 1): [{
        "total_count": 1,
        "jobs": [_fake_job(1, started_at="2030-01-02T04:41:10Z", completed_at="2030-01-02T04:43:10Z")],
    }]}
    snap = fetch_snapshot(
        "acme/widgets#11", tmp_path / "dedupe.json",
        runner=make_snapshot_runner(prs, jobs_pages, calls=calls),
    )
    assert _jobs_url_calls(calls) == 1
    jobs_21 = snap["prs"][0]["ci_runs"][0]["jobs"]
    jobs_22 = snap["prs"][1]["ci_runs"][0]["jobs"]
    assert jobs_21 == jobs_22 and len(jobs_21) == 1


def test_i101_jobs_multirepo_and_repeat_fetch(tmp_path: Path):
    """C-2: the cache key includes the repo, and a second fetch does not reuse the first."""
    calls = {}
    prs = [
        {"id": "acme/widgets#21", "runs": [_fake_run(9001, 21)]},
        {"id": "acme/gadgets#22", "runs": [_fake_run(9001, 22)]},
    ]
    jobs_pages = {
        ("acme/widgets", 9001, 1): [{"total_count": 1, "jobs": [_fake_job(11)]}],
        ("acme/gadgets", 9001, 1): [{"total_count": 1, "jobs": [_fake_job(
            22, started_at="2030-01-02T05:00:00Z", completed_at="2030-01-02T05:05:00Z")]}],
    }
    runner = make_snapshot_runner(prs, jobs_pages, calls=calls)
    snap = fetch_snapshot("acme/widgets#11", tmp_path / "a.json", runner=runner)
    assert _jobs_url_calls(calls) == 2

    widgets_jobs = next(p for p in snap["prs"] if p["id"] == "acme/widgets#21")["ci_runs"][0]["jobs"]
    gadgets_jobs = next(p for p in snap["prs"] if p["id"] == "acme/gadgets#22")["ci_runs"][0]["jobs"]
    assert widgets_jobs[0]["completed_at"] == "2030-01-02T04:43:10Z"
    assert gadgets_jobs[0]["completed_at"] == "2030-01-02T05:05:00Z"

    fetch_snapshot("acme/widgets#11", tmp_path / "b.json", runner=runner)
    assert _jobs_url_calls(calls) == 4


def test_i101_jobs_per_expanded_attempt(tmp_path: Path):
    """C-2: each expanded attempt gets its own jobs; metadata calls stay per PR."""
    calls = {}
    run = _fake_run(9200, 21, attempt=3)
    prs = [
        {"id": "acme/widgets#21", "runs": [run]},
        {"id": "acme/widgets#22", "runs": [dict(run, pull_requests=[{"number": 22}])]},
    ]
    attempt_meta = {
        ("acme/widgets", 9200, 1): dict(run, run_attempt=1, created_at="2030-01-02T03:00:00Z"),
        ("acme/widgets", 9200, 2): dict(run, run_attempt=2, created_at="2030-01-02T03:10:00Z"),
    }
    jobs_pages = {
        ("acme/widgets", 9200, 1): [{"total_count": 1, "jobs": [_fake_job(
            101, started_at="2030-01-02T03:00:10Z", completed_at="2030-01-02T03:01:10Z")]}],
        ("acme/widgets", 9200, 2): [{"total_count": 1, "jobs": [_fake_job(
            102, started_at="2030-01-02T03:10:10Z", completed_at="2030-01-02T03:12:10Z")]}],
        ("acme/widgets", 9200, 3): [{"total_count": 1, "jobs": [_fake_job(
            103, started_at="2030-01-02T03:20:10Z", completed_at="2030-01-02T03:20:40Z")]}],
    }
    snap = fetch_snapshot(
        "acme/widgets#11", tmp_path / "attempts.json",
        runner=make_snapshot_runner(prs, jobs_pages, attempt_meta, calls=calls),
    )
    assert len(snap["prs"][0]["ci_runs"]) == 3
    by_attempt = {r["run_attempt"]: r["jobs"] for r in snap["prs"][0]["ci_runs"]}
    assert by_attempt[1][0]["completed_at"] == "2030-01-02T03:01:10Z"
    assert by_attempt[2][0]["completed_at"] == "2030-01-02T03:12:10Z"
    assert by_attempt[3][0]["completed_at"] == "2030-01-02T03:20:40Z"

    assert _jobs_url_calls(calls) == 3
    metadata_calls = _attempt_url_calls(calls)
    assert metadata_calls[(9200, 1)] == 2  # existing behaviour: once per PR, not deduped
    assert metadata_calls[(9200, 2)] == 2


def test_i101_jobs_pagination(tmp_path: Path):
    """C-3: two pages are merged by job id and jobs_total_count is the page maximum."""
    calls = {}
    prs = [{"id": "acme/widgets#21", "runs": [_fake_run(9300, 21)]}]
    jobs_pages = {("acme/widgets", 9300, 1): [
        {"total_count": 4, "jobs": [_fake_job(1), _fake_job(2)]},
        {"total_count": 3, "jobs": [_fake_job(3)]},
    ]}
    snap = fetch_snapshot(
        "acme/widgets#11", tmp_path / "pages.json",
        runner=make_snapshot_runner(prs, jobs_pages, calls=calls),
    )
    run = snap["prs"][0]["ci_runs"][0]
    assert len(run["jobs"]) == 3
    assert run["jobs_total_count"] == 4
    assert _jobs_url_calls(calls) == 1  # one gh invocation, paginated


def test_i101_jobs_pagination_failure_is_atomic(tmp_path: Path):
    """C-3: duplicate ids, bad pages and non-zero exits fail without touching --out."""
    prs = [{"id": "acme/widgets#21", "runs": [_fake_run(9400, 21)]}]
    bad_cases = {
        "duplicate": [{"total_count": 2, "jobs": [_fake_job(1)]},
                      {"total_count": 2, "jobs": [_fake_job(1)]}],
        "no_jobs_array": [{"total_count": 1}],
        "not_object": ["not-an-object"],
        "bad_json": '{"jobs": [1,',
        "bad_total_count": [{"total_count": "3", "jobs": []}],
        "null_total_count": [{"total_count": None, "jobs": []}],
    }
    for name, pages in bad_cases.items():
        out = tmp_path / f"{name}.json"
        with pytest.raises(ToolError) as exc_info:
            fetch_snapshot(
                "acme/widgets#11", out,
                runner=make_snapshot_runner(prs, {("acme/widgets", 9400, 1): pages}),
            )
        assert exc_info.value.code == "incomplete_pagination", name
        assert "9400" in exc_info.value.message and "1" in exc_info.value.message
        assert not out.exists()

    # Non-zero gh exit on the jobs call.
    out = tmp_path / "nonzero.json"
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot(
            "acme/widgets#11", out,
            runner=make_snapshot_runner(
                prs, {("acme/widgets", 9400, 1): ("", 1)}),
        )
    assert exc_info.value.code == "incomplete_pagination"

    # A pre-existing file is preserved.
    sentinel = tmp_path / "sentinel.json"
    sentinel.write_bytes(b'{"sentinel": true}\n')
    with pytest.raises(ToolError):
        fetch_snapshot(
            "acme/widgets#11", sentinel,
            runner=make_snapshot_runner(
                prs, {("acme/widgets", 9400, 1): bad_cases["duplicate"]}),
        )
    assert sentinel.read_bytes() == b'{"sentinel": true}\n'


def test_i101_jobs_empty_body_is_failure(tmp_path: Path):
    """M-1: a successful but empty jobs response is not evidence of zero jobs."""
    prs = [{"id": "acme/widgets#21", "runs": [_fake_run(9401, 21)]}]
    for name, body in (("empty", ""), ("blank", "   \n")):
        out = tmp_path / f"{name}.json"
        out.write_bytes(b'{"sentinel": true}\n')
        with pytest.raises(ToolError) as exc_info:
            fetch_snapshot(
                "acme/widgets#11", out,
                runner=make_snapshot_runner(prs, {("acme/widgets", 9401, 1): body}),
            )
        assert exc_info.value.code == "incomplete_pagination", name
        assert "9401" in exc_info.value.message and "1" in exc_info.value.message
        assert out.read_bytes() == b'{"sentinel": true}\n'

    # A genuine empty jobs page with total_count still succeeds.
    out = tmp_path / "legal_empty.json"
    snap = fetch_snapshot(
        "acme/widgets#11", out,
        runner=make_snapshot_runner(
            prs, {("acme/widgets", 9401, 1): [{"jobs": [], "total_count": 0}]}),
    )
    run = snap["prs"][0]["ci_runs"][0]
    assert run["jobs"] == [] and run["jobs_total_count"] == 0


def test_i101_snapshot_deterministic_with_jobs(tmp_path: Path):
    """C-4: reversing job and page order yields byte-identical snapshots."""
    prs = [{"id": "acme/widgets#21", "runs": [_fake_run(9500, 21)]}]
    jobs = [_fake_job(1), _fake_job(2, conclusion="failure",
                                    started_at="2030-01-02T04:41:15Z",
                                    completed_at="2030-01-02T04:42:16Z"),
            _fake_job(3)]
    first_pages = [{"total_count": 3, "jobs": jobs[:2]}, {"total_count": 3, "jobs": jobs[2:]}]
    second_pages = [{"total_count": 3, "jobs": list(reversed(jobs[2:]))},
                    {"total_count": 3, "jobs": list(reversed(jobs[:2]))}]

    out1 = tmp_path / "one.json"
    out2 = tmp_path / "two.json"
    fetch_snapshot("acme/widgets#11", out1,
                   runner=make_snapshot_runner(prs, {("acme/widgets", 9500, 1): first_pages}))
    fetch_snapshot("acme/widgets#11", out2,
                   runner=make_snapshot_runner(prs, {("acme/widgets", 9500, 1): second_pages}))
    assert out1.read_bytes() == out2.read_bytes()


def _snapshot_with_runs(runs, jobs_value=None):
    snap = {
        "kind": "taskquality-snapshot",
        "schema_version": 1,
        "ticket": "acme/widgets#11",
        "prs": [{
            "id": "acme/widgets#21",
            "title": "Closes #11",
            "body": "",
            "state": "closed",
            "created_at": "2030-01-02T03:00:00Z",
            "merged_at": "2030-01-02T05:00:00Z",
            "head_sha": HEAD_SHA,
            "comments": [],
            "reviews": [],
            "ci_runs": runs,
        }],
    }
    return snap


def _validate_one_run(run):
    validate_snapshot(_snapshot_with_runs([run]))


def test_i101_validate_jobs_optional():
    """C-5: jobs/jobs_total_count are optional; well-formed new data is accepted."""
    # (a) old snapshot without jobs
    _validate_one_run({"run_id": 1, "workflow": "ci", "head_sha": HEAD_SHA, "run_attempt": 1,
                       "created_at": "2030-01-02T03:00:00Z", "status": "completed",
                       "conclusion": "success"})
    # (b) empty jobs
    _validate_one_run({"run_id": 1, "workflow": "ci", "head_sha": HEAD_SHA, "run_attempt": 1,
                       "created_at": "2030-01-02T03:00:00Z", "status": "completed",
                       "conclusion": "success", "jobs": []})
    # (c) all four keys, null conclusion, null times
    _validate_one_run({"run_id": 1, "workflow": "ci", "head_sha": HEAD_SHA, "run_attempt": 1,
                       "created_at": "2030-01-02T03:00:00Z", "status": "completed",
                       "conclusion": "success", "jobs": [
                           {"status": "queued", "conclusion": None,
                            "started_at": None, "completed_at": None}]})
    # (d) fractional seconds
    _validate_one_run({"run_id": 1, "workflow": "ci", "head_sha": HEAD_SHA, "run_attempt": 1,
                       "created_at": "2030-01-02T03:00:00Z", "status": "completed",
                       "conclusion": "success", "jobs": [
                           {"status": "completed", "conclusion": "success",
                            "started_at": "2030-01-02T04:41:10.999Z",
                            "completed_at": "2030-01-02T04:41:11.001Z"}]})
    # (e) jobs_total_count valid or missing, plus extra job keys and odd events
    _validate_one_run({"run_id": 1, "workflow": "ci", "head_sha": HEAD_SHA, "run_attempt": 1,
                       "created_at": "2030-01-02T03:00:00Z", "status": "completed",
                       "conclusion": "success", "event": 42, "jobs_total_count": 0,
                       "jobs": [{"status": "completed", "conclusion": None, "extra": {"x": 1}}]})
    _validate_one_run({"run_id": 1, "workflow": "ci", "head_sha": HEAD_SHA, "run_attempt": 1,
                       "created_at": "2030-01-02T03:00:00Z", "status": "completed",
                       "conclusion": "success", "event": None})


@pytest.mark.parametrize("run, expected", [
    # jobs must be a list
    ({"jobs": {}}, "snapshot_bad_shape"),
    # job must be an object
    ({"jobs": ["nope"]}, "snapshot_bad_shape"),
    # status required / non-empty string
    ({"jobs": [{"status": "", "conclusion": None}]}, "snapshot_bad_shape"),
    ({"jobs": [{"conclusion": None}]}, "snapshot_bad_shape"),
    # conclusion must be a string or null
    ({"jobs": [{"status": "completed", "conclusion": 7}]}, "snapshot_bad_shape"),
    # bad time formats
    ({"jobs": [{"status": "completed", "started_at": "not-a-time"}]}, "bad_time"),
    ({"jobs": [{"status": "completed", "completed_at": "2030-01-02T04:41:10+00:00"}]}, "bad_time"),
    # jobs_total_count type checks
    ({"jobs_total_count": -1}, "snapshot_bad_shape"),
    ({"jobs_total_count": True}, "snapshot_bad_shape"),
    ({"jobs_total_count": "3"}, "snapshot_bad_shape"),
])
def test_i101_validate_jobs_bad_shape(run, expected):
    """C-5: malformed jobs / jobs_total_count are rejected with the documented codes."""
    base = {"run_id": 1, "workflow": "ci", "head_sha": HEAD_SHA, "run_attempt": 1,
            "created_at": "2030-01-02T03:00:00Z", "status": "completed",
            "conclusion": "success"}
    base.update(run)
    with pytest.raises(ToolError) as exc_info:
        _validate_one_run(base)
    assert exc_info.value.code == expected


def test_i101_jobs_calls_reported(tmp_path: Path, capsys):
    """C-28: a successful fetch reports the logical jobs call count on stderr only."""
    def run_and_read(name, prs, jobs_pages):
        out = tmp_path / name
        fetch_snapshot(
            "acme/widgets#11", out,
            runner=make_snapshot_runner(prs, jobs_pages),
        )
        err = capsys.readouterr().err
        lines = [line for line in err.splitlines() if line.startswith("jobs calls: ")]
        assert len(lines) == 1
        assert "jobs calls:" not in out.read_text(encoding="utf-8")
        return int(lines[0].split(":", 1)[1].strip())

    shared = _fake_run(9001, 21)
    assert run_and_read(
        "one.json",
        [{"id": "acme/widgets#21", "runs": [shared]},
         {"id": "acme/widgets#22", "runs": [dict(shared, pull_requests=[{"number": 22}])]}],
        {("acme/widgets", 9001, 1): [{"jobs": []}]},
    ) == 1

    assert run_and_read(
        "two.json",
        [{"id": "acme/widgets#21", "runs": [
            _fake_run(9001, 21, created_at="2030-01-02T03:01:00Z"),
            _fake_run(9002, 21, created_at="2030-01-02T03:02:00Z"),
        ]}],
        {("acme/widgets", 9001, 1): [{"jobs": []}],
         ("acme/widgets", 9002, 1): [{"jobs": []}]},
    ) == 2

    assert run_and_read(
        "repo.json",
        [{"id": "acme/widgets#21", "runs": [_fake_run(9001, 21)]},
         {"id": "acme/gadgets#22", "runs": [_fake_run(9001, 22)]}],
        {("acme/widgets", 9001, 1): [{"jobs": []}],
         ("acme/gadgets", 9001, 1): [{"jobs": []}]},
    ) == 2

    assert run_and_read("none.json", [{"id": "acme/widgets#21", "runs": []}], {}) == 0


# ---------------------------------------------------------------------------
# Issue #247: rebase 後的 PR CI run 歸屬 (C-1 ~ C-7)
# ---------------------------------------------------------------------------

def _make_i247_pr(
    num: int = 21,
    ref: str = "feat/rebase",
    repo_id: int = 1001,
    owner: str = "acme",
    created_at: str = "2030-01-02T03:00:00Z",
    merged_at: str | None = "2030-01-02T05:00:00Z",
    closed_at: str | None = "2030-01-02T05:00:00Z",
    state: str = "closed",
    head_sha: str = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    base_ref: str = "main",
    include_head_repo: bool = True,
    include_owner: bool = True,
) -> dict:
    head: dict = {"sha": head_sha, "ref": ref}
    if include_head_repo:
        repo_obj: dict = {"id": repo_id}
        if include_owner:
            repo_obj["owner"] = {"login": owner}
        head["repo"] = repo_obj
    return {
        "id": 2000 + num,
        "number": num,
        "title": f"PR {num} closes #11",
        "body": "Closes #11",
        "state": state,
        "draft": False,
        "created_at": created_at,
        "merged_at": merged_at,
        "closed_at": closed_at,
        "head": head,
        "base": {"ref": base_ref, "repo": {"full_name": "acme/widgets"}},
        "merge_commit_sha": None,
    }


def _make_i247_run(
    run_id: int,
    head_sha: str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    pull_requests="DEFAULT",
    event: str | None = "pull_request",
    head_branch: str | None = "feat/rebase",
    head_repo_id: int | bool | None = 1001,
    created_at: str | None = "2030-01-02T03:30:00Z",
    run_attempt: int = 1,
    conclusion: str | None = "success",
    omit_keys: tuple[str, ...] = (),
) -> dict:
    run: dict = {
        "id": run_id,
        "name": "ci",
        "event": event,
        "head_sha": head_sha,
        "head_branch": head_branch,
        "run_attempt": run_attempt,
        "created_at": created_at,
        "status": "completed",
        "conclusion": conclusion,
        "pull_requests": [] if pull_requests == "DEFAULT" else pull_requests,
        "head_repository": {"id": head_repo_id} if head_repo_id is not None else {},
    }
    for key in omit_keys:
        run.pop(key, None)
    return run


def _make_i247_runner(
    pr_details: dict,
    runs: list[dict],
    commits: list[dict] | None = None,
    competing_pages: list[list[dict]] | None = None,
    competing_error: tuple[int, str, str] | None = None,
    attempts: dict[tuple[int, int], dict] | None = None,
):
    """Fake gh runner for #247 tests. Records all competing PR queries."""
    competing_calls: list[str] = []
    jobs_calls: list[str] = []
    pr_num = pr_details["number"]
    commits_list = commits if commits is not None else [{"sha": pr_details["head"]["sha"]}]
    comp_pages = competing_pages if competing_pages is not None else [[]]

    def runner(argv):
        if argv[0:3] == ["gh", "api", "graphql"]:
            if "checkSuites" in argv[4]:
                return (
                    json.dumps({
                        "data": {
                            "repository": {
                                "pullRequest": {
                                    "commits": {
                                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                                        "nodes": [],
                                    }
                                }
                            }
                        }
                    }),
                    "",
                    0,
                )
            if "LABELED_EVENT" in argv[4]:
                return (
                    json.dumps({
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
                    }),
                    "",
                    0,
                )
            return (
                json.dumps({
                    "data": {
                        "repository": {
                            "issue": {
                                "timelineItems": {
                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                    "nodes": [{
                                        "__typename": "ConnectedEvent",
                                        "subject": {
                                            "__typename": "PullRequest",
                                            "number": pr_num,
                                            "repository": {"nameWithOwner": "acme/widgets"},
                                        },
                                    }],
                                }
                            }
                        }
                    }
                }),
                "",
                0,
            )

        endpoint = argv[-1]
        if endpoint == f"/repos/acme/widgets/pulls/{pr_num}":
            return json.dumps(pr_details), "", 0
        if endpoint == f"/repos/acme/widgets/issues/{pr_num}/comments":
            return "[]", "", 0
        if endpoint == f"/repos/acme/widgets/pulls/{pr_num}/reviews":
            return "[]", "", 0
        if endpoint == f"/repos/acme/widgets/pulls/{pr_num}/commits":
            return json.dumps(commits_list), "", 0
        if endpoint.startswith("/repos/acme/widgets/actions/runs?event=pull_request"):
            return json.dumps({"workflow_runs": runs}), "", 0
        if endpoint.startswith("/repos/acme/widgets/pulls?head="):
            competing_calls.append(endpoint)
            if competing_error is not None:
                code, out, err = competing_error
                return out, err, code
            return "".join(json.dumps(page) for page in comp_pages), "", 0
        m_att = re.match(r"^/repos/acme/widgets/actions/runs/(\d+)/attempts/(\d+)$", endpoint)
        if m_att and attempts:
            key = (int(m_att.group(1)), int(m_att.group(2)))
            return json.dumps(attempts[key]), "", 0
        if "/jobs" in endpoint:
            jobs_calls.append(endpoint)
            return json.dumps({"total_count": 0, "jobs": []}), "", 0
        raise AssertionError(f"unexpected gh call: {argv}")

    runner.competing_calls = competing_calls  # type: ignore[attr-defined]
    runner.jobs_calls = jobs_calls  # type: ignore[attr-defined]
    return runner


def test_i247_c1_rebased_pr_same_runs_before_and_after_merge(tmp_path: Path):
    """C-1: rebased PR without competition yields identical runs and CI score before/after merge."""
    old_sha = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    new_sha = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

    # Before merge: old run linked to PR #21 and present in commits
    pr_before = _make_i247_pr(state="open", merged_at=None, closed_at=None, head_sha=new_sha)
    runs_before = [
        _make_i247_run(101, head_sha=old_sha, pull_requests=[{"number": 21}], created_at="2030-01-02T03:10:00Z"),
        _make_i247_run(102, head_sha=new_sha, pull_requests=[{"number": 21}], created_at="2030-01-02T04:10:00Z"),
    ]
    snap_before = fetch_snapshot(
        "acme/widgets#11",
        tmp_path / "before.json",
        runner=_make_i247_runner(pr_before, runs_before, commits=[{"sha": old_sha}, {"sha": new_sha}]),
    )

    # After merge: old run has pull_requests=[] and old_sha dropped from commits
    pr_after = _make_i247_pr(state="closed", merged_at="2030-01-02T05:00:00Z", closed_at="2030-01-02T05:00:00Z", head_sha=new_sha)
    runs_after = [
        _make_i247_run(101, head_sha=old_sha, pull_requests=[], created_at="2030-01-02T03:10:00Z"),
        _make_i247_run(102, head_sha=new_sha, pull_requests=[{"number": 21}], created_at="2030-01-02T04:10:00Z"),
    ]
    snap_after = fetch_snapshot(
        "acme/widgets#11",
        tmp_path / "after.json",
        runner=_make_i247_runner(pr_after, runs_after, commits=[{"sha": new_sha}]),
    )

    runs_set_before = {(r["run_id"], r["run_attempt"]) for r in snap_before["prs"][0]["ci_runs"]}
    runs_set_after = {(r["run_id"], r["run_attempt"]) for r in snap_after["prs"][0]["ci_runs"]}
    assert runs_set_before == {(101, 1), (102, 1)}
    assert runs_set_after == runs_set_before

    score_before = score_ticket(snap_before, input_data=None, config=DEFAULT_CONFIG)
    score_after = score_ticket(snap_after, input_data=None, config=DEFAULT_CONFIG)
    ci_before = {k: v for k, v in score_before["metrics"].items() if k.startswith("ci_") and k != "ci_first_green"}
    ci_after = {k: v for k, v in score_after["metrics"].items() if k.startswith("ci_") and k != "ci_first_green"}
    assert ci_after == ci_before


def test_i247_c2_branch_reuse_non_overlapping_and_boundary_touch(tmp_path: Path, capsys):
    """C-2: non-overlapping reused branch PRs get their own runs; boundary-second touch is ambiguous_pr."""
    pr1 = _make_i247_pr(num=21, created_at="2030-01-02T01:00:00Z", merged_at="2030-01-02T02:00:00Z", closed_at="2030-01-02T02:00:00Z")
    pr2 = _make_i247_pr(num=22, created_at="2030-01-02T03:00:00Z", merged_at="2030-01-02T04:00:00Z", closed_at="2030-01-02T04:00:00Z")
    run1 = _make_i247_run(201, created_at="2030-01-02T01:30:00Z")
    run2 = _make_i247_run(202, created_at="2030-01-02T03:30:00Z")

    snap1 = fetch_snapshot("acme/widgets#11", tmp_path / "p1.json", runner=_make_i247_runner(pr1, [run1, run2], competing_pages=[[pr1, pr2]]))
    snap2 = fetch_snapshot("acme/widgets#11", tmp_path / "p2.json", runner=_make_i247_runner(pr2, [run1, run2], competing_pages=[[pr1, pr2]]))
    assert [r["run_id"] for r in snap1["prs"][0]["ci_runs"]] == [201]
    assert [r["run_id"] for r in snap2["prs"][0]["ci_runs"]] == [202]

    # Touching boundary at 02:00:00Z: both PRs must exclude the run and emit ambiguous_pr
    pr1_t = _make_i247_pr(num=21, created_at="2030-01-02T01:00:00Z", merged_at="2030-01-02T02:00:00Z", closed_at="2030-01-02T02:00:00Z")
    pr2_t = _make_i247_pr(num=22, created_at="2030-01-02T02:00:00Z", merged_at="2030-01-02T03:00:00Z", closed_at="2030-01-02T03:00:00Z")
    run_t = _make_i247_run(203, created_at="2030-01-02T02:00:00Z")

    capsys.readouterr()
    snap1_t = fetch_snapshot("acme/widgets#11", tmp_path / "t1.json", runner=_make_i247_runner(pr1_t, [run_t], competing_pages=[[pr1_t, pr2_t]]))
    err1 = capsys.readouterr().err
    snap2_t = fetch_snapshot("acme/widgets#11", tmp_path / "t2.json", runner=_make_i247_runner(pr2_t, [run_t], competing_pages=[[pr1_t, pr2_t]]))
    err2 = capsys.readouterr().err

    assert snap1_t["prs"][0]["ci_runs"] == []
    assert snap2_t["prs"][0]["ci_runs"] == []
    assert "ci_match_skipped: acme/widgets#21 run 203: ambiguous_pr" in err1
    assert "ci_match_skipped: acme/widgets#22 run 203: ambiguous_pr" in err2


def test_i247_c3_existing_rules_and_no_extra_query(tmp_path: Path, capsys):
    """C-3: run linked to another PR but matching head_sha still matches; no competing query when no candidates."""
    sha = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    pr = _make_i247_pr(num=21, head_sha=sha)
    run_sha_hit = _make_i247_run(301, head_sha=sha, pull_requests=[{"number": 99}], created_at="2030-01-02T03:30:00Z")
    runner = _make_i247_runner(pr, [run_sha_hit])

    capsys.readouterr()
    snap = fetch_snapshot("acme/widgets#11", tmp_path / "c3.json", runner=runner)
    err = capsys.readouterr().err

    assert [r["run_id"] for r in snap["prs"][0]["ci_runs"]] == [301]
    assert snap["prs"][0]["ci_runs"] == [
        {
            "run_id": 301,
            "workflow": "ci",
            "event": "pull_request",
            "head_sha": sha,
            "run_attempt": 1,
            "created_at": "2030-01-02T03:30:00Z",
            "status": "completed",
            "conclusion": "success",
            "jobs": [],
            "jobs_total_count": 0,
        }
    ]
    assert runner.competing_calls == []
    assert "ci_match_skipped:" not in err


def test_i247_c4_fork_repo_id_and_different_base_ref(tmp_path: Path, capsys):
    """C-4: same ref different repo_id skipped silently; same source/ref different base.ref overlapping is ambiguous_pr."""
    pr = _make_i247_pr(num=21, repo_id=1001, base_ref="main")
    run_diff_repo = _make_i247_run(401, head_repo_id=9999)
    run_other_pr = _make_i247_run(402, pull_requests=[{"number": 88}], head_repo_id=1001)
    runner_silent = _make_i247_runner(pr, [run_diff_repo, run_other_pr])

    capsys.readouterr()
    snap_silent = fetch_snapshot("acme/widgets#11", tmp_path / "c4a.json", runner=runner_silent)
    err_silent = capsys.readouterr().err
    assert snap_silent["prs"][0]["ci_runs"] == []
    assert runner_silent.competing_calls == []
    assert "ci_match_skipped:" not in err_silent

    # Overlapping PR with same head repo/ref but different base.ref
    other_base_pr = _make_i247_pr(num=22, repo_id=1001, base_ref="release-1")
    run_cand = _make_i247_run(403, head_repo_id=1001, created_at="2030-01-02T03:30:00Z")
    capsys.readouterr()
    snap_amb = fetch_snapshot(
        "acme/widgets#11",
        tmp_path / "c4b.json",
        runner=_make_i247_runner(pr, [run_cand], competing_pages=[[pr, other_base_pr]]),
    )
    err_amb = capsys.readouterr().err
    assert snap_amb["prs"][0]["ci_runs"] == []
    assert "ci_match_skipped: acme/widgets#21 run 403: ambiguous_pr" in err_amb


def test_i247_c5_inclusive_endpoints_and_reopened_window(tmp_path: Path):
    """C-5: inclusive created/merged endpoints, reopened-interval, and completed-after-merge runs count."""
    pr = _make_i247_pr(
        num=21,
        created_at="2030-01-02T03:00:00Z",
        merged_at="2030-01-02T05:00:00Z",
        closed_at="2030-01-02T05:00:00Z",
    )
    run_after_merge = _make_i247_run(505, created_at="2030-01-02T04:55:00Z")
    run_after_merge["updated_at"] = "2030-01-02T05:30:00Z"  # completed after merge
    runs = [
        _make_i247_run(501, created_at="2030-01-02T02:59:59Z"),  # outside before
        _make_i247_run(502, created_at="2030-01-02T03:00:00Z"),  # exact start
        _make_i247_run(503, created_at="2030-01-02T05:00:00Z"),  # exact end
        _make_i247_run(504, created_at="2030-01-02T05:00:01Z"),  # outside after
        run_after_merge,
    ]
    snap = fetch_snapshot("acme/widgets#11", tmp_path / "c5.json", runner=_make_i247_runner(pr, runs))
    assert [r["run_id"] for r in snap["prs"][0]["ci_runs"]] == [502, 505, 503]

    # Reopened PR (currently open, no merged_at/closed_at): uses [created_at, +inf)
    pr_reopened = _make_i247_pr(
        num=21,
        state="open",
        created_at="2030-01-02T03:00:00Z",
        merged_at=None,
        closed_at=None,
    )
    runs_reopened = [
        _make_i247_run(506, created_at="2030-01-02T02:59:59Z"),  # before initial created_at
        _make_i247_run(507, created_at="2030-01-05T12:00:00Z"),  # mid-lifecycle while reopened
    ]
    snap_reopened = fetch_snapshot(
        "acme/widgets#11",
        tmp_path / "c5_reopened.json",
        runner=_make_i247_runner(pr_reopened, runs_reopened),
    )
    assert [r["run_id"] for r in snap_reopened["prs"][0]["ci_runs"]] == [507]


def test_i247_c6_missing_data_diagnostics_and_competing_failure(tmp_path: Path, capsys):
    """C-6: missing/invalid fields emit sorted deduplicated diagnostics; invalid merged_at does not fallback; query error preserves existing file."""
    pr = _make_i247_pr(num=21)
    runs = [
        _make_i247_run(610, pull_requests=None),
        _make_i247_run(602, omit_keys=("pull_requests",)),
        _make_i247_run(603, pull_requests="bad"),
        _make_i247_run(604, pull_requests={"a": 1}),
        _make_i247_run(605, head_repo_id=True),  # bool is not a valid repo id
        _make_i247_run(605, head_repo_id=True),  # duplicate -> deduplicated
        _make_i247_run("not-an-id", pull_requests=None),  # unknown sorts last
    ]
    capsys.readouterr()
    snap = fetch_snapshot("acme/widgets#11", tmp_path / "c6a.json", runner=_make_i247_runner(pr, runs))
    err_lines = [l for l in capsys.readouterr().err.splitlines() if l.startswith("ci_match_skipped:")]
    assert snap["prs"][0]["ci_runs"] == []
    assert err_lines == [
        "ci_match_skipped: acme/widgets#21 run 602: missing_data",
        "ci_match_skipped: acme/widgets#21 run 603: missing_data",
        "ci_match_skipped: acme/widgets#21 run 604: missing_data",
        "ci_match_skipped: acme/widgets#21 run 605: missing_data",
        "ci_match_skipped: acme/widgets#21 run 610: missing_data",
        "ci_match_skipped: acme/widgets#21 run unknown: missing_data",
    ]

    # Invalid non-empty merged_at on a competing PR must NOT fall back to closed_at
    comp_bad_merged = _make_i247_pr(num=22, merged_at="invalid-ts", closed_at="2030-01-02T05:00:00Z")
    capsys.readouterr()
    snap_bm = fetch_snapshot(
        "acme/widgets#11",
        tmp_path / "c6b.json",
        runner=_make_i247_runner(pr, [_make_i247_run(620)], competing_pages=[[pr, comp_bad_merged]]),
    )
    err_bm = capsys.readouterr().err
    assert snap_bm["prs"][0]["ci_runs"] == []
    assert "ci_match_skipped: acme/widgets#21 run 620: missing_data" in err_bm

    # Competing PR query failure raises ToolError and preserves existing snapshot file
    out_keep = tmp_path / "keep.json"
    out_keep.write_text('{"sentinel": true}\n', encoding="utf-8")
    with pytest.raises(ToolError) as exc_info:
        fetch_snapshot(
            "acme/widgets#11",
            out_keep,
            runner=_make_i247_runner(pr, [_make_i247_run(630)], competing_error=(1, "", "boom")),
        )
    assert exc_info.value.code == "incomplete_pagination"
    assert out_keep.read_text(encoding="utf-8") == '{"sentinel": true}\n'


@pytest.mark.parametrize(
    "case_name,pr_mut,runs,competing_pages,competing_error,expect_err_code",
    [
        ("missing_run_created_at", None, [_make_i247_run(641, omit_keys=("created_at",))], None, None, None),
        ("bad_run_created_at", None, [_make_i247_run(642, created_at="not-a-date")], None, None, None),
        ("missing_pr_repo_id", lambda p: p["head"]["repo"].pop("id"), [_make_i247_run(643)], None, None, None),
        ("missing_pr_owner", lambda p: p["head"]["repo"].pop("owner"), [_make_i247_run(644)], None, None, None),
        (
            "competing_missing_head_ref",
            None,
            [_make_i247_run(645)],
            [[_make_i247_pr(num=22)]],
            None,
            None,
        ),
        (
            "competing_missing_repo_id",
            None,
            [_make_i247_run(646)],
            [[_make_i247_pr(num=22)]],
            None,
            None,
        ),
        (
            "competing_missing_created_at",
            None,
            [_make_i247_run(647)],
            [[_make_i247_pr(num=22)]],
            None,
            None,
        ),
        ("competing_bad_json", None, [_make_i247_run(648)], None, (0, "{not-json", ""), "incomplete_pagination"),
        ("competing_page2_fail", None, [_make_i247_run(649)], None, (0, "[] [{\"number\":", ""), "incomplete_pagination"),
    ],
)
def test_i247_c6_extra_missing_fields_and_bad_json(
    tmp_path: Path,
    capsys,
    case_name: str,
    pr_mut,
    runs: list[dict],
    competing_pages: list[list[dict]] | None,
    competing_error: tuple[int, str, str] | None,
    expect_err_code: str | None,
):
    """C-6 parameterized: missing run/PR/owner/competing fields emit missing_data; bad/truncated JSON preserves file."""
    pr = _make_i247_pr(num=21)
    if pr_mut is not None:
        pr_mut(pr)
    if competing_pages is not None:
        comp_pr = competing_pages[0][0]
        if case_name == "competing_missing_head_ref":
            comp_pr["head"].pop("ref")
        elif case_name == "competing_missing_repo_id":
            comp_pr["head"]["repo"].pop("id")
        elif case_name == "competing_missing_created_at":
            comp_pr.pop("created_at")

    out_path = tmp_path / f"{case_name}.json"
    out_path.write_text('{"keep": 1}\n', encoding="utf-8")
    runner = _make_i247_runner(pr, runs, competing_pages=competing_pages, competing_error=competing_error)

    if expect_err_code is not None:
        with pytest.raises(ToolError) as exc_info:
            fetch_snapshot("acme/widgets#11", out_path, runner=runner)
        assert exc_info.value.code == expect_err_code
        assert out_path.read_text(encoding="utf-8") == '{"keep": 1}\n'
        return

    capsys.readouterr()
    snap = fetch_snapshot("acme/widgets#11", out_path, runner=runner)
    err = capsys.readouterr().err
    assert snap["prs"][0]["ci_runs"] == []
    rid = runs[0]["id"]
    assert f"ci_match_skipped: acme/widgets#21 run {rid}: missing_data" in err


def test_i247_c7_multiple_candidates_single_paginated_query_and_offline_rescore(tmp_path: Path, capsys):
    """C-7: competing PR on page 2 is loaded by single paginated query; offline rescore bytes unchanged and no stderr warning."""
    pr = _make_i247_pr(num=21)
    comp_page2 = _make_i247_pr(num=22, created_at="2030-01-02T03:15:00Z", merged_at="2030-01-02T03:25:00Z")
    runs = [
        _make_i247_run(701, created_at="2030-01-02T03:10:00Z"),
        _make_i247_run(702, created_at="2030-01-02T03:20:00Z"),
    ]
    runner = _make_i247_runner(pr, runs, competing_pages=[[], [comp_page2]])
    capsys.readouterr()
    snap = fetch_snapshot("acme/widgets#11", tmp_path / "c7.json", runner=runner)
    err = capsys.readouterr().err
    assert [r["run_id"] for r in snap["prs"][0]["ci_runs"]] == [701]
    assert len(runner.competing_calls) == 1
    assert "ci_match_skipped: acme/widgets#21 run 702: ambiguous_pr" in err

    # Offline rescore of an older-format snapshot (without rule-3 runs) is byte-identical with no new stderr warning
    old_snap = json.loads(json.dumps(snap))
    old_snap["prs"][0]["ci_runs"] = []
    capsys.readouterr()
    s1 = score_ticket(old_snap, input_data=None, config=DEFAULT_CONFIG)
    s2 = score_ticket(old_snap, input_data=None, config=DEFAULT_CONFIG)
    rescore_err = capsys.readouterr().err
    assert json.dumps(s1, sort_keys=True).encode("utf-8") == json.dumps(s2, sort_keys=True).encode("utf-8")
    assert "ci_match_skipped:" not in rescore_err
