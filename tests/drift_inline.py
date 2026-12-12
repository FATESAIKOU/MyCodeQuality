"""Inline snapshots for the PR-2b rule tests: caller files are written from strings at test time (synthetic only).

The shared fixture folders stay as they are, so these cases do not change the full-sample counts. The template
is the fixture template from drift_helpers, so every expected value below is relative to it.
"""

from pathlib import Path

from drift_helpers import LATEST, MCQ, TEMPLATE, build_snapshot, sha256
from mcqreport.drift_policy import validate_policy

def policy(**overrides):
    """A validated policy for MCQ; overrides go into `defaults` (repo-level overrides use `repos`)."""
    raw = {"kind": "mcq-caller-policy", "schema_version": 1, "mcq_repo": MCQ, "defaults": {}, "repos": {}}
    raw.update(overrides)
    return validate_policy(raw)


def snapshot(dst, repos, *, template_dir=TEMPLATE, latest=LATEST, behind=None, extra_rows=(), mcq=MCQ):
    """Write a snapshot whose repos are given inline: {"owner/name": {"file.yml": text_or_bytes}}."""
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    rows = []
    for repo, files in repos.items():
        slug = repo.replace("/", "__")
        entries = []
        for name, body in files.items():
            data = body.encode("utf-8") if isinstance(body, str) else body
            folder = dst / "files" / slug
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)
            entries.append({"name": name, "path": f"files/{slug}/{name}", "size": len(data),
                            "sha256": sha256(data), "status": "ok"})
        rows.append({"repo": repo, "status": "ok", "error": None, "files": entries})
    rows.extend(extra_rows)
    return build_snapshot(dst, only=[], special=False, extra=rows, template_dir=template_dir, latest=latest,
                          behind=behind, mcq=mcq)


def quote(value: str) -> str:
    """A YAML double-quoted scalar for test text (backslashes and quotes escaped)."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
