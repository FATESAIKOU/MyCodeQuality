"""Ensure mcqweekly._artifacts and mcqweekly.collect re-exports refer to the exact same objects,
and verify _artifacts.extract_zip and _install_manifest invariants."""

import io
import os
import zipfile

import pytest

from mcqreport.common import ToolError
from mcqweekly import _artifacts, collect
from mcqweekly.pacing import QuotaStop, RateLimitStop

MOVED_NAMES = (
    "LIST_ARGV",
    "MAX_MEMBER_BYTES",
    "MAX_TOTAL_BYTES",
    "MAX_ZIP_BYTES",
    "SAFE_FILE_RE",
    "ArtifactFail",
    "_install_manifest",
    "_read_member",
    "_tighten",
    "extract_zip",
    "list_artifacts",
    "normalize_artifact",
    "parse_artifact_pages",
)


def test_collect_reexports_match_artifacts_module():
    for name in MOVED_NAMES:
        assert getattr(collect, name) is getattr(_artifacts, name), name


@pytest.mark.parametrize("stderr, expected", [
    ("gh: Resource not accessible by integration (HTTP 403)", "HTTP 403"),  # the real gh shape
    ("HTTP 404 Not Found", "HTTP 404"),                                        # no parentheses
    ("HTTP/1.1 407 Proxy Authentication Required", "HTTP 407"),               # a proxy status line
    ("HTTP 999 nonsense", "other"),                                           # outside 100-599
    ("gh: Could not resolve host: github.com", "network"),
    ("dial tcp 127.0.0.1:443: i/o timeout", "network"),
    ("TLS handshake timeout", "network"),
    ("gh: Bad credentials", "auth"),
    ("", "other"),
    ("gh: something nobody has seen before", "other"),
    (None, "other"),  # C-5: any input returns a word, none raises
])
def test_gh_failure_summary_vocabulary(stderr, expected):
    """C-5 (#130): stderr in, one closed-vocabulary word out; the text itself is never returned."""
    assert _artifacts.gh_failure_summary(stderr) == expected


@pytest.mark.parametrize("stop", [RateLimitStop, QuotaStop])
def test_c130i_a_stop_propagates_out_of_list_artifacts(stop):
    """C-3 (#130): a stop is a stop, not a listing failure — it is re-raised, so it can never become a list_errors entry."""
    def runner(_argv):
        raise stop()

    with pytest.raises(stop):
        _artifacts.list_artifacts(runner, "acme/alpha")


def _make_zip_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


def test_extract_zip_rejects_duplicate_names(tmp_path):
    data = _make_zip_bytes([("a.json", b"{}"), ("a.json", b"{}")])
    target = tmp_path / "out"
    with pytest.raises(_artifacts.ArtifactFail) as exc:
        _artifacts.extract_zip(data, target)
    assert exc.value.code == "zip_duplicate"
    assert not target.exists()


def test_extract_zip_file_size_precheck(tmp_path, monkeypatch):
    monkeypatch.setattr(_artifacts, "MAX_MEMBER_BYTES", 10)
    monkeypatch.setattr(_artifacts, "_read_member", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("precheck bypassed")))
    data = _make_zip_bytes([("a.json", b"x" * 11)])
    target = tmp_path / "out"
    with pytest.raises(_artifacts.ArtifactFail) as exc:
        _artifacts.extract_zip(data, target)
    assert exc.value.code == "zip_too_large"
    assert not target.exists()


def test_read_member_streaming_limit(monkeypatch):
    monkeypatch.setattr(_artifacts, "MAX_MEMBER_BYTES", 5)
    data = _make_zip_bytes([("a.json", b"012345")])
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        info = zf.infolist()[0]
        with pytest.raises(_artifacts.ArtifactFail) as exc:
            _artifacts._read_member(zf, info)
    assert exc.value.code == "zip_too_large"


def test_extract_zip_total_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(_artifacts, "MAX_MEMBER_BYTES", 10)
    monkeypatch.setattr(_artifacts, "MAX_TOTAL_BYTES", 15)
    monkeypatch.setattr(_artifacts, "_read_member", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("total precheck bypassed")))
    data = _make_zip_bytes([("a.json", b"x" * 8), ("b.json", b"y" * 8)])
    target = tmp_path / "out"
    with pytest.raises(_artifacts.ArtifactFail) as exc:
        _artifacts.extract_zip(data, target)
    assert exc.value.code == "zip_too_large"
    assert not target.exists()


def test_extract_zip_cleans_target_on_write_failure(tmp_path, monkeypatch):
    data = _make_zip_bytes([("a.json", b"{}")])
    target = tmp_path / "out"

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(_artifacts.ArtifactFail) as exc:
        _artifacts.extract_zip(data, target)
    assert exc.value.code == "bad_zip"
    assert not target.exists()


def test_extract_zip_cleans_target_on_stream_limit_artifact_fail(tmp_path, monkeypatch):
    data = _make_zip_bytes([("a.json", b"x" * 20)])
    target = tmp_path / "out"
    orig_read_member = _artifacts._read_member

    def limit_after_mkdir(zf, info):
        assert target.is_dir()
        monkeypatch.setattr(_artifacts, "MAX_MEMBER_BYTES", 5)
        return orig_read_member(zf, info)

    monkeypatch.setattr(_artifacts, "_read_member", limit_after_mkdir)
    with pytest.raises(_artifacts.ArtifactFail) as exc:
        _artifacts.extract_zip(data, target)
    assert exc.value.code == "zip_too_large"
    assert not target.exists()


def test_install_manifest_oserror_preserves_old_and_maps_code(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    staged = tmp_path / "manifest.json.tmp"
    manifest.write_text('{"old": 1}', encoding="utf-8")
    staged.write_text('{"new": 2}', encoding="utf-8")

    def fail_replace(_src, _dst):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(ToolError) as exc:
        _artifacts._install_manifest(staged, manifest)
    assert exc.value.code == "write_failed"
    assert manifest.read_text(encoding="utf-8") == '{"old": 1}'
