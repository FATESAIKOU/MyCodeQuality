"""Tests for mcq-report arch-weekly (contracts C-1 .. C-9, design §10.7.1)."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mcqreport.arch_weekly import (
    COMPONENT_KEYS,
    _prev_row_is_absent,
    _prev_rows_by_repo,
    _valid_task_table_shape,
    build_arch_weekly,
    compute_delta,
    load_prev_report,
    load_repos,
    load_task_table,
    parse_iso_week,
    render_md,
)
from mcqreport.cli import main as cli_main
from mcqreport.common import ToolError
from mcqreport.index import build_index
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
        "kind": "qmetrics-repo",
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
    qm_path = sub / "qmetrics-repo.json"
    _write_json(qm_path, qm_obj)
    idx_obj = build_index(
        "code",
        repo=index_repo if index_repo is not None else repo,
        qmetrics_ref=qmetrics_ref,
        python_version=python_version,
        file_paths=[str(qm_path)],
        rev=REV40,
        target="repo",
    )
    _write_json(sub / "index.json", idx_obj)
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


def test_manifest_rejects_absolute_path_and_symlink(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["owner/a"])
    art_dir = tmp_path / "arts"
    out_p = tmp_path / "out.json"

    # 中-2: absolute path in manifest -> exit 2 bad_manifest
    _write_manifest(
        art_dir,
        [
            {
                "repo": "owner/a",
                "artifact_name": "n-abs",
                "committed_at": "2026-12-01T10:00:00Z",
                "artifact_created_at": "2026-12-01T10:05:00Z",
                "path": "/abs/escape",
            }
        ],
    )
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 2
    assert "bad_manifest" in err

    # 中-3: symlink in artifact path -> exit 2 bad_manifest
    target_dir = tmp_path / "outside"
    target_dir.mkdir(parents=True, exist_ok=True)
    link_path = art_dir / "owner_a_link"
    os.symlink(target_dir, link_path)
    _write_manifest(
        art_dir,
        [
            {
                "repo": "owner/a",
                "artifact_name": "n-sym",
                "committed_at": "2026-12-01T10:00:00Z",
                "artifact_created_at": "2026-12-01T10:05:00Z",
                "path": "owner_a_link",
            }
        ],
    )
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 2
    assert "bad_manifest" in err


def test_delta_guards_comparable_count_and_prev_score_null(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["owner/ok", "owner/miss", "owner/nullprev"])
    art_dir = tmp_path / "arts"
    entries = [
        # W48: owner/ok has score; owner/miss is missing_artifact; owner/nullprev has no_modules (score=None)
        _make_artifact(
            art_dir,
            "ok_w48",
            repo="owner/ok",
            artifact_name="ok-48",
            committed_at="2026-11-25T10:00:00Z",
            created_at="2026-11-25T10:05:00Z",
            qm_obj=_make_qmetrics(score=100.0, raw_score=100.0),
        ),
        _make_artifact(
            art_dir,
            "null_w48",
            repo="owner/nullprev",
            artifact_name="null-48",
            committed_at="2026-11-25T10:00:00Z",
            created_at="2026-11-25T10:05:00Z",
            qm_obj=_make_qmetrics(score=None, raw_score=None),
        ),
        # W49: all three have valid scored artifacts
        _make_artifact(
            art_dir,
            "ok_w49",
            repo="owner/ok",
            artifact_name="ok-49",
            committed_at="2026-12-02T10:00:00Z",
            created_at="2026-12-02T10:05:00Z",
            qm_obj=_make_qmetrics(score=100.0, raw_score=100.0),
        ),
        _make_artifact(
            art_dir,
            "miss_w49",
            repo="owner/miss",
            artifact_name="miss-49",
            committed_at="2026-12-02T10:00:00Z",
            created_at="2026-12-02T10:05:00Z",
            qm_obj=_make_qmetrics(score=100.0, raw_score=100.0),
        ),
        _make_artifact(
            art_dir,
            "null_w49",
            repo="owner/nullprev",
            artifact_name="null-49",
            committed_at="2026-12-02T10:00:00Z",
            created_at="2026-12-02T10:05:00Z",
            qm_obj=_make_qmetrics(score=100.0, raw_score=100.0),
        ),
    ]
    _write_manifest(art_dir, entries)

    out_1 = tmp_path / "out1.json"
    md_1 = tmp_path / "out1.md"
    out_2 = tmp_path / "out2.json"
    md_2 = tmp_path / "out2.md"

    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_1), "--md", str(md_1)]) == 0
    assert cli_main(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_2), "--md", str(md_2)]) == 0

    # Byte-for-byte determinism
    assert out_1.read_bytes() == out_2.read_bytes()
    assert md_1.read_bytes() == md_2.read_bytes()

    data = json.loads(out_1.read_text(encoding="utf-8"))
    by_repo = {r["repo"]: r for r in data["repos"]}

    # 中-5: comparable_deltas == 1
    assert by_repo["owner/ok"]["delta_status"] == "comparable"
    assert by_repo["owner/ok"]["delta_vs_prev_week"] == 0.0
    assert data["summary"]["comparable_deltas"] == 1

    # 中-4: prev week missing_artifact -> missing_prev_week
    assert by_repo["owner/miss"]["delta_status"] == "missing_prev_week"
    assert by_repo["owner/miss"]["delta_vs_prev_week"] is None

    # 低-6: prev week score is None -> not_comparable + delta_reason == prev_score_null
    assert by_repo["owner/nullprev"]["delta_status"] == "not_comparable"
    assert by_repo["owner/nullprev"]["delta_reason"] == ["prev_score_null"]
    assert by_repo["owner/nullprev"]["delta_vs_prev_week"] is None

    # Summary fields & Markdown 2-decimal formatting
    summary = data["summary"]
    assert summary["total_repos"] == 3
    assert summary["scored_repos"] == 3
    assert summary["null_repos"] == 0
    assert summary["incomplete"] is False
    assert summary["mean_score"] == by_repo["owner/ok"]["score"]
    assert summary["min_score"] == by_repo["owner/ok"]["score"]
    assert summary["max_score"] == by_repo["owner/ok"]["score"]

    md_text = md_1.read_text(encoding="utf-8")
    assert f"{summary['mean_score']:.2f}" in md_text
    assert "| owner/ok | 100.00 | +0.00 | ok |" in md_text

    # 中-4: compute_delta with prev_row.status == "missing_artifact" -> missing_prev_week
    _, _, d_status, d_reasons = compute_delta(
        {"score": 80.0, "provenance": {"formula_version": "arch-score-v1"}},
        {"status": "missing_artifact", "score": None, "provenance": None},
    )
    assert d_status == "missing_prev_week"
    assert d_reasons == []

    # 低-6: compute_delta with curr_score=None and prev_score=None -> ["curr_score_null", "prev_score_null"]
    _, _, d_status2, d_reasons2 = compute_delta(
        {"score": None, "provenance": None},
        {"status": "no_modules", "score": None, "provenance": None},
    )
    assert d_status2 == "not_comparable"
    assert d_reasons2 == ["curr_score_null", "prev_score_null"]


# 高-1 / 高-2: non-finite numbers and malformed worst_modules -> invalid_artifact, exit 0, --md must not crash
def test_non_finite_and_bad_worst_modules_are_invalid(tmp_path: Path):
    repos = [
        "acme/nan_score",
        "acme/inf_score",
        "acme/nan_component",
        "acme/bad_worst_type",
        "acme/bad_worst_reasons",
        "acme/good",
    ]
    repos_p = _write_repos(tmp_path / "repos.json", repos)
    art_dir = tmp_path / "arts"
    nan = float("nan")
    inf = float("inf")
    nan_comp_qm = _make_qmetrics(score=80.0)
    nan_comp_qm["arch_score"]["components"]["cohesion"] = nan
    entries = [
        _make_artifact(art_dir, "nan_score", "acme/nan_score", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n1", _make_qmetrics(score=nan, raw_score=nan)),
        _make_artifact(art_dir, "inf_score", "acme/inf_score", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n2", _make_qmetrics(score=inf, raw_score=inf)),
        _make_artifact(art_dir, "nan_comp", "acme/nan_component", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n3", nan_comp_qm),
        _make_artifact(art_dir, "bad_type", "acme/bad_worst_type", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n4", _make_qmetrics(score=80.0, worst_modules=[1])),
        _make_artifact(
            art_dir,
            "bad_reasons",
            "acme/bad_worst_reasons",
            "2026-12-01T10:00:00Z",
            "2026-12-01T10:05:00Z",
            "n5",
            _make_qmetrics(
                score=80.0,
                worst_modules=[{"path": "a.py", "score": 60.0, "reasons": [3], "lcom4_max": 1, "fan_out": 1, "complex_functions": 0}],
            ),
        ),
        _make_artifact(art_dir, "good", "acme/good", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n6", _make_qmetrics(score=80.0)),
    ]
    _write_manifest(art_dir, entries)
    out_p, md_p = tmp_path / "out.json", tmp_path / "out.md"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--md", str(md_p)])
    assert rc == 0, err
    doc = json.loads(out_p.read_text(encoding="utf-8"))
    by_repo = {r["repo"]: r for r in doc["repos"]}
    for name in ("nan_score", "inf_score", "nan_component", "bad_worst_type", "bad_worst_reasons"):
        assert by_repo[f"acme/{name}"]["status"] == "invalid_artifact"
        assert by_repo[f"acme/{name}"]["null_reason"] == "invalid_artifact"
        assert by_repo[f"acme/{name}"]["score"] is None
        assert by_repo[f"acme/{name}"]["worst_modules"] == []
    assert by_repo["acme/good"]["status"] == "ok"
    assert by_repo["acme/good"]["score"] == 80.0
    assert md_p.read_text(encoding="utf-8").count("invalid_artifact") >= 5


# 中-3: out-of-window / not-in-repos entries are never read for index.json
def test_out_of_window_entry_index_not_read(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    good = _make_artifact(art_dir, "in", "acme/a", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n-in", _make_qmetrics(score=81.0))
    # Out of window, index.json repo disagrees with the manifest entry: reading it would be bad_manifest.
    stale = _make_artifact(
        art_dir, "stale", "other/ignored", "2025-01-01T10:00:00Z", "2025-01-01T10:05:00Z", "n-stale", _make_qmetrics(score=10.0), index_repo="different/repo"
    )
    # Out of window, no directory/index.json at all.
    missing = {
        "repo": "other/ignored2",
        "artifact_name": "n-missing",
        "committed_at": "2025-01-02T10:00:00Z",
        "artifact_created_at": "2025-01-02T10:05:00Z",
        "path": "nowhere",
    }
    _write_manifest(art_dir, [good, stale, missing])
    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0, err
    doc = json.loads(out_p.read_text(encoding="utf-8"))
    assert [r["repo"] for r in doc["repos"]] == ["acme/a"]
    assert doc["repos"][0]["status"] == "ok"
    assert doc["repos"][0]["score"] == 81.0


# 中-4: previous week invalid_artifact (provenance=null) -> not_comparable + prev_score_null, exit 0
def test_prev_invalid_artifact_is_not_comparable(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/c"])
    art_dir = tmp_path / "arts"
    w48 = _make_artifact(art_dir, "w48", "acme/c", "2026-11-25T10:00:00Z", "2026-11-25T10:05:00Z", "p", _make_qmetrics(score=70.0))
    (art_dir / "w48" / "qmetrics-repo.json").write_text('{"tampered": true}\n', encoding="utf-8")
    w49 = _make_artifact(art_dir, "w49", "acme/c", "2026-12-02T10:00:00Z", "2026-12-02T10:05:00Z", "c", _make_qmetrics(score=80.0))
    _write_manifest(art_dir, [w48, w49])
    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0, err
    row = json.loads(out_p.read_text(encoding="utf-8"))["repos"][0]
    assert row["delta_status"] == "not_comparable"
    assert row["delta_reason"] == ["prev_score_null"]
    assert row["delta_vs_prev_week"] is None
    assert row["prev_week_score"] is None


# 中-5: --prev with malformed rows -> exit 2 bad_prev_report, one line, no traceback
def test_prev_report_bad_rows_exit_2(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = _write_manifest(tmp_path / "arts", [])
    out_p = tmp_path / "out.json"
    base = {
        "kind": "mcq-arch-weekly",
        "schema_version": 1,
        "window": {"iso_week": "2026-W48", "from": "2026-11-23T00:00:00Z", "to": "2026-11-30T00:00:00Z"},
        "repos": [],
    }
    for rows in ([1], [{"score": 1.0}], [{"repo": "not-a-repo"}]):
        prev_p = tmp_path / "prev.json"
        doc = dict(base)
        doc["repos"] = rows
        _write_json(prev_p, doc)
        rc, _, err = _run_cli(
            ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--prev", str(prev_p)]
        )
        assert rc == 2, (rows, err)
        lines = err.strip().splitlines()
        assert len(lines) == 1
        assert "bad_prev_report" in lines[0]
        assert "Traceback" not in err


# 中-6a: three-key ordering (only artifact_created_at differs) and right-open window edge
def test_c3_three_key_order_and_window_right_edge(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    entries = [
        _make_artifact(art_dir, "c_early", "acme/a", "2026-12-02T12:00:00Z", "2026-12-02T13:00:00Z", "same-name", _make_qmetrics(score=60.0)),
        _make_artifact(art_dir, "c_mid", "acme/a", "2026-12-02T12:00:00Z", "2026-12-02T14:00:00Z", "same-name", _make_qmetrics(score=70.0)),
        _make_artifact(art_dir, "c_late", "acme/a", "2026-12-02T12:00:00Z", "2026-12-02T15:00:00Z", "same-name", _make_qmetrics(score=80.0)),
        # Next Monday 00:00:00Z is the right-open edge and must be excluded.
        _make_artifact(art_dir, "next_week", "acme/a", "2026-12-07T00:00:00Z", "2026-12-07T00:05:00Z", "next", _make_qmetrics(score=99.0)),
    ]
    _write_manifest(art_dir, entries)
    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0, err
    row = json.loads(out_p.read_text(encoding="utf-8"))["repos"][0]
    assert row["score"] == 80.0
    assert row["provenance"]["artifact_name"] == "same-name"


# 中-6b: repo matching is case-insensitive
def test_repo_matching_is_case_insensitive(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["Acme/A"])
    art_dir = tmp_path / "arts"
    e = _make_artifact(art_dir, "c", "ACME/a", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n", _make_qmetrics(score=83.0))
    _write_manifest(art_dir, [e])
    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0, err
    row = json.loads(out_p.read_text(encoding="utf-8"))["repos"][0]
    assert row["repo"] == "Acme/A"
    assert row["status"] == "ok"
    assert row["score"] == 83.0


# 中-6c: no_modules / not_applicable / src_failures keep full provenance; invalid/missing do not
def test_non_ok_rows_keep_full_provenance(tmp_path: Path):
    repos = ["acme/no_mod", "acme/na", "acme/src_fail", "acme/inv", "acme/miss"]
    repos_p = _write_repos(tmp_path / "repos.json", repos)
    art_dir = tmp_path / "arts"
    e1 = _make_artifact(art_dir, "r1", "acme/no_mod", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n1", _make_qmetrics(score=None))
    e2 = _make_artifact(art_dir, "r2", "acme/na", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n2", _make_qmetrics(score=None, applicable=False))
    e3 = _make_artifact(
        art_dir, "r3", "acme/src_fail", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n3", _make_qmetrics(score=None, parse_failures=[{"scope": "src", "path": "a.py"}])
    )
    e4 = _make_artifact(art_dir, "r4", "acme/inv", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n4", _make_qmetrics(score=80.0))
    (art_dir / "r4" / "qmetrics-repo.json").unlink()
    _write_manifest(art_dir, [e1, e2, e3, e4])
    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0, err
    by_repo = {r["repo"]: r for r in json.loads(out_p.read_text(encoding="utf-8"))["repos"]}
    for repo, name in (("acme/no_mod", "n1"), ("acme/na", "n2"), ("acme/src_fail", "n3")):
        assert by_repo[repo]["provenance"] == {
            "qmetrics_ref": SHA40_A,
            "python_version": "3.12",
            "formula_version": "arch-score-v1",
            "rev": REV40,
            "committed_at": "2026-12-01T10:00:00Z",
            "artifact_name": name,
        }
    assert by_repo["acme/inv"]["provenance"] is None
    assert by_repo["acme/miss"]["provenance"] is None


# 中-6d / 低-7: summary min/max/mean on distinct scores, mean denominator is scored_repos, one null -> incomplete
def test_summary_min_max_mean_and_incomplete_boundary(tmp_path: Path):
    repos = ["acme/s70", "acme/s80", "acme/s90", "acme/null1"]
    repos_p = _write_repos(tmp_path / "repos.json", repos)
    art_dir = tmp_path / "arts"
    entries = [
        _make_artifact(art_dir, "a70", "acme/s70", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n70", _make_qmetrics(score=70.0)),
        _make_artifact(art_dir, "a80", "acme/s80", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n80", _make_qmetrics(score=80.0)),
        _make_artifact(art_dir, "a90", "acme/s90", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n90", _make_qmetrics(score=90.0)),
        _make_artifact(art_dir, "anull", "acme/null1", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "nnull", _make_qmetrics(score=None)),
    ]
    _write_manifest(art_dir, entries)
    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0, err
    s = json.loads(out_p.read_text(encoding="utf-8"))["summary"]
    assert s["total_repos"] == 4
    assert s["scored_repos"] == 3
    assert s["null_repos"] == 1
    assert s["mean_score"] == 80.0
    assert s["min_score"] == 70.0
    assert s["max_score"] == 90.0
    assert s["incomplete"] is True


# 中-6e: a non-ok current row keeps the previous week's score
def test_curr_null_keeps_prev_week_score(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/c"])
    art_dir = tmp_path / "arts"
    entries = [
        _make_artifact(art_dir, "w48", "acme/c", "2026-11-25T10:00:00Z", "2026-11-25T10:05:00Z", "p", _make_qmetrics(score=75.0)),
        _make_artifact(art_dir, "w49", "acme/c", "2026-12-02T10:00:00Z", "2026-12-02T10:05:00Z", "c", _make_qmetrics(score=None)),
    ]
    _write_manifest(art_dir, entries)
    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0, err
    row = json.loads(out_p.read_text(encoding="utf-8"))["repos"][0]
    assert row["status"] == "no_modules"
    assert row["prev_week_score"] == 75.0
    assert row["delta_status"] == "not_comparable"
    assert "curr_score_null" in row["delta_reason"]


# F1: integers over ~308 digits are an invalid artifact, never a whole-report failure
def test_huge_integers_are_invalid_artifact_not_exit_2(tmp_path: Path):
    repos = ["acme/huge_score", "acme/huge_raw", "acme/huge_component", "acme/huge_weight", "acme/huge_worst", "acme/good"]
    repos_p = _write_repos(tmp_path / "repos.json", repos)
    art_dir = tmp_path / "arts"
    huge = 10 ** 400
    comp_qm = _make_qmetrics(score=80.0)
    comp_qm["arch_score"]["components"]["cohesion"] = huge
    weight_qm = _make_qmetrics(score=80.0)
    weight_qm["arch_score"]["weights"]["cohesion"] = huge
    worst_qm = _make_qmetrics(
        score=80.0,
        worst_modules=[
            {"path": "a.py", "score": huge, "reasons": [], "lcom4_max": 1, "fan_out": 1, "complex_functions": 0}
        ],
    )
    entries = [
        _make_artifact(art_dir, "hs", "acme/huge_score", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n1", _make_qmetrics(score=huge)),
        _make_artifact(art_dir, "hr", "acme/huge_raw", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n6", _make_qmetrics(score=80.0, raw_score=huge)),
        _make_artifact(art_dir, "hc", "acme/huge_component", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n2", comp_qm),
        _make_artifact(art_dir, "hw", "acme/huge_weight", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n3", weight_qm),
        _make_artifact(art_dir, "hx", "acme/huge_worst", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n4", worst_qm),
        _make_artifact(art_dir, "good", "acme/good", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n5", _make_qmetrics(score=80.0)),
    ]
    _write_manifest(art_dir, entries)
    out_p, md_p = tmp_path / "out.json", tmp_path / "out.md"
    rc, _, err = _run_cli(
        ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--md", str(md_p)]
    )
    assert rc == 0, err
    by_repo = {r["repo"]: r for r in json.loads(out_p.read_text(encoding="utf-8"))["repos"]}
    for name in ("huge_score", "huge_raw", "huge_component", "huge_weight", "huge_worst"):
        assert by_repo[f"acme/{name}"]["status"] == "invalid_artifact"
        assert by_repo[f"acme/{name}"]["null_reason"] == "invalid_artifact"
        assert by_repo[f"acme/{name}"]["score"] is None
    assert by_repo["acme/good"]["status"] == "ok"
    assert md_p.read_text(encoding="utf-8").count("invalid_artifact") >= 5


# F2 / L2: --prev rows with a bad score, provenance or status -> bad_prev_report, one line, exit 2
def test_prev_report_bad_score_and_provenance_rows_exit_2(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = _write_manifest(tmp_path / "arts", [])
    out_p = tmp_path / "out.json"
    base = {
        "kind": "mcq-arch-weekly",
        "schema_version": 1,
        "window": {"iso_week": "2026-W48", "from": "2026-11-23T00:00:00Z", "to": "2026-11-30T00:00:00Z"},
        "repos": [],
    }
    bad_rows = [
        {"repo": "acme/a", "status": "ok", "score": "abc", "provenance": None},
        {"repo": "acme/a", "status": "ok", "score": True, "provenance": None},
        {"repo": "acme/a", "status": "ok", "score": 80.0, "provenance": 5},
        {"repo": "acme/a", "status": "ok", "score": float("nan"), "provenance": None},
        {"repo": "acme/a", "status": 1, "score": None, "provenance": None},
        {"repo": "acme/a", "status": "ok", "score": 10 ** 400, "provenance": None},
        {"repo": "acme/a", "status": "ok", "score": 80.0, "provenance": {"qmetrics_ref": 5}},
    ]
    for bad in bad_rows:
        prev_p = tmp_path / "prev.json"
        doc = dict(base)
        doc["repos"] = [bad]
        _write_json(prev_p, doc)
        rc, _, err = _run_cli(
            ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--prev", str(prev_p)]
        )
        assert rc == 2, (bad, err)
        lines = err.strip().splitlines()
        assert len(lines) == 1, (bad, err)
        assert "bad_prev_report" in lines[0], (bad, err)
        assert "Traceback" not in err


# #125 (d): --prev score/raw_score/components/weights must be finite and in range.
BAD_PREV_NUMBERS = (-0.01, 100.01, 1e308, float("nan"), float("inf"), True)
BAD_WEIGHT_NUMBERS = (-0.01, 1.01, 100.01, 1e308, float("nan"), float("inf"), True)


def _prev_doc(rows: list[dict]) -> dict:
    return {
        "kind": "mcq-arch-weekly",
        "schema_version": 1,
        "window": {"iso_week": "2026-W48", "from": "2026-11-23T00:00:00Z", "to": "2026-11-30T00:00:00Z"},
        "repos": rows,
    }


def _prev_row(**overrides) -> dict:
    row = {
        "repo": "acme/a",
        "status": "ok",
        "score": 80.0,
        "raw_score": 80.0,
        "components": {"cohesion": 80.0, "cycle": 100.0, "coupling": 62.5, "complexity": 65.0},
        "weights": {"cohesion": 0.4, "cycle": 0.2, "coupling": 0.2, "complexity": 0.2},
        "provenance": None,
    }
    row.update(overrides)
    return row


def _run_prev_rows(tmp_path: Path, rows: list[dict]) -> tuple[int, str, str]:
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = _write_manifest(tmp_path / "arts", [])
    prev_p = tmp_path / "prev.json"
    _write_json(prev_p, _prev_doc(rows))
    out_p = tmp_path / "out.json"
    return _run_cli(
        ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--prev", str(prev_p)]
    )


def _assert_prev_rejected(tmp_path: Path, rows: list[dict], case) -> None:
    rc, _, err = _run_prev_rows(tmp_path, rows)
    assert rc == 2, (case, err)
    lines = err.strip().splitlines()
    assert len(lines) == 1, (case, err)
    assert "bad_prev_report" in lines[0], (case, err)
    assert "Traceback" not in err, (case, err)


def test_prev_report_score_and_raw_score_range_exit_2(tmp_path: Path):
    for field in ("score", "raw_score"):
        for bad in BAD_PREV_NUMBERS:
            _assert_prev_rejected(tmp_path, [_prev_row(**{field: bad})], (field, bad))


def test_prev_report_component_values_range_exit_2(tmp_path: Path):
    for key in COMPONENT_KEYS:
        for bad in BAD_PREV_NUMBERS:
            comp = dict(_prev_row()["components"], **{key: bad})
            _assert_prev_rejected(tmp_path, [_prev_row(components=comp)], (key, bad))


def test_prev_report_weight_values_range_exit_2(tmp_path: Path):
    for key in COMPONENT_KEYS:
        for bad in BAD_WEIGHT_NUMBERS:
            weights = dict(_prev_row()["weights"], **{key: bad})
            _assert_prev_rejected(tmp_path, [_prev_row(weights=weights)], (key, bad))


def test_prev_report_component_and_weight_shapes_exit_2(tmp_path: Path):
    cases = [
        {"components": []},
        {"components": "nope"},
        {"components": {"cohesion": 80.0}},
        {"weights": []},
        {"weights": 1.0},
        {"weights": {"cohesion": 0.4}},
    ]
    for overrides in cases:
        _assert_prev_rejected(tmp_path, [_prev_row(**overrides)], overrides)


def test_prev_report_valid_boundaries_and_null_pass(tmp_path: Path):
    boundary_rows = [
        _prev_row(score=0.0, raw_score=0.0, components={k: 0.0 for k in COMPONENT_KEYS}, weights={k: 0.0 for k in COMPONENT_KEYS}),
        _prev_row(score=100.0, raw_score=100.0, components={k: 100.0 for k in COMPONENT_KEYS}, weights={k: 1.0 for k in COMPONENT_KEYS}),
        _prev_row(status="missing_artifact", score=None, raw_score=None, components=None, weights=None),
        _prev_row(status="invalid_artifact", score=None, raw_score=None, components=None, weights=None),
    ]
    for row in boundary_rows:
        rc, _, err = _run_prev_rows(tmp_path, [row])
        assert rc == 0, (row, err)


# Real shape: an arch-weekly report produced by the tool itself is accepted as --prev.
def test_prev_report_accepts_tool_generated_report(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    w48 = _make_artifact(art_dir, "w48", "acme/a", "2026-11-25T10:00:00Z", "2026-11-25T10:05:00Z", "p", _make_qmetrics(score=70.0))
    w49 = _make_artifact(art_dir, "w49", "acme/a", "2026-12-02T10:00:00Z", "2026-12-02T10:05:00Z", "c", _make_qmetrics(score=80.0))
    _write_manifest(art_dir, [w48, w49])
    prev_p = tmp_path / "arch-weekly-w48.json"
    rc, _, err = _run_cli(
        ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W48", "--artifacts", str(art_dir), "--out", str(prev_p)]
    )
    assert rc == 0, err
    assert json.loads(prev_p.read_text(encoding="utf-8"))["repos"][0]["status"] == "ok"

    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(
        ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--prev", str(prev_p)]
    )
    assert rc == 0, err
    row = json.loads(out_p.read_text(encoding="utf-8"))["repos"][0]
    assert row["prev_week_score"] == 70.0
    assert row["delta_status"] == "comparable"


# F3: --task-table with the right kind/schema but a bad shape -> bad_task_table, one line, exit 2
def test_task_table_bad_shapes_exit_2(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    _write_manifest(art_dir, [])
    out_p, md_p = tmp_path / "out.json", tmp_path / "out.md"
    good = build_table([], {"from": "2026-11-30T00:00:00Z", "to": "2026-12-07T00:00:00Z"})
    no_summary = {k: v for k, v in good.items() if k != "summary"}
    bad_tables = [
        dict(good, window=[1]),
        dict(good, window=None),
        dict(good, window={"iso_week": "2026-W49"}),
        dict(good, summary=None),
        no_summary,
        dict(good, rows="nope"),
        dict(good, rows=[{"ticket": "acme/a#1"}]),
        {"kind": "mcq-weekly-table", "schema_version": 2},
        {"kind": "mcq-weekly-table", "schema_version": 2, "window": {"from": "x", "to": "y"}, "summary": "no"},
    ]
    for doc in bad_tables:
        tt_p = tmp_path / "task-table.json"
        _write_json(tt_p, doc)
        rc, _, err = _run_cli(
            ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--md", str(md_p), "--task-table", str(tt_p)]
        )
        assert rc == 2, (doc, err)
        lines = err.strip().splitlines()
        assert len(lines) == 1, (doc, err)
        assert "bad_task_table" in lines[0], (doc, err)
        assert "Traceback" not in err


# F4: a previous-week missing_artifact row is "no previous record" on both paths
def test_prev_missing_artifact_matches_auto_path(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/c"])
    art_dir = tmp_path / "arts"
    w49 = _make_artifact(art_dir, "w49", "acme/c", "2026-12-02T10:00:00Z", "2026-12-02T10:05:00Z", "c", _make_qmetrics(score=None))
    _write_manifest(art_dir, [w49])  # no W48 artifact for the auto path

    auto_out = tmp_path / "auto.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(auto_out)])
    assert rc == 0, err
    auto_row = json.loads(auto_out.read_text(encoding="utf-8"))["repos"][0]
    assert auto_row["delta_status"] == "not_comparable"
    assert auto_row["delta_reason"] == ["curr_score_null"]

    prev_doc = {
        "kind": "mcq-arch-weekly",
        "schema_version": 1,
        "window": {"iso_week": "2026-W48", "from": "2026-11-23T00:00:00Z", "to": "2026-11-30T00:00:00Z"},
        "repos": [{"repo": "acme/c", "status": "missing_artifact", "score": None, "provenance": None}],
    }
    prev_p = tmp_path / "prev.json"
    _write_json(prev_p, prev_doc)
    prev_out = tmp_path / "prev-out.json"
    rc, _, err = _run_cli(
        ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(prev_out), "--prev", str(prev_p)]
    )
    assert rc == 0, err
    prev_row = json.loads(prev_out.read_text(encoding="utf-8"))["repos"][0]
    assert prev_row["delta_status"] == auto_row["delta_status"]
    assert prev_row["delta_reason"] == auto_row["delta_reason"] == ["curr_score_null"]
    assert prev_row["delta_vs_prev_week"] is None

    # A previous row that *does* exist but has no usable score keeps prev_score_null.
    prev_doc["repos"] = [{"repo": "acme/c", "status": "invalid_artifact", "score": None, "provenance": None}]
    _write_json(prev_p, prev_doc)
    rc, _, err = _run_cli(
        ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(prev_out), "--prev", str(prev_p)]
    )
    assert rc == 0, err
    invalid_row = json.loads(prev_out.read_text(encoding="utf-8"))["repos"][0]
    assert invalid_row["delta_reason"] == ["curr_score_null", "prev_score_null"]


# F5: _round2 must not raise (and must be exact) for large finite floats
def test_round2_large_finite_values(tmp_path: Path):
    from mcqreport.arch_weekly import _round2

    assert _round2(1e30) == 1e30
    assert _round2(1e308) == 1e308

    repos_p = _write_repos(tmp_path / "repos.json", ["acme/big"])
    art_dir = tmp_path / "arts"
    qm = _make_qmetrics(score=80.0)
    qm["arch_score"]["raw_score"] = 1e308
    qm["arch_score"]["components"]["cohesion"] = 1e308
    entry = _make_artifact(art_dir, "big", "acme/big", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n", qm)
    _write_manifest(art_dir, [entry])
    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0, err
    row = json.loads(out_p.read_text(encoding="utf-8"))["repos"][0]
    # L-a: 1e308 is finite but outside the 0-100 domain, so it is an invalid artifact
    # (and the report still exits 0 instead of crashing in _round2).
    assert row["status"] == "invalid_artifact"
    assert row["null_reason"] == "invalid_artifact"


# L1: a real ISO week whose window overflows datetime.date.min/max -> bad_week (not bad_input)
def test_out_of_datetime_range_weeks_are_bad_week():
    for week in ("9999-W52", "0001-W01"):
        with pytest.raises(ToolError) as exc:
            parse_iso_week(week)
        assert exc.value.code == "bad_week"


# L4: identical committed_at/created_at/artifact_name entries break the tie on path
def test_duplicate_manifest_entries_use_path_as_final_tiebreaker(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    first = _make_artifact(art_dir, "zzz", "acme/a", "2026-12-02T12:00:00Z", "2026-12-02T13:00:00Z", "same-name", _make_qmetrics(score=90.0))
    second = _make_artifact(art_dir, "aaa", "acme/a", "2026-12-02T12:00:00Z", "2026-12-02T13:00:00Z", "same-name", _make_qmetrics(score=70.0))
    _write_manifest(art_dir, [first, second])  # manifest order puts zzz first
    out_p = tmp_path / "out.json"
    rc, _, err = _run_cli(["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p)])
    assert rc == 0, err
    row = json.loads(out_p.read_text(encoding="utf-8"))["repos"][0]
    assert row["score"] == 70.0


# ---- L-a: arch_score value domains (design §3/§4: components/score 0-100, weights 0-1) ----
def _rewrite_qm(art_dir: Path, rel_dir: str, qm_obj: dict) -> None:
    """Overwrite qmetrics-repo.json after the index exists and patch its sha256.

    build_index rejects a non-object/missing schema_version, so malformed envelopes can
    only be posed after the (otherwise valid) artifact has been built.
    """
    raw = _write_json(art_dir / rel_dir / "qmetrics-repo.json", qm_obj)
    idx_p = art_dir / rel_dir / "index.json"
    idx = json.loads(idx_p.read_text(encoding="utf-8"))
    for f in idx["files"]:
        if f["name"] == "qmetrics-repo.json":
            f["sha256"] = hashlib.sha256(raw).hexdigest()
    _write_json(idx_p, idx)


def _status_for_qm(tmp_path: Path, qm_obj: dict) -> dict:
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = tmp_path / "arts"
    entry = _make_artifact(
        art_dir, "a", "acme/a", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", "n", _make_qmetrics(score=80.0)
    )
    _rewrite_qm(art_dir, "a", qm_obj)
    _write_manifest(art_dir, [entry])
    out_p = tmp_path / "out.json"
    md_p = tmp_path / "out.md"
    rc, _, err = _run_cli(
        ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--md", str(md_p)]
    )
    assert rc == 0, err
    return json.loads(out_p.read_text(encoding="utf-8"))["repos"][0]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda q: q["arch_score"].__setitem__("score", -0.01),
        lambda q: q["arch_score"].__setitem__("score", 100.01),
        lambda q: q["arch_score"].__setitem__("raw_score", -1.0),
        lambda q: q["arch_score"].__setitem__("raw_score", 100.5),
        lambda q: q["arch_score"]["components"].__setitem__("cohesion", -0.5),
        lambda q: q["arch_score"]["components"].__setitem__("cycle", 100.5),
        lambda q: q["arch_score"]["weights"].__setitem__("coupling", -0.1),
        lambda q: q["arch_score"]["weights"].__setitem__("complexity", 1.5),
        lambda q: q["arch_score"]["worst_modules"].append(
            {"path": "m.py", "score": 100.5, "reasons": [], "lcom4_max": 1, "fan_out": 1, "complex_functions": 0}
        ),
    ],
)
def test_la_out_of_range_arch_score_is_invalid_artifact(tmp_path: Path, mutate):
    qm = _make_qmetrics(score=80.0)
    mutate(qm)
    row = _status_for_qm(tmp_path, qm)
    assert row["status"] == "invalid_artifact"
    assert row["null_reason"] == "invalid_artifact"
    assert row["score"] is None


def test_la_boundary_values_zero_and_hundred_stay_ok(tmp_path: Path):
    for score in (0.0, 100.0):
        qm = _make_qmetrics(score=score, raw_score=score)
        qm["arch_score"]["components"] = {"cohesion": 0.0, "cycle": 100.0, "coupling": 0.0, "complexity": 100.0}
        qm["arch_score"]["weights"] = {"cohesion": 0.0, "cycle": 0.0, "coupling": 1.0, "complexity": 0.0}
        qm["arch_score"]["worst_modules"] = [
            {"path": "m.py", "score": 0.0, "reasons": [], "lcom4_max": 0, "fan_out": 0, "complex_functions": 0}
        ]
        row = _status_for_qm(tmp_path, qm)
        assert row["status"] == "ok", row
        assert row["score"] == score
        assert row["components"]["cycle"] == 100.0
        assert row["weights"]["coupling"] == 1.0


# ---- L-e: qmetrics-repo envelope kinds/types and huge worst_modules ints ----
@pytest.mark.parametrize(
    "mutate",
    [
        lambda q: q.__setitem__("kind", "mcq-code-artifacts"),
        lambda q: q.pop("kind"),
        lambda q: q.__setitem__("schema_version", 2),
        lambda q: q.__setitem__("schema_version", True),
        lambda q: q.__setitem__("applicable", "yes"),
        lambda q: q.__setitem__("applicable", 1),
        lambda q: q.pop("applicable"),
        lambda q: q.__setitem__("parse_failures", "nope"),
        lambda q: q.__setitem__("parse_failures", {"scope": "src"}),
        lambda q: q["arch_score"]["worst_modules"].append(
            {"path": "m.py", "score": 50.0, "reasons": [], "lcom4_max": 10 ** 400, "fan_out": 1, "complex_functions": 0}
        ),
        lambda q: q["arch_score"]["worst_modules"].append(
            {"path": "m.py", "score": 50.0, "reasons": [], "lcom4_max": 1, "fan_out": 10 ** 400, "complex_functions": 0}
        ),
        lambda q: q["arch_score"]["worst_modules"].append(
            {"path": "m.py", "score": 50.0, "reasons": [], "lcom4_max": 1, "fan_out": 1, "complex_functions": 10 ** 400}
        ),
    ],
)
def test_le_bad_qmetrics_envelope_is_invalid_artifact(tmp_path: Path, mutate):
    qm = _make_qmetrics(score=80.0)
    mutate(qm)
    row = _status_for_qm(tmp_path, qm)
    assert row["status"] == "invalid_artifact"
    assert row["null_reason"] == "invalid_artifact"


def test_le_real_artifact_shape_stays_ok(tmp_path: Path):
    # Mirrors the field set/values seen in real qmetrics-repo.json (kind, schema_version 1,
    # bool applicable, list parse_failures, weights 0-1, components 0-100).
    qm = _make_qmetrics(score=90.12, raw_score=90.11682445430202)
    qm["arch_score"]["components"] = {"cohesion": 86.11, "cycle": 100.0, "coupling": 90.79, "complexity": 87.58}
    qm["arch_score"]["weights"] = {"cohesion": 0.4, "cycle": 0.2, "coupling": 0.2, "complexity": 0.2}
    row = _status_for_qm(tmp_path, qm)
    assert row["status"] == "ok"
    assert row["score"] == 90.12
    assert row["weights"] == {"cohesion": 0.4, "cycle": 0.2, "coupling": 0.2, "complexity": 0.2}


# ---- L-b: the task-table shape validator is tested on its own (render catch-all stays independent) ----
def _bad_task_tables() -> list[dict]:
    good = build_table([], {"from": "2026-11-30T00:00:00Z", "to": "2026-12-07T00:00:00Z"})
    no_summary = {k: v for k, v in good.items() if k != "summary"}
    return [
        dict(good, window=[1]),
        dict(good, window=None),
        dict(good, window={"iso_week": "2026-W49"}),
        dict(good, summary=None),
        no_summary,
        dict(good, rows="nope"),
        dict(good, rows=[{"ticket": "acme/a#1"}]),
    ]


def test_lb_task_table_shape_validator_rejects_rows_and_summary_independently(tmp_path: Path):
    # No rendering involved: if the row/summary checks in _valid_task_table_shape are
    # removed, these assertions go red even though render_md has its own catch-all.
    for doc in _bad_task_tables():
        assert _valid_task_table_shape(doc) is not None, doc
        p = tmp_path / "task-table.json"
        _write_json(p, doc)
        with pytest.raises(ToolError) as exc:
            load_task_table(str(p))
        assert exc.value.code == "bad_task_table", doc


def test_lb_render_catch_all_is_separate_from_the_shape_validator():
    from mcqreport.arch_weekly import _render_task_table_section

    report = build_arch_weekly([], [], parse_iso_week("2026-W49"))
    with pytest.raises(ToolError) as exc:
        _render_task_table_section({"window": {}, "summary": {}, "rows": [{"ticket": "x"}]}, report["window"])
    assert exc.value.code == "bad_task_table"


# ---- L-c: the previous-week missing_artifact rule has a single implementation point ----
def test_lc_prev_missing_artifact_rule_is_shared():
    assert _prev_row_is_absent(None) is True
    assert _prev_row_is_absent({"status": "missing_artifact"}) is True
    assert _prev_row_is_absent({"status": "ok", "score": 80.0}) is False
    assert _prev_row_is_absent({"status": "invalid_artifact", "score": None}) is False

    rows = _prev_rows_by_repo(
        {
            "repos": [
                {"repo": "acme/gone", "status": "missing_artifact", "score": None, "provenance": None},
                {"repo": "acme/here", "status": "ok", "score": 80.0, "provenance": None},
            ]
        }
    )
    assert "acme/gone" not in rows
    assert "acme/here" in rows

    # Both call sites of the shared rule: _prev_rows_by_repo above and compute_delta here.
    _, _, status, reasons = compute_delta(
        {"score": 80.0, "provenance": {"formula_version": "arch-score-v1"}},
        {"status": "missing_artifact", "score": None, "provenance": None},
    )
    assert (status, reasons) == ("missing_prev_week", [])
    _, _, status2, reasons2 = compute_delta(
        {"score": None, "provenance": None},
        {"status": "missing_artifact", "score": None, "provenance": None},
    )
    assert (status2, reasons2) == ("not_comparable", ["curr_score_null"])


# ---- L-d: whole-file non-JSON (or unreadable) --prev/--task-table use their own codes ----
def test_ld_prev_and_task_table_bad_files_use_specific_error_codes(tmp_path: Path):
    repos_p = _write_repos(tmp_path / "repos.json", ["acme/a"])
    art_dir = _write_manifest(tmp_path / "arts", [])
    out_p = tmp_path / "out.json"
    md_p = tmp_path / "out.md"
    bad = tmp_path / "bad.json"
    bad.write_text("{not json\n", encoding="utf-8")
    missing = tmp_path / "nope.json"

    for path in (bad, missing):
        rc, _, err = _run_cli(
            ["arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir), "--out", str(out_p), "--prev", str(path)]
        )
        assert rc == 2, (path, err)
        lines = err.strip().splitlines()
        assert len(lines) == 1, err
        assert "bad_prev_report" in lines[0]
        assert "Traceback" not in err

        rc, _, err = _run_cli(
            [
                "arch-weekly", "--repos", str(repos_p), "--week", "2026-W49", "--artifacts", str(art_dir),
                "--out", str(out_p), "--md", str(md_p), "--task-table", str(path),
            ]
        )
        assert rc == 2, (path, err)
        lines = err.strip().splitlines()
        assert len(lines) == 1, err
        assert "bad_task_table" in lines[0]
        assert "Traceback" not in err
