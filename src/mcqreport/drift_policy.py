"""Policy file `mcq-caller-policy` v1 for `mcq-report drift` (design #139 section 4.2).

Stdlib only. Every problem is a bad_policy tool error (exit 2) with a fixed message; the value is never echoed.
Unknown keys are rejected so a typo cannot be silently ignored. Duplicate JSON keys are rejected for the same reason.
"""

import hashlib
import json

from mcqreport.common import ToolError
from mcqreport.drift_rules import (
    KNOWN_CODES, MAX_INT, ROLES, check_cron, check_file, check_job, check_repo, check_runner, check_sha256,
    INVALID,
)

KIND = "mcq-caller-policy"
SCHEMA_VERSION = 1
MAX_POLICY_BYTES = 1024 * 1024
MAX_REASON = 500
FULL_SHA_LOWER = frozenset("0123456789abcdef")
GATE_MODES = ("required", "not_required")
LEGACY_MODES = ("forbid", "allow")
TOP_KEYS = frozenset({"kind", "schema_version", "mcq_repo", "defaults", "repos"})
OVERRIDE_KEYS = frozenset({
    "expected_jobs", "pin_groups", "allowed_pins", "max_behind", "legacy", "gate", "gate_roles_allowed",
    "runs_on", "cron_allow", "if_digests", "waivers",
})
DEFAULTS = {
    "expected_jobs": ["code", "task"],
    "pin_groups": [["code", "task"]],
    "allowed_pins": [],
    "max_behind": 50,
    "legacy": "forbid",
    "gate": {"mode": "required"},
    "gate_roles_allowed": None,
    "runs_on": [],
    "cron_allow": [],
    "if_digests": [],
    "waivers": [],
}


def _bad(message: str):
    return ToolError("bad_policy", message)


def _reject_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise _bad("duplicate key in policy JSON")
        out[key] = value
    return out


def _loads(data: bytes):
    if len(data) > MAX_POLICY_BYTES:
        raise _bad("policy file is too large")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_reject_duplicates)
    except ToolError:
        raise
    except (ValueError, OverflowError, RecursionError):
        raise ToolError("bad_json", "policy is not valid JSON") from None


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _strings(value, what: str, allowed=None, check=None):
    """A list of unique strings, each in `allowed` or passing `check`. Returns them in input order."""
    if not isinstance(value, list):
        raise _bad(f"{what} must be a list")
    if len(set(map(repr, value))) != len(value):
        raise _bad(f"{what} must not repeat entries")
    for item in value:
        if not isinstance(item, str):
            raise _bad(f"{what} entries must be strings")
        if allowed is not None and item not in allowed:
            raise _bad(f"{what} has an entry that is not allowed")
        if check is not None and check(item) == INVALID:
            raise _bad(f"{what} has an entry that is not valid")
    return list(value)


def _kinds(value, what: str):
    kinds = _strings(value, what, allowed=("code", "task"))
    return [kind for kind in ("code", "task") if kind in kinds]


def _expected_jobs(value, what: str):
    if not isinstance(value, list):
        raise _bad(f"{what} must be a list")
    return _kinds(value, what)


def _pin_groups(value, what: str):
    if not isinstance(value, list):
        raise _bad(f"{what} must be a list")
    groups = []
    for group in value:
        kinds = _kinds(group, what)
        if not kinds:
            raise _bad(f"{what} groups must not be empty")
        groups.append(kinds)
    return groups


def _allowed_pins(value, what: str):
    pins = _strings(value, what, check=_full_sha_or_invalid)
    return pins


def _full_sha_or_invalid(item: str) -> str:
    if len(item) == 40 and set(item) <= FULL_SHA_LOWER:
        return item
    return INVALID


def _max_behind(value, what: str):
    if not _is_int(value) or not 0 <= value <= MAX_INT:
        raise _bad(f"{what} must be a non-negative integer")
    return value


def _legacy(value, what: str):
    if value not in LEGACY_MODES:
        raise _bad(f"{what} must be forbid or allow")
    return value


def _gate(value, what: str):
    if not isinstance(value, dict) or not set(value) <= {"mode"}:
        raise _bad(f"{what} must be an object with only mode")
    mode = value.get("mode", "required")
    if mode not in GATE_MODES:
        raise _bad(f"{what}.mode must be required or not_required")
    return {"mode": mode}


def _gate_roles(value, what: str):
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        raise _bad(f"{what} must be null or a non-empty list of roles")
    roles = _strings(value, what, allowed=ROLES)
    return [role for role in ROLES if role in roles]


def _runs_on(value, what: str):
    return _strings(value, what, check=lambda item: check_runner(item))


def _cron_allow(value, what: str):
    return _strings(value, what, check=check_cron)


def _if_digests(value, what: str):
    if not isinstance(value, list):
        raise _bad(f"{what} must be a list")
    seen = set()
    out = []
    for item in value:
        if not isinstance(item, dict) or set(item) != {"sha256", "reason"}:
            raise _bad(f"{what} entries need exactly sha256 and reason")
        if check_sha256(item["sha256"]) == INVALID:
            raise _bad(f"{what} sha256 must be 64 lowercase hex characters")
        if item["sha256"] in seen:
            raise _bad(f"{what} repeats a sha256")
        seen.add(item["sha256"])
        out.append({"sha256": item["sha256"], "reason": _reason(item["reason"], what)})
    return out


def _reason(value, what: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_REASON:
        raise _bad(f"{what} reason must be a non-empty string")
    return value


def _waivers(value, what: str):
    if not isinstance(value, list):
        raise _bad(f"{what} must be a list")
    out = []
    for item in value:
        if not isinstance(item, dict) or not set(item) <= {"code", "job", "file", "reason"}:
            raise _bad(f"{what} entries have unknown keys")
        if item.get("code") not in KNOWN_CODES:
            raise _bad(f"{what} entry needs a known code")
        entry = {"code": item["code"], "reason": _reason(item.get("reason"), what)}
        if "job" in item and check_job(item["job"]) != INVALID:
            entry["job"] = item["job"]
        elif "job" in item:
            raise _bad(f"{what} job is not valid")
        if "file" in item and check_file(item["file"]) != INVALID:
            entry["file"] = item["file"]
        elif "file" in item:
            raise _bad(f"{what} file is not valid")
        out.append(entry)
    return out


VALIDATORS = {
    "expected_jobs": _expected_jobs,
    "pin_groups": _pin_groups,
    "allowed_pins": _allowed_pins,
    "max_behind": _max_behind,
    "legacy": _legacy,
    "gate": _gate,
    "gate_roles_allowed": _gate_roles,
    "runs_on": _runs_on,
    "cron_allow": _cron_allow,
    "if_digests": _if_digests,
    "waivers": _waivers,
}


def _check_override(block, where: str, *, allow_digests: bool) -> dict:
    """Validate one defaults or repos.<name> block. Returns only the keys it gives."""
    if not isinstance(block, dict):
        raise _bad(f"{where} must be an object")
    unknown = set(block) - OVERRIDE_KEYS
    if unknown:
        raise _bad(f"{where} has an unknown key")
    if not allow_digests and block.get("if_digests"):
        raise _bad("defaults.if_digests must be empty; if_digests is per repo")
    out = {}
    for key, value in block.items():
        out[key] = VALIDATORS[key](value, f"{where}.{key}")
    return out


def _check_repos(value) -> dict:
    if not isinstance(value, dict):
        raise _bad("repos must be an object")
    out, seen = {}, set()
    for name in sorted(value):
        if check_repo(name) == INVALID:
            raise _bad("repos has a key that is not OWNER/REPO")
        if name.lower() in seen:
            raise _bad("repos has keys that differ only by case")
        seen.add(name.lower())
        out[name] = _check_override(value[name], f"repos.{name}", allow_digests=True)
    return out


def validate_policy(raw) -> dict:
    """Check a parsed policy object. Returns {"mcq_repo", "defaults", "repos"}; defaults are full, overrides partial."""
    if not isinstance(raw, dict):
        raise _bad("policy must be a JSON object")
    if set(raw) - TOP_KEYS:
        raise _bad("policy has an unknown top-level key")
    if raw.get("kind") != KIND or not _is_int(raw.get("schema_version")) or raw.get("schema_version") != SCHEMA_VERSION:
        raise _bad(f"policy must have kind {KIND} and schema_version {SCHEMA_VERSION}")
    mcq_repo = raw.get("mcq_repo")
    if not isinstance(mcq_repo, str) or check_repo(mcq_repo) == INVALID:
        raise _bad("mcq_repo must be OWNER/REPO")
    defaults_block = _check_override(raw.get("defaults", {}), "defaults", allow_digests=False)
    defaults = {key: _copy(DEFAULTS[key]) for key in DEFAULTS}
    defaults.update(defaults_block)
    return {"mcq_repo": mcq_repo, "defaults": defaults, "repos": _check_repos(raw.get("repos", {}))}


def _copy(value):
    return json.loads(json.dumps(value))


def policy_from_bytes(data: bytes):
    """Returns (validated policy, sha256 of the bytes)."""
    raw = _loads(data)
    return validate_policy(raw), hashlib.sha256(data).hexdigest()


def read_policy(path: str):
    """Read and validate a policy file. Returns (policy, sha256 hex). I/O problems are tool errors."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_POLICY_BYTES + 1)
    except OSError as e:
        raise ToolError("unreadable", f"policy: {e.strerror}") from None
    return policy_from_bytes(data)


def load_policy(path: str) -> dict:
    return read_policy(path)[0]


def repo_names(policy: dict) -> list:
    """Repo keys that the policy overrides, in sorted order."""
    return sorted(policy["repos"])


def resolve(policy: dict, repo: str) -> dict:
    """Defaults with repos[repo] overrides applied. Each override key replaces the default as a whole."""
    resolved = _copy(policy["defaults"])
    for name, block in policy["repos"].items():
        if name.lower() == repo.lower():
            for key, value in block.items():
                resolved[key] = _copy(value)
    return resolved
