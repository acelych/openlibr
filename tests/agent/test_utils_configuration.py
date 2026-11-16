"""Configuration value snapshots and construction-time builders."""

from dataclasses import fields
import builtins
import json
from pathlib import Path
import stat

import pytest

from openlibr.agent import AgentConfigBuilder, Harness
from openlibr.agent.utils.config import (
    AgentConfig,
    EnvironmentPolicy,
    ProviderConfig,
    HarnessConfig,
    ModelSpec,
    PathBinding,
    PathConfig,
)


pytestmark = pytest.mark.unit


def executablePath(tmp_path, name="adapter-binary"):
    path = tmp_path / name
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_to_builder_copies_an_explicit_config_without_loading_a_default_product(
    tmp_path, monkeypatch,
):
    config = AgentConfig(
        PathConfig(tmp_path, tmp_path / "adapter"),
        harness=HarnessConfig(FirstHarness, {"nested": [1]}),
    )
    original = builtins.__import__

    def checked_import(name, *args, **kwargs):
        if name.endswith("harness.native"):
            raise AssertionError("Copying a value must not select a product")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", checked_import)
    copied = config.toBuilder()
    copied.harness.options["nested"].append(2)
    assert copied.harness.impl() is FirstHarness
    assert config.harness.options == {"nested": [1]}


class FirstHarness(Harness):
    """Config-only harness used to exercise type selection without running."""

    name = "first"

    @classmethod
    def default(cls, cfg: AgentConfigBuilder) -> None:
        cfg.harness.options.setdefault("selectedBy", "first")

    def listModels(self):
        return []

    def _executeNative(self) -> None:
        return None


class SecondHarness(Harness):
    """A second config-only implementation with a distinct default action."""

    name = "second"

    @classmethod
    def default(cls, cfg: AgentConfigBuilder) -> None:
        cfg.harness.options["selectedBy"] = "second"

    def listModels(self):
        return []

    def _executeNative(self) -> None:
        return None


class RecordingHarness(Harness):
    """Capture the exact root builder passed to ``default``."""

    name = "recording"

    seen: list[AgentConfigBuilder] = []

    @classmethod
    def default(cls, cfg: AgentConfigBuilder) -> None:
        cls.seen.append(cfg)
        cfg.harness.options["recorded"] = True

    def listModels(self):
        return []

    def _executeNative(self) -> None:
        return None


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


def legacyHarness(document, name):
    provider = document["provider"]
    return {
        "harness": name,
        "executable": document["executable"],
        "model": "legacy/model",
        "gateway": (
            None
            if provider is None
            else {
                "baseUrl": provider["base_url"],
                "apiKeyEnv": provider["api_key_env"],
            }
        ),
        "configFile": document["config_file"],
        "environment": dict(document["environment"]),
        "options": dict(document["options"]),
    }


def selectModel(config, model):
    """Derive a new snapshot with a construction-time model."""
    return config.toBuilder().model(model).build()


def execSourceValues(tmp_path):
    return {
        "mode": "host",
        "backend_executable": "custom-sandbox",
        "temp_root": tmp_path / "tmp",
        "artifact_directory": tmp_path / "artifacts",
        "workspace_access": "read-write",
        "inherit_environment": ("PATH", "LANG"),
        "read_only_paths": (tmp_path / "read",),
        "writable_paths": (tmp_path / "write",),
        "bindings": (PathBinding(tmp_path / "src"),),
        "protected_roots": (tmp_path / "protected",),
        "runtime_paths": (tmp_path / "runtime",),
        "network": False,
        "persist_sessions": False,
        "retain_on_failure": True,
        "inherit_home": True,
    }


class TestBuilderSnapshots:
    def test_builder_groups_options_and_public_values(self, tmp_path):
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .environment.set("NATIVE_API_KEY", "value")
            .harness(FirstHarness)
        )
        builder.harness.options["allowedTools"] = ["run_command"]

        config = builder.build()

        assert config.harness.impl is FirstHarness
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

    def test_harness_options_are_deep_copied_json_values(self, tmp_path):
        nested = {"items": [1, 2.5, True, None, {"key": "value"}]}
        group = HarnessConfig(FirstHarness, {"nested": nested})
        nested["items"].append("changed")

        assert group.options == {
            "nested": {"items": [1, 2.5, True, None, {"key": "value"}]},
        }
        options = group.options
        options["nested"]["items"].append("changed again")
        assert group.options == {
            "nested": {"items": [1, 2.5, True, None, {"key": "value"}]},
        }

        builder = AgentConfigBuilder().harness(FirstHarness)
        builder.harness.options["nested"] = {
            "items": [1, 2.5, True, None, {"key": "value"}],
        }
        first = builder.build()
        second = builder.build()
        first.harness.options["nested"]["items"].append("first only")
        assert "first only" not in second.harness.options["nested"]["items"]

        cyclic = []
        cyclic.append(cyclic)
        with pytest.raises(ValueError, match="cycles"):
            HarnessConfig(FirstHarness, options={"cycle": cyclic})
        with pytest.raises(ValueError, match="JSON"):
            HarnessConfig(FirstHarness, options={"path": tmp_path})
        with pytest.raises(ValueError, match="finite"):
            HarnessConfig(FirstHarness, options={"value": float("nan")})
        with pytest.raises(ValueError, match="JSON"):
            HarnessConfig(FirstHarness, options={"value": object()})
        with pytest.raises(ValueError, match="object names"):
            HarnessConfig(FirstHarness, options={"value": {1: "bad"}})

    def test_builder_is_mutable_and_build_snapshots_are_independent(
        self, tmp_path,
    ):
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "base")
            .harness.provider(
                ProviderConfig("https://example.com/v1", provider="native"),
            )
        )
        snapshot = builder.build()

        assert builder.environment.set("KEY", "value") is builder
        assert builder.paths.workspace(tmp_path / "changed") is builder
        assert builder.harness(FirstHarness) is builder
        assert builder.build().paths.workspace == (
            tmp_path / "changed"
        ).resolve()
        assert builder.build().environment == {"KEY": "value"}
        assert builder.build().harness.impl is FirstHarness

        assert snapshot.paths.workspace == (tmp_path / "base").resolve()
        assert snapshot.environment == {}
        assert snapshot.harness.impl.__name__ == "NativeHarness"

    def test_from_source_copies_each_configuration_area(self, tmp_path):
        source = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .environment.set("NATIVE_API_KEY", "source")
            .exec.mode("host")
            .harness(FirstHarness)
        )
        source.harness.options["requestTimeout"] = 5.0
        clone = AgentConfigBuilder(source).harness(SecondHarness)

        sourceConfig = source.build()
        cloneConfig = clone.build()

        assert cloneConfig.harness.impl is SecondHarness
        assert cloneConfig.paths.workspace == sourceConfig.paths.workspace
        assert cloneConfig.paths.adapter == sourceConfig.paths.adapter
        assert cloneConfig.environment == {"NATIVE_API_KEY": "source"}
        assert cloneConfig.exec.mode == "host"
        assert cloneConfig.model() is None
        assert cloneConfig.harness.options == {"requestTimeout": 5.0}
        assert sourceConfig.harness.impl is FirstHarness
        assert sourceConfig.model() is None

        extended = AgentConfigBuilder(source)
        extended.harness.options["extra"] = True
        assert "extra" not in cloneConfig.harness.options
        assert extended.build().harness.options["extra"] is True

        source.paths.workspace(tmp_path / "changed")
        source.environment.set("NATIVE_API_KEY", "changed")
        assert source.build().environment == {"NATIVE_API_KEY": "changed"}
        assert source.build().paths.workspace == (
            tmp_path / "changed"
        ).resolve()
        assert cloneConfig.paths.workspace == (
            tmp_path / "workspace"
        ).resolve()
        assert cloneConfig.environment == {"NATIVE_API_KEY": "source"}
        assert cloneConfig.model() is None
        with pytest.raises(TypeError):
            AgentConfigBuilder(object())

    def test_to_builder_copies_every_scope_with_a_fresh_revision(
        self, tmp_path,
    ):
        executable = executablePath(tmp_path)
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .environment.set("ROOT", "root")
            .exec.mode("host")
            .exec.temp_root(tmp_path / "tmp")
            .exec.artifact_directory(tmp_path / "artifacts")
            .exec.workspace_access("read-write")
            .exec.network(False)
            .harness(FirstHarness)
            .harness.executable(str(executable))
            .harness.provider(ProviderConfig("https://example.com/v1", "REMOTE_KEY", provider="vendor"))
            .harness.config_file(str(tmp_path / "harness.json"))
            .harness.environment.set("HARNESS", "harness")
        )
        builder.harness.options["allowedTools"] = ["run_command"]
        config = selectModel(builder.build(), ModelSpec("provider", "model"))

        document = config.toDocument()
        assert "model" not in document["harness"]
        assert document["harness"]["impl"] == "first"
        document["revision"] = 7
        reloaded = AgentConfig.fromDocument(
            document, implementations={"first": FirstHarness},
        )
        assert reloaded.revision == 7
        assert reloaded.model() is None

        copied = reloaded.toBuilder()
        built = copied.build()

        assert isinstance(copied, AgentConfigBuilder)
        assert copied is not reloaded
        assert built.revision == 0
        assert built.model() is None
        assert built.paths.workspace == reloaded.paths.workspace
        assert built.paths.adapter == reloaded.paths.adapter
        assert built.environment == {"ROOT": "root"}
        assert built.exec == reloaded.exec
        assert built.harness.impl is FirstHarness
        assert built.harness.executable == str(executable)
        assert built.harness.provider.base_url == "https://example.com/v1"
        assert built.harness.provider.api_key_env == "REMOTE_KEY"
        assert built.harness.config_file == (
            tmp_path / "harness.json"
        ).resolve()
        assert built.harness.environment == {"HARNESS": "harness"}
        assert built.harness.options == {"allowedTools": ["run_command"]}

    def test_to_builder_is_an_independent_setup(self, tmp_path):
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .environment.set("ROOT", "root")
            .exec.mode("host")
            .exec.network(False)
            .harness(FirstHarness)
        )
        builder.harness.options["key"] = "value"
        config = selectModel(builder.build(), ModelSpec("source", "model"))

        derivedBuilder = config.toBuilder()
        derivedBuilder.paths.workspace(tmp_path / "derived")
        derivedBuilder.paths.adapter(tmp_path / "derived-adapter")
        derivedBuilder.environment.set("ROOT", "derived")
        derivedBuilder.exec.network(True)
        derivedBuilder.harness(SecondHarness)
        derivedBuilder.harness.options["key"] = "changed"

        derived = derivedBuilder.build()
        assert derived.paths.workspace == (tmp_path / "derived").resolve()
        assert derived.paths.adapter == (tmp_path / "derived-adapter").resolve()
        assert derived.environment == {"ROOT": "derived"}
        assert derived.exec.network is True
        assert derived.harness.impl is SecondHarness
        assert derived.model() == ModelSpec("source", "model")
        assert derived.harness.options == {"key": "changed"}

        assert config.paths.workspace == (tmp_path / "workspace").resolve()
        assert config.paths.adapter == (tmp_path / "adapter").resolve()
        assert config.environment == {"ROOT": "root"}
        assert config.exec.network is False
        assert config.harness.impl is FirstHarness
        assert config.model().provider == "source"
        assert config.model().name == "model"
        assert config.harness.options == {"key": "value"}
        assert config.revision == 0

    def test_to_builder_keeps_the_model_and_can_switch_harness_impl(
        self, tmp_path,
    ):
        config = selectModel(
            AgentConfigBuilder().harness(FirstHarness).build(),
            ModelSpec("provider", "model"),
        )

        derived = config.toBuilder().build()
        assert derived.model() == ModelSpec("provider", "model")
        assert derived.harness.impl is FirstHarness
        assert config.model().provider == "provider"

        switchedBuilder = config.toBuilder().harness(SecondHarness)
        switched = switchedBuilder.build()
        assert switched.harness.impl is SecondHarness
        assert switched.model() == ModelSpec("provider", "model")
        assert config.harness.impl is FirstHarness
        assert config.model().name == "model"

    def test_builder_values_accept_source_builders(self, tmp_path):
        source = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .environment.set("KEY", "value")
            .exec.mode("host")
            .harness(FirstHarness)
        )
        source.harness.options["requestTimeout"] = 5.0
        target = (
            AgentConfigBuilder()
            .paths.workspace(source)
            .paths.adapter(source)
            .environment.update(source.environment())
            .exec.policy(source)
            .harness(source)
        )

        built = target.build()
        assert built.harness.impl is FirstHarness
        assert built.paths.workspace == (tmp_path / "workspace").resolve()
        assert built.paths.adapter == (tmp_path / "adapter").resolve()
        assert built.environment == {"KEY": "value"}
        assert built.exec == source.exec.policy()
        assert built.model() is None
        assert built.harness.options == {"requestTimeout": 5.0}

        changedSource = (
            source
            .paths.workspace(tmp_path / "changed")
            .environment.set("KEY", "changed")
            .exec.mode("sandbox")
        )
        changedSource.harness.options["requestTimeout"] = 7.0
        assert changedSource.build().environment == {"KEY": "changed"}
        assert built.paths.workspace == (tmp_path / "workspace").resolve()
        assert built.environment == {"KEY": "value"}
        assert built.exec.mode == "host"
        assert built.model() is None
        assert built.harness.options == {"requestTimeout": 5.0}

    def test_repeated_builds_are_independent(self, tmp_path):
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .harness(FirstHarness)
        )
        builder.harness.options["key"] = "value"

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
        document = json.loads(
            (tmp_path / "config.json").read_text(encoding="utf-8"),
        )
        assert document["revision"] == 0


class TestEnvironmentAndExec:
    def test_environment_get_set_update_and_call(self):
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

    def test_root_environment_names_reuse_harness_validation(self, tmp_path):
        builder = AgentConfigBuilder().paths.workspace(tmp_path)
        paths = PathConfig(tmp_path, tmp_path / "adapter")

        for name in ("", "BAD=NAME", "BAD\x00NAME"):
            with pytest.raises(ValueError):
                builder.environment.set(name, "value")
            with pytest.raises(ValueError):
                builder.environment.update({name: "value"})
            with pytest.raises(ValueError):
                AgentConfig(paths, environment={name: "value"})

    def test_environment_and_exec_accept_single_source_values(self):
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
            .harness(FirstHarness)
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

    def test_policy_accepts_source_builders(self):
        policy = EnvironmentPolicy(mode="host")
        copied = AgentConfigBuilder().exec.policy(
            AgentConfigBuilder().exec.policy(policy),
        )
        assert copied.exec.policy() is policy

    def test_exec_getter_setter_and_policy(self, tmp_path):
        builder = AgentConfigBuilder().harness(FirstHarness)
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

        sandboxed = (
            AgentConfigBuilder().harness(FirstHarness).exec.mode("sandbox")
        ).build()
        assert sandboxed.exec.mode == "sandbox"
        assert sandboxed.exec.inherit_home is False
        with pytest.raises(ValueError, match="inherit_home"):
            AgentConfigBuilder().exec.mode("sandbox").exec.inherit_home(True)

    def test_each_exec_field_getter_and_setter_returns_root(self, tmp_path):
        builder = AgentConfigBuilder().harness(FirstHarness)
        values = execSourceValues(tmp_path)
        for name, value in values.items():
            setter = getattr(builder.exec, name)
            assert setter(value) is builder
            assert getattr(builder.exec, name)() == value

        assert builder.exec.inherit_home(False) is builder
        assert builder.exec.inherit_home() is False
        assert builder.exec.inherit_home(True) is builder
        assert builder.exec.inherit_home() is True
        assert builder.build().exec.network is False

    @pytest.mark.parametrize(
        "name",
        [
            "mode", "backend_executable", "temp_root", "artifact_directory",
            "workspace_access", "inherit_environment", "read_only_paths",
            "writable_paths", "bindings", "protected_roots", "runtime_paths",
            "network", "persist_sessions", "retain_on_failure", "inherit_home",
        ],
    )
    def test_exec_fields_accept_source_builders(self, tmp_path, name):
        values = execSourceValues(tmp_path)
        source = AgentConfigBuilder().exec.mode("host")
        getattr(source.exec, name)(values[name])
        target = AgentConfigBuilder()

        assert getattr(target.exec, name)(source) is target
        assert getattr(target.exec, name)() == values[name]

    @pytest.mark.parametrize(
        ("name", "bad", "match"),
        [
            ("mode", "sometimes", "sandbox or host"),
            ("backend_executable", "", "backend_executable"),
            ("workspace_access", "sometimes", "workspace_access"),
            ("inherit_environment", ("PATH", 1), "variable names"),
            ("read_only_paths", ("relative",), "Path values"),
            ("writable_paths", ("relative",), "Path values"),
            ("bindings", ("relative",), "PathBinding"),
            ("protected_roots", ("relative",), "Path values"),
            ("runtime_paths", ("relative",), "Path values"),
            ("network", "yes", "booleans"),
            ("persist_sessions", "yes", "booleans"),
            ("retain_on_failure", "yes", "booleans"),
            ("inherit_home", "yes", "booleans"),
            ("temp_root", "relative", "resource directories"),
            ("artifact_directory", "relative", "resource directories"),
        ],
    )
    def test_exec_field_value_validation(self, name, bad, match):
        builder = AgentConfigBuilder()
        with pytest.raises(ValueError, match=match):
            getattr(builder.exec, name)(bad)
        assert builder.exec.mode() == "host"
        assert builder.exec.network() is True
        with pytest.raises(ValueError, match="EnvironmentPolicy"):
            builder.exec.policy(object())


class TestHarnessConfiguration:
    def test_build_runs_the_single_static_validation_entry(
        self, tmp_path, monkeypatch,
    ):
        calls = []
        monkeypatch.setattr(
            Harness, "validate",
            classmethod(lambda cls, config: calls.append(config)),
        )
        builder = AgentConfigBuilder().harness(FirstHarness)
        builder.validate()
        builder.build()
        assert len(calls) == 2
        assert all(isinstance(config, AgentConfig) for config in calls)

    def test_build_rejects_invalid_installation_resources(self, tmp_path):
        missing = tmp_path / "missing-binary"
        builder = (
            AgentConfigBuilder()
            .harness(FirstHarness)
            .harness.executable(str(missing))
        )
        with pytest.raises(FileNotFoundError):
            builder.validate()
        with pytest.raises(FileNotFoundError):
            builder.build()

    def test_harness_type_writes_impl_and_returns_root(self):
        builder = AgentConfigBuilder()

        assert builder.harness(FirstHarness) is builder
        assert builder.harness.impl() is FirstHarness
        assert builder.build().harness.impl is FirstHarness

    def test_no_argument_harness_selects_native_and_returns_root(self):
        builder = AgentConfigBuilder().harness(FirstHarness)

        assert builder.harness() is builder
        assert builder.harness.impl().__name__ == "NativeHarness"
        builder.harness.provider(
            ProviderConfig("https://example.com/v1", provider="native"),
        )
        assert builder.build().harness.impl.__name__ == "NativeHarness"

    def test_removed_harness_helpers_are_absent(self):
        builder = AgentConfigBuilder()

        assert not hasattr(builder.harness, "name")
        assert not hasattr(builder.harness, "native")
        assert not hasattr(builder.harness, "assembleWith")
        with pytest.raises(TypeError):
            builder.harness.default("key", "value")

    def test_default_uses_current_impl_and_keeps_existing_values(self):
        fresh = AgentConfigBuilder().harness(FirstHarness)
        assert fresh.harness.default() is fresh
        assert fresh.build().harness.options == {"selectedBy": "first"}

        existing = AgentConfigBuilder().harness(FirstHarness)
        existing.harness.options["selectedBy"] = "manual"
        assert existing.harness.default() is existing
        assert existing.build().harness.options == {"selectedBy": "manual"}

    def test_default_receives_the_same_root_and_returns_it(self):
        RecordingHarness.seen = []
        builder = AgentConfigBuilder()
        assert builder.harness(RecordingHarness) is builder

        assert builder.harness.default() is builder
        assert RecordingHarness.seen == [builder]
        assert builder.build().harness.options == {"recorded": True}

    def test_default_without_impl_fails_before_running(self):
        builder = AgentConfigBuilder()
        builder.harness.impl(None)

        with pytest.raises(ValueError, match="before default"):
            builder.harness.default()

    def test_impl_setter_preserves_fields(self, tmp_path):
        executable = executablePath(tmp_path)
        builder = (
            AgentConfigBuilder()
            .harness(FirstHarness)
            .harness.executable(str(executable))
            .harness.provider(ProviderConfig("https://example.com/v1", "REMOTE_KEY", provider="vendor"))
            .harness.config_file(str(tmp_path / "harness.json"))
            .harness.environment.set("KEY", "value")
        )
        builder.harness.options["option"] = True

        assert builder.harness.impl(SecondHarness) is builder
        current = builder.build().harness
        assert current.impl is SecondHarness
        assert current.executable == str(executable)
        assert current.provider.base_url == "https://example.com/v1"
        assert current.provider.api_key_env == "REMOTE_KEY"
        assert current.config_file == (tmp_path / "harness.json").resolve()
        assert current.environment == {"KEY": "value"}
        assert current.options == {"option": True}

        with pytest.raises(ValueError, match="type"):
            builder.harness.impl("SecondHarness")

    def test_harness_call_accepts_a_value_and_a_source_builder(self, tmp_path):
        builder = AgentConfigBuilder()
        executable = executablePath(tmp_path, "replacement-binary")
        replacement = HarnessConfig(
            SecondHarness,
            {"a": 1},
            executable=str(executable),
            provider=ProviderConfig(
                "https://replacement.example/v1", "KEY", provider="vendor",
            ),
            config_file=str(tmp_path / "replacement.json"),
            environment={"REPLACEMENT": "value"},
        )

        assert builder.harness(replacement) is builder
        built = builder.build()
        assert built.harness.impl is SecondHarness
        assert built.harness.options == {"a": 1}
        assert built.harness.executable == str(executable)
        assert built.harness.provider.base_url == (
            "https://replacement.example/v1"
        )
        assert built.harness.config_file == (
            tmp_path / "replacement.json"
        ).resolve()
        assert built.harness.environment == {"REPLACEMENT": "value"}

        sourceExecutable = executablePath(tmp_path, "source-binary")
        source = AgentConfigBuilder().harness(FirstHarness)
        source.harness.options["key"] = "value"
        source.harness.executable(str(sourceExecutable))
        sourceBuilder = AgentConfigBuilder()
        assert sourceBuilder.harness(source) is sourceBuilder
        copied = sourceBuilder.build().harness
        assert copied.impl is FirstHarness
        assert copied.options == {"key": "value"}
        assert copied.executable == str(sourceExecutable)

        with pytest.raises(TypeError, match="Harness value"):
            builder.harness(object())

    def test_harness_options_are_a_real_mutable_dict(self):
        builder = AgentConfigBuilder().harness(FirstHarness)

        builder.harness.options["a"] = 1
        builder.harness.options.update({"b": 2})
        assert builder.build().harness.options == {"a": 1, "b": 2}
        del builder.harness.options["a"]
        assert builder.build().harness.options == {"b": 2}

        builder.harness.options = {"c": 3}
        assert builder.build().harness.options == {"c": 3}
        with pytest.raises(ValueError, match="mapping"):
            builder.harness.options = object()

    def test_harness_provider_getter_setter_and_source_builder(self):
        builder = AgentConfigBuilder().harness(FirstHarness)
        assert builder.harness.provider() is None

        with pytest.raises(ValueError, match="bare URL"):
            builder.harness.provider("http://127.0.0.1:8000/v1")

        configured = ProviderConfig("https://example.com/v1", "REMOTE_KEY", provider="vendor")
        assert builder.harness.provider(configured) is builder
        assert builder.build().harness.provider is not configured
        assert builder.build().harness.provider.api_key_env == "REMOTE_KEY"
        assert builder.harness.provider(None) is builder
        assert builder.harness.provider() is None

        source = AgentConfigBuilder().harness(FirstHarness)
        source.harness.provider(
            ProviderConfig(
                "https://source.example/v1", "SOURCE_KEY", provider="vendor",
            ),
        )
        assert builder.harness.provider(source) is builder
        assert builder.build().harness.provider.base_url == (
            "https://source.example/v1"
        )
        assert builder.build().harness.provider.api_key_env == "SOURCE_KEY"

        with pytest.raises(ValueError, match="ProviderConfig"):
            builder.harness.provider(1)

    def test_harness_executable_getter_setter_and_source_builder(self, tmp_path):
        executable = executablePath(tmp_path)
        fromSource = executablePath(tmp_path, "from-source")
        builder = AgentConfigBuilder().harness(FirstHarness)
        assert builder.harness.executable() is None

        assert builder.harness.executable(str(executable)) is builder
        assert builder.harness.executable() == str(executable)
        assert builder.build().harness.executable == str(executable)
        assert builder.harness.executable(None) is builder
        assert builder.harness.executable() is None

        source = AgentConfigBuilder().harness(FirstHarness)
        source.harness.executable(str(fromSource))
        assert builder.harness.executable(source) is builder
        assert builder.harness.executable() == str(fromSource)

        with pytest.raises(ValueError, match="executable"):
            builder.harness.executable("").build()

    def test_harness_config_file_and_environment_getters_and_sources(
        self, tmp_path,
    ):
        target = tmp_path / "config.json"
        builder = AgentConfigBuilder().harness(FirstHarness)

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

        fileSource = AgentConfigBuilder().harness(FirstHarness)
        fileSource.harness.config_file(str(tmp_path / "from-source.json"))
        assert builder.harness.config_file(fileSource) is builder
        assert builder.harness.config_file() == (
            tmp_path / "from-source.json"
        ).resolve()

        assert builder.harness.environment() == {}
        assert builder.harness.environment.set("KEY", "value") is builder
        assert builder.harness.environment.set("OTHER", "second") is builder
        assert builder.harness.environment() == {
            "KEY": "value", "OTHER": "second",
        }
        assert builder.harness.environment.get("KEY") == "value"
        snapshot = builder.harness.environment()
        snapshot["KEY"] = "changed"
        assert builder.harness.environment()["KEY"] == "value"

        environmentSource = AgentConfigBuilder().harness(FirstHarness)
        environmentSource.harness.environment.set("SOURCE", "source")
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
            FirstHarness,
            config_file=str(tmp_path / "nested" / ".." / "config.json"),
            environment={"KEY": "value"},
        )
        assert group.config_file == target.resolve()
        environment = group.environment
        environment["KEY"] = "changed"
        assert group.environment == {"KEY": "value"}

        with pytest.raises(ValueError, match="config_file"):
            HarnessConfig(FirstHarness, config_file="")
        with pytest.raises(ValueError, match="config_file"):
            HarnessConfig(FirstHarness, config_file=1)


class TestProvider:
    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1:8000/v1",
            "https://example.com/v1",
            "http://example.com:65535/v1",
            "https://[::1]:8080/v1",
        ],
    )
    def test_provider_accepts_absolute_http_urls(self, url):
        assert ProviderConfig(url, provider="local").base_url == url

    @pytest.mark.parametrize(
        "url",
        [
            "",
            "ftp://example.com/v1",
            "httpx://example.com/v1",
            "example.com/v1",
            "/v1",
            "http://",
            "http:///v1",
            "http://example.com/v1?x=1",
            "http://example.com/v1#fragment",
            "http://user@example.com/v1",
            "http://user:pw@example.com/v1",
            "http://example.com:0/v1",
            "http://example.com:65536/v1",
            "http://example.com:99999/v1",
            "http://example.com/a b",
            "http://example.com/v1\t",
            "http://example.com/v1\x00",
            "http://example.com/v1\x7f",
            1,
            None,
        ],
    )
    def test_provider_rejects_invalid_urls(self, url):
        with pytest.raises(ValueError):
            ProviderConfig(url, provider="local")

    @pytest.mark.parametrize(
        "apiKeyEnv",
        ["", "1KEY", "WITH-DASH", "WITH SPACE", "WITH.DOT", 1],
    )
    def test_provider_rejects_invalid_api_key_environment(self, apiKeyEnv):
        with pytest.raises(ValueError):
            ProviderConfig("https://example.com/v1", apiKeyEnv, provider="local")

    @pytest.mark.parametrize("apiKeyEnv", [None, "_KEY", "A1", "NATIVE_API_KEY"])
    def test_provider_accepts_valid_api_key_environment(self, apiKeyEnv):
        provider = ProviderConfig(
            "https://example.com/v1", apiKeyEnv, provider="local",
        )
        assert provider.api_key_env == apiKeyEnv

    @pytest.mark.parametrize("provider", ["cannbot", "local"])
    def test_provider_accepts_a_provider_id(self, provider):
        assert ProviderConfig(
            "https://example.com/v1", provider=provider,
        ).provider == provider

    def test_provider_requires_a_provider_id(self):
        with pytest.raises(TypeError, match="provider"):
            ProviderConfig("https://example.com/v1")

    @pytest.mark.parametrize("provider", ["", "with space", "with\ttab", 1])
    def test_provider_rejects_invalid_provider_ids(self, provider):
        with pytest.raises(ValueError):
            ProviderConfig("https://example.com/v1", provider=provider)


class TestModelSpec:
    def test_model_config_identity_reasoning_equality_and_hash(self):
        with pytest.raises(ValueError, match="provider"):
            ModelSpec("", "name")
        with pytest.raises(ValueError, match="provider"):
            ModelSpec(" ", "name")
        with pytest.raises(ValueError, match="name"):
            ModelSpec("provider", "")
        with pytest.raises(ValueError, match="name"):
            ModelSpec("provider", " ")
        with pytest.raises(ValueError, match="reasoning"):
            ModelSpec("provider", "name", reasoning="")
        with pytest.raises(ValueError, match="reasoning"):
            ModelSpec("provider", "name", reasoning=" ")

        model = ModelSpec("provider", "name")
        assert model.provider == "provider"
        assert model.name == "name"
        assert model.reasoning is None
        assert not hasattr(ModelSpec, "fromId")

        same = ModelSpec("provider", "name")
        reasoning = ModelSpec("provider", "name", "high")
        assert model == same
        assert model != reasoning
        assert hash(model) == hash(same)
        assert len({model, same, reasoning}) == 2

    def test_root_builder_owns_the_model_entry(self):
        builder = AgentConfigBuilder()

        assert builder.model() is None
        assert not hasattr(builder.harness, "model")
        assert not hasattr(builder.harness, "defaultModel")
        with pytest.raises(TypeError):
            HarnessConfig(FirstHarness, model="provider/model")
        with pytest.raises(ValueError, match="options"):
            HarnessConfig(FirstHarness, "provider/model")

    def test_model_config_and_dynamic_configuration_state(self, tmp_path):
        builder = (
            AgentConfigBuilder().paths.workspace(tmp_path).harness(FirstHarness)
        )
        config = builder.build()
        assert config.model() is None
        assert not hasattr(config, "useModel")
        assert not hasattr(config, "availableModels")

        model = ModelSpec("provider", "name")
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


class TestExplain:
    def test_explain_supports_all_current_dotted_keys(self, tmp_path):
        executable = executablePath(tmp_path)
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .environment.set("ROOT", "root")
            .exec.mode("host")
            .exec.read_only_paths((tmp_path / "read",))
            .harness(FirstHarness)
            .harness.executable(str(executable))
            .harness.provider(ProviderConfig("https://example.com/v1", "REMOTE_KEY", provider="vendor"))
            .harness.config_file(str(tmp_path / "harness.json"))
            .harness.environment.set("HARNESS", "value")
        )
        builder.harness.options["key"] = "value"
        config = builder.build()

        assert config.explain("revision") == {
            "key": "revision", "value": 0, "source": "current",
        }
        assert config.explain("environment")["value"] == {"ROOT": "root"}
        assert config.explain("environment.ROOT")["value"] == "root"
        assert config.explain("paths.workspace")["value"] == (
            tmp_path / "workspace"
        ).resolve()
        assert config.explain("paths.adapter")["value"] == (
            tmp_path / "adapter"
        ).resolve()
        assert config.explain("exec")["value"] is config.exec
        assert config.explain("harness")["value"] is config.harness
        assert config.explain("harness.impl")["value"] is FirstHarness
        assert config.explain("harness.executable")["value"] == str(executable)
        assert config.explain("harness.provider")["value"] is config.harness.provider
        assert config.explain("harness.provider.base_url")["value"] == (
            "https://example.com/v1"
        )
        assert config.explain("harness.provider.api_key_env")["value"] == "REMOTE_KEY"
        assert config.explain("harness.config_file")["value"] == (
            tmp_path / "harness.json"
        ).resolve()
        assert config.explain("harness.environment")["value"] == {
            "HARNESS": "value",
        }
        assert config.explain("harness.environment.HARNESS")["value"] == "value"
        assert config.explain("harness.options")["value"] == {"key": "value"}
        assert config.explain("harness.options.key")["value"] == "value"
        assert config.explain("paths.workspace")["source"] == "current"

    @pytest.mark.parametrize(
        "name",
        [item.name for item in fields(EnvironmentPolicy)],
    )
    def test_explain_supports_every_exec_field(self, tmp_path, name):
        builder = AgentConfigBuilder().harness(FirstHarness).exec.mode("host")
        values = execSourceValues(tmp_path)
        getattr(builder.exec, name)(values[name])
        config = builder.build()

        assert config.explain(f"exec.{name}")["value"] == getattr(
            config.exec, name,
        )

    @pytest.mark.parametrize(
        "old",
        [
            "harnesses.native.model",
            "activeHarness",
            "exec.tempRoot",
            "exec.readOnlyPaths",
            "harness.configFile",
            "harness.model",
            "harness.name",
            "paths.missing",
            "harness.options.missing",
            "harness.environment.MISSING",
            "harness.provider.missing",
            "unknown",
        ],
    )
    def test_explain_rejects_removed_or_unknown_keys(self, old):
        config = AgentConfigBuilder().harness(FirstHarness).build()

        with pytest.raises(KeyError):
            config.explain(old)

    def test_explain_unbound_harness_returns_none_but_rejects_children(
        self, tmp_path,
    ):
        config = AgentConfig(PathConfig(tmp_path, tmp_path / "adapter"))

        assert config.explain("harness")["value"] is None
        with pytest.raises(KeyError):
            config.explain("harness.impl")


class TestPersistence:
    def test_schema_five_document_round_trips_by_impl_name(self, tmp_path):
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .environment.set("ROOT", "root")
            .exec.mode("sandbox")
            .harness(FirstHarness)
            .harness.provider(ProviderConfig(
                "https://example.com/v1", "REMOTE_KEY", provider="cannbot",
            ))
            .harness.environment.set("NATIVE", "native")
        )
        builder.harness.options["allowedTools"] = ["run_command"]
        config = selectModel(builder.build(), ModelSpec("provider", "model"))

        document = config.toDocument()

        assert document["schemaVersion"] == 5
        assert "harness" in document
        assert "harnesses" not in document
        assert "activeHarness" not in document
        assert set(document["harness"]) == {
            "impl", "executable", "provider", "config_file",
            "environment", "options",
        }
        assert document["harness"]["provider"] == {
            "provider": "cannbot",
            "base_url": "https://example.com/v1",
            "api_key_env": "REMOTE_KEY",
        }
        assert document["harness"]["impl"] == "first"
        assert isinstance(document["harness"]["impl"], str)
        assert "name" not in document["harness"]
        assert "model" not in document["harness"]
        assert set(document["exec"]) == {
            "mode", "backend_executable", "temp_root", "artifact_directory",
            "workspace_access", "inherit_environment", "read_only_paths",
            "writable_paths", "bindings", "protected_roots", "runtime_paths",
            "network", "persist_sessions", "retain_on_failure", "inherit_home",
        }

        with pytest.raises(ValueError, match="implementations"):
            AgentConfig.fromDocument(document)
        with pytest.raises(ValueError, match="not registered"):
            AgentConfig.fromDocument(
                document, implementations={"other": SecondHarness},
            )

        loaded = AgentConfig.fromDocument(
            document, implementations={"first": FirstHarness},
        )
        assert loaded.harness.impl is FirstHarness
        assert loaded.model() is None
        assert loaded.toDocument() == document

        explicit = AgentConfig.fromDocument(document, impl=SecondHarness)
        assert explicit.harness.impl is SecondHarness

        explicitWithMapping = AgentConfig.fromDocument(
            document, impl=SecondHarness,
            implementations={"first": FirstHarness},
        )
        assert explicitWithMapping.harness.impl is SecondHarness

    def test_schema_five_rejects_the_legacy_gateway_alias(self, tmp_path):
        document = AgentConfigBuilder().harness(FirstHarness).build().toDocument()
        document["harness"]["gateway"] = None

        with pytest.raises(ValueError, match="Unknown harness keys"):
            AgentConfig.fromDocument(document, impl=FirstHarness)

    def test_schema_five_provider_requires_an_explicit_id(self, tmp_path):
        config = (
            AgentConfigBuilder()
            .harness(FirstHarness)
            .harness.provider(ProviderConfig(
                "https://example.com/v1", provider="vendor",
            ))
            .build()
        )
        document = config.toDocument()
        del document["harness"]["provider"]["provider"]

        with pytest.raises(ValueError, match="provider is required"):
            AgentConfig.fromDocument(document, impl=FirstHarness)

    def test_version_three_document_still_requires_explicit_impl(
        self, tmp_path,
    ):
        config = (
            AgentConfigBuilder()
            .harness(FirstHarness)
            .harness.provider(ProviderConfig(
                "https://example.com/v1", provider="vendor",
            ))
            .build()
        )
        document = config.toDocument()
        document["schemaVersion"] = 3
        document["harness"].pop("impl")
        document["harness"]["gateway"] = document["harness"].pop("provider")

        with pytest.raises(ValueError, match="impl"):
            AgentConfig.fromDocument(
                document, implementations={"first": FirstHarness},
            )

        with pytest.raises(ValueError, match="legacy schema v3 gateway"):
            AgentConfig.fromDocument(document, impl=FirstHarness)

    def test_version_two_document_migrates_real_fields_with_explicit_impl(
        self, tmp_path,
    ):
        executable = executablePath(tmp_path)
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .environment.set("ROOT", "root")
            .exec.mode("host")
            .harness(FirstHarness)
            .harness.executable(str(executable))
            .harness.provider(ProviderConfig("https://example.com/v1", "REMOTE_KEY", provider="vendor"))
            .harness.config_file(str(tmp_path / "harness.json"))
            .harness.environment.set("HARNESS", "value")
        )
        builder.harness.options["allowedTools"] = ["run_command"]
        document = builder.build().toDocument()
        document["schemaVersion"] = 2
        document["harness"].pop("impl")
        document["harness"]["name"] = "legacy-name-is-ignored"
        provider = document["harness"].pop("provider")
        document["harness"]["gateway"] = None if provider is None else {
            "base_url": provider["base_url"],
            "api_key_env": provider["api_key_env"],
        }

        with pytest.raises(ValueError, match="impl"):
            AgentConfig.fromDocument(document)

        with pytest.raises(ValueError, match="legacy schema v2 gateway"):
            AgentConfig.fromDocument(document, impl=SecondHarness)

        document["harness"]["gateway"] = None
        loaded = AgentConfig.fromDocument(document, impl=SecondHarness)
        assert loaded.harness.impl is SecondHarness
        assert loaded.harness.executable == str(executable)
        assert loaded.harness.provider is None
        assert loaded.harness.config_file == (
            tmp_path / "harness.json"
        ).resolve()
        assert loaded.harness.environment == {"HARNESS": "value"}
        assert loaded.harness.options == {"allowedTools": ["run_command"]}

        migrated = loaded.toDocument()
        assert migrated["schemaVersion"] == 5
        assert "name" not in migrated["harness"]
        assert migrated["harness"]["impl"] == "second"

    def test_version_one_document_folds_the_active_harness(self, tmp_path):
        builder = (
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
                PathBinding(
                    tmp_path / "src", target="${HOME}/bound", writable=True,
                ),
            ))
            .exec.protected_roots((tmp_path / "protected",))
            .exec.network(False)
            .exec.persist_sessions(False)
            .exec.retain_on_failure(True)
            .harness(FirstHarness)
            .harness.provider(ProviderConfig("https://example.com/v1", "REMOTE_KEY", provider="vendor"))
            .harness.config_file(str(tmp_path / "harness.json"))
            .harness.environment.set("EXTRA", "extra")
        )
        builder.harness.options["allowedTools"] = ["run_command"]
        versionThree = builder.build().toDocument()

        versionOne = {
            "schemaVersion": 1,
            "paths": versionThree["paths"],
            "environment": versionThree["environment"],
            "exec": legacyExec(versionThree["exec"]),
            "activeHarness": "extra",
            "harnesses": {
                "native": {
                    "harness": "native",
                    "model": "native/model",
                    "options": {"old": True},
                },
                "extra": legacyHarness(versionThree["harness"], "extra"),
            },
            "revision": 4,
        }

        with pytest.raises(ValueError, match="impl"):
            AgentConfig.fromDocument(versionOne)

        with pytest.raises(ValueError, match="legacy schema v1 gateway"):
            AgentConfig.fromDocument(versionOne, impl=FirstHarness)

        versionOne["harnesses"]["extra"]["gateway"] = None
        loaded = AgentConfig.fromDocument(versionOne, impl=FirstHarness)

        assert loaded.revision == 4
        assert loaded.harness.impl is FirstHarness
        assert loaded.model() is None
        assert loaded.harness.provider is None
        assert loaded.harness.config_file == (
            tmp_path / "harness.json"
        ).resolve()
        assert loaded.harness.environment == {"EXTRA": "extra"}
        assert loaded.harness.options == {"allowedTools": ["run_command"]}
        assert loaded.environment == {"ROOT": "root"}
        assert loaded.exec.mode == "host"
        assert loaded.exec.network is False
        assert loaded.exec.read_only_paths == (tmp_path / "read",)

        migrated = loaded.toDocument()
        assert migrated["schemaVersion"] == 5
        assert "harnesses" not in migrated
        assert "activeHarness" not in migrated
        assert "name" not in migrated["harness"]
        assert migrated["harness"]["impl"] == "first"

        with pytest.raises(ValueError, match="is not configured"):
            AgentConfig.fromDocument(
                {**versionOne, "activeHarness": "missing"},
                impl=FirstHarness,
            )

    def test_save_and_load_round_trip_every_exec_field(self, tmp_path):
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .harness(FirstHarness)
            .environment.set("NATIVE_API_KEY", "SOME_ENV_NAME")
        )
        builder.harness.options["requestTimeout"] = 5.0
        values = execSourceValues(tmp_path)
        for name, value in values.items():
            getattr(builder.exec, name)(value)

        config = selectModel(builder.build(), ModelSpec("provider", "model"))
        before = config.revision
        target = tmp_path / "adapter" / "config.json"
        assert config.save(target) == target
        assert config.revision == before

        loaded = AgentConfig.load(
            target, implementations={"first": FirstHarness},
        )

        assert loaded.revision == config.revision
        assert loaded.paths.workspace == config.paths.workspace
        assert loaded.paths.adapter == config.paths.adapter
        assert loaded.environment == config.environment
        assert loaded.harness.impl is FirstHarness
        assert loaded.model() is None
        assert loaded.harness.options == config.harness.options
        assert loaded.exec == config.exec
        assert loaded.exec.bindings == config.exec.bindings

        document = json.loads(target.read_text(encoding="utf-8"))
        assert document["schemaVersion"] == 5
        assert "harnesses" not in document
        assert set(document["exec"]) == {
            "mode", "backend_executable", "temp_root", "artifact_directory",
            "workspace_access", "inherit_environment", "read_only_paths",
            "writable_paths", "bindings", "protected_roots", "runtime_paths",
            "network", "persist_sessions", "retain_on_failure", "inherit_home",
        }
        assert "name" not in document["harness"]
        assert document["harness"]["impl"] == "first"

    def test_load_without_inherit_home_keeps_the_safe_default(self, tmp_path):
        config = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .harness(FirstHarness)
            .build()
        )
        document = config.toDocument()
        document["exec"].pop("inherit_home")
        loaded = AgentConfig.fromDocument(document, impl=FirstHarness)
        assert loaded.exec.mode == "host"
        assert loaded.exec.inherit_home is False

    def test_document_round_trip_includes_extended_harness_fields(
        self, tmp_path,
    ):
        executable = executablePath(tmp_path)
        builder = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "workspace")
            .paths.adapter(tmp_path / "adapter")
            .harness(FirstHarness)
            .harness.executable(str(executable))
            .harness.provider(ProviderConfig("https://example.com/v1", "REMOTE_KEY", provider="vendor"))
            .harness.config_file(str(tmp_path / "harness.json"))
            .harness.environment.set("HARNESS_KEY", "value")
        )
        builder.harness.options["allowedTools"] = ["run_command"]
        config = builder.build()

        document = config.toDocument()
        group = document["harness"]
        assert set(group) == {
            "impl", "executable", "provider", "config_file",
            "environment", "options",
        }
        assert "model" not in group
        assert group["impl"] == "first"
        assert group["executable"] == str(executable)
        assert group["provider"] == {
            "provider": "vendor",
            "base_url": "https://example.com/v1",
            "api_key_env": "REMOTE_KEY",
        }
        assert group["config_file"] == str(
            (tmp_path / "harness.json").resolve(),
        )
        assert group["environment"] == {"HARNESS_KEY": "value"}

        restored = AgentConfig.fromDocument(
            document, implementations={"first": FirstHarness},
        ).harness
        assert restored.impl is FirstHarness
        assert restored.executable == str(executable)
        assert not hasattr(restored, "model")
        assert restored.provider.base_url == "https://example.com/v1"
        assert restored.provider.api_key_env == "REMOTE_KEY"
        assert restored.config_file == (tmp_path / "harness.json").resolve()
        assert restored.environment == {"HARNESS_KEY": "value"}
        assert restored.options == {"allowedTools": ["run_command"]}

    def test_document_without_extended_harness_fields_uses_defaults(
        self, tmp_path,
    ):
        executable = executablePath(tmp_path)
        builder = (
            AgentConfigBuilder()
            .harness(FirstHarness)
            .harness.executable(str(executable))
            .harness.provider(
                ProviderConfig("https://example.com/v1", provider="vendor"),
            )
            .harness.config_file(str(tmp_path / "harness.json"))
            .harness.environment.set("KEY", "value")
        )
        builder.harness.options["allowedTools"] = ["run_command"]
        document = builder.build().toDocument()
        for key in ("executable", "provider", "config_file", "environment"):
            document["harness"].pop(key)

        loaded = AgentConfig.fromDocument(document, impl=FirstHarness)
        assert loaded.harness.executable is None
        assert loaded.harness.provider is None
        assert loaded.harness.config_file is None
        assert loaded.harness.environment == {}
        assert loaded.harness.impl is FirstHarness
        assert loaded.harness.options == {"allowedTools": ["run_command"]}

    def test_from_document_keeps_root_environment_separate_from_harness(
        self, tmp_path,
    ):
        builder = (
            AgentConfigBuilder()
            .environment.set("ROOT", "root")
            .harness(FirstHarness)
            .harness.environment.set("NATIVE", "native")
        )
        document = builder.build().toDocument()
        assert document["environment"] == {"ROOT": "root"}
        assert document["harness"]["environment"] == {"NATIVE": "native"}
        document["harness"]["environment"] = {"HARNESS": "harness"}

        loaded = AgentConfig.fromDocument(document, impl=FirstHarness)
        assert loaded.environment == {"ROOT": "root"}
        assert loaded.harness.environment == {"HARNESS": "harness"}

    def test_unbound_config_round_trips_without_an_impl(self, tmp_path):
        config = AgentConfig(PathConfig(tmp_path, tmp_path / "adapter"))

        assert config.harness is None
        document = config.toDocument()
        assert document["harness"] is None

        loaded = AgentConfig.fromDocument(document)
        assert loaded.harness is None

    def test_unbound_config_to_builder_cannot_build_a_harness(self, tmp_path):
        config = AgentConfig(PathConfig(tmp_path, tmp_path / "adapter"))
        builder = config.toBuilder()

        assert isinstance(builder, AgentConfigBuilder)
        assert builder.harness.impl() is None
        with pytest.raises(ValueError, match="before build"):
            builder.build()

    def test_save_uses_private_permissions_and_default_adapter(
        self, tmp_path, monkeypatch,
    ):
        monkeypatch.delenv(AgentConfig.ENVIRONMENT, raising=False)
        monkeypatch.setattr(
            AgentConfig, "DEFAULT_ADAPTER", tmp_path / "default-agent",
        )
        config = AgentConfigBuilder().harness(FirstHarness).build()
        assert config.paths.adapter == (tmp_path / "default-agent").resolve()
        assert config.paths.workspace == Path.cwd().resolve()
        assert config.exec == EnvironmentPolicy(mode="host", inherit_home=True)

        target = tmp_path / "secure" / "config.json"
        config.save(target)

        assert modeOf(target.parent) == 0o700
        assert modeOf(target) == 0o600

    def test_builder_default_adapter_delegates_to_the_agent_directory(
        self, tmp_path, monkeypatch,
    ):
        monkeypatch.setattr(
            AgentConfig, "DEFAULT_ADAPTER", tmp_path / "default-agent",
        )
        monkeypatch.delenv(AgentConfig.ENVIRONMENT, raising=False)
        assert AgentConfigBuilder().paths.adapter() == (
            tmp_path / "default-agent"
        ).resolve()

        monkeypatch.setenv(
            AgentConfig.ENVIRONMENT, str(tmp_path / "from-env"),
        )
        assert AgentConfigBuilder().paths.adapter() == (
            tmp_path / "from-env"
        ).resolve()

        explicit = AgentConfigBuilder().paths.adapter(
            tmp_path / "explicit",
        ).paths.adapter()
        assert explicit == (tmp_path / "explicit").resolve()

    def test_load_rejects_missing_files_bad_schemas_and_missing_keys(
        self, tmp_path,
    ):
        with pytest.raises(FileNotFoundError):
            AgentConfig.load(tmp_path / "missing.json")

        for schema in (0, 6, "3", "4", None):
            invalid = tmp_path / "invalid.json"
            invalid.write_text(
                json.dumps({"schemaVersion": schema}), encoding="utf-8",
            )
            with pytest.raises(ValueError, match="schemaVersion"):
                AgentConfig.load(invalid)

        for document in (
            {"schemaVersion": 5},
            {"schemaVersion": 4},
            {"schemaVersion": 3},
            {"schemaVersion": 2},
            {"schemaVersion": 1},
        ):
            incomplete = tmp_path / "incomplete.json"
            incomplete.write_text(json.dumps(document), encoding="utf-8")
            with pytest.raises(ValueError, match="Missing"):
                AgentConfig.load(incomplete)

        config = AgentConfigBuilder().harness(FirstHarness).build()
        document = config.toDocument()
        document["harness"].pop("options")
        with pytest.raises(ValueError, match="Missing"):
            AgentConfig.fromDocument(document, impl=FirstHarness)

        document = config.toDocument()
        document["harness"].pop("impl")
        with pytest.raises(ValueError, match="Missing"):
            AgentConfig.fromDocument(document, impl=FirstHarness)

    def test_save_rejects_a_stale_revision_and_advances_the_published_one(
        self, tmp_path,
    ):
        target = tmp_path / "adapter" / "config.json"
        first = (
            AgentConfigBuilder()
            .paths.workspace(tmp_path / "first")
            .paths.adapter(tmp_path / "adapter")
            .harness(FirstHarness)
            .build()
        )

        assert first.save(target, expectedRevision=None) == target
        loaded = AgentConfig.load(
            target, implementations={"first": FirstHarness},
        )
        assert loaded.revision == 1
        with pytest.raises(ValueError, match="changed since it was read"):
            first.save(target, expectedRevision=None)

        updated = (
            loaded.toBuilder().paths.workspace(tmp_path / "second").build()
        )
        updated.save(target, expectedRevision=loaded.revision)
        reloaded = AgentConfig.load(
            target, implementations={"first": FirstHarness},
        )
        assert reloaded.revision == 2
        assert reloaded.paths.workspace == (tmp_path / "second").resolve()

        with pytest.raises(ValueError, match="changed since it was read"):
            updated.save(target, expectedRevision=loaded.revision)
        assert AgentConfig.load(
            target, implementations={"first": FirstHarness},
        ).paths.workspace == (tmp_path / "second").resolve()

    def test_relative_config_file_is_anchored_to_the_agent_directory(
        self, tmp_path, monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        builder = (
            AgentConfigBuilder()
            .paths.adapter(tmp_path / "agent")
            .harness(FirstHarness)
            .harness.config_file("configs/opencode.json")
        )

        assert builder.harness.config_file() == (
            tmp_path / "agent" / "configs" / "opencode.json"
        ).resolve()

        document = builder.build().toDocument()
        document["harness"]["config_file"] = "configs/native.json"
        loaded = AgentConfig.fromDocument(
            document, implementations={"first": FirstHarness},
        )
        assert loaded.harness.config_file == (
            tmp_path / "agent" / "configs" / "native.json"
        ).resolve()

        with pytest.raises(ValueError, match="relative to the Agent directory"):
            HarnessConfig(FirstHarness, config_file="configs/relative.json")


class TestValueValidation:
    def test_path_binding_rejects_invalid_field_types(self, tmp_path):
        with pytest.raises(ValueError, match="source"):
            PathBinding(str(tmp_path))
        with pytest.raises(ValueError, match="target"):
            PathBinding(tmp_path, target=1)
        with pytest.raises(ValueError, match="writable"):
            PathBinding(tmp_path, writable="yes")

    def test_static_validation_rejects_bad_fields(self, tmp_path):
        paths = PathConfig(tmp_path, tmp_path / "adapter")
        with pytest.raises(ValueError, match="HarnessConfig"):
            AgentConfig(paths, harness=object())
        with pytest.raises(ValueError, match="Environment values"):
            AgentConfig(paths, environment={"KEY": 1})
        with pytest.raises(ValueError, match="revision"):
            AgentConfig(paths, revision=-1)
        with pytest.raises(ValueError, match="option names"):
            HarnessConfig(FirstHarness, options={1: "value"})
        with pytest.raises(TypeError):
            HarnessConfig(FirstHarness, model="provider/model")
        with pytest.raises(ValueError, match="options"):
            HarnessConfig(FirstHarness, "provider/model")

    def test_harness_config_value_accepts_an_unbound_impl(self):
        group = HarnessConfig()

        assert group.impl is None
        assert group.options == {}
        with pytest.raises(ValueError, match="type"):
            HarnessConfig("native")
