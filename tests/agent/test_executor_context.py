"""AgentExecutor delivers reference-only context as a location, not a body."""

from pathlib import Path

import pytest

from openlibr.agent.context import ContextAssembler, ContextProfile, ContextSource
from openlibr.agent.executor import AgentExecutor, AgentInvocation
from openlibr.harness import HarnessRuntime
from openlibr.harness.exec.environment import EnvironmentPolicy, ExecutionEnvironment


pytestmark = pytest.mark.integration


def text(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def source(path: Path, mode, purpose):
    return ContextSource(str(path), purpose, mode)


class CaptureRuntime(HarnessRuntime):
    def __init__(self, environment):
        super().__init__(environment, features={"alwaysOn"})
        self.alwaysOnText = None

    def _executeNative(self):
        self.alwaysOnText = self._alwaysOnText
        self._text = "ok"


def test_reference_mode_delivers_location_without_source_body(tmp_path):
    system = text(tmp_path / "system.md", "system")
    tools = text(tmp_path / "tools.md", "tools")
    referenced = text(tmp_path / "referenced.md", "secret body")
    startup = text(tmp_path / "startup.md", "go {{activity}}")
    profile = ContextProfile(
        "role",
        source(system, "full", "system"),
        (),
        (
            source(tools, "full", "auxiliary"),
            source(referenced, "reference", "background"),
            source(startup, "full", "startup"),
        ),
    )
    invocation = AgentInvocation(
        "work", profile=profile, startupData={"activity": "tagging"},
        requireSubmission=False,
    )
    plan = ContextAssembler().assemble(invocation)
    referenceBlock = next(
        block for block in plan.alwaysOnContext.blocks
        if block.sourceReference == str(referenced)
    )
    assert referenceBlock.content == "" and referenceBlock.loadedRange == "none"

    environment = ExecutionEnvironment(EnvironmentPolicy(
        mode="host",
        tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
    ))
    instance = CaptureRuntime(environment)
    result = AgentExecutor(ContextAssembler(), lambda: instance).run(invocation)

    assert result.complete
    assert str(referenced) in instance.alwaysOnText
    assert "Declared range: none" in instance.alwaysOnText
    assert "secret body" not in instance.alwaysOnText
    assert "system" in instance.alwaysOnText and "tools" in instance.alwaysOnText
