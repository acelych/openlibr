"""Native add/ask through the public CLI over a real sandbox and Git library.

The model is a deterministic local OpenAI-compatible stub, not a real model, and
its semantic choices are scripted. Everything around it is real: ``main``,
the Native HTTP worker, ``run_command``, the bubblewrap sandbox, the
``python -m openlibr`` task/seek CLI, the knowledge library and its Git commit.

The first ``add`` is cut by a real HTTP 500 after ``prepare_input`` has been
consumed. The retry must resume the durable checkpoint at ``tag_fact`` without
re-entering the consumed submission or creating a second fact. The answer is a
single conditional observation, not a general deploy rule.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shutil
import subprocess
from threading import Thread

import pytest
import yaml

from openlibr import Config
from openlibr.agent import AgentConfig
from openlibr.agent.harness.entry import NativeHarness
from openlibr.cli.main import main
from openlibr.core.derived import DerivedExperience
from openlibr.core.factual import FactualExperience
from openlibr.pipeline import createWorkflowAgent
from openlibr.storage.library import KnowledgeLibrary


pytestmark = pytest.mark.skipif(
    shutil.which("bwrap") is None, reason="bwrap unavailable",
)

ADD_TEXT = (
    "Ops rollout log 2026-11-18: the deploy pipeline started at 02:00 UTC "
    "and completed at 02:14 UTC after the nightly database backup."
)
OBSERVATION = (
    "the deploy pipeline started at 02:00 UTC and completed at 02:14 UTC "
    "after the nightly database backup"
)
SOURCE = "ops-rollout.log:2026-11-18"
FACT_TITLE = "Nightly deploy starts after the database backup"
FACT_CUE = "Production deploy timing: 02:00 UTC start after the nightly backup"
FACT_CONCLUSION = (
    "In the recorded 2026-11-18 rollout, the deploy pipeline started at "
    "02:00 UTC and completed at 02:14 UTC after the nightly database backup."
)
DERIVED_TITLE = "Backup precedes deploy"
DERIVED_CUE = "A possible dependency between the nightly backup and the deploy start."
DERIVED_CONCLUSION = "Conditional on the recorded rollout."
DERIVED_DESC = (
    "The recorded rollout is consistent with the deploy waiting for the "
    "backup, but one observation does not prove causality."
)
LIMITATION = (
    "This applies only under the recorded nightly maintenance conditions; "
    "no broader schedule was observed."
)
TAG_NAME = "deploy-schedule"
QUESTION = "When does the deploy pipeline run in production?"
ADD_ACTIONS = [
    "prepare_input", "tag_fact", "judge_current", "reorganize_tags",
    "edit_derived", "tag_derived", "tag_facts", "edit_description",
]


class _ModelServer:
    """A deterministic local model that drives actual Native tool calls."""

    FAILURE = object()

    def __init__(self, responder=None) -> None:
        self.responder = responder
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/models":
                    self._reply({"data": [{"id": "stub/model"}]})
                else:
                    self._reply({"error": "unknown route"}, status=404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                reply = owner.reply(body.get("messages", []))
                if reply is _ModelServer.FAILURE:
                    self._reply({"error": "injected model failure"}, status=500)
                else:
                    self._reply(reply)

            def _reply(self, value, status=200):
                content = json.dumps(value).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def reply(self, messages: list[dict]) -> dict:
        if self.responder is None:
            return _ModelServer.text("")
        return self.responder(messages)

    @staticmethod
    def tool(identifier: str, argv: list[str]) -> dict:
        return {
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant", "content": None,
                    "tool_calls": [{
                        "id": identifier, "type": "function",
                        "function": {
                            "name": "run_command",
                            "arguments": json.dumps({"argv": argv, "input": ""}),
                        },
                    }],
                },
            }],
        }

    @staticmethod
    def text(content: str) -> dict:
        return {
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }],
        }


def _cli(*args: str) -> list[str]:
    return ["python", "-m", "openlibr", *args]


class _ModelDriver:
    """Scripted semantic choices over the real task/seek CLI.

    The driver decides what to record and which observation answers the
    question, but every id, title and cue in the final reference is read back
    from real CLI output. ``failAfter`` injects one real HTTP 500 after that
    many consumed submissions, so the retry must resume the checkpoint.
    """

    def __init__(self, *, failAfter: int | None = None) -> None:
        self.failAfter = failAfter
        self.fail = False
        self.injected = 0
        self.submissions = 0
        self.actions: list[str] = []
        self.errors: list[str] = []
        self.materialText: str | None = None
        self.questionText: str | None = None
        self.factId: str | None = None
        self.selected: dict | None = None
        self.experience: dict | None = None
        self.reference: dict | None = None
        self.answer: dict | None = None
        self.tagNames: list[str] = []

    def __call__(self, messages: list[dict]) -> dict:
        self._remember(messages)
        if self.fail:
            self.fail = False
            self.injected += 1
            return _ModelServer.FAILURE
        result = self._lastTool(messages)
        if result is None:
            return self._getTask()
        if result.get("returncode") != 0:
            self.errors.append(result.get("stderr") or "sandbox command failed")
            return _ModelServer.text("command failed")
        stdout = result.get("stdout") or ""
        if "当前状态工作完成" in stdout or "任务完成" in stdout:
            return _ModelServer.text("state done")
        document = self._document(stdout)
        if isinstance(document, dict) and isinstance(document.get("任务"), dict):
            return self._task(document["任务"])
        if isinstance(document, dict) and document.get("kind") == "tags":
            return self._tagList(document)
        if isinstance(document, dict) and document.get("kind") == "tag":
            return self._tag(document)
        if isinstance(document, dict) and document.get("kind") == "experience":
            return self._experience(document)
        if isinstance(document, dict) and "回执" in document:
            return self._getTask()
        self.errors.append(f"unexpected CLI output: {stdout[:200]!r}")
        return _ModelServer.text("done")

    def _task(self, task: dict) -> dict:
        action = task["action"]
        self.actions.append(action)
        if action == "compose_answer":
            if self.questionText is None:
                self.errors.append("missing original question")
            return _ModelServer.tool("seek-tags", _cli("seek", "--tag"))
        return self._submit(self._payload(task))

    def _tagList(self, document: dict) -> dict:
        self.tagNames = [
            tag["name"] for tag in document.get("tags") or []
            if isinstance(tag, dict) and isinstance(tag.get("name"), str)
        ]
        if TAG_NAME not in self.tagNames:
            self.errors.append(
                f"seek --tag did not list {TAG_NAME!r}: {self.tagNames}"
            )
            return _ModelServer.text("missing tag")
        return _ModelServer.tool("seek-tag", _cli("seek", "--tag", TAG_NAME))

    def _tag(self, document: dict) -> dict:
        matches = [
            item for item in document.get("experiences") or []
            if isinstance(item, dict)
            and isinstance(item.get("cue"), str)
            and "02:00 UTC" in item["cue"]
        ]
        if len(matches) != 1:
            self.errors.append(
                "seek --tag did not return exactly one deploy-timing "
                f"experience: {document.get('experiences')}"
            )
            return _ModelServer.text("missing experience")
        self.selected = matches[0]
        return _ModelServer.tool("seek-exp", _cli("seek", "--exp", matches[0]["id"]))

    def _experience(self, document: dict) -> dict:
        experience = document.get("experience") or {}
        self.experience = experience
        contents = [
            reference.get("content")
            for _, references in (experience.get("facts") or {}).get("results") or []
            for reference in references
            if isinstance(reference, dict)
        ]
        observed = next(
            (
                content for content in contents
                if isinstance(content, str) and OBSERVATION in content
            ),
            None,
        )
        if observed is None:
            self.errors.append("seek --exp did not return the original observation")
            return _ModelServer.text("observation missing")
        self.reference = {key: experience[key] for key in ("id", "title", "cue")}
        self.answer = {
            "abstract": (
                f"For {self.questionText!r}, the recorded production rollout "
                f"shows: {observed} {LIMITATION}"
            ),
            "reference": [self.reference],
        }
        return self._submit(self.answer)

    def _payload(self, task: dict) -> dict:
        action = task["action"]
        if action == "prepare_input":
            if self.materialText is None:
                self.errors.append("missing original text")
            return {"facts": [{
                "title": FACT_TITLE,
                "cue": FACT_CUE,
                "conclusion": FACT_CONCLUSION,
                "facts": {
                    "environment": ["production", "nightly maintenance window"],
                    "background": "Recorded production deploy timing.",
                    "process": "Read the supplied rollout log entry.",
                    "results": [[OBSERVATION, [{
                        "source": SOURCE,
                        "content": self.materialText or "",
                    }]]],
                },
            }]}
        if action == "tag_fact":
            self.factId = task["item"]
            return {"expId": task["item"], "connect": [{
                "tag": TAG_NAME,
                "relation": "Primary",
                "reason": "The fact records the production deploy schedule.",
            }]}
        if action == "judge_current":
            return {"questionTags": []}
        if action == "reorganize_tags":
            return {"noChange": True}
        if action == "edit_derived":
            return {"create": [{
                "title": DERIVED_TITLE,
                "cue": DERIVED_CUE,
                "conclusion": DERIVED_CONCLUSION,
                "desc": DERIVED_DESC,
            }]}
        if action in {"tag_derived", "tag_facts"}:
            return {"changes": []}
        if action == "edit_description":
            return {"changes": []}
        raise AssertionError(f"Unexpected action: {action}")

    def _submit(self, payload: dict) -> dict:
        self.submissions += 1
        if self.failAfter is not None and self.submissions == self.failAfter:
            self.fail = True
        return _ModelServer.tool(
            "task-set",
            _cli("task", "--set", json.dumps(payload, ensure_ascii=False)),
        )

    def _getTask(self) -> dict:
        return _ModelServer.tool("task-get", _cli("task", "--get"))

    def _remember(self, messages: list[dict]) -> None:
        text = self._section(messages, "Original text")
        if text is not None:
            self.materialText = text
        question = self._section(messages, "Original question")
        if question is not None:
            self.questionText = question

    @staticmethod
    def _section(messages: list[dict], heading: str) -> str | None:
        marker = f"### {heading}\n\n"
        terminators = ("\n\n### ", "\nKnowledge library content")
        for message in messages:
            if message.get("role") != "user":
                continue
            content = message.get("content")
            if not isinstance(content, str):
                continue
            start = content.find(marker)
            if start == -1:
                continue
            start += len(marker)
            ends = [
                position for position in (
                    content.find(terminator, start)
                    for terminator in terminators
                )
                if position != -1
            ]
            end = min(ends) if ends else len(content)
            value = content[start:end].strip()
            if value:
                return value
        return None

    @staticmethod
    def _lastTool(messages: list[dict]):
        for message in reversed(messages):
            if message.get("role") != "tool":
                continue
            try:
                return json.loads(message.get("content") or "{}")
            except (TypeError, ValueError):
                return None
        return None

    @staticmethod
    def _document(stdout: str):
        try:
            return yaml.safe_load(stdout)
        except yaml.YAMLError:
            return None


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def _writeAgentConfig(model: _ModelServer) -> None:
    AgentConfig.createFrom(
        AgentConfig.adapterDirectory(),
        {"provider_config": {"native": {
            "gateway": model.url,
            "api_key": "stub-key",
            "models": [{"name": "stub/model"}],
        }}},
        impl=NativeHarness,
    )


def _workflowConfig(tmp_path, library, work):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "harness": "native",
        "model": "stub/model",
        "paths": {
            "library": str(library),
            "workspace": str(work),
            "temporary": str(tmp_path / "tmp"),
            "artifacts": str(tmp_path / "artifacts"),
            "logs": str(tmp_path / "logs"),
            "state": str(tmp_path / "state.json"),
        },
    })
    return config


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
    )


def _commitCount(root: Path) -> int:
    value = _git(root, "rev-list", "--count", "HEAD").stdout.strip()
    return int(value) if value else 0


def _gitStatus(root: Path) -> str:
    return _git(root, "status", "--porcelain").stdout


def _committedFiles(root: Path) -> list[str]:
    return _git(root, "show", "--pretty=format:", "--name-only", "HEAD").stdout.split()


@pytest.mark.e2e
@pytest.mark.fake_model
def test_failed_add_resumes_once_then_ask_references_the_recorded_fact(
    tmp_path, capsys,
):
    work = tmp_path / "work"
    work.mkdir()
    library = tmp_path / "library"
    library.mkdir()
    failing = _ModelDriver(failAfter=1)
    with _ModelServer(failing) as model:
        _writeAgentConfig(model)
        config = _workflowConfig(tmp_path, library, work)
        config.save()

        assert main(["--config", str(config.configFile), "add", ADD_TEXT]) == 1
        failed = capsys.readouterr()
        assert failed.out == ""
        assert "活动 initialize_experience" in failed.err
        assert "阶段 tag_fact" in failed.err
        assert "HTTP 500" in failed.err
        assert "请检查模型服务状态" in failed.err
        assert "injected model failure" not in failed.err
        assert failing.errors == []
        assert failing.injected == 1
        assert failing.actions == ["prepare_input"]

        stateFile = config.getPath("state")
        assert stateFile.exists()
        state = json.loads(stateFile.read_text(encoding="utf-8"))
        assert state["status"] == "failed"
        checkpoint = state["checkpoint"]
        assert list(checkpoint["controller"]["completedActions"].values()) == [
            "prepare_input",
        ]
        checkpointGraph = KnowledgeLibrary.parseContents(checkpoint["knowledge"])
        checkpointFacts = [
            experience for experience in checkpointGraph.getExperiences()
            if isinstance(experience, FactualExperience)
        ]
        assert len(checkpointFacts) == 1
        firstFactId = checkpointFacts[0].id
        assert re.fullmatch(r"exp-[0-9a-f]{8}", firstFactId)
        assert checkpointFacts[0].title == FACT_TITLE
        assert _commitCount(library) == 0

        retry = _ModelDriver()
        model.responder = retry
        assert main(["--config", str(config.configFile), "add", ADD_TEXT]) == 0
        retried = yaml.safe_load(capsys.readouterr().out)
        assert retried["status"] == "succeeded"
        assert retry.errors == []
        assert retry.materialText == ADD_TEXT
        assert retry.factId == firstFactId
        assert failing.actions + retry.actions == ADD_ACTIONS

        assert _commitCount(library) == 1
        assert _gitStatus(library) == ""
        assert sorted(_committedFiles(library)) == [
            "deriv.jsonl", "fact.jsonl", "tag.jsonl",
        ]

        snapshot = KnowledgeLibrary(library)
        experience = snapshot.graph.getExperience(firstFactId)
        assert isinstance(experience, FactualExperience)
        assert experience.title == FACT_TITLE
        assert experience.cue == FACT_CUE
        assert experience.environment == [
            "production", "nightly maintenance window",
        ]
        assert experience.background and experience.process
        assert TAG_NAME in {
            association.tag.name for association in experience.tagAssociations
        }
        observed = [
            (statement, reference)
            for statement, references in experience.results
            for reference in references
        ]
        assert any(statement == OBSERVATION for statement, _ in observed)
        assert any(
            reference["source"] == SOURCE and reference["content"] == ADD_TEXT
            for _, reference in observed
        )
        derived = [
            item for item in snapshot.graph.getExperiences()
            if isinstance(item, DerivedExperience)
        ]
        assert len(derived) == 1
        assert derived[0].title == DERIVED_TITLE
        assert derived[0].conclusion == DERIVED_CONCLUSION
        assert "one observation does not prove causality" in derived[0].desc

        beforeAsk = {
            name: (library / name).read_bytes()
            for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
        }
        asker = _ModelDriver()
        model.responder = asker
        assert main(["--config", str(config.configFile), "ask", QUESTION]) == 0
        answer = yaml.safe_load(capsys.readouterr().out)
        assert asker.errors == []
        assert asker.questionText == QUESTION
        assert TAG_NAME in asker.tagNames
        assert asker.selected == {
            "id": firstFactId, "title": FACT_TITLE, "cue": FACT_CUE,
        }
        assert asker.reference == asker.selected
        assert asker.experience is not None
        assert asker.experience["facts"]["results"][0][1][0] == {
            "source": SOURCE, "content": ADD_TEXT,
        }
        assert answer == asker.answer
        assert answer["reference"] == [asker.reference]
        assert QUESTION in answer["abstract"]
        assert OBSERVATION in answer["abstract"]
        assert LIMITATION in answer["abstract"]

        assert _commitCount(library) == 1
        assert _gitStatus(library) == ""
        assert all(
            (library / name).read_bytes() == content
            for name, content in beforeAsk.items()
        )
        assert not stateFile.exists()


class ThirdPartyNative(NativeHarness):
    """A third-party adapter with public declarations but no built-in grant."""

    name = "native"
    staticMarker: Path
    seen: list = []

    @classmethod
    def prerequisitePaths(cls, cfg):
        cls.seen.append(cfg)
        return (
            ("static marker", cls.staticMarker),
            ("HTTP worker", NativeHarness.transportPath()),
        )


@pytest.mark.integration
def test_third_party_prerequisites_need_an_explicit_decision(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    library = tmp_path / "library"
    library.mkdir()
    tasks = tmp_path / "task"
    tasks.mkdir()
    marker = tmp_path / "static-marker.txt"
    marker.write_text("declaration only", encoding="utf-8")
    ThirdPartyNative.staticMarker = marker
    ThirdPartyNative.seen = []
    with _ModelServer() as model:
        AgentConfig.createFrom(
            AgentConfig.adapterDirectory(),
            {"provider_config": {"native": {
                "gateway": model.url,
                "api_key": "stub-key",
                "models": [{"name": "stub/model"}],
            }}},
            impl=ThirdPartyNative,
        )
        config = _workflowConfig(tmp_path, library, work)
        agent = createWorkflowAgent(
            config, work, taskDirectory=tasks, libraryRoot=library,
            implementations={"native": ThirdPartyNative},
        )
        try:
            declared = {path for path, _ in agent.cfg.env.paths}
        finally:
            agent.close()

    assert marker not in declared
    assert NativeHarness.transportPath() not in declared
    assert ThirdPartyNative.seen == []
