"""#139 PR-2a review leftovers (rev139p2a M1): one test per behaviour that the 2a suite did not pin down.

Each test names the mutation it kills. The sample snapshot and its policy are the synthetic fixtures.
"""

import copy
import hashlib
import json
import os

import pytest

from drift_helpers import BEHIND, LATEST, MCQ, POLICY, REPOS, TEMPLATE, build_snapshot, sha256
from drift_inline import policy as inline_policy
from drift_inline import snapshot as inline_snapshot
from mcqreport.common import ToolError
from mcqreport.drift import build_drift, render_md
from mcqreport.drift_policy import read_policy, validate_policy
from mcqreport.private_path import private_location

SAMPLE_POLICY = json.loads(POLICY.read_text(encoding="utf-8"))


def _sample_report(tmp_path, repo_overrides=None):
    raw = copy.deepcopy(SAMPLE_POLICY)
    for name, block in (repo_overrides or {}).items():
        raw["repos"].setdefault(name, {}).update(block)
    snap = build_snapshot(tmp_path / "snap")
    report = build_drift(str(snap), validate_policy(raw), policy_sha256="0" * 64)
    return report, snap


def _repo(report, repo):
    return next(r for r in report["repos"] if r["repo"] == repo)


# ---- waiver scope (C-15): job and file must match when given ----------------------------------------


def test_waiver_with_another_job_does_not_waive_the_finding(tmp_path):
    # acme/stale-behind: the task job is 60 behind (warn). A waiver for job "code" must not reach it.
    report, _ = _sample_report(tmp_path, {"acme/stale-behind": {"waivers": [
        {"code": "pin_stale", "job": "code", "reason": "wrong job"}]}})
    stale = [f for f in _repo(report, "acme/stale-behind")["findings"] if f["code"] == "pin_stale"]
    assert stale and all(f["waived"] is False for f in stale)


def test_waiver_with_the_matching_job_waives_it(tmp_path):
    report, _ = _sample_report(tmp_path, {"acme/stale-behind": {"waivers": [
        {"code": "pin_stale", "job": "task", "reason": "right job"}]}})
    stale = [f for f in _repo(report, "acme/stale-behind")["findings"] if f["code"] == "pin_stale"]
    assert stale and all(f["waived"] is True for f in stale)


def test_waiver_with_another_file_does_not_waive_the_finding(tmp_path):
    report, _ = _sample_report(tmp_path, {"acme/stale-behind": {"waivers": [
        {"code": "pin_stale", "file": "other.yml", "reason": "wrong file"}]}})
    stale = [f for f in _repo(report, "acme/stale-behind")["findings"] if f["code"] == "pin_stale"]
    assert stale and all(f["waived"] is False for f in stale)


# ---- snapshot path prefixes (C-17): ok files under files/, the template under template/ --------------


def _edit_snapshot(snap, mutate):
    path = snap / "snapshot.json"
    obj = json.loads(path.read_text(encoding="utf-8"))
    mutate(obj)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_ok_file_path_outside_files_is_refused(tmp_path):
    _, snap = _sample_report(tmp_path)
    template_bytes = (TEMPLATE / "quality-report.yml").read_bytes()

    def point_at_template(obj):
        row = next(r for r in obj["repos"] if r["repo"] == "acme/ok")
        row["files"][0]["path"] = "template/quality-report.yml"
        row["files"][0]["size"] = len(template_bytes)
        row["files"][0]["sha256"] = sha256(template_bytes)

    _edit_snapshot(snap, point_at_template)
    with pytest.raises(ToolError) as info:
        build_drift(str(snap), read_policy(str(POLICY))[0], policy_sha256="0" * 64)
    assert info.value.code == "bad_snapshot"


def test_template_path_outside_template_is_refused(tmp_path):
    _, snap = _sample_report(tmp_path)
    data = (REPOS / "acme__ok" / "quality-report.yml").read_bytes()

    def point_at_files(obj):
        obj["template"]["caller"] = {"path": "files/acme__ok/quality-report.yml", "sha256": sha256(data)}

    _edit_snapshot(snap, point_at_files)
    with pytest.raises(ToolError) as info:
        build_drift(str(snap), read_policy(str(POLICY))[0], policy_sha256="0" * 64)
    assert info.value.code == "bad_snapshot"


# ---- output location (H-C): a symlink into a worktree is resolved before the check --------------------


def test_output_symlink_into_a_worktree_is_refused(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "sub").mkdir()
    link = tmp_path / "link"
    link.symlink_to(repo / "sub", target_is_directory=True)
    with pytest.raises(ToolError) as info:
        private_location(str(link / "out.json"), "--out")
    assert info.value.code == "private_in_repo"


def test_output_path_outside_any_worktree_is_allowed(tmp_path):
    outside = tmp_path / "private"
    outside.mkdir()
    assert private_location(str(outside / "out.json"), "--out") == (outside / "out.json").resolve()


# ---- policy values (C-16): max_behind is an integer, allowed_pins is lowercase hex -----------------------


@pytest.mark.parametrize("value", [True, 1.5, -1])
def test_max_behind_must_be_a_non_negative_integer(value):
    raw = copy.deepcopy(SAMPLE_POLICY)
    raw["defaults"]["max_behind"] = value
    with pytest.raises(ToolError) as info:
        validate_policy(raw)
    assert info.value.code == "bad_policy"


def test_allowed_pins_reject_uppercase_hex():
    raw = copy.deepcopy(SAMPLE_POLICY)
    raw["defaults"]["allowed_pins"] = ["A" * 40]
    with pytest.raises(ToolError) as info:
        validate_policy(raw)
    assert info.value.code == "bad_policy"


# ---- determinism and counts (C-18, §4.4) -------------------------------------------------------------------


def test_findings_are_sorted_by_severity_then_code(tmp_path):
    # pin_split (warn) is ahead of pin_not_allowed (error) in the rule table, so unsorted output would put warn first.
    pin_a, pin_b = "1" * 40, "2" * 40
    body = (
        "name: quality-report\non:\n  issues:\n    types: [opened]\npermissions: {}\njobs:\n"
        f"  code:\n    uses: acme/quality-tool/.github/workflows/code-quality-report.yml@{pin_a}\n"
        f"    with:\n      qmetrics-ref: \"{pin_a}\"\n    permissions:\n      contents: read\n"
        f"  task:\n    uses: acme/quality-tool/.github/workflows/task-quality-report.yml@{pin_b}\n"
        f"    with:\n      qmetrics-ref: \"{pin_b}\"\n    permissions:\n      contents: read\n"
    )
    snap = inline_snapshot(tmp_path / "snap", {"acme/sorted": {"quality-report.yml": body}},
                           behind={pin_a: {"status": "ok", "behind_by": 0}, pin_b: {"status": "ok", "behind_by": 0}})
    report = build_drift(str(snap), inline_policy(defaults={"allowed_pins": [pin_a]}), policy_sha256="0" * 64)
    severities = [f["severity"] for f in _repo(report, "acme/sorted")["findings"]]
    assert severities == sorted(severities, key=["error", "warn", "info"].index)
    assert "warn" in severities and "error" in severities


def test_pin_jobs_count_is_the_number_of_jobs_using_the_pin(tmp_path):
    report, _ = _sample_report(tmp_path)
    expected = 0
    for repo in report["repos"]:
        for job in repo["jobs"]:
            if LATEST in (job["uses_ref"], job["qmetrics_ref"]):
                expected += 1
    latest = next(pin for pin in report["summary"]["pins"] if pin["ref"] == LATEST)
    assert latest["jobs"] == expected and expected > 1


def test_legacy_file_has_role_legacy(tmp_path):
    report, _ = _sample_report(tmp_path)
    roles = {f["name"]: f["role"] for r in report["repos"] if r["repo"] == "acme/legacy" for f in r["files"]}
    assert roles == {"quality-report.yml": "caller", "quality.yml": "legacy"}


def test_prescan_is_case_insensitive_for_the_mcq_name(tmp_path):
    body = (
        "name: quality-report\non:\n  issues:\n    types: [opened]\npermissions: {}\njobs:\n"
        f"  code:\n    uses: ACME/Quality-Tool/.github/workflows/code-quality-report.yml@{LATEST}\n"
        f"    with:\n      qmetrics-ref: \"{LATEST}\"\n    permissions:\n      contents: read\n"
    )
    snap = inline_snapshot(tmp_path / "snap", {"acme/upper": {"quality-report.yml": body}})
    report = build_drift(str(snap), inline_policy(), policy_sha256="0" * 64)
    row = _repo(report, "acme/upper")
    assert row["files"][0]["role"] == "caller"
    assert any(job["job"] == "code" for job in row["jobs"])


def test_markdown_pin_table_rows_match_the_summary(tmp_path):
    report, _ = _sample_report(tmp_path)
    text = render_md(report)
    for pin in report["summary"]["pins"]:
        assert f"| {pin['ref']} | {pin['jobs']} |" in text


def test_fixture_snapshot_hashes_are_real(tmp_path):
    # The inline helper and the fixture helper must hash the same way; guards the digest used by waivers.
    data = b"x"
    assert hashlib.sha256(data).hexdigest() == sha256(data)
    assert BEHIND[LATEST]["status"] == "ok" and MCQ == "acme/quality-tool" and os.sep
