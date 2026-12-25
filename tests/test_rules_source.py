"""Unit tests for mcqweekly.rules_source (C-2 and C-3 models.json history)."""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import pytest

from mcqreport.common import ToolError
from mcqweekly.rules_source import (
    HistoricalModelsLoader,
    derive_counted_keys,
    load_rules_source,
)
from fake_rules_repo import (
    DEFAULT_MODELS_DATA,
    DEFAULT_RULES_DATA,
    commit_models_update,
    git_commit,
    init_fake_rules_repo,
)


def test_c2_load_rules_source_happy_path_and_no_pycache(tmp_path: Path) -> None:
    repo = init_fake_rules_repo(tmp_path / "rules")
    src = load_rules_source(repo)
    assert src.rules_version == "2030-01-01.1"
    assert src.rules_schema_version == "1.0.0"
    assert len(src.rules_repo_commit) == 40
    assert src.rules_repo_committed_at == "2030-01-01T00:00:00Z"
    assert not (repo / "pmo" / "__pycache__").exists()


def test_c2_rejects_shallow_clone(tmp_path: Path) -> None:
    origin = init_fake_rules_repo(tmp_path / "origin")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--depth", "1", f"file://{origin}", str(shallow)],
        check=True,
        capture_output=True,
        text=True,
    )
    with pytest.raises(ToolError) as exc:
        load_rules_source(shallow)
    assert exc.value.code == "rules_repo_shallow"


def test_c2_rejects_dirty_clone(tmp_path: Path) -> None:
    repo = init_fake_rules_repo(tmp_path / "rules")
    modified = copy.deepcopy(DEFAULT_RULES_DATA)
    modified["rules_version"] = "2030-01-02.1"
    (repo / "pmo" / "merge_rules.json").write_text(json.dumps(modified, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ToolError) as exc:
        load_rules_source(repo)
    assert exc.value.code == "rules_repo_dirty"


def test_c2_rejects_module_import_error(tmp_path: Path) -> None:
    repo = init_fake_rules_repo(tmp_path / "rules", merge_check_code="raise RuntimeError('boom')\n")
    with pytest.raises(ToolError) as exc:
        load_rules_source(repo)
    assert exc.value.code == "rules_module_load_failed"


def test_c2_rejects_missing_interface_or_bad_signature(tmp_path: Path) -> None:
    bad_eval = """
def load_rules_data(path): return {}
def fetch_pr_data(repo, pr, gh_runner=None): return {}
def fetch_pr_files(repo, pr, gh_runner=None): return []
def is_rule_active(rule, current_date): return True
def evaluate_pr(repo, pr): return {}
"""
    repo = init_fake_rules_repo(tmp_path / "r1", merge_check_code=bad_eval)
    with pytest.raises(ToolError) as exc:
        load_rules_source(repo)
    assert exc.value.code == "rules_interface_mismatch"

    bad_fetch = """
def load_rules_data(path): return {}
def fetch_pr_data(repo, pr): return {}
def fetch_pr_files(repo, pr, gh_runner=None): return []
def is_rule_active(rule, current_date): return True
def evaluate_pr(repo, pr, pr_data, runs_data, models_data, rules_data=None, current_date=None, owner_approval=None, pr_files=None): return {}
"""
    repo2 = init_fake_rules_repo(tmp_path / "r2", merge_check_code=bad_fetch)
    with pytest.raises(ToolError) as exc2:
        load_rules_source(repo2)
    assert exc2.value.code == "rules_interface_mismatch"


def test_c2_rejects_schema_major_not_1_and_missing_rules_version(tmp_path: Path) -> None:
    bad_major = copy.deepcopy(DEFAULT_RULES_DATA)
    bad_major["schema_version"] = "2.0.0"
    repo1 = init_fake_rules_repo(tmp_path / "r1", rules_data=bad_major)
    with pytest.raises(ToolError) as exc1:
        load_rules_source(repo1)
    assert exc1.value.code == "rules_invalid_schema"

    no_ver = copy.deepcopy(DEFAULT_RULES_DATA)
    del no_ver["rules_version"]
    repo2 = init_fake_rules_repo(tmp_path / "r2", rules_data=no_ver)
    with pytest.raises(ToolError) as exc2:
        load_rules_source(repo2)
    assert exc2.value.code == "rules_invalid_schema"


def test_c2_rejects_core_rule_disabled(tmp_path: Path) -> None:
    rules = copy.deepcopy(DEFAULT_RULES_DATA)
    rules["rules"][0]["enabled"] = False
    repo = init_fake_rules_repo(tmp_path / "rules", rules_data=rules)
    with pytest.raises(ToolError) as exc:
        load_rules_source(repo)
    assert exc.value.code == "rules_core_disabled"


def test_c2_rejects_missing_target_check_key_or_core(tmp_path: Path) -> None:
    rules_no_key = copy.deepcopy(DEFAULT_RULES_DATA)
    del rules_no_key["rules"][0]["target_check_key"]
    repo1 = init_fake_rules_repo(tmp_path / "r1", rules_data=rules_no_key)
    with pytest.raises(ToolError) as exc1:
        load_rules_source(repo1)
    assert exc1.value.code == "rules_invalid_schema"

    rules_no_core = copy.deepcopy(DEFAULT_RULES_DATA)
    del rules_no_core["rules"][0]["core"]
    repo2 = init_fake_rules_repo(tmp_path / "r2", rules_data=rules_no_core)
    with pytest.raises(ToolError) as exc2:
        load_rules_source(repo2)
    assert exc2.value.code == "rules_invalid_schema"


def test_c2_non_core_rule_effective_date_boundary(tmp_path: Path) -> None:
    repo = init_fake_rules_repo(tmp_path / "rules")
    src = load_rules_source(repo)

    before_keys, before_inactive = derive_counted_keys(
        src.rules_data, src.module.is_rule_active, "2030-01-04"
    )
    assert before_keys == ["author", "review_comment"]
    assert before_inactive == ["ci_green"]

    on_keys, on_inactive = derive_counted_keys(
        src.rules_data, src.module.is_rule_active, "2030-01-05"
    )
    assert on_keys == ["author", "ci", "review_comment"]
    assert on_inactive == []


def test_c2_empty_counted_keys_rejected(tmp_path: Path) -> None:
    rules = copy.deepcopy(DEFAULT_RULES_DATA)
    rules["rules"] = [
        {
            "id": "future_only",
            "core": False,
            "enabled": True,
            "effective_date": "2030-02-01",
            "target_check_key": "ci",
        }
    ]
    repo = init_fake_rules_repo(tmp_path / "rules", rules_data=rules)
    src = load_rules_source(repo)
    with pytest.raises(ToolError) as exc:
        derive_counted_keys(src.rules_data, src.module.is_rule_active, "2030-01-04")
    assert exc.value.code == "rules_counted_empty"


def test_c3_historical_models_picks_pre_merge_version(tmp_path: Path) -> None:
    repo = init_fake_rules_repo(
        tmp_path / "rules",
        models_data=DEFAULT_MODELS_DATA,
        commit_date="2030-01-01T00:00:00Z",
    )
    updated = {
        "models": [{"id": "model-b", "score": 95}],
        "bands": {"REV": [80, 100]},
        "chains": {"REV": [["model-b", "high"]]},
    }
    commit_models_update(
        repo,
        json.dumps(updated),
        commit_date="2030-01-10T00:00:00Z",
        message="rotate models",
    )

    loader = HistoricalModelsLoader(repo)
    before, err_before = loader.get_for_merged_at("2030-01-05T00:00:00Z")
    assert err_before is None
    assert before is not None and before["models"][0]["id"] == "model-a"

    after, err_after = loader.get_for_merged_at("2030-01-12T00:00:00Z")
    assert err_after is None
    assert after is not None and after["models"][0]["id"] == "model-b"


def test_c3_historical_models_uses_first_parent(tmp_path: Path) -> None:
    repo = init_fake_rules_repo(
        tmp_path / "rules",
        models_data=DEFAULT_MODELS_DATA,
        commit_date="2030-01-01T00:00:00Z",
    )
    # Branch commit dated 2030-01-03 (earlier than query 2030-01-05)
    git_commit(repo, ["checkout", "-b", "side"], date_iso="2030-01-03T00:00:00Z")
    side_models = {
        "models": [{"id": "model-side", "score": 90}],
        "bands": {"REV": [80, 100]},
        "chains": {"REV": [["model-side", "high"]]},
    }
    commit_models_update(
        repo,
        json.dumps(side_models),
        commit_date="2030-01-03T00:00:00Z",
        message="side branch models",
    )
    git_commit(repo, ["checkout", "main"], date_iso="2030-01-10T00:00:00Z")
    # Merged into main on 2030-01-10 (after query 2030-01-05)
    git_commit(
        repo,
        ["merge", "--no-ff", "side", "-m", "merge side"],
        date_iso="2030-01-10T00:00:00Z",
    )

    loader = HistoricalModelsLoader(repo)
    data, err = loader.get_for_merged_at("2030-01-05T00:00:00Z")
    assert err is None
    assert data is not None and data["models"][0]["id"] == "model-a"


def test_c3_historical_models_non_utf8_invalid(tmp_path: Path) -> None:
    repo = init_fake_rules_repo(
        tmp_path / "rules",
        models_data=DEFAULT_MODELS_DATA,
        commit_date="2030-01-01T00:00:00Z",
    )
    (repo / "pmo" / "models.json").write_bytes(b"\xff\xfeinvalid")
    git_commit(repo, ["add", "pmo/models.json"], date_iso="2030-01-02T00:00:00Z")
    git_commit(repo, ["commit", "-m", "non-utf8 models"], date_iso="2030-01-02T00:00:00Z")

    loader = HistoricalModelsLoader(repo)
    data, err = loader.get_for_merged_at("2030-01-03T00:00:00Z")
    assert data is None
    assert err == "models_history_invalid"


def test_c3_historical_models_unavailable_and_invalid(tmp_path: Path) -> None:
    repo = init_fake_rules_repo(
        tmp_path / "rules",
        models_data=DEFAULT_MODELS_DATA,
        commit_date="2030-01-10T00:00:00Z",
    )
    loader = HistoricalModelsLoader(repo)

    data, err = loader.get_for_merged_at("2030-01-01T00:00:00Z")
    assert data is None
    assert err == "models_history_unavailable"

    commit_models_update(
        repo,
        json.dumps({"models": {}}),
        commit_date="2030-01-12T00:00:00Z",
        message="invalid models missing bands/chains",
    )
    bad, err_bad = loader.get_for_merged_at("2030-01-13T00:00:00Z")
    assert bad is None
    assert err_bad == "models_history_invalid"
