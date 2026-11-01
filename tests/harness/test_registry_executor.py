"""A second runtime proves that Agent uses just one harness type."""

import json

import pytest
import yaml

from openlibr import Config
from openlibr.agent.context import (
    AlwaysOnContext,
    ContextAssembler,
    ContextManifest,
    ContextPlan,
    ContextProfile,
    ContextSource,
    StartupMessage,
)
from openlibr.agent.executor import AgentExecutor, AgentInvocation
from openlibr.agent.submission import submit
from openlibr.bootstrap import createExecutor, createWorkflowExecutor
from openlibr.harness import HarnessRuntime
from openlibr.harness.registry import HarnessDescriptor, HarnessOption, HarnessRegistry
from openlibr.harness.exec.environment import EnvironmentPolicy, ExecutionEnvironment


pytestmark = pytest.mark.integration


def host(tmp_path):
    return ExecutionEnvironment(EnvironmentPolicy(mode="host", tempRoot=tmp_path / "tmp", artifactDirectory=tmp_path / "artifacts"))


class EchoRuntime(HarnessRuntime):
    def __init__(self, environment, action=None, features=None, prefix=""):
        super().__init__(environment, features=features if features is not None else {"alwaysOn", "sessionResume", "streaming"})
        self.action, self.prefix, self.calls = action, prefix, 0

    def _executeNative(self):
        self.calls += 1
        if self.action:
            self.action(self)
        self._text = self.prefix + self._message
        self._emit("text", self._text)


def context(invocationId="current"):
    return ContextPlan(invocationId, "ready", AlwaysOnContext(()), StartupMessage("hello"), ContextManifest((), (), ()))


def registry_for_echo(tmp_path, instances):
    def build(config, project, options, policy):
        instance = EchoRuntime(host(tmp_path), prefix=options.get("answer", "") + ":" if options.get("answer") else "")
        instances.append(instance)
        return instance
    registry = HarnessRegistry()
    registry.register(HarnessDescriptor("echo", build, options=(HarnessOption("answer", "Example option", "string"),)))
    return registry


@pytest.mark.unit
def test_invocation_no_longer_accepts_timeout():
    with pytest.raises(TypeError):
        AgentInvocation("current", context(), timeout=5)


def test_registry_assembles_one_new_runtime_per_call_without_native_branch(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"defaultHarness": "echo", "harnesses": {"echo": {}}})
    instances = []
    registry = registry_for_echo(tmp_path, instances)
    with pytest.raises(ValueError, match="registered"):
        registry.register(registry.get("echo"))
    executor = createExecutor(config, registry=registry, overrides={"answer": "value"})
    events = []
    result = executor.run(AgentInvocation("current", context(), requireSubmission=False), onEvent=lambda *event: events.append(event))
    assert result.complete and not result.submitted and result.text == "value:hello"
    assert events == [("text", "value:hello")]
    executor.run(AgentInvocation("current", context(), requireSubmission=False))
    assert len(instances) == 2 and instances[0] is not instances[1]
    assert not hasattr(result, "execution")
    with pytest.raises(ValueError, match="Unknown echo option"):
        createExecutor(config, registry=registry, overrides={"promptMode": "replace"})


def test_generic_cli_runs_registered_product(tmp_path, monkeypatch, capsys):
    from openlibr.harness import entry
    from openlibr.cli.main import main
    monkeypatch.setattr(entry, "registry", registry_for_echo(tmp_path, []))
    config = Config.load(tmp_path / "config.json")
    config.update({"defaultHarness": "echo", "harnesses": {"echo": {}}})
    config.save()
    assert main(["--config", str(config.configFile), "chat", "--harness-option", "answer=custom", "--message", "hello"]) == 0
    result = yaml.safe_load(capsys.readouterr().out)
    assert result["text"] == "custom:hello" and result["complete"] and not result["submitted"]


def test_missing_feature_stops_before_native_execution(tmp_path):
    instance = EchoRuntime(host(tmp_path), features=set())
    executor = AgentExecutor(ContextAssembler(), lambda: instance)
    result = executor.run(AgentInvocation("current", context(), sessionID="session"))
    assert result.status == "unsupported" and not result.complete and instance.calls == 0


def test_no_submission_is_incomplete_and_live_retry_completes(tmp_path):
    executor = AgentExecutor(ContextAssembler(), lambda: EchoRuntime(host(tmp_path)))
    assert not executor.run(AgentInvocation("current", context())).complete

    def validate(payload):
        if not isinstance(payload, dict) or set(payload) != {"result"}:
            raise ValueError("Expected result")

    def accepted(instance):
        with pytest.raises(ValueError, match="Expected result"):
            submit(instance._variables, {"wrong": True})
        submit(instance._variables, {"result": "accepted"})

    executor = AgentExecutor(ContextAssembler(), lambda: EchoRuntime(host(tmp_path), accepted))
    result = executor.run(AgentInvocation("current", context(), validateSubmission=validate))
    assert result.complete and result.submitted and result.submission.payload == {"result": "accepted"}


def test_execution_id_mismatch_is_not_consumed(tmp_path):
    def change_id(instance):
        instance._invocationId = "other"
    executor = AgentExecutor(ContextAssembler(), lambda: EchoRuntime(host(tmp_path), change_id))
    with pytest.raises(ValueError, match="different invocation"):
        executor.run(AgentInvocation("current", context(), requireSubmission=False))


def test_native_failure_preserves_accepted_receipt_and_closes_both_resources(tmp_path):
    roots, variables = [], {}

    def accepted_then_crashed(instance):
        roots.append(instance._runEnvironment.root)
        variables.update(instance._variables)
        submit(variables, {"result": 1})
        raise OSError("native failure")

    executor = AgentExecutor(ContextAssembler(), lambda: EchoRuntime(host(tmp_path), accepted_then_crashed))
    result = executor.run(AgentInvocation("current", context()))
    assert result.status == "failed" and result.submitted and not result.complete
    assert result.error == "OSError: native failure" and not roots[0].exists()
    with pytest.raises(OSError):
        submit(variables, {"result": "too late"})


def test_non_ready_context_does_not_construct_or_run_native_product(tmp_path):
    calls = []
    plan = ContextPlan(
        "current", "failed", AlwaysOnContext(()), StartupMessage("hello"),
        ContextManifest((), (), ()),
    )
    executor = AgentExecutor(ContextAssembler(), lambda: calls.append(True))
    with pytest.raises(ValueError, match="executable"):
        executor.run(AgentInvocation("current", plan))
    assert calls == []


def test_executor_freezes_construction_settings_and_override_values(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"defaultHarness": "echo", "harnesses": {"echo": {}}, "environment": {"common": {"PREFIX": "original"}}})
    def build(settings, project, options, policy):
        return EchoRuntime(host(tmp_path), prefix=settings.getEnvironment()["PREFIX"] + options["answer"])
    registry = HarnessRegistry()
    registry.register(HarnessDescriptor("echo", build, options=(HarnessOption("answer", "answer", "string"),)))
    options = {"answer": ":"}
    executor = createExecutor(config, registry=registry, overrides=options)
    config.update({"environment": {"common": {"PREFIX": "changed"}}})
    options["answer"] = "changed"
    result = executor.run(AgentInvocation("current", context(), requireSubmission=False))
    assert result.text == "original:hello"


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
    result = executor.run(AgentInvocation("development", context("development"), requireSubmission=False))

    assert result.complete and result.status == "succeeded"
    assert policies == [None]
    assert config.getPath("library") is None
    assert not config.getPath("state").exists()
    assert not config.getPath("logs").exists()


def test_generic_executor_accepts_profile_without_creating_library(tmp_path):
    system = tmp_path / "system.md"
    system.write_text("development guidance", encoding="utf-8")
    startup = tmp_path / "startup.md"
    startup.write_text("task={{activity}}", encoding="utf-8")
    profile = ContextProfile(
        "developer",
        ContextSource(str(system), "system", "full"),
        (),
        (ContextSource(str(startup), "startup", "full"),),
    )
    config = Config.load(tmp_path / "config.json")
    missingLibrary = tmp_path / "missing-library"
    config.update({
        "defaultHarness": "echo", "harnesses": {"echo": {}},
        "paths": {"library": str(missingLibrary)},
    })
    registry = HarnessRegistry()

    def build(settings, project, options, policy):
        return EchoRuntime(host(tmp_path))

    registry.register(HarnessDescriptor("echo", build))
    executor = createExecutor(config, registry=registry)
    result = executor.run(AgentInvocation(
        "development", profile=profile,
        startupData={"activity": "build"}, requireSubmission=False,
    ))

    assert result.complete and result.text == "task=build"
    assert not missingLibrary.exists()


def test_workflow_executor_injects_knowledge_and_sandbox_protection(tmp_path, monkeypatch):
    from openlibr.harness import entry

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
    result = executor.run(AgentInvocation("workflow", context("workflow"), requireSubmission=False))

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
