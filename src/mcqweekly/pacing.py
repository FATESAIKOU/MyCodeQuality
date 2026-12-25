"""Call pacing for gh (#80, d-part): Pacer wraps the injected runner as a Decorator and is the single exit for gh calls.

- Every gh call except `gh api rate_limit` waits until at least `min_interval` seconds after the previous one, measured on
  `time.monotonic` (#86): a wall-clock jump never shortens or lengthens that wait.
- `ensure_quota()` is the explicit boundary check: it reads core remaining from `gh api rate_limit` (never paced,
  never counted as a gh call) and sleeps until the reset time when remaining < `min_remaining`.
- With `stop_on_rate_limit`, a rate-limit answer (HTTP 429, 403 mentioning a rate limit, GraphQL RATE_LIMITED) raises
  RateLimitStop at once; a plain 403 is returned unchanged so the caller can fail only that repo or ticket.
- `run_bytes` is the binary runner for zip downloads: stdout is returned as bytes, never decoded.

Stdlib only. The quota reset is epoch seconds, so it is read from the injected wall clock (`time_func`); the call spacing
uses `time.monotonic`. Sleeps go through the injected sleeper, so tests use a fake clock (and patch `time.monotonic`).
"""

import json
import math
import subprocess
import time
from collections.abc import Callable
from typing import Any

from mcqreport.common import ToolError
from taskquality.fetch import check_graphql_rate_limit, check_rate_limit, normalize_runner_result
from taskquality.formats import ToolError as TQToolError
from mcqweekly.errors import TOOL_ERRORS

RATE_LIMIT_ARGV = ["gh", "api", "rate_limit"]
MAX_QUOTA_PAUSES = 3
PROBE_BYTES = 1024


class _StopError(TQToolError, ToolError):
    """Both ToolError classes in use (see errors.py). taskquality's invoke_runner only re-raises its own, so a stop must
    be an instance of that one too, or it would be turned into gh_failed on the way up."""

    def __init__(self, code: str, message: str):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


class RateLimitStop(_StopError):
    """A rate-limit answer during collect: stop at once, keep what is already done (C-8)."""

    def __init__(self, message: str = "GitHub rate limit reached"):
        super().__init__("rate_limited", message)


class QuotaStop(_StopError):
    """The quota boundary check could not be read (non-rate-limit failure or a bad shape). Collect stops; it does not guess."""

    def __init__(self, message: str = "core quota could not be read"):
        super().__init__("quota_unknown", message)


def default_bytes_runner(argv: list[str]) -> tuple[bytes, bytes, int]:
    """Binary twin of taskquality's default_runner: no text decoding, so zip bytes pass through untouched."""
    try:
        proc = subprocess.run(argv, capture_output=True)
        return proc.stdout, proc.stderr, proc.returncode
    except FileNotFoundError as e:
        raise ToolError("gh_unavailable", f"gh command not found: {e}") from e
    except OSError as e:
        raise ToolError("gh_failed", f"failed to execute gh: {e}") from e


def _may_answer_rate_limit(stdout: bytes) -> bool:
    """On success only an HTTP/ dump or a small JSON body can carry a rate-limit answer. Only the first KiB is looked at."""
    head = stdout[:PROBE_BYTES].lstrip()
    if head.startswith(b"HTTP/"):
        return True
    return head.startswith(b"{") and len(stdout) <= PROBE_BYTES


def is_rate_limited(stdout, stderr, code: int) -> bool:
    """Same rule as taskquality's execute_with_retry, plus the GraphQL check. A successful binary body is never decoded."""
    if code == 0 and isinstance(stdout, bytes) and not _may_answer_rate_limit(stdout):
        return False
    out = stdout.decode("utf-8", "replace") if isinstance(stdout, bytes) else str(stdout)
    err = stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else str(stderr)
    limited, _retry_after, _reset = check_rate_limit(out, err, code)
    return limited or check_graphql_rate_limit(out)


def _quota_number(value, label: str) -> int:
    if type(value) is not int or value < 0:
        raise QuotaStop(f"{label} is not a non-negative integer")
    return value


class Pacer:
    def __init__(
        self,
        text_runner: Callable[[list[str]], Any],
        bytes_runner: Callable[[list[str]], Any] | None,
        *,
        min_interval: float,
        min_remaining: int,
        time_func: Callable[[], float],
        sleeper: Callable[[float], None],
        stop_on_rate_limit: bool = False,
        stop_on_stderr_rate_limit: bool = False,
    ):
        self.text_runner = text_runner
        self.bytes_runner = bytes_runner
        self.min_interval = float(min_interval)
        self.min_remaining = int(min_remaining)
        self.time_func = time_func
        self.sleeper = sleeper
        self.stop_on_rate_limit = stop_on_rate_limit
        self.stop_on_stderr_rate_limit = stop_on_stderr_rate_limit
        self.last_call_at: float | None = None
        self.interval_sleeps = 0  # pacing waits; not rate_limit_waits
        self.quota_checks = 0
        self.quota_pauses = 0  # sleeps until reset; these are rate_limit_waits

    def __call__(self, argv: list[str]):
        return self.run_text(argv)

    def run_text(self, argv: list[str]):
        self._space(argv)
        res = self.text_runner(argv)
        if self.stop_on_rate_limit:
            out, err, code = normalize_runner_result(res)
            if is_rate_limited(out, err, code):
                raise RateLimitStop()
            if self.stop_on_stderr_rate_limit and code != 0:
                err_text = err.decode("utf-8", "replace") if isinstance(err, bytes) else str(err)
                if "rate limit" in err_text.lower():
                    raise RateLimitStop()
        return res

    def run_bytes(self, argv: list[str]) -> tuple[bytes, bytes, int]:
        if self.bytes_runner is None:
            raise ToolError("bad_arguments", "no binary runner injected")
        self._space(argv)
        out, err, code = self.bytes_runner(argv)
        if self.stop_on_rate_limit and is_rate_limited(out, err, code):
            raise RateLimitStop()
        return out, err, code

    def _space(self, argv: list[str]) -> None:
        if argv[:3] == RATE_LIMIT_ARGV:
            return
        now = time.monotonic()
        if self.last_call_at is not None and self.min_interval > 0:
            wait = self.min_interval - (now - self.last_call_at)
            if wait > 0:
                self.interval_sleeps += 1
                self.sleeper(wait)
                now = time.monotonic()
        self.last_call_at = now

    def _read_core(self) -> tuple[int, int]:
        self.quota_checks += 1
        try:
            res = self.text_runner(list(RATE_LIMIT_ARGV))
            out, err, code = normalize_runner_result(res)
        except TOOL_ERRORS as e:
            if isinstance(e, RateLimitStop):
                raise
            raise QuotaStop() from None
        except ValueError:
            raise QuotaStop() from None
        if is_rate_limited(out, err, code):
            raise RateLimitStop()
        if code != 0:
            raise QuotaStop()
        try:
            data = json.loads(out)
            core = data["resources"]["core"]
            remaining = _quota_number(core["remaining"], "remaining")
            reset = _quota_number(core["reset"], "reset")
        except (ValueError, KeyError, TypeError):
            raise QuotaStop() from None
        return remaining, reset

    def ensure_quota(self) -> int:
        """Return core remaining once it is at least min_remaining; otherwise sleep until reset and check again."""
        pauses = 0
        while True:
            remaining, reset = self._read_core()
            if remaining >= self.min_remaining:
                return remaining
            if pauses >= MAX_QUOTA_PAUSES:
                raise RateLimitStop("core quota stayed below --min-remaining after the allowed pauses")
            pauses += 1
            self.quota_pauses += 1
            wait = max(0.0, float(reset) - self.time_func()) + 1.0
            self.sleeper(wait if math.isfinite(wait) else 60.0)
