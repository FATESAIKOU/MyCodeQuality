"""Pure classification, aggregation, and rendering for merge-compliance reports."""

from __future__ import annotations

from typing import Any, Iterable, TypedDict

from mcqreport.common import ToolError

REPORT_KIND = "mcq-merge-compliance"
REPORT_SCHEMA_VERSION = 1
CONFIG_KIND = "mcq-merge-compliance-config"
CONFIG_SCHEMA_VERSION = 1

VALID_CHECK_STATUSES = frozenset({"pass", "fail", "warn"})
_ALLOWED_CONFIG_KEYS = frozenset({"kind", "schema_version", "excluded"})
_ALLOWED_EXCLUDED_KEYS = frozenset({"repo", "base_ref", "author", "path_prefixes", "reason"})


class ComplianceRecord(TypedDict, total=False):
    repo: str
    pr: int
    merged_at: str
    head_ref_oid: str
    base_ref: str
    excluded_reason: str
    unverified_reason: str
    checks: dict[str, dict[str, Any]]
    counted_check_keys: list[str]
    exemption_type: str | None
    approval_id: str | None
    exemption_id: str
    extra_checks: list[str]
    same_family_waiver: bool


def build_record_from_evaluation(
    *,
    repo: str,
    pr: int,
    merged_at: str,
    head_ref_oid: str,
    evaluation: dict[str, Any],
    counted_check_keys: Iterable[str],
    known_rule_keys: Iterable[str],
) -> ComplianceRecord:
    """Build a validated ComplianceRecord from an evaluate_pr() result dict."""
    checks = evaluation.get("checks")
    counted_list = list(counted_check_keys)
    _validate_checks(checks, counted_list)

    reference_keys = set(known_rule_keys)
    extra_checks = sorted(k for k in checks if k not in reference_keys)

    exemption_type: str | None = None
    approval_id: str | None = None
    bot_approval = evaluation.get("bot_owner_approval")
    data_only = evaluation.get("data_only_pr")
    if bot_approval is not None:
        if not isinstance(bot_approval, dict):
            raise ToolError("invalid_exemption_shape", "bot_owner_approval must be a mapping")
        exemption_type = "bot_owner_approval"
        raw_id = bot_approval.get("approval_id")
        approval_id = str(raw_id) if raw_id is not None else None
    elif data_only is not None:
        if not isinstance(data_only, dict):
            raise ToolError("invalid_exemption_shape", "data_only_pr must be a mapping")
        exemption_type = "data_only_pr"

    diff_family = checks.get("different_family")
    same_family_waiver = isinstance(diff_family, dict) and diff_family.get("same_family_waiver") is True

    return {
        "repo": repo,
        "pr": pr,
        "merged_at": merged_at,
        "head_ref_oid": head_ref_oid,
        "checks": checks,
        "counted_check_keys": counted_list,
        "exemption_type": exemption_type,
        "approval_id": approval_id,
        "extra_checks": extra_checks,
        "same_family_waiver": same_family_waiver,
    }


def _validate_checks(checks: Any, counted_keys: Iterable[str]) -> None:
    if not isinstance(checks, dict):
        raise ToolError("invalid_check_status", "evaluate_pr checks must be a mapping")
    missing = sorted(k for k in set(counted_keys) if k not in checks)
    if missing:
        raise ToolError("missing_counted_check", f"missing counted check keys: {', '.join(missing)}")
    for key, entry in checks.items():
        status = entry.get("status") if isinstance(entry, dict) else None
        if status not in VALID_CHECK_STATUSES:
            raise ToolError("invalid_check_status", f"invalid status for check {key}: {status!r}")


def parse_config(data: Any) -> dict[str, Any]:
    """Validate caller exclusion config JSON object (no unknown keys allowed)."""
    if not isinstance(data, dict):
        raise ToolError("invalid_config", "config must be a JSON object")
    unknown = set(data) - _ALLOWED_CONFIG_KEYS
    if unknown:
        raise ToolError("invalid_config", f"unknown config keys: {', '.join(sorted(unknown))}")
    if data.get("kind") != CONFIG_KIND:
        raise ToolError("invalid_config", f"config kind must be {CONFIG_KIND!r}")
    if data.get("schema_version") != CONFIG_SCHEMA_VERSION:
        raise ToolError("invalid_config", f"config schema_version must be {CONFIG_SCHEMA_VERSION}")
    excluded = data.get("excluded", [])
    if not isinstance(excluded, list):
        raise ToolError("invalid_config", "config excluded must be a list")
    normalized: list[dict[str, Any]] = []
    for idx, rule in enumerate(excluded):
        if not isinstance(rule, dict):
            raise ToolError("invalid_config", f"excluded[{idx}] must be an object")
        bad_keys = set(rule) - _ALLOWED_EXCLUDED_KEYS
        if bad_keys:
            raise ToolError(
                "invalid_config",
                f"unknown keys in excluded[{idx}]: {', '.join(sorted(bad_keys))}",
            )
        for req in ("repo", "base_ref", "reason"):
            if not isinstance(rule.get(req), str) or not rule[req].strip():
                raise ToolError("invalid_config", f"excluded[{idx}] missing non-empty {req}")
        item: dict[str, Any] = {
            "repo": rule["repo"],
            "base_ref": rule["base_ref"],
            "reason": rule["reason"],
        }
        if "author" in rule:
            if not isinstance(rule["author"], str) or not rule["author"].strip():
                raise ToolError("invalid_config", f"excluded[{idx}] author must be a non-empty string")
            item["author"] = rule["author"]
        if "path_prefixes" in rule:
            prefixes = rule["path_prefixes"]
            if not isinstance(prefixes, list) or not all(isinstance(p, str) and p for p in prefixes):
                raise ToolError("invalid_config", f"excluded[{idx}] path_prefixes must be non-empty strings")
            item["path_prefixes"] = list(prefixes)
        normalized.append(item)
    return {
        "kind": CONFIG_KIND,
        "schema_version": CONFIG_SCHEMA_VERSION,
        "excluded": normalized,
    }


def parse_owner_approvals(data: Any) -> dict[str, dict[str, str]]:
    """Normalize owner approvals mapping keyed by lowercase '<repo>#<pr>'."""
    if not isinstance(data, dict):
        raise ToolError("invalid_owner_approvals", "owner approvals must be a JSON object")
    out: dict[str, dict[str, str]] = {}
    for idx, (key, val) in enumerate(data.items()):
        if not isinstance(key, str) or not isinstance(val, dict):
            raise ToolError("invalid_owner_approvals", f"invalid owner approval entry #{idx}")
        approval_id = val.get("approval_id")
        head = val.get("head")
        if not isinstance(approval_id, str) or not isinstance(head, str):
            raise ToolError("invalid_owner_approvals", f"entry #{idx} must have approval_id and head strings")
        out[key.lower()] = {"approval_id": approval_id, "head": head}
    return out


def lookup_owner_approval(
    owner_approvals: dict[str, dict[str, str]] | None,
    repo: str,
    pr: int,
    head_ref_oid: str,
) -> str | None:
    """Return approval_id only when head matches PR headRefOid."""
    if not owner_approvals:
        return None
    entry = owner_approvals.get(f"{repo}#{pr}".lower())
    if not entry:
        return None
    if entry["head"] != head_ref_oid:
        return None
    return entry["approval_id"]


def match_excluded(
    config: dict[str, Any] | None,
    repo: str,
    base_ref: str,
    *,
    files_complete: bool,
    author: str | None = None,
    pr_files: list[str] | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Return (matching_rule, indeterminate).

    Continues past rules whose path_prefixes cannot be evaluated due to
    incomplete files; returns (None, True) only if no later rule matches.
    """
    if not config:
        return None, False
    repo_l = repo.lower()
    indeterminate = False
    for rule in config.get("excluded", []):
        if rule["repo"].lower() != repo_l:
            continue
        if rule["base_ref"] != base_ref:
            continue
        if "author" in rule and rule["author"] != author:
            continue
        if "path_prefixes" in rule:
            if not files_complete or pr_files is None:
                indeterminate = True
                continue
            prefixes = rule["path_prefixes"]
            if not pr_files or not all(any(path.startswith(p) for p in prefixes) for path in pr_files):
                continue
        return rule, False
    return None, indeterminate


def _empty_bucket() -> dict[str, Any]:
    return {
        "total_merged": 0,
        "population": 0,
        "non_compliant": 0,
        "exempt_total": 0,
        "excluded_total": 0,
        "unverified_total": 0,
    }


def classify_and_build_report(
    *,
    window_from: str,
    window_to: str,
    repos: list[str],
    rules_version: str,
    rules_schema_version: str,
    rules_repo_commit: str,
    rules_repo_committed_at: str,
    counted_check_keys: list[str],
    records: list[ComplianceRecord],
    inactive_rules: list[str] | None = None,
    owner_approval_unverified: bool = True,
    repo_errors: dict[str, str] | None = None,
    truncated: bool = False,
) -> dict[str, Any]:
    """Classify evaluated PR records and assemble a C-6 compliant report dict.

    Classification order: excluded -> unverified -> exemptions (only when all
    counted check keys are non-fail) -> population.
    """
    errors = dict(repo_errors) if repo_errors else {}
    by_repo: dict[str, dict[str, Any]] = {repo: _empty_bucket() for repo in repos}
    non_compliant: list[dict[str, Any]] = []
    exemptions: dict[str, list[dict[str, Any]]] = {
        "data_only_pr": [],
        "bot_owner_approval": [],
        "stats_exemption": [],
    }
    excluded: list[dict[str, Any]] = []
    unverified: list[dict[str, Any]] = []

    counted_default = list(counted_check_keys)
    extra_counts: dict[str, int] = {}
    waiver_count = 0

    for rec in records:
        repo = rec["repo"]
        if repo not in by_repo:
            by_repo[repo] = _empty_bucket()
        bucket = by_repo[repo]
        bucket["total_merged"] += 1

        if rec.get("excluded_reason") is not None:
            bucket["excluded_total"] += 1
            excluded.append(
                {
                    "repo": repo,
                    "pr": rec["pr"],
                    "base_ref": rec.get("base_ref", ""),
                    "reason": rec["excluded_reason"],
                }
            )
            continue

        if rec.get("unverified_reason") is not None:
            bucket["unverified_total"] += 1
            unverified.append(
                {
                    "repo": repo,
                    "pr": rec["pr"],
                    "reason": rec["unverified_reason"],
                }
            )
            continue

        if rec.get("exemption_type") == "stats_exemption":
            bucket["exempt_total"] += 1
            exemptions["stats_exemption"].append({"repo": repo, "pr": rec["pr"],
                "merged_at": rec["merged_at"], "head_ref_oid": rec["head_ref_oid"],
                "exemption_id": rec["exemption_id"]})
            continue

        pr_counted = rec.get("counted_check_keys", counted_default)
        checks = rec.get("checks")
        _validate_checks(checks, pr_counted)

        for extra_key in rec.get("extra_checks", []):
            extra_counts[extra_key] = extra_counts.get(extra_key, 0) + 1
        if rec.get("same_family_waiver"):
            waiver_count += 1

        failed = sorted(k for k in pr_counted if checks[k]["status"] == "fail")
        exemption_type = rec.get("exemption_type")

        if exemption_type in ("data_only_pr", "bot_owner_approval") and not failed:
            bucket["exempt_total"] += 1
            entry: dict[str, Any] = {
                "repo": repo,
                "pr": rec["pr"],
                "merged_at": rec["merged_at"],
                "head_ref_oid": rec["head_ref_oid"],
            }
            if exemption_type == "bot_owner_approval" and rec.get("approval_id") is not None:
                entry["approval_id"] = rec["approval_id"]
            exemptions[exemption_type].append(entry)
            continue

        bucket["population"] += 1
        if failed:
            bucket["non_compliant"] += 1
            details = {k: str(checks[k].get("detail", "")) for k in failed}
            non_compliant.append(
                {
                    "repo": repo,
                    "pr": rec["pr"],
                    "merged_at": rec["merged_at"],
                    "head_ref_oid": rec["head_ref_oid"],
                    "failed_checks": failed,
                    "details": details,
                    "exemption": exemption_type if exemption_type in ("data_only_pr", "bot_owner_approval") else None,
                }
            )

    total_merged = sum(b["total_merged"] for b in by_repo.values())
    population = sum(b["population"] for b in by_repo.values())
    non_compliant_count = sum(b["non_compliant"] for b in by_repo.values())
    exempt_total = sum(len(items) for items in exemptions.values())
    excluded_total = len(excluded)
    unverified_total = len(unverified)

    if total_merged != population + exempt_total + excluded_total + unverified_total:
        raise ToolError("identity_violation", "classification identity violated")

    complete = not truncated and not errors
    summary: dict[str, Any] = {
        "total_merged": total_merged if complete else None,
        "population": population if complete else None,
        "non_compliant": non_compliant_count if complete else None,
        "exempt_total": exempt_total,
        "excluded_total": excluded_total,
        "unverified_total": unverified_total,
    }

    if not complete:
        for repo, bucket in by_repo.items():
            if truncated or repo in errors:
                bucket["total_merged"] = None
                bucket["population"] = None
                bucket["non_compliant"] = None

    return {
        "kind": REPORT_KIND,
        "schema_version": REPORT_SCHEMA_VERSION,
        "complete": complete,
        "window": {"from": window_from, "to": window_to},
        "repos": list(repos),
        "rules_version": rules_version,
        "rules_schema_version": rules_schema_version,
        "rules_repo_commit": rules_repo_commit,
        "rules_repo_committed_at": rules_repo_committed_at,
        "counted_check_keys": sorted(counted_check_keys),
        "summary": summary,
        "by_repo": by_repo,
        "non_compliant": sorted(non_compliant, key=lambda r: (r["repo"], r["pr"])),
        "exemptions": {
            "data_only_pr": sorted(exemptions["data_only_pr"], key=lambda r: (r["repo"], r["pr"])),
            "bot_owner_approval": sorted(exemptions["bot_owner_approval"], key=lambda r: (r["repo"], r["pr"])),
            "stats_exemption": sorted(exemptions["stats_exemption"], key=lambda r: (r["repo"], r["pr"])),
        },
        "excluded": sorted(excluded, key=lambda r: (r["repo"], r["pr"])),
        "unverified": sorted(unverified, key=lambda r: (r["repo"], r["pr"])),
        "notes": {
            "extra_checks_not_counted": dict(sorted(extra_counts.items())),
            "inactive_rules": sorted(inactive_rules) if inactive_rules else [],
            "same_family_waiver_count": waiver_count,
            "owner_approval_unverified": owner_approval_unverified,
            "repo_errors": dict(sorted(errors.items())),
            "truncated": bool(truncated),
        },
    }


def _fmt_count(value: Any) -> str:
    return "n/a" if value is None else str(value)


def render_markdown(report: dict[str, Any]) -> str:
    """Render report as a deterministic human-readable Markdown summary."""
    s = report["summary"]
    lines = [
        "# Merge Compliance Report",
        "",
        f"- Window: `{report['window']['from']}` to `{report['window']['to']}`",
        f"- Complete: `{str(report['complete']).lower()}`",
        f"- Rules version: `{report['rules_version']}` (schema `{report['rules_schema_version']}`)",
        f"- Rules commit: `{report['rules_repo_commit']}` ({report['rules_repo_committed_at']})",
        f"- Counted check keys: `{', '.join(report['counted_check_keys'])}`",
        "",
        "## Summary",
        "",
        f"- Total merged: `{_fmt_count(s['total_merged'])}`",
        f"- Population: `{_fmt_count(s['population'])}`",
        f"- Non-compliant: `{_fmt_count(s['non_compliant'])}`",
        f"- Exempt: `{_fmt_count(s['exempt_total'])}`",
        f"- Excluded: `{_fmt_count(s['excluded_total'])}`",
        f"- Unverified: `{_fmt_count(s['unverified_total'])}`",
        "",
        "## By Repo",
        "",
        "| Repo | Total | Population | Non-compliant | Exempt | Excluded | Unverified |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for repo in sorted(report["by_repo"]):
        b = report["by_repo"][repo]
        lines.append(
            f"| {repo} | {_fmt_count(b['total_merged'])} | {_fmt_count(b['population'])} "
            f"| {_fmt_count(b['non_compliant'])} | {_fmt_count(b['exempt_total'])} "
            f"| {_fmt_count(b['excluded_total'])} | {_fmt_count(b['unverified_total'])} |"
        )

    lines.extend(["", "## Non-compliant", ""])
    if report["non_compliant"]:
        for item in report["non_compliant"]:
            ex = f" (exemption: {item['exemption']})" if item.get("exemption") else ""
            lines.append(f"- {item['repo']}#{item['pr']}: {', '.join(item['failed_checks'])}{ex}")
    else:
        lines.append("- None")

    lines.extend(["", "## Exemptions", ""])
    exempt_rows = [
        f"- data_only_pr: {item['repo']}#{item['pr']}"
        for item in report["exemptions"]["data_only_pr"]
    ] + [
        f"- bot_owner_approval: {item['repo']}#{item['pr']}"
        + (f" ({item['approval_id']})" if item.get("approval_id") else "")
        for item in report["exemptions"]["bot_owner_approval"]
    ] + [
        f"- stats_exemption: {item['repo']}#{item['pr']} ({item['exemption_id']})"
        for item in report["exemptions"].get("stats_exemption", [])
    ]
    lines.extend(exempt_rows or ["- None"])

    lines.extend(["", "## Excluded", ""])
    if report["excluded"]:
        for item in report["excluded"]:
            lines.append(f"- {item['repo']}#{item['pr']} ({item['base_ref']}): {item['reason']}")
    else:
        lines.append("- None")

    lines.extend(["", "## Unverified", ""])
    if report["unverified"]:
        for item in report["unverified"]:
            lines.append(f"- {item['repo']}#{item['pr']}: {item['reason']}")
    else:
        lines.append("- None")

    notes = report["notes"]
    lines.extend(
        [
            "",
            "## Notes",
            "",
            f"- Extra checks not counted: `{notes['extra_checks_not_counted']}`",
            f"- Inactive rules: `{notes['inactive_rules']}`",
            f"- Same-family waiver count: `{notes['same_family_waiver_count']}`",
            f"- Owner approval unverified: `{str(notes['owner_approval_unverified']).lower()}`",
            f"- Truncated: `{str(notes['truncated']).lower()}`",
            f"- Repo errors: `{notes['repo_errors']}`",
        ]
    )
    return "\n".join(lines) + "\n"
