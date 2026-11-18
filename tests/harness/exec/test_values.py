"""Exec value objects own their declared resource and result invariants."""

from pathlib import Path

import pytest

from openlibr.agent.exec.environment import EnvironmentRequirements
from openlibr.agent.exec.process import ProcessExecution


pytestmark = pytest.mark.unit


def test_environment_requirements_normalizes_declared_collections():
    requirements = EnvironmentRequirements(
        readOnlyPaths=[Path("/read-only")],
        statePaths={"session": Path("/state/session")},
        environment={"TOKEN": "value"},
    )
    assert requirements.readOnlyPaths == (Path("/read-only"),)
    assert requirements.statePaths == {"session": Path("/state/session")}
    assert requirements.environment == {"TOKEN": "value"}


@pytest.mark.parametrize(
    "values,error",
    [
        ({"workDirectory": "/workspace"}, TypeError),
        ({"executable": ""}, ValueError),
        ({"readOnlyPaths": ("/read-only",)}, TypeError),
        ({"statePaths": {"session": "/state/session"}}, TypeError),
        ({"environment": {"TOKEN": 1}}, TypeError),
    ],
)
def test_environment_requirements_rejects_invalid_declarations(values, error):
    with pytest.raises(error):
        EnvironmentRequirements(**values)


def test_process_execution_validates_its_result_shape():
    assert ProcessExecution("exited", 0).stdout == ""
    with pytest.raises(ValueError, match="status"):
        ProcessExecution("unknown", None)
    with pytest.raises(TypeError, match="returncode"):
        ProcessExecution("exited", True)
    with pytest.raises(TypeError, match="output"):
        ProcessExecution("exited", 0, stdout=None)
    with pytest.raises(TypeError, match="error"):
        ProcessExecution("failed", None, error=3)
