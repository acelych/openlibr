"""Agent-owned configuration, OpenLibr model selection and workflow assembly."""

import json
from pathlib import Path
import shutil
import sys

import pytest

from openlibr.agent import (
    Agent,
    AgentConfig,
    AgentConfigBuilder,
    EnvironmentPolicy,
    HarnessConfig,
    ModelSpec,
    PathConfig,
    ProviderConfig,
)
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness
from openlibr import Config
from openlibr.assembly.harness import HarnessProducts
from openlibr.assembly.protection import ProtectedResources
from openlibr.pipeline import (
    assembleHarnessConfig, createAgent, createWorkflowAgent,
    environmentPolicyFromConfig, listHarnessModels, validateWorkflowResources,
)


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def fakeOpenCode(tmp_path, models=("vendor/model", "override/model")):
    script = tmp_path / "fake-opencode"
    script.write_text(
        "#!/bin/sh\nprintf '%s\\n' " + " ".join(models) + "\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def agentDirectory(tmp_path):
    return AgentConfig.adapterDirectory(tmp_path / "agent")


def writeAgentConfig(tmp_path, *, executable=None, native=False, policy=None):
    directory = agentDirectory(tmp_path)
    builder = AgentConfigBuilder()
    builder.paths.workspace(tmp_path)
    builder.paths.adapter(directory)
    builder.exec.policy(
        policy if policy is not None else EnvironmentPolicy(mode="host", inherit_home=True)
    )
    builder.harness(NativeHarness if native else OpenCodeHarness)
    if native:
        builder.harness.provider(
            ProviderConfig("http://127.0.0.1:9/v1", provider="native"),
        )
        builder.harness.options = {"allowedTools": []}
    else:
        builder.harness.executable(str(executable or fakeOpenCode(tmp_path)))
        builder.harness.options = {"agent": "openlibr", "promptMode": "append"}
    config = builder.build()
    config.saveTo(directory)
    return directory


def hostConfig(tmp_path, model=None):
    (tmp_path / "work").mkdir(exist_ok=True)
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"workDirectory": "work"},
        "model": model,
    })
    return config


def requireSandboxBackend():
    if shutil.which("bwrap") is None:
        pytest.skip("bwrap is not installed; skipping the sandbox workflow probe")


def test_application_boundary_maps_product_names_explicitly():
    assert HarnessProducts.resolve("opencode") is OpenCodeHarness
    assert HarnessProducts.resolve("native") is NativeHarness
    assert HarnessProducts.mapping() == {
        "native": NativeHarness,
        "opencode": OpenCodeHarness,
    }
    with pytest.raises(KeyError):
        HarnessProducts.resolve("missing")


def test_create_agent_uses_the_agent_store_and_openlibr_model(tmp_path):
    directory = writeAgentConfig(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    config = hostConfig(tmp_path, "vendor/model")

    agent = createAgent(config)

    assert isinstance(agent, Agent)
    cfg = agent.cfg
    assert cfg.harness.impl is OpenCodeHarness
    assert cfg.paths.workspace == work.resolve()
    assert cfg.paths.adapter == directory
    assert cfg.exec.mode == "host"
    assert cfg.harness.executable == str(tmp_path / "fake-opencode")
    assert cfg.harness.options["agent"] == "openlibr"
    assert (cfg.model().provider, cfg.model().name) == ("vendor", "model")
    assert agent.model() == cfg.model()


def test_model_override_wins_over_the_openlibr_default(tmp_path):
    writeAgentConfig(tmp_path)
    config = hostConfig(tmp_path, "vendor/model")

    cfg = createAgent(config, overrides={"model": "override/model"}).cfg

    assert (cfg.model().provider, cfg.model().name) == ("override", "model")


def test_missing_agent_configuration_fails_closed(tmp_path):
    config = hostConfig(tmp_path)
    with pytest.raises(FileNotFoundError, match="Agent configuration not found"):
        createAgent(config)
    with pytest.raises(FileNotFoundError, match="Agent configuration not found"):
        assembleHarnessConfig(config)
    with pytest.raises(FileNotFoundError, match="Agent configuration not found"):
        environmentPolicyFromConfig(config)


def test_openlibr_model_must_be_in_the_discovery_catalog(tmp_path):
    writeAgentConfig(tmp_path)
    config = hostConfig(tmp_path, "missing/model")

    with pytest.raises(ValueError, match="discovered"):
        createAgent(config)


def test_workspace_priority_project_override_config_and_agent_config(tmp_path, monkeypatch):
    writeAgentConfig(tmp_path)
    configured = tmp_path / "configured"
    configured.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    override = tmp_path / "override-work"
    override.mkdir()
    config = hostConfig(tmp_path, "vendor/model")
    config.update({"paths": {"workDirectory": str(configured)}})

    agent = createAgent(
        config, projectDirectory=project,
        overrides={"workDirectory": str(override)},
    )
    assert agent.cfg.paths.workspace == project.resolve()

    agent = createAgent(config, overrides={"workDirectory": str(override)})
    assert agent.cfg.paths.workspace == override.resolve()

    agent = createAgent(config)
    assert agent.cfg.paths.workspace == configured.resolve()

    fallback = tmp_path / "cwd"
    fallback.mkdir()
    config.update({"paths": {"workDirectory": None}})
    monkeypatch.chdir(fallback)
    assert createAgent(config).cfg.paths.workspace == tmp_path.resolve()


def test_explicit_harness_overrides_reach_the_loaded_configuration(tmp_path):
    writeAgentConfig(tmp_path)
    config = hostConfig(tmp_path, "vendor/model")

    cfg = createAgent(
        config,
        overrides={
            "agent": "custom-agent",
            "provider": {
                "provider": "vendor",
                "base_url": "http://127.0.0.1:9/v1",
            },
        },
    ).cfg

    assert cfg.harness.options["agent"] == "custom-agent"
    assert cfg.harness.provider.provider == "vendor"
    assert cfg.harness.provider.base_url == "http://127.0.0.1:9/v1"


def test_native_harness_is_loaded_from_the_same_store(tmp_path, monkeypatch):
    monkeypatch.setattr(
        NativeHarness, "listModels",
        lambda self: [ModelSpec("native", "model")],
    )
    writeAgentConfig(tmp_path, native=True)
    config = hostConfig(tmp_path, "model")

    cfg = createAgent(config).cfg

    assert cfg.harness.impl is NativeHarness
    assert (cfg.model().provider, cfg.model().name) == ("native", "model")
    assert cfg.harness.options == {"allowedTools": []}


def test_list_harness_models_uses_the_agent_store_and_refreshes_the_cache(tmp_path):
    directory = writeAgentConfig(tmp_path)
    config = hostConfig(tmp_path)

    models = listHarnessModels(config)

    assert [(model.provider, model.name) for model in models] == [
        ("vendor", "model"), ("override", "model"),
    ]
    cached = AgentConfig.loadModels(directory)
    assert cached.harness == "opencode"
    assert cached.stale is False
    assert cached.specs == tuple(models)


def test_list_harness_models_fails_closed_on_malformed_output(tmp_path):
    writeAgentConfig(tmp_path, executable=fakeOpenCode(tmp_path, ("not-a-model",)))
    config = hostConfig(tmp_path)

    with pytest.raises(RuntimeError, match="malformed entry"):
        listHarnessModels(config)


def test_assemble_harness_config_returns_the_stored_harness(tmp_path):
    writeAgentConfig(tmp_path)
    config = hostConfig(tmp_path)

    group = assembleHarnessConfig(config)

    assert group.impl is OpenCodeHarness
    assert group.executable == str(tmp_path / "fake-opencode")


def test_unknown_option_is_rejected_by_harness_validation(tmp_path):
    directory = agentDirectory(tmp_path)
    config = AgentConfig(
        PathConfig(tmp_path, directory),
        harness=HarnessConfig(
            OpenCodeHarness,
            {"unknownOption": True},
            executable=str(fakeOpenCode(tmp_path)),
        ),
        exec=EnvironmentPolicy(mode="host", inherit_home=True),
    )
    AgentConfig.ensureDirectory(directory)
    AgentConfig.configPath(directory).write_text(
        json.dumps(config.toDocument()), encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Unknown opencode option"):
        createAgent(hostConfig(tmp_path))


def test_environment_policy_comes_from_the_agent_configuration(tmp_path):
    policy = EnvironmentPolicy(
        mode="host", inherit_home=True, network=False,
        read_only_paths=(tmp_path / "read-only",),
    )
    writeAgentConfig(tmp_path, policy=policy)
    config = hostConfig(tmp_path)

    assert environmentPolicyFromConfig(config) == policy


def test_protected_resources_include_the_agent_owned_directory(tmp_path):
    directory = writeAgentConfig(tmp_path)
    config = hostConfig(tmp_path)
    config.update({"paths": {"library": "library"}})

    roots = ProtectedResources(
        configFile=config.configFile,
        statePath=config.getPath("state"),
        logsPath=config.getPath("logs"),
        artifactPath=config.getPath("artifacts"),
        agentConfig=AgentConfig.loadFrom(
            directory, implementations=HarnessProducts.mapping(),
        ),
    ).roots(
        config.getPath("library"),
    )

    for expected in (
        config.getPath("library"),
        config.configFile,
        config.getPath("state"),
        config.getPath("logs"),
        config.getPath("artifacts"),
        directory,
    ):
        assert expected.resolve() in roots


@pytest.mark.parametrize("target,message", [
    ("relative/target", "Binding target must be absolute"),
    ("/tmp/../escape", "Binding target must be absolute"),
    ("${UNKNOWN}/target", "Unsupported binding target placeholder"),
])
def test_workflow_binding_targets_use_the_exec_placeholder_rules(
    tmp_path, target, message,
):
    policy = EnvironmentPolicy(
        mode="sandbox",
        bindings=(), inherit_home=False,
    )
    from dataclasses import replace
    from openlibr.agent import PathBinding

    source = tmp_path / "binding-source"
    source.mkdir()
    policy = replace(policy, bindings=(PathBinding(source, target),))
    writeAgentConfig(tmp_path, policy=policy)
    config = hostConfig(tmp_path)
    config.update({"paths": {"library": "library"}})

    with pytest.raises(ValueError, match=message):
        validateWorkflowResources(config)


def test_workflow_agent_requires_library_and_sandbox(tmp_path):
    writeAgentConfig(tmp_path)
    work = tmp_path / "work"
    config = hostConfig(tmp_path)
    config.update({"paths": {"library": None}})

    with pytest.raises(ValueError, match="knowledge library"):
        createWorkflowAgent(config, work)

    config.update({"paths": {"library": "library"}})
    writeAgentConfig(
        tmp_path,
        policy=EnvironmentPolicy(mode="host", inherit_home=False),
    )
    with pytest.raises(ValueError, match="sandbox"):
        createWorkflowAgent(config, work)


def test_workflow_agent_protects_the_agent_directory_with_a_read_only_policy(tmp_path):
    requireSandboxBackend()
    work = tmp_path / "work"
    work.mkdir()
    directory = writeAgentConfig(
        tmp_path,
        policy=EnvironmentPolicy(mode="sandbox", inherit_home=False),
    )
    config = hostConfig(tmp_path, "vendor/model")
    config.update({"paths": {"library": "library"}})

    agent = createWorkflowAgent(config, work)

    assert isinstance(agent, Agent)
    assert agent.cfg.paths.workspace == work.resolve()
    policy = agent.cfg.exec
    assert policy.mode == "sandbox"
    assert policy.workspace_access == "read-only"
    for protected in (
        config.getPath("library"),
        config.configFile,
        config.getPath("state"),
        config.getPath("logs"),
        config.getPath("artifacts"),
        directory,
    ):
        assert protected.resolve() in policy.protected_roots


def test_workflow_materials_cannot_overlap_the_artifact_directory(tmp_path):
    writeAgentConfig(
        tmp_path,
        policy=EnvironmentPolicy(mode="sandbox", inherit_home=False),
    )
    config = hostConfig(tmp_path)
    config.update({"paths": {"library": "library"}})

    with pytest.raises(ValueError, match="overlap"):
        createWorkflowAgent(
            config, tmp_path / "work", materialPaths=(tmp_path,),
        )


def test_provider_objects_reject_camel_case_legacy_keys():
    from openlibr.pipeline import providerValue

    with pytest.raises(ValueError, match="Unknown provider keys"):
        providerValue({
            "provider": "vendor",
            "base_url": "http://example.test/v1",
            "baseUrl": "http://old.test/v1",
        })
    with pytest.raises(ValueError, match="Unknown provider keys"):
        providerValue({
            "provider": "vendor",
            "base_url": "http://example.test/v1",
            "apiKeyEnv": "KEY",
        })


def test_provider_values_require_an_explicit_provider_id():
    from openlibr.pipeline import providerValue

    with pytest.raises(ValueError, match="bare URL"):
        providerValue("http://example.test/v1")
    with pytest.raises(ValueError, match="provider.provider is required"):
        providerValue({"base_url": "http://example.test/v1"})
    provider = providerValue({
        "provider": "vendor",
        "base_url": "http://example.test/v1",
        "api_key_env": "KEY",
    })
    assert provider.provider == "vendor"
    assert provider.base_url == "http://example.test/v1"
    assert provider.api_key_env == "KEY"
