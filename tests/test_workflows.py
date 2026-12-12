"""C-P10 and C-P12: static checks on the two reusable workflows.

YAML is parsed with PyYAML, so structure is checked on the parsed document, not by matching text.
PyYAML reads the bare key `on` as the boolean True (YAML 1.1), so the trigger block is looked up as True.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
CODE = WORKFLOWS / "code-quality-report.yml"
TASK = WORKFLOWS / "task-quality-report.yml"
CI = WORKFLOWS / "ci.yml"

READS = {"contents": "read", "issues": "read", "pull-requests": "read", "actions": "read"}
PERMISSIONS = {CODE: {"contents": "read"}, TASK: READS}
USES_RE = re.compile(r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)@([0-9a-f]{40})")
FAILURE_SWALLOWED_RE = re.compile(r"\|\|\s*(true|:|exit\s+0)\b")


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def trigger(doc):
    return doc[True] if True in doc else doc["on"]


def steps_of(doc):
    for job_name, job in doc["jobs"].items():
        for step in job.get("steps", []):
            yield job_name, step


def runs_of(doc):
    return [step["run"] for _, step in steps_of(doc) if "run" in step]


def keys_named(node, name):
    """Every mapping key called `name` anywhere in the document."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == name:
                yield k
            yield from keys_named(v, name)
    elif isinstance(node, list):
        for item in node:
            yield from keys_named(item, name)


@pytest.fixture(params=[CODE, TASK], ids=["code", "task"])
def wf(request):
    return request.param, load(request.param)


# --- C-P10 ------------------------------------------------------------------------


def test_c_p10_only_workflow_call_trigger(wf):
    path, doc = wf
    assert set(trigger(doc)) == {"workflow_call"}


def test_c_p10_permissions_are_exactly_the_design_set(wf):
    path, doc = wf
    assert doc["permissions"] == PERMISSIONS[path]
    for job_name, job in doc["jobs"].items():
        for perm, level in job.get("permissions", {}).items():
            assert level == "read", f"{job_name} grants {perm}: {level}"
            assert perm in PERMISSIONS[path], f"{job_name} grants {perm}, not in the design set"


def test_c_p10_no_secrets(wf):
    path, doc = wf
    assert list(keys_named(doc, "secrets")) == []
    assert "secrets" not in trigger(doc)["workflow_call"]


def test_c_p10_qmetrics_ref_required_without_default(wf):
    path, doc = wf
    spec = trigger(doc)["workflow_call"]["inputs"]["qmetrics-ref"]
    assert spec["required"] is True
    assert "default" not in spec


def test_c_p10_run_strings_have_no_expressions(wf):
    path, doc = wf
    for run in runs_of(doc):
        assert "${{" not in run, run


def test_c_p10_every_uses_is_pinned_to_a_full_sha_with_version_comment(wf):
    path, doc = wf
    text_lines = path.read_text(encoding="utf-8").splitlines()
    uses = [step["uses"] for _, step in steps_of(doc) if "uses" in step]
    assert uses, "expected at least one action"
    for ref in uses:
        assert USES_RE.fullmatch(ref), ref
    for line in text_lines:
        if re.search(r"^\s*-?\s*uses:", line):
            assert re.search(r"#\s*v\d", line), f"no version comment: {line.strip()}"


def test_c_p10_checkout_never_persists_credentials(wf):
    path, doc = wf
    for _, step in steps_of(doc):
        if step.get("uses", "").startswith("actions/checkout@"):
            assert step["with"]["persist-credentials"] is False


def test_c_p10_task_ticket_job_matrix_and_concurrency():
    doc = load(TASK)
    job = doc["jobs"]["ticket"]
    assert job["strategy"]["matrix"]["ticket"] == "${{ fromJSON(needs.select.outputs.tickets) }}"
    assert job["strategy"]["max-parallel"] == 1
    assert job["strategy"]["fail-fast"] is False
    assert "matrix.ticket" in job["concurrency"]["group"]
    assert job["concurrency"]["cancel-in-progress"] is False
    assert "if" in job and "count" in job["if"]


def test_c_p10_fetch_passes_search_repo_from_github_repository():
    doc = load(TASK)
    fetch_runs = [run for run in runs_of(doc) if "taskquality fetch" in run]
    assert len(fetch_runs) == 1
    assert '--search-repo "$GITHUB_REPOSITORY"' in fetch_runs[0]


def test_c_p10_select_job_runs_mcq_report_select():
    doc = load(TASK)
    assert any("mcq-report select" in run for run in runs_of(doc))


def test_c_p10_closed_check_gates_every_later_step():
    steps = load(TASK)["jobs"]["ticket"]["steps"]
    assert steps[0]["id"] == "closed"
    gate = "steps.closed.outputs.closed == 'true'"
    for step in steps[1:]:
        cond = str(step.get("if", ""))
        assert gate in cond and "success()" in cond, step["name"]


def test_c_p10_closed_check_warns_and_skips_without_failing():
    run = load(TASK)["jobs"]["ticket"]["steps"][0]["run"]
    assert "COMPLETED" in run
    assert "::warning::" in run
    assert 'echo "closed=false" >> "$GITHUB_OUTPUT"' in run
    assert "exit" not in run


def test_c_p10_ci_runs_actionlint_on_both_workflows():
    text = CI.read_text(encoding="utf-8")
    assert "ACTIONLINT_SHA256" in text
    assert "sha256sum -c" in text
    assert "actionlint .github/workflows/code-quality-report.yml .github/workflows/quality.yml .github/workflows/task-quality-report.yml" in text


# --- C-P12 ------------------------------------------------------------------------


def test_c_p12_every_run_fails_on_error(wf):
    path, doc = wf
    for run in runs_of(doc):
        assert run.lstrip().startswith("set -euo pipefail"), run.splitlines()[0]
        assert not FAILURE_SWALLOWED_RE.search(run), run


def test_c_p12_no_continue_on_error_anywhere(wf):
    path, doc = wf
    assert list(keys_named(doc, "continue-on-error")) == []


# --- PR-P4 review fixes: supply chain, wiring and the ci.yml checksum step -----------

ALLOWED_OWNERS = {"actions"}
# The three SHAs this PR uses (they are the v4.2.2, v5.6.0 and v4.6.2 tags). Changing one means changing this table too.
PINNED = {
    "actions/checkout": "11bd71901bbe5b1630ceea73d27597364c9af683",
    "actions/setup-python": "a26af69be951a213d495a4c3e4e4022e16d87065",
    "actions/upload-artifact": "ea165f8d65b6e75b540449e92b4886f43607fa02",
}
PIP_PREFIX = 'python -m pip install "git+https://github.com/FATESAIKOU/MyCodeQuality.git@'
ACTIONLINT_PIN = {
    "ACTIONLINT_VERSION": "1.7.12",
    "ACTIONLINT_SHA256": "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8",
}
UPLOAD_JOB = {CODE: "code", TASK: "ticket"}
UPLOAD_PATH = {CODE: "${{ runner.temp }}/mcq-out", TASK: "${{ runner.temp }}/mcq-task"}


def step_named(doc, job, name):
    matches = [s for s in doc["jobs"][job]["steps"] if s.get("name") == name]
    assert len(matches) == 1, name
    return matches[0]


def stripped_lines(text):
    return [line.strip() for line in text.splitlines()]


def test_m2_pip_install_url_starts_with_the_fixed_repo(wf):
    path, doc = wf
    installs = [run for run in runs_of(doc) if "pip install" in run]
    assert installs
    for run in installs:
        command = next(line for line in stripped_lines(run) if "pip install" in line)
        assert command.startswith(PIP_PREFIX), command


def test_m2_every_uses_is_an_allowed_owner_at_its_pinned_sha(wf):
    path, doc = wf
    for _, step in steps_of(doc):
        if "uses" not in step:
            continue
        owner, repo, sha = USES_RE.fullmatch(step["uses"]).groups()
        assert owner in ALLOWED_OWNERS, step["uses"]
        assert PINNED.get(f"{owner}/{repo}") == sha, step["uses"]


def test_m2_setup_python_follows_the_python_version_input(wf):
    path, doc = wf
    for _, step in steps_of(doc):
        if step.get("uses", "").startswith("actions/setup-python@"):
            assert step["with"]["python-version"] == "${{ inputs.python-version }}"


def test_m2_no_secret_expressions_anywhere_in_the_file(wf):
    path, doc = wf
    assert "secrets." not in path.read_text(encoding="utf-8")


def test_m2_upload_name_path_retention_and_overwrite_are_wired(wf):
    path, doc = wf
    up = step_named(doc, UPLOAD_JOB[path], "Upload artifact")["with"]
    assert up["name"] == "${{ steps.name.outputs.name }}"
    assert up["path"] == UPLOAD_PATH[path]
    assert up["if-no-files-found"] == "error"
    assert up["retention-days"] == "${{ inputs.retention-days }}"
    assert up["overwrite"] is True


def test_m2_code_checkout_honours_the_rev_input():
    checkout = load(CODE)["jobs"]["code"]["steps"][0]
    assert checkout["with"]["ref"] == "${{ inputs.rev != '' && inputs.rev || github.sha }}"


def test_m2_ticket_job_if_is_exactly_the_empty_matrix_guard():
    assert load(TASK)["jobs"]["ticket"]["if"] == "needs.select.outputs.count != '0'"


def test_m2_name_step_takes_closed_at_from_check_closed():
    env = step_named(load(TASK), "ticket", "Name")["env"]
    assert env["CLOSED_AT"] == "${{ steps.closed.outputs.closed_at }}"


def test_m2_index_passes_search_repo_from_github_repository():
    run = step_named(load(TASK), "ticket", "Index")["run"]
    assert '--search-repo "$GITHUB_REPOSITORY"' in run


def test_m2_check_closed_only_marks_completed_tickets_closed():
    lines = stripped_lines(step_named(load(TASK), "ticket", "Check closed")["run"])
    assert 'if [ -z "$closed_at" ] || [ "$state" != "COMPLETED" ]; then' in lines
    assert 'echo "closed=true" >> "$GITHUB_OUTPUT"' in lines


def test_l2_check_closed_asks_gh_once():
    run = step_named(load(TASK), "ticket", "Check closed")["run"]
    assert run.count("gh issue view") == 1
    assert "--json closedAt,stateReason" in run


def test_l1_gh_token_is_only_on_the_steps_that_call_gh():
    doc = load(TASK)
    for job_name, job in doc["jobs"].items():
        assert "GH_TOKEN" not in job.get("env", {}), job_name
    gh_steps = {"Select tickets", "Check closed", "Fetch snapshot"}
    for _, step in steps_of(doc):
        assert ("GH_TOKEN" in step.get("env", {})) == (step.get("name") in gh_steps), step.get("name")


def test_l3_config_checkout_names_exactly_one_file():
    with_ = step_named(load(TASK), "ticket", "Checkout config")["with"]
    assert with_["sparse-checkout-cone-mode"] is False
    assert with_["sparse-checkout"] == "/${{ inputs.config }}"


def test_l7_config_path_must_be_repo_relative():
    lines = stripped_lines(step_named(load(TASK), "ticket", "Score and copy config")["run"])
    assert 'case "$CONFIG" in' in lines
    assert any(line.startswith("/*|..|../*|*/..|*/../*)") for line in lines)


def test_m2_actionlint_version_and_checksum_are_literal_in_ci():
    steps = [s for s in load(CI)["jobs"]["test"]["steps"] if s.get("name", "").startswith("Install actionlint")]
    assert len(steps) == 1
    assert steps[0]["env"] == ACTIONLINT_PIN
    verify = [line for line in stripped_lines(steps[0]["run"]) if "sha256sum -c" in line]
    assert verify == ['echo "${ACTIONLINT_SHA256}  ${archive}" | sha256sum -c -']


def test_m2_ci_lint_step_runs_actionlint_and_nothing_else():
    step = step_named(load(CI), "test", "Lint periodic-report workflows")
    assert step["run"] == "actionlint .github/workflows/code-quality-report.yml .github/workflows/quality.yml .github/workflows/task-quality-report.yml"


# --- runs-on input (#48) -----------------------------------------------------------

RUNS_ON_EXPR = "${{ startsWith(inputs.runs-on, '[') && fromJSON(inputs.runs-on) || inputs.runs-on }}"


@pytest.mark.parametrize("path", [CODE, TASK], ids=["code", "task"])
def test_runs_on_input_is_a_string_defaulting_to_ubuntu_latest(path):
    spec = trigger(load(path))["workflow_call"]["inputs"]["runs-on"]
    assert spec["type"] == "string"
    assert spec["default"] == "ubuntu-latest"


def test_runs_on_every_job_uses_the_exact_expression(wf):
    path, doc = wf
    for job_name, job in doc["jobs"].items():
        assert job["runs-on"] == RUNS_ON_EXPR, job_name


def strings_with_path(node, where=()):
    """Every string in the document (values and mapping keys) with its path from the root."""
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(k, str):
                yield where + (k,), k
            yield from strings_with_path(v, where + (k,))
    elif isinstance(node, list):
        for i, item in enumerate(node):
            yield from strings_with_path(item, where + (i,))
    elif isinstance(node, str):
        yield where, node


def test_runs_on_input_is_only_used_in_runs_on_fields(wf):
    path, doc = wf
    hits = [(where, s) for where, s in strings_with_path(doc) if "inputs.runs-on" in s]
    assert hits
    for where, s in hits:
        assert len(where) == 3 and where[0] == "jobs" and where[2] == "runs-on", (where, s)


# --- #138 author gate: the MCQ template and the periodic.md example must agree --------

TEMPLATE = WORKFLOWS / "quality-report.yml"
PERIODIC = ROOT / "docs" / "periodic.md"
GATE_ROLES = ["OWNER", "MEMBER", "COLLABORATOR", "CONTRIBUTOR"]
GATE_TEXT = "contains(fromJSON('[\"OWNER\",\"MEMBER\",\"COLLABORATOR\",\"CONTRIBUTOR\"]'), github.event.issue.author_association)"
AUTHOR_GATE_RE = re.compile(r"contains\(fromJSON\('(\[[^']*\])'\), ([A-Za-z0-9_.]+)\)")


def author_gate(expr):
    """(roles, association expression) of the author gate in one `if:` string; None when there is no gate."""
    match = AUTHOR_GATE_RE.search(expr)
    if match is None:
        return None
    return json.loads(match.group(1)), match.group(2)


def periodic_example():
    """The synthetic caller workflow in docs/periodic.md (the first yaml block after its heading)."""
    section = PERIODIC.read_text(encoding="utf-8").split("### 呼叫端範例（合成）", 1)[1]
    return yaml.safe_load(re.search(r"```yaml\n(.*?)```", section, re.S).group(1))


def test_i138_template_task_if_gates_issue_authors_with_four_roles():
    expr = load(TEMPLATE)["jobs"]["task"]["if"]
    assert "github.event_name == 'issues' && " in expr
    assert author_gate(expr) == (GATE_ROLES, "github.event.issue.author_association")


def test_i138_periodic_example_task_if_has_the_same_gate_as_the_template():
    example = periodic_example()["jobs"]["task"]["if"]
    template = load(TEMPLATE)["jobs"]["task"]["if"]
    assert "github.event_name == 'issues' && " in example
    assert GATE_TEXT in example and GATE_TEXT in template
    assert author_gate(example) is not None
    assert author_gate(example) == author_gate(template)


# --- #141 PR-W: quality.yml joins the reusable-entry contract (C-1..C-7, C-11) -------------

QUALITY = WORKFLOWS / "quality.yml"
KNOWN_ENTRIES = {CODE, TASK, QUALITY}
QUALITY_ALLOW_DEFAULT = "quality:arch-ok"
GATE_IF = "${{ inputs.fail-on == 'q1' && github.event_name == 'pull_request' }}"


def is_entry(doc):
    trig = trigger(doc)
    return isinstance(trig, dict) and "workflow_call" in trig


def entries_in(folder):
    """Every workflow file in `folder` that is a reusable entry (has a workflow_call trigger)."""
    paths = sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])
    return [p for p in paths if is_entry(load(p))]


ENTRIES = entries_in(WORKFLOWS)


# Each clause maps (path, parsed doc) to a list of failure messages; an empty list means it passes.

def c1(path, doc):
    spec = trigger(doc)["workflow_call"]["inputs"].get("qmetrics-ref", {})
    if spec.get("required") is not True or "default" in spec:
        return ["C-1 qmetrics-ref must be required: true with no default"]
    return []


def c2(path, doc):
    out = []
    spec = trigger(doc)["workflow_call"]["inputs"].get("runs-on", {})
    if spec.get("type") != "string" or spec.get("default") != "ubuntu-latest":
        out.append("C-2 runs-on input must be a string defaulting to ubuntu-latest")
    for job_name, job in doc["jobs"].items():
        if job.get("runs-on") != RUNS_ON_EXPR:
            out.append(f"C-2 job {job_name} runs-on is not RUNS_ON_EXPR")
    for where, s in strings_with_path(doc):
        if "inputs.runs-on" in s and not (len(where) == 3 and where[0] == "jobs" and where[2] == "runs-on"):
            out.append(f"C-2 inputs.runs-on used outside jobs.*.runs-on at {where}")
    return out


def c3(path, doc):
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if re.search(r"^\s*-?\s*uses:", line) and not re.search(r"#\s*v\d", line):
            out.append(f"C-3 no version comment: {line.strip()}")
    for _, step in steps_of(doc):
        if "uses" not in step:
            continue
        match = USES_RE.fullmatch(step["uses"])
        if match is None:
            out.append(f"C-3 not a full commit SHA: {step['uses']}")
            continue
        owner, repo, sha = match.groups()
        if owner not in ALLOWED_OWNERS or PINNED.get(f"{owner}/{repo}") != sha:
            out.append(f"C-3 {step['uses']} is not the PINNED SHA")
        if step["uses"].startswith("actions/checkout@") and step.get("with", {}).get("persist-credentials") is not False:
            out.append("C-3 checkout must set persist-credentials: false")
    return out


def c4(path, doc):
    out = []
    for job_name, step in steps_of(doc):
        run = step.get("run")
        if run is None:
            continue
        if not run.lstrip().startswith("set -euo pipefail"):
            out.append(f"C-4 {job_name}/{step.get('name')}: run does not start with set -euo pipefail")
        if "${{" in run:
            out.append(f"C-4 {job_name}/{step.get('name')}: run contains an expression")
        if FAILURE_SWALLOWED_RE.search(run):
            out.append(f"C-4 {job_name}/{step.get('name')}: run swallows a failure")
    if list(keys_named(doc, "continue-on-error")):
        out.append("C-4 continue-on-error is not allowed")
    return out


CLAUSES = {"C-1": c1, "C-2": c2, "C-3": c3, "C-4": c4}


@pytest.mark.parametrize("clause", sorted(CLAUSES))
@pytest.mark.parametrize("path", ENTRIES, ids=lambda p: p.name)
def test_c5_entry_passes_c1_to_c4(path, clause):
    assert CLAUSES[clause](path, load(path)) == []


@pytest.mark.parametrize("path", ENTRIES, ids=lambda p: p.name)
def test_c5_entry_only_workflow_call_trigger_and_no_secrets(path):
    doc = load(path)
    assert set(trigger(doc)) == {"workflow_call"}
    assert list(keys_named(doc, "secrets")) == []
    assert "secrets" not in (trigger(doc)["workflow_call"] or {})


@pytest.mark.parametrize("path", ENTRIES, ids=lambda p: p.name)
def test_c5_entry_permissions_read_only_and_jobs_not_wider_than_top_level(path):
    doc = load(path)
    assert doc["permissions"], "top-level permissions missing"
    assert set(doc["permissions"].values()) == {"read"}
    for job_name, job in doc["jobs"].items():
        for perm, level in job.get("permissions", {}).items():
            assert level == "read", f"{job_name} grants {perm}: {level}"
            assert perm in doc["permissions"], f"{job_name} grants {perm}, not granted at top level"


@pytest.mark.parametrize("path", ENTRIES, ids=lambda p: p.name)
def test_c5_entry_pip_install_url_starts_with_the_fixed_repo(path):
    installs = [run for run in runs_of(load(path)) if "pip install" in run]
    assert installs
    for run in installs:
        command = next(line for line in stripped_lines(run) if "pip install" in line)
        assert command.startswith(PIP_PREFIX), command


def test_c5b_discovery_finds_every_known_entry_and_no_other_trigger():
    assert KNOWN_ENTRIES <= set(ENTRIES)
    assert CI not in ENTRIES
    assert WORKFLOWS / "quality-report.yml" not in ENTRIES


SYNTHETIC_GOOD = """\
on:
  workflow_call:
    inputs:
      qmetrics-ref:
        type: string
        required: true
      runs-on:
        type: string
        default: ubuntu-latest
permissions:
  contents: read
jobs:
  j:
    runs-on: ${{ startsWith(inputs.runs-on, '[') && fromJSON(inputs.runs-on) || inputs.runs-on }}
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          persist-credentials: false
      - run: |
          set -euo pipefail
          echo ok
"""

SYNTHETIC_BAD = """\
on:
  workflow_call:
    inputs:
      qmetrics-ref:
        type: string
        default: main
permissions:
  contents: read
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - run: echo hi
"""


def test_c5_discovery_and_judgement_on_synthetic_entries(tmp_path):
    good = tmp_path / "good.yml"
    bad = tmp_path / "bad.yml"
    plain = tmp_path / "plain.yml"
    good.write_text(SYNTHETIC_GOOD, encoding="utf-8")
    bad.write_text(SYNTHETIC_BAD, encoding="utf-8")
    plain.write_text("on:\n  push:\n    branches: [main]\njobs: {}\n", encoding="utf-8")

    assert entries_in(tmp_path) == [bad, good]
    assert all(CLAUSES[c](good, load(good)) == [] for c in CLAUSES)
    failures = {c: CLAUSES[c](bad, load(bad)) for c in CLAUSES}
    assert failures["C-1"] and failures["C-2"] and failures["C-3"] and failures["C-4"]


def test_c7_ci_actionlint_lists_every_entry():
    line = step_named(load(CI), "test", "Lint periodic-report workflows")["run"]
    listed = set(line.split()[1:])
    assert {f".github/workflows/{p.name}" for p in ENTRIES} <= listed


def gate_step(doc):
    return step_named(doc, "qmetrics", "Gate (Q1)")


def test_c6_quality_inputs_are_exactly_the_designed_set():
    # design 141 section 4.4: a new or renamed input is an interface change and must be deliberate
    inputs = trigger(load(QUALITY))["workflow_call"]["inputs"]
    assert set(inputs) == {"python-version", "src", "tests", "qmetrics-ref", "fail-on", "allow-label", "runs-on"}


def test_c6_allow_label_input_is_a_string_defaulting_to_quality_arch_ok():
    spec = trigger(load(QUALITY))["workflow_call"]["inputs"]["allow-label"]
    assert spec["type"] == "string"
    assert spec["default"] == QUALITY_ALLOW_DEFAULT


def test_c6_gate_step_condition_and_env_come_from_the_input():
    step = gate_step(load(QUALITY))
    assert step["if"] == GATE_IF
    assert step["env"]["ALLOW_LABEL"] == "${{ inputs.allow-label }}"


def test_c6_allow_label_flag_only_in_the_non_default_branch():
    run = gate_step(load(QUALITY))["run"]
    gate_lines = [line for line in stripped_lines(run) if line.startswith("qmetrics gate")]
    assert len(gate_lines) == 1
    assert "--allow-label" not in gate_lines[0]
    flagged = [line for line in stripped_lines(run) if "--allow-label" in line]
    assert len(flagged) == 1 and flagged[0].startswith('if [ "$ALLOW_LABEL" != ')
    literal = re.search(r'if \[ "\$ALLOW_LABEL" != "([^"]*)" \]', flagged[0]).group(1)
    assert literal == trigger(load(QUALITY))["workflow_call"]["inputs"]["allow-label"]["default"]
    assert literal == QUALITY_ALLOW_DEFAULT


def run_gate_step(tmp_path, allow_label):
    """Run the Gate step's shell with a fake qmetrics on PATH that records its argv, one bracketed argument per line."""
    fake_dir = tmp_path / "bin"
    fake_dir.mkdir()
    fake = fake_dir / "qmetrics"
    fake.write_text('#!/bin/bash\nfor a in "$@"; do printf \'[%s]\\n\' "$a"; done > "$ARGV_OUT"\n', encoding="utf-8")
    fake.chmod(0o755)
    out = tmp_path / "argv.txt"
    env = {
        "PATH": f"{fake_dir}{os.pathsep}{os.environ['PATH']}",
        "ARGV_OUT": str(out),
        "LABELS": '["quality:arch-ok"]',
        "ALLOW_LABEL": allow_label,
    }
    result = subprocess.run(
        ["bash", "-c", gate_step(load(QUALITY))["run"]],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    return out.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize(
    "label, extra",
    [
        ("quality:arch-ok", []),
        ("-x", ["[--allow-label=-x]"]),
        ("team:review", ["[--allow-label=team:review]"]),
        ("", ["[--allow-label=]"]),
    ],
    ids=["default", "dash-prefixed", "custom", "empty"],
)
def test_c6_gate_argv_for_each_allow_label(tmp_path, label, extra):
    fixed = ["[gate]", "[--file]", "[qmetrics.json]", "[--event]", "[pull_request]", "[--labels-json]", '[["quality:arch-ok"]]']
    assert run_gate_step(tmp_path, label) == fixed + extra


def test_c11_quality_job_and_top_level_permissions_are_contents_read_only():
    doc = load(QUALITY)
    assert doc["permissions"] == {"contents": "read"}
    assert doc["jobs"]["qmetrics"]["permissions"] == {"contents": "read"}
