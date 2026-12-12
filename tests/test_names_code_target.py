"""C-10: names.code_target returns the target of a code artifact name, else None."""

import pytest

from mcqreport.common import ToolError
from mcqreport.names import code_name, code_target

REPO = "Acme/Widgets"
REV = "abcdef0123456789"


def test_C10_valid_name_returns_target():
    name = code_name(REPO, "core", "2026-12-01T00:00:00Z", REV)
    assert code_target(REPO, name) == "core"


def test_C10_target_with_double_dash_is_kept_whole():
    name = code_name(REPO, "core--plugins", "2026-12-01T00:00:00Z", REV)
    assert code_target(REPO, name) == "core--plugins"


def test_C10_target_with_dot_and_underscore_is_kept():
    name = code_name(REPO, "a.b_c-d", "2026-12-01T00:00:00Z", REV)
    assert code_target(REPO, name) == "a.b_c-d"


def test_C10_other_repo_slug_returns_none():
    name = code_name("Acme/Other", "core", "2026-12-01T00:00:00Z", REV)
    assert code_target(REPO, name) is None


def test_C10_slug_prefix_collision_returns_none():
    # "acme.widgets-x" must not match repo "acme/widgets"
    name = "mcq-code--acme.widgets-x--core--20261201--abcdef0"
    assert code_target("acme/widgets", name) is None


@pytest.mark.parametrize(
    "name",
    [
        "mcq-task--acme.widgets--i1--20261201--final--abcdef12",
        "mcq-code-acme.widgets--core--20261201--abcdef0",
        "xmcq-code--acme.widgets--core--20261201--abcdef0",
        "",
        None,
        42,
    ],
)
def test_C10_non_code_format_returns_none(name):
    assert code_target("acme/widgets", name) is None


@pytest.mark.parametrize(
    "name",
    [
        "mcq-code--acme.widgets--core--2026120--abcdef0",
        "mcq-code--acme.widgets--core--202612011--abcdef0",
        "mcq-code--acme.widgets--core--20261201--abcdef",
        "mcq-code--acme.widgets--core--20261201--abcdef01",
        "mcq-code--acme.widgets--core--20261201--ABCDEF0",
    ],
)
def test_C10_bad_day_or_rev_length_returns_none(name):
    assert code_target("acme/widgets", name) is None


@pytest.mark.parametrize("target", [".", ".."])
def test_C10_illegal_target_returns_none(target):
    name = f"mcq-code--acme.widgets--{target}--20261201--abcdef0"
    assert code_target("acme/widgets", name) is None


def test_C10_illegal_target_chars_return_none():
    name = "mcq-code--acme.widgets--co/re--20261201--abcdef0"
    assert code_target("acme/widgets", name) is None


def test_C10_bad_repo_raises_tool_error():
    with pytest.raises(ToolError):
        code_target("not-a-repo", "mcq-code--acme.widgets--core--20261201--abcdef0")


# PR-2 review gap: fullmatch (not match) must reject trailing text after the 7-hex rev.
def test_C10_trailing_text_after_rev_returns_none():
    assert code_target("acme/widgets", "mcq-code--acme.widgets--core--20261201--abcdef0XYZ") is None
    assert code_target("acme/widgets", "mcq-code--acme.widgets--core--20261201--abcdef0--extra") is None


# PR-2 review gap: the separator between day and rev is exactly "--".
@pytest.mark.parametrize("sep", ["-", "---", "+", "_", ".", "", "-+"])
def test_C10_day_rev_separator_must_be_double_dash(sep):
    name = f"mcq-code--acme.widgets--core--20261201{sep}abcdef0"
    assert code_target("acme/widgets", name) is None
