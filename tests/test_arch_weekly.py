"""Tests for mcq-report arch-weekly (contracts C-1 .. C-9, design §10.7.1)."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mcqreport.arch_weekly import (
    build_arch_weekly,
    load_repos,
    parse_iso_week,
    render_md,
)
from mcqreport.cli import main as cli_main
from mcqreport.common import ToolError
from mcqreport.table import build_table
from mcqweekly.repos import load_repos as mcqweekly_load_repos

SHA40_A = "1111111111111111111111111111111111111111"
SHA40_B = "2222222222222222222222222222222222222222"
REV40 = "abcdef1234567890abcdef1234567890abcdef12"


def _write_json(path: Path, obj) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, sort_keys=True, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


def _make_qmetrics(
    score=78.5,
    raw_score=78.5,
    applicable=True,
    parse_failures=None,
    worst_modules=None,
    formula_version="arch-score-v1",
):
    return {
        "schema_version": 1,
        "applicable": applicable,
        "parse_failures": parse_failures or [],
        "arch_score": {
            "formula_version": formula_version,
            "score": score,
            "raw_score": raw_score if score is not None else None,
            "components": (
                {"cohesion": 82.5, "cycle": 100.0, "coupling": 62.5, "complexity": 65.0}
                if score is not None
                else None
            ),
            "weights": (
                {"cohesion": 0.4, "cycle": 0.2, "coupling": 0.2, "complexity": 0.2}
                if score is not None
                else {"cohesion": 0.0, "cycle": 0.0, "coupling": 0.0, "complexity": 0.0}
            ),
            "worst_modules": worst_modules if worst_modules is not None else [],
        },
    }


def _make_artifact(
    artifacts_dir: Path,
    rel_dir: str,
    repo: str,
    committed_at: str,
    created_at: str,
    artifact_name: str,
    qm_obj: dict,
    qmetrics_ref: str = SHA40_A,
    python_version: str = "3.12",
    index_repo: str | None = None,
) -> dict:
    sub = artifacts_dir / rel_dir
    qm_bytes = _write_json(sub / "qmetrics-repo.json", qm_obj)
    sha = hashlib.sha256(qm_bytes).hexdigest()
    _write_json(
        sub / "index.json",
        {
            "kind": "mcq-report-index",
            "schema_version": 1,
            "report": "code",
            "repo": index_repo if index_repo is not None else repo,
            "qmetrics_ref": qmetrics_ref,
            "python_version": python_version,
            "rev": REV40,
            "files": [{"path": "qmetrics-repo.json", "sha256": sha}],
        },
    )
    return {
        "repo": repo,
        "artifact_name": artifact_name,
        "committed_at": committed_at,
        "artifact_created_at": created_at,
        "path": rel_dir,
    }


def _write_repos(path: Path, repos: list[str]) -> Path:
    _write_json(path, {"kind": "mcq-weekly-repos", "schema_version": 1, "repos": repos})
    return path


def _write_manifest(artifacts_dir: Path, entries: list[dict]) -> Path:
    _write_json(
        artifacts_dir / "artifacts.json",
        {"kind": "mcq-code-artifacts", "schema_version": 1, "artifacts": entries},
    )
    return artifacts_dir


def _run_cli(args: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "mcqreport.cli", *args],
        capture_output=True,
        text=True,
    )
    return proc.returncode, proc.stdout, proc.stderr


# C-1: --week YYYY-Www strict parsing & no clock
def test_c1_parse_iso_week_valid_and_invalid(tmp_path: Path):
    w = parse_iso_week("2026-W49")
    assert w["from"] == "2026-11-30T00:00:00Z"
    assert w["to"] == "2026-12-07T00:00:00Z"
    assert w["prev_iso_week"] == "2026-W48"

    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = _write_manifest(tmp_path / "arts", [])
    out_p = tmp_path / "out.json"
    for bad in ("2025-W53", "2026-49", "2026-W00"):
        rc, _, err = _run_cli(
            ["arch-weekly", "--repos", str(repos_p), "--week", bad, "--artifacts", str(art_dir), "--out", str(out_p)]
        )
        assert rc == 2
        lines = err.strip().splitlines()
        assert len(lines) == 1
        assert "mcq-report: error bad_week:" in lines[0]


# C-2: repos[] completeness, lowercase sorting, missing_artifact, and parity with mcqweekly.repos
def test_c2_repos_completeness_sorting_and_parity(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["Zeta/pkg", "alpha/Core"])
    assert load_repos(str(repos_p)) == ["alpha/Core", "Zeta/pkg"]
    assert sorted(mcqweekly_load_repos(str(repos_p)), key=str.lower) == load_repos(str(repos_p))

    art_dir = tmp_path / "arts"
    e1 = _make_artifact(
        art_dir,
        "a1",
        "alpha/Core",
        "2026-12-01T10:00:00Z",
        "2026-12-01T11:00:00Z",
        "mcq-code--alpha.core--repo--20261201--abcdef1",
        _make_qmetrics(score=80.0),
    )
    _write_manifest(art_dir, [e1])
    out_p = tmp_path / "out.json"
    rc = cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0
    doc = json.loads(out_p.read_text(encoding="utf-8"))
    assert [r["repo"] for r in doc["repos"]] == ["alpha/Core", "Zeta/pkg"]
    assert doc["repos"][1]["status"] == "missing_artifact"
    assert doc["repos"][1]["score"] is None


# C-3: same-week multi-candidate selection & window boundary
def test_c3_selection_order_and_window_boundary(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    entries = [
        # Outside window (Sunday 23:59:59Z)
        _make_artifact(art_dir, "out_before", "acme/a", "2026-11-29T23:59:59Z", "2026-11-30T00:00:00Z", "n0", _make_qmetrics(score=10.0)),
        # Exactly at Monday 00:00:00Z (included)
        _make_artifact(art_dir, "in_early", "acme/a", "2026-11-30T00:00:00Z", "2026-11-30T01:00:00Z", "n1", _make_qmetrics(score=50.0)),
        # Same committed_at, later created_at, different artifact_name
        _make_artifact(art_dir, "in_tie_b", "acme/a", "2026-12-02T12:00:00Z", "2026-12-02T13:00:00Z", "name-b", _make_qmetrics(score=60.0)),
        _make_artifact(art_dir, "in_tie_a", "acme/a", "2026-12-02T12:00:00Z", "2026-12-02T13:00:00Z", "name-a", _make_qmetrics(score=90.0)),
    ]
    _write_manifest(art_dir, entries)
    out_p = tmp_path / "out.json"
    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)]) == 0
    doc = json.loads(out_p.read_text(encoding="utf-8"))
    assert doc["repos"][0]["score"] == 90.0
    assert doc["repos"][0]["provenance"]["artifact_name"] == "name-a"


# C-4: index.json & sha256 verification, repo mismatch -> exit 2 bad_manifest, single repo corrupt -> exit 0 invalid_artifact
def test_c4_artifact_validation_and_repo_mismatch(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/good", "acme/bad"])
    art_dir = tmp_path / "arts"
    e_good = _make_artifact(art_dir, "good", "acme/good", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n-good", _make_qmetrics(score=88.0))
    e_bad = _make_artifact(art_dir, "bad", "acme/bad", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n-bad", _make_qmetrics(score=77.0))
    # Tamper qmetrics-repo.json
    (art_dir / "bad" / "qmetrics-repo.json").write_text('{"tampered": true}\n', encoding="utf-8")
    _write_manifest(art_dir, [e_good, e_bad])
    out_p = tmp_path / "out.json"
    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)]) == 0
    doc = json.loads(out_p.read_text(encoding="utf-8"))
    by_repo = {r["repo"]: r for r in doc["repos"]}
    assert by_repo["acme/good"]["status"] == "ok"
    assert by_repo["acme/bad"]["status"] == "invalid_artifact"
    assert by_repo["acme/bad"]["provenance"] is None

    # Now test index.json repo != entry["repo"] -> exit 2 bad_manifest
    art_dir2 = tmp_path / "arts2"
    e_mis = _make_artifact(
        art_dir2, "mis", "acme/good", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n-mis", _make_qmetrics(score=88.0), index_repo="other/repo"
    )
    _write_manifest(art_dir2, [e_mis])
    repos_p2 = _write_repos(tmp_path / "repos2.json", ["acme/good"])
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p2), "--week", "2026-W49", "--artifacts", str(art_dir2), "--out", str(out_p)])
    assert rc == 2
    assert "bad_manifest" in err


# C-5: all 5 null_reasons + all-null summary
def test_c5_five_null_reasons_and_all_null_summary(tmp_path: Path):
    repos = ["acme/r1_na", "acme/r2_src", "acme/r3_nomod", "acme/r4_miss", "acme/r5_inv"]
    repos_p = _write_repos(tmp_path / "repos.json", repos)
    art_dir = tmp_path / "arts"
    e1 = _make_artifact(art_dir, "r1", "acme/r1_na", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n1", _make_qmetrics(score=None, applicable=False))
    e2 = _make_artifact(art_dir, "r2", "acme/r2_src", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n2", _make_qmetrics(score=None, parse_failures=[{"scope": "src", "path": "a.py"}]))
    e3 = _make_artifact(art_dir, "r3", "acme/r3_nomod", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n3", _make_qmetrics(score=None))
    e5 = _make_artifact(art_dir, "r5", "acme/r5_inv", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n5", _make_qmetrics(score=80.0))
    (art_dir / "r5" / "qmetrics-repo.json").unlink()
    _write_manifest(art_dir, [e1, e2, e3, e5])
    out_p = tmp_path / "out.json"
    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)]) == 0
    doc = json.loads(out_p.read_text(encoding="utf-8"))
    by_repo = {r["repo"]: r for r in doc["repos"]}
    assert by_repo["acme/r1_na"]["null_reason"] == "not_applicable"
    assert by_repo["acme/r2_src"]["null_reason"] == "src_failures"
    assert by_repo["acme/r3_nomod"]["null_reason"] == "no_modules"
    assert by_repo["acme/r4_miss"]["null_reason"] == "missing_artifact"
    assert by_repo["acme/r5_inv"]["null_reason"] == "invalid_artifact"
    for r in doc["repos"]:
        assert r["weights"] is None
        assert r["worst_modules"] == []
    s = doc["summary"]
    assert s["scored_repos"] == 0
    assert s["mean_score"] is None
    assert s["min_score"] is None
    assert s["max_score"] is None
    assert s["incomplete"] is True
    assert s["null_by_reason"] == {
        "invalid_artifact": 1,
        "missing_artifact": 1,
        "no_modules": 1,
        "not_applicable": 1,
        "src_failures": 1,
    }


# C-6: delta_vs_prev_week three states & guards + worst_modules visibility
def test_c6_delta_guards_and_prev_next_visibility(tmp_path: Path):
    repos = ["acme/up", "acme/ref_diff", "acme/py_diff", "acme/fv_diff", "acme/short_sha", "acme/miss_prev", "acme/curr_null"]
    repos_p = _write_repos(tmp_path / "repos.json", repos)
    art_dir = tmp_path / "arts"
    entries = [
        # W48
        _make_artifact(art_dir, "w48_up", "acme/up", "2026-11-24T10:00:00Z", "2026-11-24T10:05:00Z", "p1", _make_qmetrics(score=75.2, worst_modules=[{"path": "a.py", "score": 60.0, "reasons": ["lcom4"], "lcom4_max": 3, "fan_out": 2, "complex_functions": 1}])),
        _make_artifact(art_dir, "w48_rd", "acme/ref_diff", "2026-11-24T10:00:00Z", "2026-11-24T10:05:00Z", "p2", _make_qmetrics(score=70.0), qmetrics_ref=SHA40_A),
        _make_artifact(art_dir, "w48_pd", "acme/py_diff", "2026-11-24T10:00:00Z", "2026-11-24T10:05:00Z", "p3", _make_qmetrics(score=70.0), python_version="3.11"),
        _make_artifact(art_dir, "w48_fd", "acme/fv_diff", "2026-11-24T10:00:00Z", "2026-11-24T10:05:00Z", "p4", _make_qmetrics(score=70.0, formula_version="arch-score-v0")),
        _make_artifact(art_dir, "w48_ss", "acme/short_sha", "2026-11-24T10:00:00Z", "2026-11-24T10:05:00Z", "p5", _make_qmetrics(score=70.0), qmetrics_ref="abc1234"),
        # W49
        _make_artifact(art_dir, "w49_up", "acme/up", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "c1", _make_qmetrics(score=78.5, worst_modules=[])),
        _make_artifact(art_dir, "w49_rd", "acme/ref_diff", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "c2", _make_qmetrics(score=72.0), qmetrics_ref=SHA40_B),
        _make_artifact(art_dir, "w49_pd", "acme/py_diff", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "c3", _make_qmetrics(score=72.0), python_version="3.12"),
        _make_artifact(art_dir, "w49_fd", "acme/fv_diff", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "c4", _make_qmetrics(score=72.0, formula_version="arch-score-v1")),
        _make_artifact(art_dir, "w49_ss", "acme/short_sha", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "c5", _make_qmetrics(score=72.0), qmetrics_ref="abc1234"),
        _make_artifact(art_dir, "w49_mp", "acme/miss_prev", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "c6", _make_qmetrics(score=72.0)),
        _make_artifact(art_dir, "w49_cn", "acme/curr_null", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "c7", _make_qmetrics(score=None)),
    ]
    _write_manifest(art_dir, entries)
    out_p = tmp_path / "out.json"
    md_p = tmp_path / "out.md"
    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--md", str(md_p)]) == 0
    doc = json.loads(out_p.read_text(encoding="utf-8"))
    by_repo = {r["repo"]: r for r in doc["repos"]}
    assert by_repo["acme/up"]["delta_status"] == "comparable"
    assert by_repo["acme/up"]["delta_vs_prev_week"] == 3.3
    assert "qmetrics_ref_differs" in by_repo["acme/ref_diff"]["delta_reason"]
    assert "python_version_differs" in by_repo["acme/py_diff"]["delta_reason"]
    assert "formula_version_differs" in by_repo["acme/fv_diff"]["delta_reason"]
    assert "non_40char_qmetrics_ref" in by_repo["acme/short_sha"]["delta_reason"]
    assert by_repo["acme/miss_prev"]["delta_status"] == "missing_prev_week"
    assert by_repo["acme/curr_null"]["delta_status"] == "not_comparable"
    assert "curr_score_null" in by_repo["acme/curr_null"]["delta_reason"]
    assert "+3.30" in md_p.read_text(encoding="utf-8")


# C-7: deterministic bytes
def test_c7_deterministic_bytes(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    e1 = _make_artifact(art_dir, "a1", "acme/a", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n1", _make_qmetrics(score=81.25))
    _write_manifest(art_dir, [e1])
    out1, md1 = tmp_path / "o1.json", tmp_path / "m1.md"
    out2, md2 = tmp_path / "o2.json", tmp_path / "m2.md"
    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out1), "--md", str(md1)]) == 0
    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out2), "--md", str(md2)]) == 0
    assert out1.read_bytes() == out2.read_bytes()
    assert md1.read_bytes() == md2.read_bytes()


# C-8: --task-table juxtaposition without mutating input
def test_c8_task_table_juxtaposition(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    e1 = _make_artifact(art_dir, "a1", "acme/a", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n1", _make_qmetrics(score=81.0))
    _write_manifest(art_dir, [e1])
    tt_p = tmp_path / "task-table.json"
    tt_bytes = _write_json(
        tt_p,
        build_table([], {"from": "2026-11-30T00:00:00Z", "to": "2026-12-07T00:00:00Z"}),
    )
    out_p, md_p = tmp_path / "out.json", tmp_path / "out.md"
    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--md", str(md_p), "--task-table", str(tt_p)]) == 0
    assert tt_p.read_bytes() == tt_bytes
    md_text = md_p.read_text(encoding="utf-8")
    assert "Architecture Score Weekly (2026-W49)" in md_text


# C-9: manifest all-entry validation (path traversal, bad repo) & skip non-repos index.json
def test_c9_manifest_security_and_non_repos_skip(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    # Non-repo entry with missing index.json should NOT fail
    _write_manifest(
        art_dir,
        [
            {
                "repo": "other/ignored",
                "artifact_name": "n-other",
                "committed_at": "2026-12-01T10:00:00Z",
                "artifact_created_at": "2026-12-01T10:05:00Z",
                "path": "does-not-exist",
            }
        ],
    )
    out_p = tmp_path / "out.json"
    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)]) == 0

    # Outside-window entry with '..' path -> exit 2 bad_manifest
    _write_manifest(
        art_dir,
        [
            {
                "repo": "other/ignored",
                "artifact_name": "n-bad",
                "committed_at": "2025-01-01T10:00:00Z",
                "artifact_created_at": "2025-01-01T10:05:00Z",
                "path": "../escape",
            }
        ],
    )
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 2
    assert "bad_manifest" in err
