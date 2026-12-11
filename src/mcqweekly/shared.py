"""Helpers shared by `run` and `collect`: ticket keys, reasons, run directories, call counters and cost-input lookup."""

import os
import re
from collections.abc import Callable
from pathlib import Path

from mcqreport.common import ToolError
from taskquality.formats import parse_pr_id, read_json_file as tq_read_json_file, validate_input

SAFE_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")
DEFAULT_MIN_INTERVAL = 3  # seconds between gh calls (≤20 per minute)
DEFAULT_MIN_REMAINING = 2500  # core requests; below this, sleep until the reset time


class Counting:
    """Wraps the gh runner: counts every gh invocation (`gh_calls`) and every `gh api` invocation (`gh_api_calls`).

    A `gh api` invocation is not a page count: taskquality's fetch uses `--paginate` for comments, reviews, commits and runs,
    so one call can fetch many pages and the wrapper cannot see them. run.json therefore records api_pages as null.
    `run_bytes` is the binary twin used for artifact zips; both forms count the same way."""

    def __init__(self, inner):
        self.inner = inner
        self.gh_calls = 0
        self.gh_api_calls = 0

    def _count(self, argv: list[str]) -> None:
        self.gh_calls += 1
        if argv[:2] == ["gh", "api"]:
            self.gh_api_calls += 1

    def __call__(self, argv: list[str]):
        self._count(argv)
        return self.inner(argv)

    def run_bytes(self, argv: list[str]):
        self._count(argv)
        return self.inner.run_bytes(argv)


class CountSleep:
    def __init__(self, inner: Callable[[float], None]):
        self.inner = inner
        self.waits = 0

    def __call__(self, seconds: float) -> None:
        self.waits += 1
        self.inner(seconds)


def ticket_key(ticket: str) -> tuple[str, int]:
    owner_repo, num = parse_pr_id(ticket, "bad_population")
    return owner_repo.lower(), num


def snapshot_name(ticket: str) -> str:
    owner_repo, num = parse_pr_id(ticket, "bad_population")
    owner, repo = owner_repo.split("/", 1)
    return f"{owner}__{repo}__{num}".lower()


def cost_file_candidates(ticket: str) -> tuple[str, str]:
    """C-17: the two lowercase names a ticket's cost file may carry, short first.

    `<owner>__<repo>__<n>.json` and the downstream cost system's `<owner>__<repo>__<N>.taskquality-input.json`. Both are compared to the directory
    listing case-insensitively (see find_cost_file), so the names are built lowercase. Anything outside [A-Za-z0-9._-] is
    refused, so no path can be built."""
    owner_repo, num = parse_pr_id(ticket, "bad_cost_name")
    owner, repo = owner_repo.split("/", 1)
    stem = f"{owner}__{repo}__{num}".lower()
    short, long = stem + ".json", stem + ".taskquality-input.json"
    for name in (short, long):
        if not SAFE_NAME_RE.fullmatch(name):
            raise ToolError("bad_cost_name", f"cost file name for {ticket!r} has characters outside [A-Za-z0-9._-]")
    return short, long


def find_cost_file(costs: Path, ticket: str) -> Path | None:
    """C-17 lookup shared by select/run/collect. Names are matched case-insensitively against the directory listing.

    Priority: the exact lowercase short name; then the other spellings of the short name; then the long name. Within one
    group the smallest name (by sort order) wins, so the answer does not depend on directory order. None when absent."""
    short, long = cost_file_candidates(ticket)
    if not costs.is_dir():
        return None
    try:
        names = sorted(entry.name for entry in os.scandir(costs))
    except OSError:
        return None  # unreadable directory: treated as no cost file (collect checks readability before this)
    if short in names:
        return costs / short
    for wanted in (short, long):
        hits = [name for name in names if name.lower() == wanted]
        if hits:
            return costs / hits[0]
    return None


def load_cost_input(costs: Path, ticket: str) -> dict | None:
    path = find_cost_file(costs, ticket)
    if path is None:
        return None
    if os.path.islink(path):
        target = os.path.realpath(path)
        if os.path.commonpath([target, str(costs)]) != str(costs):
            raise ToolError("unsafe_path", "cost file links outside the costs directory")
    data = tq_read_json_file(str(path), "input")
    validate_input(data, ticket)
    return data


def incomplete_reasons(population: dict, failed: list[dict]) -> list[dict]:
    """Repo-level then ticket-level reasons, one total order: (kind, lowercase name, reason); identical items collapse."""
    found = set()
    for row in population["repos"]:
        if row["status"] != "ok":
            found.add((0, row["repo"].lower(), row["repo"], row["status"]))
    for f in failed:
        found.add((1, f["ticket"].lower(), f["ticket"], f"{f['stage']}:{f['code']}"))
    out = []
    for _kind, _low, name, reason in sorted(found):
        if _kind == 0:
            out.append({"repo": name, "reason": reason})
        else:
            out.append({"ticket": name, "reason": reason})
    return out


def failed_record(ticket: str, stage: str, code: str) -> dict:
    return {"ticket": ticket, "stage": stage, "code": code}


def next_run_dir(runs: Path) -> Path:
    numbers = [int(p.name) for p in runs.iterdir() if p.is_dir() and re.fullmatch(r"[0-9]+", p.name)]
    path = runs / f"{max(numbers, default=0) + 1:03d}"
    try:
        path.mkdir(mode=0o700)
        os.chmod(path, 0o700)
    except OSError as e:
        raise ToolError("write_failed", f"cannot create run directory: {e.strerror}") from None
    return path
