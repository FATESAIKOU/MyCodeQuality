"""Shared synthetic fixture for the single-target golden (#174 C-7).

Used by tests/test_arch_weekly_v2.py and by the one-time generator that wrote
tests/golden/*.json from the v1 implementation. Deliberately imports nothing from
mcqreport.arch_weekly, so the generator can run it against the v1 source.

Golden freeze rule: tests/golden/arch_weekly_v1_*.json is the C-7 frozen baseline
(single-target equivalence with v1). Update it only when the single-target semantics
are deliberately changed (giving up equivalence), and the updater must get PM approval.
Ordinary v2 field additions must not touch the golden files.
"""

import json
from pathlib import Path

from mcqreport.index import build_index
from mcqreport.names import code_name

SHA40_A = "1111111111111111111111111111111111111111"
SHA40_B = "2222222222222222222222222222222222222222"
REV40 = "abcdef1234567890abcdef1234567890abcdef12"
TARGET = "main"
REPOS = ["acme/a", "acme/b", "acme/c", "acme/d", "acme/e"]
W48_COMMIT = "2026-11-25T10:00:00Z"
W49_COMMIT = "2026-12-02T10:00:00Z"


def _write_json(path: Path, obj) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, sort_keys=True, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


def make_qmetrics(score, raw_score=None, worst_modules=None) -> dict:
    return {
        "kind": "qmetrics-repo",
        "schema_version": 1,
        "applicable": True,
        "parse_failures": [],
        "arch_score": {
            "formula_version": "arch-score-v1",
            "score": score,
            "raw_score": (score if raw_score is None else raw_score) if score is not None else None,
            "components": (
                {"cohesion": 82.5, "cycle": 100.0, "coupling": 62.5, "complexity": 65.0} if score is not None else None
            ),
            "weights": (
                {"cohesion": 0.4, "cycle": 0.2, "coupling": 0.2, "complexity": 0.2}
                if score is not None
                else {"cohesion": 0.0, "cycle": 0.0, "coupling": 0.0, "complexity": 0.0}
            ),
            "worst_modules": worst_modules or [],
        },
    }


def write_artifact(art_dir: Path, rel_dir: str, repo: str, target: str, committed_at: str, qm: dict, ref: str = SHA40_A) -> dict:
    """Write one code artifact whose name target and index target agree; return its manifest entry."""
    sub = art_dir / rel_dir
    qm_path = sub / "qmetrics-repo.json"
    _write_json(qm_path, qm)
    idx = build_index(
        "code",
        repo=repo,
        qmetrics_ref=ref,
        python_version="3.12",
        file_paths=[str(qm_path)],
        rev=REV40,
        target=target,
    )
    _write_json(sub / "index.json", idx)
    created_at = committed_at[:-3] + "05Z"
    return {
        "repo": repo,
        "artifact_name": code_name(repo, target, committed_at, REV40),
        "committed_at": committed_at,
        "artifact_created_at": created_at,
        "path": rel_dir,
    }


def write_scenario(root: Path, week: str, target: str = TARGET) -> tuple[Path, Path]:
    """Write repos.json and an artifacts dir for one week of the single-target scenario.

    W48 (prev week): a=70, b=75, d=70, e=70.
    W49 (current):   a=80 (+10 comparable), b missing (repo-level), c=60 (new, missing_prev_week),
                     d=None (no_modules, keeps prev 70), e=70 with another qmetrics_ref (not_comparable).
    """
    repos_p = root / "repos.json"
    _write_json(repos_p, {"kind": "mcq-weekly-repos", "schema_version": 1, "repos": REPOS})
    art_dir = root / "arts"
    entries: list[dict] = []
    if week == "2026-W48":
        commit = W48_COMMIT
        entries.append(write_artifact(art_dir, "a-w48", "acme/a", target, commit, make_qmetrics(70.0)))
        entries.append(write_artifact(art_dir, "b-w48", "acme/b", target, commit, make_qmetrics(75.0)))
        entries.append(write_artifact(art_dir, "d-w48", "acme/d", target, commit, make_qmetrics(70.0)))
        entries.append(write_artifact(art_dir, "e-w48", "acme/e", target, commit, make_qmetrics(70.0)))
    elif week == "2026-W49":
        commit = W49_COMMIT
        worst = [{"path": "m.py", "score": 60.0, "reasons": ["lcom4"], "lcom4_max": 3, "fan_out": 2, "complex_functions": 1}]
        entries.append(write_artifact(art_dir, "a-w49", "acme/a", target, commit, make_qmetrics(80.0, worst_modules=worst)))
        entries.append(write_artifact(art_dir, "c-w49", "acme/c", target, commit, make_qmetrics(60.0)))
        entries.append(write_artifact(art_dir, "d-w49", "acme/d", target, commit, make_qmetrics(None)))
        entries.append(write_artifact(art_dir, "e-w49", "acme/e", target, commit, make_qmetrics(70.0), ref=SHA40_B))
    else:
        raise ValueError(week)
    _write_json(art_dir / "artifacts.json", {"kind": "mcq-code-artifacts", "schema_version": 1, "artifacts": entries})
    return repos_p, art_dir
