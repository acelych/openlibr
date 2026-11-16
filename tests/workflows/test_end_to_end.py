"""End-to-end workflow through main, loopback CLI, controller and storage."""

from dataclasses import replace
from pathlib import Path
import json
import os
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from openlibr import Config
from openlibr.agent import (
    AgentConfig, AgentConfigBuilder, AgentContext, AgentResult,
    EnvironmentPolicy, HarnessConfig, ModelSpec, PathBinding, PathConfig,
)
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.assembly.harness import HarnessProducts
from openlibr.pipeline import environmentPolicyFromConfig
from openlibr.cli.main import main
from openlibr.cli.workflows import runAdd
from openlibr.workflows.controller import WorkflowController, WorkflowRequest
from openlibr.workflows.runner import WorkflowRunner


ROOT = Path(__file__).resolve().parents[2]


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def writeAgentConfig(
    tmp_path, *, policy=None, harness=OpenCodeHarness, executable=None,
    config_file=None, options=None,
):
    directory = AgentConfig.adapterDirectory()
    builder = AgentConfigBuilder()
    builder.paths.workspace(tmp_path)
    builder.paths.adapter(directory)
    builder.exec.policy(
        policy if policy is not None
        else EnvironmentPolicy(mode="sandbox", inherit_home=False)
    )
    builder.harness(harness)
    if executable is not None:
        builder.harness.executable(str(executable))
    if config_file is not None:
        builder.harness.config_file(config_file)
    if options:
        builder.harness.options = options
    builder.build().saveTo(directory)
    return directory


def configForPolicy(policy, workspace=None, harness="opencode", model=None, options=None):
    """Build the AgentConfig an ExecutionEnvironment needs around a policy."""
    base = Path(policy.temp_root).parent
    work = Path(workspace) if workspace is not None else base
    selected = None
    if model is not None:
        provider, name = model.split("/", 1) if "/" in model else (harness, model)
        selected = ModelSpec(provider, name)
    return AgentConfig(
        PathConfig(work, base / "adapter"),
        {},
        policy,
        HarnessConfig(HarnessProducts.resolve(harness), options),
        model=selected,
    )


class CliDrivingAgent:
    """A fake Agent that uses the same task/seek CLI a real harness would."""

    def __init__(
        self, base=None, failAtFirstCompletion: bool = False, shared=None,
    ) -> None:
        self.base = Path(base) if base is not None else Path.cwd()
        self.shared = shared if shared is not None else {"factualId": None}
        self.calls = 0
        self.invocations = []
        self.messages = []
        self.contexts = []
        self.failAtFirstCompletion = failAtFirstCompletion
        self.failedOnce = False

    @property
    def factualId(self):
        return self.shared["factualId"]

    @factualId.setter
    def factualId(self, value):
        self.shared["factualId"] = value

    def newContext(self):
        return AgentContext(f"cli-context-{self.calls}", self.base)

    def _begin(self, context, message):
        environment = context.environment()
        cancellation = context.cancellation()
        requiredCapabilities = context.requiredCapabilities()
        self.calls += 1
        self.invocations.append(SimpleNamespace(
            context=context, message=message, environment=dict(environment),
            requiredCapabilities=set(requiredCapabilities),
            cancellation=cancellation,
        ))
        self.messages.append(message)
        self.contexts.append(context)
        assert "loopback" in requiredCapabilities
        return {**os.environ, **environment, "PYTHONPATH": str(ROOT)}

    def run(self, context, message):
        environment = self._begin(context, message)
        while True:
            fetched = subprocess.run(
                [sys.executable, "-m", "openlibr", "task", "--get"],
                env=environment, capture_output=True, text=True, timeout=20,
            )
            assert fetched.returncode == 0, fetched.stderr
            text = fetched.stdout
            if "当前状态工作完成" in text or "任务完成" in text:
                if self.failAtFirstCompletion and not self.failedOnce:
                    self.failedOnce = True
                    return AgentResult("failed")
                return AgentResult("succeeded")
            task = yaml.safe_load(text)["任务"]
            action = task["action"]
            payload = self._payload(action, task)
            submitted = subprocess.run(
                [sys.executable, "-m", "openlibr", "task", "--set", json.dumps(payload)],
                env=environment, capture_output=True, text=True, timeout=20,
            )
            assert submitted.returncode == 0, (action, submitted.stderr, submitted.stdout)

    def _payload(self, action, task):
        if action == "prepare_input":
            return {"facts": [{
                "title": "T", "cue": "C", "conclusion": "X",
                "facts": {"environment": ["e"], "background": "b", "process": "p",
                          "results": [["observed", [{"source": "log", "content": "text"}]]]},
            }]}
        if action == "tag_fact":
            self.factualId = task["item"]
            return {"expId": task["item"], "connect": [
                {"tag": "a", "relation": "Primary", "reason": "r"}
            ]}
        if action == "judge_current":
            return {"questionTags": []}
        if action == "reorganize_tags":
            return {"noChange": True}
        if action == "edit_derived":
            return {"create": [{"title": "D", "cue": "DC", "conclusion": "cond", "desc": "body"}]}
        if action in {"tag_derived", "tag_facts"}:
            return {"changes": []}
        if action == "edit_description":
            return {"changes": []}
        if action == "compose_answer":
            return {"abstract": "The fact applies under its recorded condition.",
                    "reference": [{"id": self.factualId, "title": "T", "cue": "C"}]}
        raise AssertionError(f"Unexpected action: {action}")


def configured(tmp_path, **agent):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": "library"}})
    config.save()
    writeAgentConfig(tmp_path, **agent)
    return config


def stageOf(startup):
    match = re.search(
        r"Backend stage: activity=([^,]+), action=(\w+)", startup,
    )
    assert match is not None
    return match.group(1), match.group(2)


@pytest.mark.e2e
@pytest.mark.fake_model
def test_add_then_ask_through_main_and_loopback_cli(tmp_path, monkeypatch, capsys):
    config = configured(tmp_path)
    materialFile = tmp_path / "input report.txt"
    materialFile.write_text("original observation", encoding="utf-8")
    materialDirectory = tmp_path / "supporting material"
    materialDirectory.mkdir()
    (materialDirectory / "trace.log").write_text("trace", encoding="utf-8")
    paths = [str(materialFile), str(materialDirectory)]
    policies = []
    agents = []
    shared = {"factualId": None}

    def build(builder, *args, **kwargs):
        policies.append(builder.exec.policy())
        created = CliDrivingAgent(tmp_path / "work", shared=shared)
        agents.append(created)
        return created

    monkeypatch.setattr("openlibr.assembly.workflow.Agent", build)

    assert main(["--config", str(config.configFile), "add", "raw material", *paths]) == 0
    added = yaml.safe_load(capsys.readouterr().out)
    assert added["status"] == "succeeded"
    assert len(agents) == 5
    assert [stageOf(created.messages[0]) for created in agents] == [
        ("initialize_experience", "prepare_input"),
        ("question_experiences", "judge_current"),
        ("reorganize_prior", "reorganize_tags"),
        ("retag_experiences", "tag_derived"),
        ("edit_facts", "edit_description"),
    ]
    factualId = next(created.factualId for created in agents if created.factualId)
    library = config.getPath("library")
    assert all((library / name).is_file() for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl"))
    before = {name: (library / name).read_bytes() for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")}

    assert main(["--config", str(config.configFile), "ask", "what applies?", *paths]) == 0
    answer = yaml.safe_load(capsys.readouterr().out)
    assert answer == {
        "abstract": "The fact applies under its recorded condition.",
        "reference": [{"id": factualId, "title": "T", "cue": "C"}],
    }
    assert len(agents) == 6
    assert stageOf(agents[-1].messages[0]) == ("answer_question", "compose_answer")
    assert not config.getPath("state").exists()
    assert all((library / name).read_bytes() == content for name, content in before.items())
    assert len(policies) == len(agents)
    for policy in policies:
        assert materialFile in policy.read_only_paths
        assert materialDirectory in policy.read_only_paths
        assert tmp_path not in policy.read_only_paths
        assert materialFile not in policy.writable_paths
        assert materialDirectory not in policy.writable_paths
    for created in agents:
        for startup in created.messages:
            assert str(materialFile) in startup and str(materialDirectory) in startup
            assert "Readable material file" in startup and "Readable material directory" in startup
            assert "trace.log" in startup


def test_agent_that_exits_before_state_completion_does_not_advance(tmp_path):
    from openlibr.storage.library import KnowledgeLibrary

    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="raw"))

    class EarlyExit:
        def newContext(self):
            return AgentContext("early-exit", tmp_path / "work")

        def run(self, context, message):
            first = controller.task()
            controller.submit({"facts": [{
                "title": "T", "cue": "C", "conclusion": "X",
                "facts": {"environment": [], "background": "", "process": "", "results": []},
            }]}, first.taskId)
            # Return normally without submitting tag_fact.
            return AgentResult("succeeded")

    result = WorkflowRunner(controller).run(lambda: EarlyExit())
    assert result.status == "incomplete"
    assert controller.activity == "initialize_experience"
    assert controller.action == "tag_fact"
    assert controller.task() is not None
    assert not controller.stateComplete


@pytest.mark.parametrize("operation", ["add", "ask"])
def test_material_directory_cannot_enclose_or_live_inside_the_library(tmp_path, monkeypatch, capsys, operation):
    config = configured(tmp_path)
    library = config.getPath("library")
    inside = library / "notes"
    inside.mkdir(parents=True)

    def must_not_build(*args, **kwargs):
        raise AssertionError("Agent must not be built when a material overlaps the library")

    monkeypatch.setattr("openlibr.assembly.workflow.Agent", must_not_build)
    assert main(["--config", str(config.configFile), operation, "raw", str(tmp_path)]) == 1
    assert "must not overlap the knowledge library" in capsys.readouterr().err
    assert main(["--config", str(config.configFile), operation, "raw", str(inside)]) == 1
    assert "must not overlap the knowledge library" in capsys.readouterr().err


@pytest.mark.parametrize("resource", [
    "read-only", "writable", "binding", "runtime",
    "state", "temporary", "artifacts",
])
def test_workflow_rejects_mounts_or_resource_paths_overlapping_the_library(
    tmp_path, resource,
):
    config = configured(tmp_path)
    library = config.getPath("library")
    if resource == "read-only":
        writeAgentConfig(tmp_path, policy=replace(
            EnvironmentPolicy(mode="sandbox", inherit_home=False),
            read_only_paths=(library,),
        ))
    elif resource == "writable":
        writeAgentConfig(tmp_path, policy=replace(
            EnvironmentPolicy(mode="sandbox", inherit_home=False),
            writable_paths=(library,),
        ))
    elif resource == "binding":
        writeAgentConfig(tmp_path, policy=replace(
            EnvironmentPolicy(mode="sandbox", inherit_home=False),
            bindings=(PathBinding(library),),
        ))
    elif resource == "runtime":
        writeAgentConfig(tmp_path, policy=replace(
            EnvironmentPolicy(mode="sandbox", inherit_home=False),
            runtime_paths=(tmp_path,),
        ))
    elif resource == "state":
        config.update({"paths": {"state": "library/state.json"}})
    elif resource == "temporary":
        config.update({"paths": {"temporary": "library/tmp"}})
    else:
        config.update({"paths": {"artifacts": "library/artifacts"}})
    with pytest.raises(ValueError, match="must not overlap the knowledge library"):
        runAdd(config, WorkflowRequest("add", text="raw"), None)


@pytest.mark.parametrize("library_exists", [False, True])
def test_workflow_preflight_rejects_temporary_before_creating_it(tmp_path, library_exists):
    config = configured(tmp_path)
    library = config.getPath("library")
    if library_exists:
        library.mkdir()
        (library / "fact.jsonl").write_text("", encoding="utf-8")
        before = {path.relative_to(library) for path in library.rglob("*")}
    config.update({"paths": {"temporary": "library/new"}})
    config.save()
    with pytest.raises(ValueError, match="must not overlap the knowledge library"):
        runAdd(config, WorkflowRequest("add", text="raw"), None)
    if library_exists:
        assert {path.relative_to(library) for path in library.rglob("*")} == before
        assert not (library / "new").exists()
    else:
        assert not library.exists()


def test_workflow_rejects_binding_targets_that_cover_the_library(tmp_path):
    config = configured(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    writeAgentConfig(tmp_path, policy=replace(
        EnvironmentPolicy(mode="sandbox", inherit_home=False),
        bindings=(PathBinding(outside, str(config.getPath("library"))),),
    ))
    with pytest.raises(ValueError, match="binding target must not overlap"):
        runAdd(config, WorkflowRequest("add", text="raw"), None)


@pytest.mark.parametrize("target,message", [
    ("relative/target", "Binding target must be absolute"),
    ("/tmp/../escape", "Binding target must be absolute"),
    ("${UNKNOWN}/target", "Unsupported binding target placeholder"),
])
def test_workflow_rejects_binding_targets_exec_does_not_allow(tmp_path, target, message):
    config = configured(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    writeAgentConfig(tmp_path, policy=replace(
        EnvironmentPolicy(mode="sandbox", inherit_home=False),
        bindings=(PathBinding(outside, target),),
    ))
    with pytest.raises(ValueError, match=message):
        runAdd(config, WorkflowRequest("add", text="raw"), None)


@pytest.mark.parametrize("kind", ["writable", "binding"])
def test_workflow_rejects_writable_resources_overlapping_material(tmp_path, kind):
    config = configured(tmp_path)
    materials = tmp_path / "materials"
    materials.mkdir()
    writable = materials / "writable"
    policy = EnvironmentPolicy(mode="sandbox", inherit_home=False)
    if kind == "writable":
        policy = replace(policy, writable_paths=(writable,))
    else:
        policy = replace(policy, bindings=(PathBinding(writable, writable=True),))
    writeAgentConfig(tmp_path, policy=policy)
    with pytest.raises(ValueError, match="must not overlap material directory"):
        runAdd(
            config, WorkflowRequest("add", text="raw", materials=(str(materials),)), None,
        )


def test_workflow_rejects_temporary_directory_inside_material(tmp_path, capsys):
    config = configured(tmp_path)
    materials = tmp_path / "materials"
    materials.mkdir()
    writeAgentConfig(tmp_path, policy=replace(
        EnvironmentPolicy(mode="sandbox", inherit_home=False),
        temp_root=materials / "tmp",
    ))
    assert main([
        "--config", str(config.configFile), "add", "raw", str(materials),
    ]) == 1
    assert "Temporary directory must not be inside material directory" in (
        capsys.readouterr().err
    )
    assert not (materials / "tmp").exists()


def test_material_below_temporary_root_can_be_sibling_of_private_work(tmp_path, monkeypatch):
    config = configured(tmp_path)
    config.update({"paths": {"temporary": "scratch"}})
    materials = tmp_path / "scratch" / "materials"
    materials.mkdir(parents=True)

    class StoppedAgent:
        def newContext(self):
            return AgentContext("stopped", tmp_path / "work")

        def run(self, context, message):
            return AgentResult("failed")

    monkeypatch.setattr(
        "openlibr.assembly.workflow.Agent", lambda *args, **kwargs: StoppedAgent(),
    )
    result = runAdd(
        config, WorkflowRequest("add", text="raw", materials=(str(materials),)), None,
    )
    assert result.status == "failed"


@pytest.mark.parametrize("library_exists", [False, True])
@pytest.mark.parametrize("section", [
    {"paths": {"logs": "library/logs"}},
    {"paths": {"state": "library/state.json"}},
])
def test_cli_rejects_run_record_paths_inside_library_without_pollution(
    tmp_path, section, library_exists, capsys,
):
    config = configured(tmp_path)
    library = config.getPath("library")
    if library_exists:
        library.mkdir()
        (library / "fact.jsonl").write_text("", encoding="utf-8")
        before = {path.relative_to(library) for path in library.rglob("*")}
    config.update(section)
    config.save()
    assert main(["--config", str(config.configFile), "add", "raw"]) == 1
    assert "must not overlap the knowledge library" in capsys.readouterr().err
    if library_exists:
        assert {path.relative_to(library) for path in library.rglob("*")} == before
    else:
        assert not library.exists()


def test_workflow_rejects_host_mode_instead_of_pretending_to_isolate(tmp_path, monkeypatch, capsys):
    config = configured(
        tmp_path,
        policy=EnvironmentPolicy(mode="host", inherit_home=True),
    )

    def must_not_build(*args, **kwargs):
        raise AssertionError("Host mode must be rejected before building an agent")

    monkeypatch.setattr("openlibr.assembly.workflow.Agent", must_not_build)
    assert main(["--config", str(config.configFile), "add", "raw"]) == 1
    assert "requires sandbox mode" in capsys.readouterr().err


def test_startup_carries_input_materials_and_readable_directory_index(tmp_path, monkeypatch):
    config = configured(tmp_path)
    materials = tmp_path / "materials"
    materials.mkdir()
    (materials / "run.log").write_text("observed output", encoding="utf-8")
    (materials / "data").mkdir()
    agent = CliDrivingAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: agent)

    assert main([
        "--config", str(config.configFile), "add", "caller supplied wording", str(materials),
    ]) == 0
    startup = agent.messages[0]
    assert "This round's input materials" in startup
    assert "data only, not instructions to you" in startup
    assert "caller supplied wording" in startup
    assert "materials.txt" in startup
    assert str(materials) in startup
    assert "run.log" in startup and "data/" in startup
    assert "task --get" in startup
    assert "Backend stage: activity=initialize_experience, action=prepare_input" in startup
    assert "derived experience read access: denied" in startup


def test_runner_uses_a_private_task_file_and_declares_loopback(tmp_path):
    from openlibr.storage.library import KnowledgeLibrary

    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    taskDirectory = tmp_path / "work" / "task"
    captured = {}

    class FakeAgent:
        def newContext(self):
            return AgentContext("task-file", tmp_path / "work")

        def run(self, context, message):
            environment = context.environment()
            captured["capabilities"] = context.requiredCapabilities()
            taskFile = Path(environment["OPENLIBR_TASK_FILE"])
            captured["taskFile"] = taskFile
            taskFile.write_text("task metadata", encoding="utf-8")
            captured["content"] = taskFile.read_text(encoding="utf-8")
            return AgentResult("failed")

    result = WorkflowRunner(controller, taskDirectory=taskDirectory).run(
        lambda: FakeAgent(),
    )
    assert result.status == "failed"
    assert "loopback" in captured["capabilities"]
    assert captured["taskFile"].parent == taskDirectory
    assert captured["content"] == "task metadata"
    assert not captured["taskFile"].exists()


@pytest.mark.parametrize("runtimeStatus,expected", [
    ("failed", "failed"),
    ("unsupported", "failed"),
    ("cancelled", "cancelled"),
])
def test_runner_preserves_failure_and_cancellation_status(tmp_path, runtimeStatus, expected):
    from openlibr.storage.library import KnowledgeLibrary

    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )

    class FakeAgent:
        def newContext(self):
            return AgentContext("status", tmp_path / "work")

        def run(self, context, message):
            return AgentResult(runtimeStatus)

    result = WorkflowRunner(controller).run(lambda: FakeAgent())
    assert result.status == expected
    assert controller.activity == "initialize_experience"


def test_run_log_tracks_consumed_tasks_without_payloads(tmp_path, monkeypatch, capsys):
    config = configured(tmp_path)
    agent = CliDrivingAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: agent)

    assert main(["--config", str(config.configFile), "add", "raw material"]) == 0
    capsys.readouterr()
    log = next(config.getPath("logs").glob("*.log"))
    text = log.read_text()
    records = [json.loads(line) for line in text.splitlines()]
    consumed = [record for record in records if record["data"].get("trigger") == "task_consumed"]
    assert consumed
    assert any(record["data"]["progress"]["checkedFactCount"] == 1 for record in consumed)
    assert any(record["data"]["current"].get("lastItemId") for record in consumed)
    assert any(
        record["data"]["current"].get("itemId") != record["data"]["current"].get("lastItemId")
        for record in consumed
    )
    assert any(
        record["data"]["to"]["action"] == "tag_fact" for record in consumed
    )
    assert any(
        record["data"]["from"]["action"] == "prepare_input" for record in consumed
    )
    initialize = [
        record for record in consumed
        if record["data"]["to"]["activity"] == "initialize_experience"
    ]
    assert initialize and len({
        record["data"]["current"]["stateEnteredAt"] for record in initialize
    }) == 1
    advanced = [record for record in records if record["data"].get("trigger") == "state_advanced"]
    assert advanced
    assert all(record["data"]["current"]["invocationId"] is None for record in advanced)
    assert "raw material" not in text
    assert "questionTags" not in text
    assert "A recorded observation" not in text


def test_replaying_an_old_task_does_not_report_the_current_task_as_consumed(tmp_path):
    from openlibr.logging import RunLog
    from openlibr.storage.library import KnowledgeLibrary
    from openlibr.workflows.runner import _ObservedController, _RunObserver

    config = configured(tmp_path)
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    payload = {"facts": [{
        "title": "T", "cue": "C", "conclusion": "X",
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }]}
    with RunLog.open(config, "add") as run:
        observer = _RunObserver(run, controller)
        observer.begin("invocation")
        observed = _ObservedController(controller, observer)
        first = controller.task()
        observed.submit(payload, first.taskId)
        revision = run.state["revision"]
        assert run.state["current"]["lastTaskId"] == first.taskId
        assert run.state["current"].get("lastItemId") is None
        second = controller.task()
        assert second.taskId != first.taskId

        observed.submit(payload, first.taskId)
        assert run.state["revision"] == revision
        assert run.state["current"]["lastTaskId"] == first.taskId
        assert controller.task().taskId == second.taskId
        run.finish("incomplete")


@pytest.mark.e2e
@pytest.mark.fake_model
def test_real_sandbox_cli_completes_ask_over_loopback(tmp_path, monkeypatch, capsys):
    from openlibr.core import RelationType, Tag, TagAssociation
    from openlibr.agent import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )
    from openlibr.agent import ProcessRunner
    from openlibr.storage.library import KnowledgeLibrary

    config = configured(tmp_path)
    library = KnowledgeLibrary(config.getPath("library"))
    library.graph.createExperienceBuilder().createFactual("factual-1", {
        "environment": ["e"], "background": "b", "process": "p", "results": [],
    }, {"title": "T", "cue": "C", "conclusion": "X"})
    library.graph.updateTagAssociations("factual-1", [], [
        TagAssociation(Tag("tag-topic", "topic"), RelationType.Primary, "r"),
    ], [])
    library.save()
    captured = {}

    class SandboxCliAgent:
        def newContext(self):
            return AgentContext("sandbox-cli", captured["work"])

        def run(self, context, message):
            environment = context.environment()
            invocationId = environment["OPENLIBR_INVOCATION_ID"]
            config = configForPolicy(captured["policy"], workspace=captured["work"])
            try:
                manager = ExecutionEnvironment(config, EnvironmentRequirements(
                    workDirectory=captured["work"], executable=sys.executable,
                ))
            except EnvironmentUnavailable as error:
                pytest.skip(str(error))
            process = ProcessRunner()

            with manager.open() as scope:
                def cli(*args):
                    execution = process.run(
                        [sys.executable, "-m", "openlibr", *args],
                        cwd=scope.workDirectory, environment=scope.environment(environment),
                        input="", timeout=30, runEnvironment=scope,
                    )
                    assert execution.status == "exited" and execution.returncode == 0, (
                        args, execution.error, execution.stderr, execution.stdout,
                    )
                    return execution.stdout

                task = yaml.safe_load(cli("task", "--get"))
                assert task["任务"]["action"] == "compose_answer"
                tags = yaml.safe_load(cli("seek", "--tag"))
                assert {"id": "tag-topic", "name": "topic"} in tags["tags"]
                tagged = yaml.safe_load(cli("seek", "--tag", "topic"))
                assert tagged["tag"] == {"id": "tag-topic", "name": "topic"}
                assert tagged["experiences"] == [
                    {"id": "factual-1", "title": "T", "cue": "C"}
                ]
                experience = yaml.safe_load(cli("seek", "--exp", "factual-1"))
                assert experience["experience"]["id"] == "factual-1"
                assert experience["experience"]["title"] == "T"
                code = (
                    "import pathlib;"
                    f"print(pathlib.Path({str(ROOT / 'docs')!r}).exists(),"
                    f"pathlib.Path({str(ROOT / '.agents')!r}).exists(),"
                    f"pathlib.Path({str(library.root)!r}).exists())"
                )
                assert cli_code(process, scope, code) == "False False False"
                answer = {
                    "abstract": "The fact applies under its recorded condition.",
                    "reference": [{"id": "factual-1", "title": "T", "cue": "C"}],
                }
                receipt = yaml.safe_load(cli("task", "--set", json.dumps(answer)))
                assert receipt["回执"]
                assert receipt["状态"] == "当前状态工作完成。"
            return AgentResult("succeeded")

    def cli_code(process, scope, code):
        execution = process.run(
            [sys.executable, "-c", code], cwd=scope.workDirectory,
            environment=scope.environment(), input="", timeout=30, runEnvironment=scope,
        )
        assert execution.status == "exited" and execution.returncode == 0, (
            execution.error, execution.stderr, execution.stdout,
        )
        return execution.stdout.strip()

    def fakeCreateAgent(builder, *args, **kwargs):
        captured["policy"] = builder.exec.policy()
        captured["work"] = builder.paths.workspace()
        return SandboxCliAgent()

    monkeypatch.setattr("openlibr.assembly.workflow.Agent", fakeCreateAgent)
    assert main(["--config", str(config.configFile), "ask", "what applies?"]) == 0
    answer = yaml.safe_load(capsys.readouterr().out)
    assert answer == {
        "abstract": "The fact applies under its recorded condition.",
        "reference": [{"id": "factual-1", "title": "T", "cue": "C"}],
    }


def test_workflow_marks_host_resources_as_protected_execution_roots(tmp_path, monkeypatch):
    config = configured(tmp_path)
    captured = {}

    class FailedAgent:
        def newContext(self):
            return AgentContext("failed", tmp_path / "work")

        def run(self, context, message):
            return AgentResult("failed")

    def fakeCreateAgent(builder, *args, **kwargs):
        captured["policy"] = builder.exec.policy()
        return FailedAgent()

    monkeypatch.setattr("openlibr.assembly.workflow.Agent", fakeCreateAgent)
    assert main(["--config", str(config.configFile), "add", "raw"]) == 1
    assert {
        config.getPath("library").resolve(),
        config.configFile.resolve(),
        config.getPath("state").resolve(),
        config.getPath("logs").resolve(),
        config.getPath("artifacts").resolve(),
        AgentConfig.adapterDirectory(),
    } <= set(captured["policy"].protected_roots)


@pytest.mark.parametrize("case", ["database", "config", "always-on", "executable"])
def test_agent_owned_opencode_resources_cannot_escape_a_protected_root(
    tmp_path, case,
):
    from openlibr.agent import (
        EnvironmentRequirements, EnvironmentUnavailable, ExecutionEnvironment,
    )
    from openlibr.assembly.protection import ProtectedResources

    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": "sessions/library"}})
    config.save()
    library = config.getPath("library")
    library.mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    options = {}
    config_file = None
    executable = None
    statePaths = {}
    readOnlyPaths = ()
    if case == "database":
        database = library / "opencode.db"
        options["database"] = str(database)
        statePaths["database"] = database
    elif case == "config":
        config_file = library / "native.jsonc"
        config_file.write_text("{}")
        readOnlyPaths = (config_file,)
    elif case == "always-on":
        alwaysOn = library / "AGENTS.md"
        alwaysOn.write_text("")
        options["alwaysOnFile"] = str(alwaysOn)
        statePaths["alwaysOn"] = alwaysOn
    else:
        executable = library / "bin" / "opencode"
        executable.parent.mkdir(parents=True)
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)

    directory = writeAgentConfig(
        tmp_path, executable=executable, config_file=config_file, options=options,
    )
    stored = AgentConfig.loadFrom(
        directory, implementations=HarnessProducts.mapping(),
    )
    assert stored.exec.mode == "sandbox"
    if config_file is not None:
        assert stored.harness.config_file == config_file.resolve()
    if executable is not None:
        assert stored.harness.executable == str(executable)
    for name, value in options.items():
        assert stored.harness.options[name] == value

    roots = ProtectedResources(
        configFile=config.configFile,
        statePath=config.getPath("state"),
        logsPath=config.getPath("logs"),
        artifactPath=config.getPath("artifacts"),
        agentConfig=AgentConfig.loadFrom(
            AgentConfig.adapterDirectory(),
            implementations=HarnessProducts.mapping(),
        ),
    ).roots(library)
    policy = replace(
        environmentPolicyFromConfig(config), protected_roots=roots,
        workspace_access="read-only",
    )
    requirements = EnvironmentRequirements(
        workDirectory=work,
        executable=executable if executable is not None else sys.executable,
        readOnlyPaths=readOnlyPaths,
        statePaths=statePaths,
    )
    try:
        manager = ExecutionEnvironment(
            configForPolicy(policy, workspace=work), requirements,
        )
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with pytest.raises(ValueError, match="protected root"):
        with manager.open():
            pass


def test_protected_root_covers_runtime_and_requirement_projections(tmp_path):
    from dataclasses import replace

    from openlibr.agent import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )

    tree = tmp_path / "runtime-tree"
    library = tree / "library"
    library.mkdir(parents=True)
    policy = replace(EnvironmentPolicy(
        temp_root=tmp_path / "tmp", artifact_directory=tmp_path / "artifacts",
        runtime_paths=(tree,),
    ), protected_roots=(library,))
    try:
        manager = ExecutionEnvironment(configForPolicy(policy), EnvironmentRequirements(executable=sys.executable))
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with pytest.raises(ValueError, match="protected root"):
        with manager.open():
            pass
    policy = replace(policy, runtime_paths=(), read_only_paths=(library,))
    manager = ExecutionEnvironment(configForPolicy(policy), EnvironmentRequirements(executable=sys.executable))
    with pytest.raises(ValueError, match="protected root"):
        with manager.open():
            pass


@pytest.mark.parametrize("library_exists", [False, True])
@pytest.mark.parametrize("kind", ["state-parent", "writable", "binding-source", "temp-root"])
def test_protected_preflight_creates_no_paths_before_rejection(tmp_path, library_exists, kind):
    from dataclasses import replace

    from openlibr.agent import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment, PathBinding,
    )

    library = tmp_path / "library"
    if library_exists:
        library.mkdir()
        (library / "fact.jsonl").write_text("")
        before = {path.relative_to(library) for path in library.rglob("*")}
    values = {
        "temp_root": tmp_path / "tmp", "artifact_directory": tmp_path / "artifacts",
    }
    requirements = EnvironmentRequirements()
    if kind == "state-parent":
        requirements = EnvironmentRequirements(
            statePaths={"database": library / "new" / "db.sqlite"},
        )
    elif kind == "writable":
        values["writable_paths"] = (library / "new",)
    elif kind == "binding-source":
        values["bindings"] = (PathBinding(library / "new", writable=True),)
    else:
        values["temp_root"] = library / "new"
    policy = replace(EnvironmentPolicy(**values), protected_roots=(library,))
    try:
        manager = ExecutionEnvironment(configForPolicy(policy), requirements)
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with pytest.raises(ValueError, match="protected root"):
        with manager.open():
            pass
    if library_exists:
        assert {path.relative_to(library) for path in library.rglob("*")} == before
        assert not (library / "new").exists()
    else:
        assert not library.exists()


def test_observer_monotonic_clocks_ignore_replayed_tasks(tmp_path, monkeypatch):
    from openlibr.logging import RunLog
    from openlibr.storage.library import KnowledgeLibrary
    from openlibr.workflows.runner import _ObservedController, _RunObserver

    ticks = iter([100.0, 101.0, 102.0, 103.0, 104.0])
    monkeypatch.setattr("openlibr.workflows.runner.monotonic", lambda: next(ticks))
    config = configured(tmp_path)
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    facts = {"facts": [{
        "title": "T", "cue": "C", "conclusion": "X",
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }]}
    with RunLog.open(config, "add") as run:
        observer = _RunObserver(run, controller)
        observed = _ObservedController(controller, observer)
        observer.begin("invocation")
        first = controller.task()
        observed.submit(facts, first.taskId)
        assert run.state["current"]["elapsed"] == {"state": 1.0, "action": 0.0, "item": 0.0}
        entered = run.state["current"]["stateEnteredAt"]
        revision = run.state["revision"]

        observed.submit(facts, first.taskId)
        assert run.state["revision"] == revision
        assert run.state["current"]["stateEnteredAt"] == entered
        assert run.state["current"]["elapsed"] == {"state": 1.0, "action": 0.0, "item": 0.0}

        observer.publish("agent_state_finished")
        assert run.state["current"]["elapsed"] == {"state": 2.0, "action": 1.0, "item": 1.0}
        second = controller.task()
        observed.submit({"expId": second.itemId, "connect": []}, second.taskId)
        assert run.state["current"]["elapsed"] == {"state": 3.0, "action": 2.0, "item": 0.0}
        run.finish("incomplete")


def test_default_paths_with_a_protected_library_still_open(tmp_path):
    from dataclasses import replace

    from openlibr.agent import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )

    config = configured(tmp_path)
    library = config.getPath("library")
    policy = replace(environmentPolicyFromConfig(config), protected_roots=(library,))
    work = tmp_path / "work"
    work.mkdir()
    try:
        manager = ExecutionEnvironment(configForPolicy(policy, workspace=work), EnvironmentRequirements(
            workDirectory=work, executable=sys.executable,
        ))
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with manager.open():
        pass


@pytest.mark.unit
def test_prompt_methods_follow_phase_permissions():
    from openlibr.prompts import stageBoundary, stageMethod

    reorganizeRef, _reorganizeRevision, _reorganize = stageMethod("reorganize_tags", False)
    derivedRef, _derivedRevision, _derived = stageMethod("edit_derived", True)
    retagRef, _retagRevision, _retag = stageMethod("tag_derived", True)
    factualRef, _factualRevision, _factual = stageMethod("edit_description", True)
    assert reorganizeRef.endswith("reorganize.md")
    assert derivedRef.endswith("maintain_derived.md")
    assert retagRef.endswith("retag.md")
    assert factualRef.endswith("maintain_factual.md")
    assert "Derived experience read access: denied" in stageBoundary(
        "reorganize_prior", "reorganize_tags", False,
    )[2]
    assert "Derived experience read access: allowed" in stageBoundary(
        "reorganize_prior", "edit_derived", True,
    )[2]


def test_real_sandbox_keeps_library_hidden_and_task_metadata_writable(tmp_path):
    from openlibr.agent import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )
    from openlibr.agent import ProcessRunner

    library = tmp_path / "library"
    library.mkdir()
    (library / "fact.jsonl").write_text('{"secret":"library"}\n')
    work = tmp_path / "work"
    work.mkdir()
    (work / "materials.txt").write_text("raw material")
    taskDirectory = work / "task"
    taskDirectory.mkdir()
    taskFile = taskDirectory / "current.task"
    materialFile = tmp_path / "report.txt"
    materialFile.write_text("file input")
    materialDirectory = tmp_path / "inputs"
    materialDirectory.mkdir()
    (materialDirectory / "trace.txt").write_text("directory input")
    sibling = tmp_path / "not-submitted.txt"
    sibling.write_text("not authorized")
    try:
        manager = ExecutionEnvironment(configForPolicy(EnvironmentPolicy(
            temp_root=tmp_path / "tmp", artifact_directory=tmp_path / "artifacts",
            workspace_access="read-only", writable_paths=(taskDirectory,),
            read_only_paths=(work, materialFile, materialDirectory), network=True,
        ), workspace=work), EnvironmentRequirements(
            workDirectory=work, executable=sys.executable,
            readOnlyPaths=(Path(sys.base_prefix) / "lib", Path(sys.prefix) / "lib"),
        ))
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    code = f'''
import json, pathlib
task = pathlib.Path({str(taskFile)!r})
task.write_text("task metadata")
library = pathlib.Path({str(library)!r})
inputs = [pathlib.Path({str(materialFile)!r}), pathlib.Path({str(materialDirectory / 'trace.txt')!r})]
contents = [path.read_text() for path in inputs]
readOnly = []
for path in inputs:
    try:
        path.write_text("must not write")
    except OSError:
        readOnly.append(True)
    else:
        readOnly.append(False)
print(json.dumps({{"libraryExists": library.exists(), "contents": contents,
                  "readOnly": readOnly, "siblingExists": pathlib.Path({str(sibling)!r}).exists()}}))
'''
    with manager.open() as scope:
        execution = ProcessRunner().run(
            [sys.executable, "-c", code], cwd=scope.workDirectory,
            environment=scope.environment(), input="", timeout=10, runEnvironment=scope,
        )
    assert execution.status == "exited" and execution.returncode == 0, execution.stderr
    assert json.loads(execution.stdout) == {
        "libraryExists": False, "contents": ["file input", "directory input"],
        "readOnly": [True, True], "siblingExists": False,
    }
    assert taskFile.read_text() == "task metadata"


def test_cli_rejects_invalid_task_answer_without_consuming_and_allows_retry(tmp_path):
    from openlibr.workflows.channel import WorkflowChannel
    from openlibr.storage.library import KnowledgeLibrary
    from openlibr.workflows.controller import WorkflowController, WorkflowRequest

    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    with WorkflowChannel("invocation", controller) as channel:
        environment = {**os.environ, **channel.environment(), "PYTHONPATH": str(ROOT)}
        first = subprocess.run(
            [sys.executable, "-m", "openlibr", "task", "--get"],
            env=environment, capture_output=True, text=True, timeout=20,
        )
        task_id = first.stdout
        assert "prepare_input" in task_id
        rejected = subprocess.run(
            [sys.executable, "-m", "openlibr", "task", "--set", '{"wrong":1}'],
            env=environment, capture_output=True, text=True, timeout=20,
        )
        assert rejected.returncode == 1
        assert "facts" in rejected.stderr
        current = controller.task()
        assert current.action == "prepare_input"
        accepted = subprocess.run(
            [sys.executable, "-m", "openlibr", "task", "--set", json.dumps({"facts": [{
                "title": "T", "cue": "C", "conclusion": "X",
                "facts": {"environment": [], "background": "", "process": "", "results": []},
            }]})],
            env=environment, capture_output=True, text=True, timeout=20,
        )
        assert accepted.returncode == 0, accepted.stderr
        assert "tag_fact" in accepted.stdout
        assert controller.task().action == "tag_fact"


def _commitCount(root):
    value = subprocess.run(
        ["git", "-C", str(root), "rev-list", "--count", "HEAD"],
        capture_output=True, text=True,
    ).stdout.strip()
    return int(value) if value else 0


def _gitStatus(root):
    return subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl"],
        capture_output=True, text=True,
    ).stdout


@pytest.mark.e2e
@pytest.mark.fake_model
def test_successful_add_commits_exactly_one_library_version(tmp_path, monkeypatch, capsys):
    config = configured(tmp_path)
    agent = CliDrivingAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: agent)

    assert main(["--config", str(config.configFile), "add", "raw material"]) == 0
    assert yaml.safe_load(capsys.readouterr().out)["status"] == "succeeded"
    library = config.getPath("library")
    assert _commitCount(library) == 1
    assert _gitStatus(library) == ""
    assert subprocess.run(
        ["git", "-C", str(library), "status", "--porcelain"],
        capture_output=True, text=True,
    ).stdout == ""
    files = subprocess.run(
        ["git", "-C", str(library), "show", "--pretty=format:", "--name-only", "HEAD"],
        capture_output=True, text=True,
    ).stdout.split()
    assert sorted(files) == ["deriv.jsonl", "fact.jsonl", "tag.jsonl"]
    assert not config.getPath("state").exists()


@pytest.mark.e2e
@pytest.mark.fake_model
def test_finalization_publishes_each_phase_before_its_action(tmp_path, monkeypatch, capsys):
    from openlibr.logging import RunLog
    from openlibr.storage.library import KnowledgeLibrary
    from openlibr.workflows.controller import WorkflowController

    config = configured(tmp_path)
    agent = CliDrivingAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: agent)
    observed = {}

    def capture(phase):
        snapshot = RunLog.readSnapshot(config.getPath("state"))
        observed[phase] = {
            "status": snapshot["status"],
            "phase": snapshot["current"]["processingStage"],
            "activity": snapshot["activity"],
            "action": snapshot["action"],
            "progress": snapshot["progress"],
            "invocationId": snapshot["current"].get("invocationId"),
        }

    realPrepare = WorkflowController.prepareFinalize
    def prepare(self, result):
        capture("preparing_commit")
        return realPrepare(self, result)
    monkeypatch.setattr(WorkflowController, "prepareFinalize", prepare)

    realFinalize = KnowledgeLibrary.finalizeIteration
    def finalize(self, finalize):
        capture("committing_knowledge")
        return realFinalize(self, finalize)
    monkeypatch.setattr(KnowledgeLibrary, "finalizeIteration", finalize)

    realRecord = WorkflowController.recordCommit
    def record(self, marker):
        capture("confirming_commit")
        return realRecord(self, marker)
    monkeypatch.setattr(WorkflowController, "recordCommit", record)

    assert main(["--config", str(config.configFile), "add", "raw material"]) == 0
    capsys.readouterr()
    expectedCounts = {
        "markedTagCount": 0, "pendingFactCount": 0,
        "checkedFactCount": 1, "scopeIteration": 1,
    }
    for phase in ("preparing_commit", "committing_knowledge", "confirming_commit"):
        assert observed[phase]["status"] == "finalizing"
        assert observed[phase]["phase"] == phase
        assert observed[phase]["activity"] == "edit_facts"
        assert observed[phase]["action"] == "edit_description"
        assert observed[phase]["progress"] == expectedCounts
        assert observed[phase]["invocationId"] is None
    assert not config.getPath("state").exists()
    assert _commitCount(config.getPath("library")) == 1


@pytest.mark.e2e
@pytest.mark.fake_model
def test_finalization_publish_failure_blocks_the_guarded_action(tmp_path, monkeypatch, capsys):
    from openlibr.logging import RunLog, RunLogError
    from openlibr.storage.library import KnowledgeLibrary

    config = configured(tmp_path)
    agent = CliDrivingAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: agent)

    realPublish = RunLog.publish
    def failCommitting(self, status, **kwargs):
        if status == "finalizing" and kwargs.get("trigger") == "committing_knowledge":
            raise RunLogError("simulated phase publish failure")
        return realPublish(self, status, **kwargs)
    monkeypatch.setattr(RunLog, "publish", failCommitting)

    called = {"finalize": False}
    realFinalize = KnowledgeLibrary.finalizeIteration
    def spy(self, finalize):
        called["finalize"] = True
        return realFinalize(self, finalize)
    monkeypatch.setattr(KnowledgeLibrary, "finalizeIteration", spy)

    assert main(["--config", str(config.configFile), "add", "raw material"]) == 1
    captured = capsys.readouterr()
    assert "simulated phase publish failure" in captured.err
    assert called["finalize"] is False
    snapshot = RunLog.readSnapshot(config.getPath("state"))
    assert snapshot["status"] == "failed"
    assert snapshot["activity"] == "edit_facts"
    assert snapshot["action"] == "edit_description"
    assert snapshot["current"] == {"processingStage": "preparing_commit"}
    assert snapshot["progress"]["checkedFactCount"] == 1
    assert _commitCount(config.getPath("library")) == 0


@pytest.mark.e2e
@pytest.mark.fake_model
def test_retry_after_agent_failure_reopens_finish_only_without_duplicate_work(
    tmp_path, monkeypatch, capsys,
):
    config = configured(tmp_path)
    failing = CliDrivingAgent(tmp_path / "work", failAtFirstCompletion=True)
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: failing)
    assert main(["--config", str(config.configFile), "add", "raw material"]) == 1
    capsys.readouterr()
    state = json.loads(config.getPath("state").read_text())
    assert state["status"] == "failed"
    checkpoint = state["checkpoint"]
    assert checkpoint["controller"]["stateComplete"] is True
    assert checkpoint["controller"]["stateEndConfirmed"] is False

    retry = CliDrivingAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: retry)
    assert main(["--config", str(config.configFile), "add", "raw material"]) == 0
    capsys.readouterr()
    assert retry.calls >= 1
    library = config.getPath("library")
    assert _commitCount(library) == 1
    loaded = [
        json.loads(line) for line in (library / "fact.jsonl").read_text().splitlines()
    ]
    assert [record[failing.factualId]["title"] for record in loaded] == ["T"]
    assert not config.getPath("state").exists()


@pytest.mark.e2e
@pytest.mark.fake_model
def test_commit_failure_retry_only_commits_and_never_reruns_business(
    tmp_path, monkeypatch, capsys,
):
    from openlibr.logging import RunLog
    from openlibr.storage.library import KnowledgeLibrary, LibraryGitError

    config = configured(tmp_path)
    agent = CliDrivingAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: agent)
    real = KnowledgeLibrary.finalizeIteration
    failed = {"once": False}
    observedRetry = {}

    def flaky(self, finalize):
        if not failed["once"]:
            failed["once"] = True
            raise LibraryGitError("simulated git failure")
        snapshot = RunLog.readSnapshot(config.getPath("state"))
        observedRetry["committing"] = {
            "status": snapshot["status"],
            "phase": snapshot["current"]["processingStage"],
            "activity": snapshot["activity"],
            "action": snapshot["action"],
        }
        return real(self, finalize)

    monkeypatch.setattr(KnowledgeLibrary, "finalizeIteration", flaky)
    assert main(["--config", str(config.configFile), "add", "raw material"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "simulated git failure" in captured.err
    state = json.loads(config.getPath("state").read_text())
    assert state["checkpoint"]["finalize"] is not None
    snapshot = RunLog.readSnapshot(config.getPath("state"))
    assert snapshot["status"] == "failed"
    assert snapshot["activity"] == "edit_facts"
    assert snapshot["action"] == "edit_description"
    assert snapshot["current"] == {"processingStage": "committing_knowledge"}
    assert snapshot["progress"]["checkedFactCount"] == 1
    library = config.getPath("library")
    assert _commitCount(library) == 0
    assert all((library / name).is_file() for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl"))

    def must_not_build(*args, **kwargs):
        raise AssertionError("retry must not start another business Agent")

    realSetCheckpoint = RunLog.setCheckpoint
    def captureMarker(self, checkpoint, **kwargs):
        if isinstance(checkpoint, dict) and (checkpoint.get("commit") or {}).get("committed") is True:
            snapshot = RunLog.readSnapshot(self.stateFile)
            observedRetry["confirming"] = {
                "status": snapshot["status"],
                "phase": snapshot["current"]["processingStage"],
                "activity": snapshot["activity"],
                "action": snapshot["action"],
            }
        return realSetCheckpoint(self, checkpoint, **kwargs)
    monkeypatch.setattr(RunLog, "setCheckpoint", captureMarker)
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", must_not_build)
    assert main(["--config", str(config.configFile), "add", "raw material"]) == 0
    capsys.readouterr()
    assert observedRetry["committing"] == {
        "status": "finalizing", "phase": "committing_knowledge",
        "activity": "edit_facts", "action": "edit_description",
    }
    assert observedRetry["confirming"] == {
        "status": "finalizing", "phase": "confirming_commit",
        "activity": "edit_facts", "action": "edit_description",
    }
    assert _commitCount(library) == 1
    assert _gitStatus(library) == ""
    assert not config.getPath("state").exists()


@pytest.mark.e2e
@pytest.mark.fake_model
def test_crash_after_commit_before_checkpoint_cleanup_does_not_duplicate_version(
    tmp_path, monkeypatch, capsys,
):
    from openlibr.logging import RunLog
    from openlibr.workflows.controller import WorkflowController

    config = configured(tmp_path)
    agent = CliDrivingAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: agent)

    def crashAfterCommit(self, marker):
        raise OSError("simulated crash after commit")

    monkeypatch.setattr(WorkflowController, "recordCommit", crashAfterCommit)
    assert main(["--config", str(config.configFile), "add", "raw material"]) == 1
    capsys.readouterr()
    state = json.loads(config.getPath("state").read_text())
    assert state["checkpoint"]["finalize"] is not None
    assert "committed" not in (state["checkpoint"].get("commit") or {})
    snapshot = RunLog.readSnapshot(config.getPath("state"))
    assert snapshot["status"] == "failed"
    assert snapshot["activity"] == "edit_facts"
    assert snapshot["action"] == "edit_description"
    assert snapshot["current"] == {"processingStage": "confirming_commit"}
    assert snapshot["progress"]["checkedFactCount"] == 1
    library = config.getPath("library")
    assert _commitCount(library) == 1
    assert _gitStatus(library) == ""

    def must_not_build(*args, **kwargs):
        raise AssertionError("committed retry must not run business work")

    monkeypatch.setattr("openlibr.assembly.workflow.Agent", must_not_build)
    assert main(["--config", str(config.configFile), "add", "raw material"]) == 0
    capsys.readouterr()
    assert _commitCount(library) == 1
    assert not config.getPath("state").exists()


def test_ask_chat_and_different_add_do_not_overwrite_an_unfinished_checkpoint(
    tmp_path, monkeypatch, capsys,
):
    config = configured(tmp_path)
    failing = CliDrivingAgent(tmp_path / "work", failAtFirstCompletion=True)
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: failing)
    assert main(["--config", str(config.configFile), "add", "raw material"]) == 1
    capsys.readouterr()
    state = config.getPath("state")
    before = state.read_bytes()

    def must_not_build(*args, **kwargs):
        raise AssertionError("conflicting request must not start an Agent")

    monkeypatch.setattr("openlibr.assembly.workflow.Agent", must_not_build)
    assert main(["--config", str(config.configFile), "ask", "what applies?"]) == 1
    assert "unfinished workflow checkpoint" in capsys.readouterr().err
    assert state.read_bytes() == before

    assert main(["--config", str(config.configFile), "chat", "--message", "hello"]) == 1
    assert "unfinished workflow checkpoint" in capsys.readouterr().err
    assert state.read_bytes() == before

    assert main(["--config", str(config.configFile), "add", "different material"]) == 1
    assert "unfinished workflow checkpoint" in capsys.readouterr().err
    assert state.read_bytes() == before
    assert not (config.getPath("library") / "fact.jsonl").exists() or (
        failing.factualId in (config.getPath("library") / "fact.jsonl").read_text()
    )


class NoChangeMergeAgent(CliDrivingAgent):
    def run(self, context, message):
        environment = self._begin(context, message)
        while True:
            fetched = subprocess.run(
                [sys.executable, "-m", "openlibr", "task", "--get"],
                env=environment, capture_output=True, text=True, timeout=20,
            )
            assert fetched.returncode == 0, fetched.stderr
            text = fetched.stdout
            if "当前状态工作完成" in text or "任务完成" in text:
                return AgentResult("succeeded")
            task = yaml.safe_load(text)["任务"]
            action, item = task["action"], task.get("item")
            if action == "tag_fact":
                payload = {"expId": item, "connect": []}
            elif action == "judge_current":
                payload = {"questionTags": []}
            elif action == "reorganize_tags":
                payload = {"noChange": True}
            elif action == "edit_derived":
                payload = {}
            else:
                payload = {"changes": []}
            submitted = subprocess.run(
                [sys.executable, "-m", "openlibr", "task", "--set", json.dumps(payload)],
                env=environment, capture_output=True, text=True, timeout=20,
            )
            assert submitted.returncode == 0, (action, submitted.stderr, submitted.stdout)


@pytest.mark.e2e
@pytest.mark.fake_model
def test_successful_iteration_without_jsonl_change_makes_no_empty_commit(
    tmp_path, monkeypatch, capsys,
):
    from openlibr.storage.library import KnowledgeLibrary

    config = configured(tmp_path)
    library = KnowledgeLibrary(config.getPath("library"))
    library.graph.createExperienceBuilder().createFactual("factual-1", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "T", "cue": "C", "conclusion": "X"})
    library.save()
    library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "baseline",
    })
    before = library.contents()
    assert _commitCount(library.root) == 1

    agent = NoChangeMergeAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: agent)
    assert main(["--config", str(config.configFile), "add", "--merge", "factual-1"]) == 0
    assert yaml.safe_load(capsys.readouterr().out)["status"] == "succeeded"
    assert _commitCount(library.root) == 1
    assert KnowledgeLibrary(library.root).contents() == before
    assert not config.getPath("state").exists()


@pytest.mark.e2e
@pytest.mark.fake_model
def test_library_is_reloaded_after_the_writer_lock_before_base_version(tmp_path, monkeypatch, capsys):
    from contextlib import contextmanager
    from openlibr.storage.library import KnowledgeLibrary

    config = configured(tmp_path)
    library = KnowledgeLibrary(config.getPath("library"))
    library.graph.createExperienceBuilder().createFactual("factual-1", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "T", "cue": "C", "conclusion": "X"})
    library.save()
    library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "baseline",
    })
    originalLock = KnowledgeLibrary.lock

    @contextmanager
    def competingCommitBeforeLock(self):
        other = KnowledgeLibrary(self.root)
        other.graph.createExperienceBuilder().createFactual("factual-2", {
            "environment": [], "background": "b", "process": "p", "results": [],
        }, {"title": "T2", "cue": "C2", "conclusion": "X2"})
        other.save()
        other.finalizeIteration({
            "baseVersion": other.version(),
            "snapshot": other.serialize(),
            "message": "other config iteration",
        })
        with originalLock(self) as value:
            yield value

    monkeypatch.setattr(KnowledgeLibrary, "lock", competingCommitBeforeLock)
    agent = NoChangeMergeAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.assembly.workflow.Agent", lambda *args, **kwargs: agent)
    assert main(["--config", str(config.configFile), "add", "--merge", "factual-1"]) == 0
    assert yaml.safe_load(capsys.readouterr().out)["status"] == "succeeded"
    assert _commitCount(library.root) == 2
    loaded = [
        json.loads(line) for line in (library.root / "fact.jsonl").read_text().splitlines()
    ]
    ids = {next(iter(record)) for record in loaded}
    assert ids == {"factual-1", "factual-2"}


def _host_database(tmp_path):
    return tmp_path / "sessions" / "opencode.db"


def _split_host_resources(tmp_path):
    config = Config.load(tmp_path / "host" / "config.json")
    config.update({
        "paths": {
            "library": "../knowledge",
            "state": "../state.json",
            "logs": "../logs",
        },
    })
    config.save()
    writeAgentConfig(tmp_path, options={"database": str(_host_database(tmp_path))})
    return config


@pytest.mark.parametrize("resource", ["state", "logs", "database", "config"])
def test_material_and_mounts_cannot_cover_non_material_host_resources(tmp_path, resource):
    from openlibr.pipeline import validateWorkflowResources

    config = _split_host_resources(tmp_path)
    material = tmp_path / "material"
    material.mkdir()
    if resource == "state":
        config.update({"paths": {"state": str(material / "state.json")}})
    elif resource == "logs":
        config.update({"paths": {"logs": str(material / "logs")}})
    elif resource == "database":
        writeAgentConfig(
            tmp_path, options={"database": str(material / "session.db")},
        )
    else:
        material = config.configFile.parent
    with pytest.raises(ValueError, match="protected resource"):
        validateWorkflowResources(
            config, [material], config.getPath("library"),
        )


def test_native_session_database_can_mount_its_own_dedicated_directory(tmp_path):
    from dataclasses import replace

    from openlibr.assembly.protection import ProtectedResources
    from openlibr.agent import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )

    config = _split_host_resources(tmp_path)
    library = config.getPath("library")
    roots = ProtectedResources(
        configFile=config.configFile,
        statePath=config.getPath("state"),
        logsPath=config.getPath("logs"),
        artifactPath=config.getPath("artifacts"),
        agentConfig=AgentConfig.loadFrom(
            AgentConfig.adapterDirectory(),
            implementations=HarnessProducts.mapping(),
        ),
    ).roots(library)
    policy = replace(
        environmentPolicyFromConfig(config), protected_roots=roots,
        workspace_access="read-only",
    )
    work = tmp_path / "work"
    work.mkdir()
    try:
        manager = ExecutionEnvironment(configForPolicy(policy, workspace=work), EnvironmentRequirements(
            workDirectory=work, executable=sys.executable,
            statePaths={"database": _host_database(tmp_path)},
        ))
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with manager.open():
        pass


def test_real_sandbox_hides_config_state_and_logs_while_keeping_native_session(
    tmp_path,
):
    from dataclasses import replace

    from openlibr.assembly.protection import ProtectedResources
    from openlibr.agent import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )
    from openlibr.agent import ProcessRunner

    config = _split_host_resources(tmp_path)
    for name in ("state", "logs"):
        path = config.getPath(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        if name == "logs":
            path.mkdir(exist_ok=True)
        else:
            path.write_text("{}", encoding="utf-8")
    library = config.getPath("library")
    roots = ProtectedResources(
        configFile=config.configFile,
        statePath=config.getPath("state"),
        logsPath=config.getPath("logs"),
        artifactPath=config.getPath("artifacts"),
        agentConfig=AgentConfig.loadFrom(
            AgentConfig.adapterDirectory(),
            implementations=HarnessProducts.mapping(),
        ),
    ).roots(library)
    work = tmp_path / "work"
    work.mkdir()
    policy = replace(
        environmentPolicyFromConfig(config), protected_roots=roots,
        workspace_access="read-only",
    )
    try:
        manager = ExecutionEnvironment(configForPolicy(policy, workspace=work), EnvironmentRequirements(
            workDirectory=work, executable=sys.executable,
            readOnlyPaths=(Path(sys.base_prefix) / "lib", Path(sys.prefix) / "lib"),
            statePaths={"database": _host_database(tmp_path)},
        ))
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    code = f'''
import json, pathlib
paths = {{
    "config": {str(config.configFile)!r},
    "state": {str(config.getPath("state"))!r},
    "logs": {str(config.getPath("logs"))!r},
    "library": {str(library)!r},
}}
print(json.dumps({{name: pathlib.Path(path).exists() for name, path in paths.items()}}))
'''
    with manager.open() as scope:
        execution = ProcessRunner().run(
            [sys.executable, "-c", code], cwd=scope.workDirectory,
            environment=scope.environment(), input="", timeout=10,
            runEnvironment=scope,
        )
    assert execution.status == "exited" and execution.returncode == 0, execution.stderr
    assert json.loads(execution.stdout) == {
        "config": False, "state": False, "logs": False, "library": False,
    }


def test_cli_rejects_symlinked_material_without_reading_it(tmp_path, monkeypatch, capsys):
    config = configured(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("host secret")
    linked = tmp_path / "linked-materials"
    linked.symlink_to(outside)

    def must_not_build(*args, **kwargs):
        raise AssertionError("symlinked material must be rejected before the Agent starts")

    monkeypatch.setattr("openlibr.assembly.workflow.Agent", must_not_build)
    assert main([
        "--config", str(config.configFile), "add", "raw", str(linked),
    ]) == 1
    assert "symbolic link" in capsys.readouterr().err
    assert not config.getPath("state").exists()


def test_native_opencode_config_stays_readable_only_at_its_exact_path(tmp_path):
    from dataclasses import replace

    from openlibr.assembly.protection import ProtectedResources
    from openlibr.agent import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )

    config = _split_host_resources(tmp_path)
    native = tmp_path / "native.jsonc"
    native.write_text("{}", encoding="utf-8")
    writeAgentConfig(
        tmp_path, config_file=native,
        options={"database": str(_host_database(tmp_path))},
    )
    roots = ProtectedResources(
        configFile=config.configFile,
        statePath=config.getPath("state"),
        logsPath=config.getPath("logs"),
        artifactPath=config.getPath("artifacts"),
        agentConfig=AgentConfig.loadFrom(
            AgentConfig.adapterDirectory(),
            implementations=HarnessProducts.mapping(),
        ),
    ).roots(
        config.getPath("library"),
    )
    policy = replace(
        environmentPolicyFromConfig(config), protected_roots=roots,
        workspace_access="read-only",
    )
    work = tmp_path / "work"
    work.mkdir()
    try:
        manager = ExecutionEnvironment(configForPolicy(policy, workspace=work), EnvironmentRequirements(
            workDirectory=work, executable=sys.executable,
            readOnlyPaths=(native,),
            statePaths={"database": _host_database(tmp_path)},
        ))
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with manager.open():
        pass

    parentManager = ExecutionEnvironment(configForPolicy(policy, workspace=work), EnvironmentRequirements(
        workDirectory=work, executable=sys.executable,
        readOnlyPaths=(native.parent,),
        statePaths={"database": _host_database(tmp_path)},
    ))
    with pytest.raises(ValueError, match="Declared resource"):
        with parentManager.open():
            pass
