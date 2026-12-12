"""#139 PR-3: the reading layer `mcq-weekly collect-callers` (design §5–§6; contracts C-21–C-24, C-31, C-32, C-34 reading part).

Everything is synthetic: repos acme/*, MCQ repo acme/quality-tool, SHAs made of one repeated digit. FakeGh answers the
gh argv shapes of §5.1 and records every call. No network, no real sleep, no clock read (time and sleep are injected).
"""

import json
import os
import random
import re
import stat
import textwrap

import pytest

from mcqreport.common import ToolError
from mcqreport.drift import MAX_INT, build_drift
from mcqreport.drift_policy import read_policy
from mcqweekly import collect_callers, fsio
from mcqweekly.cli import main as weekly_main
from mcqweekly.errors import TOOL_ERRORS
from mcqweekly.collect_callers import run_collect_callers

MCQ = "acme/quality-tool"
LATEST = "1" * 40
OLD = "2" * 40
RAW = "Accept: application/vnd.github.raw+json"
NAME_RE = r"[A-Za-z0-9_-]+/[A-Za-z0-9._-]+"

# The design's standard task gate (§2.4): the template must carry it, or the reading layer refuses the template.
GATE = (
    "(github.event_name == 'issues' && contains(fromJSON('[\"OWNER\",\"MEMBER\",\"COLLABORATOR\",\"CONTRIBUTOR\"]'), "
    "github.event.issue.author_association)) || github.event.schedule == '41 2 * * *' || "
    "(github.event_name == 'workflow_dispatch' && inputs.tickets != '')"
)
CALLER = textwrap.dedent(f"""\
    name: quality-report
    on:
      issues:
        types: [opened]
      schedule:
        - cron: '41 2 * * *'
      workflow_dispatch: {{}}
    permissions: {{}}
    jobs:
      code:
        uses: {MCQ}/.github/workflows/code-quality-report.yml@{LATEST}
        with:
          qmetrics-ref: {LATEST}
      task:
        if: {GATE}
        uses: {MCQ}/.github/workflows/task-quality-report.yml@{LATEST}
        with:
          qmetrics-ref: {LATEST}
    """).encode()
REUSABLE = textwrap.dedent("""\
    name: reusable
    on:
      workflow_call:
        inputs:
          qmetrics-ref:
            required: true
            type: string
    permissions: {}
    jobs:
      run:
        runs-on: ubuntu-latest
        steps:
          - run: echo ok
    """).encode()
TEMPLATE = {"quality-report.yml": CALLER, "code-quality-report.yml": REUSABLE, "task-quality-report.yml": REUSABLE}

# The shapes of design §5.1, as regular expressions over argv. Anything else is a contract violation (C-21).
SHAPES = [
    ("rate_limit", re.compile(r"gh api rate_limit")),
    ("list", re.compile(rf"gh api repos/{NAME_RE}/contents/\.github/workflows")),
    ("confirm", re.compile(rf"gh api repos/{NAME_RE} --jq \.full_name")),
    ("raw", re.compile(rf"gh api -H {re.escape(RAW)} repos/{NAME_RE}/contents/\.github/workflows/[A-Za-z0-9._-]+\.ya?ml(\?ref=[0-9a-f]{{40}})?")),
    ("resolve", re.compile(rf"gh api repos/{NAME_RE}/commits/[A-Za-z0-9._/-]+ --jq \.sha")),
    ("compare", re.compile(rf"gh api repos/{NAME_RE}/compare/[0-9a-f]{{40}}\.\.\.[0-9a-f]{{40}} --jq \{{status,ahead_by,behind_by\}}")),
]
FORBIDDEN = re.compile(r"(^| )(-X|--method|-f|-F|--field|--raw-field|--input)( |$)|POST|PATCH|PUT|DELETE")


def shape_of(argv):
    text = " ".join(argv)
    assert not FORBIDDEN.search(text), argv
    for name, pattern in SHAPES:
        if pattern.fullmatch(text):
            return name
    raise AssertionError(f"gh argv outside the read-only shapes: {argv}")


def item(name, content: bytes, size=None, sha="a" * 40, kind="file"):
    return {"name": name, "type": kind, "size": len(content) if size is None else size, "sha": sha}


class FakeGh:
    """Synthetic gh for both the text and the binary runner. `repos` maps OWNER/REPO to a spec:
    files {name: bytes}, list_error (HTTP status), list_text, listing_raw (exact stdout), fetch_error {name: status},
    visible (for the 404 confirm; default True when the repo is in the map), sizes {name: listed size}, names_raw."""

    def __init__(self, repos, *, compare=None, stop_after=None, remaining=5000, tags=("v1.2.3",), template=None):
        self.repos = repos
        self.compare = compare or {}
        self.stop_after = stop_after
        self.remaining = remaining
        self.tags = set(tags)
        self.template = dict(TEMPLATE if template is None else template)
        self.calls: list[list[str]] = []
        self.work_calls = 0

    def _limited(self, argv):
        if argv == ["gh", "api", "rate_limit"]:
            return False
        self.work_calls += 1
        return self.stop_after is not None and self.work_calls > self.stop_after

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv == ["gh", "api", "rate_limit"]:
            return json.dumps({"resources": {"core": {"remaining": self.remaining, "reset": 100}}}), "", 0
        if self._limited(argv):
            return "", "gh: API rate limit exceeded (HTTP 429)", 1
        text = " ".join(argv)
        if "/commits/" in argv[2]:
            ref = argv[2].rsplit("/", 1)[-1]
            return (LATEST + "\n", "", 0) if ref in self.tags else ("", "gh: Not Found (HTTP 404)", 1)
        if "/compare/" in text:
            return self._compare(argv[2].split("/compare/")[1].split("...")[0])
        if argv[2].endswith("/contents/.github/workflows"):
            return self._list(argv[2].split("/")[1] + "/" + argv[2].split("/")[2])
        if argv[-1] == ".full_name":
            return self._confirm(argv[2].split("/", 2)[1:])
        return "", "unexpected argv", 1

    def run_bytes(self, argv):
        self.calls.append(list(argv))
        if self._limited(argv):
            return b"", "gh: API rate limit exceeded (HTTP 429)", 1
        path = argv[-1]
        if "?ref=" in path:
            name = path.rsplit("/", 1)[-1].split("?")[0]
            if path.endswith("?ref=" + LATEST) and name in self.template:
                return self.template[name], "", 0
            return b"", "gh: Not Found (HTTP 404)", 1
        repo = "/".join(path.split("/")[1:3])
        name = path.rsplit("/", 1)[-1]
        spec = self.repos.get(repo, {})
        if name in spec.get("fetch_error", {}):
            return b"", f"gh: fetch failed (HTTP {spec['fetch_error'][name]})", 1
        if name not in spec.get("files", {}):
            return b"", "gh: Not Found (HTTP 404)", 1
        return spec["files"][name], "", 0

    def _list(self, repo):
        spec = self.repos.get(repo)
        if spec is None:
            return "", "gh: Not Found (HTTP 404)", 1
        if "list_error" in spec:
            text = spec.get("list_text", "Forbidden")
            return "", f"gh: {text} (HTTP {spec['list_error']})", 1
        if "listing_raw" in spec:
            return spec["listing_raw"], "", 0
        sizes = spec.get("sizes", {})
        items = [item(name, body, size=sizes.get(name)) for name, body in spec.get("files", {}).items()]
        items += spec.get("extra_items", [])
        return json.dumps(items), "", 0

    def _confirm(self, parts):
        repo = "/".join(parts)
        spec = self.repos.get(repo, {})
        visible = spec.get("visible", repo in self.repos)
        return (f"{repo}\n", "", 0) if visible else ("", "gh: Not Found (HTTP 404)", 1)

    def _compare(self, pin):
        value = self.compare.get(pin, "identical" if pin == LATEST else "ahead")
        if isinstance(value, int):
            return "", f"gh: Not Found (HTTP {value})" if value == 404 else f"gh: failed (HTTP {value})", 1
        table = {
            "identical": {"status": "identical", "ahead_by": 0, "behind_by": 0},
            "ahead": {"status": "ahead", "ahead_by": 12, "behind_by": 0},
            "behind": {"status": "behind", "ahead_by": 0, "behind_by": 3},
            "diverged": {"status": "diverged", "ahead_by": 2, "behind_by": 2},
        }
        if value in table:
            return json.dumps(table[value]), "", 0
        return value, "", 0  # raw stdout, for malformed answers


def pinned_caller(uses_ref: str, qmetrics: str) -> bytes:
    return textwrap.dedent(f"""\
        name: quality-report
        on:
          issues:
            types: [opened]
          schedule:
            - cron: '41 2 * * *'
          workflow_dispatch: {{}}
        permissions: {{}}
        jobs:
          code:
            uses: {MCQ}/.github/workflows/code-quality-report.yml@{uses_ref}
            with:
              qmetrics-ref: {qmetrics}
          task:
            if: {GATE}
            uses: {MCQ}/.github/workflows/task-quality-report.yml@{uses_ref}
            with:
              qmetrics-ref: {qmetrics}
        """).encode()


def write_json(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")
    return str(path)


@pytest.fixture
def inputs(tmp_path):
    """Repos file, policy file and a sleeper that only records (never sleeps)."""
    repos = write_json(tmp_path / "repos.json", {
        "kind": "mcq-weekly-repos", "schema_version": 1, "repos": ["acme/widgets", "acme/gadgets"],
    })
    policy = write_json(tmp_path / "policy.json", {"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ})
    return {"repos": repos, "policy": policy, "tmp": tmp_path}


class Sleeps:
    def __init__(self):
        self.seconds = []

    def __call__(self, seconds):
        self.seconds.append(seconds)


def run(inputs, fake, *, work=None, latest="v1.2.3", policy=None, repos=None, sleeps=None, **kw):
    work = work or str(inputs["tmp"] / "work")
    return run_collect_callers(
        repos or inputs["repos"], policy or inputs["policy"], latest, work,
        runner=fake, sleeper=sleeps or Sleeps(), time_func=lambda: 1000.0, min_interval=0, **kw,
    )


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def clean_repos():
    return {
        "acme/widgets": {"files": {"quality-report.yml": CALLER}},
        "acme/gadgets": {"files": {"quality-report.yml": CALLER}},
    }


# ---- C-21: the call set is the read-only shapes, and only those --------------------------------------


def test_c21_every_gh_call_is_a_read_only_shape(inputs):
    fake = FakeGh({
        "acme/widgets": {"files": {"quality-report.yml": pinned_caller(OLD, OLD)}},
        "acme/gadgets": {"list_error": 404},
    }, compare={OLD: "ahead"})
    assert run(inputs, fake) == 4  # widgets pins split (OLD vs LATEST) → drift; gadgets 404 → confirm, not visible → incomplete
    shapes = {shape_of(argv) for argv in fake.calls}
    assert {"rate_limit", "list", "confirm", "raw", "resolve", "compare"} <= shapes


def test_c21_collect_only_makes_the_same_kinds_of_calls(inputs):
    fake = FakeGh(clean_repos())
    assert run(inputs, fake, collect_only=True) == 0
    assert {shape_of(argv) for argv in fake.calls} <= {"rate_limit", "list", "confirm", "raw", "resolve", "compare"}
    assert not (inputs["tmp"] / "work" / "out.json").exists()  # --collect-only never switches out.json


# ---- C-22: privacy and isolation -----------------------------------------------------------------------


def test_c22_work_inside_a_git_tree_is_refused_before_any_gh_call(inputs):
    (inputs["tmp"] / "repo" / ".git").mkdir(parents=True)
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake, work=str(inputs["tmp"] / "repo" / "wt"))
    assert err.value.code == "private_in_repo"
    assert fake.calls == []


def test_c22_one_repo_listing_failure_does_not_stop_the_others(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {"list_error": 500}
    fake = FakeGh(repos)
    assert run(inputs, fake, collect_only=True) == 3
    run_dir = inputs["tmp"] / "work" / "runs" / "001"
    rows = {r["repo"]: r for r in read_json(run_dir / "snapshot" / "snapshot.json")["repos"]}
    assert rows["acme/widgets"]["status"] == "read_failed" and rows["acme/widgets"]["error"] == "list_failed"
    assert rows["acme/gadgets"]["status"] == "ok" and rows["acme/gadgets"]["files"]


# ---- C-23: pacing and rate limits ----------------------------------------------------------------------


def test_c23_every_gh_call_waits_through_the_pacer(inputs):
    fake = FakeGh(clean_repos())
    sleeps = Sleeps()
    run_collect_callers(inputs["repos"], inputs["policy"], "v1.2.3", str(inputs["tmp"] / "work"), runner=fake,
                        sleeper=sleeps, time_func=lambda: 1000.0, min_interval=3, collect_only=True)
    paced_calls = [argv for argv in fake.calls if argv != ["gh", "api", "rate_limit"]]
    assert len(sleeps.seconds) == len(paced_calls) - 1
    assert all(0 < s <= 3 for s in sleeps.seconds)


def test_c23_rate_limit_keeps_finished_repos_and_publishes(inputs):
    fake = FakeGh(clean_repos(), stop_after=7)
    assert run(inputs, fake, collect_only=True) == 3
    run_dir = inputs["tmp"] / "work" / "runs" / "001"
    meta = read_json(run_dir / "run.json")
    assert meta["abort_reason"] == "rate_limited"
    # gadgets sorts first and finishes; widgets is the 8th paced call, which the limit refuses
    assert [(r["repo"], r["status"], r["error"]) for r in meta["repos"]] == [
        ("acme/gadgets", "ok", None), ("acme/widgets", "read_failed", "rate_limited"),
    ]
    assert not (inputs["tmp"] / "work" / "runs" / "001.partial").exists()


def test_c23_rate_limit_text_on_403_stops_at_once(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {"list_error": 403, "list_text": "API rate limit exceeded"}
    fake = FakeGh(repos)
    assert run(inputs, fake, collect_only=True) == 3
    meta = read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")
    assert meta["abort_reason"] == "rate_limited"


def test_c9_run_record_and_snapshot_stay_schema_1(inputs):
    # #165 C-9: only drift's output moves to 2; the run record and the snapshot it sits beside stay 1
    assert run(inputs, FakeGh(clean_repos()), collect_only=True) == 0
    run_dir = inputs["tmp"] / "work" / "runs" / "001"
    meta = read_json(run_dir / "run.json")
    assert meta["kind"] == "mcq-caller-run" and meta["schema_version"] == 1
    assert read_json(run_dir / "snapshot" / "snapshot.json")["schema_version"] == 1


# ---- C-24: exit 2 before any gh call; nothing published on bad input ------------------------------------


@pytest.mark.parametrize("bad_policy", [
    {"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ, "bogus": 1},
    {"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": "not a repo"},
])
def test_c24_policy_error_makes_no_gh_call(inputs, bad_policy):
    path = write_json(inputs["tmp"] / "bad.json", bad_policy)
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake, policy=path)
    assert err.value.code == "bad_policy"
    assert fake.calls == []


def test_c24_policy_repo_key_outside_repos_is_refused_before_gh(inputs):
    path = write_json(inputs["tmp"] / "p.json", {
        "kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ,
        "repos": {"acme/elsewhere": {"expected_jobs": ["task"]}},
    })
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake, policy=path)
    assert err.value.code == "bad_policy"
    assert fake.calls == []


@pytest.mark.parametrize("ref", ["-x", "../etc", "bad ref", "x" * 80, "1111111", "1" * 39, "abc1234"])
def test_c24_bad_latest_ref_makes_no_gh_call(inputs, ref):
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake, latest=ref)
    assert err.value.code == "bad_latest_ref"
    assert fake.calls == []


def test_c24_unresolvable_latest_ref_makes_at_most_one_call(inputs):
    fake = FakeGh(clean_repos(), tags=())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake, latest="v9.9.9")
    assert err.value.code == "bad_latest_ref"
    assert len(fake.calls) <= 4


def test_c24_bad_template_publishes_nothing(inputs):
    template = dict(TEMPLATE)
    template["task-quality-report.yml"] = b"jobs: {\n"  # unbalanced flow mapping: the template does not parse
    fake = FakeGh(clean_repos(), template=template)
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake)
    assert err.value.code == "bad_template"
    assert len(fake.calls) <= 4
    assert not (inputs["tmp"] / "work" / "runs" / "001").exists()
    assert not (inputs["tmp"] / "work" / "out.json").exists()


def test_c24_write_failure_publishes_nothing_and_keeps_out_json(inputs, monkeypatch):
    work = inputs["tmp"] / "work"
    run(inputs, FakeGh(clean_repos()))
    before = (work / "out.json").read_bytes()

    def boom(*args, **kwargs):
        raise ToolError("write_failed", "disk full")

    monkeypatch.setattr(collect_callers, "write_new_bytes", boom)
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, FakeGh(clean_repos()))
    assert err.value.code == "write_failed"
    assert sorted(p.name for p in (work / "runs").iterdir()) == ["001"]
    assert (work / "out.json").read_bytes() == before


# ---- C-31: 404 is ambiguous; the repo is confirmed before it counts as "no workflows" -------------------


def test_c31_listing_404_on_a_visible_repo_is_empty_not_failed(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {"list_error": 404, "visible": True}
    fake = FakeGh(repos)
    assert run(inputs, fake, collect_only=True) == 0
    rows = {r["repo"]: r for r in read_json(inputs["tmp"] / "work" / "runs" / "001" / "snapshot" / "snapshot.json")["repos"]}
    assert rows["acme/widgets"] == {"repo": "acme/widgets", "status": "ok", "error": None, "files": []}


def test_c31_listing_404_on_a_missing_repo_is_read_failed_and_not_no_caller(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {"list_error": 404, "visible": False}
    fake = FakeGh(repos)
    assert run(inputs, fake) == 3
    run_dir = inputs["tmp"] / "work" / "runs" / "001"
    drift = read_json(run_dir / "drift.json")
    widgets = next(r for r in drift["repos"] if r["repo"] == "acme/widgets")
    assert widgets["status"] == "read_failed"
    assert "no_caller" not in {f["code"] for f in widgets["findings"]}
    assert any(r["error"] == "not_found_or_no_access" for r in read_json(run_dir / "run.json")["repos"])


def test_c31_confirm_is_only_asked_after_a_404(inputs):
    fake = FakeGh(clean_repos())
    run(inputs, fake, collect_only=True)
    assert not [argv for argv in fake.calls if argv[-1:] == [".full_name"]]


@pytest.mark.parametrize("status,reason", [(401, "not_found_or_no_access"), (403, "not_found_or_no_access"),
                                           (500, "list_failed")])
def test_c31_other_listing_errors_map_to_their_reason(inputs, status, reason):
    repos = clean_repos()
    repos["acme/widgets"] = {"list_error": status}
    fake = FakeGh(repos)
    assert run(inputs, fake, collect_only=True) == 3
    meta = read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")
    assert {r["repo"]: r["error"] for r in meta["repos"]}["acme/widgets"] == reason


# ---- C-32: names, sizes and bytes are checked on the way in -----------------------------------------------


@pytest.mark.parametrize("bad_name", ["../x.yml", "a/b.yml", ".hidden.yml", "x.json", "sp ace.yml", "ctl\x01.yml"])
def test_c32_bad_names_are_dropped_and_counted(inputs, bad_name):
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"quality-report.yml": CALLER},
                             "extra_items": [item(bad_name, b"x")]}
    fake = FakeGh(repos)
    run(inputs, fake, collect_only=True)
    meta = read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")
    assert meta["dropped_names"] == 1
    assert not any(bad_name in argv[-1] for argv in fake.calls if "-H" in argv)


def test_c32_bad_blob_sha_fails_the_repo_with_bad_listing(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"quality-report.yml": CALLER}, "extra_items": []}
    listing = [{"name": "quality-report.yml", "type": "file", "size": 10, "sha": "not-a-sha"}]
    repos["acme/widgets"]["listing_raw"] = json.dumps(listing)
    assert run(inputs, FakeGh(repos), collect_only=True) == 3
    meta = read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")
    assert {r["repo"]: r["error"] for r in meta["repos"]}["acme/widgets"] == "bad_listing"


def test_c32_listed_size_over_the_limit_is_not_fetched(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"quality-report.yml": CALLER}, "sizes": {"quality-report.yml": 999_999}}
    fake = FakeGh(repos)
    assert run(inputs, fake, collect_only=True) == 0
    assert not [argv for argv in fake.calls if "-H" in argv and "acme/widgets" in argv[-1]]
    rows = read_json(inputs["tmp"] / "work" / "runs" / "001" / "snapshot" / "snapshot.json")["repos"]
    widgets = next(r for r in rows if r["repo"] == "acme/widgets")
    assert widgets["files"][0]["status"] == "too_large" and widgets["files"][0]["path"] is None


def test_c32_bytes_over_the_limit_are_dropped_even_when_listed_small(inputs):
    big = b"# " + b"x" * 2000 + b"\n" + CALLER
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"quality-report.yml": big}, "sizes": {"quality-report.yml": 10}}
    assert run(inputs, FakeGh(repos), collect_only=True, max_bytes=1024) == 0
    rows = read_json(inputs["tmp"] / "work" / "runs" / "001" / "snapshot" / "snapshot.json")["repos"]
    widgets = next(r for r in rows if r["repo"] == "acme/widgets")
    assert widgets["files"][0]["status"] == "too_large" and widgets["files"][0]["path"] is None


@pytest.mark.parametrize("value", [0, 1023, 262145])
def test_c32_max_bytes_out_of_range_is_bad_arguments(inputs, value):
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake, max_bytes=value)
    assert err.value.code == "bad_arguments"
    assert fake.calls == []


# ---- C-34 (reading layer): every read reason and every exit-2 code the reader owns is triggered -----------


@pytest.mark.parametrize("reason", ["list_failed", "not_found_or_no_access", "fetch_failed", "too_many_files",
                                    "rate_limited", "quota_unknown", "bad_listing"])
def test_c34_each_read_reason_is_triggered_once(inputs, reason):
    repos = clean_repos()
    kw = {}
    if reason == "list_failed":
        repos["acme/widgets"] = {"list_error": 500}
    elif reason == "not_found_or_no_access":
        repos["acme/widgets"] = {"list_error": 403}
    elif reason == "fetch_failed":
        repos["acme/widgets"] = {"files": {"quality-report.yml": CALLER}, "fetch_error": {"quality-report.yml": 500}}
    elif reason == "too_many_files":
        repos["acme/widgets"] = {"files": {f"w{i}.yml": CALLER for i in range(3)}}
        kw["max_files_per_repo"] = 2
    elif reason == "rate_limited":
        repos["acme/widgets"] = {"list_error": 429, "list_text": "API rate limit exceeded"}
    elif reason == "quota_unknown":
        repos["acme/widgets"] = {"files": {"quality-report.yml": CALLER}}
    else:
        repos["acme/widgets"] = {"listing_raw": "[1, 2]"}
    fake = FakeGh(repos)
    if reason == "quota_unknown":
        fake.remaining = "many"  # not an integer: the quota boundary cannot be read
    run(inputs, fake, collect_only=True, **kw)
    meta = read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")
    assert reason in {r["error"] for r in meta["repos"]}


def test_c34_exit_codes_two_of_the_reader(inputs):
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, FakeGh(clean_repos()), policy=write_json(inputs["tmp"] / "p.json", {"kind": "x"}))
    assert err.value.code == "bad_policy"
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, FakeGh(clean_repos()), repos=write_json(inputs["tmp"] / "r.json", {"kind": "x"}))
    assert err.value.code == "bad_repos"
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, FakeGh(clean_repos()), max_files_per_repo=51)
    assert err.value.code == "bad_arguments"


def test_c34_gh_missing_is_gh_unavailable(inputs):
    def no_gh(argv):
        raise FileNotFoundError("gh")

    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, no_gh)
    assert err.value.code == "gh_unavailable"


def test_cli_prints_one_line_and_exit_code(inputs, capsys):
    fake = FakeGh(clean_repos())
    code = weekly_main(["collect-callers", "--repos", inputs["repos"], "--policy", inputs["policy"], "--latest-ref",
                        "v1.2.3", "--work", str(inputs["tmp"] / "work"), "--collect-only", "--min-interval", "0"],
                       runner=fake, sleeper=Sleeps(), time_func=lambda: 1000.0)
    assert code == 0
    assert capsys.readouterr().err.strip() == "mcq-weekly: collect-callers exit=0"
    code = weekly_main(["collect-callers", "--repos", inputs["repos"], "--policy", inputs["policy"], "--latest-ref=-bad", "--work", str(inputs["tmp"] / "work2")], runner=fake)
    assert code == 2
    assert capsys.readouterr().err.startswith("mcq-weekly: error bad_latest_ref: ")


# ---- end-to-end and the snapshot contract ----------------------------------------------------------------


def test_end_to_end_pin_split_and_404_exit_4(inputs):
    repos = {
        "acme/widgets": {"files": {"quality-report.yml": pinned_caller(LATEST, LATEST),
                                   "old.yml": pinned_caller(OLD, OLD)}},
        "acme/gadgets": {"list_error": 404, "visible": False},
    }
    fake = FakeGh(repos, compare={OLD: "ahead"})
    assert run(inputs, fake) == 4  # drift wins over incomplete (§4.5)
    drift = read_json(inputs["tmp"] / "work" / "runs" / "001" / "drift.json")
    assert drift["kind"] == "mcq-caller-drift"
    assert drift["summary"]["incomplete"] is True and drift["summary"]["with_drift"] >= 1
    assert read_json(inputs["tmp"] / "work" / "out.json") == {"current": "runs/001"}


# ---- malformed gh output: a seeded fuzz run (PR-3 verification) -------------------------------------------


NAME_POOL = ["quality-report.yml", "../x.yml", "a/b.yml", ".h.yml", "x.json", "ok.yml", "sp ace.yml", 5, None,
             "x" * 200 + ".yml"]
TYPE_POOL = ["file", "dir", 1, None]
SIZE_POOL = [-1, 0, 10, 10**12, "10", True, None]
SHA_POOL = ["a" * 40, "A" * 40, "zz", None, 5]
BODY_POOL = [CALLER, CALLER[:40], b"\xff\xfe\x00bad", b"# " + b"y" * 3000 + b"\n" + CALLER, b"[", b"", b"\x00" * 64]


def _random_listing(rng: random.Random) -> str:
    kind = rng.randrange(5)
    if kind == 0:
        return "".join(chr(rng.randrange(32, 127)) for _ in range(rng.randrange(0, 60)))
    if kind == 1:
        valid = json.dumps([item("quality-report.yml", CALLER)])
        return valid[: rng.randrange(0, len(valid) + 1)]
    if kind == 2:
        items = [{"name": rng.choice(NAME_POOL), "type": rng.choice(TYPE_POOL),
                  "size": rng.choice(SIZE_POOL), "sha": rng.choice(SHA_POOL)} for _ in range(rng.randrange(0, 6))]
        return json.dumps(items)
    if kind == 3:
        return rng.choice(['"text"', "42", "null", "{}", "[1, [2]]", '[{"name": "q.yml"}]'])
    return json.dumps([{"name": f"a{i}.yml", "type": "file", "size": 1, "sha": "b" * 40} for i in range(60)])


def test_fuzz_malformed_gh_output_never_tracebacks(tmp_path, monkeypatch):
    rng = random.Random(139)
    monkeypatch.setattr(fsio.os, "fsync", lambda fd: None)  # durability is not under test; keeps 1600 cases fast
    repos = write_json(tmp_path / "repos.json", {"kind": "mcq-weekly-repos", "schema_version": 1, "repos": ["acme/widgets"]})
    policy = write_json(tmp_path / "policy.json", {"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ})
    codes = set()
    for case in range(1600):
        body = rng.choice(BODY_POOL)
        spec = {"listing_raw": _random_listing(rng)}
        spec["files"] = {"quality-report.yml": body, "ok.yml": rng.choice(BODY_POOL)}
        compare = {OLD: rng.choice(["ahead", "behind", "diverged", 404, "{not json", "[]", "identical"])}
        fake = FakeGh({"acme/widgets": spec}, compare=compare)
        work = tmp_path / f"w{case}"
        code = run_collect_callers(repos, policy, "v1.2.3", str(work), runner=fake, sleeper=lambda s: None,
                                   time_func=lambda: 1000.0, min_interval=0, max_files_per_repo=rng.choice([2, 20]),
                                   max_bytes=rng.choice([1024, 262144]))
        assert code in (0, 3, 4), case
        for argv in fake.calls:
            shape_of(argv)
        codes.add(code)
    assert 3 in codes and codes <= {0, 3, 4}


# ---- compare answers become snapshot statuses (§3.1) ---------------------------------------------------------


@pytest.mark.parametrize("answer,status,behind_by", [
    ("identical", "ok", 0),
    ("ahead", "ok", 12),
    ("behind", "ahead_of_latest", 0),
    ("diverged", "not_ancestor", None),
    (404, "unknown_pin", None),
    (422, "unknown_pin", None),
    (500, "unavailable", None),
    ("{not json", "unavailable", None),
])
def test_compare_answers_map_to_snapshot_statuses(inputs, answer, status, behind_by):
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"quality-report.yml": pinned_caller(OLD, OLD)}}
    fake = FakeGh(repos, compare={OLD: answer})
    assert run(inputs, fake, collect_only=True) == 0
    behind = read_json(inputs["tmp"] / "work" / "runs" / "001" / "snapshot" / "snapshot.json")["behind"]
    assert behind[OLD] == {"status": status, "behind_by": behind_by}


def test_c24_collect_only_snapshot_is_accepted_by_the_engine(inputs):
    from mcqreport.drift import build_drift
    from mcqreport.drift_policy import read_policy

    assert run(inputs, FakeGh(clean_repos()), collect_only=True) == 0
    snap = inputs["tmp"] / "work" / "runs" / "001" / "snapshot"
    policy, sha = read_policy(inputs["policy"])
    report = build_drift(str(snap), policy, policy_sha256=sha)
    assert report["summary"]["repos"] == 2 and report["summary"]["incomplete"] is False


def test_c23_rate_limit_marks_each_remaining_repo_exactly_once(inputs):
    fake = FakeGh(clean_repos(), stop_after=5)  # the limit hits gadgets, the first repo in order
    assert run(inputs, fake, collect_only=True) == 3
    meta = read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")
    assert [(r["repo"], r["status"], r["error"]) for r in meta["repos"]] == [
        ("acme/gadgets", "read_failed", "rate_limited"), ("acme/widgets", "read_failed", "rate_limited"),
    ]


@pytest.mark.parametrize("listing", ['{"name": "quality-report.yml", "type": "file"}', "{}"])
def test_c34_listing_that_is_not_a_list_is_bad_listing(inputs, listing):
    repos = clean_repos()
    repos["acme/widgets"] = {"listing_raw": listing}
    assert run(inputs, FakeGh(repos), collect_only=True) == 3
    meta = read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")
    assert {r["repo"]: r["error"] for r in meta["repos"]}["acme/widgets"] == "bad_listing"


def test_c24_staged_file_is_never_overwritten(tmp_path):
    target = tmp_path / "snap.yml"
    fsio.write_new_bytes(target, b"first")
    with pytest.raises(TOOL_ERRORS) as err:
        fsio.write_new_bytes(target, b"second")
    assert err.value.code == "write_failed"
    assert target.read_bytes() == b"first"


NONSTANDARD_GATE = GATE + " || github.event_name == 'push'"


def test_c24_template_with_a_nonstandard_task_gate_is_refused_before_repo_reads(inputs):
    template = dict(TEMPLATE)
    template["quality-report.yml"] = CALLER.replace(GATE.encode(), NONSTANDARD_GATE.encode())
    fake = FakeGh(clean_repos(), template=template)
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake)
    assert err.value.code == "bad_template"
    assert len(fake.calls) <= 4  # resolve + the three template files; no repo is listed or fetched
    assert not [argv for argv in fake.calls if "acme/widgets" in " ".join(argv) or "acme/gadgets" in " ".join(argv)]
    assert not (inputs["tmp"] / "work" / "runs" / "001").exists()


# ---- #139 PR-3 review fixes: one repo's malformed listing never takes the whole run down (C-32, C-22) ------


def _repo_rows(work, run_name="001"):
    snap = read_json(work / "runs" / run_name / "snapshot" / "snapshot.json")
    return {row["repo"]: row for row in snap["repos"]}


def test_r1_repeated_listing_name_fails_only_that_repo(inputs):
    repos = clean_repos()
    twice = [item("quality-report.yml", CALLER), item("quality-report.yml", CALLER)]
    repos["acme/widgets"] = {"listing_raw": json.dumps(twice)}
    assert run(inputs, FakeGh(repos)) == 3
    work = inputs["tmp"] / "work"
    meta = read_json(work / "runs" / "001" / "run.json")
    assert {r["repo"]: (r["status"], r["error"]) for r in meta["repos"]} == {
        "acme/widgets": ("read_failed", "bad_listing"), "acme/gadgets": ("ok", None),
    }
    assert (work / "runs" / "001" / "drift.json").exists()
    assert read_json(work / "out.json") == {"current": "runs/001"}


@pytest.mark.parametrize("size", [MAX_INT + 1, 2**40, -1, 1.5, "7", True])
def test_r3_listed_size_the_engine_cannot_take_fails_only_that_repo(inputs, size):
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"quality-report.yml": CALLER}, "sizes": {"quality-report.yml": size}}
    assert run(inputs, FakeGh(repos), collect_only=True) == 3
    rows = _repo_rows(inputs["tmp"] / "work")
    assert (rows["acme/widgets"]["status"], rows["acme/widgets"]["error"]) == ("read_failed", "bad_listing")
    assert rows["acme/gadgets"]["status"] == "ok"
    policy, sha = read_policy(inputs["policy"])
    assert build_drift(str(inputs["tmp"] / "work" / "runs" / "001" / "snapshot"), policy, policy_sha256=sha)


def test_r2_intermediate_files_directory_is_private(inputs):
    assert run(inputs, FakeGh(clean_repos()), collect_only=True) == 0
    files = inputs["tmp"] / "work" / "runs" / "001" / "snapshot" / "files"
    assert stat.S_IMODE(files.stat().st_mode) == 0o700


def test_r4_write_failure_message_names_no_workflow_file(inputs, monkeypatch):
    def boom(path, data):
        raise ToolError("write_failed", f"cannot write {path.name}: File exists")

    monkeypatch.setattr(collect_callers, "write_new_bytes", boom)
    with pytest.raises(ToolError) as err:
        run(inputs, FakeGh(clean_repos()), collect_only=True)
    assert err.value.code == "write_failed"
    assert "quality-report.yml" not in err.value.message


# ---- C-34 (reading layer): the four exit-2 codes that were not triggered before (R-5) ------------------------


def test_c34_policy_that_is_not_json_is_bad_json_before_any_gh_call(inputs):
    policy = inputs["tmp"] / "broken.json"
    policy.write_text("{", encoding="utf-8")
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake, policy=str(policy))
    assert err.value.code == "bad_json"
    assert fake.calls == []


def test_c34_policy_that_cannot_be_read_is_unreadable_before_any_gh_call(inputs):
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake, policy=str(inputs["tmp"]))  # a directory: open() fails
    assert err.value.code == "unreadable"
    assert fake.calls == []


def test_c34_runs_symlink_is_unsafe_path_before_any_gh_call(inputs):
    work = inputs["tmp"] / "work"
    elsewhere = inputs["tmp"] / "elsewhere"
    work.mkdir()
    elsewhere.mkdir()
    (work / "runs").symlink_to(elsewhere, target_is_directory=True)
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake)
    assert err.value.code == "unsafe_path"
    assert fake.calls == []
    assert list(elsewhere.iterdir()) == []


def test_c34_chmod_refused_is_chmod_failed_before_any_gh_call(inputs, monkeypatch):
    def refuse(path, mode, *args, **kwargs):
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(fsio.os, "chmod", refuse)
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake)
    assert err.value.code == "chmod_failed"
    assert fake.calls == []


# ---- the review's GREEN mutants (#139 PR-3 R-6): each of these now has a test that fails when it is broken ----


def test_r6_directory_and_symlink_entries_are_ignored_not_fetched(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {
        "files": {"quality-report.yml": CALLER},
        "extra_items": [item("docs", b"", kind="dir"), item("link.yml", b"", kind="symlink")],
    }
    assert run(inputs, FakeGh(repos), collect_only=True) == 0
    rows = _repo_rows(inputs["tmp"] / "work")
    assert rows["acme/widgets"]["status"] == "ok"
    assert [f["name"] for f in rows["acme/widgets"]["files"]] == ["quality-report.yml"]


def test_r6_bad_fail_on_is_refused_before_any_gh_call(inputs):
    fake = FakeGh(clean_repos())
    with pytest.raises(TOOL_ERRORS) as err:
        run(inputs, fake, fail_on="fatal")
    assert err.value.code == "bad_arguments"
    assert fake.calls == []


def test_r6_compare_stops_at_max_compare_and_the_rest_are_unavailable(inputs):
    pins = [f"{i:040x}" for i in range(1, collect_callers.MAX_COMPARE + 2)]  # 31 distinct pins
    repos = clean_repos()
    repos["acme/gadgets"] = {"files": {}}
    repos["acme/widgets"] = {"files": {f"w{i}.yml": pinned_caller(pin, pin) for i, pin in enumerate(pins)}}
    fake = FakeGh(repos)
    assert run(inputs, fake, collect_only=True, max_files_per_repo=40) == 0
    meta = read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")
    assert sum("/compare/" in " ".join(call) for call in fake.calls) == collect_callers.MAX_COMPARE
    assert (meta["pins"], meta["unavailable_pins"]) == (len(pins), 1)


def test_r6_rate_limit_during_compare_counts_every_unanswered_pin(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"quality-report.yml": pinned_caller(OLD, OLD)}}
    # 8 calls read both repos and the template; the first compare is the 9th and is refused
    fake = FakeGh(repos, stop_after=8)
    assert run(inputs, fake, collect_only=True) == 3
    meta = read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")
    assert meta["abort_reason"] == "rate_limited"
    assert meta["unavailable_pins"] == 2  # OLD and LATEST: both pins are unanswered
    assert all(r["status"] == "ok" for r in meta["repos"])


def test_r6_rate_limit_during_compare_makes_a_full_run_incomplete(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"quality-report.yml": pinned_caller(OLD, OLD)}}
    fake = FakeGh(repos, stop_after=8)
    assert run(inputs, fake) == 3  # a report exists, but the abort still makes the run exit 3
    assert read_json(inputs["tmp"] / "work" / "runs" / "001" / "run.json")["abort_reason"] == "rate_limited"


def test_r6_rate_limit_during_the_template_publishes_nothing(inputs):
    fake = FakeGh(clean_repos(), stop_after=1)  # the resolve call passes; the first template file is refused
    assert run(inputs, fake, collect_only=True) == 3
    assert not (inputs["tmp"] / "work" / "runs" / "001").exists()
    assert not (inputs["tmp"] / "work" / "out.json").exists()


def test_r6_failed_repo_leaves_no_half_written_files_behind(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {
        "files": {"quality-report.yml": CALLER, "zz.yml": CALLER}, "fetch_error": {"zz.yml": 500},
    }
    assert run(inputs, FakeGh(repos), collect_only=True) == 3
    assert {r["repo"]: r["error"] for r in _repo_rows(inputs["tmp"] / "work").values()}["acme/widgets"] == "fetch_failed"
    assert not (inputs["tmp"] / "work" / "runs" / "001" / "snapshot" / "files" / "acme__widgets").exists()


def test_r6_dir_name_is_lowercase(inputs):
    assert collect_callers._dir_name("Acme/Widgets") == "acme__widgets"


def test_r6_non_json_listing_is_bad_listing_not_no_workflows(inputs):
    repos = clean_repos()
    repos["acme/widgets"] = {"listing_raw": "<html>Bad gateway</html>"}
    assert run(inputs, FakeGh(repos), collect_only=True) == 3
    rows = _repo_rows(inputs["tmp"] / "work")
    assert (rows["acme/widgets"]["status"], rows["acme/widgets"]["error"]) == ("read_failed", "bad_listing")


def test_r6_run_number_counts_staged_partials(inputs):
    runs = inputs["tmp"] / "work" / "runs"
    runs.mkdir(parents=True)
    (runs / "001").mkdir()
    (runs / "002.partial").mkdir()
    assert run(inputs, FakeGh(clean_repos()), collect_only=True) == 0
    assert (runs / "003").is_dir()
    assert not (runs / "002").exists()


def test_r6_qmetrics_ref_pin_is_compared_too(inputs):
    other = "3" * 40
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"quality-report.yml": pinned_caller(OLD, other)}}
    assert run(inputs, FakeGh(repos), collect_only=True) == 0
    behind = read_json(inputs["tmp"] / "work" / "runs" / "001" / "snapshot" / "snapshot.json")["behind"]
    assert set(behind) == {OLD, other, LATEST}


def test_r6_pins_of_other_repos_are_never_compared(inputs):
    other_tool = textwrap.dedent(f"""\
        name: unrelated
        on: push
        permissions: {{}}
        jobs:
          run:
            uses: acme/other-tool/.github/workflows/build.yml@{OLD}
        """).encode()
    repos = clean_repos()
    repos["acme/widgets"] = {"files": {"unrelated.yml": other_tool}}
    assert run(inputs, FakeGh(repos), collect_only=True) == 0
    behind = read_json(inputs["tmp"] / "work" / "runs" / "001" / "snapshot" / "snapshot.json")["behind"]
    assert set(behind) == {LATEST}
