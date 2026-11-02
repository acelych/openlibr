"""Downstream Config conversion, resource freezing and workflow assembly."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from openlibr.agent import (
    Agent, AgentInvocation, AlwaysOnContext, ContextAssembler, ContextManifest,
    ContextPlan, EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
    ExecutionEnvironment, HarnessDescriptor, HarnessOption, HarnessRegistry,
    HarnessRuntime, ProcessRunner, StartupMessage, SubmissionChannel,
)
from openlibr import Config
from openlibr.pipeline import (
    _openCodeSettings, _protectedResources, clientPythonPath, clientReadOnlyPaths,
    createExecutor, createWorkflowExecutor,
)


ROOT = Path(__file__).resolve().parents[1]


pytestmark = pytest.mark.integration


def host(tmp_path):
    return ExecutionEnvironment(EnvironmentPolicy(
        mode="host", tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
    ))


class EchoRuntime(HarnessRuntime):
    def __init__(self, environment, prefix=""):
        super().__init__(environment, features={"alwaysOn", "sessionResume", "streaming"})
        self.prefix = prefix
        self.calls = 0

    def _executeNative(self):
        self.calls += 1
        self._text = self.prefix + self._message
        self._emit("text", self._text)


def context(invocationId="current"):
    return ContextPlan(
        invocationId, "ready", AlwaysOnContext(()), StartupMessage("hello"),
        ContextManifest((), (), ()),
    )


def registryFor(tmp_path, instances, builds=None):
    def build(settings, project, options, policy):
        if builds is not None:
            builds.append((settings, project, options, policy))
        environment = settings.get("environment") or {}
        prefix = environment.get("PREFIX", "") + options.get("answer", "")
        instance = EchoRuntime(host(tmp_path), prefix=prefix)
        instances.append(instance)
        return instance

    registry = HarnessRegistry()
    registry.register(HarnessDescriptor(
        "echo", build,
        options=(
            HarnessOption("answer", "Example option", "string"),
            HarnessOption("workDirectory", "Workspace", "path", nullable=True),
            HarnessOption("environment", "Environment overrides", "json", nullable=True),
        ),
    ))
    return registry


def test_registry_assembles_one_new_runtime_per_call_without_native_branch(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"defaultHarness": "echo", "harnesses": {"echo": {}}})
    instances = []
    registry = registryFor(tmp_path, instances)
    with pytest.raises(ValueError, match="registered"):
        registry.register(registry.get("echo"))
    executor = createExecutor(config, registry=registry, overrides={"answer": "value:"})
    events = []
    result = executor.run(
        AgentInvocation("current", contextPlan=context(), requireSubmission=False),
        onEvent=lambda *event: events.append(event),
    )
    assert result.complete and not result.submitted and result.text == "value:hello"
    assert events == [("text", "value:hello")]
    executor.run(AgentInvocation("current", contextPlan=context(), requireSubmission=False))
    assert len(instances) == 2 and instances[0] is not instances[1]
    assert not hasattr(result, "execution")
    with pytest.raises(ValueError, match="Unknown echo option"):
        createExecutor(config, registry=registry, overrides={"promptMode": "replace"})


def test_executor_freezes_settings_environment_and_override_values(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "defaultHarness": "echo", "harnesses": {"echo": {}},
        "environment": {"common": {"PREFIX": "original"}},
    })
    builds = []
    registry = registryFor(tmp_path, [], builds)
    options = {"answer": ":"}
    executor = createExecutor(config, registry=registry, overrides=options)
    config.update({"environment": {"common": {"PREFIX": "changed"}}})
    options["answer"] = "changed"
    result = executor.run(AgentInvocation("current", contextPlan=context(), requireSubmission=False))
    assert result.text == "original:hello"
    settings, _project, overrides, policy = builds[0]
    assert settings["environment"]["PREFIX"] == "original"
    assert overrides["answer"] == ":"
    assert isinstance(policy, EnvironmentPolicy) and policy.mode == "sandbox"


def test_override_work_directory_is_the_final_directory_passed_to_descriptor(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"defaultHarness": "echo", "harnesses": {"echo": {}}})
    project = tmp_path / "project"
    override = tmp_path / "override-work"
    builds = []
    registry = registryFor(tmp_path, [], builds)
    executor = createExecutor(
        config, registry=registry, projectDirectory=project,
        overrides={"workDirectory": str(override)},
    )
    executor.run(AgentInvocation("current", contextPlan=context(), requireSubmission=False))
    _settings, projectDirectory, _overrides, _policy = builds[0]
    assert projectDirectory == override.resolve()


def test_generic_environment_layers_harness_then_scope_then_overrides(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "defaultHarness": "echo",
        "harnesses": {"echo": {"environment": {
            "BASE": "harness", "COMMON": "harness",
        }}},
        "environment": {
            "common": {"HARNESS": "common", "COMMON": "common"},
            "echo": {"COMMON": "named"},
        },
    })
    builds = []
    registry = registryFor(tmp_path, [], builds)
    executor = createExecutor(
        config, registry=registry,
        overrides={"environment": {"COMMON": "run", "RUN": "run"}},
    )
    executor.run(AgentInvocation(
        "current", contextPlan=context(), requireSubmission=False,
    ))
    settings, _project, overrides, _policy = builds[0]
    assert settings["environment"] == {
        "BASE": "harness", "COMMON": "named", "HARNESS": "common",
    }
    merged = {**settings["environment"], **overrides["environment"]}
    assert merged["COMMON"] == "run" and merged["RUN"] == "run"


def test_generic_work_directory_priority_and_normalization(tmp_path, monkeypatch):
    config = Config.load(tmp_path / "config.json")
    configured = tmp_path / "configured"
    configured.mkdir()
    config.update({
        "defaultHarness": "echo",
        "harnesses": {"echo": {"workDirectory": str(configured)}},
    })
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    builds = []
    executor = createExecutor(config, registry=registryFor(tmp_path, [], builds))
    executor.run(AgentInvocation("current", contextPlan=context(), requireSubmission=False))
    settings, project, _overrides, _policy = builds[0]
    assert project == configured.resolve()
    assert settings["workDirectory"] == configured.resolve()

    builds = []
    explicit = tmp_path / "explicit"
    explicit.mkdir()
    executor = createExecutor(
        config, projectDirectory=explicit, registry=registryFor(tmp_path, [], builds),
    )
    executor.run(AgentInvocation("current", contextPlan=context(), requireSubmission=False))
    settings, project, _overrides, _policy = builds[0]
    assert project == explicit.resolve()
    assert settings["workDirectory"] == explicit.resolve()

    builds = []
    override = tmp_path / "override"
    override.mkdir()
    executor = createExecutor(
        config, projectDirectory=explicit, registry=registryFor(tmp_path, [], builds),
        overrides={"workDirectory": override},
    )
    executor.run(AgentInvocation("current", contextPlan=context(), requireSubmission=False))
    settings, project, overrides, _policy = builds[0]
    assert project == override.resolve()
    assert settings["workDirectory"] == override.resolve()
    assert overrides["workDirectory"] == override.resolve()


def test_native_explicit_project_directory_overrides_settings_without_conflict(tmp_path):
    configured = tmp_path / "configured"
    configured.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    config = Config.load(tmp_path / "config.json")
    config.update({
        "harnesses": {"native": {
            "model": "stub/model",
            "baseUrl": "http://127.0.0.1:9",
            "workDirectory": str(configured),
        }},
        "executionEnvironment": {"mode": "host"},
    })
    agent = createExecutor(config, "native", projectDirectory=project)
    runtime = agent._buildRuntime()
    assert runtime._config.workDirectory == project.resolve()


def test_generic_executor_runs_development_task_without_library(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "defaultHarness": "echo", "harnesses": {"echo": {}},
        "paths": {"library": None},
    })
    policies = []
    registry = HarnessRegistry()

    def build(settings, project, options, policy):
        policies.append(policy)
        return EchoRuntime(host(tmp_path))

    registry.register(HarnessDescriptor("echo", build))
    executor = createExecutor(config, registry=registry)
    result = executor.run(
        AgentInvocation(
            "development", message="hello", requireSubmission=False,
        ),
    )

    assert result.complete and result.status == "succeeded"
    assert len(policies) == 1 and policies[0].mode == "sandbox"
    assert config.getPath("library") is None
    assert not config.getPath("state").exists()
    assert not config.getPath("logs").exists()


def test_workflow_executor_injects_knowledge_and_sandbox_protection(tmp_path, monkeypatch):
    from openlibr.agent.harness import entry

    config = Config.load(tmp_path / "config.json")
    config.update({"defaultHarness": "echo", "harnesses": {"echo": {}}})
    work = tmp_path / "work"
    work.mkdir()
    captured = []
    registry = HarnessRegistry()

    def build(settings, project, options, policy):
        captured.append((project, policy))
        return EchoRuntime(host(tmp_path))

    registry.register(HarnessDescriptor("echo", build))
    monkeypatch.setattr(entry, "registry", registry)
    executor = createWorkflowExecutor(config, work)
    result = executor.run(
        AgentInvocation("workflow", contextPlan=context("workflow"), requireSubmission=False),
    )

    assert result.complete
    project, policy = captured[0]
    assert project == work
    assert policy.mode == "sandbox" and policy.workspaceAccess == "read-only"
    for protected in (
        config.getPath("library"), config.configFile,
        config.getPath("state"), config.getPath("logs"),
        config.getPath("opencodeDatabase"),
    ):
        assert protected in policy.protectedRoots


def test_workflow_executor_requires_library_and_sandbox(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "defaultHarness": "echo", "harnesses": {"echo": {}},
        "paths": {"library": None},
    })
    with pytest.raises(ValueError, match="knowledge library"):
        createWorkflowExecutor(config, tmp_path / "work")

    config.update({
        "paths": {"library": "library"},
        "executionEnvironment": {"mode": "host"},
    })
    with pytest.raises(ValueError, match="sandbox"):
        createWorkflowExecutor(config, tmp_path / "work")


def test_opencode_config_resources_environment_and_settings_reach_factory(tmp_path):
    native_file = tmp_path / "native.jsonc"
    native_file.write_text("{}")
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {
            "opencodeConfig": "native.jsonc",
            "workDirectory": "work",
            "opencodeDatabase": "state/native.db",
        },
        "environment": {"opencode": {"OPENCODE_DISABLE_PROJECT_CONFIG": "true"}},
        "harnesses": {"opencode": {"executable": "my-opencode"}},
    })
    native = _openCodeSettings(
        config, "opencode", config.getHarnessSettings("opencode"), None, {},
    )
    assert native["configFile"] == native_file
    assert native["database"] == tmp_path / "state" / "native.db"
    assert native["workDirectory"] == tmp_path / "work"
    assert native["executable"] == "my-opencode"
    assert "timeout" not in native
    assert native["promptMode"] == "append"
    assert native["alwaysOnFile"] is None
    assert native["environment"]["OPENCODE_DISABLE_PROJECT_CONFIG"] == "true"
    assert not native["workDirectory"].exists()
    assert not native["database"].parent.exists()


def test_opencode_prompt_mode_and_agents_file_are_configurable(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"opencodeAlwaysOn": "context/custom-AGENTS.md"},
        "harnesses": {"opencode": {"promptMode": "replace"}},
    })
    native = _openCodeSettings(
        config, "opencode", config.getHarnessSettings("opencode"), None, {},
    )
    assert native["promptMode"] == "replace"
    assert native["alwaysOnFile"] == tmp_path / "context" / "custom-AGENTS.md"
    append = _openCodeSettings(
        config, "opencode", config.getHarnessSettings("opencode"), None,
        {"promptMode": "append"},
    )
    assert append["promptMode"] == "append"
    assert append["alwaysOnFile"] == native["alwaysOnFile"]


def test_opencode_explicit_native_environment_paths_override_named_defaults(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "environment": {
            "common": {"OPENCODE_DB": "shared.db"},
            "opencode": {"OPENCODE_DB": "specific.db", "PWD": "configured-work"},
        },
    })
    native = _openCodeSettings(
        config, "opencode", config.getHarnessSettings("opencode"), None, {},
    )
    assert native["database"] == tmp_path / "specific.db"
    assert native["workDirectory"] == tmp_path / "configured-work"
    memory = _openCodeSettings(
        Config(tmp_path / "memory.json", {"environment": {"opencode": {"OPENCODE_DB": ":memory:"}}}),
        "opencode", {}, None, {},
    )
    assert memory["database"] is None
    assert memory["environment"]["OPENCODE_DB"] == ":memory:"


def test_opencode_call_overrides_do_not_change_persistent_configuration(tmp_path):
    config = Config.load(tmp_path / "config.json")
    native = _openCodeSettings(
        config, "opencode", config.getHarnessSettings("opencode"),
        tmp_path / "project", {"model": "override/model"},
    )
    assert native["model"] == "override/model"
    assert native["workDirectory"] == tmp_path / "project"
    assert config.getHarnessSettings()["model"] is None


def test_opencode_override_work_directory_keeps_old_configure_priority(tmp_path):
    config = Config.load(tmp_path / "config.json")
    project = tmp_path / "project"
    override = tmp_path / "override-work"
    native = _openCodeSettings(
        config, "opencode", config.getHarnessSettings("opencode"), project,
        {"workDirectory": str(override)},
    )
    assert native["workDirectory"] == override


def test_invalid_opencode_prompt_mode_is_rejected(tmp_path):
    from openlibr.agent.harness.entry.opencode import buildRuntime

    config = Config.load(tmp_path / "config.json")
    config.update({"harnesses": {"opencode": {"promptMode": "invalid"}}})
    settings = _openCodeSettings(
        config, "opencode", config.getHarnessSettings("opencode"), None, {},
    )
    policy = EnvironmentPolicy(
        mode="host", tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
    )
    with pytest.raises(ValueError, match="promptMode"):
        buildRuntime(settings, None, {}, policy)


@pytest.mark.parametrize("settings", [{"unexpected": 1}])
def test_invalid_opencode_settings_are_not_silently_ignored(tmp_path, settings):
    config = Config.load(tmp_path / "config.json")
    with pytest.raises(ValueError, match="opencode"):
        config.update({"harnesses": {"opencode": settings}})
        _openCodeSettings(
            config, "opencode", config.getHarnessSettings("opencode"), None, {},
        )


def test_opencode_agent_null_append_is_valid_and_replace_defers_to_product(tmp_path):
    config = Config.load(tmp_path / "config.json")
    settings = _openCodeSettings(
        config, "opencode", {**config.getHarnessSettings("opencode"), "agent": None},
        None, {},
    )
    assert settings["agent"] is None


def test_opencode_replace_with_null_agent_is_rejected_by_product(tmp_path):
    from openlibr.agent.harness.entry.opencode import buildRuntime

    config = Config.load(tmp_path / "config.json")
    settings = _openCodeSettings(
        config, "opencode",
        {**config.getHarnessSettings("opencode"), "agent": None, "promptMode": "replace"},
        None, {},
    )
    policy = EnvironmentPolicy(
        mode="host", tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
    )
    with pytest.raises(ValueError, match="replace"):
        buildRuntime(settings, None, {}, policy)


def test_opencode_harness_environment_must_use_named_scope(tmp_path):
    config = Config.load(tmp_path / "config.json")
    with pytest.raises(ValueError, match="environment.opencode"):
        config.update({
            "harnesses": {"opencode": {"environment": {"PREFIX": "value"}}},
        })
        _openCodeSettings(
            config, "opencode", config.getHarnessSettings("opencode"), None, {},
        )


def test_protected_resources_follow_effective_native_environment_paths(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {
            "library": "library",
            "opencodeConfig": "default.jsonc",
            "opencodeDatabase": "default.db",
        },
        "environment": {"opencode": {
            "OPENCODE_CONFIG": "native/effective.jsonc",
            "OPENCODE_DB": "native/effective.db",
        }},
    })
    roots = _protectedResources(config, config.getPath("library"))
    assert config.resolvePath("native/effective.jsonc") in roots
    assert config.resolvePath("native/effective.db") in roots
    assert config.resolvePath("default.jsonc") not in roots
    assert config.resolvePath("default.db") not in roots
    memory = Config.load(tmp_path / "memory.json")
    memory.update({
        "environment": {"opencode": {"OPENCODE_DB": ":memory:"}},
        "paths": {"library": "library"},
    })
    assert memory.getPath("opencodeDatabase") not in _protectedResources(
        memory, memory.getPath("library"),
    )


def test_workflow_materials_cannot_overlap_the_artifact_directory(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"library": "library"},
        "executionEnvironment": {"mode": "sandbox"},
    })
    with pytest.raises(ValueError, match="overlap"):
        createWorkflowExecutor(
            config, tmp_path / "work", materialDirectories=(tmp_path,),
        )


def test_generic_product_directory_is_frozen_at_construction(tmp_path, monkeypatch):
    config = Config.load(tmp_path / "config.json")
    config.update({"defaultHarness": "echo", "harnesses": {"echo": {}}})
    builds = []
    registry = registryFor(tmp_path, [], builds)
    expected = Path.cwd().resolve()
    executor = createExecutor(config, registry=registry)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    executor.run(AgentInvocation("current", contextPlan=context(), requireSubmission=False))
    _settings, projectDirectory, _overrides, _policy = builds[0]
    assert projectDirectory == expected


@pytest.mark.parametrize("legacy", [False, True])
def test_submit_cli_rejects_invalid_payload_then_accepts_valid(tmp_path, legacy):
    def validate(value):
        if value != {"result": 4}:
            raise ValueError("Expected result=4")

    with SubmissionChannel("current", validate) as channel:
        environment = {**os.environ}
        channelEnvironment = channel.environment()
        if legacy:
            for key in channelEnvironment:
                environment.pop(key, None)
            environment.update({
                key.replace("AGENT_", "OPENLIBR_"): value
                for key, value in channelEnvironment.items()
            })
        else:
            environment.update(channelEnvironment)

        wrong = subprocess.run(
            [
                sys.executable, "-m", "openlibr", "submit", "--json",
                '{"wrong": 1}',
            ],
            cwd=ROOT, env=environment, capture_output=True, text=True, timeout=20,
        )
        assert wrong.returncode == 1, (wrong.stdout, wrong.stderr)
        assert channel.receipt is None

        good = subprocess.run(
            [
                sys.executable, "-m", "openlibr", "submit", "--json",
                '{"result": 4}',
            ],
            cwd=ROOT, env=environment, capture_output=True, text=True, timeout=20,
        )
        assert good.returncode == 0, (good.stdout, good.stderr)
        assert channel.receipt is not None
        assert channel.receipt.payload == {"result": 4}


def test_real_sandbox_submission_uses_declared_client_resources(tmp_path):
    try:
        manager = ExecutionEnvironment(
            EnvironmentPolicy(
                mode="sandbox", tempRoot=tmp_path / "tmp",
                artifactDirectory=tmp_path / "artifacts",
                readOnlyPaths=clientReadOnlyPaths(),
            ),
            EnvironmentRequirements(executable=sys.executable),
        )
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))

    class ActionRuntime(HarnessRuntime):
        def __init__(self):
            super().__init__(
                manager,
                features={"alwaysOn", "scopedEnvironment", "streaming"},
            )

        def _executeNative(self):
            scope = self._runEnvironment
            process = ProcessRunner().run(
                [sys.executable, "-u", "-c", self._message],
                cwd=scope.workDirectory,
                environment=scope.environment(self._variables),
                input=self._alwaysOnText,
                cancellation=self._cancelled,
                onLine=lambda line: self._emit("text", line.rstrip("\n")),
                runEnvironment=scope,
            )
            self._text = process.stdout.strip()
            self._stderr = process.stderr
            self._returncode = process.returncode
            self._error = process.error
            self._status = (
                "succeeded" if process.returncode == 0 else "failed"
            ) if process.status == "exited" else process.status

    code = """import subprocess, sys
wrong = subprocess.run(
    [sys.executable, "-m", "openlibr", "submit", "--json", '{"wrong":1}'],
    capture_output=True, text=True,
)
assert wrong.returncode == 1, wrong.stderr
good = subprocess.run(
    [sys.executable, "-m", "openlibr", "submit", "--json", '{"result":4}'],
    capture_output=True, text=True,
)
assert good.returncode == 0, good.stderr
print("4")
"""
    plan = ContextPlan(
        "sandbox", "ready", AlwaysOnContext(()), StartupMessage(code),
        ContextManifest((), (), ()),
    )

    def validate(value):
        if value != {"result": 4}:
            raise ValueError("Expected result=4")

    agent = Agent(
        assembler=ContextAssembler(),
        buildRuntime=lambda: ActionRuntime(),
    )
    result = agent.run(AgentInvocation(
        "sandbox", contextPlan=plan, requireSubmission=True,
        validateSubmission=validate,
        environment={"PYTHONPATH": clientPythonPath()},
    ))
    assert result.status == "succeeded", (result.error, result.stderr)
    assert result.text == "4"
    assert result.complete and result.submission.payload == {"result": 4}
