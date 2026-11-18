"""End-to-end workflow through main, loopback CLI, controller and storage."""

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
    AgentConfig, AgentContext, AgentResult, AgentRuntime,
    HarnessConfig, PathConfig,
)
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.cli.main import main


ROOT = Path(__file__).resolve().parents[2]


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def writeAgentConfig(tmp_path):
    directory = AgentConfig.adapterDirectory()
    AgentConfig(HarnessConfig(OpenCodeHarness)).saveTo(directory)
    return directory


def runtimeForPolicy(policy, workspace=None, environment=None):
    """Build the AgentRuntime an ExecutionEnvironment needs around a policy."""
    base = Path(policy.temp_root).parent
    work = Path(workspace) if workspace is not None else base
    return AgentRuntime(
        PathConfig(work, base / "adapter"), environment or {}, policy,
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


def configured(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": "library"}})
    config.save()
    writeAgentConfig(tmp_path)
    return config


def stageOf(startup):
    match = re.search(
        r"Backend stage: activity=([^,]+), action=(\w+)", startup,
    )
    assert match is not None
    return match.group(1), match.group(2)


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
    assert _commitCount(library) == 1
    assert _gitStatus(library) == ""
    assert subprocess.run(
        ["git", "-C", str(library), "status", "--porcelain"],
        capture_output=True, text=True,
    ).stdout == ""
    committed = subprocess.run(
        ["git", "-C", str(library), "show", "--pretty=format:", "--name-only", "HEAD"],
        capture_output=True, text=True,
    ).stdout.split()
    assert sorted(committed) == ["deriv.jsonl", "fact.jsonl", "tag.jsonl"]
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
    assert _commitCount(library) == 1
    assert _gitStatus(library) == ""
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


@pytest.mark.e2e
@pytest.mark.fake_model
def test_real_sandbox_cli_completes_ask_over_loopback(tmp_path, monkeypatch, capsys):
    from openlibr.core import RelationType, Tag, TagAssociation
    from openlibr.agent import (
        EnvironmentRequirements, EnvironmentUnavailable, ExecutionEnvironment,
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
            config = runtimeForPolicy(captured["policy"], workspace=captured["work"])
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
                        cwd=scope.work_directory, environment=scope.environment(environment),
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
            [sys.executable, "-c", code], cwd=scope.work_directory,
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
