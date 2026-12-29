"""All artifact uploads in repository workflows must specify a retention period."""

from pathlib import Path

import yaml


def test_workflow_uploads_set_retention_days():
    workflow_dir = Path(__file__).resolve().parents[1] / ".github" / "workflows"
    violations = []
    for path in sorted(workflow_dir.iterdir()):
        if path.suffix not in {".yml", ".yaml"}:
            continue
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job_name, job in workflow.get("jobs", {}).items():
            for step in job.get("steps", []):
                uses = step.get("uses", "")
                if isinstance(uses, str) and uses.lower().split("@", 1)[0] == "actions/upload-artifact":
                    inputs = step.get("with")
                    if not isinstance(inputs, dict) or not str(inputs.get("retention-days") or "").strip():
                        violations.append(f"{path.name}: {job_name}: {uses}")
    assert not violations, "upload-artifact missing retention-days: " + ", ".join(violations)


def _workflow_inputs(filename: str) -> dict:
    workflow_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / filename
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    on_block = workflow[True] if True in workflow else workflow["on"]
    return on_block["workflow_call"]["inputs"]


def test_r1_report_workflows_default_retention_days_is_7():
    for name in ("task-quality-report.yml", "code-quality-report.yml"):
        inputs = _workflow_inputs(name)
        assert inputs["retention-days"]["default"] == 7, name


def test_task_workflow_backfill_days_default_not_greater_than_retention_days_default():
    inputs = _workflow_inputs("task-quality-report.yml")
    assert inputs["backfill-days"]["default"] <= inputs["retention-days"]["default"]
