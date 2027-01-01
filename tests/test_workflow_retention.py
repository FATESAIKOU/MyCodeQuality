"""All artifact uploads in repository workflows must specify a retention period."""

from pathlib import Path

import pytest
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


# 21 = 7 報告週 + 7 無 --prev 多讀一週 + 4 週一到週五 = 18，另留 3 天
@pytest.mark.parametrize("name", ["task-quality-report.yml", "code-quality-report.yml"])
def test_report_workflow_default_retention_is_21(name):
    workflow = yaml.safe_load((Path(__file__).resolve().parents[1] / ".github" / "workflows" / name).read_text(encoding="utf-8"))
    assert workflow[True]["workflow_call"]["inputs"]["retention-days"]["default"] == 21
