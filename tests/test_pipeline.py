"""Downstream Config conversion, resource freezing and workflow assembly."""

from pathlib import Path
import shutil

import pytest

from openlibr.agent import Agent, EnvironmentPolicy, ModelConfig, PathBinding
from openlibr.agent.harness.native import NativeHarness
from openlibr import Config
from openlibr.pipeline import (
    _protectedResources, createExecutor, createWorkflowExecutor,
    environmentPolicyFromConfig, listHarnessModels, openCodeNativePaths,
)


pytestmark = pytest.mark.integration


def fakeOpenCode(tmp_path, models=("vendor/model", "override/model")):
    script = tmp_path / "fake-opencode"
    script.write_text(
        "#!/bin/sh\nprintf '%s\\n' " + " ".join(models) + "\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def hostConfig(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "executionEnvironment": {"mode": "host"},
        "harnesses": {"opencode": {"executable": str(fakeOpenCode(tmp_path))}},
    })
    return config


def requireSandboxBackend():
    if shutil.which("bwrap") is None:
        pytest.skip(
            "bwrap is not installed; skipping the workflow execution environment probe"
        )


def test_create_executor_returns_the_configured_agent(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    config = hostConfig(tmp_path)
    config.update({
        "paths": {"workDirectory": "work"},
        "environment": {
            "common": {"COMMON": "common"},
            "opencode": {"SCOPED": "selected"},
        },
        "harnesses": {"opencode": {"model": "vendor/model"}},
    })

    agent = createExecutor(config)

    assert isinstance(agent, Agent)
    cfg = agent.cfg
    assert cfg.harness.name == "opencode"
    assert cfg.paths.workspace == work.resolve()
    assert cfg.paths.adapter == (tmp_path / "agent").resolve()
    assert cfg.exec.mode == "host"
    assert cfg.exec.inherit_home is False
    assert cfg.exec.temp_root == (tmp_path / "tmp").resolve()
    assert cfg.exec.artifact_directory == (tmp_path / "artifacts").resolve()
    assert cfg.environment == {"COMMON": "common"}
    assert cfg.harness.environment == {
        "SCOPED": "selected",
        "OPENCODE_DISABLE_PROJECT_CONFIG": "true",
    }
    assert (cfg.model().provider, cfg.model().name) == ("vendor", "model")
    assert agent.model() == cfg.model()
    assert cfg.harness.executable == str(tmp_path / "fake-opencode")
    assert cfg.harness.config_file is None
    options = cfg.harness.options
    assert options["database"] == str(
        (tmp_path / "sessions" / "opencode.db").resolve()
    )
    assert options["alwaysOnFile"] is None
    assert options["promptMode"] == "append"


def test_opencode_gateway_construction_discovers_the_native_catalog(tmp_path):
    config = hostConfig(tmp_path)
    config.update({
        "harnesses": {"opencode": {
            "executable": str(fakeOpenCode(tmp_path)),
            "gateway": {"base_url": "http://127.0.0.1:9/v1"},
            "model": "vendor/model",
        }},
    })

    agent = createExecutor(config)

    assert agent.cfg.harness.gateway.base_url == "http://127.0.0.1:9/v1"
    assert agent.cfg.harness.config_file is None
    assert agent.model() == ModelConfig("vendor", "model")


def test_opencode_gateway_model_must_be_in_the_construction_catalog(tmp_path):
    config = hostConfig(tmp_path)
    config.update({
        "harnesses": {"opencode": {
            "executable": str(fakeOpenCode(tmp_path)),
            "gateway": {"base_url": "http://127.0.0.1:9/v1"},
            "model": "missing/model",
        }},
    })

    with pytest.raises(ValueError, match="discovered"):
        createExecutor(config)


def test_model_without_provider_does_not_fall_back_by_name(tmp_path):
    config = hostConfig(tmp_path)
    config.update({
        "harnesses": {"opencode": {
            "executable": str(fakeOpenCode(tmp_path)),
            "model": "model",
        }},
    })

    with pytest.raises(ValueError, match="provider/name"):
        createExecutor(config)


def test_workspace_priority_project_override_config_and_cwd(tmp_path, monkeypatch):
    configured = tmp_path / "configured"
    configured.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    override = tmp_path / "override-work"
    override.mkdir()
    config = hostConfig(tmp_path)
    config.update({"paths": {"workDirectory": str(configured)}})

    agent = createExecutor(
        config, projectDirectory=project,
        overrides={"workDirectory": str(override)},
    )
    assert agent.cfg.paths.workspace == project.resolve()

    agent = createExecutor(config, overrides={"workDirectory": str(override)})
    assert agent.cfg.paths.workspace == override.resolve()

    agent = createExecutor(config)
    assert agent.cfg.paths.workspace == configured.resolve()

    fallback = tmp_path / "cwd"
    fallback.mkdir()
    monkeypatch.chdir(fallback)
    agent = createExecutor(hostConfig(tmp_path / "fallback"))
    assert agent.cfg.paths.workspace == fallback.resolve()


def test_opencode_paths_executable_and_model_reach_the_harness_group(tmp_path):
    native = tmp_path / "native.jsonc"
    native.write_text("{}")
    config = hostConfig(tmp_path)
    config.update({
        "paths": {
            "opencodeConfig": "native.jsonc",
            "opencodeDatabase": "state/native.db",
            "opencodeAlwaysOn": "context/AGENTS.md",
        },
        "harnesses": {"opencode": {
            "executable": str(fakeOpenCode(tmp_path)),
            "model": "vendor/model",
        }},
    })

    cfg = createExecutor(config).cfg
    options = cfg.harness.options

    assert cfg.harness.config_file == native.resolve()
    assert cfg.harness.executable == str(tmp_path / "fake-opencode")
    assert (cfg.model().provider, cfg.model().name) == ("vendor", "model")
    assert options["database"] == str((tmp_path / "state" / "native.db").resolve())
    assert options["alwaysOnFile"] == str(
        (tmp_path / "context" / "AGENTS.md").resolve()
    )
    assert "configFile" not in options
    assert "executable" not in options
    assert all(
        not isinstance(value, Path)
        for value in options.values()
    )


def test_only_the_selected_product_reaches_the_agent(tmp_path):
    config = hostConfig(tmp_path)
    config.update({
        "harnesses": {
            "opencode": {"model": "opencode/original"},
            "native": {
                "model": "native/original",
                "gateway": {"base_url": "http://127.0.0.1:9/v1"},
                "allowedTools": [],
            },
        },
    })

    cfg = createExecutor(
        config, overrides={"model": "override/model", "agent": "custom-agent"},
    ).cfg

    assert cfg.harness.name == "opencode"
    assert (cfg.model().provider, cfg.model().name) == ("override", "model")
    assert cfg.harness.options["agent"] == "custom-agent"
    assert cfg.harness.gateway is None
    snapshot = cfg.toDocument()
    assert "harnesses" not in snapshot
    assert "activeHarness" not in snapshot
    assert "native/original" not in str(snapshot)
    assert config.getHarnessSettings("opencode")["model"] == "opencode/original"


def test_native_harness_can_be_selected_as_the_single_product(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(
        NativeHarness, "listModels",
        lambda self: [ModelConfig("native", "model")],
    )
    config = hostConfig(tmp_path)
    config.update({
        "defaultHarness": "native",
        "harnesses": {"native": {
            "model": "model",
            "gateway": {"base_url": "http://127.0.0.1:9/v1"},
        }},
    })

    cfg = createExecutor(config).cfg

    assert cfg.harness.name == "native"
    assert (cfg.model().provider, cfg.model().name) == ("native", "model")
    assert cfg.harness.gateway.base_url == "http://127.0.0.1:9/v1"
    assert "gateway" not in cfg.harness.options
    assert "opencode" not in str(cfg.toDocument())


def test_native_legacy_base_url_is_not_a_gateway(tmp_path, monkeypatch):
    monkeypatch.setattr(
        NativeHarness, "listModels",
        lambda self: [ModelConfig("native", "model")],
    )
    config = hostConfig(tmp_path)
    config.update({
        "defaultHarness": "native",
        "harnesses": {"native": {
            "model": "model",
            "baseUrl": "http://127.0.0.1:9/v1",
        }},
    })

    with pytest.raises(ValueError, match="Unknown native option"):
        createExecutor(config)


def test_list_harness_models_uses_the_harness_catalog(tmp_path):
    config = hostConfig(tmp_path)

    models = listHarnessModels(config, "opencode")

    assert [(model.provider, model.name) for model in models] == [
        ("vendor", "model"), ("override", "model"),
    ]


def test_list_harness_models_fails_closed_on_malformed_output(tmp_path):
    config = hostConfig(tmp_path)
    config.update({
        "harnesses": {"opencode": {
            "executable": str(fakeOpenCode(tmp_path, ("not-a-model",))),
        }},
    })

    with pytest.raises(RuntimeError, match="malformed entry"):
        listHarnessModels(config, "opencode")


def test_list_harness_models_uses_the_configured_native_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(
        NativeHarness, "listModels",
        lambda self: [ModelConfig("native", "local/model")],
    )
    config = hostConfig(tmp_path)
    config.update({
        "defaultHarness": "native",
        "harnesses": {"native": {
            "model": "local/model",
            "gateway": {"base_url": "http://127.0.0.1:9/v1"},
        }},
    })

    assert listHarnessModels(config, "native") == [
        ModelConfig("native", "local/model"),
    ]


def test_unknown_option_is_rejected_by_harness_construction(tmp_path):
    config = hostConfig(tmp_path)
    config.update({"harnesses": {"opencode": {"unknownOption": True}}})

    with pytest.raises(ValueError, match="Unknown opencode option"):
        createExecutor(config)


def test_open_code_native_paths_follow_named_environment_overrides(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {
            "opencodeConfig": "default.jsonc",
            "opencodeDatabase": "default.db",
        },
        "environment": {"opencode": {
            "OPENCODE_CONFIG": "native/effective.jsonc",
            "OPENCODE_DB": "native/effective.db",
        }},
    })

    native, database = openCodeNativePaths(config)

    assert native == (tmp_path / "native" / "effective.jsonc").resolve()
    assert database == (tmp_path / "native" / "effective.db").resolve()
    _native, memory = openCodeNativePaths(config, {"OPENCODE_DB": ":memory:"})
    assert memory is None


def test_open_code_native_paths_merge_common_and_group_environment(tmp_path):
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "effective.jsonc").write_text("{}")
    config = hostConfig(tmp_path)
    config.update({
        "paths": {
            "opencodeConfig": "default.jsonc",
            "opencodeDatabase": "default.db",
        },
        "environment": {
            "common": {"OPENCODE_CONFIG": "common/effective.jsonc"},
            "opencode": {"OPENCODE_DB": "opencode/effective.db"},
        },
    })

    cfg = createExecutor(config).cfg

    assert cfg.harness.config_file == (
        tmp_path / "common" / "effective.jsonc"
    ).resolve()
    assert cfg.harness.options["database"] == str(
        (tmp_path / "opencode" / "effective.db").resolve()
    )


def test_environment_policy_from_config_converts_resources(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"temporary": "tmp", "artifacts": "artifacts"},
        "executionEnvironment": {
            "mode": "host",
            "readOnlyPaths": ["read-only"],
            "writablePaths": ["writable"],
            "bindings": [{
                "source": "source", "target": "${RUN}/mounted", "writable": True,
            }],
            "inheritEnvironment": ["PATH"],
            "network": False,
        },
    })

    policy = environmentPolicyFromConfig(config)

    assert isinstance(policy, EnvironmentPolicy)
    assert policy.mode == "host"
    assert policy.temp_root == (tmp_path / "tmp").resolve()
    assert policy.artifact_directory == (tmp_path / "artifacts").resolve()
    assert policy.read_only_paths == ((tmp_path / "read-only").resolve(),)
    assert policy.writable_paths == ((tmp_path / "writable").resolve(),)
    assert policy.bindings == (
        PathBinding((tmp_path / "source").resolve(), "${RUN}/mounted", True),
    )
    assert policy.inherit_environment == ("PATH",)
    assert policy.network is False


def test_environment_policy_rejects_unknown_settings(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"executionEnvironment": {"unknownSetting": True}})

    with pytest.raises(ValueError, match="Unknown executionEnvironment"):
        environmentPolicyFromConfig(config)


def test_protected_resources_include_the_adapter_and_effective_native_paths(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {
            "library": "library",
            "opencodeConfig": "native.jsonc",
            "opencodeDatabase": "native.db",
        },
        "environment": {"opencode": {"OPENCODE_DB": ":memory:"}},
    })

    roots = _protectedResources(config, config.getPath("library"))

    for expected in (
        config.getPath("library"),
        config.configFile,
        config.configDirectory / "agent",
        config.getPath("state"),
        config.getPath("logs"),
        config.getPath("artifacts"),
        config.resolvePath("native.jsonc"),
    ):
        assert expected.resolve() in roots
    assert config.getPath("opencodeDatabase").resolve() not in roots


def test_workflow_executor_requires_library_and_sandbox(tmp_path):
    work = tmp_path / "work"
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": None}})

    with pytest.raises(ValueError, match="knowledge library"):
        createWorkflowExecutor(config, work)

    config.update({
        "paths": {"library": "library"},
        "executionEnvironment": {"mode": "host"},
    })
    with pytest.raises(ValueError, match="sandbox"):
        createWorkflowExecutor(config, work)


def test_workflow_executor_protects_the_adapter_with_a_read_only_policy(tmp_path):
    requireSandboxBackend()
    work = tmp_path / "work"
    work.mkdir()
    config = Config.load(tmp_path / "config.json")
    config.update({
        "harnesses": {"opencode": {
            "executable": str(fakeOpenCode(tmp_path)),
            "model": "vendor/model",
        }},
    })

    agent = createWorkflowExecutor(config, work)

    assert isinstance(agent, Agent)
    assert agent.cfg.paths.workspace == work.resolve()
    policy = agent.cfg.exec
    assert policy.mode == "sandbox"
    assert policy.workspace_access == "read-only"
    for protected in (
        config.getPath("library"),
        config.configFile,
        config.configDirectory / "agent",
        config.getPath("state"),
        config.getPath("logs"),
        config.getPath("artifacts"),
        config.getPath("opencodeDatabase"),
    ):
        assert protected.resolve() in policy.protected_roots


def test_workflow_materials_cannot_overlap_the_artifact_directory(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"library": "library"},
        "executionEnvironment": {"mode": "sandbox"},
    })

    with pytest.raises(ValueError, match="overlap"):
        createWorkflowExecutor(
            config, tmp_path / "work", materialPaths=(tmp_path,),
        )


def test_gateway_objects_reject_camel_case_legacy_keys():
    from openlibr.pipeline import gatewayValue

    with pytest.raises(ValueError, match="Unknown gateway keys"):
        gatewayValue({"base_url": "http://example.test/v1", "baseUrl": "http://old.test/v1"})
    with pytest.raises(ValueError, match="Unknown gateway keys"):
        gatewayValue({"base_url": "http://example.test/v1", "apiKeyEnv": "KEY"})
