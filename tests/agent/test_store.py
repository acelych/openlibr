"""AgentConfig owns the Agent directory, configuration and model cache."""

import json
import stat

import pytest

from openlibr.agent import (
    AgentConfig,
    AgentConfigConflict,
    AgentConfigRequestError,
    AgentRuntime,
    EnvironmentPolicy,
    Harness,
    HarnessConfig,
    ModelConfig,
    ModelEntry,
    ModelSpec,
    PathConfig,
    ProviderConfig,
    ProviderEntry,
)


pytestmark = pytest.mark.unit


class StoreHarness(Harness):
    """A config-only harness for exercising AgentConfig persistence."""

    name = "store-test"

    def listModels(self):
        return [ModelSpec("vendor", "model")]

    def execute(self) -> None:
        return None


class ProviderStoreHarness(StoreHarness):
    """A config-only harness with a fixed provider contract."""

    name = "store-provider"
    providerRequired = True
    providerId = "store-provider"


def provider(name="vendor", model="model", api_key="secret"):
    return ProviderConfig({
        name: ProviderEntry(
            "https://example.test/v1", api_key, (ModelEntry(model),),
        ),
    })


def configured(tmp_path, *, harness=StoreHarness, providers=None):
    return AgentConfig(
        HarnessConfig(harness),
        provider() if providers is None else providers,
    )


def test_directory_defaults_and_explicit_root(tmp_path, monkeypatch):
    monkeypatch.setattr(AgentConfig, "DEFAULT_ADAPTER", tmp_path / "adapter")
    monkeypatch.delenv(AgentConfig.ENVIRONMENT, raising=False)
    directory = AgentConfig.adapterDirectory()
    assert directory == (tmp_path / "adapter").resolve()
    assert AgentConfig.configPath(directory) == directory / "config.json"
    assert AgentConfig.modelsPath(directory) == directory / "models.json"
    assert AgentConfig.contextDirectory(directory) == directory / "contexts"

    explicit = AgentConfig.adapterDirectory(tmp_path / "explicit")
    assert explicit == (tmp_path / "explicit").resolve()


def test_environment_overrides_the_default_but_explicit_root_wins(tmp_path, monkeypatch):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "from-env"))
    assert AgentConfig.adapterDirectory() == (tmp_path / "from-env").resolve()
    assert AgentConfig.adapterDirectory(tmp_path / "explicit") == (
        tmp_path / "explicit"
    ).resolve()


def test_config_round_trips_provider_values_with_the_explicit_impl(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = configured(tmp_path)
    target = config.saveTo(directory, expectedRevision=None)

    assert target == AgentConfig.configPath(directory)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    document = json.loads(target.read_text(encoding="utf-8"))
    assert set(document) == {"provider_config", "revision"}
    assert document["revision"] == 1
    assert "harness" not in document
    assert document["provider_config"]["vendor"] == {
        "gateway": "https://example.test/v1",
        "api_key": "secret",
        "models": [{"name": "model"}],
    }

    loaded = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert loaded.harness.impl is StoreHarness
    assert loaded.provider_config == config.provider_config
    assert loaded.revision == 1


def test_open_resolves_the_directory_and_the_explicit_impl(tmp_path, monkeypatch):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    configured(tmp_path).saveTo(directory, expectedRevision=None)
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(directory))

    opened = AgentConfig.open(impl=StoreHarness)

    assert opened.harness.impl is StoreHarness
    assert opened.revision == 1

    explicit = AgentConfig.open(tmp_path / "agent", impl=StoreHarness)
    assert explicit.provider_config == opened.provider_config
    assert explicit.revision == 1


def test_config_load_rejects_a_persisted_harness_document(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    document = configured(tmp_path).toDocument()
    document["harness"] = {"impl": StoreHarness.name}
    AgentConfig.ensureDirectory(directory)
    AgentConfig.configPath(directory).write_text(
        json.dumps(document), encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Unknown configuration keys"):
        AgentConfig.loadFrom(directory, impl=StoreHarness)


def test_missing_agent_configuration_fails_closed(tmp_path):
    with pytest.raises(FileNotFoundError, match="Agent configuration not found"):
        AgentConfig.loadFrom(tmp_path / "missing")


def test_config_save_rejects_a_stale_revision_without_overwriting(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")

    configured(tmp_path).saveTo(directory, expectedRevision=None)
    first = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert first.revision == 1
    with pytest.raises(ValueError, match="changed since it was read"):
        configured(tmp_path).saveTo(directory, expectedRevision=None)

    updated = AgentConfig(
        HarnessConfig(StoreHarness), provider(api_key="updated"),
    )
    updated.saveTo(directory, expectedRevision=first.revision)
    second = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert second.revision == 2
    assert second.provider_config.require("vendor").api_key == "updated"

    stale = AgentConfig(
        HarnessConfig(StoreHarness), provider(api_key="stale"),
    )
    with pytest.raises(ValueError, match="changed since it was read"):
        stale.saveTo(directory, expectedRevision=first.revision)
    assert AgentConfig.loadFrom(
        directory, impl=StoreHarness,
    ).provider_config.require("vendor").api_key == "updated"


def test_save_to_without_expected_revision_keeps_the_published_revision(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    configured(tmp_path).saveTo(directory, expectedRevision=None)
    first = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert first.revision == 1

    first.saveTo(directory)
    assert AgentConfig.loadFrom(
        directory, impl=StoreHarness,
    ).revision == 1

    updated = AgentConfig(
        HarnessConfig(StoreHarness), provider(api_key="updated"),
    )
    updated.saveTo(directory)

    loaded = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert loaded.revision == 1
    assert loaded.provider_config.require("vendor").api_key == "updated"


def test_first_configuration_is_created_explicitly_through_agent_config(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    assert AgentConfig.revisionOf(directory) is None

    configured(tmp_path).saveTo(directory, expectedRevision=None)

    assert AgentConfig.revisionOf(directory) == 1
    assert AgentConfig.loadFrom(
        directory, impl=StoreHarness,
    ).harness.impl is StoreHarness
    assert AgentConfig.configPath(directory).is_file()


def test_create_and_update_use_cases_publish_through_agent_config(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    sections = {
        "provider_config": {
            "vendor": {
                "gateway": "https://example.test/v1",
                "api_key": "secret",
                "models": [{"name": "model"}],
            },
        },
    }

    created = AgentConfig.createFrom(
        directory, sections, impl=StoreHarness,
    )

    assert created.revision == 1
    assert created.harness.impl is StoreHarness
    assert created.provider_config.require("vendor").api_key == "secret"

    updated = AgentConfig.updateFrom(
        directory,
        {
            "provider_config": {
                "vendor": {
                    "gateway": "https://example.test/v1",
                    "api_key": "rotated",
                    "models": [{"name": "model"}],
                },
            },
        },
        expectedRevision=created.revision,
        impl=StoreHarness,
    )

    assert updated.revision == 2
    assert updated.provider_config.require("vendor").api_key == "rotated"
    with pytest.raises(AgentConfigConflict):
        AgentConfig.updateFrom(
            directory,
            sections,
            expectedRevision=created.revision,
            impl=StoreHarness,
        )


def test_candidate_validator_runs_before_create_and_update_publish(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    sections = {
        "provider_config": {
            "vendor": {
                "gateway": "https://example.test/v1",
                "api_key": "secret",
            },
        },
    }

    def accept(candidate):
        if "vendor" not in candidate.provider_config:
            raise ValueError("wrong provider")

    created = AgentConfig.createFrom(
        directory,
        sections,
        impl=StoreHarness,
        validateCandidate=accept,
    )
    before = AgentConfig.configPath(directory).read_bytes()

    def reject(candidate):
        raise ValueError("candidate rejected")

    with pytest.raises(ValueError, match="candidate rejected"):
        AgentConfig.updateFrom(
            directory,
            {
                "provider_config": {
                    "vendor": {
                        "gateway": "https://example.test/v1",
                        "api_key": "rotated",
                    },
                },
            },
            expectedRevision=created.revision,
            impl=StoreHarness,
            validateCandidate=reject,
        )
    assert AgentConfig.configPath(directory).read_bytes() == before
    assert AgentConfig.revisionOf(directory) == created.revision


def test_contexts_and_products_project_the_agent_owned_view(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    contexts = AgentConfig.contextDirectory(directory)
    contexts.mkdir(parents=True)
    (contexts / "second.json").write_text("{}", encoding="utf-8")
    (contexts / "first.json").write_text("{}", encoding="utf-8")
    (contexts / "ignored.txt").write_text("{}", encoding="utf-8")

    assert AgentConfig.contexts(directory) == ["first", "second"]
    assert AgentConfig.products({StoreHarness.name: StoreHarness}) == [{
        "name": StoreHarness.name,
        "description": StoreHarness.__doc__.strip().splitlines()[0],
        "providerRequired": False,
        "providerId": None,
    }]
    assert AgentConfig.products({
        ProviderStoreHarness.name: ProviderStoreHarness,
    }) == [{
        "name": ProviderStoreHarness.name,
        "description": ProviderStoreHarness.__doc__.strip().splitlines()[0],
        "providerRequired": True,
        "providerId": "store-provider",
    }]


def test_base_validate_enforces_the_declared_provider_contract(tmp_path):
    missing = AgentConfig(HarnessConfig(ProviderStoreHarness))
    with pytest.raises(ValueError, match="requires a provider configuration"):
        missing.toBuilder().build()

    wrong = AgentConfig(
        HarnessConfig(ProviderStoreHarness), provider("other-provider"),
    )
    with pytest.raises(ValueError, match="requires provider id 'store-provider'"):
        wrong.toBuilder().build()

    valid = AgentConfig(
        HarnessConfig(ProviderStoreHarness), provider("store-provider"),
    )
    built = valid.toBuilder().build()
    assert built.harness.impl is ProviderStoreHarness
    assert built.provider_config.require(
        "store-provider",
    ).gateway == "https://example.test/v1"


def test_create_from_publishes_provider_configuration_only(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    created = AgentConfig.createFrom(
        directory,
        {
            "provider_config": {
                "store-provider": {
                    "gateway": "https://example.test/v1",
                    "api_key": "secret",
                },
            },
        },
        impl=ProviderStoreHarness,
    )

    assert created.provider_config.require("store-provider").api_key == "secret"
    assert set(json.loads(
        AgentConfig.configPath(directory).read_text(encoding="utf-8"),
    )) == {"provider_config", "revision"}

    with pytest.raises(AgentConfigRequestError, match="Unsupported"):
        AgentConfig.createFrom(
            directory, {"harness": {"impl": ProviderStoreHarness.name}},
            impl=ProviderStoreHarness,
        )


@pytest.mark.parametrize("invalidProviderId", ["bad id", "bad\tid", " "])
def test_harness_provider_id_metadata_reuses_provider_id_rules(invalidProviderId):
    with pytest.raises(TypeError, match="providerId"):

        class InvalidProviderIdHarness(Harness):
            name = "invalid-provider-id"
            providerRequired = True
            providerId = invalidProviderId

            def listModels(self):
                return []

            def execute(self) -> None:
                return None


def test_discover_models_refreshes_the_owned_cache(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    configured(tmp_path).saveTo(directory, expectedRevision=None)

    config = AgentConfig.loadFrom(directory, impl=StoreHarness)
    snapshot = config.refreshModels(directory)

    assert snapshot.specs == (ModelSpec("vendor", "model"),)
    assert snapshot.harness == StoreHarness.name
    assert config.models(directory) == snapshot
    assert AgentConfig.loadModels(directory) == snapshot


def test_models_property_is_undiscovered_without_a_cache(tmp_path):
    config = configured(tmp_path)

    assert config.models(tmp_path / "agent").discovered is False
    assert config.models(tmp_path / "agent").stale is True
    assert config.models(tmp_path / "agent").specs == ()


def test_model_cache_refuses_to_persist_an_undiscovered_snapshot(tmp_path):
    snapshot = ModelConfig((ModelSpec("vendor", "model"),))
    target = tmp_path / "models.json"

    assert snapshot.discovered is False
    with pytest.raises(ValueError, match="discovery timestamp"):
        snapshot.save(target)
    with pytest.raises(ValueError, match="discovery timestamp"):
        snapshot.toDocument()
    assert not target.exists()


def test_model_cache_document_round_trips_only_when_discovered(tmp_path):
    snapshot = ModelConfig(
        (ModelSpec("vendor", "model", "high"),),
        discoveredAt="2026-11-16T00:00:00+00:00",
        harness="store-test",
    )
    target = snapshot.save(tmp_path / "models.json")

    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert ModelConfig.load(target) == snapshot
    assert ModelConfig.fromDocument(snapshot.toDocument()) == snapshot
    assert ModelConfig.requireFresh(target) == snapshot


def test_model_cache_document_rejects_a_missing_discovery_timestamp(tmp_path):
    target = tmp_path / "models.json"
    target.write_text(
        json.dumps({
            "schemaVersion": ModelConfig.SCHEMA_VERSION,
            "harness": None,
            "discoveredAt": None,
            "stale": False,
            "models": [],
        }),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="discovery timestamp"):
        ModelConfig.load(target)
    with pytest.raises(ValueError, match="discovery timestamp"):
        ModelConfig.requireFresh(target)


def test_model_cache_invalidate_preserves_discovery_and_rejects_as_stale(tmp_path):
    snapshot = ModelConfig(
        (ModelSpec("vendor", "model"),),
        discoveredAt="2026-11-16T00:00:00+00:00",
        harness="store-test",
    )
    target = snapshot.save(tmp_path / "models.json")

    invalidated = ModelConfig.invalidate(target)

    assert invalidated is not None
    assert invalidated.discoveredAt == snapshot.discoveredAt
    assert invalidated.stale is True
    with pytest.raises(ValueError, match="stale"):
        ModelConfig.requireFresh(target)


def test_model_cache_round_trips_without_credentials(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    models = (
        ModelSpec("vendor", "first"),
        ModelSpec("vendor", "second", "high"),
    )

    target = AgentConfig.saveModels(models, root=directory, harness="store-test")

    assert target == AgentConfig.modelsPath(directory)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document == {
        "schemaVersion": 1,
        "harness": "store-test",
        "discoveredAt": document["discoveredAt"],
        "stale": False,
        "models": [
            {"provider": "vendor", "name": "first", "reasoning": None},
            {"provider": "vendor", "name": "second", "reasoning": "high"},
        ],
    }
    assert "api" not in target.read_text(encoding="utf-8").lower()
    snapshot = AgentConfig.loadModels(directory)
    assert snapshot.specs == models
    assert snapshot.harness == "store-test"
    assert snapshot.stale is False
    assert AgentConfig.requireFreshModels(directory) == snapshot


def test_model_cache_invalidation_and_missing_errors(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    with pytest.raises(FileNotFoundError, match="not found"):
        AgentConfig.requireFreshModels(directory)
    assert AgentConfig.invalidateModels(root=directory) is None

    AgentConfig.saveModels(
        [ModelSpec("vendor", "model")], root=directory, harness="store-test",
    )
    invalidated = AgentConfig.invalidateModels(root=directory)

    assert invalidated.stale is True
    assert AgentConfig.loadModels(directory).stale is True
    with pytest.raises(ValueError, match="stale"):
        AgentConfig.requireFreshModels(directory)


def test_malformed_model_cache_fails_closed(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    directory.mkdir(parents=True)
    AgentConfig.modelsPath(directory).write_text(
        '{"schemaVersion": 1, "models": [{"name": 1}]}',
    )

    with pytest.raises(ValueError, match="provider and name"):
        AgentConfig.loadModels(directory)


def test_model_cache_invalidation_repairs_a_corrupt_cache(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    directory.mkdir(parents=True)
    AgentConfig.modelsPath(directory).write_text("{not json", encoding="utf-8")

    invalidated = AgentConfig.invalidateModels(root=directory, harness="store-test")

    assert invalidated is not None
    assert invalidated.stale is True
    assert invalidated.specs == ()
    assert invalidated.harness == "store-test"
    assert AgentConfig.loadModels(directory).stale is True


def test_save_to_repairs_a_corrupt_cache_and_marks_it_stale(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    configured(tmp_path).saveTo(directory, expectedRevision=None)
    AgentConfig.saveModels(
        [ModelSpec("vendor", "model")],
        root=directory, harness=StoreHarness.name,
    )
    AgentConfig.modelsPath(directory).write_text("{not json", encoding="utf-8")

    AgentConfig(
        HarnessConfig(StoreHarness), provider(api_key="second"),
    ).saveTo(directory)

    loaded = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert loaded.provider_config.require("vendor").api_key == "second"
    snapshot = AgentConfig.loadModels(directory)
    assert snapshot.stale is True
    assert snapshot.specs == ()
    assert snapshot.harness == StoreHarness.name


def test_save_to_keeps_the_configuration_when_cache_invalidation_fails(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    configured(tmp_path).saveTo(directory, expectedRevision=None)
    modelsPath = AgentConfig.modelsPath(directory)
    modelsPath.parent.mkdir(parents=True, exist_ok=True)
    modelsPath.mkdir()

    AgentConfig(
        HarnessConfig(StoreHarness), provider(api_key="second"),
    ).saveTo(directory)

    loaded = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert loaded.provider_config.require("vendor").api_key == "second"
    assert AgentConfig.configPath(directory).is_file()


def test_config_write_failure_leaves_the_fresh_cache_unchanged(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    configured(tmp_path).saveTo(directory, expectedRevision=None)
    AgentConfig.saveModels(
        [ModelSpec("vendor", "model")],
        root=directory, harness=StoreHarness.name,
    )
    before = AgentConfig.loadModels(directory)
    configPath = AgentConfig.configPath(directory)
    configPath.unlink()
    configPath.mkdir()

    with pytest.raises(OSError):
        AgentConfig(
            HarnessConfig(StoreHarness), provider(api_key="second"),
        ).saveTo(directory)

    snapshot = AgentConfig.loadModels(directory)
    assert snapshot is not None
    assert snapshot.stale is False
    assert snapshot.specs == before.specs


def test_save_updates_the_configurations_own_revision(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = configured(tmp_path)
    assert config.revision == 0

    config.saveTo(directory, expectedRevision=None)
    assert config.revision == 1
    config.saveTo(directory, expectedRevision=1)
    assert config.revision == 2
    assert AgentConfig.revisionOf(directory) == 2


def test_save_refuses_a_harness_less_configuration(tmp_path):
    config = AgentConfig(provider_config=provider())
    with pytest.raises(ValueError, match="without a harness impl"):
        config.save(tmp_path / "config.json")
    assert not (tmp_path / "config.json").exists()


def test_refresh_models_uses_the_explicit_runtime(tmp_path, monkeypatch):
    seen = []
    original = StoreHarness.listModels

    def capture(self):
        seen.append(self.runtime)
        return original(self)

    monkeypatch.setattr(StoreHarness, "listModels", capture)
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = configured(tmp_path)
    (tmp_path / "work").mkdir()
    runtime = AgentRuntime(
        PathConfig(tmp_path / "work", directory), {"TOKEN": "value"},
        EnvironmentPolicy(mode="host", network=False),
    )

    snapshot = config.refreshModels(directory, runtime=runtime)

    assert seen == [runtime]
    assert snapshot.harness == StoreHarness.name
