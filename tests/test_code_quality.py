"""#156 PR-1: qmetrics.code_quality unit tests (contracts C-1 … C-5) and the taskquality import boundary.

Reports are synthetic qmetrics-repo shapes built here; nothing reads a repository.
Constants are synthetic too (the frozen sL/sA come from the acceptance run, not from this file).
"""

import ast
from pathlib import Path

import pytest

from qmetrics import code_quality as cq
from qmetrics.code_quality import combine, legacy_quality, arch_quality, pr_delta

SRC = Path(__file__).resolve().parent.parent / "src"

CONSTANTS = {
    "scales": {"legacy": 0.3, "arch": 0.8},
    "scale_floors": {"legacy": 0.05, "arch": 0.10},
    "weights": {"legacy": 0.5, "arch": 0.5},
    "k": 1,
}


def _report(ratios=None, score=80.0, tool="0.16.2", schema=1, formula=cq.ARCH_VERSION, applicable=True,
            counts=True):
    """A synthetic qmetrics-repo report. Default ratios are all 1/10, so legacy = 90."""
    if ratios is None:
        ratios = {k: {"num": 1, "den": 10} for k in cq.LEGACY_RATIO_KEYS}
    return {
        "applicable": applicable,
        "tool_version": tool,
        "schema_version": schema,
        "counts": {"long_files": 0} if counts else None,
        "ratios": ratios if counts else None,
        "arch_score": {"formula_version": formula, "score": score},
    }


def _pr(legacy=None, arch=None, status="ok", legacy_reason=None, arch_reason=None):
    """A per-PR delta dict as pr_delta returns it."""
    return {
        "status": status,
        "legacy_delta": legacy,
        "arch_delta": arch,
        "legacy_reason": legacy_reason,
        "arch_reason": arch_reason,
    }


# ---- C-1 legacy_quality ----

def test_c1_legacy_is_100_times_one_minus_mean_of_ratios():
    ratios = {k: {"num": 1, "den": 4} for k in cq.LEGACY_RATIO_KEYS}
    ratios["dup_lines"] = {"num": 3, "den": 4}  # mean = (5*0.25 + 0.75)/6 = 0.3333…
    assert legacy_quality(_report(ratios=ratios)) == pytest.approx(100 * (1 - (5 * 0.25 + 0.75) / 6))


def test_c1_den_zero_items_are_not_counted():
    # One item with den 0 must drop out of the mean, not count as a ratio of 0.
    ratios = {k: {"num": 1, "den": 2} for k in cq.LEGACY_RATIO_KEYS}
    ratios["long_files"] = {"num": 0, "den": 0}
    assert legacy_quality(_report(ratios=ratios)) == pytest.approx(50.0)


def test_c1_null_ratio_items_are_not_counted():
    ratios = {k: {"num": 1, "den": 2} for k in cq.LEGACY_RATIO_KEYS}
    ratios["long_files"] = None
    assert legacy_quality(_report(ratios=ratios)) == pytest.approx(50.0)


def test_c1_all_items_unusable_is_none():
    ratios = {k: None for k in cq.LEGACY_RATIO_KEYS}
    assert legacy_quality(_report(ratios=ratios)) is None


def test_c1_null_counts_or_ratios_is_none():
    assert legacy_quality(_report(counts=False)) is None
    assert legacy_quality(_report(applicable=False, counts=False)) is None


def test_c1_null_counts_alone_is_none_even_with_ratios():
    report = _report()
    report["counts"] = None
    assert legacy_quality(report) is None


def test_c1_result_is_clamped_to_0_100():
    ratios = {k: {"num": 3, "den": 2} for k in cq.LEGACY_RATIO_KEYS}  # ratio 1.5 (num > den, bad input)
    assert legacy_quality(_report(ratios=ratios)) == 0.0


# ---- C-2 arch_quality ----

def test_c2_arch_quality_returns_the_score():
    assert arch_quality(_report(score=71.5)) == 71.5


def test_c2_null_score_is_none_not_zero():
    assert arch_quality(_report(score=None)) is None


# ---- C-11, C-12 (#118) formula guard: both points must carry the collector's arch formula ----

@pytest.mark.parametrize("formula", ["arch-score-v1", "arch-score-v3"])
def test_c11_both_points_on_a_foreign_formula_are_not_comparable(formula):
    out = pr_delta(_report(formula=formula), _report(formula=formula))
    assert out["status"] == "not_comparable"
    assert out["legacy_delta"] == pytest.approx(0.0)
    assert out["arch_delta"] is None
    assert out["legacy_reason"] is None and out["arch_reason"] == "not_comparable"
    assert out["tool_version"] == "0.16.2"


def test_c12_both_points_on_the_current_formula_are_ok():
    out = pr_delta(_report(score=70.0), _report(score=75.0))
    assert out["status"] == "ok"
    assert out["arch_delta"] == pytest.approx(5.0)


def test_c12_both_points_without_arch_score_behave_as_before():
    before, after = _report(), _report()
    del before["arch_score"], after["arch_score"]
    out = pr_delta(before, after)
    assert out["status"] == "no_modules"  # the same reason as before #118: arch is missing, not a formula mismatch
    assert out["arch_delta"] is None and out["arch_reason"] == "no_modules"
    assert out["tool_version"] == "0.16.2"


def test_foreign_formula_judges_only_named_versions():
    assert cq.foreign_formula(_report(formula="arch-score-v1")) is True
    assert cq.foreign_formula(_report(formula=cq.ARCH_VERSION)) is False
    no_formula = _report()
    no_formula["arch_score"] = {"score": 80.0}
    assert cq.foreign_formula(no_formula) is False
    assert cq.foreign_formula({}) is False


# ---- C-3 pr_delta ----

@pytest.mark.parametrize("field, other", [
    ("tool", {"tool": "0.13.0"}),
    ("schema", {"schema": 2}),
])
def test_c3_version_mismatch_is_not_comparable(field, other):
    before = _report()
    after = _report(**other)
    out = pr_delta(before, after)
    assert out["status"] == "not_comparable"
    assert out["legacy_delta"] is None and out["arch_delta"] is None
    assert out["tool_version"] is None


def test_c3_formula_only_mismatch_keeps_legacy_delta():
    out = pr_delta(_report(), _report(formula="arch-score-v1"))
    assert out["status"] == "not_comparable"
    assert out["legacy_delta"] == pytest.approx(0.0)
    assert out["arch_delta"] is None
    assert out["legacy_reason"] is None and out["arch_reason"] == "not_comparable"
    assert out["tool_version"] == "0.16.2"


def test_c3_comparable_pair_gives_after_minus_before():
    before = _report(score=70.0)
    after = _report(ratios={k: {"num": 2, "den": 10} for k in cq.LEGACY_RATIO_KEYS}, score=75.0)
    out = pr_delta(before, after)
    assert out["status"] == "ok"
    assert out["legacy_delta"] == pytest.approx(-10.0)
    assert out["arch_delta"] == pytest.approx(5.0)
    assert out["tool_version"] == "0.16.2"


def test_c3_missing_arch_gives_arch_delta_none_with_reason():
    before = _report(score=None)
    after = _report()
    out = pr_delta(before, after)
    assert out["arch_delta"] is None
    assert out["arch_reason"] == "no_modules"
    assert out["legacy_delta"] == pytest.approx(0.0)
    assert out["status"] == "no_modules"


def test_c3_src_failures_reason_for_both_dimensions():
    out = pr_delta(_report(), _report(counts=False, score=None))
    assert out["legacy_delta"] is None and out["arch_delta"] is None
    assert out["legacy_reason"] == "src_failures"
    assert out["arch_reason"] == "src_failures"


def test_c3_not_applicable_reason():
    out = pr_delta(_report(), _report(applicable=False, counts=False, score=None))
    assert out["arch_reason"] == "not_applicable"


# ---- C-4 combine (F3, k=1, no clamp) ----

def test_c4_effective_scale_is_max_of_frozen_and_floor():
    assert cq.effective_scales(CONSTANTS) == {"legacy": 0.3, "arch": 0.8}
    low = {**CONSTANTS, "scales": {"legacy": 0.01, "arch": 0.0}}
    assert cq.effective_scales(low) == {"legacy": 0.05, "arch": 0.10}


def test_c4_frozen_zero_uses_floor_not_zero_division():
    constants = {**CONSTANTS, "scales": {"legacy": 0.0, "arch": 0.0}}
    out = combine([_pr(legacy=0.1, arch=0.1)], constants)
    assert out["status"] == "ok"
    assert out["code_quality"]["delta"] == pytest.approx(0.5 * 0.1 / 0.05 + 0.5 * 0.1 / 0.10)


@pytest.mark.parametrize("bad", [
    {"scale_floors": {"legacy": 0.0, "arch": 0.1}},
    {"scale_floors": {"legacy": 0.05, "arch": -0.1}},
    {"scales": {"legacy": -0.3, "arch": 0.8}},
    {"scales": {"legacy": float("nan"), "arch": 0.8}},
    {"scales": {"legacy": 0.3, "arch": float("inf")}},
    {"scale_floors": {"legacy": float("nan"), "arch": 0.1}},
])
def test_c4_bad_constants_are_rejected(bad):
    with pytest.raises(ValueError):
        combine([_pr(legacy=1.0, arch=1.0)], {**CONSTANTS, **bad})


def test_c4_weights_must_sum_to_one():
    with pytest.raises(ValueError):
        combine([_pr(legacy=1.0, arch=1.0)], {**CONSTANTS, "weights": {"legacy": 0.5, "arch": 0.6}})


@pytest.mark.parametrize("legacy, arch, expected", [
    (0.30, 0.80, 1.0),    # T1: both small improvements, each contributes +0.5
    (0.30, -0.80, 0.0),   # T2: opposite signs cancel after standardisation
    (0.00, 4.00, 2.5),    # T3: one cycle removed
    (-0.60, None, -1.0),  # T4: arch structurally unavailable contributes 0
    (0.00, 0.00, 0.0),    # T5: no change
    (1.20, 8.00, 7.0),    # T6: large change, not clamped
])
def test_c4_worked_examples_from_design_table(legacy, arch, expected):
    reason = "no_modules" if arch is None else None
    out = combine([_pr(legacy=legacy, arch=arch, arch_reason=reason)], CONSTANTS)
    assert out["status"] == "ok"
    assert out["code_quality"]["delta"] == pytest.approx(expected)


def test_c4_t4_arch_none_keeps_weight_on_legacy_term_only():
    out = combine([_pr(legacy=-0.6, arch=None, arch_reason="no_modules")], CONSTANTS)
    assert out["code_quality"]["arch_status"] == "no_modules"
    assert out["code_quality"]["arch_delta"] is None
    assert out["code_quality"]["delta"] == pytest.approx(-1.0)  # not -2.0 (weight moved to legacy)


def test_c4_zero_change_is_zero_status_ok_not_null():
    out = combine([_pr(legacy=0.0, arch=0.0)], CONSTANTS)
    assert out["status"] == "ok"
    assert out["code_quality"]["delta"] == 0.0


def test_c4_k_multiplies_the_formula():
    out = combine([_pr(legacy=0.3, arch=0.8)], {**CONSTANTS, "k": 2})
    assert out["code_quality"]["delta"] == pytest.approx(2.0)


def test_c4_legacy_none_means_code_quality_none():
    out = combine([_pr(legacy=None, arch=1.0, legacy_reason="src_failures", arch_reason="src_failures")], CONSTANTS)
    assert out["code_quality"] is None
    assert out["status"] == "src_failures"


# ---- C-5 ticket layer ----

def test_c5a_all_computable_sums_each_dimension_over_prs():
    out = combine([_pr(legacy=0.3, arch=0.8), _pr(legacy=0.3, arch=0.8)], CONSTANTS)
    assert out["status"] == "ok"
    assert out["code_quality"]["legacy_delta"] == pytest.approx(0.6)
    assert out["code_quality"]["arch_delta"] == pytest.approx(1.6)
    assert out["code_quality"]["delta"] == pytest.approx(2.0)


def test_c5b_arch_structural_on_every_pr_is_ok_with_zero_arch_and_status():
    prs = [_pr(legacy=0.3, arch=None, arch_reason="no_modules"),
           _pr(legacy=0.3, arch=None, arch_reason="not_applicable")]
    out = combine(prs, CONSTANTS)
    assert out["status"] == "ok"
    assert out["code_quality"]["arch_status"] == "no_modules"  # first PR's reason


def test_c5b_single_not_comparable_pr_gives_status_and_null():
    out = combine([_pr(status="not_comparable", legacy_reason="not_comparable", arch_reason="not_comparable")],
                  CONSTANTS)
    assert out["status"] == "not_comparable"
    assert out["code_quality"] is None


def test_c5b_single_rebase_merged_pr_gives_status_and_null():
    out = combine([_pr(status="rebase_merged", legacy_reason="rebase_merged", arch_reason="rebase_merged")],
                  CONSTANTS)
    assert out["status"] == "rebase_merged"
    assert out["code_quality"] is None


def test_c5c_one_not_comparable_and_one_ok_is_partial_with_partial_sum():
    prs = [_pr(status="not_comparable", legacy_reason="not_comparable", arch_reason="not_comparable"),
           _pr(legacy=0.3, arch=0.8)]
    out = combine(prs, CONSTANTS)
    assert out["status"] == "partial"
    assert out["code_quality"] is None
    assert out["partial_sum"] == {"legacy_delta": pytest.approx(0.3), "arch_delta": pytest.approx(0.8)}


def test_c5c_all_fetch_failed_is_partial_not_zero():
    prs = [_pr(status="fetch_failed", legacy_reason="fetch_failed", arch_reason="fetch_failed")] * 3
    out = combine(prs, CONSTANTS)
    assert out["status"] == "partial"
    assert out["code_quality"] is None
    assert out["partial_sum"] == {"legacy_delta": None, "arch_delta": None}


def test_c5c_no_artifact_beside_ok_is_partial():
    prs = [_pr(status="no_artifact", legacy_reason="no_artifact", arch_reason="no_artifact"),
           _pr(legacy=0.3, arch=0.8)]
    out = combine(prs, CONSTANTS)
    assert out["status"] == "partial"
    assert out["code_quality"] is None


def test_c5c_arch_partial_makes_ticket_partial_even_when_legacy_is_full():
    prs = [_pr(legacy=0.3, arch=0.8), _pr(legacy=0.3, arch=None, arch_reason="no_modules")]
    out = combine(prs, CONSTANTS)
    assert out["status"] == "partial"
    assert out["code_quality"] is None


def test_c5_rebase_unchecked_counts_as_computable_and_adds_flag():
    prs = [{**_pr(legacy=0.3, arch=0.8), "status": "rebase_unchecked"}]
    out = combine(prs, CONSTANTS)
    assert out["status"] == "ok"
    assert out["flags"] == ["rebase_unchecked", "scope_unknown"]
    assert out["code_quality"]["delta"] == pytest.approx(2.0 * 0.5)


def test_c5_no_merged_pr_gives_no_merged_pr_and_null():
    out = combine([], CONSTANTS)
    assert out["status"] == "no_merged_pr"
    assert out["code_quality"] is None


# ---- reason validation: unknown strings are rejected, never treated as structural ----

@pytest.mark.parametrize("dim", ["legacy", "arch"])
def test_reason_unknown_string_is_rejected(dim):
    pr = _pr(legacy=0.3, arch=0.8)
    pr[f"{dim}_delta"] = None
    pr[f"{dim}_reason"] = "bogus_reason"
    with pytest.raises(ValueError):
        combine([pr], CONSTANTS)


def test_reason_unknown_string_is_rejected_even_beside_ok_pr():
    prs = [_pr(legacy=0.3, arch=0.8), _pr(legacy=None, arch=0.8, legacy_reason="bogus_reason")]
    with pytest.raises(ValueError):
        combine(prs, CONSTANTS)


def test_reason_missing_on_null_delta_is_rejected():
    with pytest.raises(ValueError):
        combine([_pr(legacy=0.3, arch=None, arch_reason=None)], CONSTANTS)


def test_reason_known_structural_and_transient_still_classified():
    structural = combine([_pr(legacy=0.3, arch=None, arch_reason="no_modules")], CONSTANTS)
    assert structural["status"] == "ok" and structural["code_quality"]["arch_status"] == "no_modules"
    transient = combine([_pr(legacy=None, arch=None, legacy_reason="fetch_failed", arch_reason="fetch_failed")],
                        CONSTANTS)
    assert transient["status"] == "partial" and transient["code_quality"] is None


def test_k_not_one_scales_the_delta():
    out = combine([_pr(legacy=0.6, arch=1.6)], {**CONSTANTS, "k": 3})
    assert out["code_quality"]["delta"] == pytest.approx(3 * (0.5 * 0.6 / 0.3 + 0.5 * 1.6 / 0.8))


# ---- C-12 boundary: taskquality must not import qmetrics.code_quality ----

def _imports_code_quality(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            if any(a.name == "qmetrics.code_quality" or a.name.startswith("qmetrics.code_quality.") for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == "qmetrics.code_quality":
                return True
            if node.module == "qmetrics" and any(a.name == "code_quality" for a in node.names):
                return True
    return False


def test_c12_scanner_catches_each_form_of_import():
    assert _imports_code_quality("import qmetrics.code_quality\n")
    assert _imports_code_quality("from qmetrics.code_quality import combine\n")
    assert _imports_code_quality("from qmetrics import code_quality\n")
    assert not _imports_code_quality("from qmetrics import arch_score\n")


def test_c12_taskquality_does_not_import_code_quality():
    files = sorted((SRC / "taskquality").glob("*.py"))
    assert files, "taskquality package not found"
    offenders = [f.name for f in files if _imports_code_quality(f.read_text(encoding="utf-8"))]
    assert offenders == []


# ---- PR-2 review items (PR-1 review): before-first reason, dead value, constant guards ------------

def test_pr_delta_both_points_missing_reports_the_before_reason_first():
    """With both points unavailable for a dimension, the reason is the before point's (locked)."""
    before = _report(counts=False, score=None)  # src_failures for both dimensions
    after = _report(ratios={k: None for k in cq.LEGACY_RATIO_KEYS}, score=None)  # after: no_modules for both
    out = pr_delta(before, after)
    assert out["legacy_reason"] == "src_failures"
    assert out["arch_reason"] == "src_failures"
    assert out["status"] == "src_failures"
    flipped = pr_delta(after, before)
    assert flipped["legacy_reason"] == "no_modules"  # swapped: the first argument (now before) has ratios set to null


def test_pr_delta_before_reason_wins_over_after_when_they_differ():
    before = _report(applicable=False, counts=False, score=None)  # not_applicable
    after = _report(counts=False, score=None)  # src_failures
    out = pr_delta(before, after)
    assert out["legacy_reason"] == "not_applicable"
    assert out["arch_reason"] == "not_applicable"


def test_pr_delta_after_reason_only_when_before_is_available():
    before = _report()
    after = _report(counts=False, score=None)
    out = pr_delta(before, after)
    assert out["legacy_reason"] == "src_failures"
    assert out["status"] == "src_failures"


@pytest.mark.parametrize("weights,k", [
    ({"legacy": float("nan"), "arch": 1.0}, 1),
    ({"legacy": 0.5, "arch": float("inf")}, 1),
    ({"legacy": True, "arch": 0.0}, 1),
    ({"legacy": 0.5, "arch": 0.5}, float("nan")),
    ({"legacy": 0.5, "arch": 0.5}, float("inf")),
    ({"legacy": 0.5, "arch": 0.5}, True),
    ({"legacy": 0.5, "arch": 0.5}, "1"),
])
def test_combine_rejects_non_finite_or_bool_weights_and_k(weights, k):
    constants = {**CONSTANTS, "weights": weights, "k": k}
    with pytest.raises(ValueError):
        combine([{"status": "ok", "legacy_delta": 1.0, "arch_delta": 1.0,
                  "legacy_reason": None, "arch_reason": None}], constants)


@pytest.mark.parametrize("scales,floors", [
    ({"legacy": True, "arch": 0.8}, {"legacy": 0.05, "arch": 0.1}),
    ({"legacy": 0.3, "arch": 0.8}, {"legacy": True, "arch": 0.1}),
    ({"legacy": float("nan"), "arch": 0.8}, {"legacy": 0.05, "arch": 0.1}),
])
def test_combine_rejects_bool_or_nan_scales_and_floors(scales, floors):
    constants = {**CONSTANTS, "scales": scales, "scale_floors": floors}
    with pytest.raises(ValueError):
        combine([{"status": "ok", "legacy_delta": 1.0, "arch_delta": 1.0,
                  "legacy_reason": None, "arch_reason": None}], constants)


def test_combine_rejects_weights_that_do_not_split_the_whole():
    constants = {**CONSTANTS, "weights": {"legacy": 0.7, "arch": 0.7}}
    with pytest.raises(ValueError):
        combine([{"status": "ok", "legacy_delta": 1.0, "arch_delta": 1.0,
                  "legacy_reason": None, "arch_reason": None}], constants)


def test_combine_accepts_a_finite_split_and_k_one():
    constants = {**CONSTANTS, "weights": {"legacy": 0.25, "arch": 0.75}}
    out = combine([{"status": "ok", "legacy_delta": 0.3, "arch_delta": 0.8,
                    "legacy_reason": None, "arch_reason": None}], constants)
    assert out["status"] == "ok"
    assert out["code_quality"]["delta"] == pytest.approx(0.25 * 0.3 / 0.3 + 0.75 * 0.8 / 0.8)
