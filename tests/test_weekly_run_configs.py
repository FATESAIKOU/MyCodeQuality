"""#241: mcq-weekly run --configs contracts C-1 through C-8. Fake gh runners and offline snapshots only."""

import copy
import json

import pytest

from mcqweekly.cli import main
from mcqweekly.fsio import render
from taskquality.conventions import DEFAULT_CONFIG
from taskquality.score import score_ticket
from weekly_helpers import fake_table_api, no_gh_runner, ticket_row, write_population

R1 = "acme/alpha"
R2 = "acme/beta"
T1 = f"{R1}#1"
T2 = f"{R2}#2"


def _write_json(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")
    return path


def _configs_envelope(configs_map):
    return {
        "kind": "mcq-weekly-run-configs",
        "schema_version": 1,
        "configs": configs_map,
    }


def _custom_config(**overrides):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(overrides)
    return cfg


def _seed_snapshot(work, ticket):
    repo_part, num_part = ticket.split("#", 1)
    owner, repo = repo_part.split("/", 1)
    snap_dir = work / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap = {
        "kind": "taskquality-snapshot",
        "schema_version": 1,
        "ticket": ticket,
        "ticket_state": "closed",
        "ticket_closed_at": "2026-01-03T00:00:00Z",
        "ticket_labels": [],
        "prs": [],
    }
    _write_json(snap_dir / f"{owner.lower()}__{repo.lower()}__{num_part}.json", snap)
    return snap


def _run_cli(pop, work, *, configs=None, runner=no_gh_runner, extra=()):
    argv = ["run", "--population", str(pop), "--work", str(work), "--min-interval", "0"]
    if configs is not None:
        argv += ["--configs", str(configs)]
    argv += list(extra)
    return main(argv, runner=runner, table_api=fake_table_api())


class _SpyRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv):
        self.calls.append(argv)
        raise AssertionError(f"gh runner must not be called: {argv}")


def test_c1_without_configs_matches_default_bytes(tmp_path):
    pop = write_population(tmp_path / "pop.json", [R1], [ticket_row(T1)])
    work_a = tmp_path / "wa"
    work_b = tmp_path / "wb"
    snap = _seed_snapshot(work_a, T1)
    _seed_snapshot(work_b, T1)

    assert _run_cli(pop, work_a, extra=["--offline"]) == 0
    empty_cfgs = _write_json(tmp_path / "empty_configs.json", _configs_envelope({}))
    assert _run_cli(pop, work_b, configs=empty_cfgs, extra=["--offline"]) == 0

    for rel in ("reports/acme__alpha__1.json", "table.json", "table.md", "run.json"):
        assert (work_a / "runs" / "001" / rel).read_bytes() == (work_b / "runs" / "001" / rel).read_bytes()

    # Anchored to the pre-#241 contract, not only to the new code compared with itself.
    run_dir = work_a / "runs" / "001"
    assert (run_dir / "reports" / "acme__alpha__1.json").read_text(encoding="utf-8") == render(score_ticket(snap, None, DEFAULT_CONFIG))
    assert set(json.loads((run_dir / "run.json").read_text(encoding="utf-8"))) == {
        "kind", "schema_version", "tool_version", "window", "repos", "tickets", "fetched", "reused", "failed", "prs", "gh_calls",
        "api_pages", "gh_api_calls", "rate_limit_waits", "quota_checks", "min_interval", "min_remaining", "exit_code",
    }


def test_c2_with_configs_matches_score_ticket_and_differs_from_default(tmp_path):
    pop = write_population(tmp_path / "pop.json", [R1], [ticket_row(T1)])
    work = tmp_path / "w"
    snap = _seed_snapshot(work, T1)

    custom = _custom_config(review_roles=["CustomRole"])
    cfgs_path = _write_json(tmp_path / "configs.json", _configs_envelope({R1: custom}))

    assert _run_cli(pop, work, configs=cfgs_path, extra=["--offline"]) == 0
    actual = json.loads((work / "runs" / "001" / "reports" / "acme__alpha__1.json").read_text(encoding="utf-8"))
    expected = score_ticket(snap, None, custom)
    default_report = score_ticket(snap, None, DEFAULT_CONFIG)

    assert actual == expected
    assert actual != default_report
    assert actual["config_digest"] == expected["config_digest"]
    assert actual["config_digest"] != default_report["config_digest"]


def test_c3_omitted_repo_uses_default_config(tmp_path):
    pop = write_population(tmp_path / "pop.json", [R1, R2], [ticket_row(T1), ticket_row(T2)])
    work = tmp_path / "w"
    snap1 = _seed_snapshot(work, T1)
    snap2 = _seed_snapshot(work, T2)

    custom_a = _custom_config(review_roles=["AlphaRole"])
    cfgs_path = _write_json(tmp_path / "configs.json", _configs_envelope({R1: custom_a}))

    assert _run_cli(pop, work, configs=cfgs_path, extra=["--offline"]) == 0
    rep1 = json.loads((work / "runs" / "001" / "reports" / "acme__alpha__1.json").read_text(encoding="utf-8"))
    rep2 = json.loads((work / "runs" / "001" / "reports" / "acme__beta__2.json").read_text(encoding="utf-8"))

    assert rep1 == score_ticket(snap1, None, custom_a)
    assert rep2 == score_ticket(snap2, None, DEFAULT_CONFIG)


def test_c4_case_insensitive_match_and_duplicate_key_rejected(tmp_path, capsys):
    pop = write_population(tmp_path / "pop.json", [R1], [ticket_row(T1)])
    work = tmp_path / "w"
    snap = _seed_snapshot(work, T1)

    custom = _custom_config(review_roles=["UpperRole"])
    upper_cfgs = _write_json(tmp_path / "upper.json", _configs_envelope({"ACME/Alpha": custom}))
    assert _run_cli(pop, work, configs=upper_cfgs, extra=["--offline"]) == 0
    rep = json.loads((work / "runs" / "001" / "reports" / "acme__alpha__1.json").read_text(encoding="utf-8"))
    assert rep == score_ticket(snap, None, custom)

    work2 = tmp_path / "w2"
    spy = _SpyRunner()
    dup_cfgs = _write_json(
        tmp_path / "dup.json",
        _configs_envelope({"Acme/Alpha": custom, "acme/alpha": custom}),
    )
    code = _run_cli(pop, work2, configs=dup_cfgs, runner=spy)
    assert code == 2
    assert "bad_configs" in capsys.readouterr().err
    assert spy.calls == []
    assert not (work2 / "out.json").exists()


@pytest.mark.parametrize(
    "case,expected_code",
    [
        ("missing", "unreadable"),
        ("bad_json", "bad_json"),
        ("not_object", "bad_configs"),
        ("bad_kind", "bad_configs"),
        ("bad_schema_v2", "bad_configs"),
        ("extra_top_key", "bad_configs"),
        ("configs_not_object", "bad_configs"),
        ("bad_repo_string", "bad_configs"),
    ],
)
def test_c5_invalid_envelope_or_file_exits_2_before_gh(tmp_path, capsys, case, expected_code):
    pop = write_population(tmp_path / "pop.json", [R1], [ticket_row(T1)])
    work = tmp_path / "w"
    spy = _SpyRunner()

    if case == "missing":
        cfgs = tmp_path / "does_not_exist.json"
    elif case == "bad_json":
        cfgs = tmp_path / "bad.json"
        cfgs.write_text("{not json", encoding="utf-8")
    elif case == "not_object":
        cfgs = _write_json(tmp_path / "arr.json", [])
    elif case == "bad_kind":
        cfgs = _write_json(tmp_path / "kind.json", {"kind": "other", "schema_version": 1, "configs": {}})
    elif case == "bad_schema_v2":
        cfgs = _write_json(tmp_path / "v2.json", {"kind": "mcq-weekly-run-configs", "schema_version": 2, "configs": {}})
    elif case == "extra_top_key":
        cfgs = _write_json(
            tmp_path / "extra.json",
            {"kind": "mcq-weekly-run-configs", "schema_version": 1, "configs": {}, "config": {}},
        )
    elif case == "configs_not_object":
        cfgs = _write_json(
            tmp_path / "list.json",
            {"kind": "mcq-weekly-run-configs", "schema_version": 1, "configs": []},
        )
    elif case == "bad_repo_string":
        cfgs = _write_json(tmp_path / "repo.json", _configs_envelope({"not-a-repo": DEFAULT_CONFIG}))
    else:
        raise AssertionError(case)

    code = _run_cli(pop, work, configs=cfgs, runner=spy)
    assert code == 2
    err = capsys.readouterr().err
    assert expected_code in err
    assert "not-a-repo" not in err
    assert spy.calls == []
    assert not (work / "runs").exists()
    assert not (work / "out.json").exists()


@pytest.mark.parametrize("case,expected_code", [("missing_key", "config_bad_shape"), ("bad_regex", "bad_pattern")])
def test_c6_invalid_repo_config_exits_2_before_gh(tmp_path, capsys, case, expected_code):
    pop = write_population(tmp_path / "pop.json", [R1], [ticket_row(T1)])
    work = tmp_path / "w"
    spy = _SpyRunner()

    bad = copy.deepcopy(DEFAULT_CONFIG)
    if case == "missing_key":
        bad.pop("pass_verdicts")
    else:
        bad["verdict_pattern"] = "[unclosed"

    cfgs = _write_json(tmp_path / "bad_cfg.json", _configs_envelope({R1: bad}))
    code = _run_cli(pop, work, configs=cfgs, runner=spy)
    assert code == 2
    assert expected_code in capsys.readouterr().err
    assert spy.calls == []
    assert not (work / "runs").exists()
    assert not (work / "out.json").exists()


@pytest.mark.parametrize("with_tickets", [True, False])
def test_c7_unknown_config_repo_exits_2_before_gh(tmp_path, capsys, with_tickets):
    tickets = [ticket_row(T1)] if with_tickets else []
    pop = write_population(tmp_path / "pop.json", [R1], tickets)
    work = tmp_path / "w"
    spy = _SpyRunner()

    cfgs = _write_json(tmp_path / "unknown.json", _configs_envelope({R2: DEFAULT_CONFIG}))
    code = _run_cli(pop, work, configs=cfgs, runner=spy)
    assert code == 2
    assert "unknown_config_repo" in capsys.readouterr().err
    assert spy.calls == []
    assert not (work / "runs").exists()
    assert not (work / "out.json").exists()


def test_c8_configs_inside_git_worktree_allowed(tmp_path, capsys):
    repo_dir = tmp_path / "gitrepo"
    (repo_dir / ".git").mkdir(parents=True)
    cfgs = _write_json(repo_dir / "configs.json", _configs_envelope({R1: DEFAULT_CONFIG}))

    pop = write_population(tmp_path / "pop.json", [R1], [ticket_row(T1)])
    work = tmp_path / "w"
    _seed_snapshot(work, T1)

    code = _run_cli(pop, work, configs=cfgs, extra=["--offline"])
    assert code == 0
    assert "private_in_repo" not in capsys.readouterr().err
