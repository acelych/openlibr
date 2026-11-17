"""Agent configuration values, provider documents and runtime separation."""

import pytest

from openlibr.agent import (
    AgentConfig,
    AgentConfigBuilder,
    AgentConfigRequestError,
    AgentRuntime,
    EnvironmentPolicy,
    Harness,
    HarnessConfig,
    ModelEntry,
    ProviderConfig,
    ProviderEntry,
)
from openlibr.agent.harness.entry import OpenCodeHarness


pytestmark = pytest.mark.unit


def providerConfig(*, name="vendor", model="model"):
    return ProviderConfig({
        name: ProviderEntry(
            "https://example.test/v1",
            "secret",
            (ModelEntry(model, "high", 128000, 8192),),
        ),
    })


def test_document_has_only_provider_config_and_revision():
    config = AgentConfig(
        HarnessConfig(OpenCodeHarness), providerConfig(), 3,
    )

    document = config.toDocument()

    assert set(document) == {"provider_config", "revision"}
    assert document["provider_config"]["vendor"] == {
        "gateway": "https://example.test/v1",
        "api_key": "secret",
        "models": [{
            "name": "model",
            "reasoning": "high",
            "context_window": 128000,
            "max_tokens": 8192,
        }],
    }
    assert document["revision"] == 3


def test_document_round_trip_preserves_provider_values():
    config = AgentConfig(HarnessConfig(OpenCodeHarness), providerConfig())
    reloaded = AgentConfig.fromDocument(
        config.toDocument(), impl=OpenCodeHarness,
    )

    assert reloaded.harness.impl is OpenCodeHarness
    entry = reloaded.provider_config.require("vendor")
    assert entry.gateway == "https://example.test/v1"
    assert entry.api_key == "secret"
    assert entry.models == (ModelEntry("model", "high", 128000, 8192),)


def test_legacy_and_runtime_keys_are_rejected_by_the_document():
    base = AgentConfig(HarnessConfig(OpenCodeHarness), ProviderConfig()).toDocument()
    for key in ("harness", "schemaVersion", "paths", "environment", "exec"):
        document = dict(base)
        document[key] = {}
        with pytest.raises(ValueError, match="Unknown configuration keys"):
            AgentConfig.fromDocument(
                document, impl=OpenCodeHarness,
            )


def test_provider_and_model_validation():
    with pytest.raises(ValueError, match="gateway"):
        ProviderEntry("ftp://example.test/v1", "secret")
    with pytest.raises(ValueError, match="api_key"):
        ProviderEntry("https://example.test/v1", "")
    with pytest.raises(ValueError, match="Duplicate model name"):
        ProviderEntry(
            "https://example.test/v1", "secret",
            (ModelEntry("model"), ModelEntry("model")),
        )
    with pytest.raises(ValueError, match="positive integer"):
        ModelEntry("model", context_window=0)
    with pytest.raises(ValueError, match="nonempty string"):
        ModelEntry("")


def test_provider_map_key_is_the_provider_name():
    config = providerConfig(name="cannbot")

    assert list(config.providers) == ["cannbot"]
    assert "cannbot" in config
    assert config.get("cannbot").gateway == "https://example.test/v1"


def test_builder_loads_provider_configuration_from_the_agent_directory(tmp_path):
    directory = tmp_path / "agent"
    AgentConfig(
        HarnessConfig(OpenCodeHarness), providerConfig(), 4,
    ).saveTo(directory)
    builder = AgentConfigBuilder().harness(OpenCodeHarness)
    builder.paths.adapter(directory)

    built = builder.build()

    assert built.provider_config.require("vendor").api_key == "secret"
    assert built.revision == 0


def test_builder_copies_an_explicit_provider_configuration():
    source = AgentConfig(
        HarnessConfig(OpenCodeHarness), providerConfig(), 2,
    )

    copied = AgentConfigBuilder(source)

    assert copied.build().provider_config == source.provider_config


def test_runtime_values_are_not_part_of_agent_config(tmp_path):
    builder = AgentConfigBuilder().harness(OpenCodeHarness)
    builder.paths.workspace(tmp_path / "work")
    builder.paths.adapter(tmp_path / "adapter")
    builder.environment.set("KEY", "value")
    builder.exec.policy(EnvironmentPolicy(mode="sandbox"))

    config = builder.build()
    runtime = builder.runtime()

    assert isinstance(runtime, AgentRuntime)
    assert runtime.paths.workspace == (tmp_path / "work").resolve()
    assert runtime.environment == {"KEY": "value"}
    assert runtime.exec.mode == "sandbox"
    assert not hasattr(config, "paths")
    assert not hasattr(config, "environment")
    assert not hasattr(config, "exec")
    assert "paths" not in config.toDocument()


def test_harness_config_only_keeps_impl():
    group = HarnessConfig(OpenCodeHarness)

    assert group.impl is OpenCodeHarness
    for name in (
        "provider", "executable", "config_file", "environment", "options",
    ):
        assert not hasattr(group, name)


def test_document_rejects_duplicate_json_keys(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        '{"harness":{"impl":"opencode"},'
        '"provider_config":{"vendor":{"gateway":"https://example.test/v1",'
        '"api_key":"one"},"vendor":{"gateway":"https://example.test/v1",'
        '"api_key":"two"}},"revision":0}',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Duplicate configuration key"):
        AgentConfig.load(path, implementations={"opencode": OpenCodeHarness})


def test_provider_configuration_is_not_mutated_through_the_snapshot():
    config = providerConfig()

    providers = config.providers
    with pytest.raises(TypeError):
        providers["other"] = ProviderEntry("https://example.test/v1", "secret")
    assert list(config.providers) == ["vendor"]


def test_with_sections_updates_provider_configuration_only():
    config = AgentConfig(HarnessConfig(OpenCodeHarness), ProviderConfig())

    candidate = config.withSections({
        "provider_config": {
            "vendor": {
                "gateway": "https://example.test/v1",
                "api_key": "secret",
                "models": [{"name": "model"}],
            },
        },
    })

    assert candidate.provider_config.require("vendor").models == (
        ModelEntry("model"),
    )
    with pytest.raises(AgentConfigRequestError, match="Unsupported"):
        config.withSections({"paths": {"workspace": "/tmp"}})


class PrepareEchoHarness(Harness):
    name = "prepare-echo-test"

    def listModels(self):
        return []

    def _executeNative(self) -> None:
        return None


class PrepareHarness(Harness):
    name = "prepare-harness-test"
    observations: list[tuple] = []

    @classmethod
    def _configure(
        cls, rootBuilder, *, environment=None, paths=None,
        configDirectory=None, settings=None,
    ) -> None:
        cls.observations.append(
            (dict(environment or {}), paths, configDirectory, settings),
        )

    def listModels(self):
        return []

    def _executeNative(self) -> None:
        return None


def test_prepare_copies_values_without_reconstructing_a_builder_subclass():
    class CustomBuilder(AgentConfigBuilder):
        def __init__(self, *, environment):
            super().__init__()
            self.harness(PrepareEchoHarness)
            self.environment.set("SETUP", environment)

    builder = CustomBuilder(environment="keep this setup")
    prepared = Harness.prepare(builder)
    assert prepared.harness.impl is PrepareEchoHarness
    assert builder.build().harness.impl is PrepareEchoHarness
    assert builder.environment() == {"SETUP": "keep this setup"}


def test_prepare_copies_the_builder_and_merges_the_environment(tmp_path):
    PrepareHarness.observations.clear()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    builder = (
        AgentConfig.builder()
        .paths.workspace(workspace)
        .paths.adapter(tmp_path / "adapter")
        .exec.mode("host")
        .exec.temp_root(tmp_path / "runs")
        .exec.artifact_directory(tmp_path / "artifacts")
        .harness(PrepareHarness)
    )
    builder.environment.update({"ROOT": "1"})
    settings = {"setting": True}

    config = Harness.prepare(
        builder,
        paths={"named": "value"},
        configDirectory=tmp_path,
        settings=settings,
    )

    assert config.harness.impl is PrepareHarness
    assert PrepareHarness.observations == [
        (
            {"ROOT": "1"},
            {"named": "value"},
            tmp_path,
            settings,
        ),
    ]
    assert builder.environment() == {"ROOT": "1"}
