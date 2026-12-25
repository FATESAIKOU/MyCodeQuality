"""Synthetic git-backed fake rules repository builder for unit tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from typing import Any


DEFAULT_MERGE_CHECK_PY = '''\
"""Synthetic merge_check module for unit tests."""

import json


def load_rules_data(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def fetch_pr_data(repo, pr, gh_runner=None):
    return {}


def fetch_pr_files(repo, pr, gh_runner=None):
    return []


def is_rule_active(rule, current_date):
    eff = rule.get("effective_date")
    if not eff:
        return bool(rule.get("enabled", False))
    return bool(rule.get("enabled", False)) and current_date >= eff


def evaluate_pr(
    repo,
    pr,
    pr_data,
    runs_data,
    models_data,
    rules_data=None,
    strict_comment_author=False,
    current_date=None,
    owner_approval=None,
    pr_files=None,
):
    return {
        "checks": {
            "author": {"status": "pass", "detail": "ok"},
            "ci": {"status": "pass", "detail": "ok"},
            "review_comment": {"status": "pass", "detail": "ok"},
            "extra_check": {"status": "fail", "detail": "ignored"},
        }
    }
'''

DEFAULT_RULES_DATA: dict[str, Any] = {
    "schema_version": "1.0.0",
    "rules_version": "2030-01-01.1",
    "rules": [
        {
            "id": "author_required",
            "core": True,
            "enabled": True,
            "target_check_key": "author",
        },
        {
            "id": "review_required",
            "core": True,
            "enabled": True,
            "target_check_key": "review_comment",
        },
        {
            "id": "ci_green",
            "core": False,
            "enabled": True,
            "effective_date": "2030-01-05",
            "target_check_key": "ci",
        },
    ],
}

DEFAULT_MODELS_DATA: dict[str, Any] = {
    "models": [{"id": "model-a", "score": 100}],
    "bands": {"REV": [80, 100]},
    "chains": {"REV": [["model-a", "high"]]},
}


def git_commit(repo: Path, args: list[str], date_iso: str = "2030-01-01T00:00:00Z") -> None:
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = "Test Bot"
    env["GIT_AUTHOR_EMAIL"] = "test@example.invalid"
    env["GIT_AUTHOR_DATE"] = date_iso
    env["GIT_COMMITTER_NAME"] = "Test Bot"
    env["GIT_COMMITTER_EMAIL"] = "test@example.invalid"
    env["GIT_COMMITTER_DATE"] = date_iso
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}")


def init_fake_rules_repo(
    path: Path,
    *,
    merge_check_code: str = DEFAULT_MERGE_CHECK_PY,
    rules_data: dict[str, Any] | None = None,
    models_data: dict[str, Any] | None = None,
    commit_date: str = "2030-01-01T00:00:00Z",
) -> Path:
    """Create a clean, non-shallow synthetic rules git repo at `path`."""
    path.mkdir(parents=True, exist_ok=True)
    pmo = path / "pmo"
    pmo.mkdir(exist_ok=True)
    (pmo / "merge_check.py").write_text(merge_check_code, encoding="utf-8")
    (pmo / "merge_rules.json").write_text(
        json.dumps(rules_data if rules_data is not None else DEFAULT_RULES_DATA, indent=2) + "\n",
        encoding="utf-8",
    )
    (pmo / "models.json").write_text(
        json.dumps(models_data if models_data is not None else DEFAULT_MODELS_DATA, indent=2) + "\n",
        encoding="utf-8",
    )
    git_commit(path, ["init", "-b", "main"], date_iso=commit_date)
    git_commit(path, ["add", "."], date_iso=commit_date)
    git_commit(path, ["commit", "-m", "init synthetic rules repo"], date_iso=commit_date)
    return path


def commit_models_update(
    repo: Path,
    models_text: str,
    *,
    commit_date: str,
    message: str = "update models",
) -> None:
    (repo / "pmo" / "models.json").write_text(models_text, encoding="utf-8")
    git_commit(repo, ["add", "pmo/models.json"], date_iso=commit_date)
    git_commit(repo, ["commit", "-m", message], date_iso=commit_date)
