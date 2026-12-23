"""mcq-weekly collect (#80): artifact choice, verification, cache, offline rescore, missing check, pacing, publish.

Everything here is synthetic: a fake gh (text and binary), a fake clock, synthetic zips. Nothing touches the network.
Contract ids C-n and extra-test numbers are in the test names (see the table in REPORT-collect.md).
"""

import hashlib
import io
import json
import os
import stat
import tempfile
import time
import zipfile
from pathlib import Path

import pytest

import mcqweekly._artifacts as artifacts_mod
import mcqweekly.collect as collect_mod
from mcqreport.common import ToolError
from mcqreport.compare import compare_tables
from mcqreport.names import repo_slug
from mcqweekly.cli import main
from mcqweekly.pacing import Pacer, RateLimitStop, is_rate_limited
from mcqweekly.shared import find_cost_file
from taskquality.fetch import fetch_snapshot
from weekly_helpers import FROM, GRAPHQL_EMPTY, TO, issue_row, write_repos

R1 = "acme/alpha"
R2 = "acme/beta"
CLOSED = "2026-11-22T10:00:00Z"
DAY = "20261122"
CREATED = "2026-11-25T01:00:00Z"


# --- synthetic data ---------------------------------------------------------------------------------

class GraphqlEmpty:
    """Lets fetch_snapshot build a real, empty snapshot (no PRs) without any network call."""

    def __call__(self, argv):
        return GRAPHQL_EMPTY, "", 0


_SNAPSHOTS: dict[str, dict] = {}


def snapshot_for(ticket: str) -> dict:
    if ticket not in _SNAPSHOTS:
        with tempfile.TemporaryDirectory() as tmp:
            _SNAPSHOTS[ticket] = fetch_snapshot(ticket, out_path=Path(tmp) / "s.json", search_repos=[ticket.rsplit("#", 1)[0]],
                                                runner=GraphqlEmpty(), sleeper=lambda s: None, time_func=lambda: 0.0)
    return _SNAPSHOTS[ticket]


def dump(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, indent=2).encode("utf-8")


def task_name(repo: str, n: int, day: str = DAY, state: str = "final", digest: str = "abcdef01") -> str:
    return f"mcq-task--{repo_slug(repo)}--i{n}--{day}--{state}--{digest}"


def artifact_row(aid: int, name: str, created: str = CREATED, expired: bool = False) -> dict:
    return {"id": aid, "name": name, "created_at": created, "expired": expired}


def artifact_zip(repo: str, n: int, *, sha_override: str | None = None, index_ticket: str | None = None,
                 index_repo: str | None = None, config: bytes | None = None, extra=(), omit=(),
                 snap_ticket: str | None = None, snapshot: dict | None = None,
                 index_schema: dict | None = None) -> bytes:
    """A well-formed task artifact: index.json plus snapshot, config and an old-version report (its numbers are never read).
    snap_ticket / snapshot replace the snapshot's ticket or whole body (for the snapshot-vs-index and shape checks).
    index_schema sets the files[] schema_version per kind (default 1)."""
    ticket = f"{repo}#{n}"
    snap = snapshot if snapshot is not None else snapshot_for(snap_ticket or ticket)
    members = {
        "taskquality-snapshot.json": (dump(snap), "taskquality-snapshot"),
        "taskquality-config.json": (config if config is not None else dump(_default_config()), "taskquality-config"),
        "taskquality-report.json": (dump({"kind": "taskquality-report", "schema_version": 1, "tool_version": "old-0.0",
                                          "ticket": ticket}), "taskquality-report"),
    }
    files = []
    for name, (body, kind) in sorted(members.items()):
        if name in omit:
            continue
        digest = sha_override if (sha_override and name == "taskquality-snapshot.json") else hashlib.sha256(body).hexdigest()
        files.append({"kind": kind, "name": name, "schema_version": (index_schema or {}).get(kind, 1), "sha256": digest})
    index = {"kind": "mcq-report-index", "schema_version": 1, "report": "task", "repo": index_repo or repo,
             "ticket": index_ticket or ticket, "rev": None, "target": None, "search_repos": [repo], "files": files}
    out = {name: body for name, (body, _kind) in members.items() if name not in omit}
    out["index.json"] = dump(index)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, body in out.items():
            zf.writestr(name, body)
        for name, body in extra:
            zf.writestr(name, body)
    return buf.getvalue()


def _default_config() -> dict:
    from taskquality.conventions import DEFAULT_CONFIG
    return DEFAULT_CONFIG


class FakeGh:
    """Text and binary fake gh. Answers are keyed by repo or artifact id; a value may be a (stdout, stderr, code) tuple."""

    def __init__(self, *, listing=None, issues=None, zips=None, quota=None):
        self.listing = listing or {}
        self.issues = issues or {}
        self.zips = zips or {}
        self.quota = quota  # dict remaining/reset, or None for a comfortable quota
        self.calls: list[list[str]] = []
        self.byte_calls: list[list[str]] = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv[:3] == ["gh", "api", "rate_limit"]:
            if callable(self.quota):
                return self.quota()
            remaining, reset = (self.quota or {}).get("remaining", 5000), (self.quota or {}).get("reset", 2_000_000_000)
            return json.dumps({"resources": {"core": {"limit": 5000, "remaining": remaining, "reset": reset}}}), "", 0
        if argv[:3] == ["gh", "issue", "list"]:
            repo = argv[argv.index("-R") + 1]
            answer = self.issues.get(repo, [])
            if isinstance(answer, tuple):
                return answer
            return json.dumps(answer), "", 0
        if argv[:2] == ["gh", "api"] and "--paginate" in argv:
            repo = argv[-1][len("repos/"):].split("/actions/")[0]
            answer = self.listing.get(repo, [])
            if isinstance(answer, tuple):
                return answer
            return "\n".join(json.dumps({"total_count": len(p), "artifacts": p}) for p in answer), "", 0
        raise AssertionError(f"unexpected gh call: {argv[:4]}")

    def run_bytes(self, argv):
        self.byte_calls.append(list(argv))
        aid = int(argv[2].split("/")[-2])
        answer = self.zips.get(aid)
        if answer is None:
            return b"", b"gh: not found (HTTP 404)", 1
        if isinstance(answer, tuple):
            return answer
        return answer, b"", 0


class Clock:
    def __init__(self, start=1_000_000.0):
        self.now = start
        self.sleeps: list[float] = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def write_repo_list(tmp_path, repos=(R1,)):
    return write_repos(tmp_path / "repos.json", list(repos))


def collect(tmp_path, gh, repos=(R1,), extra=(), work="w", clock=None, window=(FROM, TO)):
    repos_file = write_repo_list(tmp_path, repos)
    argv = ["collect", "--repos", str(repos_file), "--from", window[0], "--to", window[1],
            "--work", str(tmp_path / work), "--min-interval", "0"] + list(extra)
    kwargs = {"runner": gh}
    if clock is not None:
        kwargs.update(sleeper=clock.sleep, time_func=clock.time)
    return main(argv, **kwargs)


def run_dir(tmp_path, work="w", n="001"):
    return tmp_path / work / "runs" / n


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def out_current(tmp_path, work="w"):
    return load(tmp_path / work / "out.json")["current"]


def table_of(tmp_path, work="w", n="001"):
    return load(run_dir(tmp_path, work, n) / "table.json")


def run_of(tmp_path, work="w", n="001"):
    return load(run_dir(tmp_path, work, n) / "run.json")


def listed_ok(*rows):
    return [list(rows)]


# --- C-1: arguments, window, paths: exit 2 before any gh call ----------------------------------------

@pytest.mark.parametrize("window", [
    ("2026-11-21T01:00:00Z", TO),        # from is not a day boundary
    (FROM, "2026-11-28T12:00:00Z"),      # to is not a day boundary
    (TO, FROM),                          # reversed
    (FROM, FROM),                        # from == to
])
def test_c1_window_must_be_utc_day_boundaries_exit2_without_gh(tmp_path, window):
    gh = FakeGh()
    assert collect(tmp_path, gh, window=window) == 2
    assert gh.calls == [] and gh.byte_calls == []


@pytest.mark.parametrize("extra", [["--min-interval", "-1"], ["--min-remaining", "-1"], ["--min-interval", "nan"],
                                   ["--min-remaining", "2.5"]])
def test_c1_pacing_arguments_are_validated_exit2_and_runner_not_called(tmp_path, extra):
    gh = FakeGh()
    assert collect(tmp_path, gh, extra=extra) == 2
    assert gh.calls == [] and gh.byte_calls == []


def test_c1_work_and_costs_inside_git_worktree_are_refused(tmp_path):
    repo = tmp_path / "clone"
    (repo / ".git").mkdir(parents=True)
    gh = FakeGh()
    assert collect(tmp_path, gh, work="clone/w") == 2
    costs_file = tmp_path / "costs-file.json"
    costs_file.write_text("{}", encoding="utf-8")
    assert collect(tmp_path, gh, extra=["--costs", str(costs_file)]) == 2
    assert gh.calls == []


# --- C-2: name filter, window, selection order ---------------------------------------------------------

def test_c2_name_filter_window_and_choice_order(tmp_path):
    gh = FakeGh(
        listing={R1: listed_ok(
            artifact_row(10, task_name(R1, 1, state="prov"), created="2026-11-26T00:00:00Z"),
            artifact_row(11, task_name(R1, 1, state="final"), created="2026-11-25T00:00:00Z"),  # final beats newer prov
            artifact_row(12, task_name(R1, 2, state="prov", digest="11111111"), created="2026-11-24T00:00:00Z"),
            artifact_row(13, task_name(R1, 2, state="prov", digest="22222222"), created="2026-11-27T00:00:00Z"),  # newest prov
            artifact_row(14, task_name(R1, 3, day="20261128"), created=CREATED),  # day == to: excluded
            artifact_row(15, "mcq-task--acme.other--i4--20261122--final--abcdef01", created=CREATED),  # other repo prefix
            artifact_row(16, "something-else", created=CREATED),
        )},
        zips={11: artifact_zip(R1, 1), 13: artifact_zip(R1, 2)},
    )
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    fetched = sorted(int(c[2].split("/")[-2]) for c in gh.byte_calls)
    assert fetched == [11, 13]
    assert sorted(r["ticket"] for r in table_of(tmp_path)["rows"]) == [f"{R1}#1", f"{R1}#2"]


def test_c2_all_expired_is_expired_and_not_no_artifact(tmp_path):
    gh = FakeGh(
        listing={R1: listed_ok(artifact_row(20, task_name(R1, 5), expired=True))},
        issues={R1: [issue_row(5, CLOSED)]},
    )
    assert collect(tmp_path, gh) == 3
    reasons = table_of(tmp_path)["incomplete_reasons"]
    assert reasons == [{"ticket": f"{R1}#5", "reason": "expired"}]
    assert gh.byte_calls == []


# --- C-3: zip safety, private cache, atomic extraction, symlink refusal ---------------------------------

def _evil_zip(name: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, b"{}")
    return buf.getvalue()


def test_extra1_zip_slip_and_symlink_entries_rejected_nothing_written_outside(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    bad_names = ["../evil.json", "/etc/passwd", "a\\b.json", "sub/x.json"]
    gh = FakeGh(listing={R1: listed_ok(artifact_row(31, task_name(R1, 1)))}, zips={31: _evil_zip(bad_names[0])})
    for i, name in enumerate(bad_names, start=1):
        gh.zips[31] = _evil_zip(name)
        assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
        assert table_of(tmp_path, n=f"{i:03d}")["failed_tickets"] == [
            {"ticket": f"{R1}#1", "stage": "download", "code": "zip_unsafe_entry"}]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("index.json")
        info.external_attr = (0o120777 & 0xFFFF) << 16
        zf.writestr(info, b"index.json")
    gh.zips[31] = buf.getvalue()
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path, n="005")["failed_tickets"][0]["code"] == "zip_symlink"
    assert not (tmp_path / "w" / "artifacts" / "31").exists()
    assert list(outside.iterdir()) == []
    assert not (tmp_path / "evil.json").exists()


def test_c3_non_utf8_zip_bytes_go_through_binary_path_without_decode_error(tmp_path):
    """Extra test 2: raw 0xff 0xfe bytes are not text. The binary path returns them, and the failure is a bad zip, not a crash."""
    gh = FakeGh(listing={R1: listed_ok(artifact_row(32, task_name(R1, 1)))},
                zips={32: b"\xff\xfe\x00\x80 not a zip \xff"})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"][0]["code"] == "bad_zip"
    assert gh.byte_calls and gh.byte_calls[0][:3] == ["gh", "api", "repos/acme/alpha/actions/artifacts/32/zip"]


def test_extra3_interrupted_extraction_does_not_poison_cache(tmp_path, monkeypatch):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(33, task_name(R1, 1)))}, zips={33: artifact_zip(R1, 1)})
    real = artifacts_mod._read_member
    calls = {"n": 0}

    def flaky(zf, info):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("synthetic disk error")
        return real(zf, info)

    monkeypatch.setattr(artifacts_mod, "_read_member", flaky)
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert not (tmp_path / "w" / "artifacts" / "33").exists()
    assert not (tmp_path / "w" / "artifacts" / "33.tmp").exists()
    monkeypatch.setattr(artifacts_mod, "_read_member", real)
    assert collect(tmp_path, gh, extra=["--no-missing-check"], work="w") == 0


def test_extra3_cache_permissions_are_tightened_on_reuse(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(34, task_name(R1, 1)))}, zips={34: artifact_zip(R1, 1)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    cache = tmp_path / "w" / "artifacts" / "34"
    os.chmod(cache, 0o755)
    for entry in cache.iterdir():
        os.chmod(entry, 0o644)
    gh.byte_calls.clear()
    assert collect(tmp_path, gh, extra=["--no-missing-check"], work="w") == 0
    assert gh.byte_calls == [], "a valid cache is not downloaded again"
    assert stat.S_IMODE(os.stat(cache).st_mode) == 0o700
    assert all(stat.S_IMODE(os.stat(e).st_mode) == 0o600 for e in cache.iterdir())


def test_c3_symlink_at_artifact_cache_path_is_exit2(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(35, task_name(R1, 1)))}, zips={35: artifact_zip(R1, 1)})
    (tmp_path / "w" / "artifacts").mkdir(parents=True)
    os.symlink(tmp_path, tmp_path / "w" / "artifacts" / "35")
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 2


# --- C-4: index.json and sha256, names not trusted --------------------------------------------------------

@pytest.mark.parametrize("kwargs, code", [
    ({"index_ticket": f"{R1}#2"}, "index_ticket"),
    ({"index_repo": "acme/other"}, "index_repo"),
    ({"sha_override": "0" * 64}, "file_sha256"),
    ({"omit": ("taskquality-snapshot.json",)}, "files_missing_kind"),
])
def test_c4_index_and_sha256_failures_are_verify_failures(tmp_path, kwargs, code):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(40, task_name(R1, 1)))}, zips={40: artifact_zip(R1, 1, **kwargs)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": code}]


def test_c4_ticket_number_in_name_must_match_index(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(41, task_name(R1, 7)))}, zips={41: artifact_zip(R1, 1)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#7", "stage": "verify", "code": "index_ticket"}]


# --- C-5: offline rescore from the artifact's own snapshot and config --------------------------------------

def test_c5_artifact_old_report_is_rescored_with_current_version(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(50, task_name(R1, 1)))}, zips={50: artifact_zip(R1, 1)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    row = table_of(tmp_path)["rows"][0]
    assert row["tool_version"] != "old-0.0"
    assert row["tool_version"] is not None


def test_c5_cost_error_is_isolated_to_the_ticket(tmp_path):
    costs = tmp_path / "costs"
    costs.mkdir(mode=0o700)
    (costs / "acme__alpha__1.json").write_text(json.dumps({"kind": "taskquality-input", "schema_version": 1, "ticket": f"{R1}#9"}), encoding="utf-8")
    gh = FakeGh(listing={R1: listed_ok(artifact_row(51, task_name(R1, 1)), artifact_row(52, task_name(R1, 2)))},
                zips={51: artifact_zip(R1, 1), 52: artifact_zip(R1, 2)})
    assert collect(tmp_path, gh, extra=["--no-missing-check", "--costs", str(costs)]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "cost_input", "code": "ticket_mismatch"}]
    assert [r["ticket"] for r in table_of(tmp_path)["rows"]] == [f"{R1}#2"]


# --- C-6: missing check, no_artifact, list failures, --no-missing-check -----------------------------------

def test_c6_closed_ticket_without_artifact_is_no_artifact_and_notes_say_so(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(60, task_name(R1, 1)))},
                zips={60: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED), issue_row(3, CLOSED, ("bug",))]})
    assert collect(tmp_path, gh) == 3
    t = table_of(tmp_path)
    assert t["incomplete_reasons"] == [{"ticket": f"{R1}#2", "reason": "no_artifact"}]
    assert "tickets closed before workflow adoption have no artifact" in t["notes"]
    assert t["rows"][0]["closed_at"] == CLOSED


def test_c6_repo_artifact_list_failure_is_repo_level_and_others_continue(tmp_path):
    gh = FakeGh(
        listing={R1: listed_ok(artifact_row(61, task_name(R1, 1))), R2: ("", "gh: boom (HTTP 500)", 1)},
        zips={61: artifact_zip(R1, 1)},
        issues={R1: [issue_row(1, CLOSED)]},
    )
    assert collect(tmp_path, gh, repos=(R1, R2)) == 3
    t = table_of(tmp_path)
    assert t["incomplete_reasons"] == [{"repo": R2, "reason": "list_failed"}]
    assert [r["ticket"] for r in t["rows"]] == [f"{R1}#1"]


def test_c6_no_missing_check_makes_no_issue_call_and_closed_at_is_null(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(62, task_name(R1, 1)))}, zips={62: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED)]})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    assert not any(c[:3] == ["gh", "issue", "list"] for c in gh.calls)
    assert table_of(tmp_path)["rows"][0]["closed_at"] is None
    assert run_of(tmp_path)["missing_check"] == "off"


# --- C-7: table only gains top-level keys; compare reads it ----------------------------------------------

def test_c7_table_keeps_format_and_adds_top_level_keys_only(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(70, task_name(R1, 1)), artifact_row(71, task_name(R1, 2, state="prov")))},
                zips={70: artifact_zip(R1, 1), 71: artifact_zip(R1, 2)},
                issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED)]})  # #2 must be in the c/d population (M3)
    assert collect(tmp_path, gh) == 0
    t = table_of(tmp_path)
    assert t["kind"] == "mcq-weekly-table" and t["schema_version"] == 2  # D-13: the table follows the report version
    assert t["incomplete"] is False and t["incomplete_reasons"] == []
    assert t["provisional_tickets"] == 1
    assert t["failed_tickets"] == []
    assert t["notes"] == ["cross-repo PRs are not counted (search_repos = own repo)"]
    assert set(t) >= {"kind", "schema_version", "tool_version", "window", "incomplete", "incomplete_reasons", "rows", "summary", "flags",
                      "failed_tickets", "provisional_tickets", "notes"}


@pytest.mark.parametrize("index_version, ok", [(1, True), (2, True), (3, False)])
def test_c24_index_taskquality_report_accepts_1_and_2_only(tmp_path, index_version, ok):
    """C-24: index files[] taskquality-report takes 1 and 2 (collect re-scores; the report body is not read)."""
    gh = FakeGh(listing={R1: listed_ok(artifact_row(410, task_name(R1, 1)))},
                zips={410: artifact_zip(R1, 1, index_schema={"taskquality-report": index_version})},
                issues={R1: [issue_row(1, CLOSED)]})
    rc = collect(tmp_path, gh, extra=["--no-missing-check"])
    t = table_of(tmp_path)
    if ok:
        assert rc == 0
        assert t["failed_tickets"] == []
        assert t["schema_version"] == 2
        assert all("report_schema_version" not in r for r in t["rows"])
    else:
        assert rc == 3
        assert t["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": "files_bad_shape"}]


def test_extra9_collect_table_reads_in_compare_end_to_end(tmp_path):
    """Extra test 9: a complete and an incomplete collect table go into compare_tables without errors; the warnings fire."""
    complete = FakeGh(listing={R1: listed_ok(artifact_row(80, task_name(R1, 1)))}, zips={80: artifact_zip(R1, 1)},
                      issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, complete, work="before") == 0
    incomplete = FakeGh(listing={R1: listed_ok(artifact_row(81, task_name(R1, 1)))}, zips={81: artifact_zip(R1, 1)},
                        issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED)]})
    assert collect(tmp_path, incomplete, work="after") == 3
    before, after = table_of(tmp_path, "before"), table_of(tmp_path, "after")
    out = compare_tables(before, after)
    assert "after_incomplete" in out["warnings"]
    assert "before_incomplete" not in out["warnings"]


# --- C-8: pacing, quota pauses, rate-limit stop, plain 403 ------------------------------------------------

def test_c8_pacer_spaces_gh_calls_and_never_paces_rate_limit(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(time, "monotonic", clock.time)  # #86: call spacing reads time.monotonic; the fake clock stands in for it
    calls = []

    def inner(argv):
        calls.append(argv)
        return ("{}", "", 0)

    pacer = Pacer(inner, None, min_interval=3, min_remaining=0, time_func=clock.time, sleeper=clock.sleep)
    pacer(["gh", "issue", "list"])
    pacer(["gh", "issue", "list"])  # 0 s after the first: must wait 3 s
    pacer(["gh", "api", "rate_limit"])  # never paced
    assert clock.sleeps == [3.0]
    assert pacer.interval_sleeps == 1


def test_c8_quota_below_min_remaining_sleeps_until_reset_then_continues(tmp_path):
    clock = Clock()
    answers = iter([(100, clock.now + 60), (5000, clock.now + 3600)])

    def quota():
        remaining, reset = next(answers)
        return json.dumps({"resources": {"core": {"limit": 5000, "remaining": remaining, "reset": int(reset)}}}), "", 0

    gh = FakeGh(quota=quota, listing={R1: listed_ok()})
    assert collect(tmp_path, gh, clock=clock, extra=["--min-remaining", "2500"]) == 0
    assert clock.sleeps and 60 <= clock.sleeps[0] <= 62
    assert run_of(tmp_path)["rate_limit_waits"] == 1


def test_c8_rate_limit_stops_publishes_partial_and_marks_remaining_repos(tmp_path):
    """Extra test 8: a 429 on the second repo stops collect at once (no retry), keeps repo 1, marks repo 2 and 3, exit 3."""
    R3 = "acme/gamma"
    gh = FakeGh(
        listing={R1: listed_ok(artifact_row(90, task_name(R1, 1))), R2: ("", "gh: slow down (HTTP 429)", 1),
                 R3: listed_ok(artifact_row(92, task_name(R3, 1)))},
        zips={90: artifact_zip(R1, 1)},
        issues={R1: [issue_row(1, CLOSED)]},
    )
    assert collect(tmp_path, gh, repos=(R1, R2, R3)) == 3
    t, r = table_of(tmp_path), run_of(tmp_path)
    assert t["incomplete"] is True
    assert {"repo": R2, "reason": "rate_limited"} in t["incomplete_reasons"]
    assert {"repo": R3, "reason": "rate_limited"} in t["incomplete_reasons"]
    assert [row["ticket"] for row in t["rows"]] == [f"{R1}#1"]
    assert r["rate_limit_stop"] == "rate_limited" and r["exit_code"] == 3
    assert not any(c[2].endswith("/92/zip") for c in gh.byte_calls)
    assert out_current(tmp_path) == "runs/001"


def test_c8_plain_403_fails_only_that_repo(tmp_path):
    gh = FakeGh(
        listing={R1: (("", "gh: Resource not accessible by integration (HTTP 403)", 1),),
                 R2: listed_ok(artifact_row(93, task_name(R2, 1)))},
        zips={93: artifact_zip(R2, 1)},
    )
    assert collect(tmp_path, gh, repos=(R1, R2), extra=["--no-missing-check"]) == 3
    t = table_of(tmp_path)
    assert {"repo": R1, "reason": "list_failed"} in t["incomplete_reasons"]
    assert [r["ticket"] for r in t["rows"]] == [f"{R2}#1"]
    assert run_of(tmp_path)["rate_limit_stop"] is None


def test_c8_quota_unreadable_stops_as_quota_unknown_not_a_guess(tmp_path):
    gh = FakeGh(quota=lambda: ("not json", "", 0), listing={R1: listed_ok()})
    assert collect(tmp_path, gh) == 3
    assert run_of(tmp_path)["rate_limit_stop"] == "quota_unknown"
    assert table_of(tmp_path)["incomplete_reasons"] == [{"repo": R1, "reason": "quota_unknown"}]


# --- L1: a successful binary body is never decoded; a failure with a rate-limit stderr still stops -------------

class WatchedBytes(bytes):
    """Bytes that record every decode() call, so a test can see whether the rate-limit check decoded a body."""
    decoded: list = []

    def decode(self, *args, **kwargs):
        WatchedBytes.decoded.append(len(self))
        return super().decode(*args, **kwargs)


def test_l1_successful_zip_body_with_non_utf8_bytes_is_never_decoded(tmp_path):
    WatchedBytes.decoded = []
    body = WatchedBytes(b"PK\x03\x04" + b"\xff\xfe\x80" * 4096)
    clock = Clock()
    pacer = Pacer(None, lambda argv: (body, b"", 0), min_interval=0, min_remaining=0, time_func=clock.time,
                  sleeper=clock.sleep, stop_on_rate_limit=True)
    out, _err, code = pacer.run_bytes(["gh", "api", "repos/acme/alpha/actions/artifacts/1/zip"])
    assert code == 0 and out is body
    assert WatchedBytes.decoded == []


def test_l1_small_success_json_error_body_is_still_checked(tmp_path):
    WatchedBytes.decoded = []
    body = WatchedBytes(b'{"errors":[{"type":"RATE_LIMITED","message":"API rate limit exceeded"}]}')
    assert is_rate_limited(body, b"", 0) is True
    assert WatchedBytes.decoded  # the HTTP/ or small-JSON candidate is decoded and matched


def test_l1_nonzero_with_rate_limit_stderr_still_stops_the_binary_path(tmp_path):
    clock = Clock()
    pacer = Pacer(None, lambda argv: (b"", b"gh: API rate limit exceeded (HTTP 403)", 1), min_interval=0, min_remaining=0,
                  time_func=clock.time, sleeper=clock.sleep, stop_on_rate_limit=True)
    with pytest.raises(RateLimitStop):
        pacer.run_bytes(["gh", "api", "repos/acme/alpha/actions/artifacts/1/zip"])


# --- C-9: determinism and atomic publish ------------------------------------------------------------------

def test_c9_repo_order_listing_order_and_tie_do_not_change_products(tmp_path):
    """Extra test 5 as well: two finals with the same created_at, reversed in the listing, pick the same id."""
    tie_a = artifact_row(101, task_name(R1, 1, digest="aaaaaaaa"), created=CREATED)
    tie_b = artifact_row(102, task_name(R1, 1, digest="bbbbbbbb"), created=CREATED)
    zips = {101: artifact_zip(R1, 1), 102: artifact_zip(R1, 1, extra=[("note.txt", b"x")])}  # 102 wins the tie, and is broken
    issues = {R1: [issue_row(1, CLOSED)], R2: [issue_row(2, CLOSED)]}
    gh_a = FakeGh(listing={R1: listed_ok(tie_a, tie_b), R2: listed_ok(artifact_row(103, task_name(R2, 2)))},
                  zips={**zips, 103: artifact_zip(R2, 2)}, issues=issues)
    gh_b = FakeGh(listing={R1: listed_ok(tie_b, tie_a), R2: listed_ok(artifact_row(103, task_name(R2, 2)))},
                  zips={**zips, 103: artifact_zip(R2, 2)}, issues=issues)
    assert collect(tmp_path, gh_a, repos=(R1, R2), work="a") == 3
    assert collect(tmp_path, gh_b, repos=(R2, R1), work="b") == 3
    assert sorted(p.name for p in (tmp_path / "a/runs/001/reports").iterdir()) == \
        sorted(p.name for p in (tmp_path / "b/runs/001/reports").iterdir())
    for name in ("table.json", "table.md"):
        assert (tmp_path / "a/runs/001" / name).read_bytes() == (tmp_path / "b/runs/001" / name).read_bytes()
    for p in (tmp_path / "a/runs/001/reports").iterdir():
        assert p.read_bytes() == (tmp_path / "b/runs/001/reports" / p.name).read_bytes()
    assert [c[2].split("/")[-2] for c in gh_a.byte_calls if "/zip" in c[2] and c[2].split("/")[-2] in ("101", "102")] == ["102"]
    assert table_of(tmp_path, "a")["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": "unlisted_file"}]


def test_c9_cached_rerun_gives_same_table_bytes(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(110, task_name(R1, 1)))}, zips={110: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh) == 0
    assert collect(tmp_path, FakeGh(listing=gh.listing, issues=gh.issues), work="w") == 0
    for name in ("table.json", "table.md"):
        assert (tmp_path / "w/runs/001" / name).read_bytes() == (tmp_path / "w/runs/002" / name).read_bytes()


# --- C-10: stderr privacy and exit codes ------------------------------------------------------------------

def test_c10_stderr_has_no_pr_or_issue_text(tmp_path, capsys):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(120, task_name(R1, 1)))}, zips={120: _evil_zip("../evil.json")},
                issues={R1: [issue_row(1, CLOSED)]})
    collect(tmp_path, gh)
    err = capsys.readouterr().err
    assert "alpha" not in err and "evil" not in err and "acme" not in err
    assert err.startswith("mcq-weekly: collect exit=3")


# --- C-11: private locations only -------------------------------------------------------------------------

def test_c11_work_outside_repo_is_required_and_default_tmp_location_is_accepted(tmp_path):
    repo = tmp_path / "ci-checkout"
    (repo / ".git").mkdir(parents=True)
    runner_temp = tmp_path / "runner_temp"
    runner_temp.mkdir()
    gh = FakeGh(listing={R1: listed_ok()})
    assert collect(tmp_path, gh, work="ci-checkout/w") == 2
    assert collect(tmp_path, gh, work=str(runner_temp.relative_to(tmp_path) / "mcq-work")) == 0


# --- C-12: read-only gh use -------------------------------------------------------------------------------

def test_c12_only_reads_are_made_to_gh(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(130, task_name(R1, 1)))}, zips={130: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh) == 0
    for argv in gh.calls + gh.byte_calls:
        assert argv[0] == "gh"
        assert "-X" not in argv and "--method" not in argv and "-f" not in argv and "-F" not in argv
        assert not any(a in ("POST", "PUT", "PATCH", "DELETE") for a in argv)
    assert all(c[:2] == ["gh", "api"] or c[:3] == ["gh", "issue", "list"] for c in gh.calls)


# --- C-13: budget defaults and run.json fields ------------------------------------------------------------

def test_c13_defaults_are_3_seconds_and_2500_and_run_json_records_them(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(140, task_name(R1, 1)))}, zips={140: artifact_zip(R1, 1)})
    repos_file = write_repo_list(tmp_path)
    assert main(["collect", "--repos", str(repos_file), "--from", FROM, "--to", TO, "--work", str(tmp_path / "w"),
                 "--no-missing-check"], runner=gh, sleeper=lambda s: None, time_func=lambda: 0.0) == 0
    r = run_of(tmp_path)
    assert (r["min_interval"], r["min_remaining"]) == (3, 2500)
    for key in ("gh_calls", "gh_api_calls", "downloads", "cache_hits", "rate_limit_waits", "missing_check", "exit_code"):
        assert key in r
    assert r["downloads"] == 1 and r["cache_hits"] == 0 and r["gh_calls"] == 2


# --- C-14: costs: missing is null, bad file isolated ------------------------------------------------------

def test_c14_missing_cost_file_is_fine_and_null_usage_bad_file_is_isolated(tmp_path):
    costs = tmp_path / "costs"
    costs.mkdir(mode=0o700)
    (costs / "acme__alpha__2.json").write_text("{ not json", encoding="utf-8")
    gh = FakeGh(listing={R1: listed_ok(artifact_row(141, task_name(R1, 1)), artifact_row(142, task_name(R1, 2)))},
                zips={141: artifact_zip(R1, 1), 142: artifact_zip(R1, 2)})
    assert collect(tmp_path, gh, extra=["--no-missing-check", "--costs", str(costs)]) == 3
    t = table_of(tmp_path)
    assert t["failed_tickets"][0]["stage"] == "cost_input"
    assert [r["ticket"] for r in t["rows"]] == [f"{R1}#1"]
    assert t["rows"][0]["usage"] is None


# --- C-15: publish set -------------------------------------------------------------------------------------

def test_c15_run_directory_holds_only_the_table_products_not_artifacts(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(150, task_name(R1, 1)))}, zips={150: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh) == 0
    names = sorted(p.name for p in run_dir(tmp_path).iterdir())
    assert names == ["reports", "run.json", "table.json", "table.md"]
    assert not any("taskquality" in p.name or "index" in p.name for p in (run_dir(tmp_path) / "reports").iterdir())
    assert not (run_dir(tmp_path) / "population.json").exists()


# --- C-16: exit 3 publishes; exit 2 never switches out.json -----------------------------------------------

def test_c16_exit3_publishes_and_exit2_keeps_previous_out_json(tmp_path, monkeypatch):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(160, task_name(R1, 1)))}, zips={160: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED)]})
    assert collect(tmp_path, gh) == 3
    assert out_current(tmp_path) == "runs/001"
    before = (tmp_path / "w/out.json").read_bytes()

    def broken(*args, **kwargs):
        raise ToolError("write_failed", "synthetic disk full")

    monkeypatch.setattr(collect_mod, "publish", broken)
    assert collect(tmp_path, gh) == 2
    assert (tmp_path / "w/out.json").read_bytes() == before


# --- C-17: cost file names -------------------------------------------------------------------------------

def test_c17_both_cost_name_forms_are_found_and_short_lowercase_wins(tmp_path):
    costs = tmp_path / "costs"
    costs.mkdir()
    good_short = {"kind": "taskquality-input", "schema_version": 1, "ticket": "Acme/Alpha#1"}
    bad_long = {"kind": "taskquality-input", "schema_version": 1, "ticket": "Acme/Alpha#9"}
    (costs / "acme__alpha__1.json").write_text(json.dumps(good_short), encoding="utf-8")
    (costs / "Acme__Alpha__1.taskquality-input.json").write_text(json.dumps(bad_long), encoding="utf-8")
    assert find_cost_file(costs, "Acme/Alpha#1") == costs / "acme__alpha__1.json"
    (costs / "acme__alpha__1.json").unlink()
    assert find_cost_file(costs, "Acme/Alpha#1") == costs / "Acme__Alpha__1.taskquality-input.json"
    (costs / "Acme__Alpha__1.taskquality-input.json").unlink()
    assert find_cost_file(costs, "Acme/Alpha#1") is None


def test_c17_long_name_is_read_through_the_collect_path(tmp_path):
    costs = tmp_path / "costs"
    costs.mkdir()
    (costs / "Acme__Alpha__1.taskquality-input.json").write_text(
        json.dumps({"kind": "taskquality-input", "schema_version": 1, "ticket": "Acme/Alpha#9"}), encoding="utf-8")
    gh = FakeGh(listing={"Acme/Alpha": listed_ok(artifact_row(170, task_name("Acme/Alpha", 1)))},
                zips={170: artifact_zip("Acme/Alpha", 1)})
    assert collect(tmp_path, gh, repos=("Acme/Alpha",), extra=["--no-missing-check", "--costs", str(costs)]) == 3
    assert table_of(tmp_path)["failed_tickets"][0]["code"] == "ticket_mismatch"


def test_c17_name_with_path_characters_is_refused(tmp_path):
    with pytest.raises(ToolError) as info:
        find_cost_file(tmp_path, "a\\b/c#1")
    assert info.value.code == "bad_cost_name"


# --- extra 4, 6, 7, 10 -----------------------------------------------------------------------------------

def test_extra4_expired_prov_beside_valid_final_is_success_not_expired(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(180, task_name(R1, 1, state="prov"), expired=True),
                                       artifact_row(181, task_name(R1, 1, state="final")))},
                zips={181: artifact_zip(R1, 1)}, issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh) == 0
    assert table_of(tmp_path)["incomplete_reasons"] == []


def test_extra6_bad_config_fails_that_ticket_as_verify_not_internal_error(tmp_path):
    bad_cfg = json.dumps({"kind": "taskquality-config"}).encode("utf-8")  # no schema_version: invalid
    gh = FakeGh(listing={R1: listed_ok(artifact_row(190, task_name(R1, 1)), artifact_row(191, task_name(R1, 2)))},
                zips={190: artifact_zip(R1, 1, config=bad_cfg), 191: artifact_zip(R1, 2)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    t = table_of(tmp_path)
    assert t["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": "config_bad_shape"}]
    assert [r["ticket"] for r in t["rows"]] == [f"{R1}#2"]


def test_extra6_missing_config_entry_in_files_is_verify_failure(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(192, task_name(R1, 1)))},
                zips={192: artifact_zip(R1, 1, omit=("taskquality-config.json",))})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"][0]["stage"] == "verify"


# --- M1: schema_version per kind in index.json files[] (config takes 1 and 2; snapshot and report only 1) -------

def v2_config() -> dict:
    """A config v2 as docs/periodic.md describes it: a started label and no PR CI."""
    return dict(_default_config(), schema_version=2, started_label="in-progress", ci_required=False)


def test_m1_config_v2_index_and_file_pass_collect_and_publish(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(400, task_name(R1, 1)))},
                zips={400: artifact_zip(R1, 1, config=dump(v2_config()), index_schema={"taskquality-config": 2})},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    t = table_of(tmp_path)
    assert t["failed_tickets"] == []
    assert [r["ticket"] for r in t["rows"]] == [f"{R1}#1"]


@pytest.mark.parametrize("index_version, code", [(4, "files_bad_shape"), (1, "config_bad_shape")])
def test_m1_config_schema_4_is_verify_failure(tmp_path, index_version, code):
    # schema 3 is accepted since #140 (config v3); 4 is the first unknown version
    cfg = dump(dict(_default_config(), schema_version=4))
    gh = FakeGh(listing={R1: listed_ok(artifact_row(401, task_name(R1, 1)))},
                zips={401: artifact_zip(R1, 1, config=cfg, index_schema={"taskquality-config": index_version})})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": code}]


@pytest.mark.parametrize("index_version, code", [(2, "files_bad_shape"), (1, "snapshot_kind")])
def test_m1_snapshot_schema_2_is_verify_failure(tmp_path, index_version, code):
    snap = dict(snapshot_for(f"{R1}#1"), schema_version=2)
    gh = FakeGh(listing={R1: listed_ok(artifact_row(402, task_name(R1, 1)))},
                zips={402: artifact_zip(R1, 1, snapshot=snap, index_schema={"taskquality-snapshot": index_version})})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": code}]


@pytest.mark.parametrize("index_version, file_version", [(1, 2), (2, 1)])
def test_m1_config_file_schema_must_match_index_entry(tmp_path, index_version, file_version):
    cfg = dump(dict(_default_config(), schema_version=file_version))
    gh = FakeGh(listing={R1: listed_ok(artifact_row(403, task_name(R1, 1)))},
                zips={403: artifact_zip(R1, 1, config=cfg, index_schema={"taskquality-config": index_version})})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": "config_schema_mismatch"}]


def test_extra7_repo_500_and_1000_row_truncation_are_isolated(tmp_path):
    """Extra test 7: R1 artifact listing 500 → list_failed; R2 closed list at 1000 rows → truncated; R3 completes."""
    R3 = "acme/gamma"
    ineligible = [issue_row(i, CLOSED, ("bug",)) for i in range(1, 1001)]
    gh = FakeGh(
        listing={R1: ("", "gh: boom (HTTP 500)", 1), R2: listed_ok(), R3: listed_ok(artifact_row(195, task_name(R3, 1)))},
        zips={195: artifact_zip(R3, 1)},
        issues={R2: ineligible, R3: [issue_row(1, CLOSED)]},
    )
    assert collect(tmp_path, gh, repos=(R1, R2, R3)) == 3
    t = table_of(tmp_path)
    assert {"repo": R1, "reason": "list_failed"} in t["incomplete_reasons"]
    assert {"repo": R2, "reason": "truncated"} in t["incomplete_reasons"]
    assert [r["ticket"] for r in t["rows"]] == [f"{R3}#1"]


def test_extra10_nonday_reversed_and_bad_pacing_never_call_runner(tmp_path):
    repos_file = write_repo_list(tmp_path)
    cases = [
        ["--from", "2026-11-21T01:00:00Z", "--to", TO],
        ["--from", TO, "--to", FROM],
        ["--from", FROM, "--to", TO, "--min-interval", "-1"],
        ["--from", FROM, "--to", TO, "--min-remaining", "-1"],
    ]
    for case in cases:
        gh = FakeGh()
        argv = ["collect", "--repos", str(repos_file), "--work", str(tmp_path / "w")] + case
        assert main(argv, runner=gh) == 2, case
        assert gh.calls == [] and gh.byte_calls == [], case


# --- offline: manifest, cache, no gh -------------------------------------------------------------------

def test_offline_without_manifest_is_exit2_and_offline_with_manifest_uses_cache_only(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(200, task_name(R1, 1)))}, zips={200: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    repos_file = write_repo_list(tmp_path)
    argv = ["collect", "--repos", str(repos_file), "--from", FROM, "--to", TO, "--work", str(tmp_path / "w"), "--min-interval", "0"]
    assert main(argv + ["--offline"], runner=FakeGh()) == 2
    assert main(argv, runner=gh) == 0
    offline = FakeGh()
    assert main(argv + ["--offline"], runner=offline) == 0
    assert offline.calls == [] and offline.byte_calls == []
    assert run_of(tmp_path, n="002")["missing_check"] == "skipped"
    assert run_of(tmp_path, n="002")["gh_calls"] == 0


def test_offline_missing_cache_is_failed_offline_missing(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(201, task_name(R1, 1)))}, zips={201: artifact_zip(R1, 1)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    import shutil
    shutil.rmtree(tmp_path / "w/artifacts/201")
    assert collect(tmp_path, FakeGh(), extra=["--offline", "--no-missing-check"]) == 3
    assert table_of(tmp_path, n="002")["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "download", "code": "offline_missing"}]


def test_c1_select_and_run_pacing_arguments_are_validated_exit2_without_gh(tmp_path):
    from weekly_helpers import write_population
    repos_file = write_repo_list(tmp_path)
    pop = write_population(tmp_path / "p.json", [R1], [])
    for bad in (["--min-interval", "-1"], ["--min-remaining", "-1"], ["--min-interval", "inf"]):
        gh = FakeGh()
        select_argv = ["select", "--repos", str(repos_file), "--from", FROM, "--to", TO, "--as-of", TO,
                       "--out", str(tmp_path / "o.json")] + bad
        run_argv = ["run", "--population", str(pop), "--work", str(tmp_path / "rw")] + bad
        assert main(select_argv, runner=gh) == 2, bad
        assert main(run_argv, runner=gh) == 2, bad
        assert gh.calls == [] and gh.byte_calls == [], bad


# --- #80 fix round (REVIEW-collect): tests for the contract points that had no guard -----------------------

def test_a_collect_paces_gh_calls_at_the_default_min_interval(tmp_path, monkeypatch):
    """A: no --min-interval on the command line, so the default (3 s) must space every gh call except rate_limit."""
    clock = Clock()
    monkeypatch.setattr(time, "monotonic", clock.time)  # #86: call spacing reads time.monotonic; the fake clock stands in for it
    gh = FakeGh(listing={R1: listed_ok(artifact_row(300, task_name(R1, 1)))}, zips={300: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    repos_file = write_repo_list(tmp_path)
    assert main(["collect", "--repos", str(repos_file), "--from", FROM, "--to", TO, "--work", str(tmp_path / "w")],
                runner=gh, sleeper=clock.sleep, time_func=clock.time) == 0
    paced = [c for c in gh.calls if c[:3] != ["gh", "api", "rate_limit"]] + gh.byte_calls
    assert len(paced) == 3  # artifact list, issue list, zip
    assert clock.sleeps == [3.0, 3.0]
    assert run_of(tmp_path)["min_interval"] == 3


def test_d_snapshot_ticket_must_equal_index_ticket(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(301, task_name(R1, 1)))},
                zips={301: artifact_zip(R1, 1, snap_ticket=f"{R1}#2")})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": "snapshot_ticket"}]
    assert table_of(tmp_path)["rows"] == []


def test_f_default_zip_caps_are_the_documented_values():
    assert collect_mod.MAX_ZIP_BYTES == 32 * 2**20
    assert collect_mod.MAX_MEMBER_BYTES == 16 * 2**20
    assert collect_mod.MAX_TOTAL_BYTES == 32 * 2**20


def _zeros_zip(members: dict[str, int]) -> bytes:
    """Deflated zip of zero-filled members: big when uncompressed, tiny on disk."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, size in members.items():
            zf.writestr(name, b"\0" * size)
    return buf.getvalue()


def test_f_member_over_16_mib_is_refused_at_the_real_default_cap(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(302, task_name(R1, 1)))},
                zips={302: _zeros_zip({"big.bin": 17 * 2**20})})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "download", "code": "zip_too_large"}]
    assert not (tmp_path / "w" / "artifacts" / "302").exists()


def test_f_total_over_32_mib_is_refused_at_the_real_default_cap(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(303, task_name(R1, 1)))},
                zips={303: _zeros_zip({"a.bin": 12 * 2**20, "b.bin": 12 * 2**20, "c.bin": 12 * 2**20})})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "download", "code": "zip_too_large"}]
    assert not (tmp_path / "w" / "artifacts" / "303").exists()


def test_f_zip_over_its_cap_is_refused_before_it_is_read(tmp_path, monkeypatch):
    body = artifact_zip(R1, 1)
    monkeypatch.setattr(artifacts_mod, "MAX_ZIP_BYTES", len(body) - 1)
    gh = FakeGh(listing={R1: listed_ok(artifact_row(304, task_name(R1, 1)))}, zips={304: body})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "download", "code": "zip_too_large"}]


def test_g_download_checks_quota_before_each_zip(tmp_path):
    """G: the quota is read once for the repo and once more before the download. Low remaining at the second read
    must sleep until reset (61 s here), then download."""
    clock = Clock()
    script = [(5000, 0), (100, 1_000_060), (5000, 1_000_060)]

    def quota():
        remaining, reset = script.pop(0) if script else (5000, 1_000_060)
        return json.dumps({"resources": {"core": {"limit": 5000, "remaining": remaining, "reset": reset}}}), "", 0

    gh = FakeGh(quota=quota, listing={R1: listed_ok(artifact_row(305, task_name(R1, 1)))},
                zips={305: artifact_zip(R1, 1)}, issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh, clock=clock) == 0
    assert clock.sleeps == [61.0]
    assert run_of(tmp_path)["quota_checks"] == 3
    assert run_of(tmp_path)["rate_limit_waits"] == 1
    assert [r["ticket"] for r in table_of(tmp_path)["rows"]] == [f"{R1}#1"]


def test_h_artifact_dated_before_from_is_not_taken(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(306, task_name(R1, 1, day="20261120")))},
                zips={306: artifact_zip(R1, 1)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    assert gh.byte_calls == []
    assert table_of(tmp_path)["rows"] == []


def test_i_rate_limit_on_download_stops_and_marks_what_was_not_reached(tmp_path):
    """I: a download answered with a rate limit stops collect. The ticket hit and the tickets after it in that repo, and every
    later repo, are marked rate_limited; nothing else is fetched; the table is still published with exit 3."""
    gh = FakeGh(
        listing={R1: listed_ok(artifact_row(307, task_name(R1, 1)), artifact_row(308, task_name(R1, 2))),
                 R2: listed_ok(artifact_row(309, task_name(R2, 1)))},
        zips={307: (b"", b"gh: API rate limit exceeded (HTTP 403)", 1), 308: artifact_zip(R1, 2), 309: artifact_zip(R2, 1)},
        issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED)], R2: [issue_row(1, CLOSED)]},
    )
    assert collect(tmp_path, gh, repos=(R1, R2)) == 3
    t, r = table_of(tmp_path), run_of(tmp_path)
    assert [c[2].split("/")[-2] for c in gh.byte_calls] == ["307"]
    assert {"ticket": f"{R1}#1", "reason": "rate_limited"} in t["incomplete_reasons"]
    assert {"ticket": f"{R1}#2", "reason": "rate_limited"} in t["incomplete_reasons"]
    assert {"repo": R2, "reason": "rate_limited"} in t["incomplete_reasons"]
    assert t["rows"] == []
    assert r["rate_limit_stop"] == "rate_limited" and r["exit_code"] == 3


def test_j_snapshot_failing_validate_snapshot_is_verify_failure(tmp_path):
    bad = {**snapshot_for(f"{R1}#1"), "prs": "not-a-list"}
    gh = FakeGh(listing={R1: listed_ok(artifact_row(310, task_name(R1, 1)))}, zips={310: artifact_zip(R1, 1, snapshot=bad)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    assert table_of(tmp_path)["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": "snapshot_bad_shape"}]


def test_m_bad_cache_is_refetched_online_and_failed_offline(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(311, task_name(R1, 1)))}, zips={311: artifact_zip(R1, 1)})
    cache = tmp_path / "w" / "artifacts" / "311"
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    (cache / "taskquality-snapshot.json").write_bytes(b"tampered")
    gh.byte_calls.clear()
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0  # online: stale cache is dropped and fetched again
    assert len(gh.byte_calls) == 1
    (cache / "taskquality-snapshot.json").write_bytes(b"tampered again")
    offline = FakeGh()
    assert collect(tmp_path, offline, extra=["--offline", "--no-missing-check"]) == 3
    assert table_of(tmp_path, n="003")["failed_tickets"] == [{"ticket": f"{R1}#1", "stage": "verify", "code": "file_sha256"}]
    assert offline.byte_calls == []


def test_o_symlink_inside_cache_directory_is_exit2(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(312, task_name(R1, 1)))}, zips={312: artifact_zip(R1, 1)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    os.chmod(outside, 0o644)
    os.symlink(outside, tmp_path / "w" / "artifacts" / "312" / "extra.json")
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 2
    assert stat.S_IMODE(os.stat(outside).st_mode) == 0o644  # the link target was not chmod'ed through the link


# --- C-17 round 2 (H1): case-insensitive cost names, deterministic among spellings ----------------------

def test_c17_lowercase_ticket_finds_mixed_case_long_name(tmp_path):
    costs = tmp_path / "costs"
    costs.mkdir()
    path = costs / "Acme__Alpha__1.taskquality-input.json"
    path.write_text(json.dumps({"kind": "taskquality-input", "schema_version": 1, "ticket": "acme/alpha#1"}), encoding="utf-8")
    assert find_cost_file(costs, "acme/alpha#1") == path
    assert find_cost_file(costs, "Acme/Alpha#1") == path
    assert find_cost_file(costs, "acme/alpha#2") is None


def test_c17_mixed_case_long_name_is_loaded_through_collect(tmp_path):
    costs = tmp_path / "costs"
    costs.mkdir()
    (costs / "Acme__Alpha__1.taskquality-input.json").write_text(
        json.dumps({"kind": "taskquality-input", "schema_version": 1, "ticket": "acme/alpha#1", "usage": []}), encoding="utf-8")
    gh = FakeGh(listing={R1: listed_ok(artifact_row(313, task_name(R1, 1)))}, zips={313: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh, extra=["--costs", str(costs)]) == 0
    assert table_of(tmp_path)["rows"][0]["usage"] is not None  # loaded, not treated as missing


def test_c17_two_long_spellings_and_short_other_case_are_deterministic(tmp_path):
    costs = tmp_path / "costs"
    costs.mkdir()
    body = json.dumps({"kind": "taskquality-input", "schema_version": 1, "ticket": "acme/alpha#1"})
    (costs / "acme__alpha__1.taskquality-input.json").write_text(body, encoding="utf-8")
    (costs / "Acme__Alpha__1.taskquality-input.json").write_text(body, encoding="utf-8")
    assert find_cost_file(costs, "acme/alpha#1") == costs / "Acme__Alpha__1.taskquality-input.json"  # smallest name, either creation order
    (costs / "Acme__Alpha__1.json").write_text(body, encoding="utf-8")
    assert find_cost_file(costs, "acme/alpha#1") == costs / "Acme__Alpha__1.json"  # other-case short name beats any long name


# --- M1 / M3: lowercase keys inside collect; the population is the c/d closed tickets with artifacts ----

@pytest.mark.parametrize("repo_spelling, snapshot_spelling", [("acme/alpha", "Acme/Alpha"), ("Acme/Alpha", "acme/alpha")])
def test_m1_provisional_closed_at_and_cost_survive_repo_and_snapshot_case_differences(tmp_path, repo_spelling, snapshot_spelling):
    """M1: repos.json and the artifact/snapshot may differ in case in either direction; the keys inside collect are lowercase,
    and the row keeps the snapshot's spelling."""
    costs = tmp_path / "costs"
    costs.mkdir()
    (costs / "Acme__Alpha__1.taskquality-input.json").write_text(
        json.dumps({"kind": "taskquality-input", "schema_version": 1, "ticket": f"{snapshot_spelling}#1", "usage": []}),
        encoding="utf-8")
    gh = FakeGh(listing={repo_spelling: listed_ok(artifact_row(314, task_name(repo_spelling, 1, state="prov")))},
                zips={314: artifact_zip(snapshot_spelling, 1)}, issues={repo_spelling: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh, repos=(repo_spelling,), extra=["--costs", str(costs)]) == 0
    t = table_of(tmp_path)
    assert t["provisional_tickets"] == 1
    assert t["rows"][0]["ticket"] == f"{snapshot_spelling}#1"
    assert t["rows"][0]["closed_at"] == CLOSED
    assert t["rows"][0]["usage"] is not None


def test_m3_artifact_outside_c_d_population_is_skipped_and_noted(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(320, task_name(R1, 1)), artifact_row(321, task_name(R1, 2)))},
                zips={320: artifact_zip(R1, 1), 321: artifact_zip(R1, 2)},
                issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED, ("bug",))]})  # #2 has no level label
    assert collect(tmp_path, gh) == 0
    t = table_of(tmp_path)
    assert [r["ticket"] for r in t["rows"]] == [f"{R1}#1"]
    assert [c[2].split("/")[-2] for c in gh.byte_calls] == ["320"]  # #2 is not downloaded either
    assert "1 ticket with artifacts were outside the c/d population and skipped" in t["notes"]
    assert t["incomplete_reasons"] == []


def test_m3_no_missing_check_takes_every_artifact_and_notes_the_level_filter_is_off(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(322, task_name(R1, 1)))}, zips={322: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED, ("bug",))]})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    t = table_of(tmp_path)
    assert [r["ticket"] for r in t["rows"]] == [f"{R1}#1"]
    assert "level filter not applied (--no-missing-check)" in t["notes"]
    assert not any(c[:3] == ["gh", "issue", "list"] for c in gh.calls)


# --- #80 fix 2: offline replays the online population; issue-list failures; expired; cost lookup ----------

def _outside_population_gh(first_aid: int) -> FakeGh:
    """#1 is in the c/d population with an artifact; #2 has an artifact but only a `bug` label (outside)."""
    return FakeGh(listing={R1: listed_ok(artifact_row(first_aid, task_name(R1, 1)),
                                         artifact_row(first_aid + 1, task_name(R1, 2)))},
                  zips={first_aid: artifact_zip(R1, 1), first_aid + 1: artifact_zip(R1, 2)},
                  issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED, ("bug",))]})


def test_fix2_offline_replay_of_a_clean_online_run_is_exit0_with_the_same_rows_and_notes(tmp_path):
    assert collect(tmp_path, _outside_population_gh(330)) == 0
    offline = FakeGh()
    assert collect(tmp_path, offline, extra=["--offline"]) == 0
    assert offline.calls == [] and offline.byte_calls == []
    online, replay = table_of(tmp_path, n="001"), table_of(tmp_path, n="002")
    assert replay["rows"] == online["rows"]
    assert replay["notes"] == online["notes"]
    assert replay["incomplete_reasons"] == [] and replay["failed_tickets"] == []
    assert [r["ticket"] for r in replay["rows"]] == [f"{R1}#1"]
    assert "1 ticket with artifacts were outside the c/d population and skipped" in replay["notes"]
    assert "level filter not applied (--offline)" not in replay["notes"]


def test_fix2_offline_replay_of_an_online_run_with_no_artifact_repeats_the_same_reasons(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(335, task_name(R1, 1)), artifact_row(336, task_name(R1, 2)))},
                zips={335: artifact_zip(R1, 1), 336: artifact_zip(R1, 2)},
                issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED, ("bug",)), issue_row(3, CLOSED)]})
    assert collect(tmp_path, gh) == 3
    assert collect(tmp_path, FakeGh(), extra=["--offline"]) == 3
    online, replay = table_of(tmp_path, n="001"), table_of(tmp_path, n="002")
    assert replay["incomplete_reasons"] == online["incomplete_reasons"] == [{"ticket": f"{R1}#3", "reason": "no_artifact"}]
    assert replay["rows"] == online["rows"] and replay["notes"] == online["notes"]
    assert replay["failed_tickets"] == []


def test_fix2_no_missing_check_manifest_replays_every_artifact_with_the_offline_note(tmp_path):
    assert collect(tmp_path, _outside_population_gh(337), extra=["--no-missing-check"]) == 0
    offline = FakeGh()
    assert collect(tmp_path, offline, extra=["--offline"]) == 0
    t = table_of(tmp_path, n="002")
    assert [r["ticket"] for r in t["rows"]] == [f"{R1}#1", f"{R1}#2"]
    assert "level filter not applied (--offline)" in t["notes"]
    assert not any("outside the c/d population" in note for note in t["notes"])
    assert t["failed_tickets"] == []


def test_fix2_legacy_manifest_without_population_info_replays_every_artifact(tmp_path):
    gh = _outside_population_gh(338)
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0   # caches both artifacts
    assert collect(tmp_path, gh) == 0                                  # online with the check: manifest now has populations
    manifest = next((tmp_path / "w" / "manifests").glob("*.json"))
    doc = load(manifest)
    for rec in doc["lists"].values():
        rec.pop("population", None)                                    # what an older collect wrote
    manifest.write_text(json.dumps(doc), encoding="utf-8")
    assert collect(tmp_path, FakeGh(), extra=["--offline"]) == 0
    t = table_of(tmp_path, n="003")
    assert [r["ticket"] for r in t["rows"]] == [f"{R1}#1", f"{R1}#2"]
    assert "level filter not applied (--offline)" in t["notes"]
    assert t["failed_tickets"] == [] and t["incomplete_reasons"] == []


def test_fix2_issue_list_failure_takes_no_artifact_even_when_one_is_published(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(350, task_name(R1, 1)))}, zips={350: artifact_zip(R1, 1)},
                issues={R1: ("", "gh: boom (HTTP 500)", 1)})
    assert collect(tmp_path, gh) == 3
    t = table_of(tmp_path)
    assert t["rows"] == [] and gh.byte_calls == []
    assert t["incomplete_reasons"] == [{"repo": R1, "reason": "list_failed"}]
    assert run_of(tmp_path)["exit_code"] == 3
    assert "list_errors" not in run_of(tmp_path)  # #130 C-2: a population failure leaves no entry


def test_fix2_truncated_closed_list_takes_no_artifact_even_when_one_is_published(tmp_path):
    ineligible = [issue_row(i, CLOSED, ("bug",)) for i in range(1, 1001)]
    gh = FakeGh(listing={R1: listed_ok(artifact_row(351, task_name(R1, 1)))}, zips={351: artifact_zip(R1, 1)},
                issues={R1: ineligible})
    assert collect(tmp_path, gh) == 3
    t = table_of(tmp_path)
    assert t["rows"] == [] and gh.byte_calls == []
    assert t["incomplete_reasons"] == [{"repo": R1, "reason": "truncated"}]


def test_fix2_expired_artifact_outside_population_is_not_reported_but_inside_is(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(352, task_name(R1, 1)),
                                       artifact_row(353, task_name(R1, 2), expired=True),
                                       artifact_row(354, task_name(R1, 3), expired=True))},
                zips={352: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED, ("bug",)), issue_row(3, CLOSED)]})
    assert collect(tmp_path, gh) == 3
    t = table_of(tmp_path)
    assert t["incomplete_reasons"] == [{"ticket": f"{R1}#3", "reason": "expired"}]
    assert gh.byte_calls == [["gh", "api", f"repos/{R1}/actions/artifacts/352/zip"]]
    assert "1 ticket with artifacts were outside the c/d population and skipped" in t["notes"]


def test_fix2_unreadable_costs_directory_means_no_cost_file(tmp_path, monkeypatch):
    costs = tmp_path / "costs"
    costs.mkdir()

    def denied(path):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(os, "scandir", denied)
    assert find_cost_file(costs, f"{R1}#1") is None


def test_fix2_manifest_skipped_count_that_does_not_match_the_artifacts_is_exit2(tmp_path):
    assert collect(tmp_path, _outside_population_gh(339)) == 0
    manifest = next((tmp_path / "w" / "manifests").glob("*.json"))
    doc = load(manifest)
    doc["lists"][R1.lower()]["population"]["skipped_outside"] = 0  # the replay finds one outside artifact
    manifest.write_text(json.dumps(doc), encoding="utf-8")
    offline = FakeGh()
    assert collect(tmp_path, offline, extra=["--offline"]) == 2
    assert offline.calls == [] and offline.byte_calls == []


# --- #84: a rate limit on the population query (gh issue list) leaves that repo out of the manifest ------------------

def manifest_doc(tmp_path, work="w"):
    return load(next((tmp_path / work / "manifests").glob("*.json")))


def test_m84_population_rate_limit_takes_no_listing_for_that_repo_and_publishes_the_rest(tmp_path):
    """#84: R1 finishes; R2's issue list is rate limited (no listing recorded, R2 rate_limited); R3 is never reached (rate_limited).
    Offline replay has no population for R2 or R3, so it records list_failed for both and takes no artifact of theirs."""
    R3 = "acme/gamma"
    gh = FakeGh(
        listing={R1: listed_ok(artifact_row(380, task_name(R1, 1))), R2: listed_ok(artifact_row(381, task_name(R2, 1))),
                 R3: listed_ok(artifact_row(382, task_name(R3, 1)))},
        zips={380: artifact_zip(R1, 1), 381: artifact_zip(R2, 1)},
        issues={R1: [issue_row(1, CLOSED)], R2: ("", "gh: slow down (HTTP 429)", 1)},
    )
    assert collect(tmp_path, gh, repos=(R1, R2, R3)) == 3
    t, r = table_of(tmp_path), run_of(tmp_path)
    assert t["incomplete"] is True and r["exit_code"] == 3 and r["rate_limit_stop"] == "rate_limited"
    assert [row["ticket"] for row in t["rows"]] == [f"{R1}#1"]
    assert {"repo": R2, "reason": "rate_limited"} in t["incomplete_reasons"]
    assert {"repo": R3, "reason": "rate_limited"} in t["incomplete_reasons"]
    assert gh.byte_calls == [["gh", "api", f"repos/{R1}/actions/artifacts/380/zip"]]
    assert sorted(manifest_doc(tmp_path)["lists"]) == [R1.lower()], "R2 has no population, so its listing is not recorded"
    assert "population" in manifest_doc(tmp_path)["lists"][R1.lower()]
    assert out_current(tmp_path) == "runs/001"

    offline = FakeGh()
    assert collect(tmp_path, offline, repos=(R1, R2, R3), extra=["--offline"]) == 3
    assert offline.calls == [] and offline.byte_calls == []
    replay = table_of(tmp_path, n="002")
    assert [row["ticket"] for row in replay["rows"]] == [f"{R1}#1"]
    assert {"repo": R2, "reason": "list_failed"} in replay["incomplete_reasons"]
    assert {"repo": R3, "reason": "list_failed"} in replay["incomplete_reasons"]
    assert "level filter not applied (--offline)" not in replay["notes"]


def test_m84_rate_limited_repo_keeps_the_record_of_an_earlier_online_run_of_the_same_window(tmp_path):
    """#84 (the other allowed branch): the manifest keeps what an earlier online run recorded for this window and repos, so an
    offline replay of the rate-limited run still uses that population and listing (current behaviour, pinned here)."""
    ok = FakeGh(listing={R1: listed_ok(artifact_row(383, task_name(R1, 1)))}, zips={383: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, ok) == 0
    limited = FakeGh(listing={R1: listed_ok(artifact_row(383, task_name(R1, 1)))}, zips={383: artifact_zip(R1, 1)},
                     issues={R1: ("", "gh: slow down (HTTP 429)", 1)})
    assert collect(tmp_path, limited) == 3
    assert run_of(tmp_path, n="002")["rate_limit_stop"] == "rate_limited"
    assert manifest_doc(tmp_path)["lists"][R1.lower()]["population"]["status"] == "ok"

    assert collect(tmp_path, FakeGh(), extra=["--offline"]) == 0
    replay = table_of(tmp_path, n="003")
    assert [row["ticket"] for row in replay["rows"]] == [f"{R1}#1"]
    assert replay["incomplete_reasons"] == [] and replay["failed_tickets"] == []


# --- #85: the manifest moves into place only after publish succeeded ------------------------------------------------

def test_m85_failed_publish_leaves_manifest_and_out_json_byte_identical(tmp_path, monkeypatch):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(370, task_name(R1, 1)))}, zips={370: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh) == 0
    manifest = next((tmp_path / "w" / "manifests").glob("*.json"))
    before_manifest, before_out = manifest.read_bytes(), (tmp_path / "w" / "out.json").read_bytes()

    # The second run would change the manifest (a new artifact and ticket for R1) but its publish fails.
    changed = FakeGh(listing={R1: listed_ok(artifact_row(370, task_name(R1, 1)), artifact_row(371, task_name(R1, 2)))},
                     zips={370: artifact_zip(R1, 1), 371: artifact_zip(R1, 2)},
                     issues={R1: [issue_row(1, CLOSED), issue_row(2, CLOSED)]})

    def broken(*args, **kwargs):
        raise ToolError("write_failed", "synthetic disk full")

    monkeypatch.setattr(collect_mod, "publish", broken)
    assert collect(tmp_path, changed) == 2
    assert manifest.read_bytes() == before_manifest
    assert (tmp_path / "w" / "out.json").read_bytes() == before_out
    assert sorted(p.name for p in manifest.parent.iterdir()) == [manifest.name], "no staged leftovers"


def test_m85_failed_publish_on_the_first_run_leaves_no_manifest(tmp_path, monkeypatch):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(372, task_name(R1, 1)))}, zips={372: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})

    def broken(*args, **kwargs):
        raise ToolError("write_failed", "synthetic disk full")

    monkeypatch.setattr(collect_mod, "publish", broken)
    assert collect(tmp_path, gh) == 2
    assert list((tmp_path / "w" / "manifests").iterdir()) == []
    assert not (tmp_path / "w" / "out.json").exists()


def test_m85_manifest_write_failure_is_exit2_and_leaves_out_json_alone(tmp_path, monkeypatch):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(373, task_name(R1, 1)))}, zips={373: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh) == 0
    before_out = (tmp_path / "w" / "out.json").read_bytes()

    def no_space(path, text):
        raise ToolError("write_failed", "cannot write manifest: no space left on device")

    monkeypatch.setattr(collect_mod, "replace_atomically", no_space)
    assert collect(tmp_path, gh) == 2
    assert (tmp_path / "w" / "out.json").read_bytes() == before_out


def test_m85_success_writes_the_same_manifest_the_offline_replay_reads(tmp_path):
    gh = FakeGh(listing={R1: listed_ok(artifact_row(374, task_name(R1, 1)))}, zips={374: artifact_zip(R1, 1)},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh) == 0
    manifests = tmp_path / "w" / "manifests"
    assert sorted(p.name for p in manifests.iterdir()) == [p.name for p in manifests.glob("*.json")]
    assert collect(tmp_path, FakeGh(), extra=["--offline"]) == 0
    assert table_of(tmp_path, n="002")["rows"] == table_of(tmp_path, n="001")["rows"]


# --- #86: call spacing on time.monotonic; quota resets stay on the wall clock --------------------------------------

class TwoClocks:
    """A wall clock that can jump and a monotonic clock that only moves forward. A sleep advances both, as real time does."""

    def __init__(self):
        self.wall = 1_000_000.0
        self.mono = 50.0
        self.sleeps: list[float] = []

    def wall_time(self):
        return self.wall

    def mono_time(self):
        return self.mono

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.wall += seconds
        self.mono += seconds


def test_m86_wall_clock_set_back_does_not_change_the_call_interval(tmp_path, monkeypatch):
    clocks = TwoClocks()
    monkeypatch.setattr(time, "monotonic", clocks.mono_time)
    pacer = Pacer(lambda argv: ("{}", "", 0), None, min_interval=3, min_remaining=0, time_func=clocks.wall_time,
                  sleeper=clocks.sleep)
    pacer(["gh", "issue", "list"])
    clocks.mono += 1.0  # one real second passes
    clocks.wall -= 1000.0  # the system clock is set back
    pacer(["gh", "issue", "list"])
    assert clocks.sleeps == [2.0], "the full 3 s interval counted on the monotonic clock, minus the 1 s that passed"


def test_m86_wall_clock_set_forward_does_not_skip_the_call_interval(tmp_path, monkeypatch):
    clocks = TwoClocks()
    monkeypatch.setattr(time, "monotonic", clocks.mono_time)
    pacer = Pacer(lambda argv: ("{}", "", 0), None, min_interval=3, min_remaining=0, time_func=clocks.wall_time,
                  sleeper=clocks.sleep)
    pacer(["gh", "issue", "list"])
    clocks.wall += 1000.0  # the system clock jumps forward; no real time passes
    pacer(["gh", "issue", "list"])
    assert clocks.sleeps == [3.0]
    assert pacer.interval_sleeps == 1


def test_m86_quota_reset_sleep_is_still_computed_on_the_wall_clock(tmp_path, monkeypatch):
    clocks = TwoClocks()
    monkeypatch.setattr(time, "monotonic", clocks.mono_time)
    answers = iter([(100, int(clocks.wall + 60)), (5000, int(clocks.wall + 3600))])

    def quota(argv):
        remaining, reset = next(answers)
        return json.dumps({"resources": {"core": {"limit": 5000, "remaining": remaining, "reset": reset}}}), "", 0

    pacer = Pacer(quota, None, min_interval=0, min_remaining=2500, time_func=clocks.wall_time, sleeper=clocks.sleep)
    assert pacer.ensure_quota() == 5000
    assert clocks.sleeps == [61.0], "reset is epoch seconds: 60 s to reset on the wall clock, plus the 1 s margin"
    assert pacer.quota_pauses == 1


# ---- #101 PR-2, C-22: collect rescores from the snapshot and never calls the jobs endpoint ----------

def _jobs_snapshot(n: int, jobs: list[dict]) -> dict:
    """A valid synthetic snapshot for ticket `<R1>#n` with one PR and one completed run carrying jobs."""
    run = {
        "run_id": 9000 + n, "workflow": "ci", "event": "pull_request", "head_sha": "1" * 40,
        "run_attempt": 1, "created_at": "2026-11-20T03:00:00Z", "status": "completed",
        "conclusion": "success", "jobs": jobs, "jobs_total_count": len(jobs),
    }
    return {
        "kind": "taskquality-snapshot",
        "schema_version": 1,
        "ticket": f"{R1}#{n}",
        "prs": [{
            "id": f"{R1}#{n}", "title": f"widget change {n}", "body": f"Closes #{n}", "state": "closed",
            "created_at": "2026-11-20T02:00:00Z", "merged_at": "2026-11-21T06:00:00Z",
            "closed_at": "2026-11-21T06:00:00Z", "head_sha": "1" * 40,
            "comments": [], "reviews": [], "ci_runs": [run],
        }],
    }


def test_i101_collect_reuses_snapshot_without_jobs_calls(tmp_path):
    """C-22: collect rescores the snapshot offline (no /jobs call) and the table carries the three new columns."""
    snap = _jobs_snapshot(1, [
        {"status": "completed", "conclusion": "success",
         "started_at": "2026-11-20T03:00:10Z", "completed_at": "2026-11-20T03:02:10Z"},
        {"status": "completed", "conclusion": "failure",
         "started_at": "2026-11-20T03:00:15Z", "completed_at": "2026-11-20T03:01:16Z"},
    ])
    gh = FakeGh(listing={R1: listed_ok(artifact_row(900, task_name(R1, 1)))},
                zips={900: artifact_zip(R1, 1, snapshot=snap)},
                issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh) == 0
    row = table_of(tmp_path)["rows"][0]
    assert row["ci_runner_seconds"] == 181
    assert row["ci_billable_minutes"] == 4  # 120 s -> 2 min, 61 s -> 2 min
    assert row["ci_jobs_incomplete"] == 0
    summary = table_of(tmp_path)["summary"]
    assert summary["ci_runner_seconds"] == 181 and summary["ci_runner_seconds_null_rows"] == 0
    assert summary["ci_jobs_incomplete"] == 0
    assert not any("/jobs" in call[2] for call in gh.calls if len(call) > 2)
    assert not any("/jobs" in call[2] for call in gh.byte_calls if len(call) > 2)
    assert "| 181 | 4 |" in (run_dir(tmp_path) / "table.md").read_text(encoding="utf-8")


# ---- #130 C-1..C-8: run.json's list_errors (a whitelist summary of a failed artifact listing) --------------------

C130_STDERR = "gh: Resource not accessible by integration (HTTP 403)"


def c130_gh(code: int = 1, stderr: str = C130_STDERR) -> FakeGh:
    """R1's artifact listing fails with this exit code and stderr; R2 lists and takes one artifact normally."""
    return FakeGh(listing={R1: ("", stderr, code), R2: listed_ok(artifact_row(700, task_name(R2, 1)))},
                  zips={700: artifact_zip(R2, 1)},
                  issues={R2: [issue_row(1, CLOSED)]})


C130_RUN_KEYS = {
    "kind", "schema_version", "command", "tool_version", "window", "repos", "artifacts", "downloads", "cache_hits",
    "failed", "prs", "gh_calls", "gh_api_calls", "rate_limit_waits", "rate_limit_stop", "quota_checks", "min_interval",
    "min_remaining", "missing_check", "exit_code",
}


@pytest.mark.parametrize("code", [1, 2, -9])
def test_c130a_a_failed_listing_is_one_exit_nonzero_entry_with_the_gh_exit_code(tmp_path, code):
    """C-1 / C-2 / C-4 / C-7: one entry per failed listing, three keys, the gh exit code as a plain int."""
    assert collect(tmp_path, c130_gh(code), repos=(R1, R2)) == 3
    run = run_of(tmp_path)
    assert set(run["list_errors"]) == {R1}
    assert run["list_errors"][R1] == {"kind": "exit_nonzero", "exit_code": code, "summary": "HTTP 403"}
    assert len(run["list_errors"][R1]) == 3
    assert type(run["list_errors"][R1]["exit_code"]) is int
    assert set(run) == C130_RUN_KEYS | {"list_errors"}
    assert run["repos"] == [R1, R2]  # the key is the repo's own spelling, not lowercased
    reasons = {r["repo"]: r["reason"] for r in table_of(tmp_path)["incomplete_reasons"] if "repo" in r}
    assert reasons[R1] == "list_failed"
    assert [row["ticket"] for row in table_of(tmp_path)["rows"]] == [f"{R2}#1"]  # the other repo is unaffected


def test_c130b_unparsable_listing_is_bad_output_with_a_null_exit_code(tmp_path):
    """C-3: a ToolError out of parse_artifact_pages is bad_output, and only exit_nonzero carries an exit code."""
    assert collect(tmp_path, FakeGh(listing={R1: ("{not-json", "", 0)})) == 3
    assert run_of(tmp_path)["list_errors"] == {R1: {"kind": "bad_output", "exit_code": None, "summary": "bad_json"}}


# Synthetic secrets, spelled out by concatenation so no scanner reads them as a real credential.
C130_TOKEN = "gh" + "p_" + "A" * 36
C130_PAT = "github" + "_pat_" + "B" * 30
C130_BEARER = "C" * 32
C130_USERINFO = "D" * 32
C130_RANDOM = "E" * 40
C130_SECRETS = (C130_TOKEN, C130_PAT, C130_BEARER, C130_USERINFO, C130_RANDOM)
C130_CREDENTIAL_STDERR = (
    f"gh: bad credentials {C130_TOKEN} {C130_PAT}\n"
    f"Authorization: Bearer {C130_BEARER}\n"
    f"https://x-access-token:{C130_USERINFO}@github.com/acme/alpha/actions?token={C130_BEARER}\n"
    f"{C130_RANDOM}\n"
)


def test_c130c_credentials_in_the_listing_stderr_never_reach_run_json(tmp_path):
    """C-6: summary is built from a closed vocabulary, so not one byte of stderr or its markers is published."""
    assert collect(tmp_path, FakeGh(listing={R1: ("", C130_CREDENTIAL_STDERR, 1)})) == 3
    text = (run_dir(tmp_path) / "run.json").read_text(encoding="utf-8")
    for secret in C130_SECRETS:
        assert secret not in text
        assert secret[:8] not in text
    for marker in ("gh" + "p_", "github" + "_pat_", "Bearer", "x-access-token"):
        assert marker not in text
    assert run_of(tmp_path)["list_errors"][R1]["summary"] == "auth"


def test_c130d_a_fully_successful_collect_has_no_list_errors_key(tmp_path):
    """C-1 / C-7: the key is absent (not {}), and the rest of run.json is exactly the keys it always had."""
    gh = FakeGh(listing={R1: listed_ok(artifact_row(701, task_name(R1, 1)))},
                zips={701: artifact_zip(R1, 1)}, issues={R1: [issue_row(1, CLOSED)]})
    assert collect(tmp_path, gh) == 0
    run = run_of(tmp_path)
    assert "list_errors" not in run
    assert set(run) == C130_RUN_KEYS
    assert run["exit_code"] == 0


def test_c130e_offline_replay_reports_no_list_errors_and_sends_no_gh_call(tmp_path):
    """C-8: --offline sends nothing and cannot report a listing failure; the replay's reasons and rows are unchanged."""
    assert collect(tmp_path, c130_gh(), repos=(R1, R2)) == 3
    online = table_of(tmp_path)
    silent = FakeGh()
    assert collect(tmp_path, silent, repos=(R1, R2), extra=["--offline"]) == 3
    assert silent.calls == [] and silent.byte_calls == []
    run = run_of(tmp_path, n="002")
    assert "list_errors" not in run
    assert set(run) == C130_RUN_KEYS
    replay = table_of(tmp_path, n="002")
    assert replay["incomplete_reasons"] == online["incomplete_reasons"]
    assert replay["rows"] == online["rows"]


def test_c130j_only_stderr_classifies_a_failed_listing(tmp_path):
    """C-5: stdout is never looked at; a status code that only appears there cannot pick the summary."""
    gh = FakeGh(listing={R1: ('{"message": "Resource not accessible by integration (HTTP 403)"}', "gh: boom", 1)})
    assert collect(tmp_path, gh) == 3
    assert run_of(tmp_path)["list_errors"] == {R1: {"kind": "exit_nonzero", "exit_code": 1, "summary": "other"}}


def test_c130k_list_errors_never_leaves_run_json(tmp_path):
    """C-9: the manifest, table.json, table.md and out.json never carry the key; run.json is the only place it lives."""
    assert collect(tmp_path, c130_gh(), repos=(R1, R2)) == 3
    manifests = sorted((tmp_path / "w" / "manifests").glob("*.json"))
    assert manifests
    for path in [*manifests, run_dir(tmp_path) / "table.json", run_dir(tmp_path) / "table.md", tmp_path / "w" / "out.json"]:
        assert "list_errors" not in path.read_text(encoding="utf-8"), path
