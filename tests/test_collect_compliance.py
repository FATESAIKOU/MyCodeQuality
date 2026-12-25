"""Tests for mcqweekly.collect_compliance and `mcq-weekly merge-compliance` (C-1, C-3 CI, C-5)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mcqweekly.cli import main
from mcqweekly.collect_compliance import CI_RUN_LIMIT, SEARCH_LIMIT
from fake_rules_repo import DEFAULT_MERGE_CHECK_PY, init_fake_rules_repo


def _write_repos(path: Path, repos: list[str]) -> Path:
    path.write_text(
        json.dumps({"kind": "mcq-weekly-repos", "schema_version": 1, "repos": repos}),
        encoding="utf-8",
    )
    return path


def _make_pr_item(
    num: int,
    *,
    merged_at: str = "2030-01-03T12:00:00Z",
    base_ref: str = "main",
    head: str = "1111111111111111111111111111111111111111",
    author: str = "alice",
    changed_files: int = 1,
) -> dict[str, Any]:
    return {
        "number": num,
        "mergedAt": merged_at,
        "baseRefName": base_ref,
        "headRefOid": head,
        "author": {"login": author},
        "changedFiles": changed_files,
    }


def _make_run_item(
    run_id: int,
    *,
    status: str = "completed",
    conclusion: str | None = "success",
    created_at: str = "2030-01-03T11:00:00Z",
    updated_at: str = "2030-01-03T11:30:00Z",
    attempt: int = 1,
) -> dict[str, Any]:
    return {
        "databaseId": run_id,
        "name": "ci",
        "status": status,
        "conclusion": conclusion,
        "createdAt": created_at,
        "updatedAt": updated_at,
        "attempt": attempt,
    }


def _recording_merge_check(record_path: Path, *, pr_files_json: str = '[{"filename": "src/a.py"}]') -> str:
    return (
        DEFAULT_MERGE_CHECK_PY.replace(
            "def fetch_pr_files(repo, pr, gh_runner=None):\n    return []",
            f"def fetch_pr_files(repo, pr, gh_runner=None):\n    return {pr_files_json}",
        ).replace(
            '    return {\n        "checks": {',
            f'''    import pathlib
    rec = {{"repo": repo, "pr": pr, "current_date": current_date, "runs_data": runs_data, "owner_approval": owner_approval, "pr_files": pr_files}}
    with open({str(record_path)!r}, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\\n")
    return {{
        "checks": {{''',
        )
    )


_RATE_LIMIT_OK = json.dumps({"resources": {"core": {"remaining": 5000, "reset": 2000}}})


def _ok_runner(pr_items_by_repo: dict[str, list[dict[str, Any]]], ci_by_head: dict[str, list[dict[str, Any]]]):
    calls: list[list[str]] = []

    def runner(argv: list[str]):
        calls.append(list(argv))
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            repo = argv[argv.index("--repo") + 1]
            return json.dumps(pr_items_by_repo.get(repo, [])), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            head = argv[argv.index("--commit") + 1]
            return json.dumps(ci_by_head.get(head, [])), "", 0
        return "", f"unexpected argv: {argv}", 1

    return runner, calls


def test_c1_bad_window_and_work_in_use_exit_2_no_gh(tmp_path: Path, capsys):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"
    work.mkdir()
    calls: list[list[str]] = []

    def fail_if_called(argv: list[str]):
        calls.append(argv)
        raise AssertionError("gh must not be called")

    # from >= to
    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-05T00:00:00Z",
            "--to", "2030-01-05T00:00:00Z",
            "--work", str(work),
        ],
        runner=fail_if_called,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 2
    assert calls == []

    # out.json belongs to another command
    (work / "out.json").write_text(json.dumps({"kind": "mcq-weekly-table"}), encoding="utf-8")
    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
        ],
        runner=fail_if_called,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 2
    assert "work_in_use" in capsys.readouterr().err
    assert calls == []


def test_c1_work_inside_git_worktree_exit_2(tmp_path: Path, capsys):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    inside_work = rules / "nested-work"
    calls: list[list[str]] = []

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(inside_work),
        ],
        runner=lambda argv: (calls.append(argv) or ("", "", 0)),
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 2
    assert "private_in_repo" in capsys.readouterr().err
    assert calls == []


def test_c1_happy_path_current_date_counted_keys_and_stderr_privacy(tmp_path: Path, capsys):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    eval_log = tmp_path / "eval.jsonl"
    rules = init_fake_rules_repo(
        tmp_path / "rules",
        merge_check_code=_recording_merge_check(eval_log),
    )
    work = tmp_path / "work"
    head = "1111111111111111111111111111111111111111"
    runner, _calls = _ok_runner(
        {"acme/widgets": [_make_pr_item(42, merged_at="2030-01-03T12:00:00Z", head=head)]},
        {head: [_make_run_item(1, updated_at="2030-01-03T11:30:00Z")]},
    )

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-05T00:00:00Z",  # --to minus 1s is 2030-01-04 (before ci_green effective_date 2030-01-05)
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    err = capsys.readouterr().err
    assert code == 0
    assert "acme/widgets" not in err
    assert "42" not in err

    rec = json.loads(eval_log.read_text(encoding="utf-8").strip())
    assert rec["current_date"] == "2030-01-03"

    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert report["complete"] is True
    assert report["counted_check_keys"] == ["author", "review_comment"]
    assert report["notes"]["inactive_rules"] == ["ci_green"]
    assert report["summary"]["total_merged"] == 1
    assert report["summary"]["population"] == 1
    assert (work / pointer["markdown"]).is_file()


def test_c3_ci_cutoff_post_merge_and_attempt_rerun(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    eval_log = tmp_path / "eval.jsonl"
    rules = init_fake_rules_repo(tmp_path / "rules", merge_check_code=_recording_merge_check(eval_log))
    work = tmp_path / "work"
    head = "2222222222222222222222222222222222222222"

    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([_make_pr_item(7, merged_at="2030-01-03T12:00:00Z", head=head)]), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            return json.dumps([
                # created after merge -> dropped
                _make_run_item(10, created_at="2030-01-03T12:05:00Z", updated_at="2030-01-03T12:06:00Z"),
                # attempt 1, finished after merge -> in_progress / None
                _make_run_item(11, created_at="2030-01-03T11:00:00Z", updated_at="2030-01-03T12:01:00Z", attempt=1),
                # attempt 2, rerun after merge -> pick attempt 1 (failure)
                _make_run_item(12, created_at="2030-01-03T11:00:00Z", updated_at="2030-01-03T13:00:00Z", attempt=2),
            ]), "", 0
        if argv[:3] == ["gh", "api", f"repos/acme/widgets/actions/runs/12/attempts/1"]:
            return json.dumps({
                "run_attempt": 1,
                "status": "completed",
                "conclusion": "failure",
                "run_started_at": "2030-01-03T11:00:00Z",
                "updated_at": "2030-01-03T11:10:00Z",
            }), "", 0
        if argv[:3] == ["gh", "api", f"repos/acme/widgets/actions/runs/12/attempts/2"]:
            return json.dumps({
                "run_attempt": 2,
                "status": "completed",
                "conclusion": "success",
                "run_started_at": "2030-01-03T12:30:00Z",
                "updated_at": "2030-01-03T12:40:00Z",
            }), "", 0
        return "", f"unexpected: {argv}", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 0
    rec = json.loads(eval_log.read_text(encoding="utf-8").strip())
    runs = {r["databaseId"]: r for r in rec["runs_data"]}
    assert 10 not in runs
    assert runs[11]["status"] == "in_progress"
    assert runs[11]["conclusion"] is None
    assert runs[12]["attempt"] == 1
    assert runs[12]["conclusion"] == "failure"


def test_c3_ci_fetch_failed_and_truncated_mark_unverified(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"
    h_fail = "3333333333333333333333333333333333333333"
    h_trunc = "4444444444444444444444444444444444444444"

    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([
                _make_pr_item(1, head=h_fail, changed_files=0),
                _make_pr_item(2, head=h_trunc, changed_files=0),
            ]), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            head = argv[argv.index("--commit") + 1]
            if head == h_fail:
                return "", "server error", 1
            return json.dumps([_make_run_item(i) for i in range(CI_RUN_LIMIT)]), "", 0
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert report["complete"] is True
    reasons = {u["pr"]: u["reason"] for u in report["unverified"]}
    assert reasons == {1: "ci_fetch_failed", 2: "ci_truncated"}


def test_c5_repo_error_and_offline_replay_preserves_incomplete(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/good", "acme/bad"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"

    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            repo = argv[argv.index("--repo") + 1]
            if repo == "acme/bad":
                return "", "boom", 1
            return json.dumps([_make_pr_item(5)]), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            return json.dumps([_make_run_item(1)]), "", 0
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    snap = json.loads((work / pointer["input"]).read_text(encoding="utf-8"))
    assert snap["repo_errors"] == {"acme/bad": "list_failed"}
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert report["complete"] is False
    assert report["summary"]["total_merged"] is None
    assert report["summary"]["population"] is None
    assert report["summary"]["non_compliant"] is None

    # Offline replay keeps complete: false with zero gh calls
    offline_calls: list[list[str]] = []
    code2 = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--offline",
        ],
        runner=lambda argv: (offline_calls.append(argv) or ("", "", 0)),
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code2 == 3
    assert offline_calls == []
    pointer2 = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report2 = json.loads((work / pointer2["report"]).read_text(encoding="utf-8"))
    assert report2["complete"] is False
    assert report2["notes"]["repo_errors"] == {"acme/bad": "list_failed"}

    # Mismatched window on --offline -> exit 2
    code3 = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-02T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--offline",
        ],
        runner=lambda argv: (offline_calls.append(argv) or ("", "", 0)),
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code3 == 2
    assert offline_calls == []


def test_c5_bisect_1000_and_truncated_single_second(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"

    # Unsplittable 1-second window still returns 1000 items -> truncated: true
    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([_make_pr_item(i, merged_at="2030-01-01T00:00:00Z") for i in range(SEARCH_LIMIT)]), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            return json.dumps([]), "", 0
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-01T00:00:01Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert report["complete"] is False
    assert report["notes"]["truncated"] is True
    assert report["summary"]["population"] is None
    assert report["summary"]["non_compliant"] is None


def test_c5_graphql_rate_limit_stops_without_switching_out_json(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"

    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        return json.dumps({"errors": [{"type": "RATE_LIMITED", "message": "limit"}]}), "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    assert not (work / "out.json").exists()


def test_pr1_review_match_excluded_indeterminate_and_rename_source(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps({
            "kind": "mcq-merge-compliance-config",
            "schema_version": 1,
            "excluded": [
                {
                    "repo": "acme/widgets",
                    "base_ref": "data/auto",
                    "path_prefixes": ["data/"],
                    "reason": "auto data",
                }
            ],
        }),
        encoding="utf-8",
    )
    # PR 1: files incomplete -> match_excluded returns (None, True) -> unverified
    # PR 2: rename from src/old.py to data/new.py -> must NOT be excluded because src/old.py doesn't match data/
    merge_check_code = DEFAULT_MERGE_CHECK_PY.replace(
        "def fetch_pr_files(repo, pr, gh_runner=None):\n    return []",
        '''def fetch_pr_files(repo, pr, gh_runner=None):
    if pr == 1:
        raise RuntimeError("boom")
    return [{"filename": "data/new.py", "previous_filename": "src/old.py"}]''',
    )
    rules = init_fake_rules_repo(tmp_path / "rules", merge_check_code=merge_check_code)
    work = tmp_path / "work"
    runner, _calls = _ok_runner(
        {
            "acme/widgets": [
                _make_pr_item(1, base_ref="data/auto", changed_files=1),
                _make_pr_item(2, base_ref="data/auto", changed_files=1),
            ]
        },
        {"1111111111111111111111111111111111111111": [_make_run_item(1)]},
    )

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--config", str(config),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert [u["pr"] for u in report["unverified"]] == [1]
    assert report["unverified"][0]["reason"] == "files_incomplete"
    assert report["excluded"] == []
    assert report["summary"]["population"] == 1


def test_h1_ensure_quota_pauses_when_below_min_remaining(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"
    quota_calls = 0
    sleeps: list[float] = []

    def runner(argv: list[str]):
        nonlocal quota_calls
        if argv[:3] == ["gh", "api", "rate_limit"]:
            quota_calls += 1
            remaining = 100 if quota_calls == 1 else 5000
            return json.dumps({"resources": {"core": {"remaining": remaining, "reset": 1060}}}), "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([]), "", 0
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
            "--min-remaining", "2500",
        ],
        runner=runner,
        sleeper=sleeps.append,
        time_func=lambda: 1000.0,
    )
    assert code == 0
    assert quota_calls >= 2
    assert sleeps and sleeps[0] == 61.0


def test_h2_stderr_graphql_rate_limit_stops_without_switching_out_json(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/r1", "acme/r2"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"
    list_calls = 0

    def runner(argv: list[str]):
        nonlocal list_calls
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            list_calls += 1
            return "", "GraphQL: API rate limit exceeded for user ID 1.", 1
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    assert list_calls == 1
    assert not (work / "out.json").exists()


def test_m1_attempt_missing_run_started_at_is_ci_fetch_failed(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"

    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([_make_pr_item(1, changed_files=0)]), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            return json.dumps([_make_run_item(12, attempt=2)]), "", 0
        if argv[:3] == ["gh", "api", "repos/acme/widgets/actions/runs/12/attempts/1"]:
            return json.dumps({"run_attempt": 1, "status": "completed", "conclusion": "failure"}), "", 0
        if argv[:3] == ["gh", "api", "repos/acme/widgets/actions/runs/12/attempts/2"]:
            return json.dumps({
                "run_attempt": 2,
                "status": "completed",
                "conclusion": "success",
                "run_started_at": "2030-01-03T11:00:00Z",
                "updated_at": "2030-01-03T11:10:00Z",
            }), "", 0
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert report["unverified"] == [{"repo": "acme/widgets", "pr": 1, "reason": "ci_fetch_failed"}]


def test_m1_all_attempts_after_merge_keeps_in_progress(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    eval_log = tmp_path / "eval.jsonl"
    rules = init_fake_rules_repo(tmp_path / "rules", merge_check_code=_recording_merge_check(eval_log))
    work = tmp_path / "work"

    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([_make_pr_item(1, merged_at="2030-01-03T12:00:00Z", changed_files=1)]), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            return json.dumps([
                _make_run_item(12, created_at="2030-01-03T11:50:00Z", updated_at="2030-01-03T12:30:00Z", attempt=2)
            ]), "", 0
        if argv[:3] == ["gh", "api", "repos/acme/widgets/actions/runs/12/attempts/1"]:
            return json.dumps({
                "run_attempt": 1,
                "status": "completed",
                "conclusion": "failure",
                "run_started_at": "2030-01-03T12:05:00Z",
                "updated_at": "2030-01-03T12:10:00Z",
            }), "", 0
        if argv[:3] == ["gh", "api", "repos/acme/widgets/actions/runs/12/attempts/2"]:
            return json.dumps({
                "run_attempt": 2,
                "status": "completed",
                "conclusion": "success",
                "run_started_at": "2030-01-03T12:20:00Z",
                "updated_at": "2030-01-03T12:30:00Z",
            }), "", 0
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 0
    rec = json.loads(eval_log.read_text(encoding="utf-8").strip())
    assert len(rec["runs_data"]) == 1
    assert rec["runs_data"][0]["status"] == "in_progress"
    assert rec["runs_data"][0]["conclusion"] is None


def test_m2_bisect_1000_dedup_and_exact_window_bounds(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"
    queries: list[str] = []

    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            q = argv[argv.index("--search") + 1]
            queries.append(q)
            if len(queries) == 1:
                # Force bisection on initial full-window call
                return json.dumps([_make_pr_item(i, merged_at="2030-01-02T00:00:00Z", changed_files=0) for i in range(SEARCH_LIMIT)]), "", 0
            # Left & right halves return overlapping PR 2, plus out-of-window PRs (before --from and at exact --to)
            return json.dumps([
                _make_pr_item(1, merged_at="2030-01-01T00:00:00Z", changed_files=0),  # included (== from)
                _make_pr_item(2, merged_at="2030-01-02T00:00:00Z", changed_files=0),  # deduplicated
                _make_pr_item(3, merged_at="2030-01-01T00:00:00Z".replace("01-01", "01-00") if False else "2029-12-31T23:59:59Z", changed_files=0),  # excluded (< from)
                _make_pr_item(4, merged_at="2030-01-03T00:00:00Z", changed_files=0),  # excluded (== to)
            ]), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            return json.dumps([_make_run_item(1)]), "", 0
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-03T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 0
    assert len(queries) == 3
    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert report["complete"] is True
    assert report["summary"]["total_merged"] == 2
    assert report["summary"]["population"] == 2


def test_m2_files_truncated_and_missing_changed_files(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    merge_check_code = DEFAULT_MERGE_CHECK_PY.replace(
        "def fetch_pr_files(repo, pr, gh_runner=None):\n    return []",
        'def fetch_pr_files(repo, pr, gh_runner=None):\n    return [{"filename": "src/a.py"}]',
    )
    rules = init_fake_rules_repo(tmp_path / "rules", merge_check_code=merge_check_code)
    work = tmp_path / "work"
    item_no_cf = _make_pr_item(2)
    del item_no_cf["changedFiles"]
    runner, _calls = _ok_runner(
        {"acme/widgets": [_make_pr_item(1, changed_files=3), item_no_cf]},
        {"1111111111111111111111111111111111111111": [_make_run_item(1)]},
    )

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert {u["pr"]: u["reason"] for u in report["unverified"]} == {1: "files_truncated", 2: "files_truncated"}


def test_l2_malformed_list_item_marks_list_failed(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"

    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([{"number": "bad", "mergedAt": "2030-01-02T00:00:00Z"}]), "", 0
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert report["complete"] is False
    assert report["notes"]["repo_errors"] == {"acme/widgets": "list_failed"}


def test_review2_error_messages_do_not_leak_repo_or_pr(tmp_path: Path, capsys):
    repos = _write_repos(tmp_path / "repos.json", ["Acme/Secret", "acme/secret"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"
    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
        ],
        runner=lambda argv: ("", "", 1),
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    err = capsys.readouterr().err
    assert code == 2
    assert "secret" not in err.lower()

    repos2 = _write_repos(tmp_path / "repos2.json", ["acme/widgets"])
    bad_approvals = tmp_path / "approvals.json"
    bad_approvals.write_text(json.dumps({"Acme/Secret#42": {"approval_id": 123}}), encoding="utf-8")
    code2 = main(
        [
            "merge-compliance",
            "--repos", str(repos2),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--owner-approvals", str(bad_approvals),
        ],
        runner=lambda argv: ("", "", 1),
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    err2 = capsys.readouterr().err
    assert code2 == 2
    assert "secret" not in err2.lower()
    assert "42" not in err2


def test_review3_bad_evaluate_shape_exits_2(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    # Case 1: missing counted check key -> exit 2, no out.json
    missing_eval = DEFAULT_MERGE_CHECK_PY.replace(
        '    return {\n        "checks": {\n            "author": {"status": "pass", "detail": "ok"},\n            "ci": {"status": "pass", "detail": "ok"},\n            "review_comment": {"status": "pass", "detail": "ok"},\n            "extra_check": {"status": "fail", "detail": "ignored"},\n        }\n    }',
        '    return {"checks": {}}',
    )
    rules1 = init_fake_rules_repo(tmp_path / "rules1", merge_check_code=missing_eval)
    work1 = tmp_path / "work1"
    runner, _calls = _ok_runner(
        {"acme/widgets": [_make_pr_item(1, changed_files=0)]},
        {"1111111111111111111111111111111111111111": [_make_run_item(1)]},
    )
    code1 = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules1),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work1),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code1 == 2
    assert not (work1 / "out.json").exists()

    # Case 2: invalid check status -> exit 2, no out.json
    bad_status_eval = DEFAULT_MERGE_CHECK_PY.replace(
        '"author": {"status": "pass", "detail": "ok"}',
        '"author": {"status": "bogus", "detail": "bad"}',
    )
    rules2 = init_fake_rules_repo(tmp_path / "rules2", merge_check_code=bad_status_eval)
    work2 = tmp_path / "work2"
    code2 = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules2),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work2),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code2 == 2
    assert not (work2 / "out.json").exists()


def test_h1_per_pr_ensure_quota_called_each_pr(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"
    quota_calls = 0

    def runner(argv: list[str]):
        nonlocal quota_calls
        if argv[:3] == ["gh", "api", "rate_limit"]:
            quota_calls += 1
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([
                _make_pr_item(1, changed_files=0),
                _make_pr_item(2, changed_files=0),
            ]), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            return json.dumps([_make_run_item(1)]), "", 0
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 0
    # 1 before repo listing + 2 before each PR
    assert quota_calls == 3


def test_gap_m3_attempts_api_failure_is_ci_fetch_failed(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    rules = init_fake_rules_repo(tmp_path / "rules")
    work = tmp_path / "work"

    def runner(argv: list[str]):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([_make_pr_item(1, changed_files=0)]), "", 0
        if argv[:3] == ["gh", "run", "list"]:
            return json.dumps([_make_run_item(12, attempt=2)]), "", 0
        if argv[:3] == ["gh", "api", "repos/acme/widgets/actions/runs/12/attempts/1"]:
            return "", "server error", 1
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    pointer = json.loads((work / "out.json").read_text(encoding="utf-8"))
    report = json.loads((work / pointer["report"]).read_text(encoding="utf-8"))
    assert report["unverified"] == [{"repo": "acme/widgets", "pr": 1, "reason": "ci_fetch_failed"}]


def test_gap_m11_per_pr_rate_limit_stops_immediately(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    merge_check_code = DEFAULT_MERGE_CHECK_PY.replace(
        "def fetch_pr_data(repo, pr, gh_runner=None):\n    return {}",
        'def fetch_pr_data(repo, pr, gh_runner=None):\n    return gh_runner(["pr", "view", str(pr)])',
    )
    rules = init_fake_rules_repo(tmp_path / "rules", merge_check_code=merge_check_code)
    work = tmp_path / "work"
    pr_view_calls = 0

    def runner(argv: list[str]):
        nonlocal pr_view_calls
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return _RATE_LIMIT_OK, "", 0
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps([_make_pr_item(1, changed_files=0), _make_pr_item(2, changed_files=0)]), "", 0
        if argv[:3] == ["gh", "pr", "view"]:
            pr_view_calls += 1
            return "", "GraphQL: API rate limit exceeded for user ID 1.", 1
        return "", "", 1

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 3
    assert pr_view_calls == 1
    assert not (work / "out.json").exists()


def test_gap_m21_ci_created_at_equal_merged_at_dropped(tmp_path: Path):
    repos = _write_repos(tmp_path / "repos.json", ["acme/widgets"])
    eval_log = tmp_path / "eval.jsonl"
    rules = init_fake_rules_repo(tmp_path / "rules", merge_check_code=_recording_merge_check(eval_log))
    work = tmp_path / "work"
    head = "5555555555555555555555555555555555555555"
    runner, _calls = _ok_runner(
        {"acme/widgets": [_make_pr_item(1, merged_at="2030-01-03T12:00:00Z", head=head, changed_files=1)]},
        {head: [_make_run_item(10, created_at="2030-01-03T12:00:00Z", updated_at="2030-01-03T12:00:00Z")]},
    )

    code = main(
        [
            "merge-compliance",
            "--repos", str(repos),
            "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z",
            "--to", "2030-01-08T00:00:00Z",
            "--work", str(work),
            "--min-interval", "0",
        ],
        runner=runner,
        sleeper=lambda _: None,
        time_func=lambda: 1000.0,
    )
    assert code == 0
    rec = json.loads(eval_log.read_text(encoding="utf-8").strip())
    assert rec["runs_data"] == []
