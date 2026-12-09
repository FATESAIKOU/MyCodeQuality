"""Ensure mcqweekly._artifacts and mcqweekly.collect re-exports refer to the exact same objects."""

from mcqweekly import _artifacts, collect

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
