"""Explicit native settings reject ambiguity instead of falling back silently."""

from pathlib import Path
import sys
import sysconfig

import pytest

import openlibr.agent.harness.native as native
from openlibr.agent.harness.entry import registry
from openlibr.agent.harness.native import NativeConfig, nativeDescriptor

from .support import hostPolicy


pytestmark = pytest.mark.unit


def test_descriptor_is_registered_with_explicit_required_options():
    descriptor = registry.get("native")
    assert descriptor.name == "native"
    names = {option.name for option in descriptor.options}
    assert {"model", "baseUrl", "apiKeyEnv", "requestTimeout", "allowedTools"} <= names
    with pytest.raises(ValueError, match="Unknown native option"):
        descriptor.validateOptions({"timeout": 10})


def test_model_and_base_url_are_required(tmp_path):
    with pytest.raises(ValueError, match="model must be a nonempty string"):
        NativeConfig(model="", baseUrl="http://127.0.0.1:1/v1")
    with pytest.raises(ValueError, match="baseUrl"):
        NativeConfig(model="model", baseUrl="")
    with pytest.raises(ValueError, match="Invalid native settings"):
        nativeDescriptor().build({}, tmp_path, {}, hostPolicy(tmp_path))


@pytest.mark.parametrize(
    "value,message",
    [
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
def test_base_url_rejects_credential_and_query_vectors(value, message):
    with pytest.raises(ValueError, match=message):
        NativeConfig(model="model", baseUrl=value)


def test_endpoint_appends_one_completion_path():
    for base in ("http://127.0.0.1:1", "http://127.0.0.1:1/", "http://127.0.0.1:1/v1/"):
        config = NativeConfig(model="model", baseUrl=base)
        assert config.endpoint.endswith("/chat/completions")
        assert "/v1/v1" not in config.endpoint


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf"), True, "10"])
def test_request_timeout_requires_a_finite_positive_number(value):
    with pytest.raises(ValueError, match="requestTimeout"):
        NativeConfig(model="model", baseUrl="http://127.0.0.1:1", requestTimeout=value)


@pytest.mark.parametrize("value", ["", "9bad", "with-dash"])
def test_api_key_environment_name_must_be_valid(value):
    with pytest.raises(ValueError, match="apiKeyEnv"):
        NativeConfig(
            model="model", baseUrl="http://127.0.0.1:1", apiKeyEnv=value,
        )


def test_api_key_environment_may_be_null_for_local_endpoints():
    config = NativeConfig(
        model="model", baseUrl="http://127.0.0.1:1", apiKeyEnv=None,
    )
    assert config.apiKeyEnv is None


@pytest.mark.parametrize(
    "environment",
    [
        {"A=B": "value"},
        {"A\x00": "value"},
        {"A": "value\x00"},
    ],
)
def test_environment_rejects_separator_and_nul(environment):
    with pytest.raises(ValueError, match="must not contain"):
        NativeConfig(
            model="model", baseUrl="http://127.0.0.1:1",
            environment=environment,
        )


def test_model_is_stripped_and_blank_names_are_rejected():
    assert NativeConfig(
        model="  model-name  ", baseUrl="http://127.0.0.1:1",
    ).model == "model-name"
    with pytest.raises(ValueError, match="model must be a nonempty string"):
        NativeConfig(model="   ", baseUrl="http://127.0.0.1:1")


def test_tool_options_are_closed_and_deduplicated():
    config = NativeConfig(
        model="model", baseUrl="http://127.0.0.1:1", allowedTools=["run_command"],
    )
    assert config.allowedTools == ("run_command",)
    with pytest.raises(ValueError, match="Unknown native tool"):
        NativeConfig(
            model="model", baseUrl="http://127.0.0.1:1", allowedTools=["shell"],
        )
    with pytest.raises(ValueError, match="Duplicate native tool"):
        NativeConfig(
            model="model", baseUrl="http://127.0.0.1:1",
            allowedTools=["run_command", "run_command"],
        )


def test_settings_snapshot_copies_caller_mutable_values(tmp_path):
    environment = {"TOKEN": "one"}
    tools = ["run_command"]
    descriptor = nativeDescriptor()
    runtime = descriptor.build(
        {}, tmp_path, {
            "model": "model",
            "baseUrl": "http://127.0.0.1:1",
            "environment": environment,
            "allowedTools": tools,
        }, hostPolicy(tmp_path),
    )
    environment["TOKEN"] = "changed"
    tools.append("other")
    assert runtime._config.environment == {"TOKEN": "one"}
    assert runtime._config.allowedTools == ("run_command",)


@pytest.mark.parametrize(
    "settings,overrides,message",
    [
        ({"unknown": 1}, {}, "Unknown native settings"),
        ({}, {"timeout": 5}, "Unknown native settings"),
        ({"baseUrl": "http://127.0.0.1:1"}, {}, "model"),
        ({"model": "model"}, {}, "baseUrl"),
        (
            {"model": "model", "baseUrl": "http://127.0.0.1:1",
             "environment": {"OK": 3}},
            {}, "environment",
        ),
    ],
)
def test_unknown_or_invalid_settings_never_become_a_runtime(
    tmp_path, settings, overrides, message,
):
    with pytest.raises(ValueError, match=message):
        nativeDescriptor().build(settings, None, overrides, hostPolicy(tmp_path))


def test_host_mode_cannot_silently_use_the_host_network(tmp_path):
    policy = hostPolicy(tmp_path, network=False)
    with pytest.raises(ValueError, match="cannot enforce network=False"):
        nativeDescriptor().build(
            {"model": "model", "baseUrl": "http://127.0.0.1:1"},
            tmp_path, {}, policy,
        )


def test_workspace_shortcut_freezes_the_project_directory(tmp_path):
    descriptor = nativeDescriptor()
    settings = {"model": "model", "baseUrl": "http://127.0.0.1:1"}
    project = tmp_path / "project"
    project.mkdir()
    runtime = descriptor.build(settings, project, {}, hostPolicy(tmp_path))
    assert runtime._config.workDirectory == project.resolve()


def test_only_the_expected_native_python_resources_are_declared(tmp_path):
    descriptor = nativeDescriptor()
    runtime = descriptor.build(
        {"model": "model", "baseUrl": "http://127.0.0.1:1"},
        tmp_path, {}, hostPolicy(tmp_path),
    )
    declared = set(runtime._environment.requirements.readOnlyPaths)
    assert Path(sys.executable) in declared
    assert Path(sys.executable).resolve() in declared
    assert Path(sysconfig.get_path("stdlib")) in declared
    assert Path(sys.prefix) / "lib" not in declared
    assert Path(__file__).resolve().parents[3].joinpath(
        "openlibr", "agent", "harness", "native", "transport.py"
    ).resolve() in declared


def test_missing_transport_resource_is_reported_at_build(tmp_path, monkeypatch):
    missing = tmp_path / "missing-transport.py"
    monkeypatch.setattr(native, "TRANSPORT_PATH", missing)
    with pytest.raises(FileNotFoundError, match="Native HTTP transport resource is missing"):
        nativeDescriptor().build(
            {"model": "model", "baseUrl": "http://127.0.0.1:1"},
            tmp_path, {}, hostPolicy(tmp_path),
        )


def test_direct_build_rejects_conflicting_project_directory(tmp_path):
    configured = tmp_path / "configured"
    project = tmp_path / "project"
    configured.mkdir()
    project.mkdir()
    with pytest.raises(ValueError, match="conflicts with settings.workDirectory"):
        nativeDescriptor().build(
            {
                "model": "model",
                "baseUrl": "http://127.0.0.1:1",
                "workDirectory": str(configured),
            },
            project, {}, hostPolicy(tmp_path),
        )
