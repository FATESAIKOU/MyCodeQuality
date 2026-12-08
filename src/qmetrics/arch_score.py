"""Deterministic architecture health score (arch-score-v1) and worst_modules."""

from __future__ import annotations

from typing import Any

from qmetrics.cohesion import ModuleCohesion, round_half_up

SCORE_FORMULA_VERSION = "arch-score-v1"
FAN_OUT_OK = 4
FAN_OUT_CAP = 12
LOW_COHESION_THRESHOLD = 0.7

NOMINAL_WEIGHTS: dict[str, float] = {
    "cohesion": 0.40,
    "cycle": 0.20,
    "coupling": 0.20,
    "complexity": 0.20,
}


def null_result() -> dict[str, Any]:
    """Return the fail-closed arch_score payload when score cannot be computed."""
    return {
        "formula_version": SCORE_FORMULA_VERSION,
        "raw_score": None,
        "score": None,
        "components": {
            "cohesion": None,
            "cycle": None,
            "coupling": None,
            "complexity": None,
        },
        "weights": {
            "cohesion": 0.0,
            "cycle": 0.0,
            "coupling": 0.0,
            "complexity": 0.0,
        },
        "worst_modules": [],
    }


def _coupling_factor(fan_out: int) -> float:
    """Compute per-module coupling factor in [0.0, 1.0]."""
    return max(0.0, 1.0 - max(0, fan_out - FAN_OUT_OK) / (FAN_OUT_CAP - FAN_OUT_OK))


def _module_reasons(
    module_cohesion: float | None,
    in_cycle: bool,
    fan_out: int,
    complex_functions: int,
) -> list[str]:
    """Return alphabetically sorted reason tags for a module."""
    reasons: list[str] = []
    if complex_functions > 0:
        reasons.append("complex_functions")
    if fan_out > FAN_OUT_OK:
        reasons.append("high_fan_out")
    if in_cycle:
        reasons.append("in_cycle")
    if module_cohesion is not None and module_cohesion < LOW_COHESION_THRESHOLD:
        reasons.append("low_cohesion")
    return sorted(reasons)


def _build_worst_modules(
    sorted_modules: list[dict[str, Any]],
    cohesion_by_path: dict[str, Any],
    cog_units_by_path: dict[str, int],
    complex_functions_by_path: dict[str, int],
    functions_by_path: dict[str, int],
    top_n: int,
) -> list[dict[str, Any]]:
    worst_candidates: list[dict[str, Any]] = []
    for m in sorted_modules:
        path = m["path"]
        coh = cohesion_by_path[path]
        m_cohesion = (
            100.0 * coh.module_cohesion if coh.module_cohesion is not None else 100.0
        )
        m_cycle = 0.0 if m["in_cycle"] else 100.0
        m_coupling = 100.0 * _coupling_factor(m["fan_out"])
        cog_u = cog_units_by_path.get(path, 0)
        comp_f = complex_functions_by_path.get(path, 0)
        m_complexity = 100.0 * (1.0 - comp_f / cog_u) if cog_u > 0 else 100.0

        raw_score_m = (
            NOMINAL_WEIGHTS["cohesion"] * m_cohesion
            + NOMINAL_WEIGHTS["cycle"] * m_cycle
            + NOMINAL_WEIGHTS["coupling"] * m_coupling
            + NOMINAL_WEIGHTS["complexity"] * m_complexity
        )
        if raw_score_m < 100.0:
            worst_candidates.append(
                {
                    "module": m["module"],
                    "path": path,
                    "raw_score": raw_score_m,
                    "score": round_half_up(raw_score_m, 2),
                    "cohesion": (
                        round_half_up(100.0 * coh.module_cohesion, 2)
                        if coh.module_cohesion is not None
                        else None
                    ),
                    "lcom4_max": coh.lcom4_max,
                    "in_cycle": m["in_cycle"],
                    "fan_in": m["fan_in"],
                    "fan_out": m["fan_out"],
                    "complex_functions": comp_f,
                    "functions": functions_by_path.get(path, 0),
                    "reasons": _module_reasons(
                        coh.module_cohesion, m["in_cycle"], m["fan_out"], comp_f
                    ),
                }
            )

    worst_candidates.sort(
        key=lambda c: (
            c["raw_score"],
            not c["in_cycle"],
            -c["fan_out"],
            -c["complex_functions"],
            c["path"],
        )
    )
    return worst_candidates[:top_n] if top_n > 0 else []


def compute_arch_score(
    *,
    applicable: bool,
    src_failures: list[Any],
    arch: dict[str, Any],
    module_details: dict[str, dict[str, Any]],
    cohesion_by_path: dict[str, ModuleCohesion],
    cog_units_by_path: dict[str, int],
    complex_functions_by_path: dict[str, int],
    functions_by_path: dict[str, int],
    total_cog_units: int,
    total_complex_functions: int,
    top_n: int = 5,
) -> dict[str, Any]:
    """Compute arch-score-v1 composite score, components, weights, and worst_modules."""
    if not applicable or src_failures or arch["modules"] == 0:
        return null_result()

    sorted_modules = sorted(module_details.values(), key=lambda m: m["path"])

    coh_weighted_sum = 0.0
    coh_total_weight = 0
    for m in sorted_modules:
        coh = cohesion_by_path[m["path"]]
        if coh.module_cohesion is not None:
            coh_weighted_sum += coh.weight * coh.module_cohesion
            coh_total_weight += coh.weight

    raw_cohesion = (
        100.0 * (coh_weighted_sum / coh_total_weight)
        if coh_total_weight > 0
        else None
    )
    raw_cycle = 100.0 * (1.0 - arch["modules_in_cycles"] / arch["modules"])
    raw_coupling = 100.0 * (
        sum(_coupling_factor(m["fan_out"]) for m in sorted_modules) / len(sorted_modules)
    )
    raw_complexity = (
        100.0 * (1.0 - total_complex_functions / total_cog_units)
        if total_cog_units > 0
        else None
    )

    raw_components: dict[str, float | None] = {
        "cohesion": raw_cohesion,
        "cycle": raw_cycle,
        "coupling": raw_coupling,
        "complexity": raw_complexity,
    }

    valid_dims = [d for d in NOMINAL_WEIGHTS if raw_components[d] is not None]
    if not valid_dims:
        return null_result()

    w_sum = sum(NOMINAL_WEIGHTS[d] for d in valid_dims)
    w_eff = {
        d: (NOMINAL_WEIGHTS[d] / w_sum if d in valid_dims else 0.0)
        for d in NOMINAL_WEIGHTS
    }
    raw_score = sum(w_eff[d] * float(raw_components[d]) for d in valid_dims)

    worst_modules = _build_worst_modules(
        sorted_modules,
        cohesion_by_path,
        cog_units_by_path,
        complex_functions_by_path,
        functions_by_path,
        top_n,
    )

    return {
        "formula_version": SCORE_FORMULA_VERSION,
        "raw_score": raw_score,
        "score": round_half_up(raw_score, 2),
        "components": {
            d: (
                round_half_up(float(raw_components[d]), 2)
                if raw_components[d] is not None
                else None
            )
            for d in NOMINAL_WEIGHTS
        },
        "weights": {d: round_half_up(w_eff[d], 4) for d in NOMINAL_WEIGHTS},
        "worst_modules": worst_modules,
    }
