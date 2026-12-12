"""Drift engine for `mcq-report drift` (design #139 sections 2.1, 3, 3.2, 4.3–4.5, 6, 7).

Reads a snapshot directory written by the reading layer, checks each repo's workflow files against the
policy and the template, and returns a deterministic report dict. Pure: no network, no clock, no
environment. Stdlib only.

Scope: snapshot and template validation, file roles, job extraction, output sanitising, waivers (generic and
the per-repo if_digests of section 2.4.2), summary, and exit codes. The rules themselves are rows in
drift_rules.DEFAULT_RULES; this module only supplies facts (the template, the files, the jobs) and assembles output.
"""

import hashlib
import json
import os
import re

from mcqreport.common import ToolError
# read_policy is re-exported for the reading layer (mcqweekly.collect_callers imports only this module from mcqreport).
from mcqreport.drift_policy import read_policy, repo_names, resolve
from mcqreport.drift_gate import ROLES, analyze_gate, normalize_if
from mcqreport.drift_rules import (
    DEFAULT_RULES, ENTRY_KIND, ERROR, FULL_SHA_RE, INFO, INVALID, KNOWN_CODES, MAX_INT, MAX_LIST, QUALITY_TEMPLATE,
    READ_REASONS, SEVERITY_RANK, WARN, RepoCtx, check_cron, check_detail, check_file, check_job, check_permissions,
    check_ref, check_repo as check_repo_name, check_runner, gate_output, make_finding,
)
from mcqreport.wfparse import MAX_BYTES, ParseError, parse_workflow

KIND = "mcq-caller-drift"
SNAPSHOT_KIND = "mcq-caller-snapshot"
SNAPSHOT_SCHEMA_VERSION = 1  # snapshots and collect_callers run records (#165 D-3)
OUTPUT_SCHEMA_VERSION = 2  # build_drift output; bumped for the quality kind and legacy meaning change (#165 D-3)
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_REPO_FILES = 50
ENTRY_RE = re.compile(r"(code-quality-report|task-quality-report|quality)\.ya?ml")
ENTRY_PREFIX = "/.github/workflows/"
SHA256_RE = re.compile(r"[0-9a-f]{64}")
FILE_STATUSES = ("ok", "too_large", "read_failed")
BEHIND_STATUSES = ("ok", "not_ancestor", "ahead_of_latest", "unknown_pin", "unavailable")
FAIL_ON = ("warn", "error")
NOT_DRIFT = ("read_failed", "file_skipped")
SNAPSHOT_KEYS = frozenset({"kind", "schema_version", "mcq_repo", "latest", "behind", "template", "repos"})


class _Internal(ToolError):
    """A rule returned a finding for another code. Not a user error; reported as exit 2 with code internal."""


def _snap(message: str):
    return ToolError("bad_snapshot", message)


def _unsafe(message: str):
    return ToolError("unsafe_path", message)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_sha256(value) -> bool:
    return isinstance(value, str) and SHA256_RE.fullmatch(value) is not None


# ---- snapshot reading and validation (C-17, C-32) ----------------------------------------------------


def _reject_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise _snap("duplicate key in snapshot JSON")
        out[key] = value
    return out


def _load_snapshot_json(path: str):
    if os.path.islink(path) or not os.path.isfile(path):
        raise _snap("snapshot.json is missing or not a regular file")
    data = _read_limited(path, MAX_SNAPSHOT_BYTES)
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_reject_duplicates)
    except ToolError:
        raise
    except (ValueError, OverflowError, RecursionError):
        raise ToolError("bad_json", "snapshot.json is not valid JSON") from None


def _read_limited(path: str, limit: int) -> bytes:
    """Read at most limit bytes; a longer file is a bad_snapshot, not a silent truncation."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(limit + 1)
    except OSError as e:
        raise ToolError("unreadable", f"snapshot file: {e.strerror}") from None
    if len(data) > limit:
        raise _snap("snapshot file is larger than allowed")
    return data


def _resolve_under(base: str, rel, code_error):
    """A safe relative path under base: no absolute, no '..', no empty or '.' parts, no symlink on the way."""
    if not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel:
        raise code_error("path is not a safe relative path")
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise code_error("path is not a safe relative path")
    current = base
    for part in parts:
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise code_error("path crosses a symlink")
    if not os.path.isfile(current) or not os.path.realpath(current).startswith(os.path.realpath(base) + os.sep):
        raise code_error("path is not a regular file under the snapshot")
    return current


def _read_verified(path: str, size, sha: str) -> bytes:
    """Read a listed file. Its size (when recorded) and sha256 must match the bytes on disk (C-17)."""
    data = _read_limited(path, MAX_BYTES)
    if (size is not None and len(data) != size) or _sha(data) != sha:
        raise _snap("snapshot file does not match its recorded size or sha256")
    return data


def _check_latest(obj):
    if not isinstance(obj, dict) or set(obj) != {"ref", "name"}:
        raise _snap("latest needs ref and name")
    if not isinstance(obj["ref"], str) or not FULL_SHA_RE.fullmatch(obj["ref"]):
        raise _snap("latest.ref must be a 40-character lowercase sha")
    name = obj["name"]
    if name is not None and (not isinstance(name, str) or check_ref(name) == INVALID):
        raise _snap("latest.name must be a short token or null")
    return {"ref": obj["ref"], "name": name}


def _check_behind(obj):
    if not isinstance(obj, dict):
        raise _snap("behind must be an object")
    out = {}
    for sha, entry in obj.items():
        if not isinstance(sha, str) or not FULL_SHA_RE.fullmatch(sha):
            raise _snap("behind keys must be 40-character lowercase shas")
        if not isinstance(entry, dict) or not set(entry) <= {"status", "behind_by"}:
            raise _snap("behind entries need status and optional behind_by")
        if entry.get("status") not in BEHIND_STATUSES:
            raise _snap("behind status is not allowed")
        behind_by = entry.get("behind_by")
        if behind_by is not None and (not _is_int(behind_by) or not 0 <= behind_by <= MAX_INT):
            raise _snap("behind_by must be a non-negative integer or null")
        out[sha] = {"status": entry["status"], "behind_by": behind_by}
    return out


def _load_template_entry(snap_dir: str, obj):
    """A template file: path under template/, sha256 verified. Returns its bytes."""
    if not isinstance(obj, dict) or set(obj) != {"path", "sha256"}:
        raise _snap("template entries need path and sha256")
    if not isinstance(obj["path"], str) or not obj["path"].startswith("template/") or not _is_sha256(obj["sha256"]):
        raise _snap("template entry needs a path under template/ and a sha256")
    path = _resolve_under(snap_dir, obj["path"], _snap)
    data = _read_limited(path, MAX_BYTES)
    if _sha(data) != obj["sha256"]:
        raise _snap("template file does not match its recorded sha256")
    return data


def _check_template(obj, snap_dir: str):
    if not isinstance(obj, dict) or set(obj) != {"caller", "reusables"}:
        raise _snap("template needs caller and reusables")
    reusables = obj["reusables"]
    if not isinstance(reusables, dict) or set(reusables) != {"code", "task"}:
        raise _snap("template.reusables needs code and task")
    return {
        "caller": _load_template_entry(snap_dir, obj["caller"]),
        "code": _load_template_entry(snap_dir, reusables["code"]),
        "task": _load_template_entry(snap_dir, reusables["task"]),
    }


def _check_file_entry(item, snap_dir: str, repo: str):
    """One listed file. Non-ok entries carry no path and no content."""
    if not isinstance(item, dict) or "name" not in item or "status" not in item:
        raise _snap("file entries need name and status")
    if not isinstance(item["name"], str) or check_file(item["name"]) == INVALID:
        raise _snap("file name is not allowed")
    status, size = item["status"], item.get("size")
    if status not in FILE_STATUSES or (size is not None and (not _is_int(size) or not 0 <= size <= MAX_INT)):
        raise _snap("file status or size is not allowed")
    if status != "ok":
        if item.get("path") is not None or item.get("sha256") is not None:
            raise _snap("a file that was not read carries no path or sha256")
        return {"name": item["name"], "status": status, "size": size, "sha256": None, "data": None}
    return _load_ok_file(item, size, snap_dir)


def _load_ok_file(item, size, snap_dir: str):
    if not _is_int(size) or not _is_sha256(item.get("sha256")):
        raise _snap("ok file needs an integer size and a 64-character sha256")
    path = item.get("path")
    if not isinstance(path, str) or not path.startswith("files/"):
        raise _snap("ok file path must be under files/")
    if size > MAX_BYTES:  # C-5: over the byte limit is too_large whatever the entry says; never read or parsed
        return {"name": item["name"], "status": "too_large", "size": size, "sha256": None, "data": None}
    data = _read_verified(_resolve_under(snap_dir, path, _unsafe), size, item["sha256"])
    return {"name": item["name"], "status": "ok", "size": size, "sha256": item["sha256"], "data": data}


def _check_repo_row(row, snap_dir: str):
    if not isinstance(row, dict) or set(row) != {"repo", "status", "error", "files"}:
        raise _snap("repo rows need repo, status, error and files")
    if not isinstance(row["repo"], str) or check_repo_name(row["repo"]) == INVALID:
        raise _snap("repo must be OWNER/REPO")
    status, error = row["status"], row["error"]
    if not ((status == "ok" and error is None) or (status == "read_failed" and error in READ_REASONS)):
        raise _snap("repo status and error do not agree")
    if not isinstance(row["files"], list) or len(row["files"]) > MAX_REPO_FILES:
        raise _snap("repo files must be a list within the limit")
    if status == "read_failed" and row["files"]:
        raise _snap("a failed repo lists no files")
    files = [_check_file_entry(item, snap_dir, row["repo"]) for item in row["files"]]
    if len({item["name"] for item in files}) != len(files):
        raise _snap("repo file names must be unique")
    return {"repo": row["repo"], "status": status, "error": error, "files": sorted(files, key=lambda f: f["name"])}


def _check_repos_list(obj, snap_dir: str):
    if not isinstance(obj, list):
        raise _snap("repos must be a list")
    rows = [_check_repo_row(row, snap_dir) for row in obj]
    keys = [row["repo"].lower() for row in rows]
    if len(set(keys)) != len(keys):
        raise _snap("repo names must be unique, case-insensitively")
    if keys != sorted(keys):
        raise _snap("repos must be sorted by lowercase name")
    return rows


def load_snapshot(snap_dir: str, mcq_repo: str) -> dict:
    """Validate snapshot.json and every file it lists (C-17). Returns the checked model with file bytes."""
    if not os.path.isdir(snap_dir):
        raise ToolError("bad_arguments", "--snapshot must be a directory")
    obj = _load_snapshot_json(os.path.join(snap_dir, "snapshot.json"))
    if not isinstance(obj, dict) or set(obj) != SNAPSHOT_KEYS:
        raise _snap("snapshot has missing or unknown top-level keys")
    version = obj["schema_version"]
    if obj["kind"] != SNAPSHOT_KIND or not _is_int(version) or version != SNAPSHOT_SCHEMA_VERSION:
        raise _snap(f"snapshot must have kind {SNAPSHOT_KIND} and schema_version {SNAPSHOT_SCHEMA_VERSION}")
    if obj["mcq_repo"] != mcq_repo:
        raise _snap("snapshot mcq_repo differs from the policy")
    return {
        "latest": _check_latest(obj["latest"]),
        "behind": _check_behind(obj["behind"]),
        "template": _check_template(obj["template"], snap_dir),
        "repos": _check_repos_list(obj["repos"], snap_dir),
    }


# ---- template (bad_template) -------------------------------------------------------------------------


def _event_names(doc) -> set:
    """Trigger names under `on` in any of its three shapes (§2.1.5): mapping keys, a scalar, or sequence items."""
    on = doc.get("on")
    if isinstance(on, dict):
        return set(on)
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return {item for item in on if isinstance(item, str)}
    return set()


def _input_names(doc) -> frozenset:
    """The `with` keys a reusable accepts: on.workflow_call.inputs (§3.3)."""
    on = doc.get("on")
    call = on.get("workflow_call") if isinstance(on, dict) else None
    inputs = call.get("inputs") if isinstance(call, dict) else None
    return frozenset(inputs) if isinstance(inputs, dict) else frozenset()


def build_template(caller: bytes, template: dict, mcq_repo: str) -> dict:
    """The facts the rules compare against: template jobs by kind, its crons and issues trigger, the reusables'
    inputs, and the task gate (G-8: exit 2 bad_template unless the template task gate is ok)."""
    try:
        docs = {"caller": parse_workflow(caller), "code": parse_workflow(template["code"]),
                "task": parse_workflow(template["task"])}
    except ParseError:
        raise ToolError("bad_template", "template workflow does not parse") from None
    jobs = {"quality": {"runs_on": QUALITY_TEMPLATE["runs_on"], "permissions": dict(QUALITY_TEMPLATE["permissions"])}}
    for job in extract_jobs(docs["caller"], mcq_repo)[0]:
        if job["kind"] in ("code", "task"):
            jobs.setdefault(job["kind"], job)
    has_issues = "issues" in _event_names(docs["caller"])
    task = jobs.get("task")
    task_if = task["if"] if task is not None else None
    task_gate = analyze_gate(task_if, has_issues, frozenset(ROLES))
    if task_gate["state"] != "ok":
        raise ToolError("bad_template", "template task gate is not in the standard form")
    return {
        "jobs": jobs, "crons": _schedule_of(docs["caller"]), "has_issues": has_issues,
        "reusable_inputs": {
            "code": _input_names(docs["code"]), "task": _input_names(docs["task"]),
            "quality": QUALITY_TEMPLATE["inputs"],
        },
        "task_gate": task_gate, "task_n1": normalize_if(task_if).n1,
    }


# ---- per-file classification and job extraction (§2.1, §2.3) -----------------------------------------


def _has_content(data: bytes) -> bool:
    body = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
    return any(line.strip() and not line.strip().startswith(b"#") for line in body.splitlines())


def _classify(item, mcq_repo: str):
    """Returns (role, doc, parse_error) for one file (§2.1.1–§2.1.3)."""
    if item["status"] != "ok":
        return "unknown", None, None
    data = item["data"]
    if not _has_content(data) or mcq_repo.lower().encode() not in data.lower():
        return "ignored", None, None
    try:
        return "caller", parse_workflow(data), None
    except ParseError as err:
        return "unparseable", None, err


def _schedule_of(doc) -> list:
    """Crons under on.schedule[] when `on` is a mapping and schedule is a list (§2.1.5). Non-strings become INVALID."""
    on = doc.get("on")
    if not isinstance(on, dict) or not isinstance(on.get("schedule"), list):
        return []
    crons = []
    for item in on["schedule"]:
        if isinstance(item, dict) and "cron" in item:
            crons.append(item["cron"] if isinstance(item["cron"], str) else INVALID)
    return crons


def _entry_of(uses: str, prefix: str):
    """(entry name, ref) for a uses value that points into MCQ's workflows; None for anything else."""
    if uses[: len(prefix)].lower() != prefix.lower():
        return None
    name, sep, ref = uses[len(prefix):].partition("@")
    return name, (ref if sep else "")


def _with_fields(body: dict, job: dict) -> None:
    """Fill qmetrics_ref, runs_on and with_keys. Type mismatches are recorded in job['malformed'] (§2.3)."""
    with_block = body.get("with")
    if with_block is None:
        return
    if not isinstance(with_block, dict):
        job["malformed"].add("with")
        return
    job["with_keys"] = sorted(with_block)
    qmetrics = with_block.get("qmetrics-ref")
    if qmetrics is not None and not isinstance(qmetrics, str):
        job["malformed"].add("with")
    else:
        job["qmetrics_ref"] = qmetrics
    runs_on = with_block.get("runs-on")
    if isinstance(runs_on, list) and all(isinstance(item, str) for item in runs_on):
        job["runs_on"] = json.dumps(runs_on, separators=(",", ":"))
    elif runs_on is not None and not isinstance(runs_on, str):
        job["malformed"].add("runs_on")
    else:
        job["runs_on"] = runs_on


def _permissions_of(body: dict, job: dict, top) -> None:
    """The job's permissions, and the effective ones: the job level when written, else the file top level (D-6)."""
    perms = body.get("permissions")
    if perms is None:
        job["effective_permissions"] = top
        return
    if not isinstance(perms, dict) or any(not isinstance(v, str) for v in perms.values()):
        job["malformed"].add("permissions")
        return
    job["permissions"] = dict(perms)
    job["effective_permissions"] = job["permissions"]


def _job_of(job_id: str, body: dict, found, mcq_repo: str, top) -> dict:
    """One MCQ job. kind is None when the entry file name is not a known one (unknown_entry).

    A quality.yml job is quality when with.qmetrics-ref is present (a malformed with stays quality, D-1 / C-1);
    otherwise it is the legacy shape the drift reports as legacy_entry.
    """
    name, ref = found
    matched = ENTRY_RE.fullmatch(name)
    kind = ENTRY_KIND[matched.group(1)] if matched else None
    job = {
        "job": job_id, "kind": kind, "entry": name, "uses_ref": ref, "qmetrics_ref": None,
        "runs_on": None, "permissions": {}, "effective_permissions": None,
        "with_keys": [], "malformed": set(), "if": None, "has_issues": False,
    }
    if kind is None:
        return job
    if isinstance(body.get("if"), str):
        job["if"] = body["if"]
    elif "if" in body:
        job["malformed"].add("if")
    _with_fields(body, job)
    if kind == "quality" and job["qmetrics_ref"] is None and "with" not in job["malformed"]:
        job["kind"] = "legacy"
    _permissions_of(body, job, top)
    if job["kind"] == "quality" and not isinstance(job["effective_permissions"], (dict, str, type(None))):
        job["malformed"].add("permissions")
    return job


def extract_jobs(doc: dict, mcq_repo: str):
    """MCQ jobs of one caller file, and file-level field errors. Returns (jobs, field_errors).

    Only jobs whose `uses` points into MCQ's workflows are read (§2.1.4); everything else is ignored.
    field_errors are {job, field} (job None for the jobs mapping itself).
    """
    jobs_node = doc.get("jobs")
    if jobs_node is None:
        return [], []
    if not isinstance(jobs_node, dict):
        return [], [{"job": None, "field": "jobs"}]
    prefix = f"{mcq_repo}{ENTRY_PREFIX}"
    jobs = []
    for job_id in sorted(jobs_node):
        body = jobs_node[job_id]
        if not isinstance(body, dict) or not isinstance(body.get("uses"), str):
            continue
        found = _entry_of(body["uses"], prefix)
        if found is not None:
            jobs.append(_job_of(job_id, body, found, mcq_repo, doc.get("permissions")))
    errors = [
        {"job": job["job"], "field": field}
        for job in jobs if job["kind"] is not None
        for field in sorted(job["malformed"])
    ]
    return jobs, errors


def _file_role(jobs: list) -> str:
    return "legacy" if any(job["kind"] == "legacy" for job in jobs) else "caller"


def _row_status(row, files: list, policy_r: dict) -> str:
    if row["status"] == "read_failed" or any(item["status"] == "read_failed" for item in files):
        return "read_failed"
    return "excluded" if not policy_r["expected_jobs"] else "ok"


def _add_jobs(file_name: str, file_jobs: list, jobs: list, unknown: list) -> None:
    """Tag each job with its file; unknown entries go to `unknown`, MCQ jobs to `jobs`."""
    for job in file_jobs:
        job["file"] = file_name
        if job["kind"] is None:
            unknown.append({"file": file_name, "entry": job["entry"]})
        else:
            jobs.append(job)


def _file_facts(doc) -> dict:
    """What a parsed file says beyond its jobs: its issues trigger, its schedule crons, its top-level permissions."""
    return {
        "has_issues": "issues" in _event_names(doc), "crons": _schedule_of(doc),
        "permissions_top": doc.get("permissions"),
    }


def _build_ctx(row, policy_r: dict, mcq_repo: str, behind: dict, template: dict):
    """Classify files, extract jobs, and assemble the RepoCtx the rules read. Also returns the caller crons."""
    files, jobs, unknown, errors, schedule = [], [], [], [], []
    for item in row["files"]:
        role, doc, err = _classify(item, mcq_repo)
        entry = {"name": item["name"], "role": role, "status": item["status"], "sha256": item["sha256"],
                 "size": item["size"], "parse_error": err, "has_issues": False, "crons": [], "permissions_top": None}
        if doc is not None:
            file_jobs, file_errors = extract_jobs(doc, mcq_repo)
            entry["role"] = _file_role(file_jobs)
            entry.update(_file_facts(doc))
            for job in file_jobs:
                job["has_issues"] = entry["has_issues"]
            _add_jobs(item["name"], file_jobs, jobs, unknown)
            errors.extend(dict(error, file=item["name"]) for error in file_errors)
            schedule.extend(entry["crons"])
        files.append(entry)
    jobs.sort(key=lambda job: (job["file"], job["job"]))
    ctx = RepoCtx(
        repo=row["repo"], status=_row_status(row, files, policy_r),
        read_error=row["error"] if row["status"] == "read_failed" else None,
        policy=policy_r, files=files, jobs=jobs, unknown_entries=unknown, field_errors=errors, behind=behind,
        template=template,
    )
    return ctx, schedule


# ---- sanitising and waivers (§3.2, C-28, C-15) -------------------------------------------------------


def _sanitize_finding(finding: dict):
    """Clean one finding: file, job and detail values. Returns (clean finding, extra unparseable findings)."""
    file_name, job_name = finding["file"], finding["job"]
    extras = []
    if file_name is not None and check_file(file_name) == INVALID:
        file_name = INVALID
    if job_name is not None and check_job(job_name) == INVALID:
        job_name = INVALID
        extras.append(make_finding("unparseable", ERROR, file=file_name, parse_code="field_malformed", field="jobs"))
    detail, invalid = check_detail(finding["code"], finding["detail"])
    for field_name in invalid:
        extras.append(make_finding("unparseable", ERROR, file=file_name, job=job_name, parse_code="field_malformed", field=field_name))
    clean = {"code": finding["code"], "severity": finding["severity"], "file": file_name, "job": job_name, "detail": detail}
    return clean, extras


def _waiver_reason(finding: dict, waivers: list):
    """The first waiver that matches the raw code, file and job. Waivers see unsanitised values (§4.2)."""
    for waiver in waivers:
        if waiver["code"] != finding["code"]:
            continue
        if waiver.get("job") is not None and waiver["job"] != finding["job"]:
            continue
        if waiver.get("file") is not None and waiver["file"] != finding["file"]:
            continue
        return waiver["reason"]
    return None


def _digest_reason(finding: dict, digests: list):
    """The reason of an if_digests entry that matches a gate_nonstandard finding's if_sha256 (§2.4.2)."""
    if finding["code"] != "gate_nonstandard":
        return None
    for digest in digests:
        if digest["sha256"] == finding["detail"].get("if_sha256"):
            return digest["reason"]
    return None


def _emit(raw: dict, clean: dict, ctx: RepoCtx, hits: list) -> dict:
    """Mark one finding waived by a generic waiver, or else by a digest (recorded in hits, C-11)."""
    reason = _waiver_reason(raw, ctx.policy["waivers"])
    if reason is None:
        reason = _digest_reason(raw, ctx.policy["if_digests"])
        if reason is not None:
            hits.append({"repo": ctx.repo, "file": clean["file"], "job": clean["job"],
                         "if_sha256": raw["detail"]["if_sha256"], "reason": reason})
    clean["waived"] = reason is not None
    clean["waiver_reason"] = reason
    return clean


def _run_rules(ctx: RepoCtx, rules) -> list:
    """Every rule's findings, each checked against the code of its row. A failed repo runs only read_failed."""
    out = []
    for code, rule in rules:
        if ctx.status == "read_failed" and code != "read_failed":
            continue
        for finding in rule(ctx):
            if finding["code"] != code:
                raise _Internal("internal", f"rule for {code} returned a finding with another code")
            out.append(finding)
    return out


def check_repo(ctx: RepoCtx, rules=DEFAULT_RULES, hits=None) -> list:
    """Findings for one repo: rules run, values sanitised, waivers applied. Unsorted."""
    hits = [] if hits is None else hits
    out = []
    for raw in _run_rules(ctx, rules):
        clean, extras = _sanitize_finding(raw)
        out.append(_emit(raw, clean, ctx, hits))
        for extra in extras:
            out.append(_emit(extra, _sanitize_finding(extra)[0], ctx, hits))
    return out


def _dedupe(findings: list) -> list:
    """Identical findings are reported once (L4: an invalid job id produces the same unparseable from two places)."""
    seen, out = set(), []
    for finding in findings:
        key = json.dumps({k: finding[k] for k in ("code", "severity", "file", "job", "detail")}, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(finding)
    return out


def _finding_key(finding: dict):
    return (
        SEVERITY_RANK[finding["severity"]], finding["code"], finding["file"] or "", finding["job"] or "",
        json.dumps(finding["detail"], sort_keys=True),
    )


# ---- output fields for files, jobs and schedule -----------------------------------------------------


def _job_output(job: dict, behind: dict, gate):
    """One job in the output with its fields sanitised. Returns (dict, extra unparseable findings).

    uses_ref and qmetrics_ref invalid values are already reported by the pin_invalid rule, so no extra
    finding is added for them here.
    """
    extras = []
    job_name = check_job(job["job"])
    if job_name == INVALID:
        extras.append(make_finding("unparseable", ERROR, file=job["file"], parse_code="field_malformed", field="jobs"))
    runs_on = job["runs_on"]
    if runs_on is not None and check_runner(runs_on) == INVALID:
        extras.append(make_finding("unparseable", ERROR, file=job["file"], job=job_name, parse_code="field_malformed", field="runs_on"))
    perms, bad = check_permissions(job["permissions"])
    if bad:
        extras.append(make_finding("unparseable", ERROR, file=job["file"], job=job_name, parse_code="field_malformed", field="permissions"))
    entry = behind.get(job["uses_ref"])
    qmetrics = job["qmetrics_ref"]
    out = {
        "file": job["file"], "job": job_name, "kind": job["kind"],
        "uses_ref": check_ref(job["uses_ref"]),
        "qmetrics_ref": None if qmetrics is None else check_ref(qmetrics),
        "behind": entry.get("behind_by") if entry else None,
        "behind_status": entry["status"] if entry else "unknown",
        "gate": gate,
        "runs_on": None if runs_on is None else check_runner(runs_on),
        "permissions": perms,
    }
    return out, extras


def _schedule_output(crons: list):
    """Sorted distinct crons (at most MAX_LIST). Returns (output list, extra unparseable findings)."""
    values = sorted(set(crons))
    if len(values) > MAX_LIST:
        return [INVALID], [make_finding("unparseable", ERROR, parse_code="field_malformed", field="schedule")]
    checked, extras = [], []
    for cron in values:
        value = check_cron(cron)
        if value == INVALID:
            extras.append(make_finding("unparseable", ERROR, parse_code="field_malformed", field="schedule"))
        checked.append(value)
    return checked, extras


def _files_output(files: list) -> list:
    return [{"name": item["name"], "role": item["role"], "sha256": item["sha256"]} for item in files]


def _pins_summary(jobs_out: list, behind: dict) -> list:
    """Distinct full-SHA pins, sorted by ref; `jobs` counts the jobs (per repo, file and job) that pin it by uses or qmetrics."""
    users = {}
    for job in jobs_out:
        for ref in (job["uses_ref"], job["qmetrics_ref"]):
            if ref is not None and FULL_SHA_RE.fullmatch(ref):
                users.setdefault(ref, set()).add((job["repo"], job["file"], job["job"]))
    out = []
    for ref in sorted(users):
        entry = behind.get(ref)
        out.append({"ref": ref, "jobs": len(users[ref]), "behind": entry.get("behind_by") if entry else None})
    return out


# ---- repo and report assembly -----------------------------------------------------------------------


def _check_one_repo(row, policy: dict, behind: dict, rules, template: dict, hits: list):
    """(repo output dict, job outputs) for one snapshot row. Digest waivers are appended to hits."""
    policy_r = resolve(policy, row["repo"])
    ctx, schedule = _build_ctx(row, policy_r, policy["mcq_repo"], behind, template)
    findings = check_repo(ctx, rules, hits)
    jobs_out = []
    for job in ctx.jobs:
        out, extras = _job_output(job, behind, gate_output(ctx, job))
        jobs_out.append(out)
        findings.extend(_emit(extra, _sanitize_finding(extra)[0], ctx, hits) for extra in extras)
    crons, cron_extras = _schedule_output(schedule)
    findings.extend(_emit(extra, _sanitize_finding(extra)[0], ctx, hits) for extra in cron_extras)
    findings = _dedupe(findings)
    findings.sort(key=_finding_key)
    repo_out = {
        "repo": row["repo"], "status": ctx.status, "files": _files_output(ctx.files),
        "jobs": sorted(jobs_out, key=lambda j: (j["file"], j["job"])), "schedule": crons, "findings": findings,
    }
    return repo_out, jobs_out


def _check_policy_repos(policy: dict, rows: list) -> None:
    known = {row["repo"].lower() for row in rows}
    for name in repo_names(policy):
        if name.lower() not in known:
            raise ToolError("bad_policy", "policy repos has a key that is not in the snapshot")


def _summary(repos_out: list, findings_all: list, pins: list, digest_hits: list) -> dict:
    """Counts. by_code and by_severity count every emitted finding, waived ones included; waived is separate."""
    by_code = {code: 0 for code in KNOWN_CODES}
    by_severity = {ERROR: 0, WARN: 0, INFO: 0}
    for finding in findings_all:
        by_code[finding["code"]] = by_code.get(finding["code"], 0) + 1
        by_severity[finding["severity"]] += 1
    statuses = [repo["status"] for repo in repos_out]
    return {
        "repos": len(repos_out),
        "ok": statuses.count("ok"),
        "read_failed": statuses.count("read_failed"),
        "excluded": statuses.count("excluded"),
        "with_drift": 0,
        "distinct_pins": len(pins),
        "pins": pins,
        "by_code": by_code,
        "by_severity": by_severity,
        "waived": sum(1 for f in findings_all if f["waived"]),
        "waived_digests": sorted(digest_hits, key=lambda h: (h["repo"].lower(), h["file"] or "", h["job"] or "")),
        "skipped_files": sum(1 for f in findings_all if f["code"] == "file_skipped"),
        "incomplete": "read_failed" in statuses,
    }


def _counts_as_drift(finding: dict, fail_on: str) -> bool:
    if finding["waived"] or finding["code"] in NOT_DRIFT:
        return False
    return SEVERITY_RANK[finding["severity"]] <= SEVERITY_RANK[fail_on]


def build_drift(snapshot_dir: str, policy: dict, *, policy_sha256: str, template_bytes: bytes | None = None,
                fail_on: str = "warn", rules=DEFAULT_RULES) -> dict:
    """The drift report for one snapshot. Everything knowable up front is checked before the report is built."""
    if fail_on not in FAIL_ON:
        raise ToolError("bad_arguments", "--fail-on must be warn or error")
    snap = load_snapshot(snapshot_dir, policy["mcq_repo"])
    caller = template_bytes if template_bytes is not None else snap["template"]["caller"]
    template = build_template(caller, snap["template"], policy["mcq_repo"])
    _check_policy_repos(policy, snap["repos"])
    behind = snap["behind"]
    repos_out, jobs_all, digest_hits = [], [], []
    for row in snap["repos"]:
        repo_out, jobs_out = _check_one_repo(row, policy, behind, rules, template, digest_hits)
        repos_out.append(repo_out)
        jobs_all.extend(dict(job, repo=repo_out["repo"]) for job in jobs_out)
    findings_all = [finding for repo in repos_out for finding in repo["findings"]]
    pins = _pins_summary(jobs_all, behind)
    summary = _summary(repos_out, findings_all, pins, digest_hits)
    summary["with_drift"] = sum(1 for repo in repos_out if any(_counts_as_drift(f, fail_on) for f in repo["findings"]))
    return {
        "kind": KIND, "schema_version": OUTPUT_SCHEMA_VERSION, "mcq_repo": policy["mcq_repo"],
        "latest": snap["latest"], "template_sha256": _sha(caller), "policy_sha256": policy_sha256,
        "fail_on": fail_on, "repos": repos_out, "summary": summary,
    }


def exit_code(report: dict) -> int:
    """4 for drift wins over 3 for incomplete reads (§4.5). 0 otherwise."""
    summary = report["summary"]
    if summary["with_drift"] > 0:
        return 4
    if summary["incomplete"]:
        return 3
    return 0


def _cell(value) -> str:
    """A Markdown table cell: pipes escaped, line breaks flattened. Policy reasons are free text."""
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_md(report: dict) -> str:
    """Summary, a findings table per repo, then the waived findings. Only sanitised values and policy reasons."""
    summary = report["summary"]
    lines = [
        "# mcq-caller-drift", "",
        f"- mcq repo: {_cell(report['mcq_repo'])}",
        f"- latest: {_cell(report['latest']['ref'])} ({_cell(report['latest']['name'] or 'no name')})",
        f"- fail-on: {report['fail_on']}", "",
        "| repos | ok | read_failed | excluded | with_drift | distinct_pins |",
        "|---|---|---|---|---|---|",
        f"| {summary['repos']} | {summary['ok']} | {summary['read_failed']} | {summary['excluded']} "
        f"| {summary['with_drift']} | {summary['distinct_pins']} |",
        "", "| code | count |", "|---|---|",
    ]
    lines.extend(f"| {code} | {count} |" for code, count in summary["by_code"].items())
    lines.extend(["", "| pin | jobs | behind |", "|---|---|---|"])
    lines.extend(
        f"| {_cell(pin['ref'])} | {pin['jobs']} | {_cell('-' if pin['behind'] is None else pin['behind'])} |"
        for pin in summary["pins"]
    )
    lines.append("")
    for repo in report["repos"]:
        lines.extend(_repo_md(repo))
    waived = [(repo["repo"], f) for repo in report["repos"] for f in repo["findings"] if f["waived"]]
    if waived:
        lines.extend(["## waived", "", "| repo | code | file | job | reason |", "|---|---|---|---|---|"])
        lines.extend(
            f"| {_cell(repo)} | {f['code']} | {_cell(f['file'] or '-')} | {_cell(f['job'] or '-')} | {_cell(f['waiver_reason'])} |"
            for repo, f in waived
        )
        lines.append("")
    return "\n".join(lines) + "\n"


def _repo_md(repo: dict) -> list:
    lines = [f"## {_cell(repo['repo'])} ({repo['status']})", ""]
    active = [f for f in repo["findings"] if not f["waived"]]
    if not active:
        return lines + ["no findings", ""]
    lines.extend(["| severity | code | file | job | detail |", "|---|---|---|---|---|"])
    for f in active:
        detail = _cell(json.dumps(f["detail"], sort_keys=True, ensure_ascii=True))
        lines.append(f"| {f['severity']} | {f['code']} | {_cell(f['file'] or '-')} | {_cell(f['job'] or '-')} | {detail} |")
    return lines + [""]
