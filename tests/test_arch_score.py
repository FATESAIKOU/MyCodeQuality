"""Tests for src/qmetrics/arch_score.py and CLI/repo integration (§3, §4, §5)."""

from __future__ import annotations

import json
import subprocess
import sys

from qmetrics import REPO_SCHEMA_VERSION, arch_score
from qmetrics.cohesion import ModuleCohesion, UnitCohesion


def _run_repo(repo_path, *args):
    cmd = [sys.executable, "-m", "qmetrics", "repo", "--repo", str(repo_path), *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _mod(module: str, path: str, *, in_cycle: bool = False, fan_in: int = 0, fan_out: int = 0):
    return {
        "module": module,
        "path": path,
        "in_cycle": in_cycle,
        "fan_in": fan_in,
        "fan_out": fan_out,
    }


def _coh(module_cohesion: float | None, lcom4_max: int | None = None, weight: int = 2) -> ModuleCohesion:
    return ModuleCohesion(
        units=(UnitCohesion(name="m", kind="module", lineno=1, node_count=weight, lcom4=lcom4_max, cohesion=module_cohesion),),
        module_cohesion=module_cohesion,
        lcom4_max=lcom4_max,
        weight=weight,
    )


def test_s3_1_and_s5_2_hand_calculated_composite_and_module_score():
    """§3.1, §4.1, §5.2: exact hand-calculated top-level and module scores."""
    assert arch_score.SCORE_FORMULA_VERSION == "arch-score-v1"

    # Module 1: god_module -> cohesion=40.0, in_cycle=True, fan_out=9, cog_units=10, complex=2 => 39.50
    # We also add a second module so overall components match §5.2's 78.50:
    # Let's test compute_arch_score directly for exact §4.1 module score 39.50
    res = arch_score.compute_arch_score(
        applicable=True,
        src_failures=[],
        arch={"modules": 2, "modules_in_cycles": 1},
        module_details={
            "pkg.god_module": _mod("pkg.god_module", "src/pkg/god_module.py", in_cycle=True, fan_in=2, fan_out=9),
            "pkg.clean": _mod("pkg.clean", "src/pkg/clean.py", in_cycle=False, fan_in=1, fan_out=0),
        },
        cohesion_by_path={
            "src/pkg/god_module.py": _coh(0.40, lcom4_max=3, weight=2),
            "src/pkg/clean.py": _coh(1.0, lcom4_max=1, weight=2),
        },
        cog_units_by_path={"src/pkg/god_module.py": 10, "src/pkg/clean.py": 10},
        complex_functions_by_path={"src/pkg/god_module.py": 2, "src/pkg/clean.py": 0},
        functions_by_path={"src/pkg/god_module.py": 10, "src/pkg/clean.py": 10},
        total_cog_units=20,
        total_complex_functions=2,
        top_n=5,
    )
    assert res["formula_version"] == "arch-score-v1"
    assert res["components"] == {
        "cohesion": 70.0,
        "cycle": 50.0,
        "coupling": 68.75,
        "complexity": 90.0,
    }
    assert res["score"] == 69.75
    assert len(res["worst_modules"]) == 1
    gm = res["worst_modules"][0]
    assert gm["module"] == "pkg.god_module"
    assert gm["raw_score"] == 39.5
    assert gm["score"] == 39.5
    assert gm["cohesion"] == 40.0
    assert gm["lcom4_max"] == 3
    assert gm["reasons"] == ["complex_functions", "high_fan_out", "in_cycle", "low_cohesion"]


def test_s3_3_fail_closed_guards():
    """§3.3: fail-closed when applicable=False, src_failures non-empty, or arch.modules==0."""
    for kwargs in [
        {"applicable": False, "src_failures": [], "arch": {"modules": 1, "modules_in_cycles": 0}},
        {"applicable": True, "src_failures": [{"file": "src/a.py", "scope": "src"}], "arch": {"modules": 1, "modules_in_cycles": 0}},
        {"applicable": True, "src_failures": [], "arch": {"modules": 0, "modules_in_cycles": 0}},
    ]:
        res = arch_score.compute_arch_score(
            **kwargs,
            module_details={},
            cohesion_by_path={},
            cog_units_by_path={},
            complex_functions_by_path={},
            functions_by_path={},
            total_cog_units=0,
            total_complex_functions=0,
        )
        assert res["raw_score"] is None
        assert res["score"] is None
        assert res["components"] == {"cohesion": None, "cycle": None, "coupling": None, "complexity": None}
        assert res["weights"] == {"cohesion": 0.0, "cycle": 0.0, "coupling": 0.0, "complexity": 0.0}
        assert res["worst_modules"] == []


def test_s3_3_null_renormalization():
    """§3.3: null dimensions are excluded and remaining weights renormalized."""
    # cohesion=None (no measurable cohesion units), complexity=None (cog_units=0)
    # cycle=100.0, coupling=100.0 -> weights should be 0.5 each
    res = arch_score.compute_arch_score(
        applicable=True,
        src_failures=[],
        arch={"modules": 1, "modules_in_cycles": 0},
        module_details={"a": _mod("a", "src/a.py", in_cycle=False, fan_out=0)},
        cohesion_by_path={"src/a.py": _coh(None, None, weight=0)},
        cog_units_by_path={"src/a.py": 0},
        complex_functions_by_path={"src/a.py": 0},
        functions_by_path={"src/a.py": 0},
        total_cog_units=0,
        total_complex_functions=0,
    )
    assert res["components"] == {"cohesion": None, "cycle": 100.0, "coupling": 100.0, "complexity": None}
    assert res["weights"] == {"cohesion": 0.0, "cycle": 0.5, "coupling": 0.5, "complexity": 0.0}
    assert res["score"] == 100.0

    # cohesion=None only -> remaining 0.2/0.6 = 0.3333 each
    res2 = arch_score.compute_arch_score(
        applicable=True,
        src_failures=[],
        arch={"modules": 1, "modules_in_cycles": 0},
        module_details={"a": _mod("a", "src/a.py", in_cycle=False, fan_out=0)},
        cohesion_by_path={"src/a.py": _coh(None, None, weight=0)},
        cog_units_by_path={"src/a.py": 2},
        complex_functions_by_path={"src/a.py": 1},
        functions_by_path={"src/a.py": 2},
        total_cog_units=2,
        total_complex_functions=1,
    )
    assert res2["weights"] == {"cohesion": 0.0, "cycle": 0.3333, "coupling": 0.3333, "complexity": 0.3333}
    assert res2["score"] == 83.33


def test_s4_3_filtering_sorting_and_truncation():
    """§4.3: raw_score < 100.0 filter, 5-key sort order, and top_n truncation."""
    mods = {
        "m1": _mod("m1", "src/m1.py", in_cycle=False, fan_out=5, fan_in=0),
        "m2": _mod("m2", "src/m2.py", in_cycle=True, fan_out=0, fan_in=0),
        "m3": _mod("m3", "src/m3.py", in_cycle=False, fan_out=6, fan_in=0),
        "m4": _mod("m4", "src/m4.py", in_cycle=False, fan_out=5, fan_in=0),
        "m_perfect": _mod("m_perfect", "src/m_perfect.py", in_cycle=False, fan_out=4, fan_in=0),
    }
    cohs = {m["path"]: _coh(1.0, 1, 2) for m in mods.values()}
    # m2: in_cycle=True -> raw=80.0
    # m3: fan_out=6 -> m_coupling=75.0 -> raw=95.0
    # m1 & m4: fan_out=5 -> m_coupling=87.5 -> raw=97.5, tie-broken by path ASC (m1 < m4)
    # m_perfect: raw=100.0 -> filtered out
    res = arch_score.compute_arch_score(
        applicable=True,
        src_failures=[],
        arch={"modules": 5, "modules_in_cycles": 1},
        module_details=mods,
        cohesion_by_path=cohs,
        cog_units_by_path={m["path"]: 0 for m in mods.values()},
        complex_functions_by_path={m["path"]: 0 for m in mods.values()},
        functions_by_path={m["path"]: 0 for m in mods.values()},
        total_cog_units=0,
        total_complex_functions=0,
        top_n=3,
    )
    assert [w["module"] for w in res["worst_modules"]] == ["m2", "m3", "m1"]

    res_zero = arch_score.compute_arch_score(
        applicable=True,
        src_failures=[],
        arch={"modules": 5, "modules_in_cycles": 1},
        module_details=mods,
        cohesion_by_path=cohs,
        cog_units_by_path={m["path"]: 0 for m in mods.values()},
        complex_functions_by_path={m["path"]: 0 for m in mods.values()},
        functions_by_path={m["path"]: 0 for m in mods.values()},
        total_cog_units=0,
        total_complex_functions=0,
        top_n=0,
    )
    assert res_zero["worst_modules"] == []


def test_s5_cli_repo_json_and_summary_and_tests_failure_nonblocking(make_repo):
    """§5.1, §5.2, §3.3 (M8): CLI JSON, text summary, --top-modules, and tests_failures non-blocking."""
    r = make_repo()
    r.commit({
        "src/a.py": "def f1():\n    return 1\n\ndef f2():\n    return 2\n",
        "tests/test_bad.py": "def broken(:\n",
    })
    res_json = _run_repo(r.path, "--json", "--top-modules", "1")
    assert res_json.returncode == 0, res_json.stderr
    data = json.loads(res_json.stdout)
    assert data["schema_version"] == REPO_SCHEMA_VERSION == 1
    assert data["arch_score"]["formula_version"] == "arch-score-v1"
    assert data["arch_score"]["score"] is not None
    assert len(data["arch_score"]["worst_modules"]) == 1

    res_txt = _run_repo(r.path)
    assert res_txt.returncode == 0, res_txt.stderr
    assert "arch_score: " in res_txt.stdout
    assert "worst_modules (top 1):" in res_txt.stdout

    res_bad = _run_repo(r.path, "--top-modules", "-1")
    assert res_bad.returncode == 2


def test_s4_1_null_cohesion_not_penalized():
    """§4.1: module_cohesion=None (e.g. empty __init__.py) gets m_cohesion=100.0 and is not in worst_modules."""
    res = arch_score.compute_arch_score(
        applicable=True,
        src_failures=[],
        arch={"modules": 1, "modules_in_cycles": 0},
        module_details={"pkg": _mod("pkg", "src/pkg/__init__.py", in_cycle=False, fan_in=0, fan_out=0)},
        cohesion_by_path={"src/pkg/__init__.py": _coh(None, lcom4_max=None, weight=0)},
        cog_units_by_path={"src/pkg/__init__.py": 0},
        complex_functions_by_path={"src/pkg/__init__.py": 0},
        functions_by_path={"src/pkg/__init__.py": 0},
        total_cog_units=0,
        total_complex_functions=0,
        top_n=5,
    )
    assert res["worst_modules"] == []


def test_s4_3_five_key_tie_breaking():
    """§4.3: 5-key sort (raw ASC, in_cycle DESC, fan_out DESC, complex DESC, path ASC)."""
    mods = {
        "m_cycle": _mod("m_cycle", "src/z_cycle.py", in_cycle=True, fan_in=0, fan_out=0),
        "m_fan_hi": _mod("m_fan_hi", "src/y_fan.py", in_cycle=False, fan_in=0, fan_out=12),
        "m_comp_hi": _mod("m_comp_hi", "src/x_comp_hi.py", in_cycle=False, fan_in=0, fan_out=4),
        "m_comp_lo_b": _mod("m_comp_lo_b", "src/b_comp_lo.py", in_cycle=False, fan_in=0, fan_out=4),
        "m_comp_lo_a": _mod("m_comp_lo_a", "src/a_comp_lo.py", in_cycle=False, fan_in=0, fan_out=4),
    }
    cohs = {m["path"]: _coh(1.0, lcom4_max=1, weight=1) for m in mods.values()}
    cog = {
        "src/z_cycle.py": 0,
        "src/y_fan.py": 0,
        "src/x_comp_hi.py": 10,
        "src/b_comp_lo.py": 5,
        "src/a_comp_lo.py": 5,
    }
    comp = {
        "src/z_cycle.py": 0,
        "src/y_fan.py": 0,
        "src/x_comp_hi.py": 10,
        "src/b_comp_lo.py": 5,
        "src/a_comp_lo.py": 5,
    }
    res = arch_score.compute_arch_score(
        applicable=True,
        src_failures=[],
        arch={"modules": 5, "modules_in_cycles": 1},
        module_details=mods,
        cohesion_by_path=cohs,
        cog_units_by_path=cog,
        complex_functions_by_path=comp,
        functions_by_path=cog,
        total_cog_units=20,
        total_complex_functions=20,
        top_n=5,
    )
    assert [w["module"] for w in res["worst_modules"]] == [
        "m_cycle",
        "m_fan_hi",
        "m_comp_hi",
        "m_comp_lo_a",
        "m_comp_lo_b",
    ]


def test_s4_3_unrounded_filter_threshold():
    """§4.3: raw_score_m=99.996 < 100.0 is included in worst_modules even though rounded score is 100.0."""
    res = arch_score.compute_arch_score(
        applicable=True,
        src_failures=[],
        arch={"modules": 1, "modules_in_cycles": 0},
        module_details={"m": _mod("m", "src/m.py", in_cycle=False, fan_in=0, fan_out=0)},
        cohesion_by_path={"src/m.py": _coh(1.0, lcom4_max=1, weight=1)},
        cog_units_by_path={"src/m.py": 10000},
        complex_functions_by_path={"src/m.py": 2},
        functions_by_path={"src/m.py": 10000},
        total_cog_units=10000,
        total_complex_functions=2,
        top_n=5,
    )
    assert len(res["worst_modules"]) == 1
    assert res["worst_modules"][0]["score"] == 100.0
    assert res["worst_modules"][0]["raw_score"] < 100.0


def test_round_half_up_used_in_arch_score():
    """§3.1: ROUND_HALF_UP (not banker's rounding) is used for 99.985 -> 99.99."""
    res = arch_score.compute_arch_score(
        applicable=True,
        src_failures=[],
        arch={"modules": 1, "modules_in_cycles": 0},
        module_details={"m": _mod("m", "src/m.py", in_cycle=False, fan_in=0, fan_out=0)},
        cohesion_by_path={"src/m.py": _coh(1.0, lcom4_max=1, weight=1)},
        cog_units_by_path={"src/m.py": 4000},
        complex_functions_by_path={"src/m.py": 3},
        functions_by_path={"src/m.py": 4000},
        total_cog_units=4000,
        total_complex_functions=3,
        top_n=5,
    )
    assert res["worst_modules"][0]["score"] == 99.99
