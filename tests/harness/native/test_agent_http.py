"""Real worker HTTP and real tool processes through the public Agent entry."""

import sys

import pytest

from openlibr.agent import Agent

from .support import completion, hostPolicy, toolCall


pytestmark = pytest.mark.integration


def test_agent_runs_a_tool_in_the_workspace_then_returns_final_text(tmp_path, modelServer):
    work = tmp_path / "work"
    work.mkdir()
    script = (
        "from pathlib import Path; "
        "Path('made.txt').write_text('tool wrote this', encoding='utf-8'); "
        "print('written')"
    )

    def respond(body, server):
        if any(message.get("role") == "tool" for message in body["messages"]):
            return 200, completion("finished")
        return 200, completion(
            toolCalls=[toolCall("call-1", "run_command", {"argv": [sys.executable, "-c", script]})],
            finish="tool_calls",
        )

    server = modelServer(respond)
    agent = Agent(
        harness="native",
        workspace=work,
        model="test/model",
        harnessOptions={
            "baseUrl": server.url + "/v1",
            "allowedTools": ["run_command"],
            "requestTimeout": 10,
        },
        environmentPolicy=hostPolicy(tmp_path),
    )
    result = agent.run("create the file")
    assert result.status == "succeeded", result.error
    assert result.text == "finished"
    assert result.sessionID
    assert (work / "made.txt").read_text() == "tool wrote this"
    assert len(server.requests) == 2
    first, second = server.requests
    assert first["path"] == "/v1/chat/completions"
    assert first["body"]["stream"] is False
    assert [tool["function"]["name"] for tool in first["body"]["tools"]] == ["run_command"]
    assert "Authorization" not in first["headers"]
    toolMessage = next(
        message for message in second["body"]["messages"] if message["role"] == "tool"
    )
    assert "written" in toolMessage["content"]


def test_non_utf8_tool_output_is_replaced_and_model_continues(tmp_path, modelServer):
    work = tmp_path / "work"
    work.mkdir()
    script = "import sys; sys.stdout.buffer.write(b'ok\\xff\\n')"

    def respond(body, server):
        if any(message.get("role") == "tool" for message in body["messages"]):
            return 200, completion("recovered")
        return 200, completion(
            toolCalls=[toolCall("call-1", "run_command", {"argv": [sys.executable, "-c", script]})],
            finish="tool_calls",
        )

    server = modelServer(respond)
    agent = Agent(
        harness="native",
        workspace=work,
        model="test/model",
        harnessOptions={
            "baseUrl": server.url,
            "allowedTools": ["run_command"],
            "requestTimeout": 10,
        },
        environmentPolicy=hostPolicy(tmp_path),
    )
    result = agent.run("run the encoder")
    assert result.status == "succeeded", result.error
    assert result.text == "recovered"
    toolMessageContent = next(
        message["content"] for message in server.requests[1]["body"]["messages"]
        if message["role"] == "tool"
    )
    assert "\ufffd" in toolMessageContent


def test_observer_failure_keeps_real_text_and_stops_the_run(tmp_path, modelServer):
    def respond(body, server):
        return 200, completion("real answer")

    server = modelServer(respond)
    agent = Agent(
        harness="native",
        workspace=tmp_path,
        model="test/model",
        harnessOptions={"baseUrl": server.url, "requestTimeout": 10},
        environmentPolicy=hostPolicy(tmp_path),
    )

    def fail(kind, content):
        raise ValueError("observer failed")

    result = agent.run("task", onEvent=fail)
    assert result.status == "failed"
    assert result.text == "real answer"
    assert "observer failed" in result.error
    assert len(server.requests) == 1


def test_http_error_body_and_authorization_do_not_leak(tmp_path, modelServer):
    def respond(body, server):
        return 401, b"provider body says TOPSECRET"

    server = modelServer(respond)
    policy = hostPolicy(tmp_path)
    agent = Agent(
        harness="native",
        workspace=tmp_path,
        model="test/model",
        harnessOptions={
            "baseUrl": server.url,
            "apiKeyEnv": "NATIVE_TEST_KEY",
            "environment": {"NATIVE_TEST_KEY": "sk-super-secret"},
            "requestTimeout": 10,
        },
        environmentPolicy=policy,
    )
    result = agent.run("task")
    assert result.status == "failed"
    assert "401" in result.error
    assert "sk-super-secret" not in result.error
    assert "TOPSECRET" not in result.error
    assert "sk-super-secret" not in result.stderr
    assert server.requests[0]["headers"]["Authorization"] == "Bearer sk-super-secret"
