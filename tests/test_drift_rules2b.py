"""#139 PR-2b: the gate, cron, runs-on, permissions and with-key rules, plus the digest waiver (contracts C-11,
C-14, C-25, C-26, C-27, C-28), run on inline synthetic callers. Expected values are relative to the fixture template.
"""

import json
from pathlib import Path

import pytest

from drift_helpers import LATEST, MCQ, TEMPLATE, sha256
from drift_inline import policy, quote, snapshot
from mcqreport import drift_rules
from mcqreport.drift import build_drift, exit_code, render_md
from mcqreport.drift_gate import ROLES, analyze_gate, normalize_if
from mcqreport.drift_rules import INVALID, check_detail
from mcqreport.wfparse import parse_workflow

REPO_ROOT = Path(__file__).resolve().parent.parent
PIN = LATEST
REPO = "acme/w"
ROLE_JSON = '["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR"]'
TASK_IF = (
    f"(github.event_name == 'issues' && contains(fromJSON('{ROLE_JSON}'), github.event.issue.author_association))"
    " || github.event.schedule == '41 2 * * *'"
    " || (github.event_name == 'workflow_dispatch' && inputs.tickets != '')"
)
ON_STANDARD = (
    "on:\n  issues:\n    types: [opened, edited]\n  schedule:\n    - cron: '41 2 * * *'\n"
    "  workflow_dispatch:\n    inputs:\n      tickets:\n        description: tickets\n        required: false\n"
)
CODE_JOB = (
    f"  code:\n    uses: acme/quality-tool/.github/workflows/code-quality-report.yml@{PIN}\n"
    f"    with:\n      qmetrics-ref: \"{PIN}\"\n    permissions:\n      contents: read\n"
)
TASK_PERMS = "      contents: read\n      issues: read\n"


def task_job(if_text=TASK_IF, *, extra_with="", perms=TASK_PERMS, uses=None, name="task"):
    """The task job; if_text None omits the `if` line."""
    head = f"  {name}:\n"
    if if_text is not None:
        head += f"    if: {quote(if_text)}\n"
    uses_line = uses or f"acme/quality-tool/.github/workflows/task-quality-report.yml@{PIN}"
    return (head + f"    uses: {uses_line}\n    with:\n      qmetrics-ref: \"{PIN}\"\n{extra_with}"
            f"    permissions:\n{perms}")


def caller(*, on=ON_STANDARD, top="permissions: {}\n", code=CODE_JOB, task=None):
    return f"name: quality-report\n{on}{top}jobs:\n{code}{task if task is not None else task_job()}"


def run(tmp_path, repos, *, defaults=None, repo_overrides=None, fail_on="warn"):
    overrides = {}
    if defaults is not None:
        overrides["defaults"] = defaults
    if repo_overrides is not None:
        overrides["repos"] = repo_overrides
    snap = snapshot(tmp_path / "snap", repos)
    report = build_drift(str(snap), policy(**overrides), policy_sha256="0" * 64, fail_on=fail_on)
    return report


def findings(report, repo=REPO):
    return [f for r in report["repos"] if r["repo"] == repo for f in r["findings"]]


def codes(report, repo=REPO):
    return sorted((f["code"], f["severity"], f["detail"].get("reason")) for f in findings(report, repo))


def only(report, code, repo=REPO):
    return [f for f in findings(report, repo) if f["code"] == code]


# ---- C-25: the template is its own caller, and the reusables parse ----------------------------------------


def test_c25_template_as_sole_caller_has_no_findings(tmp_path):
    template_text = (TEMPLATE / "quality-report.yml").read_text(encoding="utf-8")
    report = run(tmp_path, {"acme/self": {"quality-report.yml": template_text}},
                 repo_overrides={"acme/self": {"pin_groups": []}})
    assert findings(report, "acme/self") == []


def test_c25_template_task_gate_is_the_standard_three_clause_form():
    template_text = (TEMPLATE / "quality-report.yml").read_text(encoding="utf-8")
    template_if = parse_workflow(template_text)["jobs"]["task"]["if"]
    norm = normalize_if(template_if)
    assert len(norm.clauses) == 3
    assert analyze_gate(template_if, True, frozenset(ROLES))["state"] == "ok"


def test_c25_template_task_gate_that_is_not_standard_is_bad_template(tmp_path):
    from mcqreport.common import ToolError
    template_dir = tmp_path / "template"
    template_dir.mkdir()
    for name in ("quality-report.yml", "code-quality-report.yml", "task-quality-report.yml"):
        (template_dir / name).write_bytes((TEMPLATE / name).read_bytes())
    text = (TEMPLATE / "quality-report.yml").read_text(encoding="utf-8")
    (template_dir / "quality-report.yml").write_text(text.replace("inputs.tickets != ''", "inputs.tickets == ''"),
                                                     encoding="utf-8")
    snap = snapshot(tmp_path / "snap", {REPO: {"quality-report.yml": caller()}}, template_dir=template_dir)
    with pytest.raises(ToolError) as info:
        build_drift(str(snap), policy(), policy_sha256="0" * 64)
    assert info.value.code == "bad_template"


def test_c25_real_reusables_parse_and_accept_the_template_with_keys():
    code = parse_workflow((REPO_ROOT / ".github/workflows/code-quality-report.yml").read_text(encoding="utf-8"))
    task = parse_workflow((REPO_ROOT / ".github/workflows/task-quality-report.yml").read_text(encoding="utf-8"))
    assert {"qmetrics-ref"} <= set(code["on"]["workflow_call"]["inputs"])
    assert {"qmetrics-ref"} <= set(task["on"]["workflow_call"]["inputs"])


# ---- C-11: the gate rules and their policy ----------------------------------------------------------------


def test_c11_standard_caller_has_no_gate_findings(tmp_path):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller()}})
    assert findings(report) == []


def test_c11_missing_gate_is_error_and_not_required_makes_it_info(tmp_path):
    repos = {REPO: {"quality-report.yml": caller(task=task_job(if_text=None))}}
    assert codes(run(tmp_path, repos)) == [("gate_missing", "error", None)]
    info = run(tmp_path, repos, defaults={"gate": {"mode": "not_required"}})
    assert codes(info) == [("gate_missing", "info", None)]


@pytest.mark.parametrize(("if_text", "reason"), [
    (TASK_IF + " || github.event_name == 'push'", "not_exact"),
    (TASK_IF.replace(ROLE_JSON, '["OWNER","MEMBER","COLLABORATOR","NONE"]'), "roles_invalid"),
    (TASK_IF.replace(ROLE_JSON, '[CONTRIBUTOR]'), "roles_unparseable"),
    (TASK_IF.replace(ROLE_JSON, '["MEMBER","COLLABORATOR","CONTRIBUTOR"]'), "roles_missing"),
    ("(" + TASK_IF, "unparseable_if"),
    (TASK_IF.replace(" && ", " && ", 1), "non_ascii_in_expr"),
    (TASK_IF.replace(f"fromJSON('{ROLE_JSON}')", 'fromJSON("[OWNER]")'), "quote_rewrite_unsafe"),
])
def test_c11_every_nonstandard_reason_is_error_and_exits_4(tmp_path, if_text, reason):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=if_text))}}, fail_on="error")
    gate_findings = only(report, "gate_nonstandard")
    assert [f["detail"]["reason"] for f in gate_findings] == [reason]
    assert gate_findings[0]["severity"] == "error"
    assert exit_code(report) == 4


def test_c11_roles_extra_comes_from_the_policy_allowed_set(tmp_path):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller()}}, defaults={"gate_roles_allowed": ["OWNER", "MEMBER"]})
    finding = only(report, "gate_nonstandard")[0]
    assert finding["detail"]["reason"] == "roles_extra"
    assert finding["detail"]["extra"] == ["COLLABORATOR", "CONTRIBUTOR"]


def test_c11_missing_contributor_is_ok_but_reported_as_if_differs(tmp_path):
    subset = TASK_IF.replace(',"CONTRIBUTOR"', "")
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=subset))}})
    assert only(report, "gate_nonstandard") == []
    assert [f["severity"] for f in only(report, "if_differs")] == ["info"]
    task = [j for j in report["repos"][0]["jobs"] if j["job"] == "task"][0]
    assert task["gate"]["state"] == "ok" and task["gate"]["roles"] == ["COLLABORATOR", "MEMBER", "OWNER"]


def test_c11_gate_roles_null_rejects_none_as_invalid(tmp_path):
    bad = TASK_IF.replace(ROLE_JSON, '["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR","NONE"]')
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=bad))}})
    assert [f["detail"]["reason"] for f in only(report, "gate_nonstandard")] == ["roles_invalid"]


def _digest_policy(sha, reason="reviewed push branch", repo=REPO):
    return {repo: {"if_digests": [{"sha256": sha, "reason": reason}]}}


def test_c11_matching_digest_waives_gate_nonstandard_and_is_listed(tmp_path):
    odd = TASK_IF + " || github.event_name == 'push'"
    sha = normalize_if(odd).n1
    from hashlib import sha256 as digest
    hexsha = digest(sha.encode("utf-8")).hexdigest()
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=odd))}},
                 repo_overrides=_digest_policy(hexsha))
    finding = only(report, "gate_nonstandard")[0]
    assert finding["waived"] is True and finding["waiver_reason"] == "reviewed push branch"
    assert report["summary"]["waived_digests"] == [
        {"repo": REPO, "file": "quality-report.yml", "job": "task", "if_sha256": hexsha,
         "reason": "reviewed push branch"},
    ]
    assert report["summary"]["waived"] == 1
    assert exit_code(report) == 0


def test_c11_one_character_change_or_another_repo_does_not_waive(tmp_path):
    odd = TASK_IF + " || github.event_name == 'push'"
    from hashlib import sha256 as digest
    hexsha = digest(normalize_if(odd).n1.encode("utf-8")).hexdigest()
    other = TASK_IF + " || github.event_name == 'pushs'"
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=other))}},
                 repo_overrides=_digest_policy(hexsha))
    assert only(report, "gate_nonstandard")[0]["waived"] is False
    elsewhere = run(tmp_path / "b", {
        REPO: {"quality-report.yml": caller(task=task_job(if_text=odd))},
        "acme/other": {"quality-report.yml": caller()},
    }, repo_overrides=_digest_policy(hexsha, repo="acme/other"))
    assert only(elsewhere, "gate_nonstandard")[0]["waived"] is False
    assert elsewhere["summary"]["waived_digests"] == []


def test_c11_gate_missing_cannot_be_waived_by_any_digest(tmp_path):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=None))}},
                 repo_overrides=_digest_policy("a" * 64))
    assert only(report, "gate_missing")[0]["waived"] is False


def test_c11_defaults_if_digests_must_be_empty(tmp_path):
    from mcqreport.common import ToolError
    with pytest.raises(ToolError) as info:
        policy(defaults={"if_digests": [{"sha256": "a" * 64, "reason": "x"}]})
    assert info.value.code == "bad_policy"


def test_c11_generic_waiver_on_gate_nonstandard_is_not_listed_as_digest(tmp_path):
    odd = TASK_IF + " || github.event_name == 'push'"
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=odd))}},
                 repo_overrides={REPO: {"waivers": [{"code": "gate_nonstandard", "reason": "temporary"}]}})
    assert only(report, "gate_nonstandard")[0]["waiver_reason"] == "temporary"
    assert report["summary"]["waived_digests"] == []


def test_c11_issue_trigger_missing_is_error_and_not_required_makes_it_info(tmp_path):
    no_issues = caller(on=ON_STANDARD.replace("  issues:\n    types: [opened, edited]\n", ""))
    assert codes(run(tmp_path, {REPO: {"quality-report.yml": no_issues}})) == [
        ("issue_trigger_missing", "error", "no_on_issues"),
    ]
    info = run(tmp_path, {REPO: {"quality-report.yml": no_issues}}, defaults={"gate": {"mode": "not_required"}})
    assert codes(info) == [("issue_trigger_missing", "info", "no_on_issues")]


# ---- C-14: cron, runs-on, permissions -----------------------------------------------------------------------


def test_c14_cron_differs_warns_unless_allowed_by_policy(tmp_path):
    extra = ON_STANDARD.replace("- cron: '41 2 * * *'", "- cron: '41 2 * * *'\n    - cron: '17 3 * * 1'")
    repos = {REPO: {"quality-report.yml": caller(on=extra)}}
    assert codes(run(tmp_path, repos)) == [("cron_differs", "warn", None)]
    assert codes(run(tmp_path / "b", repos, defaults={"cron_allow": ["17 3 * * 1"]})) == []


def test_c14_cron_if_mismatch_is_error_when_the_clause_cron_is_not_scheduled(tmp_path):
    other = TASK_IF.replace("41 2 * * *", "17 3 * * 1")
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=other))}})
    finding = only(report, "cron_if_mismatch")
    assert [f["severity"] for f in finding] == ["error"] and finding[0]["detail"]["cron"] == "17 3 * * 1"


def test_c14_runs_on_differs_warns_and_policy_allows_the_label(tmp_path):
    job = task_job(extra_with="      runs-on: self-hosted\n")
    repos = {REPO: {"quality-report.yml": caller(task=job)}}
    report = run(tmp_path, repos)
    finding = only(report, "runs_on_differs")[0]
    assert finding["severity"] == "warn" and finding["detail"] == {
        "runs_on": "self-hosted", "template_runs_on": "ubuntu-latest",
    }
    assert only(run(tmp_path / "b", repos, defaults={"runs_on": ["self-hosted"]}), "runs_on_differs") == []


def test_c14_runs_on_equal_to_template_default_is_not_reported(tmp_path):
    job = task_job(extra_with="      runs-on: ubuntu-latest\n")
    assert only(run(tmp_path, {REPO: {"quality-report.yml": caller(task=job)}}), "runs_on_differs") == []


def test_c14_runner_labels_compare_without_outer_quotes(tmp_path):
    job = task_job(extra_with="      runs-on: '\"ubuntu-latest\"'\n")
    assert only(run(tmp_path, {REPO: {"quality-report.yml": caller(task=job)}}), "runs_on_differs") == []


def test_c14_permissions_excess_write_is_error(tmp_path):
    job = task_job(perms="      contents: write\n      issues: read\n")
    finding = only(run(tmp_path, {REPO: {"quality-report.yml": caller(task=job)}}), "permissions_drift")[0]
    assert finding["severity"] == "error" and finding["detail"] == {
        "reason": "excess", "keys": ["contents"], "values": ["write"],
    }


def test_c14_permissions_missing_read_key_is_error(tmp_path):
    job = task_job(perms="      contents: read\n")
    finding = only(run(tmp_path, {REPO: {"quality-report.yml": caller(task=job)}}), "permissions_drift")[0]
    assert finding["detail"] == {"reason": "missing", "keys": ["issues"], "values": ["read"]}


def test_c14_toplevel_permissions_is_warn_for_caller_and_legacy_files(tmp_path):
    top = "permissions:\n  contents: read\n"
    finding = only(run(tmp_path, {REPO: {"quality-report.yml": caller(top=top)}}), "permissions_drift")[0]
    assert finding["severity"] == "warn" and finding["job"] is None
    assert finding["detail"] == {"reason": "toplevel", "keys": ["contents"], "values": ["read"]}
    legacy = caller(code="", task="").replace("jobs:\n", "jobs:\n  old:\n    uses: "
                                                     f"acme/quality-tool/.github/workflows/quality.yml@{PIN}\n")
    legacy = legacy.replace("permissions: {}\n", top)
    report = run(tmp_path / "b", {REPO: {"legacy.yml": legacy}})
    assert [f["detail"]["reason"] for f in only(report, "permissions_drift")] == ["toplevel"]


def test_c14_legacy_job_is_not_checked_for_job_level_permissions(tmp_path):
    legacy = (f"name: old\non:\n  issues:\n    types: [opened]\npermissions: {{}}\njobs:\n  old:\n"
              f"    uses: acme/quality-tool/.github/workflows/quality.yml@{PIN}\n")
    report = run(tmp_path, {REPO: {"legacy.yml": legacy}})
    assert only(report, "permissions_drift") == []


def test_c14_if_differs_is_suppressed_when_the_gate_is_not_ok(tmp_path):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=None))}})
    assert only(report, "if_differs") == []


def test_c14_task_job_with_unknown_with_key(tmp_path):
    job = task_job(extra_with="      runs_on: self-hosted\n")
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=job)}})
    unknown = only(report, "unknown_with_key")
    assert [(f["severity"], f["detail"]) for f in unknown] == [("error", {"key": "runs_on"})]


def test_c27_legacy_job_with_keys_is_not_checked(tmp_path):
    legacy = (f"name: old\non:\n  issues:\n    types: [opened]\npermissions: {{}}\njobs:\n  old:\n"
              f"    uses: acme/quality-tool/.github/workflows/quality.yml@{PIN}\n    with:\n      anything: 1\n")
    assert only(run(tmp_path, {REPO: {"legacy.yml": legacy}}), "unknown_with_key") == []


# ---- C-26: the issues trigger in its three shapes -----------------------------------------------------------


@pytest.mark.parametrize("trigger", ["on: issues\n", "on: [push, issues]\n"])
def test_c26_scalar_and_sequence_triggers_count_as_issues(tmp_path, trigger):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(on=trigger)}})
    assert only(report, "issue_trigger_missing") == []
    assert only(report, "gate_missing") == []


def test_c26_push_only_trigger_is_no_issues(tmp_path):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(on="on: [push]\n")}})
    assert [f["detail"]["reason"] for f in only(report, "issue_trigger_missing")] == ["no_on_issues"]


# ---- C-28: detail values are validated centrally; reasons per code (L5, L6) ---------------------------------


def test_c28_permission_keys_and_values_are_validated_by_the_engine():
    clean, invalid = check_detail("permissions_drift", {"reason": "excess", "keys": ["BAD KEY"], "values": ["write"]})
    assert clean["keys"] == INVALID and invalid == ["permissions"]
    clean, invalid = check_detail("permissions_drift", {"reason": "excess", "keys": ["contents"], "values": ["admin"]})
    assert clean["values"] == INVALID and invalid == ["permissions"]


def test_c28_refs_with_an_invalid_value_are_reported_not_silently_replaced():
    clean, invalid = check_detail("pin_split", {"refs": {"task": "bad ref!", "code": "v1.0"}})
    assert clean["refs"]["task"] == INVALID and clean["refs"]["code"] == "v1.0"
    assert invalid == ["uses"]


def test_c28_a_reason_from_another_code_is_dropped_as_invalid():
    clean, invalid = check_detail("pin_stale", {"reason": "too_large", "ref": "v1.0", "max_behind": 3})
    assert clean["reason"] == INVALID and invalid == ["uses"]
    clean, _ = check_detail("file_skipped", {"reason": "behind", "size": 9})
    assert clean["reason"] == INVALID


def test_c28_gate_output_carries_no_workflow_text(tmp_path):
    marker = "zz-marker-7731"
    odd = TASK_IF + f" || github.event.actor == '{marker}'"
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=odd))}})
    assert marker not in json.dumps(report, sort_keys=True)


def test_c28_gate_output_object_matches_the_schema(tmp_path):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller()}})
    task = [j for j in report["repos"][0]["jobs"] if j["job"] == "task"][0]
    assert set(task["gate"]) == {"state", "roles", "matches_template", "if_sha256"}
    assert task["gate"]["matches_template"] is True
    code = [j for j in report["repos"][0]["jobs"] if j["job"] == "code"][0]
    assert code["gate"] is None


# ---- L1, L2, L4, L7: review items that these rules touch ----------------------------------------------------


def test_l1_ok_entry_over_the_byte_limit_is_skipped_not_refused(tmp_path):
    big = "x" * (262144 + 1)
    report = run(tmp_path, {REPO: {"quality-report.yml": big}})
    assert codes(report) == [("file_skipped", "info", "too_large")]
    assert report["summary"]["skipped_files"] == 1


def test_l2_too_large_file_withholds_no_caller_and_missing_job_shape(tmp_path):
    big = "x" * (262144 + 1)
    report = run(tmp_path, {REPO: {"quality-report.yml": big}})
    assert only(report, "no_caller") == [] and only(report, "job_shape") == []


def test_l4_invalid_job_id_is_reported_once(tmp_path):
    # A non-SHA uses ref makes pin_invalid carry the bad job id, so the id is sanitised in two places (L4).
    body = caller(task=task_job(name="a b", uses=f"acme/quality-tool/.github/workflows/task-quality-report.yml@main"))
    report = run(tmp_path, {REPO: {"quality-report.yml": body}})
    invalid_jobs = [f for f in findings(report) if f["code"] == "unparseable"
                    and f["detail"].get("field") == "jobs"]
    assert len(invalid_jobs) == 1


def test_l7_markdown_lists_pin_distribution_and_behind(tmp_path):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller()}})
    text = render_md(report)
    assert "| pin | jobs | behind |" in text
    assert f"| {PIN} | 2 | 0 |" in text


def test_l9_the_pr2a_scope_constant_is_gone():
    assert not hasattr(drift_rules, "PR2A_CODES")
    assert not hasattr(drift_rules, "REASONS")


def test_template_hash_stays_the_fixture_template(tmp_path):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller()}})
    assert report["template_sha256"] == sha256((TEMPLATE / "quality-report.yml").read_bytes())
    assert report["mcq_repo"] == MCQ


# ---- #154: digest waivers, non-string `if`, and matches_template beyond the template's own text -------------


def test_c11_digest_waiver_never_reaches_if_differs(tmp_path):
    """Only gate_nonstandard can be waived by a digest; an ok gate with other text keeps its own finding."""
    from hashlib import sha256 as digest
    subset = TASK_IF.replace(',"CONTRIBUTOR"', "")
    hexsha = digest(normalize_if(subset).n1.encode("utf-8")).hexdigest()
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=subset))}},
                 repo_overrides=_digest_policy(hexsha))
    assert [f["waived"] for f in only(report, "if_differs")] == [False]
    assert report["summary"]["waived_digests"] == []


@pytest.mark.parametrize("value", ["['a']", "{x: 1}", "[]", "null"])
def test_c11_non_string_if_is_only_unparseable_not_gate_missing(tmp_path, value):
    task = task_job(if_text=None).replace("    uses:", f"    if: {value}\n    uses:", 1)
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task)}})
    assert only(report, "gate_missing") == []
    assert [f["detail"].get("field") for f in only(report, "unparseable")] == ["if"]


@pytest.mark.parametrize("if_text", [
    TASK_IF.replace(',"CONTRIBUTOR"', ""),
    TASK_IF + " || github.event_name == 'push'",
])
def test_c11_jobs_gate_matches_template_is_false_when_the_if_differs(tmp_path, if_text):
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=task_job(if_text=if_text))}})
    task = [j for j in report["repos"][0]["jobs"] if j["job"] == "task"][0]
    assert task["gate"]["matches_template"] is False


def test_c11_waived_digests_are_sorted_by_lowercase_repo_then_file_then_job(tmp_path):
    from hashlib import sha256 as digest
    odd = TASK_IF + " || github.event_name == 'push'"
    hexsha = digest(normalize_if(odd).n1.encode("utf-8")).hexdigest()
    two_jobs = task_job(if_text=odd, name="zeta") + task_job(if_text=odd, name="alpha")
    repos = {
        "Zeta/w": {"quality-report.yml": caller(task=two_jobs)},
        "acme/w": {"quality-report.yml": caller(task=task_job(if_text=odd))},
    }
    overrides = {name: {"if_digests": [{"sha256": hexsha, "reason": "reviewed"}]} for name in repos}
    report = run(tmp_path, repos, repo_overrides=overrides)
    hits = [(h["repo"], h["file"], h["job"]) for h in report["summary"]["waived_digests"]]
    assert hits == [
        ("acme/w", "quality-report.yml", "task"),
        ("Zeta/w", "quality-report.yml", "alpha"),
        ("Zeta/w", "quality-report.yml", "zeta"),
    ]


def test_c11_waived_digests_sort_on_the_cleaned_job_id_not_the_raw_one(tmp_path):
    """#154 ④: hits are produced in raw (file, job) order but the sort key is the cleaned job. `0 bad` is not a
    valid job id (cleaned to <invalid>), so the raw order ['0 bad', '1abc'] must still come out as ['1abc', <invalid>].
    Without the sort the report would list [<invalid>, 1abc].
    The file key has no counterexample from an invalid name (the snapshot rejects one outright, ToolError
    "file name is not allowed", drift.py _check_file_entry); it is pinned by the two-file test below instead.
    """
    from hashlib import sha256 as digest
    odd = TASK_IF + " || github.event_name == 'push'"
    hexsha = digest(normalize_if(odd).n1.encode("utf-8")).hexdigest()
    two_jobs = task_job(if_text=odd, name="0 bad") + task_job(if_text=odd, name="1abc")
    report = run(tmp_path, {REPO: {"quality-report.yml": caller(task=two_jobs)}},
                 repo_overrides=_digest_policy(hexsha))
    hits = [(h["file"], h["job"]) for h in report["summary"]["waived_digests"]]
    assert hits == [("quality-report.yml", "1abc"), ("quality-report.yml", "<invalid>")]


def test_c11_waived_digests_sort_by_file_before_job_across_two_legal_files(tmp_path):
    """#154 ④ (second pass): the file key is pinned by two legal file names in one repo. a-report.yml holds job `zed`,
    b-report.yml holds job `abe`; both if clauses match the digest. Hits are produced in (file, job) order, so the
    expected order is [a-report/zed, b-report/abe]. A sort on the job alone (or without the file key) would put abe first.
    """
    from hashlib import sha256 as digest
    odd = TASK_IF + " || github.event_name == 'push'"
    hexsha = digest(normalize_if(odd).n1.encode("utf-8")).hexdigest()
    repos = {REPO: {
        "a-report.yml": caller(task=task_job(if_text=odd, name="zed")),
        "b-report.yml": caller(task=task_job(if_text=odd, name="abe")),
    }}
    report = run(tmp_path, repos, repo_overrides=_digest_policy(hexsha))
    hits = [(h["file"], h["job"]) for h in report["summary"]["waived_digests"]]
    assert hits == [("a-report.yml", "zed"), ("b-report.yml", "abe")]
