"""Helpers for the drift tests: build a snapshot directory from the synthetic fixtures (design #139 section 4.3).

The snapshot is assembled at test time so every sha256 and size is real. Stdlib only.
"""

import hashlib
import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "callers" / "drift"
REPOS = FIXTURES / "repos"
TEMPLATE = FIXTURES / "template"
POLICY = FIXTURES / "policy.json"

MCQ = "acme/quality-tool"
LATEST = "1" * 40
OLD = "2" * 40
OLDER = "3" * 40
FORK = "4" * 40
FUTURE = "5" * 40
UNKNOWN = "6" * 40
BEHIND = {
    LATEST: {"status": "ok", "behind_by": 0},
    OLD: {"status": "ok", "behind_by": 12},
    OLDER: {"status": "ok", "behind_by": 60},
    FORK: {"status": "not_ancestor", "behind_by": None},
    FUTURE: {"status": "ahead_of_latest", "behind_by": 0},
}
# Repos the sample snapshot adds that are not folders: a too-large file and a failed read.
SPECIAL = {
    "acme/huge": {"status": "ok", "files": [{"name": "quality-report.yml", "status": "too_large", "size": 300000}]},
    "acme/read-failed": {"status": "read_failed", "error": "rate_limited", "files": []},
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def repo_folders() -> list:
    """(owner/repo, folder) for every fixture folder, sorted by lowercase repo name."""
    out = []
    for folder in REPOS.iterdir():
        owner, _, name = folder.name.partition("__")
        out.append((f"{owner}/{name}", folder))
    return sorted(out, key=lambda item: item[0].lower())


TEMPLATE_NAMES = ("quality-report.yml", "code-quality-report.yml", "task-quality-report.yml")


def build_snapshot(dst, *, latest=LATEST, latest_name="v1.2.3", behind=None, extra=None, mcq=MCQ,
                   template_dir=TEMPLATE, only=None, special=True) -> Path:
    """Write snapshot.json, template/ and files/ under dst. Returns dst.

    only: repo names to include (default all fixture folders). special: add the huge and read-failed rows.
    """
    dst = Path(dst)
    (dst / "template").mkdir(parents=True, exist_ok=True)
    template = {}
    for name in TEMPLATE_NAMES:
        data = (Path(template_dir) / name).read_bytes()
        (dst / "template" / name).write_bytes(data)
        template[name] = {"path": f"template/{name}", "sha256": sha256(data)}
    rows = []
    for repo, folder in repo_folders():
        if only is not None and repo not in only:
            continue
        slug = repo.replace("/", "__")
        files = []
        for path in sorted(folder.iterdir()):
            data = path.read_bytes()
            (dst / "files" / slug).mkdir(parents=True, exist_ok=True)
            (dst / "files" / slug / path.name).write_bytes(data)
            files.append({"name": path.name, "path": f"files/{slug}/{path.name}", "size": len(data),
                          "sha256": sha256(data), "status": "ok"})
        rows.append({"repo": repo, "status": "ok", "error": None, "files": files})
    for repo, spec in (SPECIAL.items() if special else ()):
        rows.append({"repo": repo, "status": spec["status"], "error": spec.get("error"), "files": spec["files"]})
    rows.extend(extra or [])
    rows.sort(key=lambda row: row["repo"].lower())
    snapshot = {
        "kind": "mcq-caller-snapshot",
        "schema_version": 1,
        "mcq_repo": mcq,
        "latest": {"ref": latest, "name": latest_name},
        "behind": behind if behind is not None else BEHIND,
        "template": {
            "caller": {"path": "template/quality-report.yml", "sha256": template["quality-report.yml"]["sha256"]},
            "reusables": {
                "code": {"path": "template/code-quality-report.yml", "sha256": template["code-quality-report.yml"]["sha256"]},
                "task": {"path": "template/task-quality-report.yml", "sha256": template["task-quality-report.yml"]["sha256"]},
            },
        },
        "repos": rows,
    }
    (dst / "snapshot.json").write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return dst

