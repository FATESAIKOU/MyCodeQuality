"""#194 PR-3: the collector (mcqweekly) and the reader (mcqreport) agree on the pr-meta file.

Cross-package on purpose: this file imports both packages, the production code does not (C-18, C-12).
The fixtures are the synthetic example in docs/examples/skill-effect/ and are copied to a temp directory.
"""

import json
import shutil
from pathlib import Path

from mcqreport import cli as report_cli
from mcqreport.common import parse_utc
from mcqreport.skill_effect_cli import PR_META_KEYS, PR_META_KIND, PR_META_ROW_KEYS, PR_META_SCHEMA_VERSION
from mcqreport.skill_effect_cli import load_pr_meta
from mcqweekly.cli import main as weekly_main
from mcqweekly.collect_pr_meta import PR_META_KIND as WEEKLY_KIND
from mcqweekly.collect_pr_meta import PR_META_SCHEMA_VERSION as WEEKLY_SCHEMA_VERSION

ROOT = Path(__file__).resolve().parent.parent
EX = ROOT / "docs" / "examples" / "skill-effect"
WINDOW = {"from": "2026-11-21T00:00:00Z", "to": "2026-11-28T00:00:00Z"}


class Runner:
    """Fake `gh`: a pull is answered from its number; `fail` maps a PR number to the failure text it gets."""

    def __init__(self, fail=None):
        self.fail = fail or {}
        self.calls = []

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[-1] == "rate_limit":
            return json.dumps({"resources": {"core": {"remaining": 5000, "reset": 0}}}), "", 0
        number = int(argv[-1].rsplit("/", 1)[1])
        if number in self.fail:
            return "", self.fail[number], 1
        return json.dumps({"additions": number, "deletions": number + 1, "base": {"sha": "a" * 40}}), "", 0


def make_work(tmp_path):
    """A published run whose merged PRs are the example's population (acme/repo-a#311 and three more)."""
    work = tmp_path / "work"
    reports = work / "runs" / "1" / "reports"
    reports.mkdir(parents=True)
    for src in (EX / "reports").glob("*.json"):
        shutil.copy(src, reports / src.name)
    (work / "out.json").write_text(json.dumps({"current": "runs/1"}), encoding="utf-8")
    (work / "runs" / "1" / "run.json").write_text(json.dumps({"window": WINDOW}), encoding="utf-8")
    return work


def make_private(tmp_path):
    """Roster and cutover are private inputs; they are copied out of the repo as docs/skill-effect.md §3 says."""
    private = tmp_path / "private"
    private.mkdir()
    shutil.copy(EX / "roster-synthetic.json", private / "roster.json")
    shutil.copy(EX / "cutover-synthetic.json", private / "cutover.json")
    return private


def collect(work, runner, *extra):
    return weekly_main(["collect-pr-meta", "--work", str(work), "--min-interval", "0", *extra], runner=runner)


def read_skill_effect(tmp_path, pr_meta, capsys):
    private = make_private(tmp_path)
    argv = ["skill-effect", "--reports", str(EX / "reports"), "--arch-delta", str(EX / "arch-delta.json"),
            "--pr-meta", str(pr_meta), "--roster", str(private / "roster.json"),
            "--cutover", str(private / "cutover.json"), "--from", WINDOW["from"], "--to", WINDOW["to"],
            "--out", str(tmp_path / "skill-effect.json")]
    rc = report_cli.main(argv)
    return rc, capsys.readouterr().err


# ---- C-18: the two sides name the same kind, schema and row keys ----

def test_C18_collector_constants_equal_reader_constants():
    assert WEEKLY_KIND == PR_META_KIND == "mcq-task-pr-meta"
    assert WEEKLY_SCHEMA_VERSION == PR_META_SCHEMA_VERSION


def test_C18_collector_output_keys_equal_reader_keys(tmp_path):
    work = make_work(tmp_path)
    assert collect(work, Runner()) == 0
    out = json.loads((work / "pr-meta.json").read_text(encoding="utf-8"))
    assert set(out) == PR_META_KEYS
    assert out["kind"] == PR_META_KIND and out["schema_version"] == PR_META_SCHEMA_VERSION
    assert out["prs"] and all(set(row) == PR_META_ROW_KEYS for row in out["prs"])


# ---- C-12: a complete file passes the reader; a partial file is refused as population_mismatch ----

def test_C12_complete_file_is_accepted_by_reader(tmp_path, capsys):
    work = make_work(tmp_path)
    assert collect(work, Runner()) == 0
    out = json.loads((work / "pr-meta.json").read_text(encoding="utf-8"))
    assert load_pr_meta(out, {k: parse_utc(v, k) for k, v in WINDOW.items()}) is out
    rc, err = read_skill_effect(tmp_path, work / "pr-meta.json", capsys)
    assert rc == 0, err
    summary = json.loads((tmp_path / "skill-effect.json").read_text(encoding="utf-8"))["summary"]
    assert summary["merged_prs"] == 7


def test_C12_offline_partial_file_is_population_mismatch(tmp_path, capsys):
    work = make_work(tmp_path)
    runner = Runner()
    assert collect(work, runner, "--offline") == 3
    assert not runner.calls
    rc, err = read_skill_effect(tmp_path, work / "pr-meta.json", capsys)
    assert rc == 2 and "population_mismatch" in err


def test_C12_rate_limited_partial_file_is_population_mismatch(tmp_path, capsys):
    work = make_work(tmp_path)
    runner = Runner(fail={321: "rate limit (HTTP 429)"})
    assert collect(work, runner) == 3
    assert [row["pr"] for row in json.loads((work / "pr-meta.json").read_text(encoding="utf-8"))["prs"]] == [
        "acme/repo-a#311", "acme/repo-a#313"]
    rc, err = read_skill_effect(tmp_path, work / "pr-meta.json", capsys)
    assert rc == 2 and "population_mismatch" in err


def test_C12_single_failure_partial_file_is_population_mismatch(tmp_path, capsys):
    work = make_work(tmp_path)
    runner = Runner(fail={332: "bad request"})
    assert collect(work, runner) == 3
    assert len(json.loads((work / "pr-meta.json").read_text(encoding="utf-8"))["prs"]) == 6  # all but #332
    rc, err = read_skill_effect(tmp_path, work / "pr-meta.json", capsys)
    assert rc == 2 and "population_mismatch" in err


def test_C12_C17_cross_ticket_duplicate_population_agrees(tmp_path):
    from mcqreport import skill_effect as se
    work = make_work(tmp_path)
    paths = sorted((work / "runs/1/reports").glob("*.json"))
    original = json.loads(paths[0].read_text())
    duplicate = dict(original, ticket="zz/project#999")
    (paths[0].parent / "duplicate.json").write_text(json.dumps(duplicate))
    assert collect(work, Runner()) == 0
    reports = [json.loads(p.read_text()) for p in paths] + [duplicate]
    meta = json.loads((work / "pr-meta.json").read_text())
    rows, _ = se.join_population(reports, [], meta)
    assert {r["pr"] for r in rows} == {p["pr"] for p in meta["prs"]}
    assert len(rows) == 7
    from mcqreport.skill_effect_cli import build_output
    arch = json.loads((EX / "arch-delta.json").read_text())
    roster = json.loads((EX / "roster-synthetic.json").read_text())
    cutover = json.loads((EX / "cutover-synthetic.json").read_text())
    output = build_output(reports, arch, meta, roster, cutover, WINDOW)
    assert output["summary"]["duplicate_prs"] == sum(p["state"] == "merged" for p in duplicate["prs"])
    assert output["summary"]["merged_prs"] == len(rows)
