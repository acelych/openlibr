"""Harness option validation without starting a model or native process."""

import sys
from pathlib import Path

import pytest

from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.harness import Harness
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness
from openlibr.agent.utils import (
    AgentConfig, AgentContext, HarnessConfig, ModelSpec, ProviderConfig,
    PathConfig,
)


pytestmark = pytest.mark.unit


def test_native_fixed_field_rules_are_shared_by_static_validation(tmp_path):
    cfg = AgentConfig(
        PathConfig(tmp_path, tmp_path / "adapter"),
        harness=HarnessConfig(NativeHarness),
    )
    with pytest.raises(ValueError, match="requires a provider"):
        Harness.validate(cfg)


def test_explicit_path_controls_static_executable_validation(tmp_path):
    binary = tmp_path / "custom-opencode"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    cfg = AgentConfig(
        PathConfig(tmp_path, tmp_path / "adapter"),
        environment={"PATH": str(tmp_path)},
        harness=HarnessConfig(OpenCodeHarness, executable="custom-opencode"),
    )
    Harness.validate(cfg)


def test_static_validation_does_not_fall_back_to_ambient_path(tmp_path, monkeypatch):
    ambient = tmp_path / "ambient"
    ambient.mkdir()
    binary = ambient / "custom-opencode"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    excluded = tmp_path / "excluded"
    excluded.mkdir()
    monkeypatch.setenv("PATH", str(ambient))
    cfg = AgentConfig(
        PathConfig(tmp_path, tmp_path / "adapter"),
        environment={"PATH": str(excluded)},
        harness=HarnessConfig(OpenCodeHarness, executable="custom-opencode"),
    )
    with pytest.raises(FileNotFoundError, match="configured PATH"):
        Harness.validate(cfg)


def test_static_validation_fails_when_no_path_is_configured(tmp_path, monkeypatch):
    ambient = tmp_path / "ambient"
    ambient.mkdir()
    binary = ambient / "custom-opencode"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(ambient))
    cfg = AgentConfig(
        PathConfig(tmp_path, tmp_path / "adapter"),
        harness=HarnessConfig(OpenCodeHarness, executable="custom-opencode"),
    )
    with pytest.raises(FileNotFoundError, match="requires PATH"):
        Harness.validate(cfg)


def policy(tmp_path):
    return EnvironmentPolicy(
        mode="host",
        temp_root=tmp_path / "tmp",
        artifact_directory=tmp_path / "artifacts",
        workspace_access="read-write",
    )


def modelConfig(value, harness):
    if value is None or isinstance(value, ModelSpec):
        return value
    provider, name = value.split("/", 1) if "/" in value else (harness, value)
    return ModelSpec(provider, name)


def config(
    tmp_path, name, *, model=None, options=None, execution=None,
    executable=None, provider=None, config_file=None,
):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    selected = (
        ModelSpec("native", model) if name == "native" and model is not None
        else modelConfig(model, name)
    )
    harness = {"opencode": OpenCodeHarness, "native": NativeHarness}[name]
    return AgentConfig(
        PathConfig(work, tmp_path / "adapter"),
        {},
        execution or policy(tmp_path),
        HarnessConfig(
            harness, options or {},
            executable=executable, provider=provider, config_file=config_file,
        ),
        model=selected,
    )


def opencode(
    tmp_path, *, config_file=None, executable=sys.executable, **options,
):
    return config(
        tmp_path, "opencode", options=options,
        executable=executable, config_file=config_file,
    )


def native(
    tmp_path, *, model="test/model", execution=None,
    base_url="http://127.0.0.1:1/v1", api_key_env=None, **options,
):
    provider = (
        None if base_url is None
        else ProviderConfig(base_url, api_key_env, provider="native")
    )
    return config(
        tmp_path, "native", model=model, options=options,
        execution=execution, provider=provider,
    )


def test_opencode_accepts_only_declared_options(tmp_path):
    nativeFile = tmp_path / "opencode.jsonc"
    nativeFile.write_text("{}")
    harness = OpenCodeHarness(opencode(
        tmp_path,
        config_file=str(nativeFile),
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
        OpenCodeHarness(opencode(tmp_path))._validateContext(context)
    assert [entry.toDocument() for entry in context._body.entries()] == before

    NativeHarness(native(tmp_path))._validateContext(context)


def test_opencode_paths_and_agent_requirements(tmp_path):
    missing = tmp_path / "missing.jsonc"
    with pytest.raises(FileNotFoundError):
        OpenCodeHarness(opencode(tmp_path, config_file=str(missing)))
    with pytest.raises(ValueError, match="config_file must be a path"):
        OpenCodeHarness(opencode(tmp_path, config_file=""))
    with pytest.raises(ValueError, match="nonempty text"):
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
        api_key_env="NATIVE_TEST_KEY",
        requestTimeout=1.5,
        allowedTools=["run_command"],
    ))
    assert harness.status == "created"
    assert harness.configSchema() == ("requestTimeout", "allowedTools")
    with pytest.raises(ValueError, match="Unknown native option"):
        NativeHarness(native(tmp_path, timeout=10))


def test_native_rejects_legacy_provider_options(tmp_path):
    for name, value in (
        ("baseUrl", "http://127.0.0.1:1/v1"),
        ("apiKeyEnv", "NATIVE_TEST_KEY"),
    ):
        with pytest.raises(ValueError, match="Unknown native option"):
            NativeHarness(config(
                tmp_path, "native", model="test/model",
                options={name: value},
                provider=ProviderConfig(
                    "http://127.0.0.1:1/v1", provider="native",
                ),
            ))


def test_native_provider_requires_the_native_id(tmp_path):
    with pytest.raises(ValueError, match="Native provider id"):
        NativeHarness(config(
            tmp_path, "native", model="test/model",
            provider=ProviderConfig(
                "http://127.0.0.1:1/v1", provider="vendor",
            ),
        ))


@pytest.mark.parametrize(
    "value,message",
    [
        ("", "nonempty HTTP or HTTPS URL"),
        (None, "requires a provider"),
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
        NativeHarness(native(tmp_path, base_url=value))


@pytest.mark.parametrize("value", ["", "9bad", "with-dash", 1, True])
def test_native_api_key_environment_name_must_be_valid(tmp_path, value):
    with pytest.raises(ValueError, match="api_key_env"):
        NativeHarness(native(tmp_path, api_key_env=value))


def test_native_api_key_environment_may_be_null(tmp_path):
    harness = NativeHarness(native(tmp_path, api_key_env=None))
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


def test_native_model_is_required_at_execution_and_uses_model_identity(tmp_path):
    harness = NativeHarness(native(tmp_path, model=None))
    assert harness.status == "created"
    with pytest.raises(ValueError, match="requires a model"):
        harness._modelIdentifier()

    harness = NativeHarness(native(tmp_path, model="test/model"))
    assert harness._modelIdentifier() == "test/model"

    harness = NativeHarness(native(tmp_path, model="local"))
    assert harness._modelIdentifier() == "local"


@pytest.mark.parametrize("value", ["", "   "])
def test_native_model_name_must_be_nonempty(tmp_path, value):
    with pytest.raises(ValueError, match="Model name"):
        NativeHarness(native(tmp_path, model=value))


def test_base_installation_dispatches_product_rules_without_model_discovery(
    tmp_path,
):
    calls = []

    class InstallationHarness(Harness):
        name = "installation-dispatch"

        @classmethod
        def validateConfig(cls, options):
            calls.append("config")
            raise ValueError("product installation rule")

        def listModels(self):
            calls.append("models")
            raise AssertionError("model discovery must not run")

        def _executeNative(self):
            pass

    configuration = AgentConfig(
        PathConfig(tmp_path / "work", tmp_path / "adapter"),
        {},
        policy(tmp_path),
        HarnessConfig(InstallationHarness),
    )

    with pytest.raises(ValueError, match="product installation rule"):
        Harness.validate(configuration)
    assert calls == ["config"]


def test_base_installation_requires_bound_and_matching_impl(tmp_path):
    unbound = AgentConfig(
        PathConfig(tmp_path / "work", tmp_path / "adapter"),
        {},
        policy(tmp_path),
        HarnessConfig(None),
    )
    with pytest.raises(ValueError, match="impl"):
        Harness.validate(unbound)

    native = AgentConfig(
        PathConfig(tmp_path / "work", tmp_path / "adapter"),
        {},
        policy(tmp_path),
        HarnessConfig(NativeHarness),
    )
    with pytest.raises(ValueError, match="does not match"):
        OpenCodeHarness.validate(native)


def test_opencode_installation_checks_executable_and_config_file(tmp_path):
    missingExecutable = tmp_path / "missing-opencode"
    missingExecutableConfig = config(
        tmp_path, "opencode", executable=str(missingExecutable),
    )
    with pytest.raises(FileNotFoundError, match="missing-opencode"):
        Harness.validate(missingExecutableConfig)

    missingConfigFile = tmp_path / "missing.jsonc"
    missingFileConfig = config(
        tmp_path, "opencode", config_file=str(missingConfigFile),
    )
    with pytest.raises(FileNotFoundError, match="missing.jsonc"):
        Harness.validate(missingFileConfig)


def test_native_host_mode_cannot_silently_disable_network(tmp_path):
    execution = EnvironmentPolicy(
        mode="host",
        temp_root=tmp_path / "tmp",
        artifact_directory=tmp_path / "artifacts",
        network=False,
    )
    with pytest.raises(ValueError, match="cannot enforce network=False"):
        NativeHarness(native(tmp_path, execution=execution))
