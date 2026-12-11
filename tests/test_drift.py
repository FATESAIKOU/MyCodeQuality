"""#139 PR-2a: drift engine, policy, snapshot reader and `mcq-report drift` (design section 10.1 contracts).

The fixtures are synthetic (acme/* names, 1111…-style shas). Every snapshot is built at test time by
drift_helpers.build_snapshot, so sha256 and size values are real.
"""

import copy
import json
import random
from pathlib import Path

import pytest

from drift_helpers import BEHIND, LATEST, MCQ, OLD, OLDER, POLICY, build_snapshot, sha256
from mcqreport import drift, drift_policy
from mcqreport.cli import main
from mcqreport.common import ToolError
from mcqreport.drift import build_drift, exit_code, extract_jobs, load_snapshot, render_md
from mcqreport.drift_policy import policy_from_bytes, read_policy, resolve, validate_policy
from mcqreport.drift_rules import (
    DEFAULT_RULES, INVALID, KNOWN_CODES, check_detail, check_permissions, check_ref,
    check_runner, make_finding,
)
from mcqreport.wfparse import parse_workflow

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_POLICY = json.loads(POLICY.read_text(encoding="utf-8"))


def _policy(**overrides) -> dict:
    """A fresh validated policy; overrides are merged into the sample policy's JSON."""
    raw = copy.deepcopy(SAMPLE_POLICY)
    for key, value in overrides.items():
        raw[key] = value
    return validate_policy(raw)


@pytest.fixture
def sample(tmp_path):
    """The full synthetic snapshot and its validated policy."""
    snap = build_snapshot(tmp_path / "snap")
    return snap, read_policy(str(POLICY))


def _report(snap, policy_pair, **kwargs):
    policy, sha = policy_pair
    return build_drift(str(snap), policy, policy_sha256=sha, **kwargs)


def _findings(report, repo):
    return [f for r in report["repos"] if r["repo"] == repo for f in r["findings"]]


def _codes(report, repo):
    return sorted((f["code"], f["severity"], f["detail"].get("reason")) for f in _findings(report, repo))


# ---- C-4: files that cannot be about MCQ are ignored (and never parsed) --------------------------------


def test_c4_non_mcq_file_is_ignored_without_parsing(sample, monkeypatch):
    snap, policy_pair = sample
    seen = []
    real = drift.parse_workflow

    def spy(data):
        seen.append(bytes(data))
        return real(data)

    monkeypatch.setattr(drift, "parse_workflow", spy)
    report = _report(snap, policy_pair)
    ci = next(f for r in report["repos"] if r["repo"] == "acme/no-caller" for f in r["files"] if f["name"] == "ci.yml")
    assert ci["role"] == "ignored"
    unrelated = next(f for r in report["repos"] if r["repo"] == "acme/unrelated" for f in r["files"] if f["name"] == "other.yml")
    assert unrelated["role"] == "ignored"
    assert _findings(report, "acme/unrelated") == []
    # The broken YAML without the MCQ name is never handed to the parser.
    assert not [data for data in seen if b"[broken" in data]


@pytest.mark.parametrize("body", [b"", b"\n\n", b"# only a comment about acme/quality-tool\n", b"\xef\xbb\xbf# acme/quality-tool\n"])
def test_c4_empty_or_comment_only_files_are_ignored(tmp_path, body):
    snap = build_snapshot(tmp_path / "snap", only=["acme/empty-file"], special=False)
    _patch_file(snap, "acme/empty-file", "notes.yml", body)
    report = _report(snap, _policy_pair())
    roles = {f["name"]: f["role"] for f in report["repos"][0]["files"]}
    assert roles["notes.yml"] == "ignored"
    assert [f for f in _findings(report, "acme/empty-file")] == []


READ_FAILED_ROW = {"repo": "acme/read-failed", "status": "read_failed", "error": "rate_limited", "files": []}


def _policy_pair():
    """A minimal policy (no per-repo overrides), for snapshots that list only some of the fixture repos."""
    return policy_from_bytes(json.dumps({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ}).encode())


def _patch_file(snap: Path, repo: str, name: str, body: bytes) -> None:
    """Replace one file in a built snapshot, updating snapshot.json so the sha256 and size still match."""
    slug = repo.replace("/", "__")
    target = snap / "files" / slug / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(body)
    manifest = json.loads((snap / "snapshot.json").read_text(encoding="utf-8"))
    for row in manifest["repos"]:
        if row["repo"] != repo:
            continue
        entry = next((f for f in row["files"] if f["name"] == name), None)
        if entry is None:
            entry = {"name": name, "path": f"files/{slug}/{name}", "status": "ok"}
            row["files"].append(entry)
        entry.update({"size": len(body), "sha256": sha256(body), "status": "ok", "path": f"files/{slug}/{name}"})
        row["files"].sort(key=lambda f: f["name"])
    (snap / "snapshot.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# ---- C-5: unparseable and oversized files --------------------------------------------------------------


def test_c5_unparseable_file_gives_one_finding_and_other_files_still_run(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    assert _codes(report, "acme/anchor") == [
        ("job_shape", "error", None),
        ("unparseable", "error", None),
    ]
    anchor = next(f for f in _findings(report, "acme/anchor") if f["code"] == "unparseable")
    assert anchor["detail"]["parse_code"] == "unsupported_syntax"
    assert anchor["detail"]["line"] >= 1


def test_c5_oversized_file_is_skipped_not_unparseable(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    huge = _findings(report, "acme/huge")
    assert [f["code"] for f in huge if f["code"] == "file_skipped"] == ["file_skipped"]
    assert not [f for f in huge if f["code"] == "unparseable"]
    assert report["summary"]["skipped_files"] >= 1


# ---- C-6: only MCQ entries are read; kinds map to code/task/legacy --------------------------------------


def test_c6_extract_keeps_only_mcq_jobs_and_maps_kinds():
    doc = parse_workflow(
        "on: push\n"
        "jobs:\n"
        "  code:\n    uses: acme/quality-tool/.github/workflows/code-quality-report.yml@" + LATEST + "\n"
        "    with:\n      qmetrics-ref: \"" + LATEST + "\"\n"
        "  task:\n    uses: acme/quality-tool/.github/workflows/task-quality-report.yml@" + LATEST + "\n"
        "  legacy:\n    uses: ACME/Quality-Tool/.github/workflows/quality.yml@" + LATEST + "\n"
        "  other:\n    uses: someone/else/.github/workflows/quality.yml@" + LATEST + "\n"
        "  plain:\n    runs-on: ubuntu-latest\n"
    )
    jobs, errors = extract_jobs(doc, MCQ)
    assert [(j["job"], j["kind"]) for j in jobs] == [("code", "code"), ("legacy", "legacy"), ("task", "task")]
    assert errors == []


def test_c6_unknown_entry_name_is_reported_with_its_file_name_only(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/unknown-entry"], special=False)
    report = _report(snap, _policy_pair())
    unknown = [f for f in _findings(report, "acme/unknown-entry") if f["code"] == "unknown_entry"]
    assert unknown and unknown[0]["severity"] == "warn"
    assert unknown[0]["detail"] == {"entry": "other-report.yml"}
    assert LATEST not in json.dumps(unknown[0])


# ---- C-7: pin_invalid ----------------------------------------------------------------------------------


@pytest.mark.parametrize("repo,reason,severity", [
    ("acme/short-sha", "uses_not_sha", "error"),
    ("acme/floating", "uses_not_sha", "error"),
    ("acme/ref-mismatch", "ref_mismatch", "error"),
    ("acme/qmetrics-missing", "qmetrics_missing", "error"),
    ("acme/qmetrics-tag", "qmetrics_not_sha", "warn"),
])
def test_c7_pin_invalid_reasons(sample, repo, reason, severity):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    hits = [f for f in _findings(report, repo) if f["code"] == "pin_invalid" and f["detail"]["reason"] == reason]
    assert hits, reason
    assert all(f["severity"] == severity for f in hits)


def test_c7_valid_pins_have_no_pin_invalid(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    assert not [f for f in _findings(report, "acme/ok") if f["code"] == "pin_invalid"]


def test_c7_ref_mismatch_not_reported_when_one_side_is_not_a_sha(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    short = [f for f in _findings(report, "acme/short-sha") if f["code"] == "pin_invalid"]
    assert "ref_mismatch" not in {f["detail"]["reason"] for f in short}


# ---- C-8: pin_split, pin_groups, allowed_pins ----------------------------------------------------------


def test_c8_pin_split_under_default_groups(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    split = [f for f in _findings(report, "acme/pin-split") if f["code"] == "pin_split"]
    assert len(split) == 1 and split[0]["severity"] == "warn"
    assert split[0]["detail"]["refs"] == {"code": LATEST, "task": OLD}


def test_c8_empty_pin_groups_allows_split(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/pin-split"], special=False)
    policy = validate_policy({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ,
                              "defaults": {"pin_groups": []}})
    report = build_drift(str(snap), policy, policy_sha256="0" * 64)
    assert not [f for f in _findings(report, "acme/pin-split") if f["code"] == "pin_split"]


def test_c8_allowed_pins_reject_other_refs(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    hits = [f for f in _findings(report, "acme/allowed-pins") if f["code"] == "pin_not_allowed"]
    assert len(hits) == 2 and all(f["severity"] == "error" for f in hits)
    assert {f["detail"]["ref"] for f in hits} == {LATEST}


# ---- C-9: pin_stale ------------------------------------------------------------------------------------


def _stale(report, repo):
    return [f for f in _findings(report, repo) if f["code"] == "pin_stale"]


def test_c9_behind_over_max_is_warn(sample):
    snap, policy_pair = sample
    stale = _stale(_report(snap, policy_pair), "acme/stale-behind")
    assert [(f["severity"], f["detail"]["reason"], f["detail"]["behind_by"]) for f in stale] == [("warn", "behind", 60)]


def test_c9_behind_within_max_has_no_finding(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    report = _report(snap, _policy_pair())
    assert _stale(report, "acme/ok") == []
    assert report["summary"]["pins"][0]["behind"] == 0


def test_c9_not_ancestor_and_unknown_pin_are_errors(sample):
    snap, policy_pair = sample
    stale = _stale(_report(snap, policy_pair), "acme/stale-fork")
    assert {(f["severity"], f["detail"]["reason"]) for f in stale} == {("error", "not_ancestor")}


def test_c9_ahead_of_latest_is_warn_with_zero(sample):
    snap, policy_pair = sample
    stale = _stale(_report(snap, policy_pair), "acme/stale-ahead")
    assert [(f["severity"], f["detail"]["reason"], f["detail"]["behind_by"]) for f in stale] == [("warn", "ahead_of_latest", 0)]


def test_c9_missing_pin_in_snapshot_is_info_unknown(sample):
    snap, policy_pair = sample
    stale = _stale(_report(snap, policy_pair), "acme/stale-unknown")
    assert [(f["severity"], f["detail"]["reason"]) for f in stale] == [("info", "unknown")]


def test_c9_unavailable_is_info_unknown(tmp_path):
    behind = dict(BEHIND)
    behind[OLD] = {"status": "unavailable", "behind_by": None}
    snap = build_snapshot(tmp_path / "snap", only=["acme/pin-split"], special=False, behind=behind)
    report = _report(snap, _policy_pair())
    stale = _stale(report, "acme/pin-split")
    assert [(f["severity"], f["detail"]["reason"]) for f in stale] == [("info", "unknown")]


def test_c9_max_behind_must_be_an_integer(tmp_path):
    raw = copy.deepcopy(SAMPLE_POLICY)
    raw["defaults"]["max_behind"] = {"code": 1}
    with pytest.raises(ToolError) as err:
        validate_policy(raw)
    assert err.value.code == "bad_policy"


# ---- C-12: job_shape, no_caller, excluded --------------------------------------------------------------


def test_c12_missing_and_unexpected_kinds(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    assert ("job_shape", "error", None) in _codes(report, "acme/task-only")
    extra = [f for f in _findings(report, "acme/job-extra") if f["code"] == "job_shape"]
    assert [(f["severity"], f["detail"]) for f in extra] == [("warn", {"unexpected": ["code"]})]


def test_c12_no_caller_when_no_file_mentions_mcq(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    assert ("no_caller", "error", None) in _codes(report, "acme/no-caller")


def test_c12_excluded_repo_has_no_no_caller_or_job_shape(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    repo = next(r for r in report["repos"] if r["repo"] == "acme/excluded")
    assert repo["status"] == "excluded"
    assert repo["findings"] == []
    assert report["summary"]["excluded"] == 1


# ---- C-13: legacy_entry --------------------------------------------------------------------------------


def test_c13_legacy_entry_is_error_and_its_pin_is_listed(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    legacy = [f for f in _findings(report, "acme/legacy") if f["code"] == "legacy_entry"]
    assert [f["severity"] for f in legacy] == ["error"]
    assert LATEST in [p["ref"] for p in report["summary"]["pins"]]


def test_c13_legacy_allow_downgrades_to_info(sample):
    snap, _ = sample
    raw = copy.deepcopy(SAMPLE_POLICY)
    raw["repos"]["acme/legacy"] = {"legacy": "allow"}
    policy = validate_policy(raw)
    report = _report(snap, (policy, "0" * 64))
    legacy = [f for f in _findings(report, "acme/legacy") if f["code"] == "legacy_entry"]
    assert [f["severity"] for f in legacy] == ["info"]


# ---- C-15: waivers -------------------------------------------------------------------------------------


def test_c15_waived_finding_is_listed_but_not_counted(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    split = [f for f in _findings(report, "acme/waived") if f["code"] == "pin_split"]
    assert split and split[0]["waived"] is True
    assert split[0]["waiver_reason"] == "staggered pins during rollout"
    assert report["summary"]["waived"] >= 1
    assert report["summary"]["with_drift"] == sum(
        1 for r in report["repos"] if any(not f["waived"] and f["code"] not in ("read_failed", "file_skipped")
                                          and f["severity"] in ("error", "warn") for f in r["findings"]))


def test_c15_waiver_needs_a_reason_and_known_code():
    raw = copy.deepcopy(SAMPLE_POLICY)
    raw["repos"]["acme/waived"] = {"waivers": [{"code": "pin_split", "reason": " "}]}
    with pytest.raises(ToolError) as err:
        validate_policy(raw)
    assert err.value.code == "bad_policy"
    raw["repos"]["acme/waived"] = {"waivers": [{"code": "not_a_code", "reason": "x"}]}
    with pytest.raises(ToolError) as err:
        validate_policy(raw)
    assert err.value.code == "bad_policy"


# ---- C-16: policy validation --------------------------------------------------------------------------


@pytest.mark.parametrize("mutate", [
    lambda p: p.update({"extra": 1}),
    lambda p: p.update({"schema_version": True}),
    lambda p: p.update({"schema_version": 1.0}),
    lambda p: p.update({"kind": "other"}),
    lambda p: p.update({"mcq_repo": "not-a-repo"}),
    lambda p: p["defaults"].update({"max_behind": -1}),
    lambda p: p["defaults"].update({"legacy": "maybe"}),
    lambda p: p["defaults"].update({"gate": {"mode": "sometimes"}}),
    lambda p: p["defaults"].update({"gate": {"mode": "required", "x": 1}}),
    lambda p: p["defaults"].update({"allowed_pins": ["ABC"]}),
    lambda p: p["defaults"].update({"allowed_pins": ["1" * 40, "1" * 40]}),
    lambda p: p["defaults"].update({"runs_on": ["${{ x }}"]}),
    lambda p: p["defaults"].update({"expected_jobs": ["legacy"]}),
    lambda p: p["defaults"].update({"pin_groups": [[]]}),
    lambda p: p["defaults"].update({"if_digests": [{"sha256": "a" * 64, "reason": "x"}]}),
    lambda p: p["defaults"].update({"gate_roles_allowed": ["NONE"]}),
    lambda p: p["defaults"].update({"gate_roles_allowed": []}),
    lambda p: p["defaults"].update({"gate_roles_allowed": ["owner"]}),
    lambda p: p["defaults"].update({"gate_roles_allowed": "OWNER"}),
    lambda p: p["defaults"].update({"gate_roles_allowed": ["FIRST_TIME_CONTRIBUTOR"]}),
    lambda p: p["repos"].setdefault("acme/ok", {}).update({"unknown_key": 1}),
    lambda p: p["repos"].update({"acme/ok": {}, "ACME/OK": {}}),
    lambda p: p["repos"].setdefault("acme/ok", {}).update({"if_digests": [{"sha256": "A" * 64, "reason": "x"}]}),
    lambda p: p["repos"].setdefault("acme/ok", {}).update({"if_digests": [{"sha256": "a" * 64}]}),
    lambda p: p["repos"].setdefault("acme/ok", {}).update({"if_digests": [{"sha256": "a" * 64, "reason": ""}]}),
])
def test_c16_bad_policy_is_rejected(mutate):
    raw = copy.deepcopy(SAMPLE_POLICY)
    mutate(raw)
    with pytest.raises(ToolError) as err:
        validate_policy(raw)
    assert err.value.code == "bad_policy"


def test_c16_gate_roles_allowed_accepts_subsets_and_null():
    for value in (None, ["OWNER"], ["OWNER", "MEMBER", "COLLABORATOR"]):
        raw = copy.deepcopy(SAMPLE_POLICY)
        raw["defaults"]["gate_roles_allowed"] = value
        validate_policy(raw)


def test_c16_policy_json_must_be_strict(tmp_path):
    duplicate = tmp_path / "dup.json"
    duplicate.write_text('{"kind":"mcq-caller-policy","kind":"x"}', encoding="utf-8")
    with pytest.raises(ToolError) as err:
        read_policy(str(duplicate))
    assert err.value.code == "bad_policy"
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(ToolError) as err:
        read_policy(str(broken))
    assert err.value.code == "bad_json"


def test_c16_policy_file_size_limit(tmp_path):
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (drift_policy.MAX_POLICY_BYTES + 1))
    with pytest.raises(ToolError) as err:
        read_policy(str(big))
    assert err.value.code == "bad_policy"


def test_c16_repo_override_replaces_whole_key():
    policy = _policy(repos={"acme/ok": {"expected_jobs": ["task"]}})
    assert resolve(policy, "acme/ok")["expected_jobs"] == ["task"]
    assert resolve(policy, "acme/ok")["pin_groups"] == [["code", "task"]]
    assert resolve(policy, "acme/other")["expected_jobs"] == ["code", "task"]


# ---- C-17: snapshot validation ------------------------------------------------------------------------


def _mutate_manifest(snap: Path, mutate) -> None:
    manifest = json.loads((snap / "snapshot.json").read_text(encoding="utf-8"))
    mutate(manifest)
    (snap / "snapshot.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


@pytest.mark.parametrize("mutate", [
    lambda m: m.update({"kind": "other"}),
    lambda m: m.update({"schema_version": True}),
    lambda m: m.update({"mcq_repo": "acme/other"}),
    lambda m: m.update({"latest": {"ref": "XYZ", "name": None}}),
    lambda m: m.update({"latest": {"ref": LATEST, "name": "has space"}}),
    lambda m: m.update({"behind": {"short": {"status": "ok", "behind_by": 1}}}),
    lambda m: m.update({"behind": {LATEST: {"status": "bogus", "behind_by": 1}}}),
    lambda m: m.update({"behind": {LATEST: {"status": "ok", "behind_by": -4}}}),
    lambda m: m.pop("template"),
    lambda m: m["template"]["caller"].update({"path": "../escape.yml"}),
    lambda m: m["template"]["caller"].update({"sha256": "0" * 64}),
    lambda m: m["repos"].reverse(),
    lambda m: m["repos"].append(copy.deepcopy(m["repos"][0])),
    lambda m: m["repos"][0].update({"status": "read_failed"}),
    lambda m: m["repos"][0].update({"repo": "not a repo"}),
    lambda m: m["repos"][0]["files"][0].update({"path": "/etc/passwd"}),
    lambda m: m["repos"][0]["files"][0].update({"path": "files/../../x.yml"}),
    lambda m: m["repos"][0]["files"][0].update({"path": "other/x.yml"}),
    lambda m: m["repos"][0]["files"][0].update({"size": 1}),
    lambda m: m["repos"][0]["files"][0].update({"sha256": "f" * 64}),
    lambda m: m["repos"][0]["files"][0].update({"name": "../x.yml"}),
    lambda m: m["repos"][0]["files"][0].update({"status": "maybe"}),
])
def test_c17_bad_snapshot_is_rejected(tmp_path, mutate):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok", "acme/pin-split"], special=False)
    _mutate_manifest(snap, mutate)
    with pytest.raises(ToolError) as err:
        load_snapshot(str(snap), MCQ)
    assert err.value.code in ("bad_snapshot", "unsafe_path")


def test_c17_missing_snapshot_json(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ToolError) as err:
        load_snapshot(str(empty), MCQ)
    assert err.value.code == "bad_snapshot"


def test_c17_symlinked_file_is_unsafe(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    target = tmp_path / "outside.yml"
    target.write_bytes((snap / "files" / "acme__ok" / "quality-report.yml").read_bytes())
    listed = snap / "files" / "acme__ok" / "quality-report.yml"
    listed.unlink()
    listed.symlink_to(target)
    with pytest.raises(ToolError) as err:
        load_snapshot(str(snap), MCQ)
    assert err.value.code == "unsafe_path"


def test_c17_read_failed_repo_reports_read_failed_and_exit_3(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False, extra=[READ_FAILED_ROW])
    report = _report(snap, _policy_pair())
    failed = [f for f in _findings(report, "acme/read-failed") if f["code"] == "read_failed"]
    assert [(f["severity"], f["detail"]) for f in failed] == [("error", {"reason": "rate_limited"})]
    assert report["summary"]["incomplete"] is True
    assert exit_code(report) == 3


@pytest.mark.parametrize("reason", ["list_failed", "not_found_or_no_access", "fetch_failed", "too_many_files",
                                    "rate_limited", "quota_unknown", "blob_mismatch", "bad_listing"])
def test_c34_every_read_failed_reason_is_accepted_and_emitted(tmp_path, reason):
    row = {"repo": "acme/read-failed", "status": "read_failed", "error": reason, "files": []}
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False, extra=[row])
    report = _report(snap, _policy_pair())
    emitted = [f["detail"]["reason"] for f in _findings(report, "acme/read-failed") if f["code"] == "read_failed"]
    assert emitted == [reason]


def test_c17_file_read_failed_marks_the_repo_incomplete(tmp_path):
    row = {"repo": "acme/half", "status": "ok", "error": None,
           "files": [{"name": "quality-report.yml", "status": "read_failed", "size": None}]}
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False, extra=[row])
    report = _report(snap, _policy_pair())
    half = next(r for r in report["repos"] if r["repo"] == "acme/half")
    assert half["status"] == "read_failed"
    assert [(f["code"], f["detail"]) for f in half["findings"]] == [("read_failed", {"reason": "fetch_failed"})]


# ---- C-18: determinism ---------------------------------------------------------------------------------


def test_c18_same_input_same_bytes(tmp_path, sample):
    snap, policy_pair = sample
    first = json.dumps(_report(snap, policy_pair), sort_keys=True, indent=2)
    second = json.dumps(_report(snap, policy_pair), sort_keys=True, indent=2)
    assert first == second
    assert render_md(_report(snap, policy_pair)) == render_md(_report(snap, policy_pair))


def test_c18_by_code_lists_every_known_code_with_zero_fill(sample):
    snap, policy_pair = sample
    by_code = _report(snap, policy_pair)["summary"]["by_code"]
    assert set(by_code) == set(KNOWN_CODES)
    assert by_code["gate_missing"] == 0


def test_c18_no_timestamps_and_no_workflow_text_in_output(sample):
    snap, policy_pair = sample
    text = json.dumps(_report(snap, policy_pair), sort_keys=True) + render_md(_report(snap, policy_pair))
    assert "uses:" not in text and "qmetrics-ref:" not in text
    assert "T00:" not in text and "generated" not in text.lower()


# ---- C-19: exit codes ----------------------------------------------------------------------------------


def test_c19_drift_exits_4_and_outputs_are_written(sample, tmp_path):
    snap, _ = sample
    out, md = tmp_path / "out" / "drift.json", tmp_path / "out" / "drift.md"
    out.parent.mkdir()
    code = main(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(out), "--md", str(md)])
    assert code == 4
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["summary"]["incomplete"] is True and report["summary"]["with_drift"] > 0
    assert md.read_text(encoding="utf-8").startswith("# mcq-caller-drift")


def test_c19_clean_snapshot_exits_0(tmp_path):
    names = ["acme/ok", "acme/odd-indent", "acme/symbols", "acme/unrelated", "acme/empty-file"]
    snap = build_snapshot(tmp_path / "snap", only=names, special=False)
    policy = tmp_path / "p.json"
    policy.write_text(json.dumps({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ}), encoding="utf-8")
    out = tmp_path / "drift.json"
    assert main(["drift", "--snapshot", str(snap), "--policy", str(policy), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["summary"]["with_drift"] == 0


def test_c19_incomplete_only_exits_3(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False, extra=[READ_FAILED_ROW])
    policy = tmp_path / "p.json"
    policy.write_text(json.dumps({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ}), encoding="utf-8")
    out = tmp_path / "drift.json"
    assert main(["drift", "--snapshot", str(snap), "--policy", str(policy), "--out", str(out)]) == 3


def test_c19_warn_only_exits_0_with_fail_on_error(tmp_path):
    names = ["acme/stale-ahead"]
    snap = build_snapshot(tmp_path / "snap", only=names, special=False)
    policy = tmp_path / "p.json"
    policy.write_text(json.dumps({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ}), encoding="utf-8")
    out = tmp_path / "drift.json"
    assert main(["drift", "--snapshot", str(snap), "--policy", str(policy), "--out", str(out),
                 "--fail-on", "error"]) == 0
    assert main(["drift", "--snapshot", str(snap), "--policy", str(policy), "--out", str(out)]) == 4


def test_c19_drift_wins_over_incomplete(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    assert report["summary"]["incomplete"] and report["summary"]["with_drift"] > 0
    assert exit_code(report) == 4


def test_c19_error_writes_nothing(tmp_path, sample):
    snap, _ = sample
    out = tmp_path / "drift.json"
    code = main(["drift", "--snapshot", str(snap), "--policy", str(tmp_path / "missing.json"), "--out", str(out)])
    assert code == 2 and not out.exists()


# ---- C-24 (partial): bad template stops before output --------------------------------------------------


def test_c24_bad_template_exits_2_with_no_output(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    bad = tmp_path / "bad.yml"
    bad.write_text("jobs:\n  x: &a {}\n", encoding="utf-8")
    out = tmp_path / "drift.json"
    code = main(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(out), "--template", str(bad)])
    assert code == 2 and not out.exists()


def test_c25_real_template_self_check_has_no_pin_findings(tmp_path):
    """The repo's own caller and reusables, checked against themselves, give no pin findings (C-25 part 1).

    The real code and task jobs pin different commits, so the self-check policy sets pin_groups to [] (design C-25).
    The gate golden part of C-25 is PR-2b.
    """
    real = REPO_ROOT / ".github" / "workflows"
    caller = (real / "quality-report.yml").read_text(encoding="utf-8")
    uses = [line.split("uses:", 1)[1].strip() for line in caller.splitlines() if "uses:" in line]
    repo_name = uses[0].split("/.github/", 1)[0]
    pins = sorted({value.split("@", 1)[1] for value in uses})
    behind = {pin: {"status": "ok", "behind_by": 0} for pin in pins}
    snap = tmp_path / "self"
    _build_self_snapshot(snap, repo_name, real, caller, behind, pins[0])
    raw = {"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": repo_name,
           "defaults": {"pin_groups": []}}
    report = build_drift(str(snap), validate_policy(raw), policy_sha256="0" * 64)
    assert [f["code"] for f in _findings(report, repo_name)] == []


def _build_self_snapshot(snap: Path, repo_name: str, template_dir: Path, caller_text: str, behind, latest) -> None:
    """A snapshot whose only repo is the template repo itself, with the real caller file as its listed file."""
    (snap / "template").mkdir(parents=True)
    (snap / "files" / "self").mkdir(parents=True)
    entries = {}
    for name in ("quality-report.yml", "code-quality-report.yml", "task-quality-report.yml"):
        data = (template_dir / name).read_bytes()
        (snap / "template" / name).write_bytes(data)
        entries[name] = {"path": f"template/{name}", "sha256": sha256(data)}
    data = caller_text.encode("utf-8")
    (snap / "files" / "self" / "quality-report.yml").write_bytes(data)
    manifest = {
        "kind": "mcq-caller-snapshot", "schema_version": 1, "mcq_repo": repo_name,
        "latest": {"ref": latest, "name": None}, "behind": behind,
        "template": {"caller": entries["quality-report.yml"],
                     "reusables": {"code": entries["code-quality-report.yml"], "task": entries["task-quality-report.yml"]}},
        "repos": [{"repo": repo_name, "status": "ok", "error": None, "files": [
            {"name": "quality-report.yml", "path": "files/self/quality-report.yml", "size": len(data),
             "sha256": sha256(data), "status": "ok"}]}],
    }
    (snap / "snapshot.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_c24_bad_snapshot_and_policy_write_nothing(tmp_path, sample):
    snap, _ = sample
    bad_policy = tmp_path / "bad.json"
    bad_policy.write_text(json.dumps({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ,
                                      "repos": {"acme/nope": {}}}), encoding="utf-8")
    out = tmp_path / "drift.json"
    assert main(["drift", "--snapshot", str(snap), "--policy", str(bad_policy), "--out", str(out)]) == 2
    assert not out.exists()


# ---- C-28: output sanitising ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["x" * 65, "has space", "${{ inputs.x }}", "tab\there", "\x07bell"])
def test_c28_bad_ref_becomes_invalid_with_unparseable(value):
    cleaned, invalid = check_detail("pin_invalid", {"reason": "uses_not_sha", "uses_ref": value})
    assert cleaned["uses_ref"] == INVALID
    assert invalid == ["uses"]


def test_c28_boundary_ref_is_kept():
    assert check_ref("a" * 64) == "a" * 64
    assert check_ref("1" * 40) == "1" * 40
    assert check_ref("v1.2.3") == "v1.2.3"


def test_c28_detail_keys_outside_the_allowed_list_are_dropped():
    cleaned, invalid = check_detail("pin_stale", {"reason": "behind", "ref": LATEST, "behind_by": 3, "max_behind": 5,
                                                  "secret": "x"})
    assert "secret" not in cleaned and invalid == []


def test_c28_runner_and_permissions_limits():
    assert check_runner("acme-runner") == "acme-runner"
    assert check_runner('["self-hosted","linux"]') == '["self-hosted","linux"]'
    assert check_runner("${{ x }}") == INVALID
    assert check_runner("[" + ",".join(['"a"'] * 9) + "]") == INVALID
    cleaned, bad = check_permissions({"contents": "read", "issues": "write-ish"})
    assert bad and cleaned == {"contents": "read", "issues": INVALID}
    cleaned, bad = check_permissions({"BAD KEY": "read"})
    assert bad and cleaned == {INVALID: INVALID}


def test_c28_invalid_job_id_is_sanitised_in_output(tmp_path):
    body = (
        "on: issues\n"
        "jobs:\n"
        "  'bad job':\n"
        "    uses: acme/quality-tool/.github/workflows/task-quality-report.yml@" + LATEST + "\n"
        "    with:\n      qmetrics-ref: \"" + LATEST + "\"\n"
    )
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    _patch_file(snap, "acme/ok", "quality-report.yml", body.encode("utf-8"))
    report = _report(snap, _policy_pair())
    jobs = next(r for r in report["repos"] if r["repo"] == "acme/ok")["jobs"]
    assert [j["job"] for j in jobs] == [INVALID]
    assert ("unparseable", "error", None) in _codes(report, "acme/ok")
    assert "bad job" not in json.dumps(report)


def test_c28_no_workflow_text_leaks_into_outputs(sample):
    snap, policy_pair = sample
    report = _report(snap, policy_pair)
    text = json.dumps(report, sort_keys=True) + render_md(report)
    for marker in ("github.event.issue.author_association", "inputs.runner", "cancelled()"):
        assert marker not in text


def test_c28_permission_scalar_is_unparseable(sample):
    snap, policy_pair = sample
    codes = _codes(_report(snap, policy_pair), "acme/field-malformed")
    assert codes == [("unparseable", "error", None), ("unparseable", "error", None)]


# ---- C-29: rule table ----------------------------------------------------------------------------------


def test_c29_rule_table_has_one_row_per_known_code():
    codes = [code for code, _ in DEFAULT_RULES]
    assert len(codes) == len(set(codes)) == len(KNOWN_CODES) == 20
    assert set(codes) == set(KNOWN_CODES)


def test_c29_injected_rule_adds_findings_without_engine_change(sample):
    snap, policy_pair = sample

    def fake(ctx):
        return [make_finding("pin_split", "warn", refs={"injected": LATEST})] if ctx.repo == "acme/ok" else []

    report = _report(snap, policy_pair, rules=DEFAULT_RULES + (("pin_split", fake),))
    assert [f["detail"] for f in _findings(report, "acme/ok") if f["code"] == "pin_split"] == [{"refs": {"injected": LATEST}}]


def test_c29_rule_returning_another_code_is_an_internal_error(sample):
    snap, policy_pair = sample

    def wrong(ctx):
        return [make_finding("no_caller", "error")]

    with pytest.raises(ToolError) as err:
        _report(snap, policy_pair, rules=(("pin_split", wrong),))
    assert err.value.code == "internal"


# ---- C-33: output location and single implementation ---------------------------------------------------


def test_c33_output_inside_a_worktree_is_refused_and_nothing_written(tmp_path, sample):
    snap, _ = sample
    repo = tmp_path / "work"
    repo.mkdir()
    (repo / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")
    out = repo / "drift.json"
    md = tmp_path / "outside.md"
    assert main(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(out), "--md", str(md)]) == 2
    assert not out.exists() and not md.exists()


def test_c33_md_inside_a_worktree_is_refused_too(tmp_path, sample):
    snap, _ = sample
    repo = tmp_path / "work"
    repo.mkdir()
    (repo / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")
    out = tmp_path / "outside.json"
    md = repo / "drift.md"
    assert main(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(out), "--md", str(md)]) == 2
    assert not out.exists() and not md.exists()


def test_c33_one_private_path_implementation_is_shared():
    from mcqweekly import safety
    from mcqreport import private_path
    assert safety.private_location is private_path.private_location
    assert safety.in_git_worktree is private_path.in_git_worktree
    assert safety.real_path is private_path.real_path


# ---- C-34: exit 2 codes each have a trigger --------------------------------------------------------------


def _run(argv, capsys):
    code = main(argv)
    err = capsys.readouterr().err
    return code, err


def _assert_one_line(err: str, code: str) -> None:
    lines = [line for line in err.splitlines() if line]
    assert len(lines) == 1, err
    assert lines[0].startswith(f"mcq-report: error {code}: "), lines[0]


def test_c34_bad_arguments(capsys, sample, tmp_path):
    snap, _ = sample
    code, err = _run(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(tmp_path / "x.json"),
                      "--fail-on", "info"], capsys)
    assert code == 2
    _assert_one_line(err, "bad_arguments")


def test_c34_bad_policy_and_bad_json(capsys, sample, tmp_path):
    snap, _ = sample
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ, "x": 1}), encoding="utf-8")
    code, err = _run(["drift", "--snapshot", str(snap), "--policy", str(bad), "--out", str(tmp_path / "o.json")], capsys)
    assert code == 2
    _assert_one_line(err, "bad_policy")
    bad.write_text("{", encoding="utf-8")
    code, err = _run(["drift", "--snapshot", str(snap), "--policy", str(bad), "--out", str(tmp_path / "o.json")], capsys)
    _assert_one_line(err, "bad_json")


def test_c34_bad_snapshot(capsys, tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    _mutate_manifest(snap, lambda m: m.update({"kind": "x"}))
    code, err = _run(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(tmp_path / "o.json")], capsys)
    assert code == 2
    _assert_one_line(err, "bad_snapshot")


def test_c34_bad_template(capsys, sample, tmp_path):
    snap, _ = sample
    bad = tmp_path / "t.yml"
    bad.write_text("jobs:\n  a: !tag {}\n", encoding="utf-8")
    code, err = _run(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(tmp_path / "o.json"),
                      "--template", str(bad)], capsys)
    assert code == 2
    _assert_one_line(err, "bad_template")


def test_c34_unsafe_path(capsys, tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    _mutate_manifest(snap, lambda m: m["repos"][0]["files"][0].update({"path": "files/../../evil.yml"}))
    code, err = _run(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(tmp_path / "o.json")], capsys)
    assert code == 2
    _assert_one_line(err, "unsafe_path")


def test_c34_private_in_repo(capsys, sample, tmp_path):
    snap, _ = sample
    repo = tmp_path / "work"
    repo.mkdir()
    (repo / ".git").mkdir()
    code, err = _run(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(repo / "o.json")], capsys)
    assert code == 2
    _assert_one_line(err, "private_in_repo")


def test_c34_write_failed(capsys, sample, tmp_path):
    snap, _ = sample
    out = tmp_path / "missing-dir" / "o.json"
    code, err = _run(["drift", "--snapshot", str(snap), "--policy", str(POLICY), "--out", str(out)], capsys)
    assert code == 2
    _assert_one_line(err, "write_failed")


def test_c34_unreadable_policy(capsys, sample, tmp_path):
    snap, _ = sample
    code, err = _run(["drift", "--snapshot", str(snap), "--policy", str(tmp_path), "--out", str(tmp_path / "o.json")], capsys)
    assert code == 2
    _assert_one_line(err, "unreadable")


# ---- parse codes and field codes (C-5, C-34) -------------------------------------------------------------


@pytest.mark.parametrize("text,code", [
    ("a: &x 1\n", "unsupported_syntax"),
    ("a:\n  b: 1\n c: 2\n", "bad_indent"),
    ("- a\n", "not_a_mapping"),
    ("a: 'open\n", "bad_scalar"),
    ("a: 1\na: 2\n", "duplicate_key"),
])
def test_c34_each_parse_code_reaches_the_finding(tmp_path, text, code):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    _patch_file(snap, "acme/ok", "quality-report.yml", (text + "\n# " + MCQ + "\n").encode("utf-8"))
    report = _report(snap, _policy_pair())
    hits = [f for f in _findings(report, "acme/ok") if f["code"] == "unparseable"]
    assert [f["detail"]["parse_code"] for f in hits] == [code]


def test_c34_field_malformed_for_jobs_mapping(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    _patch_file(snap, "acme/ok", "quality-report.yml", b"jobs:\n  - x\n# " + MCQ.encode() + b"\n")
    report = _report(snap, _policy_pair())
    codes = [(f["code"], f["detail"].get("field")) for f in _findings(report, "acme/ok")]
    assert ("unparseable", "jobs") in codes


# ---- C-30 helper behaviour: the policy file round trip ----------------------------------------------


def test_policy_sha_is_the_bytes_of_the_file(tmp_path):
    data = POLICY.read_bytes()
    policy, sha = policy_from_bytes(data)
    assert sha == sha256(data)
    assert policy["mcq_repo"] == MCQ


# ---- fuzz: malformed inputs exit 2 with one line; nothing crashes (fixed seed) -------------------------


def _mutate_text(rng: random.Random, text: str) -> str:
    kind = rng.randrange(6)
    if kind == 0 and text:
        cut = rng.randrange(len(text))
        return text[:cut]
    if kind == 1 and text:
        pos = rng.randrange(len(text))
        return text[:pos] + rng.choice(['"', "{", "}", "[", "]", ",", ":", "\\", "null", "1e999", "\u0000"]) + text[pos + 1:]
    if kind == 2:
        return text.replace('"', "'", 1)
    if kind == 3:
        return text + rng.choice(['{"a":1}', "]", ' "x": 1,', "\n\n"])
    if kind == 4:
        return json.dumps(rng.choice([None, [], 1, "s", {"kind": "x"}, {"repos": 5}]))
    return text.replace("1", str(rng.randrange(10**12)), 1)


def test_fuzz_inputs_never_traceback(tmp_path, capsys):
    rng = random.Random(139)
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok", "acme/pin-split", "acme/anchor"], special=False)
    base_manifest = (snap / "snapshot.json").read_text(encoding="utf-8")
    base_policy = POLICY.read_text(encoding="utf-8")
    policy_path = tmp_path / "policy.json"
    cases = 0
    for _ in range(1200):
        policy_path.write_text(_mutate_text(rng, base_policy), encoding="utf-8")
        cases += _one_fuzz_case(snap, policy_path, tmp_path, capsys)
    for _ in range(1200):
        (snap / "snapshot.json").write_text(_mutate_text(rng, base_manifest), encoding="utf-8")
        cases += _one_fuzz_case(snap, POLICY, tmp_path, capsys)
    (snap / "snapshot.json").write_text(base_manifest, encoding="utf-8")
    assert cases == 2400


def _one_fuzz_case(snap, policy_path, tmp_path, capsys) -> int:
    out = tmp_path / "fuzz.json"
    if out.exists():
        out.unlink()
    code = main(["drift", "--snapshot", str(snap), "--policy", str(policy_path), "--out", str(out)])
    err = capsys.readouterr().err
    assert code in (0, 2, 3, 4), code
    if code == 2:
        lines = [line for line in err.splitlines() if line]
        assert len(lines) == 1 and lines[0].startswith("mcq-report: error "), err
        assert "Traceback" not in err
    else:
        assert err == ""
        assert out.exists()
    return 1


# ---- C-30 / private-name helper guard for the new fixtures ---------------------------------------------


def test_fixtures_use_only_synthetic_names():
    for path in (REPO_ROOT / "tests" / "fixtures" / "callers" / "drift").rglob("*.yml"):
        text = path.read_text(encoding="utf-8", errors="replace")
        assert "FATESAIKOU" not in text


def test_unknown_policy_repo_key_is_bad_policy_in_build(tmp_path, sample):
    snap, _ = sample
    raw = copy.deepcopy(SAMPLE_POLICY)
    raw["repos"]["acme/not-in-snapshot"] = {}
    with pytest.raises(ToolError) as err:
        build_drift(str(snap), validate_policy(raw), policy_sha256="0" * 64)
    assert err.value.code == "bad_policy"


def test_render_md_escapes_pipes_in_policy_reasons(tmp_path, sample):
    snap, _ = sample
    raw = copy.deepcopy(SAMPLE_POLICY)
    raw["repos"]["acme/waived"] = {"waivers": [{"code": "pin_split", "reason": "a | b\nc"}]}
    report = build_drift(str(snap), validate_policy(raw), policy_sha256="0" * 64)
    md = render_md(report)
    assert "a \\| b c" in md


def test_build_drift_rejects_unknown_fail_on(sample):
    snap, policy_pair = sample
    with pytest.raises(ToolError) as err:
        _report(snap, policy_pair, fail_on="info")
    assert err.value.code == "bad_arguments"


def test_cli_help_lists_drift():
    from mcqreport.cli import build_parser
    assert "drift" in build_parser().format_help()


# ---- gap tests: qmetrics-ref pins, the max_behind boundary, and unknown_pin ---------------------------


def _pins_yaml(code_uses: str, code_q: str, task_uses: str, task_q: str) -> bytes:
    """A minimal caller: two MCQ jobs with explicit uses and qmetrics pins."""
    text = (
        "on: issues\n"
        "jobs:\n"
        "  code:\n"
        f"    uses: {MCQ}/.github/workflows/code-quality-report.yml@{code_uses}\n"
        f"    with:\n      qmetrics-ref: \"{code_q}\"\n"
        "  task:\n"
        f"    uses: {MCQ}/.github/workflows/task-quality-report.yml@{task_uses}\n"
        f"    with:\n      qmetrics-ref: \"{task_q}\"\n"
    )
    return text.encode("utf-8")


def test_gap_qmetrics_pin_is_checked_for_staleness(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    _patch_file(snap, "acme/ok", "quality-report.yml", _pins_yaml(LATEST, OLDER, LATEST, LATEST))
    report = _report(snap, _policy_pair())
    stale = _stale(report, "acme/ok")
    # uses and qmetrics differ here, so ref_mismatch is also reported; this test only looks at pin_stale.
    assert [(f["detail"]["reason"], f["detail"]["ref"], f["detail"]["behind_by"]) for f in stale] == [("behind", OLDER, 60)]


def test_gap_qmetrics_pin_is_checked_against_allowed_pins(tmp_path):
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    _patch_file(snap, "acme/ok", "quality-report.yml", _pins_yaml(LATEST, OLD, LATEST, LATEST))
    policy = validate_policy({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ,
                              "defaults": {"allowed_pins": [LATEST]}})
    report = build_drift(str(snap), policy, policy_sha256="0" * 64)
    hits = [f for f in _findings(report, "acme/ok") if f["code"] == "pin_not_allowed"]
    assert [(f["job"], f["detail"]["ref"]) for f in hits] == [("code", OLD)]


def test_gap_max_behind_boundary_is_inclusive(tmp_path):
    behind = {LATEST: {"status": "ok", "behind_by": 0}, OLD: {"status": "ok", "behind_by": 50}}
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False, behind=behind)
    _patch_file(snap, "acme/ok", "quality-report.yml", _pins_yaml(OLD, OLD, OLD, OLD))
    at_limit = build_drift(str(snap), _policy_pair_for_max(50), policy_sha256="0" * 64)
    assert _stale(at_limit, "acme/ok") == []
    over = build_drift(str(snap), _policy_pair_for_max(49), policy_sha256="0" * 64)
    assert [f["detail"]["reason"] for f in _stale(over, "acme/ok")] == ["behind"] * 2  # one per job


def _policy_pair_for_max(value: int):
    return validate_policy({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ,
                            "defaults": {"max_behind": value}})


@pytest.mark.parametrize("status", ["not_ancestor", "unknown_pin"])
def test_gap_not_ancestor_and_unknown_pin_are_errors(tmp_path, status):
    behind = {LATEST: {"status": "ok", "behind_by": 0}, OLD: {"status": status, "behind_by": None}}
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False, behind=behind)
    _patch_file(snap, "acme/ok", "quality-report.yml", _pins_yaml(OLD, OLD, LATEST, LATEST))
    stale = _stale(_report(snap, _policy_pair()), "acme/ok")
    assert [(f["severity"], f["detail"]["reason"]) for f in stale] == [("error", "not_ancestor")]  # code job only


# ---- survivor tests from the mutation matrix (M08, M16, M22, M24) -------------------------------------


def test_m08_ref_mismatch_needs_both_sides_to_be_full_shas(tmp_path):
    """A floating uses ref next to a full qmetrics SHA is uses_not_sha only, never ref_mismatch (periodic §8)."""
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    _patch_file(snap, "acme/ok", "quality-report.yml", _pins_yaml("main", OLD, LATEST, LATEST))
    report = _report(snap, _policy_pair())
    reasons = [f["detail"]["reason"] for f in _findings(report, "acme/ok")
               if f["code"] == "pin_invalid" and f["job"] == "code"]
    assert reasons == ["uses_not_sha"]


def test_m16_excluded_repo_with_no_caller_reports_nothing(tmp_path):
    """expected_jobs == [] means the repo has no caller: no no_caller finding (design §4.2)."""
    snap = build_snapshot(tmp_path / "snap", only=["acme/no-caller"], special=False)
    policy = validate_policy({"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ,
                              "repos": {"acme/no-caller": {"expected_jobs": []}}})
    report = build_drift(str(snap), policy, policy_sha256="0" * 64)
    repo = report["repos"][0]
    assert repo["status"] == "excluded"
    assert repo["findings"] == []


def test_m22_duplicate_policy_key_is_refused_even_when_values_agree(tmp_path):
    """Same key twice with the same value is still a duplicate, so it is refused (not silently merged)."""
    text = b'{"kind":"mcq-caller-policy","kind":"mcq-caller-policy","schema_version":1,"mcq_repo":"acme/quality-tool"}'
    with pytest.raises(ToolError) as err:
        policy_from_bytes(text)
    assert err.value.code == "bad_policy"


def test_m24_symlink_inside_the_snapshot_is_unsafe_even_when_it_stays_inside(tmp_path):
    """A listed file that is a symlink is refused even if its target is inside the snapshot with the same bytes."""
    snap = build_snapshot(tmp_path / "snap", only=["acme/ok"], special=False)
    listed = snap / "files" / "acme__ok" / "quality-report.yml"
    alias = snap / "files" / "acme__ok" / "alias.yml"
    alias.write_bytes(listed.read_bytes())
    listed.unlink()
    listed.symlink_to(alias)
    with pytest.raises(ToolError) as err:
        load_snapshot(str(snap), MCQ)
    assert err.value.code == "unsafe_path"
