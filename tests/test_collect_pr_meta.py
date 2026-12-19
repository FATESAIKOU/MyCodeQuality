import json

import pytest

from mcqweekly.cli import main
from mcqweekly.collect_pr_meta import PR_META_KIND, PR_META_SCHEMA_VERSION

WINDOW = {"from": "2026-01-01T00:00:00Z", "to": "2026-01-08T00:00:00Z"}


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


@pytest.fixture
def work(tmp_path):
    put(tmp_path / "out.json", {"current": "runs/1"})
    put(tmp_path / "runs/1/run.json", {"window": WINDOW})
    put(tmp_path / "runs/1/reports/1.json", {"ticket": "sample/project#1", "prs": [
        {"state": "merged", "pr": "Sample/Project#2"},
        {"state": "merged", "pr": "sample/project#2"},
        {"state": "merged", "pr": "sample/project#3"},
        {"state": "open", "pr": "sample/project#4"}]})
    return tmp_path


def invoke(work, runner, *extra):
    return main(["collect-pr-meta", "--work", str(work), "--min-interval", "0", *extra], runner=runner)


class Runner:
    def __init__(self, failure=None):
        self.calls = []
        self.failure = failure

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[-1] == "rate_limit":
            return json.dumps({"resources": {"core": {"remaining": 5000, "reset": 0}}}), "", 0
        if argv[-1].endswith("/2") and self.failure:
            return "", self.failure, 1
        return json.dumps({"additions": 4, "deletions": None, "base": {"sha": "a" * 40}}), "", 0


def test_c1b_c18_success_and_dedup(work, capsys):
    runner = Runner()
    assert invoke(work, runner) == 0
    out = json.loads((work / "pr-meta.json").read_text())
    assert (PR_META_KIND, PR_META_SCHEMA_VERSION) == ("mcq-task-pr-meta", 2)
    assert set(out) == {"kind", "schema_version", "window", "prs"}
    assert (out["kind"], out["schema_version"], out["window"]) == ("mcq-task-pr-meta", 2, WINDOW)
    assert out["prs"] == [{"pr": f"sample/project#{n}", "additions": 4, "deletions": None, "base_sha": "a" * 40} for n in (2, 3)]
    assert len(runner.calls) == 3
    assert "sample/project" not in str(capsys.readouterr()).lower()


@pytest.mark.parametrize("failure,expected,calls", [("bad request", ["sample/project#3"], 3), ("rate limit (HTTP 429)", [], 2)])
def test_c12_c14_failure_isolation_and_rate_limit(work, capsys, failure, expected, calls):
    runner = Runner(failure)
    assert invoke(work, runner) == 3
    assert [x["pr"] for x in json.loads((work / "pr-meta.json").read_text())["prs"]] == expected
    assert len(runner.calls) == calls
    assert "sample/project" not in str(capsys.readouterr()).lower()


def test_c12_offline(work):
    runner = Runner()
    assert invoke(work, runner, "--offline") == 3
    assert not runner.calls
    assert json.loads((work / "pr-meta.json").read_text())["prs"] == []


def test_c12_duplicate_and_window_keep_old_file(work, capsys):
    output = work / "pr-meta.json"
    output.write_text("old")
    assert invoke(work, Runner(), "--from", WINDOW["from"]) == 2
    assert invoke(work, Runner(), "--from", WINDOW["from"], "--to", "2026-01-09T00:00:00Z") == 2
    put(work / "runs/1/reports/2.json", {"ticket": "sample/project#5", "prs": [{"state": "merged", "pr": "SAMPLE/PROJECT#2"}]})
    assert invoke(work, Runner()) == 2
    assert "duplicate_pr" in capsys.readouterr().err
    assert output.read_text() == "old"


def test_c12_no_run_and_private_guard(tmp_path, capsys):
    assert invoke(tmp_path, Runner()) == 2
    assert "no_run" in capsys.readouterr().err
    (tmp_path / ".git").mkdir()
    assert invoke(tmp_path, Runner()) == 2
    assert "private_in_repo" in capsys.readouterr().err
    assert not (tmp_path / "pr-meta.json").exists()


def test_c12_write_failure_preserves_previous(work, monkeypatch):
    import mcqweekly.collect_pr_meta as module
    output = work / "pr-meta.json"
    output.write_text("old")
    def fail(*args):
        raise OSError("private details")
    monkeypatch.setattr(module, "replace_atomically", fail)
    assert invoke(work, Runner()) == 2
    assert output.read_text() == "old"
