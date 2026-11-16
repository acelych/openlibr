"""First startup shows help and initializes configuration; chat consumes it."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
from threading import Thread
from types import SimpleNamespace
import shutil
import sys

import pytest
import yaml

from openlibr.agent import (
    AgentConfig,
    AgentConfigBuilder,
    AgentResult,
    EnvironmentPolicy,
    ProcessExecution,
    ProcessRunner,
)
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness
from openlibr.assembly.harness import AgentProvider, HarnessProducts
from openlibr import Config
from openlibr.cli.main import main


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def writeAgentConfig(
    tmp_path, *, harness=OpenCodeHarness, executable=None,
    provider=None, options=None, environment=None, configFile=None,
    policy=None,
):
    directory = AgentConfig.adapterDirectory()
    builder = AgentConfigBuilder()
    builder.paths.workspace(tmp_path / "work")
    builder.paths.adapter(directory)
    builder.exec.policy(
        policy if policy is not None
        else EnvironmentPolicy(mode="host", inherit_home=True)
    )
    builder.harness(harness)
    if executable is not None:
        builder.harness.executable(str(executable))
    if provider is not None:
        builder.harness.provider(AgentProvider.parse(provider))
    if configFile is not None:
        builder.harness.config_file(str(configFile))
    if options is not None:
        builder.harness.options = options
    if environment is not None:
        builder.harness.environment.update(environment)
    config = builder.build()
    config.saveTo(directory)
    return directory


def test_entry_point_initializes_default_user_config(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert main([]) == 0
    path = tmp_path / ".config" / "openlibr" / "config.json"
    captured = capsys.readouterr()
    from pyfiglet import figlet_format

    assert captured.out.startswith(figlet_format("OpenLibr", font="small").rstrip())
    assert "\nusage: openlibr" in captured.out
    assert "fact-first experience library" in captured.out
    assert f"Configuration: {path}" in captured.out
    assert 'openlibr add "' in captured.out
    assert "\\n" not in captured.out
    assert captured.err == ""
    assert path.is_file()


def test_entry_point_shows_selected_configuration(capsys, tmp_path):
    path = tmp_path / "custom" / "config.json"
    assert main(["--config", str(path)]) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("usage: openlibr")
    assert f"Configuration: {path}" in captured.out
    assert captured.err == ""
    assert json.loads(path.read_text()) == Config.defaults()


def test_config_command_uses_selected_file(capsys, tmp_path):
    path = tmp_path / "custom" / "config.json"
    assert main(["--config", str(path), "config"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("configFile: ")
    result = yaml.safe_load(output)
    assert result["configFile"] == str(path)
    assert json.loads(path.read_text()) == Config.defaults()


def test_bad_config_returns_error_without_overwriting(capsys, tmp_path):
    path = tmp_path / "config.json"
    path.write_text("broken")
    assert main(["--config", str(path), "config"]) == 1
    assert "Invalid OpenLibr configuration" in capsys.readouterr().err
    assert path.read_text() == "broken"


@pytest.mark.parametrize("legacy", [
    {"harnesses": {"opencode": {"executable": "opencode"}}},
    {"paths": {"opencodeDatabase": "sessions/opencode.db"}},
])
def test_legacy_agent_config_is_rejected_with_a_migration_hint(
    capsys, tmp_path, legacy,
):
    path = tmp_path / "config.json"
    original = json.dumps({"paths": {"library": "library"}, **legacy})
    path.write_text(original)
    assert main(["--config", str(path), "config"]) == 1
    error = capsys.readouterr().err
    assert "Agent-owned" in error
    assert str(AgentConfig.configPath()) in error
    assert "not rewritten automatically" in error
    assert path.read_text() == original


@pytest.mark.parametrize("removed", [["--timeout", "5"], ["--require-submission"]])
def test_chat_rejects_removed_arguments(capsys, tmp_path, removed):
    path = tmp_path / "config.json"
    assert main([
        "--config", str(path), "chat", "--message", "hello", *removed,
    ]) == 1
    error = capsys.readouterr().err
    assert "chat" in error and "未知参数" in error


def test_chat_consumes_shared_configuration_without_repeating_cli_settings(capsys, tmp_path, monkeypatch):
    native = tmp_path / "native.jsonc"
    native.write_text("{}")
    context = tmp_path / "always-on.txt"
    context.write_text("Configured always-on text")
    (tmp_path / "work").mkdir()
    (tmp_path / "db").mkdir()
    writeAgentConfig(
        tmp_path,
        executable=sys.executable,
        configFile=native,
        options={
            "agent": "openlibr",
            "promptMode": "append",
            "database": str((tmp_path / "db" / "history.db").resolve()),
        },
        environment={"OPENCODE_DISABLE_PROJECT_CONFIG": "true"},
    )
    config = Config.load(tmp_path / "config.json")
    config.update({
        "model": "custom/model",
        "paths": {"workDirectory": "work", "alwaysOn": "always-on.txt"},
    })
    config.save()
    seen = {}

    def start(self, command, **kwargs):
        if command[-1] == "--version":
            return ProcessExecution("exited", 0, stdout="1.19.4")
        if command[-1] == "models":
            return ProcessExecution(
                "exited", 0, stdout="custom/model\nopencode/default\n",
            )
        seen.update(kwargs)
        seen["command"] = command
        snapshot = json.loads(config.getPath("state").read_text())
        assert snapshot["status"] == "running"
        assert snapshot["activity"] == "chat"
        assert snapshot["action"] == "executing"
        overlay = json.loads(kwargs["environment"]["OPENCODE_CONFIG_CONTENT"])
        seen["contextFile"] = Path(overlay["instructions"][-1])
        seen["contextText"] = seen["contextFile"].read_text()
        Path(kwargs["environment"]["OPENCODE_DB"]).write_text("fake database")
        value = '{"type":"text","sessionID":"ses_config","part":{"text":"configured reply"}}\n'
        kwargs["onLine"](value)
        return ProcessExecution("exited", 0, stdout=value)

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="1.19.4"))
    monkeypatch.setattr(ProcessRunner, "run", start)
    monkeypatch.setattr(shutil, "which", lambda *a, **kw: sys.executable)
    assert main(["--config", str(config.configFile), "chat", "--message", "hello"]) == 0
    result = yaml.safe_load(capsys.readouterr().out)
    assert result["text"] == "configured reply"
    assert result["artifacts"]["database"] == str(tmp_path / "db" / "history.db")
    assert seen["cwd"] == tmp_path / "work"
    assert seen["environment"]["OPENCODE_CONFIG"] == str(native)
    assert seen["environment"]["OPENCODE_DISABLE_PROJECT_CONFIG"] == "true"
    overlay = json.loads(seen["environment"]["OPENCODE_CONFIG_CONTENT"])
    assert overlay["instructions"] == [str(seen["contextFile"])]
    assert seen["contextText"] == "Configured always-on text"
    assert not seen["contextFile"].exists()
    assert not config.getPath("state").exists()
    log = next(config.getPath("logs").glob("*.log"))
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert records[-1]["data"]["to"]["status"] == "succeeded"
    assert "Configured always-on text" not in log.read_text()
    assert "configured reply" not in log.read_text()


def test_chat_prompt_mode_replace_targets_agent_base_prompt(capsys, tmp_path, monkeypatch):
    native = tmp_path / "native.jsonc"
    native.write_text("{}")
    (tmp_path / "work").mkdir()
    writeAgentConfig(
        tmp_path,
        executable=sys.executable,
        configFile=native,
        options={"agent": "openlibr", "promptMode": "append"},
    )
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"workDirectory": "work"}})
    config.save()
    seen = {}

    def start(self, command, **kwargs):
        if command[-1] == "--version":
            return ProcessExecution("exited", 0, stdout="1.19.4")
        if command[-1] == "models":
            return ProcessExecution(
                "exited", 0, stdout="custom/model\nopencode/default\n",
            )
        seen.update(kwargs)
        seen["command"] = command
        value = '{"type":"text","sessionID":"ses_config","part":{"text":"reply"}}\n'
        kwargs["onLine"](value)
        return ProcessExecution("exited", 0, stdout=value)

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="1.19.4"))
    monkeypatch.setattr(ProcessRunner, "run", start)
    monkeypatch.setattr(shutil, "which", lambda *a, **kw: sys.executable)
    assert main([
        "--config", str(config.configFile), "chat",
        "--harness-option", "promptMode=replace", "--always-on", "Replace only", "--message", "hello",
    ]) == 0
    capsys.readouterr()
    overlay = json.loads(seen["environment"]["OPENCODE_CONFIG_CONTENT"])
    assert overlay["agents"]["openlibr"]["system"] == "Replace only"
    assert "instructions" not in overlay
    assert "--agent" in seen["command"]


@pytest.mark.parametrize("status,outcome", [
    ("succeeded", "succeeded"),
    ("failed", "failed"),
    ("cancelled", "cancelled"),
    ("unsupported", "failed"),
])
def test_chat_maps_agent_result_at_outer_run_boundary(tmp_path, monkeypatch, capsys, status, outcome):
    config = Config.load(tmp_path / "config.json")
    runInvocationIds = []

    class FakeAgent:
        def newContext(self):
            class Context:
                def setAlwaysOn(self, source, mode="replace"):
                    self.alwaysOn = (source, mode)

                def setProductSessionID(self, value):
                    self.productSessionID = value

            return Context()

        def run(self, context, message):
            state = json.loads(config.getPath("state").read_text())
            runInvocationIds.append(state["current"]["invocationId"])
            return AgentResult(
                status, text="private reply", error="private native error",
            )

    monkeypatch.setattr(
        "openlibr.cli.main.createAgent", lambda *args, **kwargs: FakeAgent(),
    )
    args = ["--config", str(config.configFile), "chat", "--message", "private prompt"]
    assert main(args) == (0 if outcome == "succeeded" else 1)
    captured = capsys.readouterr()
    if outcome == "succeeded":
        output = yaml.safe_load(captured.out)
        assert set(output) == {"status", "artifacts", "text", "error", "complete", "turns"}
        assert output["status"] == status
        assert output["artifacts"] == {}
        assert output["text"] == "private reply"
        assert output["error"] == "private native error"
        assert output["complete"] is True
        assert "submitted" not in output and "submission" not in output
        complete = True
    else:
        assert captured.out == ""
        assert captured.err
        complete = False
    assert not config.getPath("state").exists()
    log = next(config.getPath("logs").glob("*.log"))
    records = [json.loads(line) for line in log.read_text().splitlines()]
    final = records[-1]
    assert final["event"] == "run_finished"
    assert runInvocationIds and final["data"]["current"]["invocationId"] == runInvocationIds[0]
    assert final["data"]["to"]["status"] == outcome
    assert final["data"]["current"]["complete"] == complete
    assert "submitted" not in final["data"]["current"]
    assert any(line["owner"] == "openlibr.cli.main" for line in records)
    for private in ("private prompt", "private reply", "private native error", "private stderr"):
        assert private not in log.read_text()


def test_chat_maps_session_and_always_on_sources_to_the_context(
    capsys, tmp_path, monkeypatch,
):
    config = Config.load(tmp_path / "config.json")
    source = tmp_path / "instructions.md"
    source.write_text("file instructions")
    seen = []

    class Context:
        def __init__(self):
            self.alwaysOn = []
            self.alwaysOnText = []
            self.productSessionID = None

        def setAlwaysOn(self, source, mode="replace"):
            self.alwaysOn.append((source, mode))

        def setAlwaysOnText(self, text, mode="replace"):
            self.alwaysOnText.append((text, mode))

        def setProductSessionID(self, value):
            self.productSessionID = value

    class FakeAgent:
        def newContext(self):
            context = Context()
            seen.append(context)
            return context

        def run(self, context, message):
            return AgentResult("succeeded", text="ok")

    monkeypatch.setattr(
        "openlibr.cli.main.createAgent", lambda *args, **kwargs: FakeAgent(),
    )

    assert main([
        "--config", str(config.configFile), "chat", "--message", "first",
        "--session", "ses_1", "--always-on", "inline text",
    ]) == 0
    capsys.readouterr()
    assert seen[0].productSessionID == "ses_1"
    assert seen[0].alwaysOnText == [("inline text", "replace")]
    assert seen[0].alwaysOn == []

    assert main([
        "--config", str(config.configFile), "chat", "--message", "second",
        "--always-on-file", str(source),
    ]) == 0
    capsys.readouterr()
    assert seen[1].productSessionID is None
    assert seen[1].alwaysOn == [(source, "replace")]


def test_chat_initialization_error_closes_its_run(tmp_path, monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise ValueError("private initialization detail")
    monkeypatch.setattr("openlibr.cli.main.createAgent", fail)
    config = Config.load(tmp_path / "config.json")
    assert main(["--config", str(config.configFile), "chat", "--message", "hello"]) == 1
    assert "initialization detail" in capsys.readouterr().err
    assert not config.getPath("state").exists()
    log = next(config.getPath("logs").glob("*.log"))
    final = json.loads(log.read_text().splitlines()[-1])
    assert final["data"]["to"]["status"] == "failed"
    assert final["data"]["reason"] == {"code": "ValueError"}
    assert "private initialization detail" not in log.read_text()


@pytest.mark.parametrize("status,outcome", [
    ("succeeded", "succeeded"),
    ("incomplete", "incomplete"),
    ("failed", "failed"),
    ("cancelled", "cancelled"),
])
def test_add_preserves_workflow_failure_and_cancellation(tmp_path, monkeypatch, capsys, status, outcome):
    from openlibr.workflows.runner import WorkflowResult

    writeAgentConfig(
        tmp_path,
        executable=sys.executable,
        policy=EnvironmentPolicy(mode="sandbox", inherit_home=False),
    )
    config = Config.load(tmp_path / "config.json")
    monkeypatch.setattr(
        "openlibr.cli.main.WorkflowInvocation.runAdd",
        lambda self: WorkflowResult(status, "initialize_experience", "prepare_input"),
    )
    assert main(["--config", str(config.configFile), "add", "raw"]) == (
        0 if outcome == "succeeded" else 1
    )
    capsys.readouterr()
    log = next(config.getPath("logs").glob("*.log"))
    final = json.loads(log.read_text().splitlines()[-1])
    assert final["event"] == "run_finished"
    assert final["data"]["to"]["status"] == outcome


def test_ask_succeeded_without_an_answer_is_incomplete(tmp_path, capsys):
    from openlibr.cli.main import CliApplication
    from openlibr.workflows.runner import WorkflowResult

    class AnswerlessInvocation:
        def __init__(self):
            self.run = None

        def prepare(self):
            return self

        def bind(self, run):
            self.run = run
            return self

        def runAsk(self):
            return WorkflowResult("succeeded", "ask", "compose_answer", None, {}, None)

    config = Config.load(tmp_path / "config.json")
    application = CliApplication(
        ["--config", str(config.configFile), "ask", "question"],
        workflowFactory=lambda config, request: AnswerlessInvocation(),
    )
    assert application.run() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ask incomplete: no answer submitted" in captured.err
    log = next(config.getPath("logs").glob("*.log"))
    final = json.loads(log.read_text().splitlines()[-1])
    assert final["event"] == "run_finished"
    assert final["data"]["to"]["status"] == "incomplete"


def test_chat_native_uses_configured_http_endpoint_and_yaml_output(
    tmp_path, capsys,
):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if not self.path.rstrip("/").endswith("/models"):
                self.send_response(404)
                self.end_headers()
                return
            content = json.dumps({
                "data": [{"id": "stub/model"}],
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_POST(self):
            if self.path != "/chat/completions":
                self.send_response(404)
                self.end_headers()
                return
            size = int(self.headers.get("Content-Length", "0"))
            requests.append(json.loads(self.rfile.read(size)))
            content = json.dumps({
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "stub reply"},
                }],
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        work = tmp_path / "native-work"
        work.mkdir()
        writeAgentConfig(
            tmp_path,
            harness=NativeHarness,
            provider={
                "provider": "native",
                "base_url": f"http://127.0.0.1:{server.server_port}",
            },
            options={"allowedTools": []},
        )
        config = Config.load(tmp_path / "config.json")
        config.update({
            "model": "stub/model",
            "paths": {"workDirectory": str(work)},
        })
        config.save()
        assert main([
            "--config", str(config.configFile),
            "chat", "--message", "hello",
        ]) == 0
        output = yaml.safe_load(capsys.readouterr().out)
        assert output["status"] == "succeeded"
        assert output["text"] == "stub reply"
        assert output["complete"] is True
        assert output["error"] is None
        assert requests and requests[0]["model"] == "stub/model"
        assert requests[0]["messages"] == [{"role": "user", "content": "hello"}]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
