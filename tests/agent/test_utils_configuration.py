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
    PathBinding,
    PathConfig,
)


pytestmark = pytest.mark.unit


def modeOf(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_builder_groups_options_and_public_values(tmp_path):
    builder = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.model("provider/model")
        .harness.native("allowedTools", ["run_command"])
        .environment("NATIVE_API_KEY", "value")
        .workspace(tmp_path / "workspace")
        .adapter(tmp_path / "adapter")
    )

    config = builder.build()

    assert config.activeHarness == "native"
    assert set(config.harnesses) == {"opencode", "native"}
    assert config.harnesses["native"].model == "provider/model"
    assert config.optionsFor("native") == {"allowedTools": ["run_command"]}
    options = config.optionsFor("native")
    options["extra"] = True
    assert "extra" not in config.optionsFor("native")
    assert config.environment == {"NATIVE_API_KEY": "value"}
    environment = config.environment
    environment["extra"] = "new"
    assert "extra" not in config.environment
    assert config.paths.workspace == (tmp_path / "workspace").resolve()
    assert config.paths.adapter == (tmp_path / "adapter").resolve()
    with pytest.raises(KeyError):
        config.optionsFor("missing")


def test_harness_options_are_deep_copied_json_values(tmp_path):
    nested = {"items": [1, 2.5, True, None, {"key": "value"}]}
    group = HarnessConfig("native", "provider/model", {"nested": nested})
    nested["items"].append("changed")

    assert group.options == {
        "nested": {"items": [1, 2.5, True, None, {"key": "value"}]},
    }
    options = group.options
    options["nested"]["items"].append("changed again")
    assert group.options == {
        "nested": {"items": [1, 2.5, True, None, {"key": "value"}]},
    }

    builder = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.native("nested", nested)
    )
    first = builder.build()
    second = builder.build()
    first.optionsFor("native")["nested"]["items"].append("first only")
    assert "first only" not in second.optionsFor("native")["nested"]["items"]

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
    builder = AgentConfigBuilder().workspace(tmp_path / "base")
    snapshot = builder.build()

    assert builder.environment("KEY", "value") is builder
    assert builder.workspace(tmp_path / "changed") is builder
    assert builder.harness.active("native") is builder
    assert builder.build().paths.workspace == (tmp_path / "changed").resolve()
    assert builder.build().environment == {"KEY": "value"}
    assert builder.build().activeHarness == "native"
    assert set(builder.build().harnesses) == {"opencode", "native"}

    assert snapshot.paths.workspace == (tmp_path / "base").resolve()
    assert snapshot.environment == {}
    assert snapshot.activeHarness == "opencode"
    assert set(snapshot.harnesses) == {"opencode"}


def test_from_source_copies_every_group(tmp_path):
    source = (
        AgentConfigBuilder()
        .workspace(tmp_path / "workspace")
        .adapter(tmp_path / "adapter")
        .environment("NATIVE_API_KEY", "source")
        .exec.mode("host")
        .harness.active("native")
        .harness.model("source/model")
        .harness.native("baseUrl", "http://127.0.0.1:8000/v1")
    )
    clone = (
        AgentConfigBuilder(source)
        .harness.active("opencode")
        .harness.model("copy/model")
    )

    sourceConfig = source.build()
    cloneConfig = clone.build()

    assert cloneConfig.activeHarness == "opencode"
    assert cloneConfig.paths.workspace == sourceConfig.paths.workspace
    assert cloneConfig.paths.adapter == sourceConfig.paths.adapter
    assert cloneConfig.environment == {"NATIVE_API_KEY": "source"}
    assert cloneConfig.exec.mode == "host"
    assert cloneConfig.harnesses["native"].model == "source/model"
    assert cloneConfig.optionsFor("native") == {
        "baseUrl": "http://127.0.0.1:8000/v1",
    }
    assert cloneConfig.harnesses["opencode"].model == "copy/model"
    assert sourceConfig.harnesses["opencode"].model is None

    extended = AgentConfigBuilder(source).harness.native("extra", True)
    assert "extra" not in cloneConfig.optionsFor("native")
    assert extended.build().optionsFor("native")["extra"] is True

    source.workspace(tmp_path / "changed").environment("NATIVE_API_KEY", "changed")
    assert source.build().environment == {"NATIVE_API_KEY": "changed"}
    assert source.build().paths.workspace == (tmp_path / "changed").resolve()
    assert cloneConfig.paths.workspace == (tmp_path / "workspace").resolve()
    assert cloneConfig.environment == {"NATIVE_API_KEY": "source"}
    assert cloneConfig.harnesses["native"].model == "source/model"
    with pytest.raises(TypeError):
        AgentConfigBuilder(object())


def test_builder_values_accept_source_builders(tmp_path):
    source = (
        AgentConfigBuilder()
        .workspace(tmp_path / "workspace")
        .adapter(tmp_path / "adapter")
        .environment("KEY", "value")
        .exec.mode("host")
        .harness.active("native")
        .harness.model("source/model")
        .harness.native("baseUrl", "http://127.0.0.1:8000/v1")
    )
    target = (
        AgentConfigBuilder()
        .harness.group(source)
        .harness.active(source)
        .workspace(source)
        .adapter(source)
        .environment(source)
        .exec.policy(source)
        .harness.model(source)
        .harness.native(source)
    )

    built = target.build()
    assert built.activeHarness == "native"
    assert built.paths.workspace == (tmp_path / "workspace").resolve()
    assert built.paths.adapter == (tmp_path / "adapter").resolve()
    assert built.environment == {"KEY": "value"}
    assert built.exec == source.exec.policy()
    assert built.harnesses["native"].model == "source/model"
    assert built.optionsFor("native") == {
        "baseUrl": "http://127.0.0.1:8000/v1",
    }

    changedSource = (
        source
        .workspace(tmp_path / "changed")
        .environment("KEY", "changed")
        .exec.mode("sandbox")
        .harness.model("changed/model")
        .harness.native("baseUrl", "changed")
    )
    assert changedSource.build().environment == {"KEY": "changed"}
    assert built.paths.workspace == (tmp_path / "workspace").resolve()
    assert built.environment == {"KEY": "value"}
    assert built.exec.mode == "host"
    assert built.harnesses["native"].model == "source/model"
    assert built.optionsFor("native") == {
        "baseUrl": "http://127.0.0.1:8000/v1",
    }


def test_environment_and_exec_accept_single_source_values(tmp_path):
    source = (
        AgentConfigBuilder()
        .environment("KEY", "source")
        .environment("OTHER", "other")
        .exec.mode("host")
        .exec.network(False)
    )
    target = (
        AgentConfigBuilder()
        .environment("KEY", source)
        .exec.mode(source)
    )

    built = target.build()
    assert built.environment == {"KEY": "source"}
    assert built.exec.mode == "host"
    assert built.exec.network is True

    with pytest.raises(KeyError):
        target.environment("missing", source)
    with pytest.raises(TypeError):
        target.environment(source, "value")
    with pytest.raises(TypeError):
        target.exec.mode(source, "value")


def test_group_accepts_source_builder_and_overrides_same_names():
    source = (
        AgentConfigBuilder()
        .harness.group(HarnessConfig("native", "source/model", {"a": 1}))
        .harness.group(HarnessConfig("extra"))
    )
    target = (
        AgentConfigBuilder()
        .harness.group(HarnessConfig("native", "target/model", {"a": 0}))
        .harness.group(source)
    )

    built = target.build()
    assert built.harnesses["native"].model == "source/model"
    assert built.optionsFor("native") == {"a": 1}
    assert "extra" in built.harnesses
    assert built.activeHarness == "opencode"


def test_active_and_policy_accept_source_builders():
    source = AgentConfigBuilder().harness.active("native")
    target = AgentConfigBuilder().harness.active("native")

    assert target.harness.active(source) is target
    assert target.build().activeHarness == "native"
    assert AgentConfigBuilder().harness.active(source).build().activeHarness == (
        "native"
    )

    policy = EnvironmentPolicy(mode="host")
    copied = AgentConfigBuilder().exec.policy(
        AgentConfigBuilder().exec.policy(policy),
    )
    assert copied.exec.policy() is policy


def test_model_and_native_report_missing_source_groups():
    source = (
        AgentConfigBuilder()
        .harness.active("other")
        .harness.model("other/model")
    )
    target = AgentConfigBuilder().harness.active("native")

    with pytest.raises(ValueError, match="not configured in source"):
        target.harness.model(source)
    with pytest.raises(ValueError, match="not configured in source"):
        target.harness.native(source)

    sourceOption = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.native("key", "value")
    )
    assert target.harness.native(sourceOption).build().optionsFor(
        "native",
    ) == {"key": "value"}


def test_group_adds_and_replaces_named_groups(tmp_path):
    builder = AgentConfigBuilder().harness.group(
        HarnessConfig("native", "first/model", {"baseUrl": "a"}),
    )
    first = builder.build()

    assert first.activeHarness == "opencode"
    assert first.harnesses["native"].model == "first/model"
    assert first.optionsFor("native") == {"baseUrl": "a"}

    assert builder.harness.group(
        HarnessConfig("native", "second/model", {"baseUrl": "b"}),
    ) is builder
    second = builder.build()

    assert second.harnesses["native"].model == "second/model"
    assert second.optionsFor("native") == {"baseUrl": "b"}
    assert first.harnesses["native"].model == "first/model"
    assert first.optionsFor("native") == {"baseUrl": "a"}
    with pytest.raises(ValueError, match="HarnessConfig"):
        builder.harness.group(object())


def test_active_creates_missing_groups_and_selects_them():
    builder = AgentConfigBuilder().harness.group(HarnessConfig("native"))

    assert builder.harness.active("native") is builder
    assert builder.harness.active() == "native"
    assert builder.build().activeHarness == "native"

    assert builder.harness.active("missing") is builder
    built = builder.build()
    assert built.activeHarness == "missing"
    assert built.harnesses["missing"].model is None
    assert built.optionsFor("missing") == {}


def test_exec_getter_setter_and_policy(tmp_path):
    builder = AgentConfigBuilder()
    assert builder.exec.policy() == EnvironmentPolicy(
        mode="host", inheritHome=True,
    )

    changed = builder.exec.mode("host")
    assert isinstance(changed, AgentConfigBuilder)
    assert changed is builder
    assert builder.exec.mode() == "host"

    changed = changed.exec.tempRoot(tmp_path / "tmp")
    changed = changed.exec.bindings((
        PathBinding(tmp_path, target="${RUN}/mounted", writable=True),
    ))
    assert changed.exec.tempRoot() == tmp_path / "tmp"
    assert changed.exec.bindings() == (
        PathBinding(tmp_path, target="${RUN}/mounted", writable=True),
    )

    policy = EnvironmentPolicy(
        mode="host",
        tempRoot=tmp_path / "policy-tmp",
        artifactDirectory=tmp_path / "policy-artifacts",
    )
    replaced = changed.exec.policy(policy)
    assert replaced is builder
    built = replaced.build()
    assert built.exec == policy
    assert built.exec is not policy

    with pytest.raises(ValueError, match="workspaceAccess"):
        builder.exec.workspaceAccess("sometimes")
    with pytest.raises(ValueError, match="EnvironmentPolicy"):
        builder.exec.policy(object())

    sandboxed = (AgentConfigBuilder().exec.mode("sandbox")).build()
    assert sandboxed.exec.mode == "sandbox"
    assert sandboxed.exec.inheritHome is False
    with pytest.raises(ValueError, match="inheritHome"):
        AgentConfigBuilder().exec.mode("sandbox").exec.inheritHome(True)


def test_each_exec_field_getter_and_setter_returns_root(tmp_path):
    builder = AgentConfigBuilder()
    binding = PathBinding(tmp_path / "src", target="${HOME}/bound", writable=True)
    values = {
        "mode": "host",
        "backendExecutable": "custom-sandbox",
        "tempRoot": tmp_path / "tmp",
        "artifactDirectory": tmp_path / "artifacts",
        "workspaceAccess": "read-write",
        "inheritEnvironment": ("PATH", "LANG"),
        "readOnlyPaths": (tmp_path / "read",),
        "writablePaths": (tmp_path / "write",),
        "bindings": (binding,),
        "protectedRoots": (tmp_path / "protected",),
        "runtimePaths": (tmp_path / "runtime",),
        "network": False,
        "persistSessions": False,
        "retainOnFailure": True,
    }
    for name, value in values.items():
        setter = getattr(builder.exec, name)
        assert setter(value) is builder
        assert getattr(builder.exec, name)() == value

    assert builder.exec.inheritHome(False) is builder
    assert builder.exec.inheritHome() is False
    assert builder.exec.inheritHome(True) is builder
    assert builder.exec.inheritHome() is True
    assert builder.build().exec.network is False


def test_exec_fields_accept_source_builders(tmp_path):
    source = (
        AgentConfigBuilder()
        .exec.network(False)
        .exec.tempRoot(tmp_path / "tmp")
        .exec.bindings((PathBinding(tmp_path / "src"),))
    )
    target = (
        AgentConfigBuilder()
        .exec.network(source)
        .exec.tempRoot(source)
        .exec.bindings(source)
    )

    assert target.exec.network() is False
    assert target.exec.tempRoot() == tmp_path / "tmp"
    assert target.exec.bindings() == (PathBinding(tmp_path / "src"),)


def test_exec_field_value_validation():
    builder = AgentConfigBuilder()
    with pytest.raises(ValueError, match="sandbox or host"):
        builder.exec.mode("sometimes")
    with pytest.raises(ValueError, match="workspaceAccess"):
        builder.exec.workspaceAccess("sometimes")
    with pytest.raises(ValueError, match="booleans"):
        builder.exec.network("yes")
    with pytest.raises(ValueError, match="resource directories"):
        builder.exec.tempRoot("relative")
    with pytest.raises(ValueError, match="EnvironmentPolicy"):
        builder.exec.policy(object())
    assert builder.exec.mode() == "host"
    assert builder.exec.network() is True


def test_harness_active_creates_missing_group_and_returns_root():
    builder = AgentConfigBuilder()
    assert "native" not in builder.build().harnesses

    assert builder.harness.active("native") is builder
    assert builder.harness.active() == "native"

    built = builder.build()
    assert built.activeHarness == "native"
    assert set(built.harnesses) == {"opencode", "native"}
    assert built.harnesses["native"].model is None
    assert built.optionsFor("native") == {}


def test_harness_group_merges_groups_and_returns_root():
    builder = (
        AgentConfigBuilder()
        .harness.group(HarnessConfig("native", "native/model", {"a": 1}))
        .harness.group(HarnessConfig("extra", options={"b": 2}))
    )

    built = builder.build()
    assert set(built.harnesses) == {"opencode", "native", "extra"}
    assert built.harnesses["native"].model == "native/model"
    assert built.optionsFor("native") == {"a": 1}
    assert built.optionsFor("extra") == {"b": 2}
    assert builder.harness.group(HarnessConfig("extra")) is builder
    assert builder.build().optionsFor("extra") == {}


def test_harness_native_replaces_mapping_and_sets_one_key():
    builder = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.native({"a": 1, "b": 2})
    )
    assert builder.harness.native() == {"a": 1, "b": 2}

    assert builder.harness.native({"c": 3}) is builder
    assert builder.build().optionsFor("native") == {"c": 3}
    assert builder.harness.native("c", 4) is builder
    assert builder.build().optionsFor("native") == {"c": 4}

    snapshot = builder.harness.native()
    snapshot["c"] = "changed"
    assert builder.harness.native() == {"c": 4}


def test_harness_defaults_keep_existing_values():
    builder = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.model("existing/model")
        .harness.native("key", "existing")
    )
    assert builder.harness.defaultModel("other/model") is builder
    assert builder.harness.default("key", "other") is builder
    built = builder.build()
    assert built.harnesses["native"].model == "existing/model"
    assert built.optionsFor("native") == {"key": "existing"}

    fresh = AgentConfigBuilder().harness.active("native")
    assert fresh.harness.defaultModel("first/model") is fresh
    assert fresh.harness.default("key", "value") is fresh
    freshBuilt = fresh.build()
    assert freshBuilt.harnesses["native"].model == "first/model"
    assert freshBuilt.optionsFor("native") == {"key": "value"}


def test_harness_assemble_with_passes_a_view_and_returns_root():
    builder = AgentConfigBuilder().harness.active("native")
    seen = []

    def assembler(view):
        assert isinstance(view, HarnessConfigBuilder)
        seen.append(view)
        view.default("key", "value")
        return None

    assert builder.harness.assembleWith(assembler) is builder
    assert len(seen) == 1
    assert builder.build().optionsFor("native") == {"key": "value"}

    with pytest.raises(TypeError, match="callable"):
        builder.harness.assembleWith(object())

    def returning(view):
        return "ignored"

    with pytest.raises(TypeError, match="return None"):
        builder.harness.assembleWith(returning)


def test_gateway_config_validates_url_and_api_key_environment():
    gateway = GatewayConfig("http://127.0.0.1:8000/v1", "NATIVE_API_KEY")
    assert gateway.baseUrl == "http://127.0.0.1:8000/v1"
    assert gateway.apiKeyEnv == "NATIVE_API_KEY"
    assert GatewayConfig("https://example.com/v1").apiKeyEnv is None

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
    builder = AgentConfigBuilder().harness.active("native")
    assert builder.harness.gateway() is None

    assert builder.harness.gateway("http://127.0.0.1:8000/v1") is builder
    assert builder.harness.gateway().baseUrl == "http://127.0.0.1:8000/v1"
    assert builder.harness.gateway().apiKeyEnv is None

    configured = GatewayConfig("https://example.com/v1", "REMOTE_KEY")
    assert builder.harness.gateway(configured) is builder
    assert builder.build().harnesses["native"].gateway is not configured
    assert builder.build().harnesses["native"].gateway.apiKeyEnv == "REMOTE_KEY"
    assert builder.harness.gateway(None) is builder
    assert builder.harness.gateway() is None

    source = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.gateway(GatewayConfig("https://source.example/v1", "SOURCE_KEY"))
    )
    assert builder.harness.gateway(source) is builder
    assert builder.build().harnesses["native"].gateway.baseUrl == (
        "https://source.example/v1"
    )
    assert builder.build().harnesses["native"].gateway.apiKeyEnv == "SOURCE_KEY"

    with pytest.raises(ValueError, match="GatewayConfig"):
        builder.harness.gateway(1)
    with pytest.raises(ValueError, match="not configured in source"):
        builder.harness.gateway(AgentConfigBuilder())


def test_harness_executable_getter_setter_and_source_builder():
    builder = AgentConfigBuilder().harness.active("native")
    assert builder.harness.executable() is None

    assert builder.harness.executable("native-binary") is builder
    assert builder.harness.executable() == "native-binary"
    assert builder.build().harnesses["native"].executable == "native-binary"
    assert builder.harness.executable(None) is builder
    assert builder.harness.executable() is None

    source = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.executable("from-source")
    )
    assert builder.harness.executable(source) is builder
    assert builder.harness.executable() == "from-source"

    with pytest.raises(ValueError, match="executable"):
        builder.harness.executable("")
    with pytest.raises(ValueError, match="not configured in source"):
        builder.harness.executable(AgentConfigBuilder())


def test_harness_config_file_and_environment_getters_and_sources(tmp_path):
    target = tmp_path / "config.json"
    builder = AgentConfigBuilder().harness.active("native")

    assert builder.harness.configFile() is None
    assert builder.harness.configFile(
        str(tmp_path / "nested" / ".." / "config.json"),
    ) is builder
    assert builder.harness.configFile() == target.resolve()
    assert builder.build().harnesses["native"].configFile == target.resolve()
    assert builder.harness.configFile(target) is builder
    assert builder.harness.configFile() == target.resolve()
    assert builder.harness.configFile(None) is builder
    assert builder.harness.configFile() is None

    fileSource = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.configFile(str(tmp_path / "from-source.json"))
    )
    assert builder.harness.configFile(fileSource) is builder
    assert builder.harness.configFile() == (tmp_path / "from-source.json").resolve()

    assert builder.harness.environment() == {}
    assert builder.harness.environment("KEY", "value") is builder
    assert builder.harness.environment("OTHER", "second") is builder
    assert builder.harness.environment() == {"KEY": "value", "OTHER": "second"}
    snapshot = builder.harness.environment()
    snapshot["KEY"] = "changed"
    assert builder.harness.environment()["KEY"] == "value"

    environmentSource = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.environment("SOURCE", "source")
    )
    assert builder.harness.environment(environmentSource) is builder
    assert builder.harness.environment() == {"SOURCE": "source"}

    with pytest.raises(TypeError):
        builder.harness.environment(environmentSource, "value")
    with pytest.raises(ValueError):
        builder.harness.environment("BAD=NAME", "value")
    with pytest.raises(ValueError):
        builder.harness.environment("KEY", 1)

    group = HarnessConfig(
        "native",
        configFile=str(tmp_path / "nested" / ".." / "config.json"),
        environment={"KEY": "value"},
    )
    assert group.configFile == target.resolve()
    environment = group.environment
    environment["KEY"] = "changed"
    assert group.environment == {"KEY": "value"}

    with pytest.raises(ValueError, match="configFile"):
        HarnessConfig("native", configFile="")
    with pytest.raises(ValueError, match="configFile"):
        HarnessConfig("native", configFile=1)


def test_config_builder_harness_call_reads_and_writes_selected_group():
    builder = AgentConfigBuilder().harness.active("native")
    current = builder.harness()
    assert isinstance(current, HarnessConfig)
    assert current.harness == "native"
    assert current.model is None

    replacement = HarnessConfig("extra", "extra/model", {"a": 1})
    assert builder.harness(replacement) is builder
    assert builder.harness.active() == "extra"
    assert builder.build().activeHarness == "extra"
    assert builder.harness() is not replacement
    assert builder.harness().harness == "extra"
    assert builder.harness().options == {"a": 1}

    source = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.model("source/model")
        .harness.native("key", "value")
    )
    assert builder.harness.active("native") is builder
    assert builder.harness(source) is builder
    assert builder.harness.active() == "native"
    assert builder.build().activeHarness == "native"
    assert builder.harness().model == "source/model"
    assert builder.harness().options == {"key": "value"}

    with pytest.raises(TypeError, match="HarnessConfig or builder"):
        builder.harness(object())


def test_repeated_builds_are_independent(tmp_path):
    builder = (
        AgentConfigBuilder()
        .workspace(tmp_path / "workspace")
        .harness.active("native")
        .harness.native("key", "value")
    )

    first = builder.build()
    second = builder.build()

    assert first is not second
    assert first.paths is not second.paths
    assert first.harnesses["native"] is not second.harnesses["native"]
    options = first.optionsFor("native")
    options["key"] = "changed"
    assert second.optionsFor("native") == {"key": "value"}

    first.save(tmp_path / "config.json")
    assert first.revision == 0
    assert second.revision == 0
    document = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert document["revision"] == 0


def test_with_active_harness_returns_a_new_snapshot(tmp_path):
    config = (
        AgentConfigBuilder()
        .workspace(tmp_path / "workspace")
        .environment("KEY", "value")
        .harness.active("native")
        .harness.model("provider/model")
        .harness.native("key", "value")
        .harness.active("opencode")
        .build()
    )
    switched = config.withActiveHarness("native")

    assert switched is not config
    assert switched.activeHarness == "native"
    assert switched.revision == config.revision + 1
    assert config.activeHarness == "opencode"
    assert config.revision == 0
    assert switched.paths.workspace == config.paths.workspace
    assert switched.paths.adapter == config.paths.adapter
    assert switched.environment == config.environment
    assert switched.exec == config.exec
    assert switched.harnesses.keys() == config.harnesses.keys()
    assert switched.harnesses["native"] is not config.harnesses["native"]
    assert switched.harnesses["native"].model == "provider/model"
    assert switched.optionsFor("native") == {"key": "value"}

    with pytest.raises(ValueError, match="not configured"):
        config.withActiveHarness("missing")
    with pytest.raises(ValueError, match="nonempty"):
        config.withActiveHarness("")


def test_path_binding_rejects_invalid_field_types(tmp_path):
    with pytest.raises(ValueError, match="source"):
        PathBinding(str(tmp_path))
    with pytest.raises(ValueError, match="target"):
        PathBinding(tmp_path, target=1)
    with pytest.raises(ValueError, match="writable"):
        PathBinding(tmp_path, writable="yes")


def test_static_validation_rejects_bad_groups_and_fields(tmp_path):
    paths = PathConfig(tmp_path, tmp_path / "adapter")
    with pytest.raises(ValueError, match="does not match"):
        AgentConfig(paths, harnesses={"a": HarnessConfig("b")})
    with pytest.raises(ValueError, match="Active harness"):
        AgentConfig(paths, activeHarness="missing")
    with pytest.raises(ValueError, match="Environment values"):
        AgentConfig(paths, environment={"KEY": 1})
    with pytest.raises(ValueError, match="option names"):
        HarnessConfig("native", options={1: "value"})
    with pytest.raises(ValueError, match="must be text or None"):
        HarnessConfig("native", model=1)


def test_explain_supports_dotted_keys_and_rejects_unknown(tmp_path):
    builder = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.model("provider/model")
        .workspace(tmp_path / "workspace")
        .exec.mode("host")
    )
    config = builder.build()

    assert config.explain("paths.workspace")["value"] == (
        tmp_path / "workspace"
    ).resolve()
    assert config.explain("exec.mode")["value"] == "host"
    assert config.explain("harnesses.native.model")["value"] == "provider/model"
    assert config.explain("activeHarness")["value"] == "native"
    assert config.explain("paths.workspace")["source"] == "current"
    with pytest.raises(KeyError):
        config.explain("paths.missing")
    with pytest.raises(KeyError):
        config.explain("harnesses.missing.model")


def test_save_and_load_round_trip_every_exec_field(tmp_path):
    builder = (
        AgentConfigBuilder()
        .workspace(tmp_path / "workspace")
        .adapter(tmp_path / "adapter")
        .harness.active("native")
        .harness.model("provider/model")
        .harness.native("baseUrl", "http://127.0.0.1:8000/v1")
        .environment("NATIVE_API_KEY", "SOME_ENV_NAME")
        .exec.mode("host")
        .exec.tempRoot(tmp_path / "tmp")
        .exec.artifactDirectory(tmp_path / "artifacts")
        .exec.workspaceAccess("read-write")
        .exec.readOnlyPaths((tmp_path / "read",))
        .exec.writablePaths((tmp_path / "write",))
        .exec.bindings((
            PathBinding(tmp_path / "src", target="${HOME}/bound", writable=True),
        ))
        .exec.protectedRoots((tmp_path / "protected",))
        .exec.network(False)
        .exec.persistSessions(False)
        .exec.retainOnFailure(True)
    )

    config = builder.build()
    before = config.revision
    target = tmp_path / "adapter" / "config.json"
    assert config.save(target) == target
    assert config.revision == before

    loaded = AgentConfig.load(target)

    assert loaded.revision == config.revision
    assert loaded.paths.workspace == config.paths.workspace
    assert loaded.paths.adapter == config.paths.adapter
    assert loaded.environment == config.environment
    assert loaded.activeHarness == config.activeHarness
    assert loaded.harnesses["native"].model == "provider/model"
    assert loaded.optionsFor("native") == config.optionsFor("native")
    assert loaded.exec == config.exec
    assert loaded.exec.bindings == config.exec.bindings

    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schemaVersion"] == 1
    assert set(document["exec"]) == {
        "mode", "backendExecutable", "tempRoot", "artifactDirectory",
        "workspaceAccess", "inheritEnvironment", "readOnlyPaths",
        "writablePaths", "bindings", "protectedRoots", "runtimePaths",
        "network", "persistSessions", "retainOnFailure", "inheritHome",
    }


def test_load_without_inherit_home_keeps_the_safe_default(tmp_path):
    config = AgentConfigBuilder().workspace(tmp_path / "workspace").build()
    document = config.toDocument()
    document["exec"].pop("inheritHome")
    loaded = AgentConfig.fromDocument(document)
    assert loaded.exec.mode == "host"
    assert loaded.exec.inheritHome is False


def test_document_round_trip_includes_extended_harness_fields(tmp_path):
    config = (
        AgentConfigBuilder()
        .workspace(tmp_path / "workspace")
        .adapter(tmp_path / "adapter")
        .harness.active("native")
        .harness.executable("native-binary")
        .harness.model("provider/model")
        .harness.gateway(GatewayConfig("https://example.com/v1", "REMOTE_KEY"))
        .harness.configFile(str(tmp_path / "harness.json"))
        .harness.environment("HARNESS_KEY", "value")
        .harness.native("allowedTools", ["run_command"])
        .build()
    )

    document = config.toDocument()
    group = document["harnesses"]["native"]
    assert set(group) == {
        "harness", "executable", "model", "gateway", "configFile",
        "environment", "options",
    }
    assert group["executable"] == "native-binary"
    assert group["gateway"] == {
        "baseUrl": "https://example.com/v1", "apiKeyEnv": "REMOTE_KEY",
    }
    assert group["configFile"] == str((tmp_path / "harness.json").resolve())
    assert group["environment"] == {"HARNESS_KEY": "value"}

    restored = AgentConfig.fromDocument(document).harnesses["native"]
    assert restored.executable == "native-binary"
    assert restored.model == "provider/model"
    assert restored.gateway.baseUrl == "https://example.com/v1"
    assert restored.gateway.apiKeyEnv == "REMOTE_KEY"
    assert restored.configFile == (tmp_path / "harness.json").resolve()
    assert restored.environment == {"HARNESS_KEY": "value"}
    assert restored.options == {"allowedTools": ["run_command"]}


def test_document_without_extended_harness_fields_uses_defaults():
    config = (
        AgentConfigBuilder()
        .harness.active("native")
        .harness.executable("native-binary")
        .harness.gateway("https://example.com/v1")
        .harness.configFile("/tmp/harness.json")
        .harness.environment("KEY", "value")
        .harness.native("allowedTools", ["run_command"])
        .harness.active("opencode")
        .harness.model("opencode/model")
        .build()
    )
    document = config.toDocument()
    for group in document["harnesses"].values():
        for key in ("executable", "gateway", "configFile", "environment"):
            group.pop(key)

    loaded = AgentConfig.fromDocument(document)
    for group in loaded.harnesses.values():
        assert group.executable is None
        assert group.gateway is None
        assert group.configFile is None
        assert group.environment == {}
    assert loaded.activeHarness == "opencode"
    assert loaded.harnesses["opencode"].model == "opencode/model"
    assert loaded.optionsFor("native") == {"allowedTools": ["run_command"]}


def test_from_document_keeps_root_environment_separate_from_groups():
    config = (
        AgentConfigBuilder()
        .environment("ROOT", "root")
        .harness.active("native")
        .harness.environment("NATIVE", "native")
        .harness.active("extra")
        .harness.environment("EXTRA", "extra")
        .build()
    )
    document = config.toDocument()
    assert document["environment"] == {"ROOT": "root"}
    document["harnesses"]["opencode"]["environment"] = {"OPENCODE": "opencode"}

    loaded = AgentConfig.fromDocument(document)
    assert loaded.environment == {"ROOT": "root"}
    assert loaded.harnesses["native"].environment == {"NATIVE": "native"}
    assert loaded.harnesses["extra"].environment == {"EXTRA": "extra"}
    assert loaded.harnesses["opencode"].environment == {"OPENCODE": "opencode"}


def test_save_uses_private_permissions_and_default_adapter(tmp_path):
    config = AgentConfigBuilder().build()
    assert config.paths.adapter == (Path.home() / ".agents" / "adapter").resolve()
    assert config.paths.workspace == Path.cwd().resolve()
    assert config.exec == EnvironmentPolicy(mode="host", inheritHome=True)

    target = tmp_path / "secure" / "config.json"
    config.save(target)

    assert modeOf(target.parent) == 0o700
    assert modeOf(target) == 0o600


def test_load_rejects_missing_and_wrong_schema(tmp_path):
    with pytest.raises(FileNotFoundError):
        AgentConfig.load(tmp_path / "missing.json")

    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps({"schemaVersion": 2}), encoding="utf-8")
    with pytest.raises(ValueError, match="schemaVersion"):
        AgentConfig.load(invalid)
