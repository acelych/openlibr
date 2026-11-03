"""CLI output is readable YAML; submission examples remain explicitly JSON."""

import pytest
import yaml

from openlibr.cli.main import TerminalOutlet
import json
from openlibr.workflows.controller import WorkflowTask


pytestmark = pytest.mark.unit


@pytest.mark.parametrize("value", [
    {"abstract": "Findings: applicable # conditionally", "reference": [
        {"id": "factual-1", "title": "A recorded check", "cue": "Conditions."},
    ]},
    {"payload": {"count": 4, "valid": True, "missing": None,
                 "items": [], "nested": {}}},
    {"text": "中文\n  indented\n\n", "nel": "a\u0085b", "date": "2026-10-31",
     "boolean": "true", "number": "007", "<<": "literal key"},
    {"line": "a\u2028b", "paragraph": "a\u2029b"},
])
def test_cli_writes_yaml_without_losing_result_content(value, capsys):
    TerminalOutlet().write(value)
    output = capsys.readouterr().out
    assert not output.startswith("{")
    assert yaml.safe_load(output) == value


def test_terminal_yaml_keeps_simple_fields_plain_and_instructions_multiline(capsys):
    value = {"status": "succeeded", "说明": "第一步\n第二步\n"}
    TerminalOutlet().write(value)
    output = capsys.readouterr().out
    assert "status: succeeded\n" in output
    assert "说明: |\n  第一步\n  第二步\n" in output
    assert yaml.safe_load(output) == value


def test_task_document_is_yaml_with_a_clearly_labeled_json_example(capsys):
    task = WorkflowTask(
        "task-1", "initialize_experience", "prepare_input", None,
        "Turn the text material into factual records.",
        {"facts": [{"title": "T", "facts": {"environment": [], "background": "",
                                              "process": "", "results": []}}]},
        ("Marked tags: a (reason)",),
    )
    TerminalOutlet().write(task)
    loaded = yaml.safe_load(capsys.readouterr().out)
    assert loaded["任务"]["action"] == "prepare_input"
    assert loaded["范围"] == ["Marked tags: a (reason)"]
    example = json.loads(loaded["提交格式（task --set 使用 JSON）"])
    assert example["facts"][0]["title"] == "T"
