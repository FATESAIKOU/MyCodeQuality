"""C-20 of docs/design-notes/140-parametrize-conventions.md: mcq-weekly accepts config schema_version 3 artifacts.

verify_artifact reads an extracted artifact directory; the rescoring case goes through Collector.take.
All data is synthetic.
"""

import copy
import hashlib
import json
from pathlib import Path

import pytest

from mcqweekly._artifacts import ArtifactFail
from mcqweekly.collect import Collector, verify_artifact
from taskquality.conventions import ARCH_VERDICT_PATTERN, DEFAULT_CONFIG

REPO = "acme/widgets"
NUMBER = 11
TICKET = f"{REPO}#{NUMBER}"
ARCH_LINE = "架構審查：結論：待定（head 7c3e45b）"
CUSTOM = r"^(?P<role>\S*審查)：(?P<model>[^（）\s]+) 結論：(?P<verdict>[^（]+?)（head (?P<head>[0-9a-f]{7,40})）"


def dump(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, indent=2).encode("utf-8")


def snapshot(prs=(), number=NUMBER):
    return {"kind": "taskquality-snapshot", "schema_version": 1, "ticket": f"{REPO}#{number}", "prs": list(prs)}


def pr(*first_lines, number=NUMBER):
    return {
        "id": f"{REPO}#1",
        "title": f"Closes #{number}",
        "body": "",
        "state": "closed",
        "created_at": "2030-01-02T03:00:00Z",
        "merged_at": "2030-01-02T05:00:00Z",
        "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "comments": [
            {"id": i, "created_at": f"2030-01-02T0{i}:00:00Z", "first_line": text}
            for i, text in enumerate(first_lines, start=1)
        ],
        "reviews": [],
        "ci_runs": [],
    }


def write_artifact(root: Path, config: dict, snap: dict | None = None) -> Path:
    """An extracted artifact directory with a correct index.json (same layout as test_weekly_collect's zips)."""
    root.mkdir(parents=True, exist_ok=True)
    members = {
        "taskquality-snapshot.json": (dump(snap if snap is not None else snapshot()), "taskquality-snapshot", 1),
        "taskquality-config.json": (dump(config), "taskquality-config", config["schema_version"]),
        "taskquality-report.json": (dump({"kind": "taskquality-report", "schema_version": 1,
                                          "tool_version": "old-0.0", "ticket": TICKET}), "taskquality-report", 1),
    }
    files = []
    for name, (body, kind, version) in sorted(members.items()):
        (root / name).write_bytes(body)
        files.append({"kind": kind, "name": name, "schema_version": version,
                      "sha256": hashlib.sha256(body).hexdigest()})
    index = {"kind": "mcq-report-index", "schema_version": 1, "report": "task", "repo": REPO,
             "ticket": TICKET, "rev": None, "target": None, "search_repos": [REPO], "files": files}
    (root / "index.json").write_bytes(dump(index))
    return root


def v3_config(**keys):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["schema_version"] = 3
    cfg.update(keys)
    return cfg


def test_c20_v3_artifact_with_new_keys_verifies(tmp_path):
    cfg = v3_config(structure_note_markers=["design"], arch_role_prefixes=["架構"], arch_role_suffix="審查",
                    arch_verdict_pattern=ARCH_VERDICT_PATTERN)
    snap, got = verify_artifact(write_artifact(tmp_path / "a", cfg), REPO, NUMBER)
    assert got["schema_version"] == 3
    assert got["structure_note_markers"] == ["design"]


def test_c20_schema_version_4_is_rejected(tmp_path):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["schema_version"] = 4
    with pytest.raises(ArtifactFail) as e:
        verify_artifact(write_artifact(tmp_path / "a", cfg), REPO, NUMBER)
    # rejected by the index-level kind check (kind_accepts reads CONFIG_SCHEMA_VERSIONS), before validate_config
    assert e.value.code == "files_bad_shape"


def test_c20_c10_violation_passes_artifact_verify(tmp_path):
    """Decision (§3.2 consumer): verify does not call arch_settings, so the cross rule is not checked here."""
    cfg = v3_config(verdict_pattern=CUSTOM, arch_role_prefixes=["架構"])
    _snap, got = verify_artifact(write_artifact(tmp_path / "a", cfg), REPO, NUMBER)
    assert got["arch_role_prefixes"] == ["架構"]


@pytest.mark.parametrize("version", [1, 2])
def test_c20_v1_v2_artifacts_unchanged(tmp_path, version):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["schema_version"] = version
    if version == 2:
        cfg["ci_required"] = True
    _snap, got = verify_artifact(write_artifact(tmp_path / f"a{version}", cfg), REPO, NUMBER)
    assert got["schema_version"] == version


def test_c20_v2_artifact_with_v3_key_is_rejected(tmp_path):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["schema_version"] = 2
    cfg["arch_role_suffix"] = "審查"
    with pytest.raises(ArtifactFail) as e:
        verify_artifact(write_artifact(tmp_path / "a", cfg), REPO, NUMBER)
    assert e.value.code == "config_bad_shape"


def test_c20_rescoring_records_config_bad_shape_and_continues(tmp_path):
    """Collector.take → score_ticket: the C-10 config fails in extract_verdicts_detailed, is recorded as
    failed(score, config_bad_shape), and the next ticket still scores."""
    bad_cfg = v3_config(verdict_pattern=CUSTOM, arch_role_prefixes=["架構"])
    good_cfg = copy.deepcopy(DEFAULT_CONFIG)
    collector = Collector(work=tmp_path / "w", costs=None, offline=True, missing_check=False,
                          window=(None, None), pacer=None, counting=None, sleeper=None, time_func=None)
    artifacts = {
        1: (snapshot([pr(ARCH_LINE, number=1)], number=1), bad_cfg),
        2: (snapshot([], number=2), good_cfg),
    }
    collector.obtain = lambda repo, item, number: artifacts[number]
    collector.take(REPO, 1, "final", {"id": 1})
    collector.take(REPO, 2, "final", {"id": 2})

    assert collector.failed == [{"ticket": f"{REPO}#1", "stage": "score", "code": "config_bad_shape"}]
    assert [name for name, _report in collector.reports] == [f"{REPO.replace('/', '__')}__2"]
