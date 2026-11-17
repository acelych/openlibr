"""NativeHarness resources and runtime snapshots without a model call."""

from pathlib import Path
import sys
import sysconfig

import pytest

from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.harness.native import NativeHarness
from openlibr.agent.utils import AgentContext, ModelSpec

from .support import nativeHarness, nativeProvider


pytestmark = pytest.mark.unit


def test_native_has_no_product_options():
    assert NativeHarness.configSchema() == ()


def test_provider_is_required_but_a_missing_model_fails_the_run(tmp_path):
    harness = nativeHarness(tmp_path, model=None)
    context = AgentContext("no-model", tmp_path / "work")
    context.appendUser("task")
    harness._runInContext(context)
    assert harness.status == "failed"
    assert "Native harness requires a model" in harness.error
    with pytest.raises(ValueError, match="requires a provider"):
        nativeHarness(tmp_path, defaults=False)


@pytest.mark.parametrize("reasoning", ["", "   ", 5, ["high"]])
def test_invalid_model_reasoning_is_rejected(reasoning):
    with pytest.raises(ValueError, match="Model reasoning"):
        ModelSpec("native", "test/model", reasoning=reasoning)


def test_endpoint_appends_one_completion_path(tmp_path):
    for base in (
        "http://127.0.0.1:1",
        "http://127.0.0.1:1/",
        "http://127.0.0.1:1/v1/",
    ):
        harness = nativeHarness(
            tmp_path, provider=nativeProvider(base),
        )
        assert harness._endpoint.endswith("/chat/completions")
        assert "/v1/v1" not in harness._endpoint


def test_runtime_values_are_snapshotted(tmp_path):
    environment = {"TOKEN": "one"}
    harness = nativeHarness(tmp_path, environment=environment)
    environment["TOKEN"] = "two"
    assert harness.runtime.environment == {"TOKEN": "one"}
    assert harness._allowedTools == ()
    assert harness._toolDefinitions == []


def test_only_the_expected_native_python_resources_are_declared(tmp_path):
    harness = nativeHarness(tmp_path)
    declared = set(harness._requirements().readOnlyPaths)
    assert Path(sys.executable) in declared
    assert Path(sys.executable).resolve() in declared
    assert Path(sysconfig.get_path("stdlib")) in declared
    assert Path(sys.prefix) / "lib" not in declared
    assert NativeHarness.transportPath().resolve() in {
        path.resolve() for path in declared
    }


def test_missing_transport_resource_is_reported_at_construction(
    tmp_path, monkeypatch,
):
    missing = tmp_path / "missing-transport.py"
    monkeypatch.setattr(
        NativeHarness, "transportPath", classmethod(lambda cls: missing),
    )
    with pytest.raises(FileNotFoundError, match="transport resource is missing"):
        nativeHarness(tmp_path)


def test_host_mode_cannot_silently_use_the_host_network(tmp_path):
    policy = EnvironmentPolicy(
        mode="host",
        temp_root=tmp_path / "tmp",
        artifact_directory=tmp_path / "artifacts",
        network=False,
    )
    with pytest.raises(ValueError, match="cannot enforce network=False"):
        nativeHarness(tmp_path, policy=policy)
