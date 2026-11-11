"""NativeHarness resources and configuration snapshots without a model call."""

from pathlib import Path
import sys
import sysconfig

import pytest

from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.harness.native import NativeHarness

from .support import nativeConfig


pytestmark = pytest.mark.unit


def test_config_schema_is_the_closed_native_option_set():
    assert NativeHarness.configSchema() == (
        "baseUrl", "apiKeyEnv", "requestTimeout", "allowedTools",
    )


def test_model_and_base_url_are_required(tmp_path):
    with pytest.raises(ValueError, match="model must be a nonempty string"):
        NativeHarness(nativeConfig(tmp_path, model=None))
    with pytest.raises(ValueError, match="baseUrl"):
        NativeHarness(nativeConfig(tmp_path, baseUrl=None))


def test_endpoint_appends_one_completion_path(tmp_path):
    for base in (
        "http://127.0.0.1:1",
        "http://127.0.0.1:1/",
        "http://127.0.0.1:1/v1/",
    ):
        harness = NativeHarness(nativeConfig(tmp_path, baseUrl=base))
        assert harness._endpoint.endswith("/chat/completions")
        assert "/v1/v1" not in harness._endpoint


def test_declared_values_are_snapshotted(tmp_path):
    tools = ["run_command"]
    config = nativeConfig(
        tmp_path, allowedTools=tools,
        environment={"TOKEN": "one"},
    )
    harness = NativeHarness(config)
    tools.append("other")
    assert harness._allowedTools == ("run_command",)
    assert harness.cfg.environment == {"TOKEN": "one"}


def test_only_the_expected_native_python_resources_are_declared(tmp_path):
    harness = NativeHarness(nativeConfig(tmp_path))
    declared = set(harness._requirements().readOnlyPaths)
    assert Path(sys.executable) in declared
    assert Path(sys.executable).resolve() in declared
    assert Path(sysconfig.get_path("stdlib")) in declared
    assert Path(sys.prefix) / "lib" not in declared
    assert NativeHarness._transport.resolve() in {
        path.resolve() for path in declared
    }


def test_missing_transport_resource_is_reported_at_construction(
    tmp_path, monkeypatch,
):
    missing = tmp_path / "missing-transport.py"
    monkeypatch.setattr(NativeHarness, "_transport", missing)
    with pytest.raises(FileNotFoundError, match="transport resource is missing"):
        NativeHarness(nativeConfig(tmp_path))


def test_host_mode_cannot_silently_use_the_host_network(tmp_path):
    policy = EnvironmentPolicy(
        mode="host",
        tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
        network=False,
    )
    with pytest.raises(ValueError, match="cannot enforce network=False"):
        NativeHarness(nativeConfig(tmp_path, policy=policy))
