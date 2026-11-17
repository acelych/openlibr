"""Provider/model configuration rules for the concrete harnesses."""

import pytest

from openlibr.agent import (
    AgentConfig,
    HarnessConfig,
    ModelEntry,
    ModelSpec,
    ProviderConfig,
    ProviderEntry,
)
from openlibr.agent import Harness
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness


pytestmark = pytest.mark.unit


def providers(name="vendor", gateway="https://example.test/v1", api="secret"):
    return ProviderConfig({
        name: ProviderEntry(gateway, api, (ModelEntry("model"),)),
    })


def test_native_requires_and_reads_the_native_provider_entry():
    config = AgentConfig(
        HarnessConfig(NativeHarness), providers("native"),
        model=ModelSpec("native", "model"),
    )

    Harness.validate(config)
    native = NativeHarness(config)

    assert native._baseUrl == "https://example.test/v1"
    assert native._endpoint == "https://example.test/v1/chat/completions"
    assert native._apiKey == "secret"


def test_native_rejects_another_provider_id():
    config = AgentConfig(
        HarnessConfig(NativeHarness), providers("vendor"),
    )

    with pytest.raises(ValueError, match="requires provider id 'native'"):
        Harness.validate(config)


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


def test_opencode_requires_the_model_provider_to_be_configured():
    config = AgentConfig(
        HarnessConfig(OpenCodeHarness), providers("vendor"),
        model=ModelSpec("other", "model"),
    )

    with pytest.raises(ValueError, match="does not match the model provider"):
        Harness.validate(config)


def test_provider_gateway_and_key_are_required():
    with pytest.raises(ValueError, match="gateway"):
        ProviderEntry("", "secret")
    with pytest.raises(ValueError, match="api_key"):
        ProviderEntry("https://example.test/v1", "")
