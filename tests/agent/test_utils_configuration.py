"""Upstream configuration values, immutable builder and persistence."""

import json
from pathlib import Path
import stat

import pytest

from openlibr.agent.utils.configuration import (
    AgentConfig,
    AgentConfigBuilder,
    EnvironmentPolicy,
    GatewayConfig,
    HarnessConfig,
    HarnessConfigBuilder,
    ModelConfig,
    PathBinding,
    PathConfig,
)


pytestmark = pytest.mark.unit


_LEGACY_EXEC_NAMES = {
    "backend_executable": "backendExecutable",
    "temp_root": "tempRoot",
    "artifact_directory": "artifactDirectory",
    "workspace_access": "workspaceAccess",
    "inherit_environment": "inheritEnvironment",
    "read_only_paths": "readOnlyPaths",
    "writable_paths": "writablePaths",
    "protected_roots": "protectedRoots",
    "runtime_paths": "runtimePaths",
    "persist_sessions": "persistSessions",
    "retain_on_failure": "retainOnFailure",
    "inherit_home": "inheritHome",
}


def modeOf(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def legacyExec(document):
    return {
        _LEGACY_EXEC_NAMES.get(key, key): value
        for key, value in document.items()
    }


def legacyHarness(document):
    gateway = document["gateway"]
    return {
        "harness": document["name"],
        "executable": document["executable"],
        "model": "legacy/model",
        "gateway": (
            None
            if gateway is None
            else {
                "baseUrl": gateway["base_url"],
                "apiKeyEnv": gateway["api_key_env"],
            }
        ),
        "configFile": document["config_file"],
        "environment": dict(document["environment"]),
        "options": dict(document["options"]),
    }


def selectModel(config, model):
    """Derive a new snapshot with a construction-time model."""
    return config.toBuilder().model(model).build()


def test_builder_groups_options_and_public_values(tmp_path):
    builder = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .paths.adapter(tmp_path / "adapter")
        .environment.set("NATIVE_API_KEY", "value")
        .harness.name("native")
        .harness.native("allowedTools", ["run_command"])
    )

    config = builder.build()

    assert config.harness.name == "native"
    assert config.model() is None
    assert config.harness.options == {"allowedTools": ["run_command"]}
    options = config.harness.options
    options["extra"] = True
    assert "extra" not in config.harness.options
    assert config.environment == {"NATIVE_API_KEY": "value"}
    environment = config.environment
    environment["extra"] = "new"
    assert "extra" not in config.environment
    assert config.paths.workspace == (tmp_path / "workspace").resolve()
    assert config.paths.adapter == (tmp_path / "adapter").resolve()


def test_harness_options_are_deep_copied_json_values(tmp_path):
    nested = {"items": [1, 2.5, True, None, {"key": "value"}]}
    group = HarnessConfig("native", {"nested": nested})
    nested["items"].append("changed")

    assert group.options == {
        "nested": {"items": [1, 2.5, True, None, {"key": "value"}]},
    }
    options = group.options
    options["nested"]["items"].append("changed again")
    assert group.options == {
        "nested": {"items": [1, 2.5, True, None, {"key": "value"}]},
    }

    builder = AgentConfigBuilder().harness.native("nested", nested)
    first = builder.build()
    second = builder.build()
    first.harness.options["nested"]["items"].append("first only")
    assert "first only" not in second.harness.options["nested"]["items"]

    cyclic = []
    cyclic.append(cyclic)
    with pytest.raises(ValueError, match="cycles"):
        HarnessConfig("native", options={"cycle": cyclic})
    with pytest.raises(ValueError, match="JSON"):
        HarnessConfig("native", options={"path": tmp_path})
    with pytest.raises(ValueError, match="finite"):
        HarnessConfig("native", options={"value": float("nan")})
    with pytest.raises(ValueError, match="JSON"):
        HarnessConfig("native", options={"value": object()})
    with pytest.raises(ValueError, match="object names"):
        HarnessConfig("native", options={"value": {1: "bad"}})


def test_builder_is_mutable_and_build_snapshots_are_independent(tmp_path):
    builder = AgentConfigBuilder().paths.workspace(tmp_path / "base")
    snapshot = builder.build()

    assert builder.environment.set("KEY", "value") is builder
    assert builder.paths.workspace(tmp_path / "changed") is builder
    assert builder.harness.name("native") is builder
    assert builder.build().paths.workspace == (tmp_path / "changed").resolve()
    assert builder.build().environment == {"KEY": "value"}
    assert builder.build().harness.name == "native"

    assert snapshot.paths.workspace == (tmp_path / "base").resolve()
    assert snapshot.environment == {}
    assert snapshot.harness.name == "opencode"


def test_from_source_copies_each_configuration_area(tmp_path):
    source = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .paths.adapter(tmp_path / "adapter")
        .environment.set("NATIVE_API_KEY", "source")
        .exec.mode("host")
        .harness.name("native")
        .harness.native("requestTimeout", 5.0)
    )
    clone = (
        AgentConfigBuilder(source)
        .harness.name("opencode")
    )

    sourceConfig = source.build()
    cloneConfig = clone.build()

    assert cloneConfig.harness.name == "opencode"
    assert cloneConfig.paths.workspace == sourceConfig.paths.workspace
    assert cloneConfig.paths.adapter == sourceConfig.paths.adapter
    assert cloneConfig.environment == {"NATIVE_API_KEY": "source"}
    assert cloneConfig.exec.mode == "host"
    assert cloneConfig.model() is None
    assert cloneConfig.harness.options == {
        "requestTimeout": 5.0,
    }
    assert sourceConfig.model() is None

    extended = AgentConfigBuilder(source).harness.native("extra", True)
    assert "extra" not in cloneConfig.harness.options
    assert extended.build().harness.options["extra"] is True

    source.paths.workspace(tmp_path / "changed")
    source.environment.set("NATIVE_API_KEY", "changed")
    assert source.build().environment == {"NATIVE_API_KEY": "changed"}
    assert source.build().paths.workspace == (tmp_path / "changed").resolve()
    assert cloneConfig.paths.workspace == (tmp_path / "workspace").resolve()
    assert cloneConfig.environment == {"NATIVE_API_KEY": "source"}
    assert cloneConfig.model() is None
    with pytest.raises(TypeError):
        AgentConfigBuilder(object())


def test_to_builder_copies_every_scope_with_a_fresh_revision(tmp_path):
    config = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .paths.adapter(tmp_path / "adapter")
        .environment.set("ROOT", "root")
        .exec.mode("host")
        .exec.temp_root(tmp_path / "tmp")
        .exec.artifact_directory(tmp_path / "artifacts")
        .exec.workspace_access("read-write")
        .exec.network(False)
        .harness.name("native")
        .harness.executable("native-binary")
        .harness.gateway(GatewayConfig("https://example.com/v1", "REMOTE_KEY"))
        .harness.config_file(str(tmp_path / "harness.json"))
        .harness.environment.set("HARNESS", "harness")
        .harness.native("allowedTools", ["run_command"])
        .build()
    )
    config = selectModel(config, ModelConfig("provider", "model"))
    document = config.toDocument()
    assert "model" not in document["harness"]
    document["revision"] = 7
    reloaded = AgentConfig.fromDocument(document)
    assert reloaded.revision == 7
    assert reloaded.model() is None

    builder = reloaded.toBuilder()
    built = builder.build()

    assert isinstance(builder, AgentConfigBuilder)
    assert builder is not reloaded
    assert built.revision == 0
    assert built.model() is None
    assert built.paths.workspace == reloaded.paths.workspace
    assert built.paths.adapter == reloaded.paths.adapter
    assert built.environment == {"ROOT": "root"}
    assert built.exec == reloaded.exec
    assert built.harness.name == "native"
    assert built.harness.executable == "native-binary"
    assert built.harness.gateway.base_url == "https://example.com/v1"
    assert built.harness.gateway.api_key_env == "REMOTE_KEY"
    assert built.harness.config_file == (tmp_path / "harness.json").resolve()
    assert built.harness.environment == {"HARNESS": "harness"}
    assert built.harness.options == {"allowedTools": ["run_command"]}


def test_to_builder_is_an_independent_setup(tmp_path):
    config = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .paths.adapter(tmp_path / "adapter")
        .environment.set("ROOT", "root")
        .exec.mode("host")
        .exec.network(False)
        .harness.name("native")
        .harness.native("key", "value")
        .build()
    )
    config = selectModel(config, ModelConfig("source", "model"))

    builder = config.toBuilder()
    builder.paths.workspace(tmp_path / "derived")
    builder.paths.adapter(tmp_path / "derived-adapter")
    builder.environment.set("ROOT", "derived")
    builder.exec.network(True)
    builder.harness.name("opencode")
    builder.harness.native("key", "changed")

    derived = builder.build()
    assert derived.paths.workspace == (tmp_path / "derived").resolve()
    assert derived.paths.adapter == (tmp_path / "derived-adapter").resolve()
    assert derived.environment == {"ROOT": "derived"}
    assert derived.exec.network is True
    assert derived.harness.name == "opencode"
    assert derived.model() == ModelConfig("source", "model")
    assert derived.harness.options == {"key": "changed"}

    assert config.paths.workspace == (tmp_path / "workspace").resolve()
    assert config.paths.adapter == (tmp_path / "adapter").resolve()
    assert config.environment == {"ROOT": "root"}
    assert config.exec.network is False
    assert config.harness.name == "native"
    assert config.model().provider == "source"
    assert config.model().name == "model"
    assert config.harness.options == {"key": "value"}
    assert config.revision == 0


def test_to_builder_keeps_the_model_and_can_switch_harness_name(tmp_path):
    config = (
        AgentConfigBuilder()
        .harness.name("native")
        .build()
    )
    config = selectModel(config, ModelConfig("provider", "model"))

    derived = config.toBuilder().build()
    assert derived.model() == ModelConfig("provider", "model")
    assert config.model().provider == "provider"

    nameBuilder = config.toBuilder().harness.name("opencode")
    switched = nameBuilder.build()
    assert switched.harness.name == "opencode"
    assert switched.model() == ModelConfig("provider", "model")
    assert config.harness.name == "native"
    assert config.model().name == "model"


def test_builder_values_accept_source_builders(tmp_path):
    source = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .paths.adapter(tmp_path / "adapter")
        .environment.set("KEY", "value")
        .exec.mode("host")
        .harness.name("native")
        .harness.native("requestTimeout", 5.0)
    )
    target = (
        AgentConfigBuilder()
        .paths.workspace(source)
        .paths.adapter(source)
        .environment.update(source.environment())
        .exec.policy(source)
        .harness(source)
    )

    built = target.build()
    assert built.harness.name == "native"
    assert built.paths.workspace == (tmp_path / "workspace").resolve()
    assert built.paths.adapter == (tmp_path / "adapter").resolve()
    assert built.environment == {"KEY": "value"}
    assert built.exec == source.exec.policy()
    assert built.model() is None
    assert built.harness.options == {
        "requestTimeout": 5.0,
    }

    changedSource = (
        source
        .paths.workspace(tmp_path / "changed")
        .environment.set("KEY", "changed")
        .exec.mode("sandbox")
        .harness.native("requestTimeout", 7.0)
    )
    assert changedSource.build().environment == {"KEY": "changed"}
    assert built.paths.workspace == (tmp_path / "workspace").resolve()
    assert built.environment == {"KEY": "value"}
    assert built.exec.mode == "host"
    assert built.model() is None
    assert built.harness.options == {
        "requestTimeout": 5.0,
    }


def test_environment_and_exec_accept_single_source_values():
    source = (
        AgentConfigBuilder()
        .environment.set("KEY", "source")
        .environment.set("OTHER", "other")
        .exec.mode("host")
        .exec.network(False)
    )
    target = (
        AgentConfigBuilder()
        .environment.update({"KEY": source.environment.get("KEY")})
        .exec.mode(source)
    )

    built = target.build()
    assert built.environment == {"KEY": "source"}
    assert built.exec.mode == "host"
    assert built.exec.network is True

    with pytest.raises(KeyError):
        target.environment.get("missing")
    with pytest.raises(ValueError):
        target.environment.update(source)
    with pytest.raises(ValueError):
        target.environment.set("KEY", 1)
    with pytest.raises(TypeError):
        target.exec.mode(source, "value")


def test_environment_get_set_update_and_call(tmp_path):
    builder = AgentConfigBuilder()
    assert builder.environment() == {}

    assert builder.environment.set("KEY", "value") is builder
    assert builder.environment.set("OTHER", "second") is builder
    assert builder.environment() == {"KEY": "value", "OTHER": "second"}
    assert builder.environment.get("KEY") == "value"

    snapshot = builder.environment()
    snapshot["KEY"] = "changed"
    assert builder.environment()["KEY"] == "value"

    assert builder.environment.update({"KEY": "updated"}) is builder
    assert builder.environment() == {"KEY": "updated", "OTHER": "second"}

    with pytest.raises(ValueError):
        builder.environment.set("", "value")
    with pytest.raises(ValueError):
        builder.environment.update({"KEY": 1})


def test_root_environment_names_reuse_harness_validation(tmp_path):
    builder = AgentConfigBuilder().paths.workspace(tmp_path)
    paths = PathConfig(tmp_path, tmp_path / "adapter")

    for name in ("", "BAD=NAME", "BAD\x00NAME"):
        with pytest.raises(ValueError):
            builder.environment.set(name, "value")
        with pytest.raises(ValueError):
            builder.environment.update({name: "value"})
        with pytest.raises(ValueError):
            AgentConfig(paths, environment={name: "value"})

    builder._environment = {"BAD=NAME": "value"}
    with pytest.raises(ValueError):
        builder.build()


def test_policy_accepts_source_builders():
    policy = EnvironmentPolicy(mode="host")
    copied = AgentConfigBuilder().exec.policy(
        AgentConfigBuilder().exec.policy(policy),
    )
    assert copied.exec.policy() is policy


def test_native_options_copy_from_source_builders():
    source = (
        AgentConfigBuilder()
        .harness.name("other")
        .harness.native("key", "value")
    )
    target = AgentConfigBuilder().harness.name("native")

    assert target.harness.native(source) is target
    assert target.build().harness.options == {"key": "value"}


def test_root_builder_owns_the_model_entry():
    builder = AgentConfigBuilder()

    assert builder.model() is None
    assert not hasattr(builder.harness, "model")
    assert not hasattr(builder.harness, "defaultModel")
    with pytest.raises(TypeError):
        HarnessConfig("native", model="provider/model")
    with pytest.raises(ValueError, match="options"):
        HarnessConfig("native", "provider/model")


def test_model_config_and_dynamic_configuration_state(tmp_path):
    with pytest.raises(ValueError, match="provider"):
        ModelConfig("", "name")
    with pytest.raises(ValueError, match="name"):
        ModelConfig("provider", "")
    with pytest.raises(ValueError, match="reasoning"):
        ModelConfig("provider", "name", reasoning="")

    model = ModelConfig("provider", "name")
    assert model.provider == "provider"
    assert model.name == "name"
    assert model.reasoning is None
    assert not hasattr(ModelConfig, "fromId")

    same = ModelConfig("provider", "name")
    reasoning = ModelConfig("provider", "name", "high")
    assert model == same
    assert model != reasoning
    assert hash(model) == hash(same)
    assert len({model, same, reasoning}) == 2

    builder = AgentConfigBuilder().paths.workspace(tmp_path)
    config = builder.build()
    assert config.model() is None
    assert not hasattr(config, "useModel")
    assert not hasattr(config, "availableModels")

    configured = builder.model(model).build()
    assert configured.model() is model
    assert configured.model().provider == "provider"
    assert configured.toDocument().get("model") is None
    assert "model" not in configured.toDocument()
    assert configured.toBuilder().build().model() is model
    assert builder.build().model() is model

    cleared = builder.model(None).build()
    assert cleared.model() is None

    for invalid in ("provider/name", "", 1, object()):
        with pytest.raises(ValueError):
            AgentConfigBuilder().model(invalid)


def test_exec_getter_setter_and_policy(tmp_path):
    builder = AgentConfigBuilder()
    assert builder.exec.policy() == EnvironmentPolicy(
        mode="host", inherit_home=True,
    )

    changed = builder.exec.mode("host")
    assert isinstance(changed, AgentConfigBuilder)
    assert changed is builder
    assert builder.exec.mode() == "host"

    changed = changed.exec.temp_root(tmp_path / "tmp")
    changed = changed.exec.bindings((
        PathBinding(tmp_path, target="${RUN}/mounted", writable=True),
    ))
    assert changed.exec.temp_root() == tmp_path / "tmp"
    assert changed.exec.bindings() == (
        PathBinding(tmp_path, target="${RUN}/mounted", writable=True),
    )

    policy = EnvironmentPolicy(
        mode="host",
        temp_root=tmp_path / "policy-tmp",
        artifact_directory=tmp_path / "policy-artifacts",
    )
    replaced = changed.exec.policy(policy)
    assert replaced is builder
    built = replaced.build()
    assert built.exec == policy
    assert built.exec is not policy

    with pytest.raises(ValueError, match="workspace_access"):
        builder.exec.workspace_access("sometimes")
    with pytest.raises(ValueError, match="EnvironmentPolicy"):
        builder.exec.policy(object())

    sandboxed = (AgentConfigBuilder().exec.mode("sandbox")).build()
    assert sandboxed.exec.mode == "sandbox"
    assert sandboxed.exec.inherit_home is False
    with pytest.raises(ValueError, match="inherit_home"):
        AgentConfigBuilder().exec.mode("sandbox").exec.inherit_home(True)


def test_each_exec_field_getter_and_setter_returns_root(tmp_path):
    builder = AgentConfigBuilder()
    binding = PathBinding(tmp_path / "src", target="${HOME}/bound", writable=True)
    values = {
        "mode": "host",
        "backend_executable": "custom-sandbox",
        "temp_root": tmp_path / "tmp",
        "artifact_directory": tmp_path / "artifacts",
        "workspace_access": "read-write",
        "inherit_environment": ("PATH", "LANG"),
        "read_only_paths": (tmp_path / "read",),
        "writable_paths": (tmp_path / "write",),
        "bindings": (binding,),
        "protected_roots": (tmp_path / "protected",),
        "runtime_paths": (tmp_path / "runtime",),
        "network": False,
        "persist_sessions": False,
        "retain_on_failure": True,
    }
    for name, value in values.items():
        setter = getattr(builder.exec, name)
        assert setter(value) is builder
        assert getattr(builder.exec, name)() == value

    assert builder.exec.inherit_home(False) is builder
    assert builder.exec.inherit_home() is False
    assert builder.exec.inherit_home(True) is builder
    assert builder.exec.inherit_home() is True
    assert builder.build().exec.network is False


def test_exec_fields_accept_source_builders(tmp_path):
    source = (
        AgentConfigBuilder()
        .exec.network(False)
        .exec.temp_root(tmp_path / "tmp")
        .exec.bindings((PathBinding(tmp_path / "src"),))
    )
    target = (
        AgentConfigBuilder()
        .exec.network(source)
        .exec.temp_root(source)
        .exec.bindings(source)
    )

    assert target.exec.network() is False
    assert target.exec.temp_root() == tmp_path / "tmp"
    assert target.exec.bindings() == (PathBinding(tmp_path / "src"),)


def test_exec_field_value_validation():
    builder = AgentConfigBuilder()
    with pytest.raises(ValueError, match="sandbox or host"):
        builder.exec.mode("sometimes")
    with pytest.raises(ValueError, match="workspace_access"):
        builder.exec.workspace_access("sometimes")
    with pytest.raises(ValueError, match="booleans"):
        builder.exec.network("yes")
    with pytest.raises(ValueError, match="resource directories"):
        builder.exec.temp_root("relative")
    with pytest.raises(ValueError, match="EnvironmentPolicy"):
        builder.exec.policy(object())
    assert builder.exec.mode() == "host"
    assert builder.exec.network() is True


def test_harness_native_replaces_mapping_and_sets_one_key():
    builder = AgentConfigBuilder().harness.native({"a": 1, "b": 2})
    assert builder.harness.native() == {"a": 1, "b": 2}

    assert builder.harness.native({"c": 3}) is builder
    assert builder.build().harness.options == {"c": 3}
    assert builder.harness.native("c", 4) is builder
    assert builder.build().harness.options == {"c": 4}

    snapshot = builder.harness.native()
    snapshot["c"] = "changed"
    assert builder.harness.native() == {"c": 4}


def test_harness_defaults_keep_existing_values():
    builder = (
        AgentConfigBuilder()
        .harness.name("native")
        .harness.native("key", "existing")
    )
    assert builder.harness.default("key", "other") is builder
    built = builder.build()
    assert built.harness.options == {"key": "existing"}

    fresh = AgentConfigBuilder().harness.name("native")
    assert fresh.harness.default("key", "value") is fresh
    freshBuilt = fresh.build()
    assert freshBuilt.harness.options == {"key": "value"}


def test_harness_assemble_with_passes_a_view_and_returns_root():
    builder = AgentConfigBuilder().harness.name("native")
    seen = []

    def assembler(view):
        assert isinstance(view, HarnessConfigBuilder)
        seen.append(view)
        view.default("key", "value")
        return None

    assert builder.harness.assembleWith(assembler) is builder
    assert len(seen) == 1
    assert builder.build().harness.options == {"key": "value"}

    with pytest.raises(TypeError, match="callable"):
        builder.harness.assembleWith(object())

    def returning(view):
        return "ignored"

    with pytest.raises(TypeError, match="return None"):
        builder.harness.assembleWith(returning)


def test_gateway_config_validates_url_and_api_key_environment():
    gateway = GatewayConfig("http://127.0.0.1:8000/v1", "NATIVE_API_KEY")
    assert gateway.base_url == "http://127.0.0.1:8000/v1"
    assert gateway.api_key_env == "NATIVE_API_KEY"
    assert GatewayConfig("https://example.com/v1").api_key_env is None

    for url in (
        "",
        "ftp://example.com/v1",
        "example.com/v1",
        "/v1",
        "http://",
        "http:///v1",
        "http://example.com/v1?x=1",
        "http://example.com/v1#fragment",
        "http://user:pw@example.com/v1",
        "http://example.com:99999/v1",
        "http://example.com/a b",
    ):
        with pytest.raises(ValueError):
            GatewayConfig(url)
    for apiKeyEnv in ("", "1KEY", "WITH-DASH", "WITH SPACE", 1):
        with pytest.raises(ValueError):
            GatewayConfig("https://example.com/v1", apiKeyEnv)


def test_harness_gateway_getter_setter_and_source_builder():
    builder = AgentConfigBuilder().harness.name("native")
    assert builder.harness.gateway() is None

    assert builder.harness.gateway("http://127.0.0.1:8000/v1") is builder
    assert builder.harness.gateway().base_url == "http://127.0.0.1:8000/v1"
    assert builder.harness.gateway().api_key_env is None

    configured = GatewayConfig("https://example.com/v1", "REMOTE_KEY")
    assert builder.harness.gateway(configured) is builder
    assert builder.build().harness.gateway is not configured
    assert builder.build().harness.gateway.api_key_env == "REMOTE_KEY"
    assert builder.harness.gateway(None) is builder
    assert builder.harness.gateway() is None

    source = (
        AgentConfigBuilder()
        .harness.name("native")
        .harness.gateway(GatewayConfig("https://source.example/v1", "SOURCE_KEY"))
    )
    assert builder.harness.gateway(source) is builder
    assert builder.build().harness.gateway.base_url == (
        "https://source.example/v1"
    )
    assert builder.build().harness.gateway.api_key_env == "SOURCE_KEY"

    with pytest.raises(ValueError, match="GatewayConfig"):
        builder.harness.gateway(1)


def test_harness_executable_getter_setter_and_source_builder():
    builder = AgentConfigBuilder().harness.name("native")
    assert builder.harness.executable() is None

    assert builder.harness.executable("native-binary") is builder
    assert builder.harness.executable() == "native-binary"
    assert builder.build().harness.executable == "native-binary"
    assert builder.harness.executable(None) is builder
    assert builder.harness.executable() is None

    source = (
        AgentConfigBuilder()
        .harness.name("native")
        .harness.executable("from-source")
    )
    assert builder.harness.executable(source) is builder
    assert builder.harness.executable() == "from-source"

    with pytest.raises(ValueError, match="executable"):
        builder.harness.executable("")


def test_harness_config_file_and_environment_getters_and_sources(tmp_path):
    target = tmp_path / "config.json"
    builder = AgentConfigBuilder().harness.name("native")

    assert builder.harness.config_file() is None
    assert builder.harness.config_file(
        str(tmp_path / "nested" / ".." / "config.json"),
    ) is builder
    assert builder.harness.config_file() == target.resolve()
    assert builder.build().harness.config_file == target.resolve()
    assert builder.harness.config_file(target) is builder
    assert builder.harness.config_file() == target.resolve()
    assert builder.harness.config_file(None) is builder
    assert builder.harness.config_file() is None

    fileSource = (
        AgentConfigBuilder()
        .harness.name("native")
        .harness.config_file(str(tmp_path / "from-source.json"))
    )
    assert builder.harness.config_file(fileSource) is builder
    assert builder.harness.config_file() == (tmp_path / "from-source.json").resolve()

    assert builder.harness.environment() == {}
    assert builder.harness.environment.set("KEY", "value") is builder
    assert builder.harness.environment.set("OTHER", "second") is builder
    assert builder.harness.environment() == {"KEY": "value", "OTHER": "second"}
    assert builder.harness.environment.get("KEY") == "value"
    snapshot = builder.harness.environment()
    snapshot["KEY"] = "changed"
    assert builder.harness.environment()["KEY"] == "value"

    environmentSource = (
        AgentConfigBuilder()
        .harness.name("native")
        .harness.environment.set("SOURCE", "source")
    )
    assert builder.harness.environment.update(
        environmentSource.harness.environment(),
    ) is builder
    assert builder.harness.environment()["SOURCE"] == "source"

    with pytest.raises(ValueError):
        builder.harness.environment.update(environmentSource)
    with pytest.raises(KeyError):
        builder.harness.environment.get("MISSING")
    with pytest.raises(ValueError):
        builder.harness.environment.set("BAD=NAME", "value")
    with pytest.raises(ValueError):
        builder.harness.environment.set("KEY", 1)

    group = HarnessConfig(
        "native",
        config_file=str(tmp_path / "nested" / ".." / "config.json"),
        environment={"KEY": "value"},
    )
    assert group.config_file == target.resolve()
    environment = group.environment
    environment["KEY"] = "changed"
    assert group.environment == {"KEY": "value"}

    with pytest.raises(ValueError, match="config_file"):
        HarnessConfig("native", config_file="")
    with pytest.raises(ValueError, match="config_file"):
        HarnessConfig("native", config_file=1)


def test_config_builder_harness_call_reads_and_writes_the_single_harness():
    builder = AgentConfigBuilder()
    current = builder.harness()
    assert isinstance(current, HarnessConfig)
    assert current.name == "opencode"
    assert not hasattr(current, "model")

    replacement = HarnessConfig("extra", {"a": 1})
    assert builder.harness(replacement) is builder
    assert builder.harness().name == "extra"
    assert builder.build().harness.name == "extra"
    assert builder.harness() is not replacement
    assert builder.harness().name == "extra"
    assert builder.harness().options == {"a": 1}

    source = (
        AgentConfigBuilder()
        .harness.name("native")
        .harness.native("key", "value")
    )
    assert builder.harness.name("native") is builder
    assert builder.harness(source) is builder
    assert builder.harness().name == "native"
    assert builder.build().harness.name == "native"
    assert builder.harness().options == {"key": "value"}

    with pytest.raises(TypeError, match="HarnessConfig or builder"):
        builder.harness(object())


def test_harness_name_changes_identity_and_preserves_fields(tmp_path):
    builder = (
        AgentConfigBuilder()
        .harness.name("native")
        .harness.executable("native-binary")
        .harness.gateway(GatewayConfig("https://example.com/v1", "REMOTE_KEY"))
        .harness.config_file(str(tmp_path / "harness.json"))
        .harness.environment.set("KEY", "value")
        .harness.native("option", True)
    )

    assert builder.harness.name("renamed") is builder
    current = builder.harness()
    assert current.name == "renamed"
    assert current.executable == "native-binary"
    assert current.gateway.base_url == "https://example.com/v1"
    assert current.gateway.api_key_env == "REMOTE_KEY"
    assert current.config_file == (tmp_path / "harness.json").resolve()
    assert current.environment == {"KEY": "value"}
    assert current.options == {"option": True}

    built = builder.build()
    assert built.harness.name == "renamed"
    assert built.harness.options == {"option": True}

    with pytest.raises(ValueError, match="nonempty"):
        builder.harness.name("")


def test_repeated_builds_are_independent(tmp_path):
    builder = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .harness.name("native")
        .harness.native("key", "value")
    )

    first = builder.build()
    second = builder.build()

    assert first is not second
    assert first.paths is not second.paths
    assert first.harness is not second.harness
    options = first.harness.options
    options["key"] = "changed"
    assert second.harness.options == {"key": "value"}

    first.save(tmp_path / "config.json")
    assert first.revision == 0
    assert second.revision == 0
    document = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert document["revision"] == 0


def test_path_binding_rejects_invalid_field_types(tmp_path):
    with pytest.raises(ValueError, match="source"):
        PathBinding(str(tmp_path))
    with pytest.raises(ValueError, match="target"):
        PathBinding(tmp_path, target=1)
    with pytest.raises(ValueError, match="writable"):
        PathBinding(tmp_path, writable="yes")


def test_static_validation_rejects_bad_fields(tmp_path):
    paths = PathConfig(tmp_path, tmp_path / "adapter")
    with pytest.raises(ValueError, match="HarnessConfig"):
        AgentConfig(paths, harness=object())
    with pytest.raises(ValueError, match="Environment values"):
        AgentConfig(paths, environment={"KEY": 1})
    with pytest.raises(ValueError, match="revision"):
        AgentConfig(paths, revision=-1)
    with pytest.raises(ValueError, match="option names"):
        HarnessConfig("native", options={1: "value"})
    with pytest.raises(TypeError):
        HarnessConfig("native", model="provider/model")
    with pytest.raises(ValueError, match="options"):
        HarnessConfig("native", "provider/model")


def test_explain_supports_new_dotted_keys_and_rejects_old(tmp_path):
    builder = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .environment.set("ROOT", "root")
        .exec.mode("host")
        .exec.read_only_paths((tmp_path / "read",))
        .harness.name("native")
        .harness.gateway(GatewayConfig("https://example.com/v1", "REMOTE_KEY"))
        .harness.environment.set("HARNESS", "value")
        .harness.native("key", "value")
    )
    config = builder.build()
    config = selectModel(config, ModelConfig("provider", "model"))

    assert config.explain("paths.workspace")["value"] == (
        tmp_path / "workspace"
    ).resolve()
    assert config.explain("exec.mode")["value"] == "host"
    assert config.explain("exec.read_only_paths")["value"] == (tmp_path / "read",)
    assert config.explain("harness.name")["value"] == "native"
    assert config.explain("harness.gateway.base_url")["value"] == (
        "https://example.com/v1"
    )
    assert config.explain("harness.gateway.api_key_env")["value"] == "REMOTE_KEY"
    assert config.explain("harness.environment.HARNESS")["value"] == "value"
    assert config.explain("harness.options.key")["value"] == "value"
    assert config.explain("environment.ROOT")["value"] == "root"
    assert config.explain("revision")["value"] == 0
    assert config.explain("paths.workspace")["source"] == "current"

    for old in (
        "harnesses.native.model",
        "activeHarness",
        "exec.tempRoot",
        "exec.readOnlyPaths",
        "harness.configFile",
        "harness.model",
    ):
        with pytest.raises(KeyError):
            config.explain(old)
    with pytest.raises(KeyError):
        config.explain("paths.missing")
    with pytest.raises(KeyError):
        config.explain("harness.options.missing")


def test_version_two_document_uses_single_harness_and_round_trips(tmp_path):
    config = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .paths.adapter(tmp_path / "adapter")
        .environment.set("ROOT", "root")
        .exec.mode("sandbox")
        .harness.name("native")
        .harness.gateway(GatewayConfig("https://example.com/v1", "REMOTE_KEY"))
        .harness.environment.set("NATIVE", "native")
        .harness.native("allowedTools", ["run_command"])
        .build()
    )
    config = selectModel(config, ModelConfig("provider", "model"))

    document = config.toDocument()

    assert document["schemaVersion"] == 2
    assert "harness" in document
    assert "harnesses" not in document
    assert "activeHarness" not in document
    assert document["harness"]["name"] == "native"
    assert "model" not in document["harness"]
    assert set(document["exec"]) == {
        "mode", "backend_executable", "temp_root", "artifact_directory",
        "workspace_access", "inherit_environment", "read_only_paths",
        "writable_paths", "bindings", "protected_roots", "runtime_paths",
        "network", "persist_sessions", "retain_on_failure", "inherit_home",
    }

    loaded = AgentConfig.fromDocument(document)
    assert loaded.model() is None
    assert loaded.toDocument() == document


def test_version_one_document_folds_the_active_harness(tmp_path):
    config = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .paths.adapter(tmp_path / "adapter")
        .environment.set("ROOT", "root")
        .exec.mode("host")
        .exec.temp_root(tmp_path / "tmp")
        .exec.artifact_directory(tmp_path / "artifacts")
        .exec.workspace_access("read-write")
        .exec.read_only_paths((tmp_path / "read",))
        .exec.writable_paths((tmp_path / "write",))
        .exec.bindings((
            PathBinding(tmp_path / "src", target="${HOME}/bound", writable=True),
        ))
        .exec.protected_roots((tmp_path / "protected",))
        .exec.network(False)
        .exec.persist_sessions(False)
        .exec.retain_on_failure(True)
        .harness.name("extra")
        .harness.gateway(GatewayConfig("https://example.com/v1", "REMOTE_KEY"))
        .harness.config_file(str(tmp_path / "harness.json"))
        .harness.environment.set("EXTRA", "extra")
        .harness.native("allowedTools", ["run_command"])
        .build()
    )
    versionTwo = config.toDocument()

    versionOne = {
        "schemaVersion": 1,
        "paths": versionTwo["paths"],
        "environment": versionTwo["environment"],
        "exec": legacyExec(versionTwo["exec"]),
        "activeHarness": "extra",
        "harnesses": {
            "native": {
                "harness": "native",
                "model": "native/model",
                "options": {"old": True},
            },
            "extra": legacyHarness(versionTwo["harness"]),
        },
        "revision": 4,
    }

    loaded = AgentConfig.fromDocument(versionOne)

    assert loaded.revision == 4
    assert loaded.harness.name == "extra"
    assert loaded.model() is None
    assert loaded.harness.gateway.base_url == "https://example.com/v1"
    assert loaded.harness.gateway.api_key_env == "REMOTE_KEY"
    assert loaded.harness.config_file == (tmp_path / "harness.json").resolve()
    assert loaded.harness.environment == {"EXTRA": "extra"}
    assert loaded.harness.options == {"allowedTools": ["run_command"]}
    assert loaded.environment == {"ROOT": "root"}
    assert loaded.exec.mode == "host"
    assert loaded.exec.network is False
    assert loaded.exec.read_only_paths == (tmp_path / "read",)

    migrated = loaded.toDocument()
    assert migrated["schemaVersion"] == 2
    assert "harnesses" not in migrated
    assert migrated["harness"]["name"] == "extra"

    with pytest.raises(ValueError, match="is not configured"):
        AgentConfig.fromDocument({
            **versionOne,
            "activeHarness": "missing",
        })


def test_save_and_load_round_trip_every_exec_field(tmp_path):
    builder = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .paths.adapter(tmp_path / "adapter")
        .harness.name("native")
        .harness.native("requestTimeout", 5.0)
        .environment.set("NATIVE_API_KEY", "SOME_ENV_NAME")
        .exec.mode("host")
        .exec.temp_root(tmp_path / "tmp")
        .exec.artifact_directory(tmp_path / "artifacts")
        .exec.workspace_access("read-write")
        .exec.read_only_paths((tmp_path / "read",))
        .exec.writable_paths((tmp_path / "write",))
        .exec.bindings((
            PathBinding(tmp_path / "src", target="${HOME}/bound", writable=True),
        ))
        .exec.protected_roots((tmp_path / "protected",))
        .exec.network(False)
        .exec.persist_sessions(False)
        .exec.retain_on_failure(True)
    )

    config = builder.build()
    config = selectModel(config, ModelConfig("provider", "model"))
    before = config.revision
    target = tmp_path / "adapter" / "config.json"
    assert config.save(target) == target
    assert config.revision == before

    loaded = AgentConfig.load(target)

    assert loaded.revision == config.revision
    assert loaded.paths.workspace == config.paths.workspace
    assert loaded.paths.adapter == config.paths.adapter
    assert loaded.environment == config.environment
    assert loaded.harness.name == config.harness.name
    assert loaded.model() is None
    assert loaded.harness.options == config.harness.options
    assert loaded.exec == config.exec
    assert loaded.exec.bindings == config.exec.bindings

    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schemaVersion"] == 2
    assert "harnesses" not in document
    assert set(document["exec"]) == {
        "mode", "backend_executable", "temp_root", "artifact_directory",
        "workspace_access", "inherit_environment", "read_only_paths",
        "writable_paths", "bindings", "protected_roots", "runtime_paths",
        "network", "persist_sessions", "retain_on_failure", "inherit_home",
    }
    assert document["harness"]["name"] == "native"


def test_load_without_inherit_home_keeps_the_safe_default(tmp_path):
    config = AgentConfigBuilder().paths.workspace(tmp_path / "workspace").build()
    document = config.toDocument()
    document["exec"].pop("inherit_home")
    loaded = AgentConfig.fromDocument(document)
    assert loaded.exec.mode == "host"
    assert loaded.exec.inherit_home is False


def test_document_round_trip_includes_extended_harness_fields(tmp_path):
    config = (
        AgentConfigBuilder()
        .paths.workspace(tmp_path / "workspace")
        .paths.adapter(tmp_path / "adapter")
        .harness.name("native")
        .harness.executable("native-binary")
        .harness.gateway(GatewayConfig("https://example.com/v1", "REMOTE_KEY"))
        .harness.config_file(str(tmp_path / "harness.json"))
        .harness.environment.set("HARNESS_KEY", "value")
        .harness.native("allowedTools", ["run_command"])
        .build()
    )

    document = config.toDocument()
    group = document["harness"]
    assert set(group) == {
        "name", "executable", "gateway", "config_file",
        "environment", "options",
    }
    assert "model" not in group
    assert group["executable"] == "native-binary"
    assert group["gateway"] == {
        "base_url": "https://example.com/v1", "api_key_env": "REMOTE_KEY",
    }
    assert group["config_file"] == str((tmp_path / "harness.json").resolve())
    assert group["environment"] == {"HARNESS_KEY": "value"}

    restored = AgentConfig.fromDocument(document).harness
    assert restored.executable == "native-binary"
    assert not hasattr(restored, "model")
    assert restored.gateway.base_url == "https://example.com/v1"
    assert restored.gateway.api_key_env == "REMOTE_KEY"
    assert restored.config_file == (tmp_path / "harness.json").resolve()
    assert restored.environment == {"HARNESS_KEY": "value"}
    assert restored.options == {"allowedTools": ["run_command"]}


def test_document_without_extended_harness_fields_uses_defaults():
    config = (
        AgentConfigBuilder()
        .harness.name("native")
        .harness.executable("native-binary")
        .harness.gateway("https://example.com/v1")
        .harness.config_file("/tmp/harness.json")
        .harness.environment.set("KEY", "value")
        .harness.native("allowedTools", ["run_command"])
        .build()
    )
    document = config.toDocument()
    for key in ("executable", "gateway", "config_file", "environment"):
        document["harness"].pop(key)

    loaded = AgentConfig.fromDocument(document)
    assert loaded.harness.executable is None
    assert loaded.harness.gateway is None
    assert loaded.harness.config_file is None
    assert loaded.harness.environment == {}
    assert loaded.harness.name == "native"
    assert loaded.harness.options == {"allowedTools": ["run_command"]}


def test_from_document_keeps_root_environment_separate_from_harness():
    config = (
        AgentConfigBuilder()
        .environment.set("ROOT", "root")
        .harness.name("native")
        .harness.environment.set("NATIVE", "native")
        .build()
    )
    document = config.toDocument()
    assert document["environment"] == {"ROOT": "root"}
    assert document["harness"]["environment"] == {"NATIVE": "native"}
    document["harness"]["environment"] = {"HARNESS": "harness"}

    loaded = AgentConfig.fromDocument(document)
    assert loaded.environment == {"ROOT": "root"}
    assert loaded.harness.environment == {"HARNESS": "harness"}


def test_save_uses_private_permissions_and_default_adapter(tmp_path):
    config = AgentConfigBuilder().build()
    assert config.paths.adapter == (Path.home() / ".agents" / "adapter").resolve()
    assert config.paths.workspace == Path.cwd().resolve()
    assert config.exec == EnvironmentPolicy(mode="host", inherit_home=True)

    target = tmp_path / "secure" / "config.json"
    config.save(target)

    assert modeOf(target.parent) == 0o700
    assert modeOf(target) == 0o600


def test_load_rejects_missing_and_wrong_schema(tmp_path):
    with pytest.raises(FileNotFoundError):
        AgentConfig.load(tmp_path / "missing.json")

    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps({"schemaVersion": 3}), encoding="utf-8")
    with pytest.raises(ValueError, match="schemaVersion"):
        AgentConfig.load(invalid)

    incomplete = tmp_path / "incomplete.json"
    incomplete.write_text(json.dumps({"schemaVersion": 2}), encoding="utf-8")
    with pytest.raises(ValueError, match="Missing"):
        AgentConfig.load(incomplete)
