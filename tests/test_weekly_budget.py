"""mcq-weekly budget (#80 追加 2): run and select check core quota before live gh calls; the check itself is not a gh call.

Fake runners and fake clock only. The quota answers come from a queue; once it is empty the quota is plentiful.
"""

import json

from mcqweekly.cli import main
from weekly_helpers import FROM, QUOTA_PLENTY, TO, list_runner, write_repos
from test_weekly_run import GraphqlRunner, R1, R2, T1, pop_file, read_run

RESET_IN = 60


class Clock:
    def __init__(self, start=1_000_000.0):
        self.now = start
        self.sleeps: list[float] = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def quota(remaining, reset):
    return json.dumps({"resources": {"core": {"limit": 5000, "remaining": remaining, "reset": int(reset)}}}), "", 0


class Budget:
    """Wraps a fake gh runner. `gh api rate_limit` answers from `answers` first, then plentiful; everything else goes to inner."""

    def __init__(self, inner, answers=()):
        self.inner = inner
        self.answers = list(answers)
        self.quota_calls = 0

    def __call__(self, argv):
        if argv[:3] == ["gh", "api", "rate_limit"]:
            self.quota_calls += 1
            return self.answers.pop(0) if self.answers else QUOTA_PLENTY
        return self.inner(argv)


def test_run_below_min_remaining_sleeps_until_reset_then_fetches(tmp_path):
    clock = Clock()
    reset = clock.now + RESET_IN
    pop = pop_file(tmp_path)
    inner = GraphqlRunner()
    runner = Budget(inner, [quota(100, reset), quota(5000, reset + 3600)])
    code = main(["run", "--population", str(pop), "--work", str(tmp_path / "w"), "--min-interval", "0",
                 "--min-remaining", "2500"], runner=runner, sleeper=clock.sleep, time_func=clock.time)
    assert code == 0
    assert clock.sleeps == [RESET_IN + 1.0]
    run = read_run(tmp_path / "w", "001")
    assert (run["quota_checks"], run["rate_limit_waits"], run["fetched"]) == (2, 1, 1)


def test_select_below_min_remaining_sleeps_until_reset_then_lists(tmp_path):
    clock = Clock()
    reset = clock.now + RESET_IN
    repos = write_repos(tmp_path / "repos.json", [R1])
    inner = list_runner({R1: []})
    runner = Budget(inner, [quota(100, reset), quota(5000, reset + 3600)])
    out = tmp_path / "p.json"
    code = main(["select", "--repos", str(repos), "--from", FROM, "--to", TO, "--as-of", TO, "--out", str(out),
                 "--min-interval", "0", "--min-remaining", "2500"], runner=runner, sleeper=clock.sleep, time_func=clock.time)
    assert code == 0
    assert clock.sleeps == [RESET_IN + 1.0]
    assert runner.quota_calls == 2
    assert len(inner.calls) == 1, "one gh issue list; the quota query is not in the calls"
    assert json.loads(out.read_text(encoding="utf-8"))["repos"][0]["status"] == "ok"


def test_rate_limit_queries_are_not_gh_calls(tmp_path):
    pop = pop_file(tmp_path)
    inner = GraphqlRunner()
    runner = Budget(inner)
    assert main(["run", "--population", str(pop), "--work", str(tmp_path / "w"), "--min-interval", "0"],
                runner=runner) == 0
    run = read_run(tmp_path / "w", "001")
    assert runner.quota_calls == 1
    assert run["quota_checks"] == 1
    assert run["gh_calls"] == len(inner.calls) and run["gh_calls"] > 0


def test_run_quota_rate_limited_fails_the_ticket_not_the_whole_run(tmp_path):
    pop = pop_file(tmp_path)
    inner = GraphqlRunner()
    runner = Budget(inner, [("", "gh: slow down (HTTP 429)", 1)])
    assert main(["run", "--population", str(pop), "--work", str(tmp_path / "w"), "--min-interval", "0"],
                runner=runner) == 3
    assert inner.calls == [], "no live fetch once the budget check was refused"
    run = read_run(tmp_path / "w", "001")
    assert run["failed"] == [{"ticket": T1, "stage": "fetch", "code": "rate_limited"}]
    assert (tmp_path / "w" / "out.json").exists()


def test_select_quota_rate_limited_marks_that_repo_list_failed(tmp_path):
    repos = write_repos(tmp_path / "repos.json", [R1, R2])
    runner = Budget(list_runner({R1: [], R2: []}), [("", "gh: slow down (HTTP 429)", 1)])
    out = tmp_path / "p.json"
    code = main(["select", "--repos", str(repos), "--from", FROM, "--to", TO, "--as-of", TO, "--out", str(out),
                 "--min-interval", "0"], runner=runner)
    assert code == 3
    statuses = {r["repo"]: r["status"] for r in json.loads(out.read_text(encoding="utf-8"))["repos"]}
    assert statuses == {R1: "list_failed", R2: "ok"}
