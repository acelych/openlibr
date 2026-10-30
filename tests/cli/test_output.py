"""CLI output is readable YAML; submission examples remain explicitly JSON."""

import pytest
import yaml

from openlibr.cli.main import _writeYaml
from openlibr.workflows.channel import formatTask
from openlibr.workflows.controller import WorkflowTask


@pytest.mark.parametrize("value", [
    {"abstract": "Findings: applicable # conditionally", "reference": [
        {"id": "factual-1", "title": "A recorded check", "cue": "Conditions."},
    ]},
    {"payload": {"count": 4, "valid": True, "missing": None,
                 "items": [], "nested": {}}},
    {"text": "中文\n  indented\n\n", "nel": "a\u0085b", "date": "2026-10-31",
     "boolean": "true", "number": "007", "<<": "literal key"},
])
def test_cli_writes_yaml_without_losing_result_content(value, capsys):
    _writeYaml(value)
    output = capsys.readouterr().out
    assert not output.startswith("{")
    assert yaml.safe_load(output) == value


def test_task_text_is_yaml_with_a_clearly_labeled_json_example():
    task = WorkflowTask(
        "task-1", "initialize_experience", "prepare_input", None,
        "把文字素材整理为事实记录。",
        {"facts": [{"title": "T", "facts": {"environment": [], "background": "",
                                              "process": "", "results": []}}]},
        ("标记 tag：a（reason）",),
    )
    loaded = yaml.safe_load(formatTask(task))
    assert loaded["任务"]["action"] == "prepare_input"
    assert loaded["范围"] == ["标记 tag：a（reason）"]
    assert loaded["提交格式（task --set 使用 JSON）"]["facts"][0]["title"] == "T"
