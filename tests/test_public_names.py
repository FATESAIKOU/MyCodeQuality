"""C-P15: public files must not contain private names.

The guard compares sha256 hashes of candidate words against tests/private_name_hashes.txt.
It is meant to stop accidental leaks, not to keep the list secret.
Two layers: every tracked file at HEAD, and every commit in the PR range (base..HEAD)
for its message and added lines. The range layer catches a name that was added and later
removed, which is still in history.
Failures report file and line (or commit) only, never the matched word.
"""

import hashlib
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HASH_FILE = Path(__file__).resolve().parent / "private_name_hashes.txt"

# Synthetic names used only to check the scanner itself. Their hashes are not in HASH_FILE.
SYNTHETIC_NAMES = ["acmeprivate", "xyz", "pdq"]

SEGMENT_RE = re.compile(r"[A-Za-z0-9]+")
COMPOUND_RE = re.compile(r"[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)+")
CAMEL_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[0-9]+")
HASH_RE = re.compile(r"[0-9a-f]{64}")
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")


def _sha(word):
    return hashlib.sha256(word.lower().encode("utf-8")).hexdigest()


def _candidates(text):
    """Lowercased candidate words for one piece of text."""
    found = set()
    for segment in SEGMENT_RE.findall(text):
        found.add(segment)
        pieces = CAMEL_RE.findall(segment)
        for i in range(len(pieces)):
            for j in range(i + 1, len(pieces) + 1):
                found.add("".join(pieces[i:j]))
    for compound in COMPOUND_RE.findall(text):
        found.add(re.sub(r"[-_.]", "", compound))
        parts = re.split(r"[-_.]", compound)
        for i in range(len(parts)):
            for j in range(i + 1, len(parts) + 1):
                found.add("".join(parts[i:j]))
    return {word.lower() for word in found}


def _hits(text, hashes):
    return bool(hashes & {_sha(word) for word in _candidates(text)})


def _load_hashes(path):
    hashes = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            hashes.add(line)
    return hashes


def _tracked_text_files(root=ROOT):
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    for name in out.split("\0"):
        if not name or name == "uv.lock":
            continue
        data = (root / name).read_bytes()
        if b"\0" in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        yield name, text


def _scan(files, hashes):
    """Return (file, line number) for every line that hits a hash."""
    hits = []
    for name, text in files:
        for lineno, line in enumerate(text.splitlines(), 1):
            if _hits(line, hashes):
                hits.append((name, lineno))
    return hits


def _git(root, *args):
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        check=True,
    )
    return result.stdout.decode("utf-8", errors="replace")


def _rev_ok(root, rev):
    result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "-q", f"{rev}^{{commit}}"],
        capture_output=True,
    )
    return result.returncode == 0


def _range_base(root=ROOT):
    """Base commit of the PR range, or None when the checkout cannot give one."""
    env = os.environ.get("PUBLIC_NAMES_BASE")
    if env:
        return env
    if _rev_ok(root, "origin/main"):
        merged = subprocess.run(
            ["git", "-C", str(root), "merge-base", "origin/main", "HEAD"],
            capture_output=True,
            text=True,
        )
        if merged.returncode == 0 and merged.stdout.strip():
            return merged.stdout.strip()
    if _rev_ok(root, "HEAD^1") and _rev_ok(root, "HEAD^2"):
        return _git(root, "rev-parse", "HEAD^1").strip()
    return None


def _added_lines(diff):
    """(file, line number, text) for each added line in `git diff-tree -p -U0` output."""
    name, lineno, in_hunk = None, 0, False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            name, in_hunk = None, False
        elif line.startswith("@@"):
            match = HUNK_RE.match(line)
            in_hunk = True
            lineno = int(match.group(1)) if match else 0
        elif not in_hunk:
            if line.startswith("+++ b/"):
                name = line[6:]
        elif line.startswith("+"):
            yield name, lineno, line[1:]
            lineno += 1


def _range_hits(root, base, hashes):
    """(short commit, file, line) for each hit in base..HEAD.

    Reads each commit's message and the lines it adds. Removed lines and older history are not read.
    """
    hits = []
    for sha in _git(root, "rev-list", "--reverse", f"{base}..HEAD").split():
        short = sha[:7]
        for line in _git(root, "log", "-1", "--format=%B", sha).splitlines():
            if _hits(line, hashes):
                hits.append((short, "message", None))
        diff = _git(
            root, "diff-tree", "-p", "-r", "--root", "-U0", "--no-color", "--no-ext-diff", sha
        )
        for name, lineno, text in _added_lines(diff):
            if _hits(text, hashes):
                hits.append((short, name, lineno))
    return hits


def _check_range(root, base, hashes):
    hits = _range_hits(root, base, hashes)
    assert hits == [], f"listed name found in PR range at (commit, file, line): {hits}"


def test_C_P15_hash_list_is_well_formed():
    lines = [
        raw.strip()
        for raw in HASH_FILE.read_text(encoding="utf-8").splitlines()
        if raw.strip() and not raw.strip().startswith("#")
    ]
    assert lines, "hash list is empty"
    for line in lines:
        assert HASH_RE.fullmatch(line), "entry is not a 64-char lowercase sha256"


def test_C_P15_public_files_contain_no_listed_names():
    hashes = _load_hashes(HASH_FILE)
    hits = _scan(_tracked_text_files(), hashes)
    assert hits == [], f"listed name found at (file, line): {hits}"


@pytest.mark.parametrize(
    "text",
    [
        "成本管理模組（如 AcmePrivate）",
        "由 PM 或 AcmePrivate 把",
        "修正AcmePrivate產生",
        "acme-private",
        "acme_private",
        "acme.private",
        "AcmePrivateModule",
        "AcmePrivate2",
        "XYZGatewayClient",
        "AcmePDQTool",
    ],
)
def test_C_P15_synthetic_names_are_caught(text):
    synthetic = {_sha(name) for name in SYNTHETIC_NAMES}
    assert _hits(text, synthetic), text


@pytest.mark.parametrize("text", ["acme private", "Acmeprivatex"])
def test_C_P15_controls_are_not_caught(text):
    synthetic = {_sha(name) for name in SYNTHETIC_NAMES}
    assert not _hits(text, synthetic), text


@pytest.mark.parametrize(
    "text",
    ["zephyr-tool.md", "my-zephyr-tool", "zephyr_tool.core", "zephyr.tool-v2"],
)
def test_C_P15_compound_parts_are_combined(text):
    synthetic = {_sha("zephyrtool")}
    assert _hits(text, synthetic), text


@pytest.mark.parametrize("text", ["zephyr tool", "zephyrtoolbox"])
def test_C_P15_compound_controls_are_not_caught(text):
    synthetic = {_sha("zephyrtool")}
    assert not _hits(text, synthetic), text


def test_C_P15_scan_scope_includes_tests_and_root_files(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    fillers = {f"a{i}.txt": "nothing here\n" for i in range(1, 7)}
    files = {
        **fillers,
        "tests/hit_test.py": "# zephyr_tool\n",
        "zz_top.md": "see ZephyrTool\n",
    }
    for name, body in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(body, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    hits = _scan(_tracked_text_files(tmp_path), {_sha("zephyrtool")})
    assert sorted(hits) == [("tests/hit_test.py", 1), ("zz_top.md", 1)]


def test_C_P15_real_scan_list_includes_guard_and_periodic_doc():
    names = {name for name, _ in _tracked_text_files()}
    assert "tests/test_public_names.py" in names
    assert "docs/periodic.md" in names


def test_C_P15_scanner_ignores_its_own_hash_list_and_test():
    hashes = _load_hashes(HASH_FILE)
    files = [
        (p.name, p.read_text(encoding="utf-8"))
        for p in (HASH_FILE, Path(__file__))
    ]
    assert _scan(files, hashes) == []


ISSUE_111_HASHES = (
    "5297625bd75d4fd27c2bb02e1a78f8c125182f2c540c7e5739057ae0662b6dd4",
    "3df9f1d9fe50e5d31c6413aff66caec7c3d5fab666943d8f57df12cf93f1b291",
    "b8a837786c0f2744f24444ba999e060787ed44ce5f02ee061f463314cf907733",
)


def test_C_P15_issue_111_hashes_present_and_guard_hits(monkeypatch):
    lines = [
        raw.strip()
        for raw in HASH_FILE.read_text(encoding="utf-8").splitlines()
        if raw.strip() and not raw.strip().startswith("#")
    ]
    assert len(lines) == len(set(lines)), "duplicate hash in list"
    hashes = set(lines)
    for h in ISSUE_111_HASHES:
        assert HASH_RE.fullmatch(h)
        assert h in hashes, f"missing issue 111 hash: {h}"

    synthetic_word = "SyntheticIssue111Word"
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, encoding="utf-8": "\n".join([*lines, _sha(synthetic_word)]),
    )
    injected = _load_hashes(HASH_FILE)
    assert _hits(f"public doc mentions {synthetic_word}", injected)


def test_C_P15_pr_range_has_no_listed_names():
    base = _range_base()
    if base is None:
        pytest.skip(
            "range unavailable (shallow checkout); CI needs fetch-depth: 0, or set PUBLIC_NAMES_BASE"
        )
    _check_range(ROOT, base, _load_hashes(HASH_FILE))


# Synthetic git repos for the range scan. Commit identity is passed per call, no global config.
GIT_ID = [
    "-c", "user.name=synthetic",
    "-c", "user.email=synthetic@example.invalid",
    "-c", "commit.gpgsign=false",
]
SYNTHETIC_HASHES = {_sha(name) for name in SYNTHETIC_NAMES}


@pytest.fixture
def no_env_base(monkeypatch):
    monkeypatch.delenv("PUBLIC_NAMES_BASE", raising=False)


def _repo(path):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def _commit(repo, files, message):
    for name, body in files.items():
        (repo / name).write_text(body, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, *GIT_ID, "commit", "-q", "--allow-empty", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def _assert_no_name_echoed(exc):
    text = str(exc.value).lower()
    for name in SYNTHETIC_NAMES:
        assert name not in text


def test_C_P15_range_catches_name_in_added_line(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(repo, {"notes.md": "clean\nsee AcmePrivate\n"}, "add notes")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(added[:7], "notes.md", 2)]
    with pytest.raises(AssertionError) as exc:
        _check_range(repo, base, SYNTHETIC_HASHES)
    _assert_no_name_echoed(exc)


def test_C_P15_range_catches_name_in_message_without_echoing_it(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(repo, {"b.txt": "clean\n"}, "mention AcmePrivate in subject")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(added[:7], "message", None)]
    with pytest.raises(AssertionError) as exc:
        _check_range(repo, base, SYNTHETIC_HASHES)
    _assert_no_name_echoed(exc)


def test_C_P15_range_catches_name_added_then_removed(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(repo, {"notes.md": "AcmePrivate\n"}, "add name")
    _commit(repo, {"notes.md": "clean\n"}, "remove name")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(added[:7], "notes.md", 1)]


def test_C_P15_range_ignores_older_history(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    _commit(repo, {"old.md": "AcmePrivate\n"}, "old commit outside range")
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    _commit(repo, {"b.txt": "clean\n"}, "new work")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == []


def test_C_P15_range_ignores_removed_lines(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"notes.md": "AcmePrivate\n"}, "name already in base")
    _commit(repo, {"notes.md": "clean\n"}, "remove name")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == []


def test_C_P15_range_empty_when_base_is_head(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    head = _commit(repo, {"notes.md": "AcmePrivate\n"}, "already in head")
    assert _range_hits(repo, head, SYNTHETIC_HASHES) == []


def test_C_P15_range_base_env_wins(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    first = _commit(repo, {"a.txt": "one\n"}, "first")
    _commit(repo, {"b.txt": "two\n"}, "second")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.setenv("PUBLIC_NAMES_BASE", first)
    assert _range_base(repo) == first


def test_C_P15_range_base_uses_origin_main_merge_base(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "one\n"}, "base")
    _commit(repo, {"b.txt": "two\n"}, "work")
    _commit(repo, {"c.txt": "three\n"}, "more work")
    _git(repo, "update-ref", "refs/remotes/origin/main", base)
    assert _range_base(repo) == base


def test_C_P15_range_base_uses_first_parent_of_merge(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    first = _commit(repo, {"a.txt": "one\n"}, "first")
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, {"s.txt": "side\n"}, "side work")
    _git(repo, "checkout", "-q", first)
    _commit(repo, {"m.txt": "main\n"}, "main work")
    _git(repo, *GIT_ID, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    assert _range_base(repo) == _git(repo, "rev-parse", "HEAD^1").strip()


def test_C_P15_range_base_is_none_when_unavailable(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "one\n"}, "first")
    _commit(repo, {"b.txt": "two\n"}, "second")
    assert _range_base(repo) is None
