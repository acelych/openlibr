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

from openlibr.agent import AgentResult, ProcessExecution, ProcessRunner, SubmissionChannel, SubmissionReceipt
from openlibr import Config
from openlibr.cli.main import main
from openlibr.logging import RunLog


pytestmark = pytest.mark.integration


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


def test_chat_rejects_the_removed_timeout_argument(capsys, tmp_path):
    path = tmp_path / "config.json"
    assert main([
        "--config", str(path), "chat", "--message", "hello", "--timeout", "5",
    ]) == 1
    error = capsys.readouterr().err
    assert "chat" in error and "未知参数" in error


def test_chat_consumes_shared_configuration_without_repeating_cli_settings(capsys, tmp_path, monkeypatch):
    native = tmp_path / "native.jsonc"
    native.write_text("{}")
    context = tmp_path / "always-on.txt"
    context.write_text("Configured always-on text")
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"opencodeConfig": "native.jsonc", "workDirectory": "work", "opencodeDatabase": "db/history.db", "alwaysOn": "always-on.txt"},
        "environment": {"opencode": {"OPENCODE_DISABLE_PROJECT_CONFIG": "true"}},
        "harnesses": {"opencode": {"model": "custom/model"}},
        "executionEnvironment": {"mode": "host"},
    })
    config.save()
    (tmp_path / "work").mkdir()
    seen = {}

    def start(self, command, **kwargs):
        if command[-1] == "--version":
            return ProcessExecution("exited", 0, stdout="1.19.4")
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
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"opencodeConfig": "native.jsonc", "workDirectory": "work"}, "executionEnvironment": {"mode": "host"}})
    config.save()
    (tmp_path / "work").mkdir()
    seen = {}

    def start(self, command, **kwargs):
        if command[-1] == "--version":
            return ProcessExecution("exited", 0, stdout="1.19.4")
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


@pytest.mark.parametrize("status,required,accepted,outcome", [
    ("succeeded", False, False, "succeeded"),
    ("succeeded", True, False, "incomplete"),
    ("succeeded", True, True, "succeeded"),
    ("failed", True, True, "failed"),
    ("cancelled", False, False, "cancelled"),
    ("unsupported", False, False, "failed"),
])
def test_chat_maps_agent_result_at_outer_run_boundary(tmp_path, monkeypatch, capsys, status, required, accepted, outcome):
    config = Config.load(tmp_path / "config.json")

    def execute(invocation):
        state = json.loads(config.getPath("state").read_text())
        assert state["current"] == {"invocationId": invocation.id}
        receipt = SubmissionChannel(invocation.id).accept(invocation.id, {"private": "submitted content"}) if accepted else None
        return AgentResult(invocation.id, status, text="private reply", error="private native error",
                           stderr="private stderr", submission=receipt, requireSubmission=invocation.requireSubmission)

    monkeypatch.setattr("openlibr.cli.main.createExecutor", lambda *args, **kwargs: SimpleNamespace(run=execute))
    args = ["--config", str(config.configFile), "chat", "--message", "private prompt"]
    if required:
        args.append("--require-submission")
    assert main(args) == (0 if outcome == "succeeded" else 1)
    captured = capsys.readouterr()
    if outcome == "succeeded":
        output = yaml.safe_load(captured.out)
        assert output["status"] == status
        assert output["submitted"] == accepted
        complete = output["complete"]
    else:
        assert captured.out == ""
        assert captured.err
        complete = False
    assert not config.getPath("state").exists()
    log = next(config.getPath("logs").glob("*.log"))
    records = [json.loads(line) for line in log.read_text().splitlines()]
    final = records[-1]
    assert final["event"] == "run_finished"
    assert final["data"]["to"]["status"] == outcome
    assert final["data"]["current"]["submitted"] == accepted
    assert final["data"]["current"]["complete"] == complete
    assert any(line["owner"] == "openlibr.cli.main" for line in records)
    for private in ("private prompt", "private reply", "private native error", "private stderr", "submitted content"):
        assert private not in log.read_text()


def test_submit_can_use_channel_while_parent_owns_run_state(tmp_path, monkeypatch, capsys):
    config = Config.load(tmp_path / "config.json")
    with RunLog.open(config, "parent") as run, SubmissionChannel("current") as channel:
        for name, value in channel.environment().items():
            monkeypatch.setenv(name, value)
        before = run.stateFile.read_bytes()
        assert main(["--config", str(config.configFile), "submit", "--json", '{"result":4}']) == 0
        assert yaml.safe_load(capsys.readouterr().out)["invocationId"] == "current"
        assert run.stateFile.read_bytes() == before
        assert len(list(config.getPath("logs").glob("*.log"))) == 1
        assert channel.environment()["AGENT_SUBMISSION_TOKEN"] not in run.logFile.read_text()
        run.finish("succeeded")


@pytest.mark.unit
def test_submit_adapter_prefers_neutral_and_maps_legacy_workflow_variables():
    from openlibr.cli.submit import clientEnvironment

    neutral = {
        "AGENT_SUBMISSION_URL": "http://neutral/submit",
        "AGENT_SUBMISSION_TOKEN": "neutral-token",
        "AGENT_INVOCATION_ID": "neutral-id",
    }
    assert clientEnvironment(neutral) == neutral

    legacy = {
        "OPENLIBR_SUBMISSION_URL": "http://legacy/submit",
        "OPENLIBR_SUBMISSION_TOKEN": "legacy-token",
        "OPENLIBR_INVOCATION_ID": "legacy-id",
        "OPENLIBR_TASK_FILE": "/tmp/task",
    }
    mapped = clientEnvironment(legacy)
    assert mapped["AGENT_SUBMISSION_URL"] == legacy["OPENLIBR_SUBMISSION_URL"]
    assert mapped["AGENT_SUBMISSION_TOKEN"] == legacy["OPENLIBR_SUBMISSION_TOKEN"]
    assert mapped["AGENT_INVOCATION_ID"] == legacy["OPENLIBR_INVOCATION_ID"]
    assert mapped["OPENLIBR_TASK_FILE"] == "/tmp/task"


@pytest.mark.parametrize("required", [False, True])
def test_chat_only_declares_client_resources_when_submission_is_required(
    tmp_path, monkeypatch, capsys, required,
):
    config = Config.load(tmp_path / "config.json")
    captured = {}

    def fakeCreate(configArg, name=None, *, environmentPolicy=None, **kwargs):
        captured["policy"] = environmentPolicy

        def run(invocation):
            receipt = (
                SubmissionReceipt(invocation.id, "receipt", {"result": 1})
                if required else None
            )
            return AgentResult(
                invocation.id, "succeeded", text="ok",
                submission=receipt, requireSubmission=required,
            )

        return SimpleNamespace(run=run)

    monkeypatch.setattr("openlibr.cli.main.createExecutor", fakeCreate)
    args = ["--config", str(config.configFile), "chat", "--message", "hi"]
    if required:
        args.append("--require-submission")
    assert main(args) == 0
    capsys.readouterr()
    if not required:
        assert captured["policy"] is None
        return
    declared = set(captured["policy"].readOnlyPaths)
    for moduleName in ("openlibr", "openlibr.agent"):
        module = __import__(moduleName, fromlist=["__file__"])
        assert Path(module.__file__).resolve().parent in declared


def test_chat_initialization_error_closes_its_run(tmp_path, monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise ValueError("private initialization detail")
    monkeypatch.setattr("openlibr.cli.main.createExecutor", fail)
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
        config = Config.load(tmp_path / "config.json")
        config.update({
            "harnesses": {"native": {
                "model": "stub/model",
                "baseUrl": f"http://127.0.0.1:{server.server_port}",
                "workDirectory": str(work),
            }},
            "executionEnvironment": {"mode": "host"},
        })
        config.save()
        assert main([
            "--config", str(config.configFile),
            "chat", "--harness", "native", "--message", "hello",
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
