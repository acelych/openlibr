"""Agent-owned configuration and the public pipeline entries."""

import os
from pathlib import Path

import pytest

from openlibr import Config
from openlibr.agent import (
    Agent,
    AgentConfig,
    EnvConfig,
    Harness,
    ModelSpec,
)
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness
from openlibr.pipeline import (
    assembleHarnessConfig,
    createAgent,
    listHarnessModels,
)


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def agentDirectory() -> Path:
    return Path(os.environ[AgentConfig.ENVIRONMENT])


def providerEntry(name="vendor", model="model"):
    return {
        "gateway": "https://example.test/v1",
        "api_key": "secret",
        "models": [{"name": model}],
    }


def writeAgentConfig(*, providers=None):
    sections = {
        "provider_config": (
            {"vendor": providerEntry("vendor")}
            if providers is None else providers
        ),
    }
    AgentConfig.createFrom(agentDirectory(), sections, impl=OpenCodeHarness)
    return agentDirectory()


def hostConfig(tmp_path, model=None, harness="opencode"):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    config = Config.load(tmp_path / "config.json")
    config.update({
        "harness": harness,
        "paths": {"workspace": str(work)},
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
    writeAgentConfig()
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
    assert agent.cfg.env.workspace == work
    agent.close()


def test_model_override_wins_over_the_openlibr_default(tmp_path, monkeypatch):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model"), ModelSpec("override", "model")],
    )
    writeAgentConfig(providers={
        "vendor": providerEntry("vendor"),
        "override": providerEntry("override"),
    })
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
    writeAgentConfig()
    config = hostConfig(tmp_path, "vendor/missing")

    with pytest.raises(ValueError, match="discovered"):
        createAgent(config)


def test_workspace_priority_project_override_and_config(tmp_path, monkeypatch):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model")],
    )
    writeAgentConfig()
    configured = tmp_path / "configured"
    configured.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    override = tmp_path / "override-work"
    override.mkdir()
    config = hostConfig(tmp_path, "vendor/model")
    config.update({"paths": {"workspace": str(configured)}})

    agent = createAgent(config, projectDirectory=project)
    assert agent.cfg.env.workspace == project
    agent.close()

    agent = createAgent(config, overrides={"workspace": str(override)})
    assert agent.cfg.env.workspace == override
    agent.close()

    agent = createAgent(config)
    assert agent.cfg.env.workspace == configured
    agent.close()


def test_assemble_harness_config_returns_the_selected_harness(tmp_path):
    writeAgentConfig()
    config = hostConfig(tmp_path)

    assert config.harness == "opencode"
    group = assembleHarnessConfig(config)

    assert group.impl is OpenCodeHarness
    assert group.impl.name == "opencode"


def test_list_harness_models_refreshes_the_cache(tmp_path, monkeypatch):
    writeAgentConfig()
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model")],
    )

    models = listHarnessModels(hostConfig(tmp_path))

    assert models == [ModelSpec("vendor", "model")]
    cached = AgentConfig.open(impl=OpenCodeHarness).loadModels()
    assert cached.harness == "opencode"
    assert cached.stale is False


def test_native_provider_configuration_is_validated(tmp_path):
    writeAgentConfig(providers={"vendor": providerEntry("vendor")})
    config = hostConfig(tmp_path, harness="native")

    with pytest.raises(ValueError, match="requires provider id 'native'"):
        createAgent(config)


def test_list_harness_models_uses_the_complete_explicit_environment(
    tmp_path, monkeypatch,
):
    writeAgentConfig()
    seen = []

    def capture(self):
        seen.append(dict(self.cfg.env.env_vals))
        return [ModelSpec("vendor", "model")]

    monkeypatch.setattr(OpenCodeHarness, "listModels", capture)
    models = listHarnessModels(
        hostConfig(tmp_path, "vendor/model"),
        environment=EnvConfig(env_vals={"TOKEN": "value"}),
    )
    assert models == [ModelSpec("vendor", "model")]
    assert seen == [{"TOKEN": "value"}]


def test_create_agent_applies_environment_and_validates_product_options(tmp_path, monkeypatch):
    AgentConfig.createFrom(
        agentDirectory(),
        {"provider_config": {"native": providerEntry("native")}},
        impl=NativeHarness,
    )
    config = hostConfig(tmp_path, harness="native")
    monkeypatch.setattr(NativeHarness, "listModels", lambda self: [])
    agent = createAgent(config, overrides={
        "environment": {"TOKEN": "value"}, "requestTimeout": 5,
    })
    try:
        assert dict(agent.cfg.env.env_vals) == {"TOKEN": "value"}
        assert agent.cfg.harness.options == {"requestTimeout": 5}
    finally:
        agent.close()
    with pytest.raises(ValueError, match="Unsupported Native"):
        createAgent(config, overrides={"unknownOption": True})


def test_standalone_native_agent_keeps_tool_authorization_empty(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(
        NativeHarness, "listModels",
        lambda self: [ModelSpec("native", "model")],
    )
    AgentConfig.createFrom(
        agentDirectory(),
        {"provider_config": {"native": providerEntry("native")}},
        impl=NativeHarness,
    )
    config = hostConfig(tmp_path, model="model", harness="native")

    agent = createAgent(config)

    try:
        assert agent.cfg.harness.options.get("allowedTools", ()) == ()
    finally:
        agent.close()


def test_environment_overrides_reach_the_agent_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model")],
    )
    writeAgentConfig()
    config = hostConfig(tmp_path, "vendor/model")

    agent = createAgent(
        config, overrides={"environment": {"TOKEN": "value"}},
    )

    try:
        assert dict(agent.cfg.env.env_vals)["TOKEN"] == "value"
    finally:
        agent.close()


def test_create_agent_keeps_the_fixed_adapter_home(tmp_path, monkeypatch):
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("vendor", "model")],
    )
    directory = tmp_path / "custom-agent"
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(directory))
    AgentConfig.createFrom(
        agentDirectory(), {"provider_config": {"vendor": providerEntry("vendor")}},
        impl=OpenCodeHarness,
    )
    config = hostConfig(tmp_path, "vendor/model")

    agent = createAgent(config)

    try:
        assert agent.cfg.adapter_home == directory
    finally:
        agent.close()


class CustomOnlyHarness(Harness):
    """A product that only exists in an explicit implementation mapping."""

    name = "custom"

    def listModels(self):
        return [ModelSpec(self.name, "model")]

    def execute(self) -> None:
        self.complete("custom")


def test_create_agent_defaults_to_the_config_implementation_mapping(tmp_path):
    directory = agentDirectory()
    AgentConfig.createFrom(
        agentDirectory(), {}, impl=CustomOnlyHarness,
    )
    (tmp_path / "work").mkdir()
    config = Config.load(
        tmp_path / "config.json",
        implementations={"custom": CustomOnlyHarness},
    )
    config.update({"paths": {"workspace": str(tmp_path / "work")}})

    agent = createAgent(config)

    try:
        assert config.implementations == {"custom": CustomOnlyHarness}
        assert agent.cfg.harness.impl is CustomOnlyHarness
    finally:
        agent.close()
