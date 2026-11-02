"""Native protocol behavior through the single runtime boundary."""

import json
from pathlib import Path

import pytest

from openlibr.agent.exec import EnvironmentPolicy, EnvironmentRequirements, ExecutionEnvironment
from openlibr.agent.exec.process import ProcessExecution, ProcessRunner
from openlibr.agent.harness.entry.opencode import OpenCodeConfig, OpenCodeRuntime, buildRuntime


pytestmark = pytest.mark.integration


def runtime(tmp_path, **settings):
    work = settings.setdefault("workDirectory", tmp_path / "work")
    work.mkdir(parents=True, exist_ok=True)
    config = OpenCodeConfig(**settings)
    manager = ExecutionEnvironment(
        EnvironmentPolicy(mode="host", tempRoot=tmp_path / "private-runs", artifactDirectory=tmp_path / "exports"),
        EnvironmentRequirements(workDirectory=work, statePaths={"database": config.database} if config.database else {}),
    )
    return OpenCodeRuntime(config, manager)


@pytest.fixture
def native(monkeypatch):
    seen = []

    def run(self, command, **kwargs):
        if command[-1] == "--version":
            return ProcessExecution("exited", 0, stdout="1.19.4")
        seen.append({"command": command, **kwargs})
        overlay = json.loads(kwargs["environment"]["OPENCODE_CONFIG_CONTENT"])
        if "instructions" in overlay:
            seen[-1]["contextText"] = Path(overlay["instructions"][-1]).read_text()
        if "OPENCODE_DB" in kwargs["environment"]:
            Path(kwargs["environment"]["OPENCODE_DB"]).write_text("database")
        value = '{"type":"text","sessionID":"ses_example","part":{"text":"reply"}}\n'
        kwargs["onLine"](value)
        return ProcessExecution("exited", 0, stdout=value)

    monkeypatch.setattr(ProcessRunner, "run", run)
    return seen


def test_default_append_preserves_native_file_and_base_prompt(native, tmp_path):
    file = tmp_path / "custom.jsonc"
    content = '// comment\n{"model":"custom/model","plugin":["./auth.js"]}'
    file.write_text(content)
    db = tmp_path / "state" / "native.db"
    instance = runtime(tmp_path, configFile=file, database=db)
    assert instance.run("current", "Context", "message") is None
    assert instance.status == "succeeded" and instance.artifacts == {"database": db}
    assert file.read_text() == content
    env = native[0]["environment"]
    assert env["OPENCODE_CONFIG"] == str(file)
    assert env["OPENCODE_DB"] == str(db)
    output = Path(json.loads(env["OPENCODE_CONFIG_CONTENT"])["instructions"][-1])
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"]) == {"instructions": [str(output)]}
    assert native[0]["contextText"] == "Context"
    assert native[0]["input"] == "message"
    assert not output.exists()
    assert "--agent" not in native[0]["command"]


def test_replace_selects_native_prompt_slot(native, tmp_path):
    instance = runtime(tmp_path, promptMode="replace")
    instance.run("current", "Context", "message")
    assert instance.succeeded
    assert json.loads(native[0]["environment"]["OPENCODE_CONFIG_CONTENT"]) == {
        "agents": {"build": {"mode": "primary", "system": "Context"}},
    }
    assert "--agent" in native[0]["command"]


@pytest.mark.parametrize("mode", ["append", "replace"])
def test_cli_v1_permissions_use_the_engine_supported_syntax(native, tmp_path, mode):
    permissions = {"*": "deny", "bash": "allow"}
    instance = runtime(tmp_path, promptMode=mode, permissions=permissions)
    instance.run("current", "Context", "message")
    overlay = json.loads(native[0]["environment"]["OPENCODE_CONFIG_CONTENT"])
    assert overlay["permission"] == permissions and "permissions" not in overlay
    with pytest.raises(ValueError, match="V1"):
        OpenCodeConfig(permissions=[{"action": "*", "resource": "*", "effect": "allow"}])


@pytest.mark.unit
def test_native_tools_are_observed_as_string_diagnostics():
    kind, content, session, error = OpenCodeRuntime._decodeEvent({
        "type": "tool_use", "sessionID": "ses_example",
        "part": {"tool": "read", "state": {"status": "completed", "input": {"filePath": "x"}, "output": "content"}},
    })
    assert kind == "tool" and session == "ses_example" and error is None
    assert json.loads(content) == {
        "name": "read", "status": "completed", "arguments": {"filePath": "x"}, "output": "content", "error": None,
    }
    assert OpenCodeRuntime._decodeEvent({"type": "future"})[:2] == ("native", '{"type": "future"}')


def test_environment_session_and_observation_reach_native_step(native, tmp_path):
    observed = []
    instance = runtime(tmp_path)
    instance.run("current", "Context", "message", sessionID="ses_previous",
                 environment={"CALL_VALUE": "value"}, onEvent=lambda kind, text: observed.append((kind, text)))
    assert "timeout" not in native[0]
    assert native[0]["environment"]["CALL_VALUE"] == "value"
    assert native[0]["command"][-2:] == ["--session", "ses_previous"]
    assert observed == [("text", "reply")]
    assert instance.text == "reply" and instance.sessionID == "ses_example"
    assert instance._runEnvironment is None


def test_append_preserves_other_native_settings(native, tmp_path):
    value = json.dumps({"instructions": ["old.md"], "plugins": ["./auth.js"]})
    instance = runtime(tmp_path, environment={"OPENCODE_CONFIG_CONTENT": value})
    instance.run("current", "Context", "message")
    overlay = json.loads(native[0]["environment"]["OPENCODE_CONFIG_CONTENT"])
    assert overlay["instructions"][0] == "old.md" and len(overlay["instructions"]) == 2
    assert overlay["plugins"] == ["./auth.js"]


def test_failed_version_does_not_start_native_session(native, monkeypatch, tmp_path):
    def version(self, command, **kwargs):
        assert command[-1] == "--version"
        return ProcessExecution("exited", 0, stdout="0.0.0")
    monkeypatch.setattr(ProcessRunner, "run", version)
    instance = runtime(tmp_path)
    instance.run("current", "Context", "message")
    assert instance.status == "failed" and "1.19.4" in instance.error
    assert not native and not list((tmp_path / "private-runs").iterdir())


def test_version_probe_timeout_is_bounded_and_maps_to_failed(native, monkeypatch, tmp_path):
    def version(self, command, **kwargs):
        assert command[-1] == "--version" and kwargs["timeout"] == 10
        return ProcessExecution("timed_out", None, error="probe timed out")
    monkeypatch.setattr(ProcessRunner, "run", version)
    instance = runtime(tmp_path)
    instance.run("current", "Context", "message")
    assert instance.status == "failed" and "timed out" in instance.error
    assert not native and not list((tmp_path / "private-runs").iterdir())


@pytest.mark.parametrize("event", ["not-json", '{"type":"error","error":{"data":{"message":"native failure"}}}'])
def test_malformed_or_error_event_cannot_be_success(monkeypatch, tmp_path, event):
    def run(self, command, **kwargs):
        if command[-1] == "--version":
            return ProcessExecution("exited", 0, stdout="1.19.4")
        kwargs["onLine"](event)
        return ProcessExecution("exited", 0)
    monkeypatch.setattr(ProcessRunner, "run", run)
    instance = runtime(tmp_path)
    instance.run("current", "", "message")
    assert instance.status == "failed" and instance.error
    assert not list((tmp_path / "private-runs").iterdir())


@pytest.mark.unit
def test_configuration_errors_are_explicit(tmp_path):
    with pytest.raises(FileNotFoundError):
        OpenCodeConfig.fromFile(tmp_path / "missing.jsonc")
    with pytest.raises(ValueError, match="promptMode"):
        OpenCodeConfig(promptMode="invalid")
    with pytest.raises(ValueError, match="agent must be"):
        OpenCodeConfig(agent="")
    with pytest.raises(ValueError, match="explicit native agent"):
        OpenCodeConfig(agent=None, promptMode="replace")
    with pytest.raises(ValueError, match="workDirectory"):
        OpenCodeConfig(workDirectory="relative")
    with pytest.raises(ValueError, match="environment"):
        OpenCodeConfig(environment={"EMPTY_VALUE": 1})


@pytest.mark.unit
def test_neutral_native_agent_default_is_valid():
    assert OpenCodeConfig().agent == "build"
    assert OpenCodeConfig(agent=None).agent is None


def test_ordinary_entry_returns_distinct_runtimes(tmp_path):
    import sys
    settings = {"executable": sys.executable}
    policy = EnvironmentPolicy(
        mode="host", tempRoot=tmp_path / "tmp", artifactDirectory=tmp_path / "artifacts",
    )
    first = buildRuntime(settings, tmp_path, {}, policy)
    second = buildRuntime(settings, tmp_path, {}, policy)
    assert isinstance(first, OpenCodeRuntime) and first is not second
    assert first.status == second.status == "created"
