"""Provider/model configuration rules for the concrete harnesses."""

import pytest

from openlibr.agent import (
    AgentConfig,
    AgentRuntime,
    EnvironmentPolicy,
    Harness,
    HarnessConfig,
    ModelEntry,
    ModelSpec,
    PathConfig,
    ProviderConfig,
    ProviderEntry,
)
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness


pytestmark = pytest.mark.unit


def providers(name="vendor", gateway="https://example.test/v1", api="secret"):
    return ProviderConfig({
        name: ProviderEntry(gateway, api, (ModelEntry("model"),)),
    })


def test_native_requires_and_reads_the_native_provider_entry(tmp_path):
    config = AgentConfig(
        HarnessConfig(NativeHarness), providers("native"),
        model=ModelSpec("native", "model"),
    )
    work = tmp_path / "work"
    work.mkdir()
    runtime = AgentRuntime(
        PathConfig(work, tmp_path / "adapter"),
        {},
        EnvironmentPolicy(mode="host"),
    )

    Harness.validate(config)
    native = NativeHarness(config, runtime)

    assert native._base_url == "https://example.test/v1"
    assert native._endpoint == "https://example.test/v1/chat/completions"
    assert native._api_key == "secret"


def test_native_rejects_a_non_native_model_provider():
    config = AgentConfig(
        HarnessConfig(NativeHarness), providers("native"),
        model=ModelSpec("vendor", "model"),
    )

    with pytest.raises(ValueError, match="Native model provider must be native"):
        Harness.validate(config)


def test_opencode_allows_an_empty_provider_map():
    config = AgentConfig(HarnessConfig(OpenCodeHarness))

    Harness.validate(config)
