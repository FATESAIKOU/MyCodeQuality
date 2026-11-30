"""Locks for current behavior: conventions tables (C-P1, C-P2) and config digest constants (C-P7).

These tests do not change program behavior. They pin what the code does today,
so an accidental change to the built-in config, the digest, or the matching rules fails here.
"""

import copy
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from taskquality.conventions import DEFAULT_CONFIG, evaluate_review_line, extract_verdicts_detailed, match_ticket_ref

SNAPSHOT = {
    "kind": "taskquality-snapshot",
    "schema_version": 1,
    "ticket": "acme/widgets#11",
    "prs": [],
}

BUILTIN_DIGEST = "sha256:d6b5df677f7fca58575033f8b81d3118148ed813901555efcd3caa77bda8d785"
DEFAULTS_STDOUT_SHA256 = "a2a2bde50768a4e9a18976989f344b28173d15e12581cd87f2f7971a071496ae"
V1_CI_WORKFLOWS_DIGEST = "sha256:f447eaaf0b8abc1d47e362c1f493e2a65b381f4b66d95d219426cfefb6df458a"


def run_tq(*args):
    return subprocess.run(
        [sys.executable, "-m", "taskquality.cli", *args],
        capture_output=True,
        text=True,
    )


# C-P1: review line convention, one row of the §1 table in docs/periodic.md per case.
# Each row: (line, parsed, role, verdict class counted in 審查; None = not counted).
# "recognized" is `parsed` from evaluate_review_line (pattern shape match alone is not enough, M-2).
C_P1_ROWS = [
    ("審查：vendor/model-x 結論：可以 merge（head 4cac21d）", True, "審查", "pass"),
    ("審查：vendor/model-x（pipe a, high） 結論：可以 merge（head 1234567）", True, "審查", "pass"),
    ("審查：vendor/model-x(結構) 結論：通過（head 1234567）", True, "審查", "pass"),
    ("審查：vendor/model-x 結論：要修（head 30b3c96）", True, "審查", "fail"),
    ("審查：vendor/model-y 結論：要退回（head 30b3c96a1b2c3d4e5f60718293a4b5c6d7e8f901）", True, "審查", "fail"),
    ("審查：vendor/model-x 結論：要修（head 30b3c96） 高 1、中 3，報告見 REPORT-12-review.md", True, "審查", "fail"),
    ("審查：vendor/model-x 結論：可以 merge （head 4cac21d）", True, "審查", "pass"),
    ("結構審查：vendor/model-z 結論：通過（head 7c3e45b）", True, "結構審查", None),
    ("審查:vendor/model-x 結論：可以 merge（head 4cac21d）", False, None, None),
    ("審查：vendor/model-x結論：可以 merge（head 4cac21d）", False, None, None),
    ("審查：vendor/model-x　結論：可以 merge（head 4cac21d）", False, None, None),
    ("審查：vendor/model-x 結論：可以 merge(head 4cac21d)", False, None, None),
    ("審查：vendor/model-x 結論：可以 merge（head 4CAC21D）", False, None, None),
    ("審查：vendor/model-x 結論：可以 merge（head 4cac21）", False, None, None),
    ("審查：vendor/model-x 結論：可以 merge（head: 4cac21d）", False, None, None),
    ("審查：vendor/model-x 結論：可以 merge（head 4cac21d；無高）", True, "審查", "pass"),
    ("審查：vendor/model-x 結論：可以 merge（無阻擋項）（head 4cac21d）", True, "審查", "pass"),
    ("審查：vendor/model-x 結論：要修（輕）（head e786beb）", True, "審查", "fail"),
    ("審查：vendor/Model X (Medium) 結論：可以 merge（head 8521f31）", True, "審查", "pass"),
    ("審查（第一輪）：vendor/model-x 結論：要修（head 9a05dc4）", False, None, None),
    ("**審查**：vendor/model-x 結論：可以 merge（head 4cac21d）", False, None, None),
    (" 審查：vendor/model-x 結論：可以 merge（head 4cac21d）", False, None, None),
    ("審查：vendor/model-y 結論：可以 merge", False, None, None),
    ("審查：vendor/model-x 結論：可以merge（head 4cac21d）", False, None, None),
    ("審查：vendor/model-x 結論：可以（head 4cac21d）", False, None, None),
    # Added last (not in the middle) so the row-NN ids of the rows above keep matching docs/periodic.md §1.
    ("架構審查：結論：核准（head 7c3e45b）", True, "架構審查", None),
]


@pytest.mark.parametrize("row", C_P1_ROWS, ids=[f"row-{i + 1:02d}" for i in range(len(C_P1_ROWS))])
def test_C_P1_review_line_table(row):
    line, recognized, role, verdict = row
    r = evaluate_review_line(line, DEFAULT_CONFIG)
    assert r["parsed"] is recognized, line
    if recognized:
        assert r["role"] == role, line

    pr = {
        "id": "acme/widgets#21",
        "comments": [{"id": 1, "created_at": "2030-01-02T04:00:00Z", "first_line": line}],
    }
    info = extract_verdicts_detailed(pr, None, DEFAULT_CONFIG)
    verdicts = info["verdicts"]
    if verdict is None:
        assert verdicts == [], line
    else:
        assert [(v["role"], v["verdict"]) for v in verdicts] == [(role, verdict)], line


VECTORS_FILE = Path(__file__).resolve().parent / "vectors" / "review_lines.json"

def test_C_P1_rows_agree_with_vectors():
    vectors = {v["line"]: v for v in json.loads(VECTORS_FILE.read_text(encoding="utf-8"))["vectors"]}
    for line, recognized, role, verdict in C_P1_ROWS:
        assert line in vectors, line
        v = vectors[line]
        assert v["parsed"] is recognized, line
        if recognized:
            assert v["role"] == role, line
        counted = v["verdict_class"] if v["counts_as_review"] else None
        assert counted == verdict, line


def _docs_c_p1_lines():
    """Literal line (backticked, first column) of each data row in the table under `## 1.`."""
    lines = DOCS_PERIODIC.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("## 1."))
    rows = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            rows.append(line)
    return [re.match(r"\| `(.+?)`", row).group(1) for row in rows[2:]]


def test_C_P1_rows_match_docs_table_lines():
    assert [line for line, *_ in C_P1_ROWS] == _docs_c_p1_lines()


# C-P2: §2 table in docs/periodic.md, one row per case. Ticket is acme/widgets#310, PR is in acme/widgets.
C_P2_ROWS = [
    (["Closes #310", "closes #310", "CLOSES: #310", "Fixes #310", "Resolves #310", "Refs #310", "ref #310"], True),
    (["Closes acme/widgets#310", "Closes acme/Widgets#310"], True),
    (["Refs https://github.com/acme/widgets/issues/310"], True),
    (["本單 Refs #310。", "修正closes #310"], True),
    (["Closes #222, closes #310"], True),
    (["Closes #222, #310"], False),
    (["Closes:#310", "Refs#310"], False),
    # row-08 現行結果：全形冒號後面有沒有空白，都不算（False）
    (["Closes：#310", "Closes： #310"], False),
    (["（#310 調查；#222）", "(#310, #222)", "feat(#310): add cache"], False),
    (["#310", "See #310", "Part of #310", "Related: #310", "Implements #310", "關閉 #310"], False),
    (["Closes https://github.com/acme/widgets/pull/310"], False),
    (["Refs other/repo#310"], False),
]


def _c_p2_match(body, title=""):
    return match_ticket_ref(
        title=title,
        body=body,
        pr_repo="acme/widgets",
        ticket="acme/widgets#310",
        keywords=DEFAULT_CONFIG["ticket_ref_keywords"],
    )


@pytest.mark.parametrize(
    "bodies, expected",
    C_P2_ROWS,
    ids=[f"row-{i + 1:02d}" for i in range(len(C_P2_ROWS))],
)
def test_C_P2_ticket_ref_table(bodies, expected):
    for body in bodies:
        assert _c_p2_match(body) is expected, body


def test_C_P2_ticket_ref_in_title_only():
    assert _c_p2_match(body="", title="Add cache (closes #310)") is True


DOCS_PERIODIC = Path(__file__).resolve().parent.parent / "docs" / "periodic.md"


def _docs_table_markers(section):
    """Marker (✅ ❌ ⚠ or "") of each data row in the table under `## <section>`."""
    lines = DOCS_PERIODIC.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"## {section}"))
    rows = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            rows.append(line)
    markers = []
    for row in rows[2:]:  # skip header and |---| separator
        result = row.strip().strip("|").split("|")[1]
        found = re.search("[✅❌⚠]", result)
        markers.append(found.group(0) if found else "")
    return markers


def _c_p1_expected_marker(recognized, verdict):
    if not recognized:
        return "❌"
    if verdict == "other":
        return "⚠"
    if verdict is None:
        return ""
    return "✅"


def test_docs_tables_match_test_rows():
    c_p1 = _docs_table_markers("1.")
    assert len(c_p1) == len(C_P1_ROWS)
    assert c_p1 == [_c_p1_expected_marker(rec, verdict) for _, rec, _, verdict in C_P1_ROWS]
    c_p2 = _docs_table_markers("2.")
    assert len(c_p2) == len(C_P2_ROWS)
    assert c_p2 == ["✅" if expected else "❌" for _, expected in C_P2_ROWS]


# C-P7: config digest and built-in defaults are locked to literal values.
def test_C_P7_builtin_config_digest_literal(tmp_path):
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps(SNAPSHOT))

    r = run_tq("score", "--snapshot", str(snap), "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["config_digest"] == BUILTIN_DIGEST


def test_C_P7_defaults_stdout_bytes_literal():
    r = subprocess.run(
        [sys.executable, "-m", "taskquality.cli", "defaults"],
        capture_output=True,
    )
    assert r.returncode == 0, r.stderr
    assert hashlib.sha256(r.stdout).hexdigest() == DEFAULTS_STDOUT_SHA256


def test_C_P7_digest_algorithm_v1_ci_workflows(tmp_path):
    defaults = json.loads(run_tq("defaults").stdout)
    cfg = copy.deepcopy(defaults)
    cfg["ci_workflows"] = ["ci"]
    p_cfg = tmp_path / "config.json"
    p_cfg.write_text(json.dumps(cfg))
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps(SNAPSHOT))

    r = run_tq("score", "--snapshot", str(snap), "--config", str(p_cfg), "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["config_digest"] == V1_CI_WORKFLOWS_DIGEST


def test_C_P7_digest_ignores_unrecognized_key(tmp_path):
    defaults = json.loads(run_tq("defaults").stdout)
    cfg = copy.deepcopy(defaults)
    cfg["ci_workflows"] = ["ci"]
    cfg["x_unknown"] = 1
    p_cfg = tmp_path / "config.json"
    p_cfg.write_text(json.dumps(cfg))
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps(SNAPSHOT))

    r = run_tq("score", "--snapshot", str(snap), "--config", str(p_cfg), "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["config_digest"] == V1_CI_WORKFLOWS_DIGEST
