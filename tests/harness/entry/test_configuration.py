"""Provider/model configuration rules for the concrete harnesses."""

import pytest

from openlibr.agent import (
    AgentConfig,
    AgentConfigBuilder,
    Harness,
    ModelEntry,
    ModelSpec,
    ProviderConfig,
    ProviderEntry,
)
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness


pytestmark = pytest.mark.unit


def providers(name="vendor", gateway="https://example.test/v1", api="secret"):
    return ProviderConfig({
        name: ProviderEntry(gateway, api, (ModelEntry("model"),)),
    })


def providerDocument(provider):
    return {
        name: {
            "gateway": entry.gateway,
            "api_key": entry.api_key,
            "models": [
                {
                    key: value
                    for key, value in (
                        ("name", model.name),
                        ("reasoning", model.reasoning),
                        ("context_window", model.context_window),
                        ("max_tokens", model.max_tokens),
                    )
                    if value is not None
                }
                for model in entry.models
            ],
        }
        for name, entry in provider.providers.items()
    }


def config(
    impl, *, provider=None, model=None, options=None, tmp_path=None,
    mode="host",
):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    builder = AgentConfigBuilder()
    if provider is not None:
        loaded = AgentConfig.createFrom(
            tmp_path / "agent",
            {"provider_config": providerDocument(provider)},
            impl=impl,
        )
        builder = AgentConfigBuilder(loaded)
    builder.harness(impl)
    if options is not None:
        builder.harness.options(options)
    builder.env.workspace(work)
    builder.env.mode(mode)
    if model is not None:
        builder.model(model)
    return builder.build()


def test_native_requires_and_reads_the_native_provider_entry(tmp_path):
    cfg = config(
        NativeHarness, provider=providers("native"),
        model=ModelSpec("native", "model"), tmp_path=tmp_path,
    )

    Harness.validate(cfg)
    native = NativeHarness(cfg)

    assert native._base_url == "https://example.test/v1"
    assert native._endpoint == "https://example.test/v1/chat/completions"
    assert native._api_key == "secret"
    native.close()


def test_native_rejects_a_non_native_model_provider(tmp_path):
    with pytest.raises(ValueError, match="Native model provider must be native"):
        config(
            NativeHarness, provider=providers("native"),
            model=ModelSpec("vendor", "model"), tmp_path=tmp_path,
        )


def test_opencode_allows_an_empty_provider_map(tmp_path):
    cfg = config(OpenCodeHarness, tmp_path=tmp_path)

    Harness.validate(cfg)


def test_opencode_resolves_the_cli_from_the_environment_path(
    tmp_path, monkeypatch,
):
    executable = tmp_path / "opencode"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    cfg = config(OpenCodeHarness, tmp_path=tmp_path, mode="sandbox")
    assert not hasattr(OpenCodeHarness, "executable")
    assert OpenCodeHarness.prerequisitePaths(cfg) == (
        ("CLI executable", executable),
    )
    assert not hasattr(NativeHarness, "executable")
