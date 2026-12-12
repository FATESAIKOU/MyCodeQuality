"""#172: kind_of is the single source of a job's kind (design docs/design-notes/172-kind-single-source.md section 4).

C-1..C-5 and C-2b are unit tests of drift_rules.kind_of; C-2b also runs through extract_jobs so the caller
path (drift._job_of) is locked too. C-7 greps src/ and tests/ for the removed name.
"""

import inspect
from pathlib import Path

import pytest

from drift_helpers import LATEST, MCQ
from mcqreport.drift import _job_of, extract_jobs
from mcqreport.drift_rules import KINDS, kind_of
from mcqreport.wfparse import parse_workflow

REPO_ROOT = Path(__file__).resolve().parent.parent
THIS_FILE = Path(__file__).resolve()


# ---- C-1: code and task follow the file name ------------------------------------------------------------------


@pytest.mark.parametrize("qmetrics_ref, with_malformed", [(None, False), ("", True), (LATEST, False)])
@pytest.mark.parametrize("stem, kind", [("code-quality-report", "code"), ("task-quality-report", "task")])
def test_c1_code_and_task_ignore_qmetrics_and_with(stem, kind, qmetrics_ref, with_malformed):
    assert kind_of(stem, qmetrics_ref, with_malformed) == kind


# ---- C-2 / C-2b / C-3 / C-4: quality.yml follows with.qmetrics-ref and a malformed with -----------------------


def test_c2_quality_with_a_sha_ref_is_quality():
    assert kind_of("quality", LATEST, False) == "quality"


def test_c2b_empty_string_ref_still_counts_as_present():
    assert kind_of("quality", "", False) == "quality"


def test_c2b_integration_empty_ref_is_quality_through_extract_jobs():
    text = (
        "name: quality\non: issues\njobs:\n  quality:\n"
        f"    uses: {MCQ}/.github/workflows/quality.yml@{LATEST}\n"
        "    with:\n      qmetrics-ref: \"\"\n"
    )
    jobs, _ = extract_jobs(parse_workflow(text), MCQ)
    assert [(job["kind"], job["qmetrics_ref"], sorted(job["malformed"])) for job in jobs] == [
        ("quality", "", [])]


def test_c3_quality_without_ref_is_legacy():
    assert kind_of("quality", None, False) == "legacy"


def test_c4_malformed_with_does_not_add_legacy_entry():
    assert kind_of("quality", None, True) == "quality"


# ---- C-5: unknown entry is None; every result is in KINDS or None ----------------------------------------------


def test_c5_unknown_entry_is_none():
    assert kind_of(None, None, False) is None
    assert kind_of(None, LATEST, True) is None


@pytest.mark.parametrize("stem", [None, "code-quality-report", "task-quality-report", "quality"])
@pytest.mark.parametrize("qmetrics_ref", [None, "", LATEST])
@pytest.mark.parametrize("with_malformed", [False, True])
def test_c5_result_is_in_kinds_or_none(stem, qmetrics_ref, with_malformed):
    assert kind_of(stem, qmetrics_ref, with_malformed) in set(KINDS) | {None}


# ---- C-7: the removed name is gone from src/ and tests/; _job_of has no "legacy" literal -----------------------


def test_c7_entry_kind_name_is_gone_from_src_and_tests():
    hits = []
    for folder in ("src", "tests"):
        for path in (REPO_ROOT / folder).rglob("*.py"):
            if path.resolve() == THIS_FILE:
                continue
            if "ENTRY_KIND" in path.read_text(encoding="utf-8"):
                hits.append(str(path.relative_to(REPO_ROOT)))
    assert hits == []


def test_c7_job_of_has_no_legacy_literal():
    source = inspect.getsource(_job_of)
    assert '"legacy"' not in source and "'legacy'" not in source
