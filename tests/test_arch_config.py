"""C-8..C-18 of docs/design-notes/140-parametrize-conventions.md: config v3 keys and architecture wording.

All configs are synthetic: DEFAULT_CONFIG copies with schema_version and the new keys added.
"""

import copy
import json
import subprocess
import sys

import pytest

from taskquality.cli import main
from taskquality.conventions import (
    ARCH_VERDICT_PATTERN,
    DEFAULT_CONFIG,
    arch_settings,
    evaluate_review_line,
    extract_verdicts_detailed,
)
from taskquality.formats import ToolError, calculate_config_digest, validate_config

TICKET = "acme/widgets#11"
# Custom grammar with a `：` separator and optional note; role is `\S*審查`, model is required.
CUSTOM = r"^(?P<role>\S*審查)：(?P<model>[^（）\s]+)(?:（(?P<note>[^）]*)）)? 結論：(?P<verdict>[^（]+?)（head (?P<head>[0-9a-f]{7,40})）"
CUSTOM_NO_NOTE = r"^(?P<role>\S*審查)：(?P<model>[^（）\s]+) 結論：(?P<verdict>[^（]+?)（head (?P<head>[0-9a-f]{7,40})）"
# Minimal custom grammar for C-17: role `\S*Review`, no model.
REVIEW_ARCH = r"^(?P<role>\S*Review)：結論：(?P<verdict>[^（]+?)（head (?P<head>[0-9a-f]{7,40})）"
ROLES_WITH_ARCH = ["審查", "架構審查"]


def v3(**keys):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["schema_version"] = 3
    cfg.update(keys)
    return cfg


def custom_v3(**keys):
    """Custom grammar (not the built-in string), schema 3, with the given extra keys."""
    cfg = v3(verdict_pattern=CUSTOM, review_roles=list(ROLES_WITH_ARCH))
    cfg.update(keys)
    return cfg


def line(text, config):
    return evaluate_review_line(text, config)


def pr_with(*first_lines, merged_at=None):
    return {
        "id": TICKET.replace("#11", "#1"),
        "merged_at": merged_at,
        "comments": [
            {"id": i, "created_at": f"2030-01-02T0{i}:00:00Z", "first_line": text}
            for i, text in enumerate(first_lines, start=1)
        ],
        "reviews": [],
    }


# ---- C-8: version gate -------------------------------------------------------------------------

@pytest.mark.parametrize("key,value", [
    ("structure_note_markers", ["架構"]),
    ("arch_role_prefixes", ["架構"]),
    ("arch_role_suffix", "審查"),
    ("arch_verdict_pattern", ARCH_VERDICT_PATTERN),
])
@pytest.mark.parametrize("version", [1, 2])
def test_c8_v1_v2_with_a_new_key_is_bad_shape(key, value, version):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["schema_version"] = version
    if version == 2:
        cfg["ci_required"] = True  # v2 must still satisfy its own rules; v2 keys are allowed
    cfg[key] = value
    with pytest.raises(ToolError) as e:
        validate_config(cfg)
    assert e.value.code == "config_bad_shape"
    assert e.value.message == f"config key {key} requires schema_version=3"


def test_c8_v3_accepts_all_new_keys():
    validate_config(v3(structure_note_markers=["架構"], arch_role_prefixes=["架構"],
                       arch_role_suffix="審查", arch_verdict_pattern=ARCH_VERDICT_PATTERN))


def test_c8_v3_accepts_v2_keys():
    cfg = v3(ci_required=True, started_label="status:in-progress")
    validate_config(cfg)


def test_c8_v3_missing_v1_required_key_is_bad_shape():
    cfg = v3()
    del cfg["pass_verdicts"]
    with pytest.raises(ToolError) as e:
        validate_config(cfg)
    assert e.value.code == "config_bad_shape"


def test_c8_schema_version_4_is_bad_shape():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["schema_version"] = 4
    with pytest.raises(ToolError) as e:
        validate_config(cfg)
    assert e.value.code == "config_bad_shape"
    assert e.value.message == "config must have kind='taskquality-config' and schema_version=1, 2 or 3"


# ---- C-9: type and size validation ------------------------------------------------------------

# Compilable and carries role/verdict/head, so only the length check can reject a padded copy of it.
GROUPS_PAT = "(?P<role>x)(?P<verdict>y)(?P<head>z)"

BAD_SHAPES = [
    ("structure_note_markers", "架構"),
    ("structure_note_markers", [1]),
    ("structure_note_markers", [""]),
    ("structure_note_markers", ["  "]),
    ("structure_note_markers", ["a" * 65]),
    ("structure_note_markers", ["a"] * 17),
    ("arch_role_prefixes", [" 架構"]),
    ("arch_role_prefixes", ["架 構"]),
    ("arch_role_prefixes", ["架構\t"]),
    ("arch_role_prefixes", [""]),
    ("arch_role_prefixes", [None]),
    ("arch_role_prefixes", ["a" * 65]),
    ("arch_role_prefixes", ["a"] * 17),
    ("arch_role_suffix", 1),
    ("arch_role_suffix", ""),
    ("arch_role_suffix", "  "),
    ("arch_role_suffix", " 審查"),
    ("arch_role_suffix", "審 查"),
    ("arch_role_suffix", "審查\t"),
    ("arch_role_suffix", "a" * 65),
    ("arch_verdict_pattern", 5),
    ("arch_verdict_pattern", GROUPS_PAT + "a" * (513 - len(GROUPS_PAT))),  # 513: only the length check fails
    ("arch_verdict_pattern", "(?P<role>x)(?P<verdict>y)"),  # no head group
]


@pytest.mark.parametrize("key,value", BAD_SHAPES)
def test_c9_bad_shape_is_config_bad_shape(key, value):
    with pytest.raises(ToolError) as e:
        validate_config(v3(**{key: value}))
    assert e.value.code == "config_bad_shape"


def test_c9_uncompilable_arch_pattern_is_bad_pattern():
    with pytest.raises(ToolError) as e:
        validate_config(v3(arch_verdict_pattern="(?P<role>x"))
    assert e.value.code == "bad_pattern"


def test_c9_uncompilable_arch_pattern_reaches_arch_settings_as_bad_pattern():
    # validate_config is bypassed on purpose: arch_settings must still refuse it with the same code
    with pytest.raises(ToolError) as e:
        arch_settings(v3(arch_verdict_pattern="(?P<role>x"))
    assert e.value.code == "bad_pattern"


def test_c9_boundaries_are_accepted():
    pat = GROUPS_PAT + "a" * (512 - len(GROUPS_PAT))
    assert len(pat) == 512
    validate_config(v3(
        structure_note_markers=["a" * 64] * 16,
        arch_role_prefixes=["b" * 64] * 16,
        arch_role_suffix="c" * 64,
        arch_verdict_pattern=pat,
    ))


def test_c9_empty_lists_are_accepted():
    validate_config(v3(structure_note_markers=[], arch_role_prefixes=[]))



# ---- C-10: cross rule (in arch_settings, which cli runs early) --------------------------------

def test_c10_custom_grammar_prefixes_without_arch_pattern_is_bad_shape():
    cfg = v3(verdict_pattern=CUSTOM, arch_role_prefixes=["架構"])
    with pytest.raises(ToolError) as e:
        arch_settings(cfg)
    assert e.value.code == "config_bad_shape"
    assert e.value.message == "arch_role_prefixes needs arch_verdict_pattern with a custom verdict_pattern"


def test_c10_builtin_grammar_prefixes_without_arch_pattern_is_valid():
    settings = arch_settings(v3(arch_role_prefixes=["Architecture"]))
    assert settings.prefixes == ("Architecture",)
    assert settings.arch_re is not None


def test_c10_cli_exits_2_on_the_cross_rule(tmp_path, capsys):
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps(v3(verdict_pattern=CUSTOM, arch_role_prefixes=["架構"])))
    snap_path = tmp_path / "snap.json"
    snap_path.write_text(json.dumps({"kind": "taskquality-snapshot", "schema_version": 1, "ticket": TICKET, "prs": []}))
    rc = main(["score", "--snapshot", str(snap_path), "--config", str(cfg_path)])
    err = capsys.readouterr().err
    assert rc == 2
    assert err.startswith("taskquality: error config_bad_shape: arch_role_prefixes needs arch_verdict_pattern")


# ---- C-11: digest ------------------------------------------------------------------------------

def test_c11_new_key_changes_digest_and_removal_restores_it():
    base = v3()
    d_base = calculate_config_digest(base)
    with_key = v3(arch_role_suffix="審查")
    assert calculate_config_digest(with_key) != d_base
    del with_key["arch_role_suffix"]
    assert calculate_config_digest(with_key) == d_base


def test_c11_each_new_key_is_in_the_digest():
    base = calculate_config_digest(v3())
    for key, value in [
        ("structure_note_markers", ["design"]),
        ("arch_role_prefixes", ["Arch"]),
        ("arch_role_suffix", "Review"),
        ("arch_verdict_pattern", ARCH_VERDICT_PATTERN),
    ]:
        assert calculate_config_digest(v3(**{key: value})) != base, key


def test_c11_no_new_keys_digest_is_the_builtin_digest():
    # same literal as tests/test_conventions_lock.py BUILTIN_DIGEST (C-1)
    assert calculate_config_digest(DEFAULT_CONFIG) == "sha256:d6b5df677f7fca58575033f8b81d3118148ed813901555efcd3caa77bda8d785"
    # the same keys with schema_version 3 are a different config (schema_version is a recognized key)
    assert calculate_config_digest(v3()) != calculate_config_digest(DEFAULT_CONFIG)


# ---- C-12: built-in grammar without new keys --------------------------------------------------

def test_c12_builtin_arch_lines_keep_their_results():
    r = line("架構審查：結論：通過（head 7c3e45b）", DEFAULT_CONFIG)
    assert (r["parsed"], r["role"], r["model"], r["verdict_class"], r["counts_as_review"], r["unparsed"]) == (
        True, "架構審查", "", "pass", False, False)
    r2 = line("結構審查：vendor/model-z 結論：通過（head 7c3e45b）", DEFAULT_CONFIG)
    assert (r2["parsed"], r2["role"], r2["model"], r2["verdict_class"]) == (True, "結構審查", "vendor/model-z", "pass")


def test_c12_general_role_still_uses_general_pattern():
    r = line("資料結構審查：vendor/model-x 結論：通過（head 1234567）", DEFAULT_CONFIG)
    assert (r["parsed"], r["role"], r["model"], r["verdict_class"]) == (True, "資料結構審查", "vendor/model-x", "pass")
    r2 = line("資料結構審查：結論：通過（head 1234567）", DEFAULT_CONFIG)
    assert r2["parsed"] is False and r2["unparsed"] is True


def test_c12_explicit_default_values_match_absent_keys():
    explicit = v3(structure_note_markers=["架構", "結構"], arch_role_prefixes=["架構", "結構", "架構師"],
                  arch_role_suffix="審查", arch_verdict_pattern=ARCH_VERDICT_PATTERN)
    lines = [
        "架構審查：結論：通過（head 7c3e45b）",
        "架構審查：vendor/model-z 結論：可以 merge（head 7c3e45b）",
        "架構師審查：結論：要修（head 7c3e45b）",
        "結構審查：vendor/model-z（架構說明） 結論：通過（head 1234567）",
        "資料結構審查：vendor/model-x 結論：通過（head 1234567）",
        "審查：vendor/model-x 結論：要修（head 30b3c96）",
    ]
    for text in lines:
        assert evaluate_review_line(text, explicit) == evaluate_review_line(text, DEFAULT_CONFIG), text


# ---- C-13: built-in grammar with custom wording -----------------------------------------------

def test_c13_custom_prefix_uses_arch_pattern_with_optional_model():
    cfg = v3(arch_role_prefixes=["Architecture"], arch_role_suffix="審查")
    r = line("Architecture審查：結論：通過（head 1234567）", cfg)
    assert (r["parsed"], r["role"], r["model"], r["verdict_class"]) == (True, "Architecture審查", "", "pass")


def test_c13_old_prefix_is_no_longer_an_arch_line():
    cfg = v3(arch_role_prefixes=["Architecture"], arch_role_suffix="審查")
    r = line("架構審查：結論：通過（head 1234567）", cfg)
    assert r["parsed"] is False and r["unparsed"] is True


def test_c13_empty_prefixes_turn_arch_dispatch_off():
    cfg = v3(arch_role_prefixes=[])
    assert line("架構審查：結論：通過（head 1234567）", cfg)["parsed"] is False
    assert line("Architecture審查：結論：通過（head 1234567）", cfg)["parsed"] is False


# ---- C-14: custom grammar keeps architecture review ------------------------------------------

ARCH_KEYS = dict(arch_role_prefixes=["架構", "結構", "架構師"], arch_role_suffix="審查",
                 arch_verdict_pattern=ARCH_VERDICT_PATTERN)


def test_c14_arch_role_uses_arch_pattern_and_others_use_custom():
    cfg = custom_v3(**ARCH_KEYS)
    r = line("架構審查：結論：待定（head 7c3e45b）", cfg)
    assert (r["parsed"], r["role"], r["model"], r["verdict_class"]) == (True, "架構審查", "", "other")
    r2 = line("審查：vendor/m 結論：通過（head 1234567）", cfg)
    assert (r2["parsed"], r2["role"], r2["model"], r2["verdict_class"]) == (True, "審查", "vendor/m", "pass")


def test_c14_custom_grammar_without_keys_has_no_arch_dispatch():
    cfg = custom_v3()
    r = line("架構審查：結論：待定（head 7c3e45b）", cfg)
    assert r["parsed"] is False and r["unparsed"] is True  # custom pattern needs a model; no arch pattern


def test_c14_counting_difference_when_arch_role_is_counted():
    line_text = "架構審查：結論：待定（head 7c3e45b）"
    builtin = v3(review_roles=list(ROLES_WITH_ARCH))
    r_b = line(line_text, builtin)
    assert (r_b["unparsed"], r_b["unrecognized_verdict"], r_b["counts_as_review"]) == (True, True, False)
    r_c = line(line_text, custom_v3(**ARCH_KEYS))
    assert (r_c["counts_as_review"], r_c["verdict_class"], r_c["unparsed"]) == (True, "other", False)


def test_c14_default_roles_do_not_count_arch_lines_in_either_grammar():
    text = "架構審查：結論：待定（head 7c3e45b）"
    expected = dict(parsed=True, verdict_class="other", counts_as_review=False,
                    unparsed=False, unrecognized_verdict=False)
    r_b = line(text, DEFAULT_CONFIG)
    r_c = line(text, custom_v3(review_roles=["審查"], **ARCH_KEYS))
    for r in (r_b, r_c):
        assert {k: r[k] for k in expected} == expected


def test_c14_score_side_counts_for_both_branches():
    text = "架構審查：結論：待定（head 7c3e45b）"
    pr = pr_with(text, merged_at="2030-01-02T05:00:00Z")
    pr["comments"][0]["created_at"] = "2030-01-02T01:00:00Z"
    # built-in grammar with arch role counted: the guard drops it into unparsed, V stays empty
    builtin = extract_verdicts_detailed(pr, None, v3(review_roles=list(ROLES_WITH_ARCH)))
    assert builtin["verdicts"] == []
    assert builtin["unparsed_verdict_lines"] == 1
    assert builtin["unrecognized_verdict_lines"] == 1
    # custom grammar with arch keys: guard off, the line enters V as "other"
    custom = extract_verdicts_detailed(pr, None, custom_v3(**ARCH_KEYS))
    assert [v["verdict"] for v in custom["verdicts"]] == ["other"]
    assert custom["unparsed_verdict_lines"] == 0
    assert custom["unrecognized_verdict_lines"] == 0


def test_c14_extract_resolves_arch_settings_once_per_call(monkeypatch):
    # §4: the loop over comment lines reuses one settings object; per-line resolution would call this per line
    import taskquality.conventions as conventions
    real = conventions.arch_settings
    calls = []

    def counting(config):
        calls.append(1)
        return real(config)

    monkeypatch.setattr(conventions, "arch_settings", counting)
    pr = pr_with(*["審查：vendor/m 結論：通過（head 1234567）"] * 3, merged_at="2030-01-02T05:00:00Z")
    out = extract_verdicts_detailed(pr, None, custom_v3())
    assert len(out["verdicts"]) == 3
    assert len(calls) == 1


# ---- C-15: structure note markers -------------------------------------------------------------

NOTE_LINE = "審查：vendor/model-x（design review） 結論：通過（head 1234567）"
ARCH_NOTE_LINE = "審查：vendor/model-x（架構說明） 結論：通過（head 1234567）"


def test_c15_custom_marker_triggers_and_arch_word_no_longer_does():
    cfg = v3(structure_note_markers=["design"])
    assert line(NOTE_LINE, cfg)["structure_note"] is True
    assert line(ARCH_NOTE_LINE, cfg)["structure_note"] is False


def test_c15_empty_markers_turn_the_rule_off():
    cfg = v3(structure_note_markers=[])
    assert line(NOTE_LINE, cfg)["structure_note"] is False
    assert line(ARCH_NOTE_LINE, cfg)["structure_note"] is False


def test_c15_unset_keeps_default_markers_for_both_grammars():
    assert line(ARCH_NOTE_LINE, DEFAULT_CONFIG)["structure_note"] is True
    # the custom pattern has a note group too, so the default markers apply to it as well
    assert line(ARCH_NOTE_LINE, custom_v3())["structure_note"] is True
    assert line("審查：vendor/m（結構檢查） 結論：通過（head 1234567）", custom_v3())["structure_note"] is True
    assert line("審查：vendor/m（design） 結論：通過（head 1234567）", custom_v3())["structure_note"] is False


def test_c15_rule_does_not_apply_without_a_note_group():
    cfg = v3(verdict_pattern=CUSTOM_NO_NOTE)
    r = line("審查：vendor/m 結論：通過（head 1234567）", cfg)
    assert r["parsed"] is True and r["structure_note"] is False


# ---- C-16: guard stays with the grammar -------------------------------------------------------

def test_c16_custom_grammar_with_arch_keys_does_not_turn_on_the_guard():
    cfg = custom_v3(**ARCH_KEYS)
    assert line("架構審查：結論：待定（head 7c3e45b）", cfg)["counts_as_review"] is True


def test_c16_builtin_grammar_with_arch_keys_keeps_the_guard():
    cfg = v3(review_roles=list(ROLES_WITH_ARCH), arch_role_prefixes=["架構", "結構", "架構師"],
             arch_verdict_pattern=ARCH_VERDICT_PATTERN)
    r = line("架構審查：結論：待定（head 7c3e45b）", cfg)
    assert (r["unrecognized_verdict"], r["counts_as_review"]) == (True, False)


# ---- C-17: suffix ------------------------------------------------------------------------------

REVIEW_KEYS = dict(arch_role_prefixes=["Arch"], arch_role_suffix="Review", arch_verdict_pattern=REVIEW_ARCH)


def test_c17_custom_suffix_marks_arch_role():
    r = line("ArchReview：結論：通過（head 7c3e45b）", v3(verdict_pattern=CUSTOM, **REVIEW_KEYS))
    assert (r["parsed"], r["role"], r["verdict_class"]) == (True, "ArchReview", "pass")


def test_c17_suffix_is_escaped_as_a_literal():
    # suffix "R+" is a literal here; unescaped it would be "one or more R" and miss "ArchR+："
    cfg = v3(verdict_pattern=CUSTOM, arch_role_prefixes=["Arch"], arch_role_suffix="R+",
             arch_verdict_pattern=REVIEW_ARCH.replace("Review", "R\\+"))
    assert line("ArchR+：結論：通過（head 7c3e45b）", cfg)["parsed"] is True
    # unescaped, "ArchRR：" would be a match for R+; with re.escape it is not an arch line
    assert line("ArchRR：結論：通過（head 7c3e45b）", cfg)["parsed"] is False


# ---- C-18: taskquality defaults ----------------------------------------------------------------

def test_c18_defaults_output_has_no_new_keys_and_schema_1():
    out = subprocess.run([sys.executable, "-m", "taskquality.cli", "defaults"], capture_output=True, text=True)
    cfg = json.loads(out.stdout)
    assert out.returncode == 0
    assert cfg["schema_version"] == 1
    for key in ("structure_note_markers", "arch_role_prefixes", "arch_role_suffix", "arch_verdict_pattern"):
        assert key not in cfg
