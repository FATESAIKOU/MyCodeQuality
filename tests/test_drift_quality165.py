"""#165 PR-1: a quality.yml caller is judged by the quality shape, not as legacy (contracts C-1 to C-11 of
docs/design-notes/165-legacy-entry-drift.md). Inline synthetic callers, same helpers as test_drift_rules2b.
"""

import json
from pathlib import Path

import pytest

from drift_helpers import BEHIND, LATEST, MCQ, OLD, TEMPLATE
from drift_inline import policy, snapshot
from mcqreport.common import ToolError
from mcqreport.drift import OUTPUT_SCHEMA_VERSION, SNAPSHOT_SCHEMA_VERSION, build_drift, exit_code, extract_jobs
from mcqreport.drift_rules import KINDS, KNOWN_CODES, QUALITY_TEMPLATE
from mcqreport.wfparse import parse_workflow

REPO_ROOT = Path(__file__).resolve().parent.parent
REPO = "acme/w"
TOP_READ = "permissions:\n  contents: read\n"
WITH_OK = f'    with:\n      qmetrics-ref: "{LATEST}"\n'
QUALITY_USES = f"{MCQ}/.github/workflows/quality.yml"
CODE_USES = f"{MCQ}/.github/workflows/code-quality-report.yml"


def quality_text(*, top=TOP_READ, job="", with_lines=WITH_OK, uses=LATEST):
    """A quality.yml caller: `job` lines go under the job (permissions), `with_lines` under its with block."""
    return (
        "name: quality\non: issues\n" + top + "jobs:\n  quality:\n"
        f"    uses: {QUALITY_USES}@{uses}\n" + job + with_lines
    )


def run(tmp_path, repos, *, behind=None, defaults=None, fail_on="warn"):
    overrides = {"defaults": defaults} if defaults else {}
    snap = snapshot(tmp_path / "snap", repos, behind=behind)
    return build_drift(str(snap), policy(**overrides), policy_sha256="0" * 64, fail_on=fail_on)


def findings(report, repo=REPO):
    return [f for r in report["repos"] if r["repo"] == repo for f in r["findings"]]


def only(report, code, repo=REPO):
    return [f for f in findings(report, repo) if f["code"] == code]


def job_kinds(report, repo=REPO):
    return [(j["job"], j["kind"]) for r in report["repos"] if r["repo"] == repo for j in r["jobs"]]


# ---- C-1: kind follows with.qmetrics-ref -------------------------------------------------------------------


@pytest.mark.parametrize("with_block, kind", [
    ("", "legacy"),
    ("    with:\n      runs-on: ubuntu-latest\n", "legacy"),
    ("    with:\n      qmetrics-ref: null\n", "legacy"),
    (WITH_OK, "quality"),
    ("    with: [1, 2]\n", "quality"),
    ("    with:\n      qmetrics-ref: 7\n", "quality"),
])
def test_c1_kind_follows_qmetrics_ref(with_block, kind):
    text = f"name: quality\non: issues\njobs:\n  quality:\n    uses: {QUALITY_USES}@{LATEST}\n" + with_block
    jobs, _ = extract_jobs(parse_workflow(text), MCQ)
    assert [job["kind"] for job in jobs] == [kind]


# ---- C-2: legacy keeps its rules; no with-key or job-permission check runs for it ----------------------------


def test_c2_legacy_job_skips_with_key_and_permission_checks(tmp_path):
    text = quality_text(top="permissions: {}\n", job="    permissions:\n      contents: write\n",
                        with_lines="    with:\n      bogus: 1\n")
    report = run(tmp_path, {REPO: {"quality.yml": text}})
    assert job_kinds(report) == [("quality", "legacy")]
    assert [f["severity"] for f in only(report, "legacy_entry")] == ["error"]
    assert only(report, "unknown_with_key") == []
    assert only(report, "permissions_drift") == []
    assert [f["detail"]["reason"] for f in only(report, "pin_invalid")] == ["qmetrics_missing"]


# ---- C-3: a compliant quality caller is clean and exits 0 --------------------------------------------------


def test_c3_compliant_quality_caller_has_no_findings_and_exits_zero(tmp_path):
    # Beside the template caller, so the repo's expected code and task jobs are present (job_shape).
    template_caller = (TEMPLATE / "quality-report.yml").read_text(encoding="utf-8")
    report = run(tmp_path, {REPO: {"quality-report.yml": template_caller, "quality.yml": quality_text()}})
    assert ("quality", "quality") in job_kinds(report)
    assert findings(report) == []
    assert exit_code(report) == 0


# ---- C-4: with keys of quality: seven known keys pass, others are unknown_with_key ------------------------


def test_c4_seven_known_keys_pass_and_extra_keys_are_reported(tmp_path):
    seven = (
        f'    with:\n      qmetrics-ref: "{LATEST}"\n      python-version: "3.12"\n      src: src\n      tests: tests\n'
        "      fail-on: none\n      allow-label: quality:arch-ok\n      runs-on: ubuntu-latest\n"
    )
    report = run(tmp_path, {REPO: {"quality.yml": quality_text(with_lines=seven)}})
    assert only(report, "unknown_with_key") == []
    extra = seven + "      bogus-a: 1\n      bogus-b: 2\n"
    report = run(tmp_path, {REPO: {"quality.yml": quality_text(with_lines=extra)}})
    keys = sorted(f["detail"]["key"] for f in only(report, "unknown_with_key"))
    assert keys == ["bogus-a", "bogus-b"]
    assert all(f["severity"] == "error" for f in only(report, "unknown_with_key"))


# ---- C-5: runs-on against the policy allowlist (quality's template runner is the default) -------------------


@pytest.mark.parametrize("runs_on, defaults, expect_warn", [
    ("ubuntu-latest", None, False),
    ("macos-latest", None, True),
    ("macos-latest", {"runs_on": ["macos-latest"]}, False),
    ('["self-hosted","linux"]', None, True),
])
def test_c5_runs_on_differs_for_quality(tmp_path, runs_on, defaults, expect_warn):
    with_lines = f'    with:\n      qmetrics-ref: "{LATEST}"\n      runs-on: \'{runs_on}\'\n'
    report = run(tmp_path, {REPO: {"quality.yml": quality_text(with_lines=with_lines)}}, defaults=defaults)
    warned = only(report, "runs_on_differs")
    assert [f["severity"] for f in warned] == (["warn"] if expect_warn else [])


# ---- C-6: permissions of a quality job, by effective value ------------------------------------------------


PERMISSION_CASES = [
    ("top read, job unset", TOP_READ, "", []),
    ("no permissions anywhere", "", "", []),
    ("top read-all scalar", "permissions: read-all\n", "", ["excess", "toplevel"]),
    ("top write-all scalar", "permissions: write-all\n", "", ["excess", "toplevel"]),
    ("top empty mapping", "permissions: {}\n", "", ["missing"]),
    ("top read, job write", TOP_READ, "    permissions:\n      contents: write\n", ["excess"]),
    ("top read, job read plus issues", TOP_READ, "    permissions:\n      contents: read\n      issues: read\n", ["excess"]),
    ("job empty mapping", TOP_READ, "    permissions: {}\n", ["missing"]),
    ("job contents none overrides top read", TOP_READ, "    permissions:\n      contents: none\n", ["missing"]),
    ("job without contents", TOP_READ, "    permissions:\n      issues: read\n", ["excess", "missing"]),
    ("job contents read-all", TOP_READ, "    permissions:\n      contents: read-all\n", ["excess"]),
    ("job read is compliant over top write", "permissions: write-all\n", "    permissions:\n      contents: read\n", ["toplevel"]),
]


@pytest.mark.parametrize("name, top, job, expected", PERMISSION_CASES, ids=[c[0] for c in PERMISSION_CASES])
def test_c6_quality_permissions_judged_by_effective_value(tmp_path, name, top, job, expected):
    report = run(tmp_path, {REPO: {"quality.yml": quality_text(top=top, job=job)}})
    reasons = sorted(f["detail"]["reason"] for f in only(report, "permissions_drift"))
    assert reasons == expected


@pytest.mark.parametrize("top, expected", [
    ("permissions:\n  contents: read\n", []),
    ("permissions:\n  contents: read\n  issues: read\n", ["excess", "toplevel"]),
])
def test_c6_toplevel_warn_except_exact_contents_read_on_quality_only_files(tmp_path, top, expected):
    report = run(tmp_path, {REPO: {"quality.yml": quality_text(top=top)}})
    assert sorted(f["detail"]["reason"] for f in only(report, "permissions_drift")) == expected


def test_c6_toplevel_warn_stays_when_the_file_has_a_code_job(tmp_path):
    text = quality_text() + f'  code:\n    uses: {CODE_USES}@{LATEST}\n'
    report = run(tmp_path, {REPO: {"quality.yml": text}})
    assert [f["severity"] for f in only(report, "permissions_drift") if f["detail"]["reason"] == "toplevel"] == ["warn"]


def test_c6_toplevel_warn_stays_for_a_legacy_file(tmp_path):
    text = f"name: quality\non: issues\n{TOP_READ}jobs:\n  quality:\n    uses: {QUALITY_USES}@{LATEST}\n"
    report = run(tmp_path, {REPO: {"quality.yml": text}})
    assert [f["detail"]["reason"] for f in only(report, "permissions_drift")] == ["toplevel"]


def test_c6_toplevel_warn_stays_for_a_file_that_names_mcq_but_has_no_mcq_job(tmp_path):
    # classified as a caller (it names MCQ in a comment) but no job uses MCQ: `bool(jobs)` keeps the WARN
    text = f"# {MCQ}\nname: other\non: issues\n{TOP_READ}jobs:\n  build:\n    uses: other/repo/.github/workflows/x.yml@v1\n"
    report = run(tmp_path, {REPO: {"quality.yml": text}})
    assert job_kinds(report) == []
    assert [f["severity"] for f in only(report, "permissions_drift")] == ["warn"]


def test_c6_malformed_toplevel_permissions_report_current_composition(tmp_path):
    # `permissions: [a]` is not a mapping or scalar: the file and the job each report unparseable, and the
    # top-level finding stays. The duplicate is accepted current behavior (#165 review low-2), pinned here.
    text = (
        "name: quality\non: issues\npermissions: [a]\njobs:\n  quality:\n"
        f"    uses: {QUALITY_USES}@{LATEST}\n" + WITH_OK
    )
    report = run(tmp_path, {REPO: {"quality.yml": text}})
    assert sorted(f["code"] for f in findings(report) if f["code"] in ("unparseable", "permissions_drift")) == [
        "permissions_drift", "unparseable", "unparseable"]
    assert [f["detail"]["reason"] for f in only(report, "permissions_drift")] == ["toplevel"]


# ---- C-7: the existing pin rules apply to the quality kind -------------------------------------------------


def test_c7_uses_not_sha_is_pin_invalid(tmp_path):
    report = run(tmp_path, {REPO: {"quality.yml": quality_text(uses="v1")}})
    assert [(f["code"], f["severity"], f["detail"]["reason"]) for f in only(report, "pin_invalid")] == [
        ("pin_invalid", "error", "uses_not_sha")]


def test_c7_ref_mismatch_is_error(tmp_path):
    text = quality_text(uses=OLD, with_lines=f'    with:\n      qmetrics-ref: "{LATEST}"\n')
    report = run(tmp_path, {REPO: {"quality.yml": text}}, behind={**BEHIND, OLD: {"status": "ok", "behind_by": 1}})
    assert [(f["severity"], f["detail"]["reason"]) for f in only(report, "pin_invalid")] == [("error", "ref_mismatch")]


def test_c7_behind_beyond_max_is_pin_stale_warn(tmp_path):
    text = quality_text(uses=OLD, with_lines=f'    with:\n      qmetrics-ref: "{OLD}"\n')
    report = run(tmp_path, {REPO: {"quality.yml": text}}, behind={**BEHIND, OLD: {"status": "ok", "behind_by": 12}},
                 defaults={"max_behind": 5})
    assert [(f["severity"], f["detail"]["reason"]) for f in only(report, "pin_stale")] == [("warn", "behind")]


def test_c7_legacy_shape_reports_legacy_entry_and_qmetrics_missing(tmp_path):
    text = quality_text(with_lines="")
    report = run(tmp_path, {REPO: {"quality.yml": text}})
    assert [f["severity"] for f in only(report, "legacy_entry")] == ["error"]
    assert [(f["severity"], f["detail"]["reason"]) for f in only(report, "pin_invalid")] == [
        ("error", "qmetrics_missing")]


# ---- C-8: the policy is unchanged; it cannot name quality ---------------------------------------------------


@pytest.mark.parametrize("defaults", [{"expected_jobs": ["quality"]}, {"pin_groups": [["quality"]]}])
def test_c8_policy_rejects_quality_as_a_kind(defaults):
    with pytest.raises(ToolError) as info:
        policy(defaults=defaults)
    assert info.value.code == "bad_policy"


def test_c8_policy_legacy_key_still_downgrades_legacy_entry(tmp_path):
    report = run(tmp_path, {REPO: {"quality.yml": quality_text(with_lines="")}}, defaults={"legacy": "allow"})
    assert [f["severity"] for f in only(report, "legacy_entry")] == ["info"]


# ---- C-9: output schema 2, snapshot schema 1; no new finding codes -----------------------------------------


def test_c9_output_is_schema_2_and_snapshot_stays_1(tmp_path):
    snap = snapshot(tmp_path / "snap", {REPO: {"quality.yml": quality_text()}})
    report = build_drift(str(snap), policy(), policy_sha256="0" * 64)
    assert report["schema_version"] == OUTPUT_SCHEMA_VERSION == 2
    assert SNAPSHOT_SCHEMA_VERSION == 1
    assert json.loads((snap / "snapshot.json").read_text(encoding="utf-8"))["schema_version"] == 1


def test_c9_snapshot_of_output_version_is_rejected(tmp_path):
    snap = snapshot(tmp_path / "snap", {REPO: {"quality.yml": quality_text()}})
    path = snap / "snapshot.json"
    obj = json.loads(path.read_text(encoding="utf-8"))
    obj["schema_version"] = 2
    path.write_text(json.dumps(obj), encoding="utf-8")
    with pytest.raises(ToolError) as info:
        build_drift(str(snap), policy(), policy_sha256="0" * 64)
    assert info.value.code == "bad_snapshot"


def test_c9_no_new_codes_and_kind_domain_is_the_four_values(tmp_path):
    report = run(tmp_path, {REPO: {"quality.yml": quality_text()}})
    assert set(report["summary"]["by_code"]) == set(KNOWN_CODES) == {
        "read_failed", "file_skipped", "no_caller", "unparseable", "unknown_entry", "unknown_with_key",
        "legacy_entry", "job_shape", "pin_invalid", "pin_split", "pin_not_allowed", "pin_stale",
        "gate_missing", "gate_nonstandard", "issue_trigger_missing", "if_differs", "cron_differs",
        "cron_if_mismatch", "runs_on_differs", "permissions_drift",
    }
    assert KINDS == ("code", "task", "legacy", "quality")


# ---- C-10 (lock): the quality template matches the repo's own quality.yml -----------------------------------


def test_c10_quality_template_matches_the_repo_reusable():
    wf = parse_workflow((REPO_ROOT / ".github/workflows/quality.yml").read_text(encoding="utf-8"))
    assert frozenset(wf["on"]["workflow_call"]["inputs"]) == QUALITY_TEMPLATE["inputs"]
    assert wf["jobs"]["qmetrics"]["permissions"] == QUALITY_TEMPLATE["permissions"]


# ---- C-11: a local call of the reusable is not an MCQ job -------------------------------------------------


def test_c11_local_quality_call_is_not_an_mcq_job(tmp_path):
    text = (
        f"# calls the reusable in {MCQ}\nname: ci\non: push\njobs:\n  quality:\n"
        "    uses: ./.github/workflows/quality.yml\n    with:\n      qmetrics-ref: \"" + LATEST + "\"\n"
    )
    jobs, _ = extract_jobs(parse_workflow(text), MCQ)
    assert jobs == []
    report = run(tmp_path, {"acme/self": {"ci.yml": text}})
    assert job_kinds(report, "acme/self") == []
    drift_codes = {"legacy_entry", "unknown_entry", "pin_invalid", "pin_stale", "unknown_with_key"}
    assert [f["code"] for f in findings(report, "acme/self") if f["code"] in drift_codes] == []
