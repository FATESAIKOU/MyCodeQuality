"""Load and validate an external rules repository without network calls or bytecode writes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import importlib.util
import inspect
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Iterable

from mcqreport.common import ToolError, parse_utc


@dataclass(frozen=True)
class RulesSource:
    repo_path: Path
    module: Any
    rules_data: dict[str, Any]
    rules_version: str
    rules_schema_version: str
    rules_repo_commit: str
    rules_repo_committed_at: str


def _run_git(repo_path: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        check=False,
    )


def _to_utc_iso(raw: str) -> str:
    text = raw.strip()
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_merge_check_module(module_path: Path) -> Any:
    if not module_path.is_file():
        raise ToolError("rules_module_missing", f"missing rules module: {module_path}")
    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location(
            f"_mcq_rules_merge_check_{abs(hash(str(module_path)))}",
            str(module_path),
        )
        if spec is None or spec.loader is None:
            raise ToolError("rules_module_load_failed", f"cannot create module spec for {module_path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError("rules_module_load_failed", f"failed to import {module_path.name}: {exc}") from None
    finally:
        sys.dont_write_bytecode = prev_dont_write


def _check_bind(module: Any, name: str, *args: Any, **kwargs: Any) -> None:
    fn = getattr(module, name, None)
    if not callable(fn):
        raise ToolError("rules_interface_mismatch", f"missing callable {name} in merge_check module")
    try:
        inspect.signature(fn).bind(*args, **kwargs)
    except TypeError as exc:
        raise ToolError("rules_interface_mismatch", f"{name} signature mismatch: {exc}") from None


def _check_interface(module: Any) -> None:
    _check_bind(module, "load_rules_data", "pmo/merge_rules.json")
    _check_bind(module, "fetch_pr_data", "acme/widgets", 1, gh_runner=None)
    _check_bind(module, "fetch_pr_files", "acme/widgets", 1, gh_runner=None)
    _check_bind(module, "is_rule_active", {}, "2030-01-01")
    _check_bind(
        module,
        "evaluate_pr",
        "acme/widgets",
        1,
        {},
        [],
        {},
        rules_data={},
        current_date="2030-01-01",
        owner_approval=None,
        pr_files=[],
    )


def _split_target_keys(value: Any) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        raise ToolError("rules_invalid_schema", "rule missing non-empty target_check_key")
    keys = [part.strip() for part in value.split(",") if part.strip()]
    if not keys:
        raise ToolError("rules_invalid_schema", "rule target_check_key has no keys after splitting")
    return keys


def _validate_rules_table(rules_data: Any) -> None:
    if not isinstance(rules_data, dict):
        raise ToolError("rules_invalid_schema", "rules data must be a mapping")
    schema_version = rules_data.get("schema_version")
    if not isinstance(schema_version, str) or schema_version.split(".")[0] != "1":
        raise ToolError("rules_invalid_schema", f"unsupported rules schema_version: {schema_version!r}")
    rules_version = rules_data.get("rules_version")
    if not isinstance(rules_version, str) or not rules_version.strip():
        raise ToolError("rules_invalid_schema", "rules table missing non-empty rules_version")
    rules = rules_data.get("rules")
    if not isinstance(rules, list):
        raise ToolError("rules_invalid_schema", "rules table missing rules list")
    for idx, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ToolError("rules_invalid_schema", f"rule[{idx}] must be a mapping")
        _split_target_keys(rule.get("target_check_key"))
        core = rule.get("core")
        if not isinstance(core, bool):
            raise ToolError("rules_invalid_schema", f"rule[{idx}] core must be boolean")
        if core and rule.get("enabled") is not True:
            rule_id = rule.get("id", f"rule[{idx}]")
            raise ToolError("rules_core_disabled", f"core rule must be enabled: {rule_id}")


def all_rule_check_keys(rules_data: dict[str, Any]) -> set[str]:
    """Return the union of target_check_key across all rules (active or inactive)."""
    keys: set[str] = set()
    for rule in rules_data.get("rules", []):
        keys.update(_split_target_keys(rule.get("target_check_key")))
    return keys


def derive_counted_keys(
    rules_data: dict[str, Any],
    is_rule_active_fn: Callable[[dict[str, Any], str], bool],
    date_str: str,
) -> tuple[list[str], list[str]]:
    """Derive sorted counted check keys and inactive rule ids for a given YYYY-MM-DD date."""
    counted: set[str] = set()
    inactive: list[str] = []
    for rule in rules_data.get("rules", []):
        keys = _split_target_keys(rule.get("target_check_key"))
        if rule["core"] is True or bool(is_rule_active_fn(rule, date_str)):
            counted.update(keys)
        else:
            rule_id = rule.get("id")
            if isinstance(rule_id, str):
                inactive.append(rule_id)
    if not counted:
        raise ToolError("rules_counted_empty", f"derived counted check key set is empty for {date_str}")
    return sorted(counted), sorted(inactive)


def load_rules_source(rules_repo: Path) -> RulesSource:
    """Validate rules_repo cleanliness/depth, load merge_check.py and rules table."""
    repo_path = Path(rules_repo)
    try:
        shallow = _run_git(repo_path, ["rev-parse", "--is-shallow-repository"])
        if shallow.returncode != 0:
            raise ToolError("rules_repo_invalid", f"not a git repository: {repo_path}")
        if shallow.stdout.strip() == "true":
            raise ToolError("rules_repo_shallow", "rules repository must not be a shallow clone")

        status = _run_git(repo_path, ["status", "--porcelain", "--", "pmo/"])
        if status.returncode != 0:
            raise ToolError("rules_repo_invalid", "failed to inspect rules repository status")
        if status.stdout.strip():
            raise ToolError("rules_repo_dirty", "rules repository has uncommitted changes under pmo/")

        rev = _run_git(repo_path, ["rev-parse", "HEAD"])
        committed = _run_git(repo_path, ["show", "-s", "--format=%cI", "HEAD"])
        if rev.returncode != 0 or committed.returncode != 0:
            raise ToolError("rules_repo_invalid", "failed to read rules repository HEAD metadata")
    except UnicodeDecodeError as exc:
        raise ToolError("rules_repo_invalid", f"non-UTF-8 git output: {exc}") from None
    commit_sha = rev.stdout.strip()
    committed_at = _to_utc_iso(committed.stdout)

    module = _load_merge_check_module(repo_path / "pmo" / "merge_check.py")
    _check_interface(module)

    rules_path = repo_path / "pmo" / "merge_rules.json"
    try:
        rules_data = module.load_rules_data(str(rules_path))
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError("rules_invalid_schema", f"failed to load rules table: {exc}") from None

    _validate_rules_table(rules_data)

    return RulesSource(
        repo_path=repo_path,
        module=module,
        rules_data=rules_data,
        rules_version=str(rules_data["rules_version"]),
        rules_schema_version=str(rules_data["schema_version"]),
        rules_repo_commit=commit_sha,
        rules_repo_committed_at=committed_at,
    )


class HistoricalModelsLoader:
    """Load pmo/models.json from rules repo history as of each PR's mergedAt timestamp."""

    def __init__(self, rules_repo: Path) -> None:
        self.repo_path = Path(rules_repo)
        self._cache: dict[str, tuple[dict[str, Any] | None, str | None]] = {}

    def get_for_merged_at(self, merged_at: str) -> tuple[dict[str, Any] | None, str | None]:
        parse_utc(merged_at, "merged_at")
        try:
            rev = _run_git(
                self.repo_path,
                ["rev-list", "-1", "--first-parent", f"--before={merged_at}", "HEAD", "--", "pmo/models.json"],
            )
        except UnicodeDecodeError:
            return None, "models_history_unavailable"
        if rev.returncode != 0:
            return None, "models_history_unavailable"
        sha = rev.stdout.strip()
        if not sha:
            return None, "models_history_unavailable"
        if sha in self._cache:
            return self._cache[sha]

        try:
            show = _run_git(self.repo_path, ["show", f"{sha}:pmo/models.json"])
        except UnicodeDecodeError:
            result: tuple[dict[str, Any] | None, str | None] = (None, "models_history_invalid")
            self._cache[sha] = result
            return result
        if show.returncode != 0:
            result = (None, "models_history_invalid")
            self._cache[sha] = result
            return result
        try:
            data = json.loads(show.stdout)
        except json.JSONDecodeError:
            result = (None, "models_history_invalid")
            self._cache[sha] = result
            return result

        if not _is_valid_models_data(data):
            result = (None, "models_history_invalid")
        else:
            result = (data, None)
        self._cache[sha] = result
        return result


def _is_valid_models_data(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    if "models" not in data or "chains" not in data:
        return False
    bands = data.get("bands")
    if not isinstance(bands, dict) or "REV" not in bands:
        return False
    return True
