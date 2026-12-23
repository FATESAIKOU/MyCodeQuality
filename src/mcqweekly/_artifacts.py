"""Shared GitHub artifact listing, zip extraction, and manifest helpers (#120)."""

import io
import json
import os
import re
import shutil
import zipfile
import zlib
from pathlib import Path

from mcqreport.common import ToolError, parse_utc
from taskquality.fetch import invoke_runner
from mcqweekly.errors import TOOL_ERRORS
from mcqweekly.fsio import fsync_dir
from mcqweekly.pacing import QuotaStop, RateLimitStop

SAFE_FILE_RE = re.compile(r"[A-Za-z0-9._-]+")
MAX_ZIP_BYTES = 32 * 2**20
MAX_MEMBER_BYTES = 16 * 2**20
MAX_TOTAL_BYTES = 32 * 2**20
LIST_ARGV = ["gh", "api", "--paginate", "repos/{repo}/actions/artifacts?per_page=100"]
# #130: the closed vocabularies behind run.json's list_errors. `summary` is built from these only, so no stderr text is
# ever copied into a published file (whitelist, not masking).
RUNNER_ERROR_CODES = frozenset({"gh_unavailable", "gh_failed"})
BAD_OUTPUT_CODES = frozenset({"bad_json", "bad_shape", "bad_time"})
HTTP_STATUS_RE = re.compile(r"http(?:/\d(?:\.\d)?)?\s*(\d{3})")
NETWORK_MARKERS = (
    "could not resolve host",
    "dial tcp",
    "i/o timeout",
    "connection refused",
    "connection reset",
    "tls handshake",
    "proxyconnect",
    "temporary failure in name resolution",
)
AUTH_MARKERS = ("authentication failed", "bad credentials", "requires authentication", "invalid token")


class ArtifactFail(Exception):
    """One ticket's artifact failed: becomes failed(stage, code) and the run goes on."""

    def __init__(self, stage: str, code: str):
        super().__init__(code)
        self.stage = stage
        self.code = code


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
        except (ValueError, RecursionError):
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


def gh_failure_summary(stderr: str) -> str:
    """One word from a closed vocabulary for a failed gh call; any input returns a word and never raises (#130 C-5).

    Only stderr is read (stdout is never looked at), and nothing but the vocabulary leaves this function."""
    text = stderr.lower() if isinstance(stderr, str) else ""
    match = HTTP_STATUS_RE.search(text)
    if match is not None:
        status = int(match.group(1))
        if 100 <= status <= 599:
            return f"HTTP {status}"
    if any(marker in text for marker in NETWORK_MARKERS):
        return "network"
    if any(marker in text for marker in AUTH_MARKERS):
        return "auth"
    return "other"


def _runner_error_record(code) -> dict:
    return {"kind": "runner_error", "exit_code": None, "summary": code if code in RUNNER_ERROR_CODES else "gh_failed"}


def _bad_output_record(code) -> dict:
    return {"kind": "bad_output", "exit_code": None, "summary": code if code in BAD_OUTPUT_CODES else "bad_output"}


def list_artifacts(counting, repo: str) -> tuple[list[dict] | None, str | None, dict | None]:
    """One paginated REST listing per repo. Stops propagate (RateLimitStop and QuotaStop); other failures are repo-level.

    Third value (#130): None on success, else {"kind", "exit_code", "summary"} for run.json's list_errors.
    items is None <=> reason == "list_failed" <=> the third value is not None; the reason string itself is unchanged."""
    argv = [part.format(repo=repo) for part in LIST_ARGV]
    try:
        stdout, stderr, code = invoke_runner(counting, argv)
    except (RateLimitStop, QuotaStop):
        raise
    except TOOL_ERRORS as e:
        return None, "list_failed", _runner_error_record(getattr(e, "code", None))
    if code != 0:
        return None, "list_failed", {"kind": "exit_nonzero", "exit_code": int(code), "summary": gh_failure_summary(stderr)}
    try:
        return parse_artifact_pages(stdout), None, None
    except TOOL_ERRORS as e:
        return None, "list_failed", _bad_output_record(getattr(e, "code", None))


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


def _install_manifest(staged: Path, manifest_path: Path) -> None:
    """Move the staged manifest over the previous one. Called only after publish succeeded (#85)."""
    try:
        os.replace(staged, manifest_path)
        fsync_dir(manifest_path.parent)
    except OSError as e:
        raise ToolError("write_failed", f"cannot publish manifest: {e.strerror}") from None


# Public aliases (#139 PR-3). The defs keep their private names so existing importers and monkeypatch targets keep working.
tighten = _tighten
install_manifest = _install_manifest
