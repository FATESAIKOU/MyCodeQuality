"""C-8 (#141 design §7): README's quality.yml examples must not pin the moving ref `main`.

Every `quality.yml@<ref>` in README.md must use either the placeholder `<ref>` or a full
40-character commit SHA. The check is textual: it reads the README and does not touch the network.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"

ENTRY_REF_RE = re.compile(r"quality\.yml@([^\s#]+)")
FULL_SHA_RE = re.compile(r"[0-9a-f]{40}")


def test_c8_readme_does_not_pin_main():
    assert "quality.yml@main" not in README.read_text(encoding="utf-8")


def test_c8_readme_entry_refs_are_placeholder_or_full_sha():
    refs = ENTRY_REF_RE.findall(README.read_text(encoding="utf-8"))
    assert refs, "README has no quality.yml@<ref> example; the check would pass vacuously"
    bad = [ref for ref in refs if ref != "<ref>" and not FULL_SHA_RE.fullmatch(ref)]
    assert bad == [], f"quality.yml@ refs must be <ref> or a full SHA, got {len(bad)} bad"
