"""Unit tests for mcqweekly.compliance (C-4 and C-6)."""

from __future__ import annotations

import pytest

from mcqreport.common import ToolError
from mcqweekly.compliance import (
    build_record_from_evaluation,
    classify_and_build_report,
    lookup_owner_approval,
    match_excluded,
    parse_config,
    parse_owner_approvals,
    render_markdown,
)
from mcqweekly.fsio import render


def _base_report_kwargs(records: list[dict]) -> dict:
    return {
        "window_from": "2030-01-01T00:00:00Z",
        "window_to": "2030-01-08T00:00:00Z",
        "repos": ["acme/widgets"],
        "rules_version": "2030-01-01.1",
        "rules_schema_version": "1.0.0",
        "rules_repo_commit": "0" * 40,
        "rules_repo_committed_at": "2030-01-01T00:00:00Z",
        "counted_check_keys": ["author", "ci", "review_comment"],
        "records": records,
    }


def test_c4_config_rejects_unknown_keys() -> None:
    with pytest.raises(ToolError) as exc:
        parse_config(
            {
                "kind": "mcq-merge-compliance-config",
                "schema_version": 1,
                "excluded": [],
                "unexpected": True,
            }
        )
    assert exc.value.code == "invalid_config"

    with pytest.raises(ToolError) as exc2:
        parse_config(
            {
                "kind": "mcq-merge-compliance-config",
                "schema_version": 1,
                "excluded": [
                    {
                        "repo": "acme/widgets",
                        "base_ref": "data/auto",
                        "reason": "auto",
                        "extra": 1,
                    }
                ],
            }
        )
    assert exc2.value.code == "invalid_config"


def test_c4_match_excluded_path_prefixes_and_indeterminate() -> None:
    cfg = parse_config(
        {
            "kind": "mcq-merge-compliance-config",
            "schema_version": 1,
            "excluded": [
                {
                    "repo": "acme/widgets",
                    "base_ref": "data/auto",
                    "path_prefixes": ["data/v1/"],
                    "reason": "auto data",
                }
            ],
        }
    )
    assert match_excluded(cfg, "acme/widgets", "data/auto", pr_files=["data/v1/a.json"], files_complete=True) == (
        cfg["excluded"][0],
        False,
    )
    assert match_excluded(cfg, "acme/widgets", "data/auto", pr_files=["data/v1/a.json", "src/x.py"], files_complete=True) == (
        None,
        False,
    )
    assert match_excluded(cfg, "acme/widgets", "data/auto", pr_files=["data/v1/a.json"], files_complete=False) == (
        None,
        True,
    )

    # Must not short-circuit a later rule that has no path_prefixes
    cfg2 = parse_config(
        {
            "kind": "mcq-merge-compliance-config",
            "schema_version": 1,
            "excluded": [
                {
                    "repo": "acme/widgets",
                    "base_ref": "data/auto",
                    "path_prefixes": ["data/v1/"],
                    "reason": "r1",
                },
                {
                    "repo": "acme/widgets",
                    "base_ref": "data/auto",
                    "reason": "r2",
                },
            ],
        }
    )
    hit, indet = match_excluded(cfg2, "acme/widgets", "data/auto", pr_files=None, files_complete=False)
    assert indet is False
    assert isinstance(hit, dict) and hit["reason"] == "r2"


def test_c4_owner_approval_requires_matching_head() -> None:
    approvals = parse_owner_approvals(
        {"ACME/Widgets#42": {"approval_id": "apr-1", "head": "a" * 40}}
    )
    assert lookup_owner_approval(approvals, "acme/widgets", 42, "a" * 40) == "apr-1"
    assert lookup_owner_approval(approvals, "acme/widgets", 42, "b" * 40) is None


def test_c4_classify_rejects_missing_checks_or_invalid_status() -> None:
    with pytest.raises(ToolError) as exc1:
        classify_and_build_report(
            **_base_report_kwargs(
                [{"repo": "acme/widgets", "pr": 1, "merged_at": "2030-01-02T00:00:00Z", "head_ref_oid": "1" * 40}]
            )
        )
    assert exc1.value.code == "invalid_check_status"

    with pytest.raises(ToolError) as exc2:
        classify_and_build_report(
            **_base_report_kwargs(
                [
                    {
                        "repo": "acme/widgets",
                        "pr": 1,
                        "merged_at": "2030-01-02T00:00:00Z",
                        "head_ref_oid": "1" * 40,
                        "checks": {"author": {"status": "pass"}},
                    }
                ]
            )
        )
    assert exc2.value.code == "missing_counted_check"

    with pytest.raises(ToolError) as exc3:
        classify_and_build_report(
            **_base_report_kwargs(
                [
                    {
                        "repo": "acme/widgets",
                        "pr": 1,
                        "merged_at": "2030-01-02T00:00:00Z",
                        "head_ref_oid": "1" * 40,
                        "checks": {
                            "author": {"status": "pass"},
                            "ci": {"status": "error"},
                            "review_comment": {"status": "pass"},
                        },
                    }
                ]
            )
        )
    assert exc3.value.code == "invalid_check_status"


def test_c4_build_record_from_evaluation_upstream_shapes() -> None:
    bot_rec = build_record_from_evaluation(
        repo="acme/widgets",
        pr=5,
        merged_at="2030-01-02T00:00:00Z",
        head_ref_oid="5" * 40,
        evaluation={
            "checks": {
                "author": {"status": "pass", "detail": ""},
                "ci": {"status": "pass", "detail": ""},
                "review_comment": {"status": "pass", "detail": ""},
                "different_family": {"status": "pass", "same_family_waiver": True},
                "lean_line": {"status": "fail", "detail": "extra"},
            },
            "bot_owner_approval": {"login": "bot-user", "approval_id": "apr-5"},
        },
        counted_check_keys=["author", "ci", "review_comment"],
        known_rule_keys=["author", "ci", "review_comment", "different_family"],
    )
    data_only_rec = build_record_from_evaluation(
        repo="acme/widgets",
        pr=6,
        merged_at="2030-01-03T00:00:00Z",
        head_ref_oid="6" * 40,
        evaluation={
            "checks": {
                "author": {"status": "pass", "detail": ""},
                "ci": {"status": "pass", "detail": ""},
                "review_comment": {"status": "pass", "detail": ""},
            },
            "data_only_pr": {"repo": "acme/widgets", "files": ["data/a.json"], "head": "6" * 40},
        },
        counted_check_keys=["author", "ci", "review_comment"],
        known_rule_keys=["author", "ci", "review_comment", "different_family"],
    )
    report = classify_and_build_report(**_base_report_kwargs([bot_rec, data_only_rec]))
    assert report["summary"]["exempt_total"] == 2
    assert report["exemptions"]["bot_owner_approval"][0]["approval_id"] == "apr-5"
    assert len(report["exemptions"]["data_only_pr"]) == 1
    assert report["notes"]["extra_checks_not_counted"] == {"lean_line": 1}
    assert report["notes"]["same_family_waiver_count"] == 1

    with pytest.raises(ToolError) as exc_shape:
        build_record_from_evaluation(
            repo="acme/widgets",
            pr=7,
            merged_at="2030-01-04T00:00:00Z",
            head_ref_oid="7" * 40,
            evaluation={
                "checks": {
                    "author": {"status": "pass"},
                    "ci": {"status": "pass"},
                    "review_comment": {"status": "pass"},
                },
                "bot_owner_approval": True,
            },
            counted_check_keys=["author", "ci", "review_comment"],
            known_rule_keys=["author", "ci", "review_comment"],
        )
    assert exc_shape.value.code == "invalid_exemption_shape"


def test_c4_exemption_with_ci_fail_stays_in_population_and_non_compliant() -> None:
    records = [
        {
            "repo": "acme/widgets",
            "pr": 1,
            "merged_at": "2030-01-02T00:00:00Z",
            "head_ref_oid": "1" * 40,
            "exemption_type": "data_only_pr",
            "checks": {
                "author": {"status": "pass", "detail": ""},
                "ci": {"status": "pass", "detail": ""},
                "review_comment": {"status": "pass", "detail": ""},
            },
        },
        {
            "repo": "acme/widgets",
            "pr": 2,
            "merged_at": "2030-01-03T00:00:00Z",
            "head_ref_oid": "2" * 40,
            "exemption_type": "bot_owner_approval",
            "approval_id": "apr-2",
            "checks": {
                "author": {"status": "pass", "detail": ""},
                "ci": {"status": "fail", "detail": "ci red"},
                "review_comment": {"status": "pass", "detail": ""},
            },
        },
        {
            "repo": "acme/widgets",
            "pr": 3,
            "base_ref": "data/auto",
            "excluded_reason": "automated data branch",
        },
        {
            "repo": "acme/widgets",
            "pr": 4,
            "unverified_reason": "ci_truncated",
        },
    ]
    report = classify_and_build_report(**_base_report_kwargs(records))
    s = report["summary"]
    assert s == {
        "total_merged": 4,
        "population": 1,
        "non_compliant": 1,
        "exempt_total": 1,
        "excluded_total": 1,
        "unverified_total": 1,
    }
    assert len(report["non_compliant"]) == 1
    assert report["non_compliant"][0]["pr"] == 2
    assert report["non_compliant"][0]["exemption"] == "bot_owner_approval"
    assert report["non_compliant"][0]["failed_checks"] == ["ci"]
    md = render_markdown(report)
    assert "## Non-compliant" in md and "acme/widgets#2" in md
    assert "## Exemptions" in md and "acme/widgets#1" in md
    assert "## Excluded" in md and "acme/widgets#3" in md
    assert "## Unverified" in md and "acme/widgets#4" in md


def test_c6_incomplete_report_sets_null_and_markdown_na() -> None:
    report = classify_and_build_report(
        **_base_report_kwargs([]),
        repo_errors={"acme/widgets": "enum_failed"},
    )
    assert report["complete"] is False
    assert report["summary"]["total_merged"] is None
    assert report["summary"]["population"] is None
    assert report["summary"]["non_compliant"] is None
    assert report["by_repo"]["acme/widgets"]["total_merged"] is None
    md = render_markdown(report)
    assert "n/a" in md
    assert "`None`" not in md


def test_c6_deterministic_json_and_markdown_output() -> None:
    records = [
        {
            "repo": "acme/widgets",
            "pr": 10,
            "merged_at": "2030-01-02T00:00:00Z",
            "head_ref_oid": "1" * 40,
            "checks": {
                "author": {"status": "pass", "detail": ""},
                "ci": {"status": "pass", "detail": ""},
                "review_comment": {"status": "pass", "detail": ""},
            },
        }
    ]
    r1 = classify_and_build_report(
        **_base_report_kwargs(records),
        inactive_rules=["no_ci_fail_for_non_doc"],
    )
    r2 = classify_and_build_report(
        **_base_report_kwargs(records),
        inactive_rules=["no_ci_fail_for_non_doc"],
    )
    assert render(r1) == render(r2)
    assert render_markdown(r1) == render_markdown(r2)
    assert "acme/widgets" in render_markdown(r1)
    assert "no_ci_fail_for_non_doc" in render_markdown(r1)
