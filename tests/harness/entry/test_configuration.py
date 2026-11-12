"""Harness option validation without starting a model or native process."""

import sys
from pathlib import Path

import pytest

from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness
from openlibr.agent.utils import (
    AgentConfig, AgentContext, HarnessConfig, PathConfig,
)


pytestmark = pytest.mark.unit


def policy(tmp_path):
    return EnvironmentPolicy(
        mode="host",
        tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
        workspaceAccess="read-write",
    )


def config(tmp_path, name, *, model=None, options=None, execution=None):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    return AgentConfig(
        PathConfig(work, tmp_path / "adapter"),
        {},
        execution or policy(tmp_path),
        name,
        {name: HarnessConfig(name, model, options or {})},
    )


def opencode(tmp_path, **options):
    options.setdefault("executable", sys.executable)
    return config(tmp_path, "opencode", options=options)


def native(tmp_path, *, model="test/model", execution=None, **options):
    options.setdefault("baseUrl", "http://127.0.0.1:1/v1")
    return config(
        tmp_path, "native", model=model, options=options, execution=execution,
    )


def test_opencode_accepts_only_declared_options(tmp_path):
    nativeFile = tmp_path / "opencode.jsonc"
    nativeFile.write_text("{}")
    harness = OpenCodeHarness(opencode(
        tmp_path,
        configFile=str(nativeFile),
        database=str(tmp_path / "state" / "native.db"),
        alwaysOnFile=str(tmp_path / "AGENTS.md"),
        permissions={"*": "deny", "bash": "allow"},
        promptMode="replace",
        agent="build",
    ))
    assert harness.status == "created"
    with pytest.raises(ValueError, match="Unknown opencode option"):
        OpenCodeHarness(opencode(tmp_path, timeout=10))


def test_opencode_replace_does_not_declare_always_on_file_state(tmp_path):
    alwaysOn = tmp_path / "AGENTS.md"
    replaced = OpenCodeHarness(opencode(
        tmp_path, promptMode="replace", agent="custom",
        alwaysOnFile=str(alwaysOn),
    ))
    assert "alwaysOn" not in replaced._execution.requirements.statePaths

    appended = OpenCodeHarness(opencode(tmp_path, alwaysOnFile=str(alwaysOn)))
    assert appended._execution.requirements.statePaths["alwaysOn"] == (
        alwaysOn.resolve()
    )


def test_context_stages_gate_after_turn_rules_by_harness(tmp_path):
    context = AgentContext("context", tmp_path)
    context.appendUser("one")
    context.appendAssistant("answer")
    context.onEachTurn().turns().last(1).keep()
    before = [entry.toDocument() for entry in context._body.entries()]

    with pytest.raises(ValueError, match="afterTurn"):
        OpenCodeHarness(opencode(tmp_path)).load(context)
    assert [entry.toDocument() for entry in context._body.entries()] == before

    harness = NativeHarness(native(tmp_path))
    harness.load(context)
    assert harness._context is context


def test_opencode_paths_and_agent_requirements(tmp_path):
    missing = tmp_path / "missing.jsonc"
    with pytest.raises(FileNotFoundError):
        OpenCodeHarness(opencode(tmp_path, configFile=str(missing)))
    with pytest.raises(ValueError, match="nonempty path"):
        OpenCodeHarness(opencode(tmp_path, configFile=""))
    with pytest.raises(ValueError, match="nonempty string"):
        OpenCodeHarness(opencode(tmp_path, executable=""))
    with pytest.raises(ValueError, match="promptMode"):
        OpenCodeHarness(opencode(tmp_path, promptMode="invalid"))
    with pytest.raises(ValueError, match="explicit native agent"):
        OpenCodeHarness(opencode(tmp_path, promptMode="replace", agent=None))
    with pytest.raises(ValueError, match="agent must be"):
        OpenCodeHarness(opencode(tmp_path, agent=""))


@pytest.mark.parametrize(
    "permissions,message",
    [
        ("allow", None),
        ({"*": "deny", "bash": {"read": "allow"}}, None),
        (["allow"], "V1"),
        ("always", "allow, deny, ask"),
        ({"*": 1}, "Invalid native permission rule"),
    ],
)
def test_opencode_permissions_use_v1_syntax(tmp_path, permissions, message):
    if message is None:
        assert OpenCodeHarness(
            opencode(tmp_path, permissions=permissions)
        ).status == "created"
        return
    with pytest.raises(ValueError, match=message):
        OpenCodeHarness(opencode(tmp_path, permissions=permissions))


def test_native_accepts_only_declared_options(tmp_path):
    harness = NativeHarness(native(
        tmp_path,
        apiKeyEnv="NATIVE_TEST_KEY",
        requestTimeout=1.5,
        allowedTools=["run_command"],
    ))
    assert harness.status == "created"
    assert harness.configSchema() == (
        "baseUrl", "apiKeyEnv", "requestTimeout", "allowedTools",
    )
    with pytest.raises(ValueError, match="Unknown native option"):
        NativeHarness(native(tmp_path, timeout=10))


@pytest.mark.parametrize(
    "value,message",
    [
        ("", "nonempty HTTP or HTTPS URL"),
        (None, "nonempty HTTP or HTTPS URL"),
        ("ftp://example.test/v1", "absolute HTTP or HTTPS"),
        ("http://user:pass@example.test/v1", "user information"),
        ("http://example.test/v1?token=secret", "query or fragment"),
        ("http://example.test/v1#fragment", "query or fragment"),
        ("http://example.test/v1?", "query or fragment"),
        ("http://example.test/v1#", "query or fragment"),
        ("http://example.test:99999/v1", "invalid port"),
        ("http://example.test/v1 bad", "whitespace"),
    ],
)
def test_native_base_url_is_an_absolute_credential_free_url(
    tmp_path, value, message,
):
    with pytest.raises(ValueError, match=message):
        NativeHarness(native(tmp_path, baseUrl=value))


@pytest.mark.parametrize("value", ["", "9bad", "with-dash", 1, True])
def test_native_api_key_environment_name_must_be_valid(tmp_path, value):
    with pytest.raises(ValueError, match="apiKeyEnv"):
        NativeHarness(native(tmp_path, apiKeyEnv=value))


def test_native_api_key_environment_may_be_null(tmp_path):
    harness = NativeHarness(native(tmp_path, apiKeyEnv=None))
    assert harness._apiKeyEnv is None


@pytest.mark.parametrize(
    "value,message",
    [
        (0, "requestTimeout"),
        (-1, "requestTimeout"),
        (float("nan"), "finite"),
        (float("inf"), "finite"),
        (True, "requestTimeout"),
        ("10", "requestTimeout"),
    ],
)
def test_native_request_timeout_is_finite_and_positive(tmp_path, value, message):
    with pytest.raises(ValueError, match=message):
        NativeHarness(native(tmp_path, requestTimeout=value))


@pytest.mark.parametrize(
    "allowedTools,message",
    [
        (["shell"], "Unknown native tool"),
        (["run_command", "run_command"], "Duplicate native tool"),
        ("run_command", "must be an array"),
    ],
)
def test_native_allowed_tools_are_closed_and_deduplicated(
    tmp_path, allowedTools, message,
):
    with pytest.raises(ValueError, match=message):
        NativeHarness(native(tmp_path, allowedTools=allowedTools))


def test_native_model_is_required_and_stripped(tmp_path):
    with pytest.raises(ValueError, match="model must be a nonempty string"):
        NativeHarness(native(tmp_path, model=None))
    with pytest.raises(ValueError, match="model must be a nonempty string"):
        NativeHarness(native(tmp_path, model="   "))
    harness = NativeHarness(native(tmp_path, model="  test/model  "))
    assert harness._model == "test/model"


def test_native_host_mode_cannot_silently_disable_network(tmp_path):
    execution = EnvironmentPolicy(
        mode="host",
        tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
        network=False,
    )
    with pytest.raises(ValueError, match="cannot enforce network=False"):
        NativeHarness(native(tmp_path, execution=execution))
