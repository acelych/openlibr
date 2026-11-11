"""Upstream configuration values, immutable builder and persistence."""

import json
from pathlib import Path
import stat

import pytest

from openlibr.agent.utils.configuration import (
    AgentConfig,
    AgentConfigBuilder,
    EnvironmentPolicy,
    HarnessConfig,
    PathBinding,
    PathConfig,
)


pytestmark = pytest.mark.unit


def modeOf(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_builder_groups_options_and_public_values(tmp_path):
    builder = (
        AgentConfigBuilder()
        .harness("native")
        .model("provider/model")
        .option("allowedTools", ["run_command"])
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


def test_builder_is_copy_on_write(tmp_path):
    base = AgentConfigBuilder().workspace(tmp_path / "base")
    changed = base.workspace(tmp_path / "changed")
    withEnvironment = base.environment("KEY", "value")
    selected = base.harness("native")

    assert base.build().paths.workspace == (tmp_path / "base").resolve()
    assert changed.build().paths.workspace == (tmp_path / "changed").resolve()
    assert base.build().environment == {}
    assert withEnvironment.build().environment == {"KEY": "value"}
    assert base.build().activeHarness == "opencode"
    assert set(base.build().harnesses) == {"opencode"}
    assert selected.build().activeHarness == "native"
    assert set(selected.build().harnesses) == {"opencode", "native"}


def test_from_source_copies_every_group(tmp_path):
    source = (
        AgentConfigBuilder()
        .workspace(tmp_path / "workspace")
        .adapter(tmp_path / "adapter")
        .environment("NATIVE_API_KEY", "source")
        .exec("mode", "host")
        .harness("native")
        .model("source/model")
        .option("baseUrl", "http://127.0.0.1:8000/v1")
    )
    clone = (
        AgentConfigBuilder(source)
        .active("opencode")
        .model("copy/model")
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

    extended = source.option("extra", True)
    assert "extra" not in cloneConfig.optionsFor("native")
    assert extended.build().optionsFor("native")["extra"] is True

    assert source.build().environment == {"NATIVE_API_KEY": "source"}
    assert source.build().harnesses["native"].model == "source/model"
    with pytest.raises(TypeError):
        AgentConfigBuilder(object())


def test_builder_values_accept_source_builders(tmp_path):
    source = (
        AgentConfigBuilder()
        .workspace(tmp_path / "workspace")
        .adapter(tmp_path / "adapter")
        .environment("KEY", "value")
        .exec("mode", "host")
        .harness("native")
        .model("source/model")
        .option("baseUrl", "http://127.0.0.1:8000/v1")
    )
    target = (
        AgentConfigBuilder()
        .group(source)
        .active(source)
        .workspace(source)
        .adapter(source)
        .environment(source)
        .exec(source)
        .execPolicy(source)
        .model(source)
        .option("baseUrl", source)
    )

    built = target.build()
    assert built.activeHarness == "native"
    assert built.paths.workspace == (tmp_path / "workspace").resolve()
    assert built.paths.adapter == (tmp_path / "adapter").resolve()
    assert built.environment == {"KEY": "value"}
    assert built.exec == source.exec()
    assert built.harnesses["native"].model == "source/model"
    assert built.optionsFor("native") == {
        "baseUrl": "http://127.0.0.1:8000/v1",
    }

    changedSource = (
        source
        .workspace(tmp_path / "changed")
        .environment("KEY", "changed")
        .exec("mode", "sandbox")
        .model("changed/model")
        .option("baseUrl", "changed")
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
        .exec("mode", "host")
        .exec("network", False)
    )
    target = (
        AgentConfigBuilder()
        .environment("KEY", source)
        .exec("mode", source)
    )

    built = target.build()
    assert built.environment == {"KEY": "source"}
    assert built.exec.mode == "host"
    assert built.exec.network is True

    with pytest.raises(KeyError):
        target.environment("missing", source)
    with pytest.raises(ValueError, match="Unknown execution setting"):
        target.exec("notAField", source)
    with pytest.raises(TypeError):
        target.environment(source, "value")
    with pytest.raises(TypeError):
        target.exec(source, "value")


def test_group_accepts_source_builder_and_overrides_same_names():
    source = (
        AgentConfigBuilder()
        .group(HarnessConfig("native", "source/model", {"a": 1}))
        .group(HarnessConfig("extra"))
    )
    target = (
        AgentConfigBuilder()
        .group(HarnessConfig("native", "target/model", {"a": 0}))
        .group(source)
    )

    built = target.build()
    assert built.harnesses["native"].model == "source/model"
    assert built.optionsFor("native") == {"a": 1}
    assert "extra" in built.harnesses
    assert built.activeHarness == "opencode"


def test_active_and_policy_accept_source_builders():
    source = AgentConfigBuilder().harness("native")
    target = AgentConfigBuilder().harness("native")

    assert target.active(source).build().activeHarness == "native"
    with pytest.raises(ValueError, match="not configured"):
        AgentConfigBuilder().active(source)

    policy = EnvironmentPolicy(mode="host")
    copied = AgentConfigBuilder().execPolicy(
        AgentConfigBuilder().execPolicy(policy),
    )
    assert copied.exec() is policy


def test_model_and_option_report_missing_source_groups_and_keys():
    source = AgentConfigBuilder().harness("other").model("other/model")
    target = AgentConfigBuilder().harness("native")

    with pytest.raises(ValueError, match="not configured in source"):
        target.model(source)
    with pytest.raises(ValueError, match="not configured in source"):
        target.option("key", source)

    sourceOption = AgentConfigBuilder().harness("native").option("key", "value")
    with pytest.raises(KeyError):
        target.option("missing", sourceOption)
    assert target.option("key", sourceOption).build().optionsFor("native") == {
        "key": "value",
    }


def test_group_adds_and_replaces_named_groups(tmp_path):
    builder = AgentConfigBuilder().group(
        HarnessConfig("native", "first/model", {"baseUrl": "a"}),
    )
    config = builder.build()

    assert config.activeHarness == "opencode"
    assert config.harnesses["native"].model == "first/model"
    assert config.optionsFor("native") == {"baseUrl": "a"}

    replaced = builder.group(
        HarnessConfig("native", "second/model", {"baseUrl": "b"}),
    )

    assert replaced.build().harnesses["native"].model == "second/model"
    assert replaced.build().optionsFor("native") == {"baseUrl": "b"}
    assert builder.build().harnesses["native"].model == "first/model"
    with pytest.raises(ValueError, match="HarnessConfig"):
        builder.group(object())


def test_active_requires_an_existing_group():
    builder = AgentConfigBuilder().group(HarnessConfig("native"))

    assert builder.active("native").build().activeHarness == "native"
    with pytest.raises(ValueError, match="not configured"):
        builder.active("missing")
    assert builder.build().activeHarness == "opencode"


def test_exec_getter_setter_and_policy(tmp_path):
    builder = AgentConfigBuilder()
    assert builder.exec() == EnvironmentPolicy()

    changed = builder.exec("mode", "host")
    assert isinstance(changed, AgentConfigBuilder)
    assert builder.exec().mode == "sandbox"
    assert changed.exec().mode == "host"

    changed = changed.exec("tempRoot", tmp_path / "tmp")
    changed = changed.exec("bindings", (
        PathBinding(tmp_path, target="${RUN}/mounted", writable=True),
    ))
    assert changed.exec().tempRoot == tmp_path / "tmp"
    assert changed.exec().bindings == (
        PathBinding(tmp_path, target="${RUN}/mounted", writable=True),
    )

    policy = EnvironmentPolicy(
        mode="host",
        tempRoot=tmp_path / "policy-tmp",
        artifactDirectory=tmp_path / "policy-artifacts",
    )
    replaced = changed.execPolicy(policy)
    assert replaced.build().exec is policy
    assert changed.build().exec.mode == "host"

    with pytest.raises(ValueError, match="Unknown execution setting"):
        builder.exec("notAField", 1)
    with pytest.raises(ValueError, match="workspaceAccess"):
        builder.exec("workspaceAccess", "sometimes")
    with pytest.raises(TypeError):
        builder.exec("mode")
    with pytest.raises(ValueError, match="EnvironmentPolicy"):
        builder.execPolicy(object())


def test_repeated_builds_are_independent(tmp_path):
    builder = (
        AgentConfigBuilder()
        .workspace(tmp_path / "workspace")
        .harness("native")
        .option("key", "value")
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
    assert first.revision == 1
    assert second.revision == 0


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
        .harness("native")
        .model("provider/model")
        .workspace(tmp_path / "workspace")
        .exec("mode", "host")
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
        .harness("native")
        .model("provider/model")
        .option("baseUrl", "http://127.0.0.1:8000/v1")
        .environment("NATIVE_API_KEY", "SOME_ENV_NAME")
        .exec("mode", "host")
        .exec("tempRoot", tmp_path / "tmp")
        .exec("artifactDirectory", tmp_path / "artifacts")
        .exec("workspaceAccess", "read-write")
        .exec("readOnlyPaths", (tmp_path / "read",))
        .exec("writablePaths", (tmp_path / "write",))
        .exec("bindings", (
            PathBinding(tmp_path / "src", target="${HOME}/bound", writable=True),
        ))
        .exec("protectedRoots", (tmp_path / "protected",))
        .exec("network", False)
        .exec("persistSessions", False)
        .exec("retainOnFailure", True)
    )

    config = builder.build()
    before = config.revision
    target = tmp_path / "adapter" / "config.json"
    assert config.save(target) == target
    assert config.revision == before + 1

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
        "network", "persistSessions", "retainOnFailure",
    }


def test_save_uses_private_permissions_and_default_adapter(tmp_path):
    config = AgentConfigBuilder().build()
    assert config.paths.adapter == (Path.home() / ".agents" / "adapter").resolve()
    assert config.paths.workspace == Path.cwd().resolve()
    assert config.exec == EnvironmentPolicy()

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
