"""Explicit registry binding proves one fresh Runtime callable per construction."""

from pathlib import Path

import pytest

from openlibr.agent.bootstrap import bindRuntime
from openlibr.agent.exec import EnvironmentPolicy, ExecutionEnvironment
from openlibr.agent.harness import HarnessRuntime
from openlibr.agent.harness.registry import HarnessDescriptor, HarnessOption, HarnessRegistry


pytestmark = pytest.mark.unit


class EchoRuntime(HarnessRuntime):
    def __init__(self, environment, prefix=""):
        super().__init__(environment, features={"alwaysOn"})
        self.prefix = prefix

    def _executeNative(self):
        self._text = self.prefix + self._message


def hostEnvironment(tmp_path):
    return ExecutionEnvironment(
        EnvironmentPolicy(
            mode="host",
            tempRoot=tmp_path / "runtime-tmp",
            artifactDirectory=tmp_path / "runtime-artifacts",
        ),
    )


def descriptor(buildCalls, environment):
    def build(settings, projectDirectory, overrides, environmentPolicy):
        buildCalls.append((settings, projectDirectory, overrides, environmentPolicy))
        return EchoRuntime(environment, prefix=overrides.get("prefix", ""))

    return HarnessDescriptor(
        "echo", build,
        options=(
            HarnessOption("model", "Model override", "string", nullable=True),
            HarnessOption("workDirectory", "Workspace", "path", nullable=True),
            HarnessOption("prefix", "Answer prefix", "string"),
        ),
    )


def registry(buildCalls, environment=None):
    value = HarnessRegistry()
    value.register(descriptor(buildCalls, environment))
    return value


def test_bind_runtime_freezes_settings_and_returns_new_runtimes(tmp_path):
    calls = []
    registryInstance = registry(calls, hostEnvironment(tmp_path))
    options = {"prefix": "frozen:"}
    policy = EnvironmentPolicy(
        mode="host", tempRoot=tmp_path / "tmp", artifactDirectory=tmp_path / "artifacts",
    )
    build = bindRuntime(
        harness="echo", workspace=tmp_path / "work", model="provider/model",
        harnessOptions=options, environmentPolicy=policy, registry=registryInstance,
    )
    options["prefix"] = "changed:"
    first = build()
    second = build()
    assert first is not second and isinstance(first, EchoRuntime)
    assert len(calls) == 2
    for settings, projectDirectory, overrides, capturedPolicy in calls:
        assert settings == {}
        assert projectDirectory == (tmp_path / "work").resolve()
        assert overrides == {"prefix": "frozen:", "model": "provider/model"}
        assert capturedPolicy == policy and capturedPolicy is not policy


def test_workspace_defaults_to_construction_cwd_and_is_frozen(tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    calls = []
    monkeypatch.chdir(first)
    build = bindRuntime(harness="echo", registry=registry(calls, hostEnvironment(tmp_path)))
    monkeypatch.chdir(second)
    build()
    assert calls[0][1] == first.resolve()
    assert calls[0][1] != Path.cwd()


def test_explicit_workdirectory_is_respected_and_frozen_without_workspace(tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    calls = []
    monkeypatch.chdir(first)
    build = bindRuntime(
        harness="echo", harnessOptions={"workDirectory": "work", "prefix": "option:"},
        registry=registry(calls, hostEnvironment(tmp_path)),
    )
    monkeypatch.chdir(second)
    build()
    expected = (first / "work").resolve()
    assert calls[0][1] == expected
    assert calls[0][2]["workDirectory"] == expected


def test_relative_and_absolute_workspace_shortcuts_compare_equivalently(tmp_path, monkeypatch):
    calls = []
    monkeypatch.chdir(tmp_path)
    environment = hostEnvironment(tmp_path)
    registryInstance = registry(calls, environment)
    build = bindRuntime(
        harness="echo", workspace="./work",
        harnessOptions={"workDirectory": str((tmp_path / "work").resolve())},
        registry=registryInstance,
    )
    build()
    build = bindRuntime(
        harness="echo", workspace=str((tmp_path / "work").resolve()),
        harnessOptions={"workDirectory": "./work"}, registry=registryInstance,
    )
    build()
    expected = (tmp_path / "work").resolve()
    assert [call[1] for call in calls] == [expected, expected]


def test_bind_runtime_rejects_conflicting_shortcuts_before_building(tmp_path):
    calls = []
    registryInstance = registry(calls, hostEnvironment(tmp_path))
    with pytest.raises(ValueError, match="workspace conflicts"):
        bindRuntime(
            harness="echo", workspace=tmp_path / "one",
            harnessOptions={"workDirectory": tmp_path / "two"}, registry=registryInstance,
        )
    with pytest.raises(ValueError, match="model conflicts"):
        bindRuntime(
            harness="echo", model="provider/one",
            harnessOptions={"model": "provider/two"}, registry=registryInstance,
        )
    assert calls == []


def test_policy_mutable_inputs_are_snapshotted(tmp_path):
    readOnly = [tmp_path]
    policy = EnvironmentPolicy(
        mode="host", tempRoot=tmp_path / "tmp", artifactDirectory=tmp_path / "artifacts",
        inheritEnvironment=["PATH"], readOnlyPaths=readOnly,
    )
    assert isinstance(policy.readOnlyPaths, tuple)
    assert isinstance(policy.inheritEnvironment, tuple)
    calls = []
    build = bindRuntime(
        harness="echo", environmentPolicy=policy,
        registry=registry(calls, hostEnvironment(tmp_path)),
    )
    readOnly.append(tmp_path / "later")
    build()
    captured = calls[0][3]
    assert captured is not policy
    assert captured.readOnlyPaths == (tmp_path,)
    assert captured.inheritEnvironment == ("PATH",)


def test_default_policy_is_snapshotted_at_bind_time(tmp_path):
    calls = []
    build = bindRuntime(harness="echo", registry=registry(calls, hostEnvironment(tmp_path)))
    build()
    build()
    first, second = calls[0][3], calls[1][3]
    assert first is second
    assert first.mode == "sandbox"
    assert first.tempRoot == Path.home() / ".cache" / "agent" / "tmp"
    assert first.artifactDirectory == Path.home() / ".cache" / "agent" / "artifacts"


def test_descriptor_validates_options_before_building_a_runtime(tmp_path):
    calls = []
    registryInstance = registry(calls, hostEnvironment(tmp_path))
    with pytest.raises(ValueError, match="Unknown echo option"):
        bindRuntime(
            harness="echo", harnessOptions={"promptMode": "replace"},
            registry=registryInstance,
        )
    with pytest.raises(KeyError, match="not registered"):
        bindRuntime(harness="missing", registry=registryInstance)
    assert calls == []


def test_numeric_product_option_requires_a_finite_value():
    option = HarnessOption("amount", "Amount", "number")
    option.validate(1)
    option.validate(1.5)
    for value in (float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="amount must be number"):
            option.validate(value)


def test_bind_runtime_lazily_uses_the_product_entry_registry():
    build = bindRuntime(harness="opencode", model="provider/model")
    assert callable(build)
    assert "openlibr.agent.harness.entry" in __import__("sys").modules
