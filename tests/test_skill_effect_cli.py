"""#194 PR-2': `mcq-report skill-effect` end to end. Contracts C-1a, C-8..C-11, C-13..C-17 (design §6).

docs/examples/skill-effect/ is synthetic (acme/widgets, acme-bot-1, acme-bot-2, acme-human-9). Its roster, cutover and
pr-meta are private inputs, so the CLI refuses them inside the repo (C-13); the tests copy them to a temp directory,
the same way docs/skill-effect.md §3 says to.
"""

import copy
import json
import re
import shlex
import shutil
from pathlib import Path

import pytest

from mcqreport import cli, table
from mcqreport.common import read_json_file
from mcqreport.skill_effect_cli import render_md

ROOT = Path(__file__).resolve().parent.parent
EX = ROOT / "docs" / "examples" / "skill-effect"
TABLES = ROOT / "docs" / "examples"
WINDOW = {"from": "2026-11-21T00:00:00Z", "to": "2026-11-28T00:00:00Z"}
LOGINS = ["acme-bot-1", "acme-bot-2", "acme-human-9"]
TOP_KEYS = {"kind", "schema_version", "window", "formula", "groups", "workers", "summary"}
GROUP_KEYS = {"n", "null_by_reason", "arch_delta", "legacy_delta", "diff_lines", "first_review_pass", "ci_first_green"}
RATIO_KEYS = {"n", "num", "den", "null_rows", "sample_sufficient"}
DIST_KEYS = {"n", "median", "p90", "sample_sufficient"}
SUMMARY_KEYS = {"merged_prs", "with_n", "without_n", "shared_n", "unattributed_n", "unjoined_prs", "duplicate_prs", "null_by_reason"}
WORKER_KEYS = {"skill_from", "n_with", "n_without"}
FORBIDDEN_WORDS = ("p_value", "ci_low", "ci_high", "significant", "有效", "無效")
CONCLUSION = "本表只報數與 n，不做顯著性判斷。"
LIMITATION = "限制：只比較可歸屬的整體組別，不提供每 worker 指標；不調整票的規模與類型，時間、模型、任務與審查者也可能改變，組間比較只能描述，不能歸因給技能。"


def _work(tmp_path):
    """Private inputs copied out of the repo, as docs/skill-effect.md §3 says."""
    work = tmp_path / "work"
    work.mkdir()
    for src, dst in (("pr-meta.json", "pr-meta.json"), ("roster-synthetic.json", "roster.json"),
                     ("cutover-synthetic.json", "cutover.json")):
        shutil.copy(EX / src, work / dst)
    return work


def _argv(work, **overrides):
    """The command of docs/skill-effect.md §3, with the private inputs in `work`."""
    paths = {
        "reports": str(EX / "reports"), "arch-delta": str(EX / "arch-delta.json"),
        "pr-meta": str(work / "pr-meta.json"), "roster": str(work / "roster.json"),
        "cutover": str(work / "cutover.json"), "out": str(work / "skill-effect.json"),
        "md": str(work / "skill-effect.md"),
    }
    paths.update(overrides)
    argv = ["skill-effect"]
    for flag in ("reports", "arch-delta", "pr-meta", "roster", "cutover"):
        argv += [f"--{flag}", paths[flag]]
    argv += ["--from", WINDOW["from"], "--to", WINDOW["to"], "--out", paths["out"], "--md", paths["md"]]
    return argv


def _run(argv, capsys):
    rc = cli.main(argv)
    return rc, capsys.readouterr().err


def _out(work):
    return read_json_file(str(work / "skill-effect.json"), "out")


def _rewrite(path, mutate):
    data = read_json_file(str(path), path.name)
    mutate(data)
    path.write_text(json.dumps(data, sort_keys=True, indent=2), encoding="utf-8")


def _set_pr_meta(work, mutate):
    _rewrite(work / "pr-meta.json", mutate)


# ---- C-1a: pr-meta shape on the reading side ----

def test_C1a_extra_top_level_key_is_pr_meta_bad_shape(tmp_path, capsys):
    work = _work(tmp_path)
    _set_pr_meta(work, lambda d: d.update(extra=1))
    rc, err = _run(_argv(work), capsys)
    assert rc == 2 and "pr_meta_bad_shape" in err


def test_C1a_missing_per_pr_key_is_pr_meta_bad_shape(tmp_path, capsys):
    work = _work(tmp_path)
    _set_pr_meta(work, lambda d: d["prs"][0].pop("deletions"))
    rc, err = _run(_argv(work), capsys)
    assert rc == 2 and "pr_meta_bad_shape" in err


def test_C1a_extra_per_pr_key_is_pr_meta_bad_shape(tmp_path, capsys):
    work = _work(tmp_path)
    _set_pr_meta(work, lambda d: d["prs"][0].update(title="x"))
    rc, err = _run(_argv(work), capsys)
    assert rc == 2 and "pr_meta_bad_shape" in err


def test_C1a_null_values_are_legal(tmp_path, capsys):
    """The example already has null deletions (acme/widgets#331) and null base_sha (#332)."""
    work = _work(tmp_path)
    rc, err = _run(_argv(work), capsys)
    assert rc == 0, err
    assert _out(work)["summary"]["null_by_reason"]["diff_lines"] == {"pr_meta_null": 1}


def test_C1a_wrong_kind_is_bad_pr_meta(tmp_path, capsys):
    work = _work(tmp_path)
    _set_pr_meta(work, lambda d: d.update(kind="mcq-other"))
    rc, err = _run(_argv(work), capsys)
    assert rc == 2 and "pr_meta_bad_shape" in err


# ---- C-8: table and compare bytes do not change ----

def test_C8_table_with_arch_delta_bytes_are_unchanged(tmp_path, capsys):
    out, md = tmp_path / "table.json", tmp_path / "table.md"
    arch = TABLES / "weekly-table" / "arch"
    rc = cli.main(["table", "--reports", str(arch / "reports"), "--from", WINDOW["from"], "--to", WINDOW["to"],
                   "--arch-delta", str(arch / "arch-delta.json"), "--out", str(out), "--md", str(md)])
    assert rc == 0
    assert out.read_bytes() == (arch / "table.json").read_bytes()
    assert md.read_bytes() == (arch / "table.md").read_bytes()


def test_C8_compare_bytes_are_unchanged(tmp_path, capsys):
    out, md = tmp_path / "compare.json", tmp_path / "compare.md"
    small = TABLES / "weekly-compare"
    rc = cli.main(["compare", str(small / "before-small.json"), str(small / "after-small.json"),
                   "--out", str(out), "--md", str(md)])
    assert rc == 0
    assert out.read_bytes() == (small / "compare-small.json").read_bytes()
    assert md.read_bytes() == (small / "compare-small.md").read_bytes()


# ---- C-9: output keys are a whitelist; Markdown has the fixed conclusion ----

def test_C9_top_and_nested_keys_are_exactly_the_whitelist(tmp_path, capsys):
    work = _work(tmp_path)
    assert _run(_argv(work), capsys)[0] == 0
    out = _out(work)
    assert set(out) == TOP_KEYS
    assert set(out["groups"]) == {"with", "without", "shared", "unattributed"}
    assert set(out["groups"]["unattributed"]) == {"n"}
    assert set(out["groups"]["shared"]) == {"n"}
    for name in ("with", "without"):
        group = out["groups"][name]
        assert set(group) == GROUP_KEYS
        for metric in ("first_review_pass", "ci_first_green"):
            assert set(group[metric]) == RATIO_KEYS
        for metric in ("arch_delta", "legacy_delta", "diff_lines"):
            assert set(group[metric]) == DIST_KEYS
    assert set(out["summary"]) == SUMMARY_KEYS
    assert all(set(w) == WORKER_KEYS for w in out["workers"].values())


def test_C9_markdown_has_the_conclusion_and_no_test_words(tmp_path, capsys):
    work = _work(tmp_path)
    _run(_argv(work), capsys)
    md = (work / "skill-effect.md").read_text(encoding="utf-8")
    assert CONCLUSION in md
    assert LIMITATION in md
    for word in FORBIDDEN_WORDS:
        assert word not in md, word


def _sufficient_group():
    """A group whose every metric has n = den = 20, the first size where the Markdown gives numbers (design §4.1)."""
    dist = {"n": 20, "median": 0.5, "p90": 0.9, "sample_sufficient": True}
    ratio = {"num": 12, "den": 20, "null_rows": 0, "sample_sufficient": True}
    return {"n": 20, "null_by_reason": {}, "first_review_pass": ratio, "ci_first_green": ratio,
            "arch_delta": dist, "legacy_delta": dist, "diff_lines": dist}


def test_C9_markdown_shows_numbers_when_the_sample_is_sufficient(tmp_path, capsys):
    work = _work(tmp_path)
    _run(_argv(work), capsys)
    assert _out(work)["formula"]["sample_min"] == table.SAMPLE_MIN
    out = {
        "window": WINDOW,
        "formula": {"config_digest": "synthetic", "sample_min": table.SAMPLE_MIN},
        "groups": {"with": _sufficient_group(), "without": _sufficient_group()},
        "summary": {"merged_prs": 40, "shared_n": 0, "unattributed_n": 0, "unjoined_prs": 0},
    }
    md = render_md(out)
    assert "0.5000 (n=20)" in md
    assert "12/20" in md
    assert "樣本不足" not in md
    assert CONCLUSION in md and LIMITATION in md


def test_C9_forbidden_words_never_reach_the_json(tmp_path, capsys):
    work = _work(tmp_path)
    _run(_argv(work), capsys)
    text = (work / "skill-effect.json").read_text(encoding="utf-8")
    for word in FORBIDDEN_WORDS:
        assert word not in text, word


# ---- C-10: determinism ----

def test_C10_same_input_twice_gives_the_same_bytes(tmp_path, capsys):
    work = _work(tmp_path)
    _run(_argv(work), capsys)
    first = (work / "skill-effect.json").read_bytes(), (work / "skill-effect.md").read_bytes()
    _run(_argv(work), capsys)
    assert first == ((work / "skill-effect.json").read_bytes(), (work / "skill-effect.md").read_bytes())


def test_C10_output_has_no_generation_time(tmp_path, capsys):
    work = _work(tmp_path)
    _run(_argv(work), capsys)
    assert "generated" not in (work / "skill-effect.json").read_text(encoding="utf-8")
    assert set(_out(work)["window"]) == {"from", "to"}


# ---- C-11: window must match ----

@pytest.mark.parametrize("which", ["arch", "pr-meta"])
def test_C11_window_mismatch_is_exit_2_and_writes_nothing(which, tmp_path, capsys):
    work = _work(tmp_path)
    if which == "pr-meta":
        _set_pr_meta(work, lambda d: d.update(window={"from": WINDOW["from"], "to": "2026-12-05T00:00:00Z"}))
        argv = _argv(work)
    else:
        argv = _argv(work, **{"arch-delta": str(tmp_path / "arch-copy.json")})
        shutil.copy(EX / "arch-delta.json", tmp_path / "arch-copy.json")
        _rewrite(tmp_path / "arch-copy.json", lambda d: d["window"].update(to="2026-12-05T00:00:00Z"))
    rc, err = _run(argv, capsys)
    assert rc == 2 and "window_mismatch" in err
    assert not (work / "skill-effect.json").exists() and not (work / "skill-effect.md").exists()


def test_C11_window_start_mismatch_is_also_exit_2(tmp_path, capsys):
    work = _work(tmp_path)
    argv = _argv(work)
    argv[argv.index("--from") + 1] = "2026-11-14T00:00:00Z"
    rc, err = _run(argv, capsys)
    assert rc == 2 and "window_mismatch" in err


# ---- C-13: private paths must be outside git worktrees ----

@pytest.mark.parametrize("flag", ["--roster", "--cutover", "--pr-meta", "--out", "--md"])
def test_C13_private_path_inside_a_repo_is_refused(flag, tmp_path, capsys):
    work = _work(tmp_path)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    key = {"--roster": "roster", "--cutover": "cutover", "--pr-meta": "pr-meta", "--out": "out", "--md": "md"}[flag]
    argv = _argv(work, **{key: str(repo / f"{key}.json")})
    rc, err = _run(argv, capsys)
    assert rc == 2 and "private_in_repo" in err
    assert not (repo / f"{key}.json").exists()


def test_C13_a_worktree_file_marker_also_counts(tmp_path, capsys):
    """A linked worktree has .git as a file, not a directory; the guard must treat both the same."""
    work = _work(tmp_path)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
    rc, err = _run(_argv(work, roster=str(wt / "roster.json")), capsys)
    assert rc == 2 and "private_in_repo" in err


def test_C13_nothing_is_written_when_a_private_path_is_refused(tmp_path, capsys):
    work = _work(tmp_path)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    rc, _ = _run(_argv(work, out=str(repo / "out.json")), capsys)
    assert rc == 2
    assert not (work / "skill-effect.json").exists()


# ---- C-14: no login name in the output ----

def _all_output(work):
    return "".join((work / name).read_text(encoding="utf-8") for name in ("skill-effect.json", "skill-effect.md"))


def test_C14_no_roster_login_appears_in_json_or_markdown(tmp_path, capsys):
    work = _work(tmp_path)
    assert _run(_argv(work), capsys)[0] == 0
    text = _all_output(work).lower()
    for login in LOGINS:
        assert login not in text, "a login name reached the output"


def test_C14_workers_carry_no_logins(tmp_path, capsys):
    work = _work(tmp_path)
    _run(_argv(work), capsys)
    assert set(_out(work)["workers"]) == {"w1", "w2"}
    assert all("login" not in k for w in _out(work)["workers"].values() for k in w)


def test_C14_roster_conflict_error_names_no_login(tmp_path, capsys):
    work = _work(tmp_path)
    _rewrite(work / "roster.json", lambda d: d["workers"]["w2"].update(repos=["ACME/REPO-A"]))
    rc, err = _run(_argv(work), capsys)
    assert rc == 2 and "roster_conflict" in err
    assert not re.search(r"acme-bot-1|acme-bot-2|acme-human-9", err, re.IGNORECASE)


# ---- C-15: cutover time format ----

def test_C15_cutover_without_z_is_exit_2(tmp_path, capsys):
    work = _work(tmp_path)
    _rewrite(work / "cutover.json", lambda d: d["workers"]["w1"].update(skill_from="2026-11-22T00:00:00"))
    rc, err = _run(_argv(work), capsys)
    assert rc == 2 and "bad_time" in err


# ---- C-17: join rules at the CLI ----

def test_C17_pr_meta_missing_a_population_pr_is_population_mismatch(tmp_path, capsys):
    work = _work(tmp_path)
    _set_pr_meta(work, lambda d: d["prs"].pop())
    rc, err = _run(_argv(work), capsys)
    assert rc == 2 and "population_mismatch" in err


def test_C17_population_pr_without_arch_row_is_counted_not_zeroed(tmp_path, capsys):
    work = _work(tmp_path)
    arch = tmp_path / "arch.json"
    _rewrite_to(EX / "arch-delta.json", arch, lambda d: d["tickets"][0].update(prs=[]))
    rc, _ = _run(_argv(work, **{"arch-delta": str(arch)}), capsys)
    assert rc == 0
    reasons = _out(work)["summary"]["null_by_reason"]["arch_delta"]
    assert reasons.get("no_arch_row") == 2


def _rewrite_to(src, dst, mutate):
    data = read_json_file(str(src), src.name)
    mutate(data)
    dst.write_text(json.dumps(data, sort_keys=True, indent=2), encoding="utf-8")


# ---- C-16: the public example is synthetic; the documented command reproduces its bytes ----

def test_C16_example_logins_and_repo_are_synthetic():
    for name in ("roster-synthetic.json", "pr-meta.json"):
        text = (EX / name).read_text(encoding="utf-8")
        assert set(re.findall(r'"(acme-[a-z0-9-]+)"', text)) <= set(LOGINS)
    assert "acme/repo-a#" in (EX / "pr-meta.json").read_text(encoding="utf-8")


def _documented_command():
    text = (ROOT / "docs" / "skill-effect.md").read_text(encoding="utf-8")
    block = re.search(r"```bash\n(.*?)```", text, re.DOTALL)
    lines = block.group(1).replace("\\\n", " ").splitlines()
    return next(line for line in lines if line.startswith("mcq-report skill-effect "))


def test_C16_documented_command_reproduces_the_example_bytes(tmp_path, capsys, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    shutil.copy(EX / "pr-meta.json", work / "pr-meta.json")
    shutil.copy(EX / "roster-synthetic.json", work / "roster.json")
    shutil.copy(EX / "cutover-synthetic.json", work / "cutover.json")
    monkeypatch.chdir(ROOT)
    argv = shlex.split(_documented_command().replace("<work>", str(work)))[1:]
    assert cli.main(argv) == 0
    assert (work / "skill-effect.json").read_bytes() == (EX / "skill-effect.json").read_bytes()
    assert (work / "skill-effect.md").read_bytes() == (EX / "skill-effect.md").read_bytes()


def test_C16_the_example_command_also_documents_the_private_copy_step():
    text = (ROOT / "docs" / "skill-effect.md").read_text(encoding="utf-8")
    assert "cp docs/examples/skill-effect/pr-meta.json <work>/pr-meta.json" in text


def test_C1a_v1_pr_meta_is_rejected(tmp_path, capsys):
    work = _work(tmp_path)
    _set_pr_meta(work, lambda d: d.update(schema_version=1))
    rc, err = _run(_argv(work), capsys)
    assert rc == 2 and "pr_meta_bad_shape" in err


def test_C9_C17_summary_counts_and_shared_nulls(tmp_path, capsys):
    work = _work(tmp_path)
    assert _run(_argv(work), capsys)[0] == 0
    out = _out(work)
    summary, groups = out["summary"], out["groups"]
    assert out["schema_version"] == 2
    assert summary["merged_prs"] == sum(groups[g]["n"] for g in ("with", "without", "shared", "unattributed"))
    assert groups["shared"] == {"n": 1}
    assert summary["null_by_reason"]["diff_lines"] == {"pr_meta_null": 1}
    assert summary["unjoined_prs"] == 1
    for name in ("with", "without"):
        group = groups[name]
        for metric in ("first_review_pass", "ci_first_green", "arch_delta", "legacy_delta", "diff_lines"):
            assert sum(group["null_by_reason"][metric].values()) == group["n"] - group[metric]["n"]


@pytest.mark.parametrize("case", ["normal", "bad_time", "duplicate_ticket", "file_error", "bad_worker", "bad_cutover_worker"])
def test_C14_stdout_stderr_and_reports_hide_every_repo(case, tmp_path, capsys):
    work = _work(tmp_path)
    reports = tmp_path / "reports"
    shutil.copytree(EX / "reports", reports)
    sensitive = ["acme/repo-a", "acme/repo-b", "acme/repo-shared", "acme/repo-other"]
    argv = _argv(work, reports=str(reports))
    if case == "bad_time":
        report = sorted(reports.glob("*.json"))[0]
        _rewrite(report, lambda d: d["prs"][0].update(merged_at="AcMe/RePo-A"))
    elif case == "duplicate_ticket":
        first = sorted(reports.glob("*.json"))[0]
        shutil.copy(first, reports / "copy.json")
    elif case == "file_error":
        argv = _argv(work, reports=str(tmp_path / "AcMe" / "RePo-A"))
    elif case == "bad_worker":
        _rewrite(work / "roster.json", lambda d: d["workers"].update({"AcMe/RePo-A": {"repos": []}}))
    elif case == "bad_cutover_worker":
        _rewrite(work / "cutover.json", lambda d: d["workers"].update({"AcMe/RePo-A": {"skill_from": None}}))
    rc = cli.main(argv)
    captured = capsys.readouterr()
    text = captured.out + captured.err
    if case == "normal":
        assert rc == 0
        text += _all_output(work)
    else:
        assert rc == 2
    assert all(repo not in text.lower() for repo in sensitive)


@pytest.mark.parametrize("reverse", [False, True])
def test_duplicate_ticket_case_insensitive_in_both_orders(tmp_path, capsys, reverse):
    work = _work(tmp_path)
    reports = tmp_path / "reports"
    reports.mkdir()
    source = json.loads(next((EX / "reports").glob("*.json")).read_text())
    tickets = ["Acme/Widgets#1", "aCME/wIDGETS#1"]
    if reverse:
        tickets.reverse()
    for i, ticket in enumerate(tickets):
        data = dict(source, ticket=ticket)
        (reports / f"{i}.json").write_text(json.dumps(data))
    rc, err = _run(_argv(work, reports=str(reports)), capsys)
    assert rc == 2 and "duplicate_ticket" in err
    assert "acme/widgets" not in err.lower()
