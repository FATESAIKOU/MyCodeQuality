"""Contracts for optional statistics exemptions."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fake_rules_repo import DEFAULT_MERGE_CHECK_PY, DEFAULT_RULES_DATA, init_fake_rules_repo
from mcqweekly.cli import main
from mcqweekly.collect_compliance import _evaluate_snapshot
from mcqweekly.compliance import classify_and_build_report, render_markdown
from test_collect_compliance import _make_pr_item, _ok_runner, _write_repos


def entry(pr=1):
    return dict(repo="acme/data", pr=pr, merged_at="2030-01-02T00:00:00Z", head_ref_oid="abc", base_ref="main", merged_by="app/github-actions", head_ref="update", changed_files=1, pr_files=[{"filename": "data/a", "status": "modified"}], files_complete=True, ci_runs=[])


def evaluate(entries, rule):
    def fail(*args, **kwargs):
        raise AssertionError("unexpected evaluation")
    module = SimpleNamespace(stats_exemption=rule, evaluate_pr=fail)
    source = SimpleNamespace(module=module, rules_data={})
    loader = SimpleNamespace(get_for_merged_at=fail)
    return _evaluate_snapshot(snapshot={"prs": entries}, source=source, models_loader=loader, config=None, owner_approvals=None, known_rule_keys=set())


def report(records):
    return classify_and_build_report(window_from="2030-01-01", window_to="2030-01-03", repos=["acme/data"], rules_version="1", rules_schema_version="1", rules_repo_commit="abc", rules_repo_committed_at="2030-01-01", counted_check_keys=[], records=records)


def test_c1_short_circuit_and_report():
    e = entry(); e.update(fetch_error="pr_fetch_failed", ci_error="ci_fetch_failed")
    result = report(evaluate([e], lambda *args: "scheduled_data"))
    assert result["summary"]["exempt_total"] == 1
    assert result["by_repo"]["acme/data"]["exempt_total"] == 1
    assert result["summary"]["total_merged"] == 1
    assert result["exemptions"]["stats_exemption"][0]["exemption_id"] == "scheduled_data"
    assert "scheduled_data" in render_markdown(result)


def test_c2_arguments():
    calls = []
    e = entry()
    evaluate([e], lambda *args: calls.append(args) or "id")
    assert calls == [("acme/data", "app/github-actions", "main", "update", e["pr_files"], 1, {})]


@pytest.mark.parametrize("changes, expected", [
    ({"files_complete": False}, "files_incomplete"),
    ({"pr_files": None}, "files_truncated"),
    ({"changed_files": 2}, "files_truncated"),
    ({"changed_files": -1}, "files_truncated"),
    ({"changed_files": True}, "files_truncated"),
    ({"files_error": "files_fetch_failed"}, "files_fetch_failed"),
])
def test_c3_incomplete_files_do_not_call_rule(changes, expected):
    e = entry(); e.update(changes)
    records = evaluate([e], lambda *args: pytest.fail("rule called"))
    assert records[0]["unverified_reason"] == expected


@pytest.mark.parametrize("invalid", ["", False, 0, []])
def test_invalid_stats_rule_result_is_unverified(invalid):
    records = evaluate([entry()], lambda *args: invalid)
    assert records[0]["unverified_reason"] == "evaluate_error"
    assert report(records)["exemptions"]["stats_exemption"] == []


@pytest.mark.parametrize("changes", [
    {"files_error": "files_fetch_failed"},
    {"files_complete": False},
    {"files_error": "files_fetch_failed", "files_complete": False},
])
def test_fetch_error_precedes_file_errors(changes):
    e = entry(); e.update(changes, fetch_error="pr_fetch_failed")
    records = evaluate([e], lambda *args: pytest.fail("rule called"))
    assert records[0]["unverified_reason"] == "pr_fetch_failed"


@pytest.mark.parametrize("field", ["merged_by", "head_ref"])
def test_c4_old_snapshot_skips_rule(field):
    e = entry(); del e[field]; e["fetch_error"] = "pr_fetch_failed"
    records = evaluate([e], lambda *args: pytest.fail("rule called"))
    assert records[0]["unverified_reason"] == "pr_fetch_failed"
    assert report(records)["exemptions"]["stats_exemption"] == []


def test_c5_exception_is_isolated():
    def rule(repo, merged_by, base, head, files, count, rules):
        if head == "bad":
            raise ValueError()
        return "id"
    bad = entry(); bad["head_ref"] = "bad"
    records = evaluate([bad, entry(2)], rule)
    assert records[0]["unverified_reason"] == "evaluate_error"
    assert records[1]["exemption_type"] == "stats_exemption"

# End-to-end coverage reuses the collection suite's fake GitHub runner and rules repo.
STATS_RULE = '''
def stats_exemption(repo, merged_by, base_ref, head_ref, pr_files, changed_files, rules_data):
    if (rules_data.get("stats_enabled") and repo == "acme/widgets"
            and merged_by == "app/github-actions" and base_ref == "main"
            and head_ref == "update" and changed_files == 1
            and pr_files == [{"filename": "data/a.json", "status": "modified"}]):
        return "scheduled_data"
    return None
'''


def setup_run(tmp_path, *, rule=True, enabled=True, files=None, failing=True, exemption=None, files_failure=False, repo="acme/widgets"):
    files_code = repr(files if files is not None else [{"filename": "data/a.json", "status": "modified"}])
    code = DEFAULT_MERGE_CHECK_PY.replace(
        'def fetch_pr_files(repo, pr, gh_runner=None):\n    return []',
        ('def fetch_pr_files(repo, pr, gh_runner=None):\n    raise RuntimeError("fetch failed")'
         if files_failure else f'def fetch_pr_files(repo, pr, gh_runner=None):\n    return {files_code}'),
    )
    if failing:
        code = code.replace('"author": {"status": "pass"', '"author": {"status": "fail"')
    if exemption:
        code = code.replace('    return {\n        "checks": {', f'    return {{\n        "{exemption}": {{}},\n        "checks": {{')
    if rule:
        code += STATS_RULE
    rules_data = dict(DEFAULT_RULES_DATA)
    if enabled:
        rules_data["stats_enabled"] = True
    rules = init_fake_rules_repo(tmp_path / "rules", merge_check_code=code, rules_data=rules_data)
    repos = _write_repos(tmp_path / "repos.json", [repo])
    work = tmp_path / "work"
    args = ["merge-compliance", "--repos", str(repos), "--rules-repo", str(rules),
            "--from", "2030-01-01T00:00:00Z", "--to", "2030-01-08T00:00:00Z",
            "--work", str(work), "--min-interval", "0"]
    return work, args


def execute(work, args, item, *, offline=False):
    repo = json.loads(Path(args[args.index("--repos") + 1]).read_text())["repos"][0]
    runner, calls = _ok_runner({repo: [item]}, {})
    code = main(args + (["--offline"] if offline else []), runner=runner,
                sleeper=lambda _: None, time_func=lambda: 1000.0)
    pointer = json.loads((work / "out.json").read_text())
    result = json.loads((work / pointer["report"]).read_text())
    snapshot = json.loads((work / pointer["input"]).read_text())
    return code, result, snapshot, calls


def matching_item():
    item = _make_pr_item(17)
    item.update(mergedBy={"login": "app/github-actions", "is_bot": True}, headRefName="update")
    return item


def test_c1_end_to_end_fail_would_be_exempt(tmp_path):
    work, args = setup_run(tmp_path)
    item = matching_item()
    code, result, _, _ = execute(work, args, item)
    assert code == 0
    assert result["exemptions"]["stats_exemption"][0]["pr"] == 17
    assert result["non_compliant"] == []
    summary = result["summary"]
    assert summary["total_merged"] == sum(summary[k] for k in ("population", "exempt_total", "excluded_total", "unverified_total"))
    assert result["by_repo"]["acme/widgets"]["exempt_total"] == 1
    # The same PR without the stats match really does fail its counted check.
    item["headRefName"] = "other"
    _, ordinary, _, _ = execute(work, args, item)
    assert ordinary["non_compliant"][0]["failed_checks"] == ["author"]


@pytest.mark.parametrize("mismatch", ["repo", "merger", "base", "head", "status", "path", "count"])
def test_c2_collection_replay_and_mismatches(tmp_path, mismatch):
    files = [{"filename": "data/a.json", "status": "modified"}]
    if mismatch == "status": files[0]["status"] = "added"
    if mismatch == "path": files[0]["filename"] = "data/b.json"
    if mismatch == "count": files.append({"filename": "data/b.json", "status": "modified"})
    work, args = setup_run(tmp_path, files=files, repo="acme/other" if mismatch == "repo" else "acme/widgets")
    item = matching_item()
    # First verify the real mergedBy object survives collection and offline replay.
    if mismatch not in ("repo", "status", "path", "count"):
        _, matched, snapshot, _ = execute(work, args, item)
        assert snapshot["prs"][0]["merged_by"] == "app/github-actions"
        assert snapshot["prs"][0]["head_ref"] == "update"
        assert snapshot["prs"][0]["pr_files"] == files
        assert matched["exemptions"]["stats_exemption"]
        _, replay, _, calls = execute(work, args, item, offline=True)
        assert not calls
        assert replay == matched
    if mismatch == "merger": item["mergedBy"]["login"] = "other"
    if mismatch == "base": item["baseRefName"] = "other"
    if mismatch == "head": item["headRefName"] = "other"
    if mismatch == "count": item["changedFiles"] = 2
    _, result, _, _ = execute(work, args, item)
    assert result["exemptions"]["stats_exemption"] == []
    assert result["non_compliant"][0]["failed_checks"] == ["author"]


def test_c3_excluded_and_fetch_failure(tmp_path):
    work, args = setup_run(tmp_path)
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({"kind": "mcq-merge-compliance-config", "schema_version": 1,
        "excluded": [{"repo": "acme/widgets", "base_ref": "main", "path_prefixes": ["data/"], "reason": "data"}]}))
    _, result, _, _ = execute(work, args + ["--config", str(config)], matching_item())
    assert len(result["excluded"]) == 1
    assert not result["exemptions"]["stats_exemption"]
    # A separate online collection exercises the fake rules repo's failed fetch.
    failed_dir = tmp_path / 'failed'
    failed_dir.mkdir()
    failed_work, failed_args = setup_run(failed_dir, files_failure=True)
    _, result, _, _ = execute(failed_work, failed_args + ["--config", str(config)], matching_item())
    assert result['unverified'][0]['reason'] == 'files_incomplete'
    _, result, _, _ = execute(failed_work, failed_args, matching_item())
    assert result['unverified'][0]['reason'] == 'files_fetch_failed'
    assert not result['exemptions']['stats_exemption']


@pytest.mark.parametrize('exemption', ['data_only_pr', 'bot_owner_approval'])
def test_c5_existing_exemptions_do_not_override_failure(tmp_path, exemption):
    work, args = setup_run(tmp_path, rule=False, exemption=exemption)
    _, result, _, _ = execute(work, args, matching_item())
    assert not result['exemptions'][exemption]
    assert result['non_compliant'][0]['exemption'] == exemption
    assert result['non_compliant'][0]['failed_checks'] == ['author']


@pytest.mark.parametrize('scenario', ['no_function', 'no_rule_field', 'old_snapshot'])
def test_c4_against_fixed_golden(tmp_path, scenario):
    work, args = setup_run(tmp_path, rule=scenario != 'no_function', enabled=scenario != 'no_rule_field')
    item = matching_item()
    # The old-snapshot case must not already be exempt when the original is collected.
    if scenario == 'old_snapshot':
        item['headRefName'] = 'other'
    _, _, _, _ = execute(work, args, item)
    pointer = json.loads((work / 'out.json').read_text())
    snap_path = work / pointer['input']
    snapshot = json.loads(snap_path.read_text())
    if scenario == 'old_snapshot':
        del snapshot['prs'][0]['merged_by']
        del snapshot['prs'][0]['head_ref']
        snap_path.write_text(json.dumps(snapshot))
    _, current, _, _ = execute(work, args, item, offline=True)

    # Fake rules repository commits and their commit timestamps can vary between
    # environments; normalize those two metadata fields. No paths occur in reports.
    current['rules_repo_commit'] = '<rules-commit>'
    current['rules_repo_committed_at'] = '<rules-committed-at>'
    golden = json.loads(Path(__file__).with_name('compliance_stats_golden.json').read_text())
    assert list(report([])['exemptions']) == ['data_only_pr', 'bot_owner_approval', 'stats_exemption']
    assert current['exemptions'].pop('stats_exemption') == []
    assert current == golden[scenario]
