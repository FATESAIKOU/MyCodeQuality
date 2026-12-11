"""Rule table and output-field validators for `mcq-report drift` (design #139 sections 1.1, 3, 3.2, D9).

Stdlib only. Rules are pure functions of a read-only RepoCtx: they do not touch files, the clock, or the
network. DEFAULT_RULES is a tuple of (code, function) pairs; adding a rule means adding a row, not editing
the engine (C-29).

PR-2a implements the pin, job, legacy, and file-level codes. The gate, cron, runs-on, permissions and
with-key codes are listed in KNOWN_CODES and their detail keys are validated, but they have no rule
yet (PR-2b).
"""

import json
import re
from dataclasses import dataclass, field

from mcqreport.names import REPO_RE

INVALID = "<invalid>"

ERROR = "error"
WARN = "warn"
INFO = "info"
SEVERITY_RANK = {ERROR: 0, WARN: 1, INFO: 2}

ROLES = ("OWNER", "MEMBER", "COLLABORATOR", "CONTRIBUTOR")
KINDS = ("code", "task", "legacy")
ENTRY_KIND = {"code-quality-report": "code", "task-quality-report": "task", "quality": "legacy"}
FIELDS = ("on", "schedule", "permissions", "runs_on", "with", "if", "uses", "jobs")
PARSE_CODES = (
    "empty_file", "too_large", "too_many_lines", "bad_utf8", "tab_indent", "bad_indent", "duplicate_key",
    "unsupported_syntax", "bad_scalar", "too_deep", "not_a_mapping", "field_malformed",
)
READ_REASONS = (
    "list_failed", "not_found_or_no_access", "fetch_failed", "too_many_files", "rate_limited",
    "quota_unknown", "blob_mismatch", "bad_listing",
)
PIN_STALE_REASONS = ("behind", "not_ancestor", "ahead_of_latest", "unknown")

KNOWN_CODES = (
    "read_failed", "file_skipped", "no_caller", "unparseable", "unknown_entry", "unknown_with_key",
    "legacy_entry", "job_shape", "pin_invalid", "pin_split", "pin_not_allowed", "pin_stale",
    "gate_missing", "gate_nonstandard", "issue_trigger_missing", "if_differs", "cron_differs",
    "cron_if_mismatch", "runs_on_differs", "permissions_drift",
)
# Codes whose rules are implemented in this PR (PR-2a). The rest are PR-2b.
PR2A_CODES = (
    "read_failed", "file_skipped", "no_caller", "unparseable", "unknown_entry", "legacy_entry", "job_shape",
    "pin_invalid", "pin_split", "pin_not_allowed", "pin_stale",
)

# Every reason string §3.2 allows in detail.reason, across codes.
REASONS = frozenset(
    READ_REASONS + PIN_STALE_REASONS + (
        "too_large", "uses_not_sha", "qmetrics_missing", "qmetrics_not_sha", "ref_mismatch", "excess",
        "missing", "toplevel", "no_on_issues", "not_exact", "roles_unparseable", "roles_invalid",
        "roles_extra", "roles_missing", "unparseable_if", "non_ascii_in_expr", "quote_rewrite_unsafe",
    )
)

# ---- §3.2 value patterns ----------------------------------------------------------------------------

REPO_NAME_RE = re.compile(REPO_RE.pattern)
FILE_RE = re.compile(r"[A-Za-z0-9._-]{1,100}\.ya?ml")
JOB_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
KEY_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
REF_RE = re.compile(r"[A-Za-z0-9._/-]{1,64}")
REFS_KEY_RE = re.compile(r"[A-Za-z0-9._/-]{1,100}")
FULL_SHA_RE = re.compile(r"[0-9a-f]{40}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
RUNNER_RE = re.compile(r"[A-Za-z0-9._:/-]{1,64}")
RUNNER_ELEM_RE = re.compile(r"[A-Za-z0-9._-]{1,32}")
RUNNER_JSON_MAX = 400
CRON_RE = re.compile(r"[0-9*/,\- ]{1,100}")
ROLE_TOKEN_RE = re.compile(r"[A-Z_]{1,32}")
PERM_KEY_RE = re.compile(r"[a-z-]{1,32}")
PERM_VALUES = frozenset({"read", "write", "none", "read-all", "write-all"})
MAX_INT = 10**9
MAX_LIST = 8
MAX_PERMS = 12
MAX_ROLES = 10
MAX_REFS = 8


def _full(pattern, value) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def check_repo(value):
    return value if _full(REPO_NAME_RE, value) else INVALID


def check_file(value):
    if not _full(FILE_RE, value) or value.startswith("."):
        return INVALID
    return value


def check_job(value):
    return value if _full(JOB_RE, value) else INVALID


def check_key(value):
    return value if _full(KEY_RE, value) else INVALID


def check_ref(value):
    """A 40-char lowercase hex SHA as-is; otherwise a short version token (tag, short SHA) as-is."""
    if _full(FULL_SHA_RE, value) or _full(REF_RE, value):
        return value
    return INVALID


def check_sha256(value):
    return value if _full(SHA256_RE, value) else INVALID


def check_int(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_INT:
        return INVALID
    return value


def check_reason(value):
    return value if isinstance(value, str) and value in REASONS else INVALID


def check_parse_code(value):
    return value if value in PARSE_CODES else INVALID


def check_field(value):
    return value if value in FIELDS else INVALID


def check_kind(value):
    return value if value in KINDS else INVALID


def check_cron(value):
    return value if _full(CRON_RE, value) else INVALID


def check_cron_list(value):
    if not isinstance(value, list) or len(value) > MAX_LIST:
        return INVALID
    checked = [check_cron(item) for item in value]
    return INVALID if INVALID in checked else checked


def check_runner(value):
    """One label as-is, or a JSON array of up to 8 labels (the normalised string form of a label list)."""
    if _full(RUNNER_RE, value):
        return value
    if not isinstance(value, str) or len(value) > RUNNER_JSON_MAX:
        return INVALID
    try:
        items = json.loads(value)
    except (ValueError, RecursionError):
        return INVALID
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_LIST:
        return INVALID
    if not all(_full(RUNNER_ELEM_RE, item) for item in items):
        return INVALID
    return value


def check_permissions(value):
    """Returns (cleaned dict, bad). A bad key/value pair is replaced by "<invalid>" as a whole."""
    if not isinstance(value, dict) or len(value) > MAX_PERMS:
        return {INVALID: INVALID}, True
    cleaned, bad = {}, False
    for key in sorted(value):
        val = value[key]
        if not _full(PERM_KEY_RE, key):
            cleaned[INVALID] = INVALID
            bad = True
        elif val not in PERM_VALUES:
            cleaned[key] = INVALID
            bad = True
        else:
            cleaned[key] = val
    return cleaned, bad


def check_roles(value):
    if not isinstance(value, list) or len(value) > MAX_ROLES:
        return INVALID
    if not all(_full(ROLE_TOKEN_RE, item) for item in value):
        return INVALID
    return value


def check_kinds(value):
    if not isinstance(value, list) or len(value) > len(KINDS):
        return INVALID
    checked = [check_kind(item) for item in value]
    return INVALID if INVALID in checked else checked


def check_refs(value):
    if not isinstance(value, dict) or len(value) > MAX_REFS:
        return INVALID
    cleaned = {}
    for key in sorted(value):
        cleaned[key if _full(REFS_KEY_RE, key) else INVALID] = check_ref(value[key])
    return cleaned


# detail key -> (validator, field it is attributed to when invalid). §3.2 "detail 的允許鍵".
DETAIL_VALIDATORS = {
    "reason": (check_reason, "uses"),
    "parse_code": (check_parse_code, "uses"),
    "line": (check_int, "uses"),
    "field": (check_field, "uses"),
    "entry": (check_file, "uses"),
    "key": (check_key, "with"),
    "size": (check_int, "jobs"),
    "if_sha256": (check_sha256, "if"),
    "template_if_sha256": (check_sha256, "if"),
    "sha256": (check_sha256, "if"),
    "roles": (check_roles, "if"),
    "extra": (check_roles, "if"),
    "missing": (check_roles, "if"),  # job_shape uses check_kinds; see _validator()
    "unexpected": (check_kinds, "jobs"),
    "uses_ref": (check_ref, "uses"),
    "qmetrics_ref": (check_ref, "with"),
    "ref": (check_ref, "uses"),
    "refs": (check_refs, "uses"),
    "runs_on": (check_runner, "runs_on"),
    "template_runs_on": (check_runner, "runs_on"),
    "cron": (check_cron, "schedule"),
    "behind_by": (check_int, "jobs"),
    "max_behind": (check_int, "jobs"),
    "keys": (lambda v: v, "permissions"),
    "values": (lambda v: v, "permissions"),
}

# §3.2 "detail 的允許鍵（每代碼）". Keys not listed here are dropped by the engine.
ALLOWED_DETAIL = {
    "read_failed": ("reason",),
    "file_skipped": ("reason", "size"),
    "no_caller": (),
    "legacy_entry": (),
    "gate_missing": (),
    "gate_nonstandard": ("reason", "if_sha256", "roles", "extra", "missing"),
    "unparseable": ("parse_code", "line", "field"),
    "unknown_entry": ("entry",),
    "unknown_with_key": ("key",),
    "job_shape": ("missing", "unexpected"),
    "pin_invalid": ("reason", "uses_ref", "qmetrics_ref"),
    "pin_split": ("refs",),
    "pin_not_allowed": ("ref",),
    "pin_stale": ("reason", "ref", "behind_by", "max_behind"),
    "if_differs": ("if_sha256", "template_if_sha256"),
    "issue_trigger_missing": ("reason",),
    "cron_differs": ("cron",),
    "cron_if_mismatch": ("cron",),
    "runs_on_differs": ("runs_on", "template_runs_on"),
    "permissions_drift": ("reason", "keys", "values"),
}


def _validator(code: str, key: str):
    """job_shape's missing/unexpected are kind lists; gate_nonstandard's missing/extra are role lists."""
    if code == "job_shape":
        return check_kinds if key in ("missing", "unexpected") else DETAIL_VALIDATORS[key][0]
    return DETAIL_VALIDATORS[key][0]


def check_detail(code: str, detail: dict):
    """Returns (cleaned detail, invalid_fields). Keys outside ALLOWED_DETAIL[code] are dropped (C-28)."""
    cleaned, invalid = {}, []
    for key in ALLOWED_DETAIL[code]:
        if key not in detail:
            continue
        value = detail[key]
        if key in ("keys", "values"):
            cleaned[key] = value
            continue
        checked = _validator(code, key)(value)
        if checked == INVALID:
            invalid.append(DETAIL_VALIDATORS[key][1])
        cleaned[key] = checked
    return cleaned, invalid


# ---- context and findings ---------------------------------------------------------------------------


@dataclass
class RepoCtx:
    """Read-only facts about one repo. Built by the engine from the snapshot; rules only read it."""

    repo: str
    status: str                      # ok | read_failed | excluded (see drift.check_repo)
    read_error: str | None
    policy: dict                     # resolve()d policy for this repo
    files: list = field(default_factory=list)          # {name, role, status, sha256, size, parse_error}
    jobs: list = field(default_factory=list)           # extract_jobs() dicts with kind code|task|legacy
    unknown_entries: list = field(default_factory=list)  # {file, entry}
    field_errors: list = field(default_factory=list)   # {file, job|None, field}
    behind: dict = field(default_factory=dict)         # sha -> {status, behind_by}


def make_finding(code, severity, file=None, job=None, **detail):
    """A finding. Detail keys whose value is None are not applicable and are left out."""
    kept = {key: value for key, value in detail.items() if value is not None}
    return {"code": code, "severity": severity, "file": file, "job": job, "detail": kept}


# ---- rules (PR-2a) ----------------------------------------------------------------------------------


def rule_read_failed(ctx):
    out = []
    if ctx.read_error is not None:
        out.append(make_finding("read_failed", ERROR, reason=ctx.read_error))
    for item in ctx.files:
        if item["status"] == "read_failed":
            out.append(make_finding("read_failed", ERROR, file=item["name"], reason="fetch_failed"))
    return out


def rule_file_skipped(ctx):
    return [
        make_finding("file_skipped", INFO, file=item["name"], reason="too_large", size=item.get("size"))
        for item in ctx.files if item["role"] == "unknown"
    ]


def rule_no_caller(ctx):
    if not ctx.policy["expected_jobs"]:
        return []
    if any(item["role"] in ("caller", "legacy", "unparseable") for item in ctx.files):
        return []
    return [make_finding("no_caller", ERROR)]


def rule_unparseable(ctx):
    out = []
    for item in ctx.files:
        err = item.get("parse_error")
        if err is not None:
            out.append(make_finding(
                "unparseable", ERROR, file=item["name"], parse_code=err.code, line=err.line,
                field=None,
            ))
    for err in ctx.field_errors:
        out.append(make_finding("unparseable", ERROR, file=err["file"], job=err["job"], parse_code="field_malformed", field=err["field"]))
    return out


def rule_unknown_entry(ctx):
    return [make_finding("unknown_entry", WARN, file=item["file"], entry=item["entry"]) for item in ctx.unknown_entries]


def rule_legacy_entry(ctx):
    severity = INFO if ctx.policy["legacy"] == "allow" else ERROR
    return [make_finding("legacy_entry", severity, file=job["file"], job=job["job"]) for job in ctx.jobs if job["kind"] == "legacy"]


def rule_job_shape(ctx):
    expected = ctx.policy["expected_jobs"]
    if not expected:
        return []
    present = {job["kind"] for job in ctx.jobs if job["kind"] in ("code", "task")}
    missing = [kind for kind in ("code", "task") if kind in expected and kind not in present]
    unexpected = [kind for kind in ("code", "task") if kind in present and kind not in expected]
    out = []
    if missing:
        out.append(make_finding("job_shape", ERROR, missing=missing))
    if unexpected:
        out.append(make_finding("job_shape", WARN, unexpected=unexpected))
    return out


def _qmetrics_checked(job) -> bool:
    return "with" not in job["malformed"]


def rule_pin_invalid(ctx):
    out = []
    for job in ctx.jobs:
        where = {"file": job["file"], "job": job["job"]}
        if not _full(FULL_SHA_RE, job["uses_ref"]):
            out.append(make_finding("pin_invalid", ERROR, reason="uses_not_sha", uses_ref=job["uses_ref"], **where))
        if not _qmetrics_checked(job):
            continue
        out.extend(_qmetrics_findings(job, where))
    return out


def _qmetrics_findings(job, where):
    qref = job["qmetrics_ref"]
    if qref is None:
        return [make_finding("pin_invalid", ERROR, reason="qmetrics_missing", uses_ref=job["uses_ref"], **where)]
    if not _full(FULL_SHA_RE, qref):
        return [make_finding("pin_invalid", WARN, reason="qmetrics_not_sha", qmetrics_ref=qref, **where)]
    if _full(FULL_SHA_RE, job["uses_ref"]) and job["uses_ref"] != qref:
        return [make_finding("pin_invalid", ERROR, reason="ref_mismatch", uses_ref=job["uses_ref"], qmetrics_ref=qref, **where)]
    return []


def _pinned_refs(job):
    """The distinct pins a job uses: uses-ref, then qmetrics-ref when the with block is well-formed."""
    refs = [job["uses_ref"]]
    if _qmetrics_checked(job) and job["qmetrics_ref"] is not None:
        refs.append(job["qmetrics_ref"])
    return list(dict.fromkeys(refs))


def rule_pin_split(ctx):
    out = []
    for group in ctx.policy["pin_groups"]:
        members = [job for job in ctx.jobs if job["kind"] in group]
        if len({job["uses_ref"] for job in members}) < 2:
            continue
        counts = {}
        for job in members:
            counts[job["job"]] = counts.get(job["job"], 0) + 1
        refs = {
            (job["job"] if counts[job["job"]] == 1 else f"{job['file']}/{job['job']}"): job["uses_ref"]
            for job in members
        }
        out.append(make_finding("pin_split", WARN, refs=refs))
    return out


def rule_pin_not_allowed(ctx):
    allowed = ctx.policy["allowed_pins"]
    if not allowed:
        return []
    out = []
    for job in ctx.jobs:
        for ref in _pinned_refs(job):
            if ref not in allowed:
                out.append(make_finding("pin_not_allowed", ERROR, file=job["file"], job=job["job"], ref=ref))
    return out


def _stale_finding(ref, entry, max_behind, where):
    if entry is None or entry.get("status") == "unavailable":
        return make_finding("pin_stale", INFO, reason="unknown", ref=ref, max_behind=max_behind, **where)
    status = entry.get("status")
    if status in ("not_ancestor", "unknown_pin"):
        return make_finding("pin_stale", ERROR, reason="not_ancestor", ref=ref, max_behind=max_behind, **where)
    if status == "ahead_of_latest":
        return make_finding("pin_stale", WARN, reason="ahead_of_latest", ref=ref, behind_by=0, max_behind=max_behind, **where)
    behind_by = entry.get("behind_by")
    if status != "ok" or not isinstance(behind_by, int):
        return make_finding("pin_stale", INFO, reason="unknown", ref=ref, max_behind=max_behind, **where)
    if behind_by > max_behind:
        return make_finding("pin_stale", WARN, reason="behind", ref=ref, behind_by=behind_by, max_behind=max_behind, **where)
    return None


def rule_pin_stale(ctx):
    max_behind = ctx.policy["max_behind"]
    out = []
    for job in ctx.jobs:
        where = {"file": job["file"], "job": job["job"]}
        for ref in _pinned_refs(job):
            if not _full(FULL_SHA_RE, ref):
                continue
            finding = _stale_finding(ref, ctx.behind.get(ref), max_behind, where)
            if finding is not None:
                out.append(finding)
    return out


# Rule table: one row per implemented code. Gate, cron, runs-on, permissions and with-key rows arrive in PR-2b.
DEFAULT_RULES = (
    ("read_failed", rule_read_failed),
    ("file_skipped", rule_file_skipped),
    ("no_caller", rule_no_caller),
    ("unparseable", rule_unparseable),
    ("unknown_entry", rule_unknown_entry),
    ("legacy_entry", rule_legacy_entry),
    ("job_shape", rule_job_shape),
    ("pin_invalid", rule_pin_invalid),
    ("pin_split", rule_pin_split),
    ("pin_not_allowed", rule_pin_not_allowed),
    ("pin_stale", rule_pin_stale),
)
