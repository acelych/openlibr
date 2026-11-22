"""AgentConfig owns the Agent directory, configuration and model cache."""

import json
import stat

import pytest

from openlibr.agent import (
    AgentConfig,
    AgentConfigBuilder,
    AgentConfigConflict,
    AgentConfigRequestError,
    EnvConfig,
    Harness,
    ModelConfig,
    ModelEntry,
    ModelSpec,
    ProviderConfig,
    ProviderEntry,
)


pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def isolatedAdapterHome(tmp_path, monkeypatch):
    directory = tmp_path / "agent"
    monkeypatch.setattr(AgentConfig, "DEFAULT_ADAPTER", directory)
    monkeypatch.delenv(AgentConfig.ENVIRONMENT, raising=False)
    return directory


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


class DiscoveryHarness:
    """A minimal discovery target; AgentConfig owns the cfg it receives."""

    name = "store-test"

    def __init__(self, cfg):
        self.cfg = cfg
        self.closed = False

    def listModels(self):
        return [ModelSpec("vendor", "model")]

    def close(self):
        self.closed = True


def provider(name="vendor", model="model", api_key="secret"):
    return ProviderConfig({
        name: ProviderEntry(
            "https://example.test/v1", api_key, (ModelEntry(model),),
        ),
    })


def providerSections(providers):
    sections = {}
    for name, entry in providers.providers.items():
        sections[name] = {
            "gateway": entry.gateway,
            "api_key": entry.api_key,
            "models": [
                {
                    "name": model.name,
                    **(
                        {"reasoning": model.reasoning}
                        if model.reasoning is not None else {}
                    ),
                    **(
                        {"context_window": model.context_window}
                        if model.context_window is not None else {}
                    ),
                    **(
                        {"max_tokens": model.max_tokens}
                        if model.max_tokens is not None else {}
                    ),
                }
                for model in entry.models
            ],
        }
    return sections


def publish(directory, *, harness=StoreHarness, providers=None):
    return AgentConfig.createFrom(
        directory,
        {"provider_config": providerSections(
            provider() if providers is None else providers,
        )},
        impl=harness,
    )


def loadWith(directory, impl=None, *, providers=None):
    publish(directory, providers=providers)
    return AgentConfig.loadFrom(directory, impl=impl)


def test_direct_agent_config_construction_is_rejected():
    with pytest.raises(TypeError, match="cannot be constructed directly"):
        AgentConfig()
    with pytest.raises(TypeError, match="AgentConfigBuilder"):
        AgentConfig(StoreHarness)


def test_builder_seed_keeps_revision_zero_and_directory_identity(tmp_path):
    first = AgentConfig.adapterDirectory(tmp_path / "first")
    second = AgentConfig.adapterDirectory(tmp_path / "second")
    published = publish(first)

    seeded = AgentConfig.loadFrom(first, impl=StoreHarness).toBuilder().build()

    assert published.revision == 1
    assert seeded.revision == 0
    assert seeded.adapter_home == first
    assert seeded.adapter_home != second
    assert seeded.provider_config.require("vendor").api_key == "secret"
    assert seeded.env.requested_workspace is None
    assert seeded.env.owns_workspace is False

    seeded.saveModels(
        [ModelSpec("vendor", "model")], harness=StoreHarness.name,
    )
    assert seeded.loadModels() is not None
    assert not (second / "models.json").exists()


def test_model_cache_identity_follows_the_configuration_directory(tmp_path):
    first = AgentConfig.adapterDirectory(tmp_path / "first")
    second = AgentConfig.adapterDirectory(tmp_path / "second")
    firstConfig = loadWith(first, StoreHarness)
    secondConfig = loadWith(second, StoreHarness)

    firstConfig.saveModels(
        [ModelSpec("vendor", "model")], harness=StoreHarness.name,
    )

    assert firstConfig.loadModels().specs == (ModelSpec("vendor", "model"),)
    assert secondConfig.loadModels() is None


def test_directory_defaults_and_explicit_root(tmp_path, monkeypatch):
    monkeypatch.setattr(AgentConfig, "DEFAULT_ADAPTER", tmp_path / "adapter")
    monkeypatch.delenv(AgentConfig.ENVIRONMENT, raising=False)
    directory = AgentConfig.adapterDirectory()
    assert directory == tmp_path / "adapter"
    config = AgentConfigBuilder().harness(StoreHarness).build()
    assert config.adapter_home == directory
    assert config.configPath() == directory / "config.json"
    assert config.modelsPath() == directory / "models.json"
    assert config.contextDirectory() == directory / "contexts"

    explicit = AgentConfig.adapterDirectory(tmp_path / "explicit")
    assert explicit == tmp_path / "explicit"


def test_directory_layout_constants_locate_paths_without_loading(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "absent")
    assert AgentConfig.CONFIG_FILENAME == "config.json"
    assert AgentConfig.MODELS_FILENAME == "models.json"
    assert AgentConfig.CONTEXTS_DIRECTORY == "contexts"
    assert directory / AgentConfig.CONFIG_FILENAME == (
        tmp_path / "absent" / "config.json"
    )
    assert directory / AgentConfig.MODELS_FILENAME == (
        tmp_path / "absent" / "models.json"
    )
    assert directory / AgentConfig.CONTEXTS_DIRECTORY == (
        tmp_path / "absent" / "contexts"
    )
    assert AgentConfig.revisionOf(directory) is None
    with pytest.raises(FileNotFoundError):
        AgentConfig.loadFrom(directory)

    config = AgentConfigBuilder().harness(StoreHarness).build()
    assert config.configPath() == (
        config.adapter_home / AgentConfig.CONFIG_FILENAME
    )
    assert config.modelsPath() == (
        config.adapter_home / AgentConfig.MODELS_FILENAME
    )
    assert config.contextDirectory() == (
        config.adapter_home / AgentConfig.CONTEXTS_DIRECTORY
    )


def test_environment_overrides_the_default_but_explicit_root_wins(tmp_path, monkeypatch):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "from-env"))
    assert AgentConfig.adapterDirectory() == tmp_path / "from-env"
    assert AgentConfig.adapterDirectory(tmp_path / "explicit") == (
        tmp_path / "explicit"
    )


def test_config_round_trips_provider_values_with_the_explicit_impl(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = publish(directory)
    target = config.configPath()

    assert target == directory / "config.json"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    document = json.loads(target.read_text(encoding="utf-8"))
    assert set(document) == {"provider_config", "revision"}
    assert document["revision"] == 1
    assert "harness" not in document
    assert "env" not in document
    assert document["provider_config"]["vendor"] == {
        "gateway": "https://example.test/v1",
        "api_key": "secret",
        "models": [{"name": "model"}],
    }

    loaded = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert loaded.harness.impl is StoreHarness
    assert loaded.provider_config == config.provider_config
    assert loaded.revision == 1
    assert loaded.adapter_home == directory


def test_open_resolves_the_directory_and_the_explicit_impl(tmp_path, monkeypatch):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    publish(directory)
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(directory))

    opened = AgentConfig.open(impl=StoreHarness)

    assert opened.harness.impl is StoreHarness
    assert opened.revision == 1
    assert opened.adapter_home == directory

    explicit = AgentConfig.open(tmp_path / "agent", impl=StoreHarness)
    assert explicit.provider_config == opened.provider_config
    assert explicit.revision == 1
    assert explicit.adapter_home == directory


def test_config_load_rejects_a_persisted_harness_document(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = publish(directory)
    path = config.configPath()
    document = json.loads(path.read_text(encoding="utf-8"))
    document["harness"] = {"impl": StoreHarness.name}
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ValueError, match="Unknown configuration keys"):
        AgentConfig.loadFrom(directory, impl=StoreHarness)


def test_missing_agent_configuration_fails_closed(tmp_path):
    with pytest.raises(FileNotFoundError, match="Agent configuration not found"):
        AgentConfig.loadFrom(tmp_path / "missing")


def test_config_save_rejects_a_stale_revision_without_overwriting(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")

    publish(directory)
    first = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert first.revision == 1
    with pytest.raises(ValueError, match="changed since it was read"):
        publish(directory)

    updated = AgentConfig.updateFrom(
        directory,
        {"provider_config": providerSections(provider(api_key="updated"))},
        expectedRevision=first.revision,
        impl=StoreHarness,
    )
    second = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert updated.revision == 2
    assert second.revision == 2
    assert second.provider_config.require("vendor").api_key == "updated"

    with pytest.raises(ValueError, match="changed since it was read"):
        AgentConfig.updateFrom(
            directory,
            {"provider_config": providerSections(provider(api_key="stale"))},
            expectedRevision=first.revision,
            impl=StoreHarness,
        )
    assert AgentConfig.loadFrom(
        directory, impl=StoreHarness,
    ).provider_config.require("vendor").api_key == "updated"


def test_save_to_without_expected_revision_keeps_the_published_revision(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    publish(directory)
    first = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert first.revision == 1

    first.saveTo()
    assert AgentConfig.loadFrom(
        directory, impl=StoreHarness,
    ).revision == 1

    AgentConfig.updateFrom(
        directory,
        {"provider_config": providerSections(provider(api_key="updated"))},
        expectedRevision=first.revision,
        impl=StoreHarness,
    )

    loaded = AgentConfig.loadFrom(directory, impl=StoreHarness)
    loaded.saveTo()
    reloaded = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert reloaded.revision == 2
    assert reloaded.provider_config.require("vendor").api_key == "updated"


def test_first_configuration_is_created_explicitly_through_agent_config(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    assert AgentConfig.revisionOf(directory) is None

    AgentConfigBuilder().harness(StoreHarness).build().saveTo(
        expectedRevision=None,
    )

    assert AgentConfig.revisionOf(directory) == 1
    assert AgentConfig.loadFrom(
        directory, impl=StoreHarness,
    ).harness.impl is StoreHarness
    assert AgentConfig.loadFrom(directory).configPath().is_file()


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
    before = created.configPath().read_bytes()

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
    assert created.configPath().read_bytes() == before
    assert AgentConfig.revisionOf(directory) == created.revision


def test_contexts_and_products_project_the_agent_owned_view(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = AgentConfigBuilder().harness(StoreHarness).build()
    contexts = config.contextDirectory()
    contexts.mkdir(parents=True)
    (contexts / "second.json").write_text("{}", encoding="utf-8")
    (contexts / "first.json").write_text("{}", encoding="utf-8")
    (contexts / "ignored.txt").write_text("{}", encoding="utf-8")

    assert config.contexts() == ["first", "second"]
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
    with pytest.raises(ValueError, match="requires a provider configuration"):
        AgentConfigBuilder().harness(ProviderStoreHarness).build()

    wrongDirectory = AgentConfig.adapterDirectory(tmp_path / "wrong")
    publish(wrongDirectory, providers=provider("other-provider"))
    wrong = AgentConfig.loadFrom(wrongDirectory, impl=ProviderStoreHarness)
    with pytest.raises(ValueError, match="requires provider id 'store-provider'"):
        wrong.toBuilder().build()

    validDirectory = AgentConfig.adapterDirectory(tmp_path / "valid")
    publish(
        validDirectory,
        harness=ProviderStoreHarness,
        providers=provider("store-provider"),
    )
    built = AgentConfig.loadFrom(
        validDirectory, impl=ProviderStoreHarness,
    ).toBuilder().build()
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
        created.configPath().read_text(encoding="utf-8"),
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
    config = loadWith(
        directory, DiscoveryHarness, providers=ProviderConfig(),
    )

    snapshot = config.refreshModels()

    assert snapshot.specs == (ModelSpec("vendor", "model"),)
    assert snapshot.harness == DiscoveryHarness.name
    assert config.models() == snapshot
    assert config.loadModels() == snapshot


def test_models_property_is_undiscovered_without_a_cache(tmp_path):
    config = AgentConfigBuilder().harness(StoreHarness).build()

    assert config.models().discovered is False
    assert config.models().stale is True
    assert config.models().specs == ()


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
    config = AgentConfigBuilder().harness(StoreHarness).build()
    models = (
        ModelSpec("vendor", "first"),
        ModelSpec("vendor", "second", "high"),
    )

    target = config.saveModels(models, harness="store-test")

    assert target == config.modelsPath()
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
    snapshot = config.loadModels()
    assert snapshot.specs == models
    assert snapshot.harness == "store-test"
    assert snapshot.stale is False
    assert config.requireFreshModels() == snapshot


def test_model_cache_invalidation_and_missing_errors(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = AgentConfigBuilder().harness(StoreHarness).build()
    with pytest.raises(FileNotFoundError, match="not found"):
        config.requireFreshModels()
    assert config.invalidateModels() is None

    config.saveModels(
        [ModelSpec("vendor", "model")], harness="store-test",
    )
    invalidated = config.invalidateModels()

    assert invalidated.stale is True
    assert config.loadModels().stale is True
    with pytest.raises(ValueError, match="stale"):
        config.requireFreshModels()


def test_malformed_model_cache_fails_closed(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = AgentConfigBuilder().harness(StoreHarness).build()
    directory.mkdir(parents=True)
    config.modelsPath().write_text(
        '{"schemaVersion": 1, "models": [{"name": 1}]}',
    )

    with pytest.raises(ValueError, match="provider and name"):
        config.loadModels()


def test_model_cache_invalidation_repairs_a_corrupt_cache(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = AgentConfigBuilder().harness(StoreHarness).build()
    directory.mkdir(parents=True)
    config.modelsPath().write_text("{not json", encoding="utf-8")

    invalidated = config.invalidateModels(harness="store-test")

    assert invalidated is not None
    assert invalidated.stale is True
    assert invalidated.specs == ()
    assert invalidated.harness == "store-test"
    assert config.loadModels().stale is True


def test_save_to_repairs_a_corrupt_cache_and_marks_it_stale(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    created = publish(directory)
    config = AgentConfig.loadFrom(directory, impl=StoreHarness)
    config.saveModels(
        [ModelSpec("vendor", "model")], harness=StoreHarness.name,
    )
    config.modelsPath().write_text("{not json", encoding="utf-8")

    AgentConfig.updateFrom(
        directory,
        {"provider_config": providerSections(provider(api_key="second"))},
        expectedRevision=created.revision,
        impl=StoreHarness,
    )

    loaded = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert loaded.provider_config.require("vendor").api_key == "second"
    snapshot = loaded.loadModels()
    assert snapshot.stale is True
    assert snapshot.specs == ()
    assert snapshot.harness == StoreHarness.name


def test_save_to_keeps_the_configuration_when_cache_invalidation_fails(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    created = publish(directory)
    config = AgentConfig.loadFrom(directory, impl=StoreHarness)
    modelsPath = config.modelsPath()
    modelsPath.parent.mkdir(parents=True, exist_ok=True)
    modelsPath.mkdir()

    AgentConfig.updateFrom(
        directory,
        {"provider_config": providerSections(provider(api_key="second"))},
        expectedRevision=created.revision,
        impl=StoreHarness,
    )

    loaded = AgentConfig.loadFrom(directory, impl=StoreHarness)
    assert loaded.provider_config.require("vendor").api_key == "second"
    assert loaded.configPath().is_file()


def test_config_write_failure_leaves_the_fresh_cache_unchanged(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    publish(directory)
    config = AgentConfig.loadFrom(directory, impl=StoreHarness)
    config.saveModels(
        [ModelSpec("vendor", "model")], harness=StoreHarness.name,
    )
    before = config.loadModels()
    configPath = config.configPath()
    configPath.unlink()
    configPath.mkdir()

    with pytest.raises(OSError):
        config.saveTo()

    snapshot = config.loadModels()
    assert snapshot is not None
    assert snapshot.stale is False
    assert snapshot.specs == before.specs


def test_save_updates_the_configurations_own_revision(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = AgentConfigBuilder().harness(StoreHarness).build()
    assert config.revision == 0

    config.saveTo(expectedRevision=None)
    assert config.revision == 1
    config.saveTo(expectedRevision=1)
    assert config.revision == 2
    assert AgentConfig.revisionOf(directory) == 2


def test_save_refuses_a_harness_less_configuration(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    publish(directory)
    config = AgentConfig.loadFrom(directory)
    config.configPath().unlink()
    with pytest.raises(ValueError, match="without a harness impl"):
        config.save()
    assert not config.configPath().exists()


def test_refresh_models_uses_the_explicit_environment(tmp_path):
    seen = []

    class CapturingHarness(DiscoveryHarness):
        def listModels(self):
            seen.append(self.cfg)
            return super().listModels()

    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = loadWith(
        directory, CapturingHarness, providers=ProviderConfig(),
    )
    (tmp_path / "work").mkdir()
    env = EnvConfig(tmp_path / "work", env_vals={"TOKEN": "value"}, mode="host")

    snapshot = config.refreshModels(env)

    assert len(seen) == 1
    assert seen[0].env is not env
    assert seen[0].env.requested_workspace == tmp_path / "work"
    assert seen[0].env.env_vals == {"TOKEN": "value"}
    assert seen[0].env.mode == "host"
    assert (tmp_path / "work").is_dir()
    assert snapshot.harness == CapturingHarness.name


def test_refresh_models_releases_its_own_resources_on_success(tmp_path):
    created = []

    class OwnedDiscoveryHarness:
        name = "owned-discovery"

        def __init__(self, cfg):
            self.cfg = cfg
            self.workspace = cfg.env.workspace
            self.closed = False
            created.append(self)

        def listModels(self):
            return [ModelSpec("vendor", "model")]

        def close(self):
            self.closed = True

    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = loadWith(
        directory, OwnedDiscoveryHarness, providers=ProviderConfig(),
    )

    snapshot = config.refreshModels()

    assert len(created) == 1
    assert created[0].closed is True
    assert not created[0].workspace.exists()
    assert config.env.owns_workspace is False
    assert snapshot.specs == (ModelSpec("vendor", "model"),)


def test_refresh_models_releases_resources_when_construction_fails(tmp_path):
    workspaces = []

    class BrokenDiscoveryHarness:
        name = "broken-discovery"

        def __init__(self, cfg):
            self.workspace = cfg.env.workspace
            workspaces.append(self.workspace)
            raise RuntimeError("construction failed")

        def listModels(self):
            return []

    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = loadWith(
        directory, BrokenDiscoveryHarness, providers=ProviderConfig(),
    )

    with pytest.raises(RuntimeError, match="construction failed"):
        config.refreshModels()

    assert len(workspaces) == 1
    assert not workspaces[0].exists()


def test_refresh_models_releases_resources_when_discovery_fails(tmp_path):
    created = []

    class FailingDiscoveryHarness(DiscoveryHarness):
        def __init__(self, cfg):
            super().__init__(cfg)
            self.workspace = cfg.env.workspace
            created.append(self)

        def listModels(self):
            raise RuntimeError("discovery failed")

    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = loadWith(
        directory, FailingDiscoveryHarness, providers=ProviderConfig(),
    )

    with pytest.raises(RuntimeError, match="discovery failed"):
        config.refreshModels()

    assert len(created) == 1
    assert created[0].closed is True
    assert not created[0].workspace.exists()


def test_refresh_models_surfaces_cleanup_failure(tmp_path, monkeypatch):
    from openlibr.agent.utils import config as configModule

    class OwnedDiscoveryHarness:
        name = "cleanup-discovery"

        def __init__(self, cfg):
            self.cfg = cfg
            self.workspace = cfg.env.workspace

        def listModels(self):
            return [ModelSpec("vendor", "model")]

        def close(self):
            return None

    def refuse(path):
        raise OSError("cannot remove discovery workspace")

    monkeypatch.setattr(configModule.shutil, "rmtree", refuse)
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = loadWith(
        directory, OwnedDiscoveryHarness, providers=ProviderConfig(),
    )

    with pytest.raises(OSError, match="cannot remove discovery workspace"):
        config.refreshModels()


def test_agent_config_copy_is_rejected_in_favour_of_to_builder(tmp_path):
    import copy

    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = AgentConfigBuilder().harness(StoreHarness).build()

    with pytest.raises(TypeError, match="toBuilder"):
        copy.copy(config)
    with pytest.raises(TypeError, match="toBuilder"):
        copy.deepcopy(config)


def test_to_builder_derives_static_inputs_without_the_live_workspace(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    config = AgentConfigBuilder().harness(StoreHarness).build()
    liveWorkspace = config.env.workspace
    assert config.env.owns_workspace is True

    derived = config.toBuilder().build()

    assert derived is not config
    assert derived.env.requested_workspace is None
    assert derived.env.owns_workspace is False
    assert derived.adapter_home == config.adapter_home

    config._releaseResources()
    assert not liveWorkspace.exists()
