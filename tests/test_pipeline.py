"""Agent-owned configuration and the public pipeline entries."""

from pathlib import Path

import pytest

from openlibr import Config
from openlibr.agent import (
    Agent,
    AgentConfig,
    EnvironmentPolicy,
    Harness,
    HarnessConfig,
    ModelEntry,
    ModelSpec,
    ProviderConfig,
    ProviderEntry,
)
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.pipeline import (
    assembleHarnessConfig,
    createAgent,
    listHarnessModels,
)


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def providerConfig(name="vendor", model="model"):
    return ProviderConfig({
        name: ProviderEntry(
            "https://example.test/v1", "secret", (ModelEntry(model),),
        ),
    })


def writeAgentConfig(tmp_path, *, providers=None):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    AgentConfig(
        HarnessConfig(OpenCodeHarness),
        providers if providers is not None else providerConfig(),
    ).saveTo(directory)
    return directory


def hostConfig(tmp_path, model=None, harness="opencode"):
    (tmp_path / "work").mkdir(exist_ok=True)
    config = Config.load(tmp_path / "config.json")
    config.update({
        "harness": harness,
        "paths": {"workDirectory": "work"},
        "model": model,
    })
    return config


def test_create_agent_uses_the_static_agent_configuration_and_runtime_workspace(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model")],
    )
    writeAgentConfig(tmp_path)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    config = hostConfig(tmp_path, "vendor/model")

    agent = createAgent(config)

    assert isinstance(agent, Agent)
    assert agent.cfg.harness.impl is OpenCodeHarness
    assert agent.cfg.provider_config.require("vendor").api_key == "secret"
    assert (agent.cfg.model().provider, agent.cfg.model().name) == (
        "vendor", "model",
    )
    assert agent._runtime.paths.workspace == work.resolve()


def test_model_override_wins_over_the_openlibr_default(tmp_path, monkeypatch):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model"), ModelSpec("override", "model")],
    )
    writeAgentConfig(
        tmp_path,
        providers=ProviderConfig({
            "vendor": ProviderEntry(
                "https://example.test/v1", "secret", (ModelEntry("model"),),
            ),
            "override": ProviderEntry(
                "https://example.test/v1", "secret", (ModelEntry("model"),),
            ),
        }),
    )
    config = hostConfig(tmp_path, "vendor/model")

    cfg = createAgent(
        config,
        overrides={"model": "override/model"},
    ).cfg

    assert (cfg.model().provider, cfg.model().name) == ("override", "model")


def test_missing_agent_configuration_fails_closed(tmp_path):
    config = hostConfig(tmp_path)
    with pytest.raises(FileNotFoundError, match="Agent configuration not found"):
        createAgent(config)
    with pytest.raises(FileNotFoundError, match="Agent configuration not found"):
        assembleHarnessConfig(config)


def test_openlibr_model_must_be_in_the_discovery_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels", lambda self: [],
    )
    writeAgentConfig(tmp_path)
    config = hostConfig(tmp_path, "vendor/missing")

    with pytest.raises(ValueError, match="discovered"):
        createAgent(config)


def test_workspace_priority_project_override_and_config(tmp_path, monkeypatch):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model")],
    )
    writeAgentConfig(tmp_path)
    configured = tmp_path / "configured"
    configured.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    override = tmp_path / "override-work"
    override.mkdir()
    config = hostConfig(tmp_path, "vendor/model")
    config.update({"paths": {"workDirectory": str(configured)}})

    agent = createAgent(config, projectDirectory=project)
    assert agent._runtime.paths.workspace == project.resolve()

    agent = createAgent(config, overrides={"workDirectory": str(override)})
    assert agent._runtime.paths.workspace == override.resolve()

    agent = createAgent(config)
    assert agent._runtime.paths.workspace == configured.resolve()


def test_assemble_harness_config_returns_the_selected_harness(tmp_path):
    writeAgentConfig(tmp_path)
    config = hostConfig(tmp_path)

    assert config.harness == "opencode"
    group = assembleHarnessConfig(config)

    assert group.impl is OpenCodeHarness
    assert group.impl.name == "opencode"


def test_list_harness_models_refreshes_the_cache(tmp_path, monkeypatch):
    directory = writeAgentConfig(tmp_path)
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model")],
    )

    models = listHarnessModels(hostConfig(tmp_path))

    assert models == [ModelSpec("vendor", "model")]
    cached = AgentConfig.loadModels(directory)
    assert cached.harness == "opencode"
    assert cached.stale is False


def test_native_provider_configuration_is_validated(tmp_path):
    writeAgentConfig(tmp_path, providers=providerConfig("vendor"))
    config = hostConfig(tmp_path, harness="native")

    with pytest.raises(ValueError, match="requires provider id 'native'"):
        createAgent(config)


def test_explicit_environment_policy_reaches_the_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model")],
    )
    writeAgentConfig(tmp_path)
    config = hostConfig(tmp_path, "vendor/model")
    policy = EnvironmentPolicy(mode="host", inherit_home=True, network=False)

    agent = createAgent(config, environmentPolicy=policy)

    assert agent._runtime.exec == policy


def test_create_agent_keeps_the_explicit_adapter_and_network_runtime(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model")],
    )
    directory = AgentConfig.adapterDirectory(tmp_path / "custom-agent")
    AgentConfig(
        HarnessConfig(OpenCodeHarness), providerConfig(),
    ).saveTo(directory, expectedRevision=None)
    config = hostConfig(tmp_path, "vendor/model")
    policy = EnvironmentPolicy(mode="host", inherit_home=True, network=False)

    agent = createAgent(
        config, agentDirectory=directory, environmentPolicy=policy,
    )

    assert agent.runtime.paths.adapter == directory
    assert agent.runtime.exec.network is False
    assert agent.toBuilder().runtime() == agent.runtime


def test_list_harness_models_passes_the_runtime_through(tmp_path, monkeypatch):
    from openlibr.agent import AgentRuntime, PathConfig

    writeAgentConfig(tmp_path)
    seen = []

    def capture(self):
        seen.append(self.runtime)
        return [ModelSpec("vendor", "model")]

    monkeypatch.setattr(OpenCodeHarness, "listModels", capture)
    runtime = AgentRuntime(
        PathConfig(tmp_path / "work", tmp_path / "agent"), {"TOKEN": "value"},
    )

    assert listHarnessModels(
        hostConfig(tmp_path), runtime=runtime,
    ) == [ModelSpec("vendor", "model")]
    assert seen == [runtime]


class CustomOnlyHarness(Harness):
    """A product that only exists in an explicit implementation mapping."""

    name = "custom"

    def listModels(self):
        return [ModelSpec(self.name, "model")]

    def execute(self) -> None:
        self.complete("custom")


def test_create_agent_defaults_to_the_config_implementation_mapping(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    AgentConfig(HarnessConfig(CustomOnlyHarness)).saveTo(directory)
    (tmp_path / "work").mkdir()
    config = Config.load(
        tmp_path / "config.json",
        implementations={"custom": CustomOnlyHarness},
    )
    config.update({"paths": {"workDirectory": "work"}})

    agent = createAgent(
        config,
        environmentPolicy=EnvironmentPolicy(mode="host", inherit_home=True),
    )

    assert config.implementations == {"custom": CustomOnlyHarness}
    assert agent.cfg.harness.impl is CustomOnlyHarness
