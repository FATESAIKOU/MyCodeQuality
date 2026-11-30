"""`collect` (#80): take the artifacts the per-repo workflows already published, verify them, rescore offline, publish one run.

Per repo: list the artifacts (REST, paced), choose one per ticket (final before prov, newest, id breaks ties), download
the zip into the private cache, verify it (index.json, sha256, names, sizes), rescore with the artifact's own snapshot and
config, then run the missing check (closed tickets with no artifact). The table is published with run.py's protocol.

Stdlib only. No clock except through the injected time_func and sleeper. Never reads credentials; gh handles login.
"""

import datetime
import hashlib
import io
import json
import os
import re
import shutil
import time
import zipfile
import zlib
from pathlib import Path

from mcqreport.common import ToolError, parse_utc, read_json_bytes, read_json_file
from mcqreport.names import repo_slug
from taskquality.fetch import default_runner, invoke_runner
from taskquality.formats import CONFIG_SCHEMA_VERSIONS, parse_pr_id, validate_config, validate_snapshot
from taskquality.score import score_ticket
from mcqweekly import __version__ as TOOL_VERSION
from mcqweekly._table import load_table_api
from mcqweekly.errors import TOOL_ERRORS
from mcqweekly.fsio import ensure_private_dir, fsync_dir, render, replace_atomically
from mcqweekly.pacing import Pacer, QuotaStop, RateLimitStop, default_bytes_runner
from mcqweekly.repos import is_v1, load_repos
from mcqweekly.run import publish
from mcqweekly.safety import private_location
from mcqweekly.select import LIST_LIMIT, eligible_tickets, list_repo
from mcqweekly.shared import (
    Counting,
    failed_record,
    load_cost_input,
    snapshot_name,
)

EXIT_OK = 0
EXIT_INCOMPLETE = 3
MANIFEST_KIND = "mcq-weekly-manifest"
INDEX_NAME = "index.json"
SAFE_FILE_RE = re.compile(r"[A-Za-z0-9._-]+")
MAX_ZIP_BYTES = 32 * 2**20
MAX_MEMBER_BYTES = 16 * 2**20
MAX_TOTAL_BYTES = 32 * 2**20
NOTE_CROSS_REPO = "cross-repo PRs are not counted (search_repos = own repo)"
NOTE_NO_ARTIFACT = "tickets closed before workflow adoption have no artifact"
NOTE_NO_LEVEL_NO_CHECK = "level filter not applied (--no-missing-check)"
NOTE_NO_LEVEL_OFFLINE = "level filter not applied (--offline)"
LIST_ARGV = ["gh", "api", "--paginate", "repos/{repo}/actions/artifacts?per_page=100"]
POPULATION_STATUSES = ("ok", "list_failed", "truncated")


class ArtifactFail(Exception):
    """One ticket's artifact failed: becomes failed(stage, code) and the run goes on."""

    def __init__(self, stage: str, code: str):
        super().__init__(code)
        self.stage = stage
        self.code = code


def utc(value: datetime.datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


# taskquality-report: 1 (old artifacts, read by re-scoring) and 2 (D-13). Only place this list is written.
REPORT_SCHEMA_VERSIONS = (1, 2)


def kind_accepts(kind: str, value) -> bool:
    """index.json files[] schema_version per kind (M1). Strict: bool is not an int. Config takes what taskquality reads;
    report accepts 1 or 2 (REPORT_SCHEMA_VERSIONS); snapshot and any unknown kind accept only 1."""
    if kind == "taskquality-config":
        versions = CONFIG_SCHEMA_VERSIONS
    elif kind == "taskquality-report":
        versions = REPORT_SCHEMA_VERSIONS
    else:
        versions = (1,)
    return type(value) is int and value in versions


def check_window(lo: datetime.datetime, hi: datetime.datetime) -> None:
    """C-1: from < to, both on UTC day boundaries (artifact names carry the UTC day of closedAt)."""
    if not lo < hi:
        raise ToolError("bad_window", "--from must be before --to")
    for label, value in (("--from", lo), ("--to", hi)):
        if (value.hour, value.minute, value.second) != (0, 0, 0):
            raise ToolError("bad_window", f"{label} must be a UTC day boundary (00:00:00Z)")


def manifest_key(lo, hi, repos: list[str]) -> str:
    body = json.dumps({"from": utc(lo), "to": utc(hi), "repos": sorted(r.lower() for r in repos)}, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def normalize_artifact(item) -> dict:
    if not isinstance(item, dict) or type(item.get("id")) is not int or item["id"] < 1:
        raise ToolError("bad_shape", "artifact id must be a positive integer")
    if not isinstance(item.get("name"), str) or not isinstance(item.get("expired"), bool):
        raise ToolError("bad_shape", "artifact needs a name and a boolean expired")
    parse_utc(item.get("created_at"), "created_at")
    return {"id": item["id"], "name": item["name"], "created_at": item["created_at"], "expired": item["expired"]}


def parse_artifact_pages(stdout: str) -> list[dict]:
    """`gh api --paginate` prints one JSON object per page; each carries an `artifacts` list (same as taskquality's fetch)."""
    decoder = json.JSONDecoder()
    body = stdout.strip()
    pos, items, seen = 0, [], set()
    while pos < len(body):
        while pos < len(body) and body[pos].isspace():
            pos += 1
        if pos >= len(body):
            break
        try:
            obj, pos = decoder.raw_decode(body, pos)
        except ValueError:
            raise ToolError("bad_json", "artifact list is not valid JSON") from None
        if not isinstance(obj, dict) or not isinstance(obj.get("artifacts"), list):
            raise ToolError("bad_shape", "artifact page needs an artifacts list")
        for raw in obj["artifacts"]:
            row = normalize_artifact(raw)
            if row["id"] in seen:
                raise ToolError("bad_shape", "artifact id repeats across pages")
            seen.add(row["id"])
            items.append(row)
    return items


def check_population_record(rec) -> None:
    """Manifest population record (#80 fix 2): {"status": "ok", "closed": {"<n>": closed_at}, "skipped_outside": int}, or a
    failure status alone. Anything else is a malformed manifest (exit 2), never a guess."""
    if not isinstance(rec, dict) or rec.get("status") not in POPULATION_STATUSES:
        raise ToolError("bad_manifest", "manifest population record is malformed")
    if rec["status"] != "ok":
        return
    closed, skipped = rec.get("closed"), rec.get("skipped_outside")
    if not isinstance(closed, dict) or type(skipped) is not int or skipped < 0:
        raise ToolError("bad_manifest", "manifest population record is malformed")
    if not all(isinstance(k, str) and k.isdigit() and isinstance(v, str) for k, v in closed.items()):
        raise ToolError("bad_manifest", "manifest population record is malformed")


def list_artifacts(counting, repo: str) -> tuple[list[dict] | None, str | None]:
    """One paginated REST listing per repo. Rate limits propagate (RateLimitStop); other failures are repo-level."""
    argv = [part.format(repo=repo) for part in LIST_ARGV]
    try:
        stdout, _stderr, code = invoke_runner(counting, argv)
    except RateLimitStop:
        raise
    except TOOL_ERRORS:
        return None, "list_failed"
    if code != 0:
        return None, "list_failed"
    try:
        return parse_artifact_pages(stdout), None
    except TOOL_ERRORS:
        return None, "list_failed"


def artifact_pattern(repo: str) -> re.Pattern:
    slug = re.escape(repo_slug(repo))
    return re.compile(rf"mcq-task--{slug}--i([1-9][0-9]{{0,8}})--([0-9]{{8}})--(final|prov)--[0-9a-f]{{8}}")


def choose_artifacts(repo: str, items: list[dict], lo, hi) -> tuple[dict, set]:
    """C-2: names must match the task pattern with a day in [from, to). Per ticket: unexpired final, else unexpired prov;
    newest created_at, then larger id. A ticket whose matches are all expired goes to `expired` (returned as a set)."""
    pattern = artifact_pattern(repo)
    groups: dict[int, list[tuple[str, dict]]] = {}
    for item in items:
        m = pattern.fullmatch(item["name"])
        if m is None:
            continue
        try:
            day = datetime.datetime.strptime(m.group(2), "%Y%m%d").date()
        except ValueError:
            continue
        if not lo.date() <= day < hi.date():
            continue
        groups.setdefault(int(m.group(1)), []).append((m.group(3), item))
    chosen, expired = {}, set()
    for number in sorted(groups):
        live = [(state, item) for state, item in groups[number] if not item["expired"]]
        if not live:
            expired.add(number)
            continue
        chosen[number] = max(live, key=lambda c: (c[0] == "final", parse_utc(c[1]["created_at"], "created_at"), c[1]["id"]))
    return chosen, expired


def _tighten(path: Path) -> None:
    """Cache hygiene: directories 0700, regular files 0600, and no symlink anywhere inside (exit 2)."""
    os.chmod(path, 0o700)
    for entry in os.scandir(path):
        if entry.is_symlink():
            raise ToolError("unsafe_path", "artifact cache contains a symlink")
        os.chmod(entry.path, 0o600)


def _read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    out = bytearray()
    with zf.open(info) as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                return bytes(out)
            out += chunk
            if len(out) > MAX_MEMBER_BYTES:
                raise ArtifactFail("download", "zip_too_large")


def extract_zip(data: bytes, target: Path) -> None:
    """C-3 / Zip Slip: every entry is checked before anything is written. Flat safe names only, no symlink, no duplicate,
    size caps. Writes into `target` (created fresh, 0700, files 0600). Any failure removes `target` again."""
    if len(data) > MAX_ZIP_BYTES:
        raise ArtifactFail("download", "zip_too_large")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError):
        raise ArtifactFail("download", "bad_zip") from None
    with zf:
        try:
            infos = zf.infolist()
            names, total = set(), 0
            for info in infos:
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ArtifactFail("download", "zip_symlink")
                name = info.filename
                if info.is_dir() or name in (".", "..") or not SAFE_FILE_RE.fullmatch(name):
                    raise ArtifactFail("download", "zip_unsafe_entry")
                if name in names:
                    raise ArtifactFail("download", "zip_duplicate")
                names.add(name)
                if info.file_size > MAX_MEMBER_BYTES:
                    raise ArtifactFail("download", "zip_too_large")
                total += info.file_size
                if total > MAX_TOTAL_BYTES:
                    raise ArtifactFail("download", "zip_too_large")

            os.mkdir(target, 0o700)
            os.chmod(target, 0o700)
            written = 0
            for info in infos:
                body = _read_member(zf, info)
                written += len(body)
                if written > MAX_TOTAL_BYTES:
                    raise ArtifactFail("download", "zip_too_large")
                dest = target / info.filename
                fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(body)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.chmod(dest, 0o600)
        except ArtifactFail:
            shutil.rmtree(target, ignore_errors=True)
            raise
        except (zipfile.BadZipFile, zlib.error, OSError, EOFError, RuntimeError, NotImplementedError, ValueError):
            shutil.rmtree(target, ignore_errors=True)
            raise ArtifactFail("download", "bad_zip") from None


def _load_member(path: Path, name: str) -> dict:
    target = path / name
    if os.path.islink(target) or not target.is_file():
        raise ArtifactFail("verify", "file_missing")
    try:
        parsed = read_json_bytes(target.read_bytes(), name)
    except ToolError:
        raise ArtifactFail("verify", "bad_json") from None
    if not isinstance(parsed, dict):
        raise ArtifactFail("verify", "bad_json")
    return parsed


def verify_artifact(path: Path, repo: str, number: int) -> tuple[dict, dict]:
    """C-4 and C-5 inputs: returns (snapshot, config) only when every check passes. Only index.json is trusted, not names."""
    index = _load_member(path, INDEX_NAME)
    if index.get("kind") != "mcq-report-index" or not is_v1(index.get("schema_version")) or index.get("report") != "task":
        raise ArtifactFail("verify", "index_kind")
    if not isinstance(index.get("repo"), str) or index["repo"].lower() != repo.lower():
        raise ArtifactFail("verify", "index_repo")
    try:
        owner_repo, index_number = parse_pr_id(index.get("ticket"), "index_ticket")
    except ToolError:
        raise ArtifactFail("verify", "index_ticket") from None
    if owner_repo.lower() != repo.lower() or index_number != number:
        raise ArtifactFail("verify", "index_ticket")

    files = index.get("files")
    if not isinstance(files, list) or not files:
        raise ArtifactFail("verify", "files_bad_shape")
    listed = set()
    by_kind: dict[str, dict] = {}
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise ArtifactFail("verify", "files_bad_shape")
        name, kind = entry["name"], entry.get("kind")
        if not SAFE_FILE_RE.fullmatch(name) or name in listed or name == INDEX_NAME:
            raise ArtifactFail("verify", "files_bad_name")
        if not isinstance(kind, str) or not kind_accepts(kind, entry.get("schema_version")) or not isinstance(entry.get("sha256"), str):
            raise ArtifactFail("verify", "files_bad_shape")
        listed.add(name)
        if kind in by_kind:
            raise ArtifactFail("verify", "files_duplicate_kind")
        by_kind[kind] = entry
    for required in ("taskquality-snapshot", "taskquality-config"):
        if required not in by_kind:
            raise ArtifactFail("verify", "files_missing_kind")

    present = {entry.name for entry in os.scandir(path)}
    if present - listed - {INDEX_NAME}:
        raise ArtifactFail("verify", "unlisted_file")
    for name in listed:
        target = path / name
        if os.path.islink(target) or not target.is_file():
            raise ArtifactFail("verify", "file_missing")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest != next(e["sha256"] for e in files if e["name"] == name):
            raise ArtifactFail("verify", "file_sha256")

    snap_entry = by_kind["taskquality-snapshot"]
    snapshot = _load_member(path, snap_entry["name"])
    if snapshot.get("kind") != "taskquality-snapshot" or not is_v1(snapshot.get("schema_version")):
        raise ArtifactFail("verify", "snapshot_kind")
    if snapshot.get("ticket") != index["ticket"]:
        raise ArtifactFail("verify", "snapshot_ticket")
    try:
        validate_snapshot(snapshot)
    except TOOL_ERRORS as e:
        raise ArtifactFail("verify", e.code) from None

    config_entry = by_kind["taskquality-config"]
    config = _load_member(path, config_entry["name"])
    try:
        validate_config(config)
    except TOOL_ERRORS as e:
        raise ArtifactFail("verify", e.code) from None
    except (KeyError, TypeError, ValueError, IndexError, re.error):
        raise ArtifactFail("verify", "config_invalid") from None
    if type(config["schema_version"]) is not int or config["schema_version"] != config_entry["schema_version"]:
        raise ArtifactFail("verify", "config_schema_mismatch")
    return snapshot, config


class Collector:
    """Holds the run's state. One instance per collect invocation."""

    def __init__(self, *, work: Path, costs: Path | None, offline: bool, missing_check: bool, window, pacer, counting,
                 sleeper, time_func):
        self.work = work
        self.artifacts = work / "artifacts"
        self.costs = costs
        self.offline = offline
        self.missing_check = missing_check
        self.lo, self.hi = window
        self.pacer = pacer
        self.counting = counting
        self.sleeper = sleeper
        self.time_func = time_func
        self.reports: list[tuple[str, dict]] = []
        self.failed: list[dict] = []
        self.ticket_reasons: list[dict] = []
        self.repo_reasons: list[dict] = []
        self.closed_at: dict[str, str] = {}  # keyed by lowercase ticket (M1)
        self.provisional: set[str] = set()  # lowercase tickets (M1)
        self.outside = 0  # artifacts whose ticket is outside the c/d population (M3)
        self.unfiltered = False  # a repo was taken with no population on record (no check online, or an old manifest offline)
        self.listed: dict[str, dict] = {}  # lowercase repo -> {"repo", "artifacts", "population"?} for successful listings only
        self.downloads = 0
        self.cache_hits = 0
        self.artifact_count = 0
        self.prs = 0

    # --- artifact cache -------------------------------------------------------------
    def obtain(self, repo: str, item: dict, number: int) -> tuple[dict, dict]:
        """Cached (or freshly downloaded and extracted) artifact, verified. Returns (snapshot, config)."""
        aid = item["id"]
        final = self.artifacts / str(aid)
        tmp = self.artifacts / f"{aid}.tmp"
        if os.path.islink(final) or os.path.islink(tmp):
            raise ToolError("unsafe_path", "artifact cache path is a symlink")
        if os.path.lexists(final) and not final.is_dir():
            raise ToolError("unsafe_path", "artifact cache path is not a directory")
        if os.path.lexists(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
        if final.is_dir():
            try:
                _tighten(final)
                result = verify_artifact(final, repo, number)
                self.cache_hits += 1
                return result
            except ArtifactFail:
                if self.offline:
                    raise
                shutil.rmtree(final, ignore_errors=True)  # stale or poisoned: fetch again, artifacts are immutable
        if self.offline:
            raise ArtifactFail("download", "offline_missing")
        self.pacer.ensure_quota()
        data, _stderr, code = self.counting.run_bytes(["gh", "api", f"repos/{repo}/actions/artifacts/{aid}/zip"])
        if code != 0:
            raise ArtifactFail("download", "gh_failed")
        self.downloads += 1
        extract_zip(data, tmp)
        try:
            os.replace(tmp, final)
        except OSError:
            shutil.rmtree(tmp, ignore_errors=True)
            raise ArtifactFail("download", "write_failed") from None
        try:
            return verify_artifact(final, repo, number)
        except ArtifactFail:
            shutil.rmtree(final, ignore_errors=True)
            raise

    # --- per repo -------------------------------------------------------------------
    def process_repo(self, repo: str, items: list[dict] | None, failure: str | None, saved: dict | None = None) -> None:
        """saved (offline only): this repo's population record from the manifest; None when the manifest has none."""
        if items is None:
            self.repo_reasons.append({"repo": repo, "reason": failure})
            return
        if self.offline:
            record = saved
        else:
            record = self.load_population(repo) if self.missing_check else None  # may raise RateLimitStop
            entry = {"repo": repo, "artifacts": items}
            if record is not None:
                entry["population"] = record
            self.listed[repo.lower()] = entry  # saved to the manifest, population included, so --offline replays this
        if record is not None and record["status"] != "ok":
            self.repo_reasons.append({"repo": repo, "reason": record["status"]})  # M3: population unknown, nothing is taken
            return
        chosen, expired = choose_artifacts(repo, items, self.lo, self.hi)
        population = None
        if record is None:
            self.unfiltered = True
        else:
            population = {int(n): closed_at for n, closed_at in record["closed"].items()}
            for number, closed_at in population.items():
                self.closed_at[f"{repo}#{number}".lower()] = closed_at  # M1: lowercase key, looked up by the row's ticket
            skipped = len((set(chosen) | expired) - set(population))
            if self.offline:
                if record["skipped_outside"] != skipped:
                    raise ToolError("bad_manifest", "manifest population does not match its artifact list")
            else:
                record["skipped_outside"] = skipped
            self.outside += skipped
            chosen = {n: c for n, c in chosen.items() if n in population}
            expired = {n for n in expired if n in population}
        for number in sorted(expired):
            self.ticket_reasons.append({"ticket": f"{repo}#{number}", "reason": "expired"})
        todo = sorted(chosen)
        for index, number in enumerate(todo):
            try:
                self.take(repo, number, *chosen[number])
            except (RateLimitStop, QuotaStop) as e:
                for rest in todo[index:]:  # C-8: tickets not reached are marked, not dropped
                    self.ticket_reasons.append({"ticket": f"{repo}#{rest}", "reason": e.code})
                raise
        if population is not None:
            for number in sorted(population):
                if number not in chosen and number not in expired:
                    self.ticket_reasons.append({"ticket": f"{repo}#{number}", "reason": "no_artifact"})

    def take(self, repo: str, number: int, state: str, item: dict) -> None:
        """One chosen artifact becomes a report row or a failed(stage, code) record. Rate-limit and quota stops propagate."""
        ticket = f"{repo}#{number}"
        self.artifact_count += 1
        if state == "prov":
            self.provisional.add(ticket.lower())
        try:
            snapshot, config = self.obtain(repo, item, number)
        except ArtifactFail as e:
            self.failed.append(failed_record(ticket, e.stage, e.code))
            return
        input_data = None
        if self.costs is not None:
            try:
                input_data = load_cost_input(self.costs, snapshot["ticket"])  # M1: the snapshot's spelling, as the row has
            except TOOL_ERRORS as e:
                self.failed.append(failed_record(ticket, "cost_input", e.code))
                return
        try:
            report = score_ticket(snapshot, input_data, config)
        except TOOL_ERRORS as e:
            self.failed.append(failed_record(ticket, "score", e.code))
            return
        self.reports.append((snapshot_name(ticket), report))
        self.prs += len(snapshot["prs"])

    def load_population(self, repo: str) -> dict:
        """C-6 / M3: the closed tickets that pass select's rule (COMPLETED, level c/d, closedAt in [from, to)), as the manifest
        records them: {"status": "ok", "closed": {"<number>": closed_at}} or {"status": "list_failed" | "truncated"}.
        A failure status means the population is unknown, so it is not guessed; the reason is recorded by process_repo."""
        rows, failure = list_repo(repo, self.lo, self.hi, self.counting, self.sleeper, self.time_func, retry=False)
        if failure is not None:
            return {"status": "list_failed"}
        if len(rows) >= LIST_LIMIT:
            return {"status": "truncated"}
        closed = {}
        for t in eligible_tickets(repo, rows, self.lo, self.hi):
            closed[str(int(t["ticket"].rsplit("#", 1)[1]))] = t["closed_at"]
        return {"status": "ok", "closed": closed}


def run_collect(
    repos_path: str,
    window_from: str,
    window_to: str,
    work: str,
    costs: str | None,
    offline: bool,
    missing_check: bool,
    min_interval: float,
    min_remaining: int,
    table_api=None,
    runner=None,
    bytes_runner=None,
    sleeper=None,
    time_func=None,
) -> int:
    """Returns 0 (complete) or 3 (incomplete, failed, or rate-limit stop; output still published). Raises ToolError for exit 2."""
    lo = parse_utc(window_from, "--from")
    hi = parse_utc(window_to, "--to")
    check_window(lo, hi)
    repos = load_repos(repos_path)
    work_dir = private_location(work, "--work")
    costs_dir = private_location(costs, "--costs") if costs is not None else None
    if costs_dir is not None and not costs_dir.is_dir():
        raise ToolError("costs_missing", "--costs must be an existing directory")

    ensure_private_dir(work_dir, parents=True)
    ensure_private_dir(work_dir / "artifacts")
    manifests = ensure_private_dir(work_dir / "manifests")
    runs = ensure_private_dir(work_dir / "runs")
    manifest_path = manifests / f"{manifest_key(lo, hi, repos)}.json"
    if os.path.islink(manifest_path):
        raise ToolError("unsafe_path", "manifest path is a symlink")

    actual_sleeper = sleeper if sleeper is not None else time.sleep
    actual_time = time_func if time_func is not None else time.time
    text = runner if runner is not None else default_runner
    binary = bytes_runner if bytes_runner is not None else getattr(runner, "run_bytes", default_bytes_runner)
    pacer = Pacer(text, binary, min_interval=min_interval, min_remaining=min_remaining,
                  time_func=actual_time, sleeper=actual_sleeper, stop_on_rate_limit=True)
    counting = Counting(pacer)
    collector = Collector(work=work_dir, costs=costs_dir, offline=offline, missing_check=missing_check and not offline,
                          window=(lo, hi), pacer=pacer, counting=counting, sleeper=actual_sleeper, time_func=actual_time)

    if offline:
        if not manifest_path.is_file():
            raise ToolError("no_manifest", "no artifact manifest for this window and these repos; run collect online first")
        saved = read_json_file(str(manifest_path), "manifest")
        if saved.get("kind") != MANIFEST_KIND or not is_v1(saved.get("schema_version")):
            raise ToolError("bad_manifest", "manifest kind or schema_version is wrong")
        lists = saved.get("lists")
        if not isinstance(lists, dict):
            raise ToolError("bad_manifest", "manifest lists must be an object")
        for key, rec in lists.items():
            if not isinstance(rec, dict) or not isinstance(rec.get("artifacts"), list):
                raise ToolError("bad_manifest", "manifest list entry is malformed")
            rec["artifacts"] = [normalize_artifact(a) for a in rec["artifacts"]]
            if rec.get("population") is not None:
                check_population_record(rec["population"])
    else:
        lists = None

    abort_reason = None
    for repo in sorted(repos, key=str.lower):
        try:
            if abort_reason is not None:
                collector.repo_reasons.append({"repo": repo, "reason": abort_reason})
                continue
            if offline:
                rec = lists.get(repo.lower())
                if rec is None:
                    collector.process_repo(repo, None, "list_failed")
                else:
                    collector.process_repo(repo, rec["artifacts"], None, saved=rec.get("population"))
                continue
            pacer.ensure_quota()
            items, failure = list_artifacts(counting, repo)
            collector.process_repo(repo, items, failure)
        except (RateLimitStop, QuotaStop) as e:
            abort_reason = e.code
            collector.repo_reasons.append({"repo": repo, "reason": abort_reason})

    # #85: the manifest is staged now (a write failure stops here, before anything is published) and moved into place only
    # after publish succeeded, so a failed publish leaves the previous manifest and out.json byte-identical.
    staged = manifest_path.with_name(manifest_path.name + ".staged")
    try:
        if not offline:
            existing = {}
            if manifest_path.is_file() and not os.path.islink(manifest_path):
                try:
                    old = read_json_file(str(manifest_path), "manifest")
                    if old.get("kind") == MANIFEST_KIND and isinstance(old.get("lists"), dict):
                        existing = old["lists"]
                except ToolError:
                    existing = {}
            existing.update(collector.listed)
            doc = {"kind": MANIFEST_KIND, "schema_version": 1, "window": {"from": utc(lo), "to": utc(hi)},
                   "repos": sorted(repos, key=str.lower), "lists": existing}
            replace_atomically(staged, render(doc))
        exit_code = _publish_collect(collector, repos, lo, hi, work_dir, runs, table_api, pacer, counting, abort_reason,
                                     min_interval, min_remaining, offline, missing_check)
        if not offline:
            _install_manifest(staged, manifest_path)
    finally:
        staged.unlink(missing_ok=True)
    return exit_code


def _install_manifest(staged: Path, manifest_path: Path) -> None:
    """Move the staged manifest over the previous one. Called only after publish succeeded (#85)."""
    try:
        os.replace(staged, manifest_path)
        fsync_dir(manifest_path.parent)
    except OSError as e:
        raise ToolError("write_failed", f"cannot publish manifest: {e.strerror}") from None


def _publish_collect(collector, repos, lo, hi, work_dir, runs, table_api, pacer, counting, abort_reason,
                     min_interval, min_remaining, offline, missing_check) -> int:
    table_api = table_api if table_api is not None else load_table_api()
    reasons = collector.repo_reasons + collector.ticket_reasons + [
        {"ticket": f["ticket"], "reason": f"{f['stage']}:{f['code']}"} for f in collector.failed
    ]
    failed = sorted(collector.failed, key=lambda f: (f["ticket"], f["stage"], f["code"]))
    try:
        closed = {r["ticket"]: collector.closed_at.get(r["ticket"].lower()) for _name, r in collector.reports}
        table = table_api.build_table(
            [report for _name, report in collector.reports],
            {"from": utc(lo), "to": utc(hi)},
            closed_at=closed,
            incomplete_reasons=reasons,
        )
        table["failed_tickets"] = failed
        table["provisional_tickets"] = sum(1 for _name, r in collector.reports if r["ticket"].lower() in collector.provisional)
        notes = {NOTE_CROSS_REPO}
        if any(r["reason"] == "no_artifact" for r in collector.ticket_reasons):
            notes.add(NOTE_NO_ARTIFACT)
        if collector.outside:
            word = "ticket" if collector.outside == 1 else "tickets"
            notes.add(f"{collector.outside} {word} with artifacts were outside the c/d population and skipped")
        if offline:
            if collector.unfiltered:
                notes.add(NOTE_NO_LEVEL_OFFLINE)
        elif not missing_check:
            notes.add(NOTE_NO_LEVEL_NO_CHECK)
        table["notes"] = sorted(notes)
        md = table_api.render_md(table)
    except Exception as e:
        raise ToolError("table_failed", f"table step failed: {type(e).__name__}") from None
    incomplete = bool(table.get("incomplete_reasons")) or bool(failed)
    if incomplete:
        md = md.rstrip("\n") + f"\n\n> 不完整：{len(table['incomplete_reasons'])} 項（見 table.json 的 incomplete_reasons）\n"
    else:
        md = md.rstrip("\n") + "\n"

    exit_code = EXIT_INCOMPLETE if incomplete else EXIT_OK
    run = {
        "kind": "mcq-weekly-run",
        "schema_version": 1,
        "command": "collect",
        "tool_version": TOOL_VERSION,
        "window": {"from": utc(lo), "to": utc(hi)},
        "repos": sorted(repos, key=str.lower),
        "artifacts": collector.artifact_count,
        "downloads": collector.downloads,
        "cache_hits": collector.cache_hits,
        "failed": failed,
        "prs": collector.prs,
        "gh_calls": counting.gh_calls,
        "gh_api_calls": counting.gh_api_calls,
        "rate_limit_waits": pacer.quota_pauses,
        "rate_limit_stop": abort_reason,
        "quota_checks": pacer.quota_checks,
        "min_interval": min_interval,
        "min_remaining": min_remaining,
        "missing_check": "skipped" if offline else ("on" if missing_check else "off"),
        "exit_code": exit_code,
    }
    publish(work_dir, runs, None, collector.reports, table, md, run)
    return exit_code
