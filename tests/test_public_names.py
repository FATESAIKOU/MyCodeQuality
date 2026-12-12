"""C-P15: public files must not contain private names.

The guard compares sha256 hashes of candidate words against tests/private_name_hashes.txt.
It is meant to stop accidental leaks, not to keep the list secret.
Two layers: every tracked file at HEAD (contents and paths), and every commit in the PR range
(base..HEAD) for its message, its paths and its added lines. The range layer catches a name
that was added and later removed, which is still in history. A merge is read as a combined
diff, so a name typed in a conflict resolution is caught too.
Failures report file and line (or commit) only, never the matched word or the path text;
a path is reported as "path#N", the Nth path in that listing.
"""

import hashlib
import os
import re
import subprocess
import sys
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
# One "@" more than the number of parents: "@@" for a plain diff, "@@@" for a two-parent merge.
HUNK_RE = re.compile(r"^(@{2,}) (?:-\d+(?:,\d+)? )+\+(\d+)")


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


def _tracked_paths(root=ROOT):
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    return [name for name in out.split("\0") if name]


def _tracked_entries(root=ROOT):
    """(mode, sha, name) for each index entry, in the same order as _tracked_paths."""
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-s", "-z"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    entries = []
    for record in out.split("\0"):
        if record:
            meta, name = record.split("\t", 1)
            mode, sha, _stage = meta.split()
            entries.append((mode, sha, name))
    return entries


def _blob(root, sha):
    return subprocess.run(
        ["git", "-C", str(root), "cat-file", "blob", sha],
        capture_output=True,
        check=True,
    ).stdout


def _tracked_text_files(root=ROOT):
    """(path number, name, text) for each text file; the number is the path's place in ls-files.

    A symlink (mode 120000) is scanned by its target string, the blob its index entry names. The
    link is never followed, so a dangling link is read the same way. A gitlink (160000, submodule)
    is not read: its commit is not in this repo, and it is not a text file. Every path still goes
    through _path_hits. An unreadable file fails with its number, never its path.
    """
    for number, (mode, sha, name) in enumerate(_tracked_entries(root), 1):
        if name == "uv.lock" or mode == "160000":
            continue
        if mode == "120000":
            try:
                data = _blob(root, sha)
            except subprocess.CalledProcessError:
                raise AssertionError(f"tracked symlink path#{number} cannot be read") from None
        else:
            try:
                data = (root / name).read_bytes()
            except OSError:
                raise AssertionError(f"tracked file path#{number} cannot be read") from None
        if b"\0" in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        yield number, name, text


def _label(name, number, hashes):
    """The file name, unless the path itself hits: then "path#N", so the name is never echoed."""
    if name is not None and _hits(name, hashes):
        return f"path#{number}"
    return name


def _scan(files, hashes):
    """Return (file, line number) for every line that hits a hash.

    `files` holds (path number, name, text). Lines end at "\\n" only, as in git, so the number
    matches `grep -n`. Other separators such as \\x0c or U+2028 stay inside the line; a name after
    one of them is still found as its own word.
    """
    hits = []
    for number, name, text in files:
        for lineno, line in enumerate(text.split("\n"), 1):
            if _hits(line, hashes):
                hits.append((_label(name, number, hashes), lineno))
    return hits


def _path_hits(paths, hashes):
    """Return ("path#N", None) for each path that hits a hash; N counts from 1."""
    return [
        (f"path#{index}", None)
        for index, path in enumerate(paths, 1)
        if _hits(path, hashes)
    ]


def _git(root, *args):
    result = subprocess.run(
        ["git", "-C", str(root), "-c", "core.quotepath=off", *args],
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
    """(file, line number, text) for each line the diff adds to the result.

    Input is `diff-tree -p -U0`, or a combined diff for a merge. A row has one column per parent:
    "+" means new against that parent, "-" means removed from it. A row counts only when it is new
    against every parent (all "+"), so a line that merely comes from one parent is not reported.
    Lines are split on "\\n" only; \\r, \\x0c and U+2028 stay inside the line.
    """
    name, lineno, in_hunk, parents = None, 0, False, 1
    for line in diff.split("\n"):
        if line.startswith(("diff --git ", "diff --cc ")):
            name, in_hunk, parents = None, False, 1
        elif line.startswith("@@"):
            match = HUNK_RE.match(line)
            in_hunk = True
            parents = len(match.group(1)) - 1 if match else 1
            lineno = int(match.group(2)) if match else 0
        elif not in_hunk:
            if line.startswith("+++ b/"):
                name = line[6:].rstrip("\t")
        elif line and not line.startswith("\\"):
            marker = line[:parents]
            if "-" in marker:
                continue
            if marker == "+" * parents:
                yield name, lineno, line[parents:]
            lineno += 1


def _commit_paths(root, sha):
    """Paths the commit touches (against every parent, for a merge), NUL-separated."""
    out = _git(root, "diff-tree", "--cc", "-r", "--root", "--no-commit-id", "--name-only", "-z", sha)
    return [name for name in out.split("\0") if name]


def _range_hits(root, base, hashes):
    """(short commit, file, line) for each hit in base..HEAD.

    Reads each commit's message, the paths it touches, and the lines it adds. A merge is read as a
    combined diff. Removed lines and older history are not read.
    """
    hits = []
    for sha in _git(root, "rev-list", "--reverse", f"{base}..HEAD").split():
        short = sha[:7]
        for line in _git(root, "log", "-1", "--format=%B", sha).split("\n"):
            if _hits(line, hashes):
                hits.append((short, "message", None))
        paths = _commit_paths(root, sha)
        for index, path in enumerate(paths, 1):
            if _hits(path, hashes):
                hits.append((short, f"path#{index}", None))
        numbers = {path: index for index, path in enumerate(paths, 1)}
        # -a (--text) reads files that are binary by attribute (-diff) or hold a NUL byte.
        diff = _git(
            root, "diff-tree", "--cc", "-a", "-p", "-r", "--root", "-U0", "--no-color", "--no-ext-diff", sha
        )
        for name, lineno, text in _added_lines(diff):
            if _hits(text, hashes):
                hits.append((short, _label(name, numbers.get(name, "?"), hashes), lineno))
    return hits


def _check_range(root, base, hashes):
    hits = _range_hits(root, base, hashes)
    assert hits == [], (
        f"listed name found in PR range at (commit, file, line): {hits}; "
        "path#N is the Nth path of that commit"
    )


def _run_range_check(root, base):
    if base is None:
        pytest.skip(
            "range unavailable (shallow checkout); CI needs fetch-depth: 0, or set PUBLIC_NAMES_BASE"
        )
    _check_range(root, base, _load_hashes(HASH_FILE))


def test_C_P15_hash_list_is_well_formed():
    lines = [
        raw.strip()
        for raw in HASH_FILE.read_text(encoding="utf-8").splitlines()
        if raw.strip() and not raw.strip().startswith("#")
    ]
    assert lines, "hash list is empty"
    for line in lines:
        assert HASH_RE.fullmatch(line), "entry is not a 64-char lowercase sha256"


def _check_tree(root, hashes):
    hits = _scan(_tracked_text_files(root), hashes) + _path_hits(_tracked_paths(root), hashes)
    assert hits == [], f"listed name found at (file, line): {hits}; path#N is the Nth tracked path"


def test_C_P15_public_files_contain_no_listed_names():
    _check_tree(ROOT, _load_hashes(HASH_FILE))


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
    names = {name for _, name, _ in _tracked_text_files()}
    assert "tests/test_public_names.py" in names
    assert "docs/periodic.md" in names


def test_C_P15_scanner_ignores_its_own_hash_list_and_test():
    hashes = _load_hashes(HASH_FILE)
    files = [
        (number, p.name, p.read_text(encoding="utf-8"))
        for number, p in enumerate((HASH_FILE, Path(__file__)), 1)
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
    _run_range_check(ROOT, _range_base())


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


@pytest.fixture(autouse=True)
def no_git_env(monkeypatch):
    """Drop GIT_DIR, GIT_INDEX_FILE, GIT_WORK_TREE and the rest, so `git -C <repo>` reads only that repo."""
    for name in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(name, raising=False)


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


def test_C_P15_git_env_is_cleared_for_synthetic_repos():
    assert not [key for key in os.environ if key.startswith("GIT_")]


@pytest.mark.parametrize("separator", ["\r", "\x0c", "\u2028", " ", "\x85"])
def test_C_P15_range_line_separators_do_not_hide_names(tmp_path, no_env_base, separator):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(repo, {"notes.md": f"ok{separator}AcmePrivate\n"}, "separator before name")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(added[:7], "notes.md", 1)]


@pytest.mark.parametrize("separator", ["\x0c", " "])
def test_C_P15_scan_line_numbers_follow_newlines_only(separator):
    synthetic = {_sha(name) for name in SYNTHETIC_NAMES}
    assert _scan([(1, "doc.md", f"ok{separator}AcmePrivate\n")], synthetic) == [("doc.md", 1)]


def test_C_P15_range_scans_name_typed_in_conflict_resolution(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"f.txt": "base\n"}, "base")
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, {"f.txt": "side\n"}, "side work")
    _git(repo, "checkout", "-q", base)
    _commit(repo, {"f.txt": "main\n"}, "main work")
    conflict = subprocess.run(
        ["git", "-C", str(repo), *GIT_ID, "merge", "-q", "--no-edit", "side"],
        capture_output=True,
    )
    assert conflict.returncode != 0
    merged = _commit(repo, {"f.txt": "resolved\nsee AcmePrivate\n"}, "merge with name in resolution")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(merged[:7], "f.txt", 2)]
    with pytest.raises(AssertionError) as exc:
        _check_range(repo, base, SYNTHETIC_HASHES)
    _assert_no_name_echoed(exc)


def test_C_P15_clean_merge_is_not_flagged(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, {"b.txt": "side\n"}, "side work")
    _git(repo, "checkout", "-q", base)
    _commit(repo, {"c.txt": "main\n"}, "main work")
    _git(repo, *GIT_ID, "merge", "-q", "--no-ff", "-m", "clean merge", "side")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == []


def test_C_P15_merge_does_not_flag_lines_from_a_parent(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"f.txt": "AcmePrivate\n"}, "name already in base")
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, {"f.txt": "side\n"}, "side drops the line")
    _git(repo, "checkout", "-q", base)
    _commit(repo, {"f.txt": "AcmePrivate\nmain\n"}, "main keeps it")
    conflict = subprocess.run(
        ["git", "-C", str(repo), *GIT_ID, "merge", "-q", "--no-edit", "side"],
        capture_output=True,
    )
    assert conflict.returncode != 0
    _commit(repo, {"f.txt": "AcmePrivate\nmain\nside\n"}, "resolve without new names")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == []


def test_C_P15_range_catches_name_in_path_without_echo(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(repo, {"AcmePrivate.txt": "clean\n"}, "clean file with listed name in path")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(added[:7], "path#1", None)]
    with pytest.raises(AssertionError) as exc:
        _check_range(repo, base, SYNTHETIC_HASHES)
    _assert_no_name_echoed(exc)


def test_C_P15_tree_path_names_are_caught(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"AcmePrivate.md": "clean\n", "ok.md": "clean\n"}, "tracked paths")
    assert _path_hits(_tracked_paths(repo), SYNTHETIC_HASHES) == [("path#1", None)]
    assert _scan(_tracked_text_files(repo), SYNTHETIC_HASHES) == []


def test_C_P15_range_reports_path_with_space_as_is(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(repo, {"my notes.md": "see AcmePrivate\n"}, "name in spaced path")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(added[:7], "my notes.md", 1)]


def test_C_P15_range_reports_non_ascii_path(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(repo, {"é.md": "see AcmePrivate\n"}, "name in non-ascii path")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(added[:7], "é.md", 1)]


def test_C_P15_range_base_uses_fork_point_when_main_advanced(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    fork = _commit(repo, {"a.txt": "one\n"}, "fork point")
    _git(repo, "checkout", "-q", "-b", "feature")
    _commit(repo, {"f.txt": "feature\n"}, "feature work")
    _git(repo, "checkout", "-q", fork)
    main_tip = _commit(repo, {"m.txt": "main\n"}, "main advances")
    _git(repo, "update-ref", "refs/remotes/origin/main", main_tip)
    _git(repo, "checkout", "-q", "feature")
    assert _range_base(repo) == fork
    assert _range_base(repo) != main_tip


def test_C_P15_range_check_skips_when_base_unavailable(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "clean\n"}, "only commit")
    with pytest.raises(pytest.skip.Exception):
        _run_range_check(repo, None)
    monkeypatch.setattr(sys.modules[__name__], "_range_base", lambda root=ROOT: None)
    with pytest.raises(pytest.skip.Exception):
        test_C_P15_pr_range_has_no_listed_names()


def test_C_P15_range_catches_name_in_merge_path(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, {"AcmePrivate.md": "side\n"}, "side adds file")
    _git(repo, "checkout", "-q", base)
    _commit(repo, {"AcmePrivate.md": "main\n"}, "main adds same file")
    conflict = subprocess.run(
        ["git", "-C", str(repo), *GIT_ID, "merge", "-q", "--no-edit", "side"],
        capture_output=True,
    )
    assert conflict.returncode != 0
    merged = _commit(repo, {"AcmePrivate.md": "resolved\n"}, "merge with name only in path")
    hits = _range_hits(repo, base, SYNTHETIC_HASHES)
    assert (merged[:7], "path#1", None) in hits
    with pytest.raises(AssertionError) as exc:
        _check_range(repo, base, SYNTHETIC_HASHES)
    _assert_no_name_echoed(exc)


def test_C_P15_added_lines_reads_combined_diff_rows():
    diff = "\n".join(
        [
            "diff --cc f.txt",
            "index ba2906d,2299c37..0ca6d99",
            "--- a/f.txt",
            "+++ b/f.txt",
            "@@@ -1,1 -1,1 +1,3 @@@",
            "- main",
            " -side",
            "++resolved",
            " +kept",
            "++see AcmePrivate",
            "",
        ]
    )
    assert list(_added_lines(diff)) == [("f.txt", 1, "resolved"), ("f.txt", 3, "see AcmePrivate")]


def test_C_P15_added_lines_reads_octopus_combined_diff_rows():
    diff = "\n".join(
        [
            "diff --cc f.txt",
            "index 1111111,2222222,3333333..4444444",
            "--- a/f.txt",
            "+++ b/f.txt",
            "@@@@ -1,1 -1,1 -1,1 +1,3 @@@@",
            "+++see AcmePrivate",
            "++ kept",
            "+ -gone",
            "+++tail",
            "",
        ]
    )
    assert list(_added_lines(diff)) == [("f.txt", 1, "see AcmePrivate"), ("f.txt", 3, "tail")]


def _octopus(repo, base, message, extra=None):
    """Octopus merge of two branches off base; `extra` edits the result before the merge commit."""
    _git(repo, "checkout", "-q", "-b", "trunk", base)
    for branch in ("one", "two"):
        _git(repo, "checkout", "-q", "-b", branch, base)
        _commit(repo, {f"{branch}.txt": f"{branch}\n"}, f"{branch} work")
    _git(repo, "checkout", "-q", "trunk")
    if extra is None:
        _git(repo, *GIT_ID, "merge", "-q", "--no-ff", "-m", message, "one", "two")
        return _git(repo, "rev-parse", "HEAD").strip()
    _git(repo, *GIT_ID, "merge", "-q", "--no-ff", "--no-commit", "one", "two")
    return _commit(repo, extra, message)


def test_C_P15_range_reads_octopus_merge_with_name(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"f.txt": "base\n"}, "base")
    merged = _octopus(repo, base, "octopus with name", {"f.txt": "base\nsee AcmePrivate\n"})
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(merged[:7], "f.txt", 2)]
    with pytest.raises(AssertionError) as exc:
        _check_range(repo, base, SYNTHETIC_HASHES)
    _assert_no_name_echoed(exc)


def test_C_P15_clean_octopus_merge_is_not_flagged(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"f.txt": "base\n"}, "base")
    _octopus(repo, base, "clean octopus")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == []


def test_C_P15_range_path_and_content_both_hit_do_not_echo_name(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(
        repo, {"a.txt": "clean2\n", "z_AcmePrivate.md": "clean\nsee AcmePrivate\n"}, "path and content hit"
    )
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [
        (added[:7], "path#2", None),
        (added[:7], "path#2", 2),
    ]
    with pytest.raises(AssertionError) as exc:
        _check_range(repo, base, SYNTHETIC_HASHES)
    _assert_no_name_echoed(exc)


def test_C_P15_tree_path_and_content_both_hit_do_not_echo_name(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "clean\n", "z_AcmePrivate.md": "see AcmePrivate\n"}, "path and content hit")
    assert _scan(_tracked_text_files(repo), SYNTHETIC_HASHES) == [("path#2", 1)]
    with pytest.raises(AssertionError) as exc:
        _check_tree(repo, SYNTHETIC_HASHES)
    _assert_no_name_echoed(exc)


def test_C_P15_range_reads_text_despite_diff_attribute(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {".gitattributes": "*.md -diff\n", "a.txt": "clean\n"}, "base with attribute")
    added = _commit(repo, {"n.md": "AcmePrivate\n"}, "add name")
    _commit(repo, {"n.md": "clean\n"}, "remove name")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(added[:7], "n.md", 1)]


def test_C_P15_clean_text_with_diff_attribute_is_not_flagged(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {".gitattributes": "*.md -diff\n", "a.txt": "clean\n"}, "base with attribute")
    _commit(repo, {"n.md": "clean\n"}, "clean add")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == []


def test_C_P15_range_reads_file_holding_nul_byte(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(repo, {"z.bin": "ok\0AcmePrivate\n"}, "name after a NUL byte")
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [(added[:7], "z.bin", 1)]
    # The tree layer still skips NUL files, as before.
    assert _scan(_tracked_text_files(repo), SYNTHETIC_HASHES) == []


def test_C_P15_range_reports_odd_path_names_by_number(tmp_path, no_env_base):
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "clean\n"}, "base")
    added = _commit(
        repo,
        {"a.txt": "clean2\n", "x\nAcmePrivate.txt": "clean\n", "my AcmePrivate é.md": "clean\n"},
        "odd path names",
    )
    assert _range_hits(repo, base, SYNTHETIC_HASHES) == [
        (added[:7], "path#2", None),
        (added[:7], "path#3", None),
    ]


def test_C_P15_tree_reports_odd_path_names_by_number(tmp_path):
    repo = _repo(tmp_path)
    _commit(
        repo,
        {"a.txt": "clean\n", "x\nAcmePrivate.txt": "clean\n", "my AcmePrivate é.md": "clean\n"},
        "odd path names",
    )
    assert _path_hits(_tracked_paths(repo), SYNTHETIC_HASHES) == [("path#2", None), ("path#3", None)]
    assert _scan(_tracked_text_files(repo), SYNTHETIC_HASHES) == []


def _dangling_link(repo, name):
    os.symlink("no-such-target", repo / name)
    _git(repo, "add", "-A")


def test_C_P15_clean_dangling_symlink_target_is_scanned_not_flagged(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "clean\n"}, "base")
    _dangling_link(repo, "dangle.md")
    assert [name for _, name, _ in _tracked_text_files(repo)] == ["a.txt", "dangle.md"]
    _check_tree(repo, SYNTHETIC_HASHES)


def test_C_P15_dangling_symlink_with_listed_name_does_not_echo_path(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "clean\n"}, "base")
    _dangling_link(repo, "AcmePrivate.md")
    assert [name for _, name, _ in _tracked_text_files(repo)] == ["AcmePrivate.md", "a.txt"]
    with pytest.raises(AssertionError) as exc:
        _check_tree(repo, SYNTHETIC_HASHES)
    assert "path#" in str(exc.value)
    _assert_no_name_echoed(exc)


def _link_to(repo, name, target):
    os.symlink(target, repo / name)
    _git(repo, "add", "-A")


def test_C_P15_symlink_target_string_with_listed_name_is_caught(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "clean\n"}, "base")
    _link_to(repo, "link.md", "docs/AcmePrivate.md")
    assert _scan(_tracked_text_files(repo), SYNTHETIC_HASHES) == [("link.md", 1)]
    with pytest.raises(AssertionError) as exc:
        _check_tree(repo, SYNTHETIC_HASHES)
    assert "link.md" in str(exc.value)
    _assert_no_name_echoed(exc)


def test_C_P15_symlink_target_hit_with_listed_path_reports_number_only(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "clean\n"}, "base")
    _link_to(repo, "AcmePrivate.md", "docs/AcmePrivate.md")
    with pytest.raises(AssertionError) as exc:
        _check_tree(repo, SYNTHETIC_HASHES)
    assert "path#1" in str(exc.value)
    assert "AcmePrivate" not in str(exc.value)
    _assert_no_name_echoed(exc)


def test_C_P15_clean_symlink_targets_are_not_flagged(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "clean\n"}, "base")
    _link_to(repo, "ok.md", "docs/clean-target.md")
    _link_to(repo, "dangle.md", "no-such-target")
    assert _scan(_tracked_text_files(repo), SYNTHETIC_HASHES) == []
    _check_tree(repo, SYNTHETIC_HASHES)


def test_C_P15_gitlink_is_not_read(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "clean\n"}, "base")
    _git(repo, "update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",sub")
    assert [name for _, name, _ in _tracked_text_files(repo)] == ["a.txt"]
    _check_tree(repo, SYNTHETIC_HASHES)


def test_C_P15_unreadable_tracked_file_fails_by_number_not_path(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"a.txt": "clean\n", "AcmePrivate.md": "clean\n"}, "base")
    (repo / "AcmePrivate.md").unlink()  # tracked, but the work tree no longer has it
    with pytest.raises(AssertionError) as exc:
        list(_tracked_text_files(repo))
    assert "path#" in str(exc.value)
    _assert_no_name_echoed(exc)
