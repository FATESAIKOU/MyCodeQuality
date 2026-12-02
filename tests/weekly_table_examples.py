"""#97: build `docs/examples/weekly-table/` from the real `mcq-weekly collect` path.

The tables are not hand-written: a fake gh (text listing, zip download, issue list) and synthetic
snapshots/config/cost inputs are fed to `mcqweekly.collect`, and the bytes are taken from the run it
publishes (`runs/001/table.json` and `table.md`, i.e. build_table plus collect's own
failed_tickets / provisional_tickets / notes). Everything is synthetic (`acme/widgets`).

Run this file to rewrite the examples (an installed editable checkout needs no PYTHONPATH):

    PYTHONPATH=src python3 tests/weekly_table_examples.py

`tests/test_table_examples.py` regenerates the same bytes and compares them with the files.
"""

import hashlib
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

from mcqweekly.cli import main
from taskquality.conventions import DEFAULT_CONFIG
from weekly_helpers import FROM, TO, issue_row, write_repos

REPO = "acme/widgets"
SLUG = "acme.widgets"  # repo_slug: owner.repo, lowercase
DAY = "20261122"  # the UTC day the tickets closed; inside [FROM, TO)
CLOSED = "2026-11-22T10:00:00Z"
CREATED = "2026-11-25T01:00:00Z"  # artifact created_at (after the window; names carry the day)

HEAD_A = "1111111" + "a" * 33
HEAD_B = "2222222" + "b" * 33
HEAD_C = "3333333" + "c" * 33
HEAD_D = "4444444" + "d" * 33

EXAMPLES = Path(__file__).resolve().parent.parent / "docs" / "examples" / "weekly-table"

# group -> (table.json, table.md, expected collect exit code)
GROUPS = {
    "big": ("table.json", "table.md", 3),
    "small": ("table-small.json", "table-small.md", 0),
}


# --- synthetic snapshots, artifacts and gh ------------------------------------------------------------


def dump(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, indent=2).encode("utf-8")


def pr(number: int, ticket: int, *, created: str, merged: str, head: str, comments=(), ci_runs=()) -> dict:
    return {
        "id": f"{REPO}#{number}",
        "title": f"widget change {number}",
        "body": f"Closes #{ticket}",
        "state": "closed",
        "created_at": created,
        "merged_at": merged,
        "closed_at": merged,
        "head_sha": head,
        "comments": list(comments),
        "reviews": [],
        "ci_runs": list(ci_runs),
    }


def verdict(comment_id: int, at: str, conclusion: str, head: str) -> dict:
    """One review comment first line in the built-in grammar (§2). A conclusion outside
    pass_verdicts/fail_verdicts is the whitelist guard case (#97 wants one such row)."""
    return {"id": comment_id, "created_at": at,
            "first_line": f"審查：vendor/model-x 結論：{conclusion}（head {head}）"}


def ci_run(run_id: int, at: str, head: str, conclusion: str = "success",
           jobs: list[dict] | None = None, total_count: int | None = None) -> dict:
    run = {"run_id": run_id, "workflow": "ci", "event": "pull_request", "head_sha": head,
           "run_attempt": 1, "created_at": at, "status": "completed", "conclusion": conclusion}
    # #101: `jobs` is omitted for an old snapshot (no job data -> null cells); present (`[]` allowed) is new data.
    if jobs is not None:
        run["jobs"] = list(jobs)
    if total_count is not None:
        run["jobs_total_count"] = total_count
    return run


def job(started: str, completed: str, *, status: str = "completed", conclusion: str = "success") -> dict:
    """One job's four snapshot keys (synthetic)."""
    return {"status": status, "conclusion": conclusion, "started_at": started, "completed_at": completed}


def snapshot(number: int, prs: list[dict]) -> dict:
    return {"kind": "taskquality-snapshot", "schema_version": 1, "ticket": f"{REPO}#{number}", "prs": prs}


def cost_input(number: int, pr_number: int) -> dict:
    return {
        "kind": "taskquality-input",
        "schema_version": 1,
        "ticket": f"{REPO}#{number}",
        "usage": [
            {"pr": f"{REPO}#{pr_number}", "role": "impl", "provider": "vendor", "model": "model-x",
             "input_tokens": 120000, "output_tokens": 8000, "cache_read_tokens": 90000,
             "cache_write_tokens": 4000, "cost_micro_usd": 410000, "weighted_micro_units": 120000},
            {"pr": f"{REPO}#{pr_number}", "role": "review", "provider": "vendor", "model": "model-y",
             "input_tokens": 40000, "output_tokens": 2000, "cache_read_tokens": 30000,
             "cache_write_tokens": 0, "cost_micro_usd": 90000, "weighted_micro_units": 40000},
        ],
    }


def task_name(number: int, state: str = "final") -> str:
    return f"mcq-task--{SLUG}--i{number}--{DAY}--{state}--abcdef01"


def artifact_row(aid: int, name: str) -> dict:
    return {"id": aid, "name": name, "created_at": CREATED, "expired": False}


def artifact_zip(snap: dict, *, report_version: int = 2, config: dict | None = None,
                 sha_override: str | None = None) -> bytes:
    """A well-formed task artifact. sha_override breaks the snapshot's sha256 (verify failure)."""
    members = {
        "taskquality-snapshot.json": (dump(snap), "taskquality-snapshot", 1),
        "taskquality-config.json": (dump(config or DEFAULT_CONFIG), "taskquality-config", 1),
        "taskquality-report.json": (dump({"kind": "taskquality-report", "schema_version": report_version,
                                          "tool_version": "0.7.1", "ticket": snap["ticket"]}),
                                   "taskquality-report", report_version),
    }
    files = []
    for name, (body, kind, version) in sorted(members.items()):
        digest = sha_override if (sha_override and name == "taskquality-snapshot.json") else hashlib.sha256(body).hexdigest()
        files.append({"kind": kind, "name": name, "schema_version": version, "sha256": digest})
    index = {"kind": "mcq-report-index", "schema_version": 1, "report": "task", "repo": REPO,
             "ticket": snap["ticket"], "rev": None, "target": None, "search_repos": [REPO], "files": files}
    out = {name: body for name, (body, _kind, _version) in members.items()}
    out["index.json"] = dump(index)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, body in out.items():
            zf.writestr(name, body)
    return buf.getvalue()


class FakeGh:
    """Text and binary gh answerer: artifact pages, artifacts zips and `gh issue list`. No network."""

    def __init__(self, listing: dict, zips: dict, issues: dict):
        self.listing = listing
        self.zips = zips
        self.issues = issues
        self.calls: list[list[str]] = []
        self.byte_calls: list[list[str]] = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv[:3] == ["gh", "api", "rate_limit"]:
            return json.dumps({"resources": {"core": {"limit": 5000, "remaining": 5000, "reset": 0}}}), "", 0
        if argv[:3] == ["gh", "issue", "list"]:
            return json.dumps(self.issues[argv[argv.index("-R") + 1]]), "", 0
        if argv[:3] == ["gh", "api", "--paginate"]:
            repo = argv[-1][len("repos/"):].split("/actions/")[0]
            return "\n".join(json.dumps({"total_count": len(page), "artifacts": page}) for page in self.listing[repo]), "", 0
        raise AssertionError(f"unexpected gh call: {argv[:4]}")

    def run_bytes(self, argv):
        self.byte_calls.append(list(argv))
        return self.zips[int(argv[2].split("/")[-2])], b"", 0


# --- the two scenarios --------------------------------------------------------------------------------


def _collect(tmp: Path, gh: FakeGh, repos: list[str], costs: Path | None, work: str) -> int:
    repos_file = write_repos(tmp / "repos.json", repos)
    argv = ["collect", "--repos", str(repos_file), "--from", FROM, "--to", TO,
            "--work", str(tmp / work), "--min-interval", "0"]
    if costs is not None:
        argv += ["--costs", str(costs)]
    return main(argv, runner=gh, sleeper=lambda _seconds: None, time_func=lambda: 0.0)


def _big(tmp: Path) -> int:
    """Three rows (normal / provisional / null review metric), a failed artifact, a no_artifact ticket and
    an artifact outside the c/d population. Exit 3 (incomplete)."""
    normal = snapshot(101, [pr(1001, 101, created="2026-11-20T02:00:00Z", merged="2026-11-21T06:00:00Z",
                               head=HEAD_A, comments=[verdict(1, "2026-11-20T04:00:00Z", "可以 merge", HEAD_A)],
                               ci_runs=[ci_run(9001, "2026-11-20T03:00:00Z", HEAD_A, jobs=[
                                   job("2026-11-20T03:00:10Z", "2026-11-20T03:02:10Z"),
                                   job("2026-11-20T03:00:15Z", "2026-11-20T03:01:16Z", conclusion="failure"),
                               ], total_count=2)])])
    provisional = snapshot(102, [pr(1002, 102, created="2026-11-20T06:00:00Z", merged="2026-11-21T09:00:00Z",
                                    head=HEAD_B,
                                    comments=[verdict(2, "2026-11-20T08:00:00Z", "要修", HEAD_B),
                                              verdict(3, "2026-11-20T09:00:00Z", "可以 merge", HEAD_B)],
                                    ci_runs=[ci_run(9002, "2026-11-20T07:00:00Z", HEAD_B, jobs=[], total_count=0)])])
    # #103 keeps an old snapshot (no `jobs` key): the CI cost cells are null and the note says why.
    guarded = snapshot(103, [pr(1003, 103, created="2026-11-20T10:00:00Z", merged="2026-11-21T12:00:00Z",
                                head=HEAD_C,
                                comments=[verdict(4, "2026-11-20T12:00:00Z", "再看看", HEAD_C)],
                                ci_runs=[ci_run(9003, "2026-11-20T11:00:00Z", HEAD_C)])])
    broken = snapshot(104, [pr(1004, 104, created="2026-11-20T14:00:00Z", merged="2026-11-21T15:00:00Z",
                               head=HEAD_D,
                               comments=[verdict(5, "2026-11-20T16:00:00Z", "可以 merge", HEAD_D)],
                               ci_runs=[ci_run(9004, "2026-11-20T15:00:00Z", HEAD_D)])])
    outside = snapshot(106, [pr(1006, 106, created="2026-11-20T18:00:00Z", merged="2026-11-21T18:00:00Z",
                                head=HEAD_D,
                                comments=[verdict(6, "2026-11-20T19:00:00Z", "可以 merge", HEAD_D)],
                                ci_runs=[ci_run(9006, "2026-11-20T18:30:00Z", HEAD_D)])])

    listing = {REPO: [[
        artifact_row(4001, task_name(101)),
        artifact_row(4002, task_name(102, "prov")),  # provisional
        artifact_row(4003, task_name(103)),
        artifact_row(4004, task_name(104)),
        artifact_row(4006, task_name(106)),
    ]]}
    zips = {
        4001: artifact_zip(normal),
        4002: artifact_zip(provisional),
        4003: artifact_zip(guarded),
        4004: artifact_zip(broken, sha_override="0" * 64),  # failed(stage=verify, code=file_sha256)
        4006: artifact_zip(outside),
    }
    issues = {REPO: [
        issue_row(101, CLOSED), issue_row(102, CLOSED), issue_row(103, CLOSED),
        issue_row(104, CLOSED),
        issue_row(105, CLOSED),                     # closed, no artifact -> no_artifact
        issue_row(106, CLOSED, ("bug",)),           # artifact exists but outside the c/d population
    ]}
    costs = tmp / "costs"
    costs.mkdir()
    (costs / "acme__widgets__101.json").write_text(json.dumps(cost_input(101, 1001)), encoding="utf-8")
    return _collect(tmp, FakeGh(listing, zips, issues), [REPO], costs, work="big")


def _small(tmp: Path) -> int:
    """Two rows, complete: a normal ticket and a provisional one. Exit 0."""
    normal = snapshot(201, [pr(2001, 201, created="2026-11-20T02:00:00Z", merged="2026-11-21T06:00:00Z",
                               head=HEAD_A, comments=[verdict(11, "2026-11-20T04:00:00Z", "可以 merge", HEAD_A)],
                               ci_runs=[ci_run(9101, "2026-11-20T03:00:00Z", HEAD_A, jobs=[
                                   job("2026-11-20T03:00:10Z", "2026-11-20T03:01:40Z"),
                               ], total_count=1)])])
    provisional = snapshot(202, [pr(2002, 202, created="2026-11-20T08:00:00Z", merged="2026-11-21T09:00:00Z",
                                    head=HEAD_B, comments=[verdict(12, "2026-11-20T09:00:00Z", "通過", HEAD_B)],
                                    ci_runs=[ci_run(9102, "2026-11-20T08:30:00Z", HEAD_B, jobs=[
                                        job("2026-11-20T08:30:10Z", "2026-11-20T08:30:40Z"),
                                        job("2026-11-20T08:30:20Z", "2026-11-20T08:30:50Z"),
                                    ], total_count=2)])])
    listing = {REPO: [[
        artifact_row(5001, task_name(201)),
        artifact_row(5002, task_name(202, "prov")),
    ]]}
    zips = {5001: artifact_zip(normal), 5002: artifact_zip(provisional)}
    issues = {REPO: [issue_row(201, CLOSED), issue_row(202, CLOSED)]}
    costs = tmp / "costs"
    costs.mkdir()
    (costs / "acme__widgets__201.json").write_text(json.dumps(cost_input(201, 2001)), encoding="utf-8")
    return _collect(tmp, FakeGh(listing, zips, issues), [REPO], costs, work="small")


def build_examples(root: Path) -> dict:
    """Run both scenarios under `root` and return {group: {"exit": int, "files": {name: bytes}}}."""
    out = {}
    for group, build in (("big", _big), ("small", _small)):
        tmp = root / group
        tmp.mkdir(parents=True)
        exit_code = build(tmp)
        run = tmp / ("big" if group == "big" else "small") / "runs" / "001"
        json_name, md_name, expected = GROUPS[group]
        out[group] = {
            "exit": exit_code,
            "expected_exit": expected,
            "files": {json_name: (run / "table.json").read_bytes(), md_name: (run / "table.md").read_bytes()},
        }
    return out


def write_examples() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        built = build_examples(Path(tmp))
    EXAMPLES.mkdir(parents=True, exist_ok=True)
    for group in GROUPS:
        assert built[group]["exit"] == built[group]["expected_exit"], built[group]["exit"]
        for name, body in built[group]["files"].items():
            (EXAMPLES / name).write_bytes(body)


if __name__ == "__main__":
    write_examples()
    print(f"wrote {', '.join(n for g in GROUPS.values() for n in g[:2])} to {EXAMPLES}", file=sys.stderr)
