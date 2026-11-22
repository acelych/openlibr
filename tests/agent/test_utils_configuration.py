"""Agent configuration values, provider documents and environment separation."""

import json

import pytest

from openlibr.agent import (
    AgentConfig,
    AgentConfigBuilder,
    AgentConfigRequestError,
    Harness,
    HarnessConfig,
    ModelEntry,
    ProviderConfig,
    ProviderEntry,
)
from openlibr.agent.harness.entry import OpenCodeHarness


pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def isolatedAdapterHome(tmp_path, monkeypatch):
    directory = tmp_path / "agent"
    monkeypatch.setenv("HOME", str(tmp_path))
    return directory


class ConfigHarness(Harness):
    name = "config-test"

    def listModels(self):
        return []

    def execute(self) -> None:
        return None


def providerConfig(*, name="vendor", model="model"):
    return ProviderConfig({
        name: ProviderEntry(
            "https://example.test/v1",
            "secret",
            (ModelEntry(model, "high", 128000, 8192),),
        ),
    })


def test_document_has_only_provider_config_and_revision(isolatedAdapterHome):
    config = AgentConfigBuilder.createFrom(
        isolatedAdapterHome,
        {
            "provider_config": {
                "vendor": {
                    "gateway": "https://example.test/v1",
                    "api_key": "secret",
                    "models": [{
                        "name": "model",
                        "reasoning": "high",
                        "context_window": 128000,
                        "max_tokens": 8192,
                    }],
                },
            },
        },
        impl=OpenCodeHarness,
    )

    target = config.directory() / "config.json"

    assert target == isolatedAdapterHome / "config.json"
    document = json.loads(target.read_text(encoding="utf-8"))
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
    assert document["revision"] == 0


def test_document_round_trip_preserves_provider_values(isolatedAdapterHome):
    AgentConfigBuilder.createFrom(
        isolatedAdapterHome,
        {
            "provider_config": {
                "vendor": {
                    "gateway": "https://example.test/v1",
                    "api_key": "secret",
                    "models": [{
                        "name": "model",
                        "reasoning": "high",
                        "context_window": 128000,
                        "max_tokens": 8192,
                    }],
                },
            },
        },
        impl=OpenCodeHarness,
    )

    reloaded = AgentConfigBuilder.loadFrom(isolatedAdapterHome, impl=OpenCodeHarness)

    assert reloaded.harness.impl() is OpenCodeHarness
    entry = reloaded.provider_config.require("vendor")
    assert entry.gateway == "https://example.test/v1"
    assert entry.api_key == "secret"
    assert entry.models == (ModelEntry("model", "high", 128000, 8192),)


def test_legacy_and_runtime_keys_are_rejected_by_the_document(isolatedAdapterHome):
    base = {
        "provider_config": {},
        "revision": 0,
    }
    for key in ("harness", "schemaVersion", "paths", "environment", "exec", "env"):
        document = dict(base)
        document[key] = {}
        path = isolatedAdapterHome / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")
        with pytest.raises(ValueError):
            AgentConfigBuilder.loadFrom(isolatedAdapterHome, impl=OpenCodeHarness)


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


def test_builder_loads_provider_configuration_from_the_agent_directory(isolatedAdapterHome):
    AgentConfigBuilder.createFrom(
        isolatedAdapterHome,
        {
            "provider_config": {
                "vendor": {
                    "gateway": "https://example.test/v1",
                    "api_key": "secret",
                    "models": [{"name": "model"}],
                },
            },
        },
        impl=OpenCodeHarness,
    )

    loaded = AgentConfigBuilder.loadFrom(isolatedAdapterHome, impl=OpenCodeHarness)
    built = loaded.build()

    assert built.provider_config.require("vendor").api_key == "secret"
    assert loaded.revision == 0
    assert built.contextDirectory() == isolatedAdapterHome / "contexts"


def test_builder_copies_an_explicit_provider_configuration(isolatedAdapterHome):
    source = AgentConfigBuilder.createFrom(
        isolatedAdapterHome,
        {
            "provider_config": {
                "vendor": {
                    "gateway": "https://example.test/v1",
                    "api_key": "secret",
                    "models": [{"name": "model"}],
                },
            },
        },
        impl=OpenCodeHarness,
    )

    copied = AgentConfigBuilder(source)

    assert copied.build().provider_config == source.provider_config
    assert copied.revision is None


def test_environment_is_owned_by_agent_config_but_not_persisted(
    isolatedAdapterHome, tmp_path,
):
    builder = AgentConfigBuilder().harness(OpenCodeHarness)
    builder.env.workspace(tmp_path / "work")
    builder.env.paths(((tmp_path / "extra", True),))
    builder.env.mode("sandbox")
    builder.env.env_vals.set("KEY", "value")

    config = builder.build()

    assert config.env.requested_workspace == tmp_path / "work"
    assert config.env.paths == ((tmp_path / "extra", True),)
    assert config.env.env_vals == {"KEY": "value"}
    assert config.env.mode == "sandbox"
    assert not hasattr(config, "paths")
    assert not hasattr(config, "exec")
    published = builder.saveTo(isolatedAdapterHome, expectedRevision=None)
    target = published.directory() / "config.json"
    document = json.loads(target.read_text(encoding="utf-8"))
    assert set(document) == {"provider_config", "revision"}


def test_environment_defaults_to_an_allocated_workspace_and_closes(tmp_path):
    config = AgentConfigBuilder().harness(ConfigHarness).build()

    assert config.env.requested_workspace is None
    workspace = config.env.workspace
    assert workspace.is_dir()
    assert config.env.owns_workspace is True

    config._releaseResources()
    config._releaseResources()

    assert not workspace.exists()
    assert not hasattr(config, "close")


def test_builder_seeds_explicit_workspace_and_keeps_auto_unspecified():
    explicit = AgentConfigBuilder().harness(ConfigHarness)
    explicit.env.workspace("/project")
    assert explicit.build().env.requested_workspace == explicit.env.workspace()

    automatic = AgentConfigBuilder().harness(ConfigHarness).build()
    seeded = automatic.toBuilder()
    assert seeded.env.workspace() is None
    assert seeded.build().env.requested_workspace is None


def test_harness_config_keeps_impl_and_free_json_options():
    group = HarnessConfig(
        OpenCodeHarness,
        {"requestTimeout": 5, "allowedTools": ["bash"], "nested": {"on": True}},
    )

    assert group.impl is OpenCodeHarness
    assert group.options["requestTimeout"] == 5
    assert group.options["allowedTools"] == ("bash",)
    assert group.options["nested"]["on"] is True
    for name in ("provider", "executable", "config_file", "environment"):
        assert not hasattr(group, name)


def test_harness_options_reject_non_json_values():
    for value in (
        {"requestTimeout": object()},
        {"requestTimeout": float("nan")},
        {1: "value"},
        [],
    ):
        with pytest.raises(ValueError):
            HarnessConfig(ConfigHarness, value)


class OptionsHarness(ConfigHarness):
    name = "options-test"

    @classmethod
    def _validateOptions(cls, options):
        unknown = set(options) - {"requestTimeout"}
        if unknown:
            raise ValueError(f"Unsupported options: {sorted(unknown)}")


def test_builder_options_read_write_and_freeze_at_build():
    builder = AgentConfigBuilder().harness(OptionsHarness)
    builder.harness.options({"requestTimeout": 5})

    config = builder.build()

    assert builder.harness.options() == {"requestTimeout": 5}
    assert config.harness.options["requestTimeout"] == 5
    builder.harness.options({"requestTimeout": 9})
    assert config.harness.options["requestTimeout"] == 5
    assert builder.build().harness.options["requestTimeout"] == 9


def test_document_rejects_duplicate_json_keys(isolatedAdapterHome):
    path = isolatedAdapterHome / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '{"provider_config":{"vendor":{"gateway":"https://example.test/v1",'
        '"api_key":"one"},"vendor":{"gateway":"https://example.test/v1",'
        '"api_key":"two"}},"revision":0}',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Duplicate configuration key"):
        AgentConfigBuilder.loadFrom(isolatedAdapterHome)


@pytest.mark.parametrize("document", [
    {},
    {"provider_config": {}},
    {"provider_config": {}, "revision": True},
    {"provider_config": {}, "revision": -1},
    {"provider_config": [], "revision": 0},
    {"provider_config": {"p": {"gateway": "https://example.test"}}, "revision": 0},
    {"provider_config": {"p": {"gateway": "https://example.test", "api_key": "x", "extra": 1}}, "revision": 0},
    {"provider_config": {"p": {"gateway": "https://example.test", "api_key": "x", "models": [{"name": "m"}, {"name": "m"}]}}, "revision": 0},
])
def test_load_rejects_invalid_document_shapes(isolatedAdapterHome, document):
    isolatedAdapterHome.mkdir(parents=True)
    (isolatedAdapterHome / "config.json").write_text(json.dumps(document))
    with pytest.raises(ValueError):
        AgentConfigBuilder.loadFrom(isolatedAdapterHome)


def test_provider_configuration_is_not_mutated_through_the_snapshot():
    config = providerConfig()

    providers = config.providers
    with pytest.raises(TypeError):
        providers["other"] = ProviderEntry("https://example.test/v1", "secret")
    assert list(config.providers) == ["vendor"]


def test_update_sections_updates_provider_configuration_only(isolatedAdapterHome):
    created = AgentConfigBuilder.createFrom(
        isolatedAdapterHome, {"provider_config": {}}, impl=OpenCodeHarness,
    )
    candidate = AgentConfigBuilder.updateFrom(isolatedAdapterHome, {
        "provider_config": {
            "vendor": {
                "gateway": "https://example.test/v1",
                "api_key": "secret",
                "models": [{"name": "model"}],
            },
        },
    }, expectedRevision=created.revision, impl=OpenCodeHarness)

    assert candidate.provider_config.require("vendor").models == (
        ModelEntry("model"),
    )
    with pytest.raises(AgentConfigRequestError, match="Unsupported"):
        AgentConfigBuilder.updateFrom(
            isolatedAdapterHome, {"paths": {"workspace": "/tmp"}},
            expectedRevision=candidate.revision, impl=OpenCodeHarness,
        )


def test_validate_only_checks_and_build_returns_the_checked_config():
    calls = []

    class ValidatingBuilder(AgentConfigBuilder):
        def validate(self, config=None):
            super().validate(config)
            calls.append(config)

    builder = ValidatingBuilder().harness(ConfigHarness)
    assert builder.validate() is None
    built = builder.build()

    assert len(calls) == 2
    assert calls[0] is None
    assert calls[-1] is built
    assert isinstance(built, AgentConfig)


class PrepareEchoHarness(Harness):
    name = "prepare-echo-test"

    def listModels(self):
        return []

    def execute(self) -> None:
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

    def execute(self) -> None:
        return None


def test_prepare_copies_values_without_reconstructing_a_builder_subclass():
    class CustomBuilder(AgentConfigBuilder):
        def __init__(self, *, environment):
            super().__init__()
            self.harness(PrepareEchoHarness)
            self.env.env_vals.set("SETUP", environment)

    builder = CustomBuilder(environment="keep this setup")
    prepared = Harness.prepare(builder)
    assert prepared.harness.impl is PrepareEchoHarness
    assert builder.build().harness.impl is PrepareEchoHarness
    assert builder.env.env_vals() == {"SETUP": "keep this setup"}


def test_prepare_copies_the_builder_and_merges_the_environment(tmp_path):
    PrepareHarness.observations.clear()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    builder = (
        AgentConfigBuilder()
        .env.workspace(workspace)
        .env.mode("host")
        .harness(PrepareHarness)
    )
    builder.env.env_vals.update({"ROOT": "1"})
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
    assert builder.env.env_vals() == {"ROOT": "1"}


def test_harness_call_with_a_whole_config_copies_options():
    config = HarnessConfig(OptionsHarness, {"requestTimeout": 5})

    built = AgentConfigBuilder().harness(config).build()

    assert built.harness.impl is OptionsHarness
    assert built.harness.options["requestTimeout"] == 5

    source = AgentConfigBuilder().harness(OptionsHarness)
    source.harness.options({"requestTimeout": 7})
    copied = AgentConfigBuilder().harness(source).build()
    assert copied.harness.options["requestTimeout"] == 7


def test_options_signature_is_read_write_only():
    builder = AgentConfigBuilder().harness(OptionsHarness)
    builder.harness.options({"requestTimeout": 5})

    assert builder.harness.options() == {"requestTimeout": 5}
    builder.harness.options({"requestTimeout": 6})
    assert builder.harness.options() == {"requestTimeout": 6}


def test_environment_release_surfaces_failure_and_keeps_ownership(monkeypatch):
    from openlibr.agent.utils import config as configModule
    from openlibr.agent import EnvConfig

    env = EnvConfig()
    workspace = env.workspace

    def refuse(path):
        raise OSError("cannot remove workspace")

    monkeypatch.setattr(configModule.shutil, "rmtree", refuse)
    with pytest.raises(OSError, match="cannot remove workspace"):
        env._releaseResources()
    assert env.owns_workspace is True

    monkeypatch.undo()
    env._releaseResources()
    assert not workspace.exists()


def test_env_copy_copies_static_expectations_not_the_live_workspace(tmp_path):
    import copy
    from openlibr.agent import EnvConfig

    source = EnvConfig(env_vals={"A": "1"})
    liveWorkspace = source.workspace

    shallow = copy.copy(source)
    deep = copy.deepcopy(source)

    assert shallow.env_vals == {"A": "1"}
    assert deep.env_vals == {"A": "1"}
    assert shallow.owns_workspace is False
    assert deep.owns_workspace is False
    assert shallow.requested_workspace is None
    assert deep.requested_workspace is None

    shallowWorkspace = shallow.workspace
    assert shallowWorkspace != liveWorkspace
    shallow._releaseResources()
    assert not shallowWorkspace.exists()
    assert liveWorkspace.exists()
    source._releaseResources()
    assert not liveWorkspace.exists()
