"""Real worker HTTP and real tool processes through the public Agent entry."""

import sys

import pytest

from openlibr.agent.utils import ProviderConfig

from .support import completion, hostPolicy, nativeAgent, toolCall


pytestmark = pytest.mark.integration


def agentFor(tmp_path, server, provider=None, **options):
    return nativeAgent(
        tmp_path,
        provider=provider or ProviderConfig(server.url, provider="native"),
        policy=hostPolicy(tmp_path),
        **options,
    )


def test_agent_runs_a_tool_in_the_workspace_then_returns_final_text(
    tmp_path, modelServer,
):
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
            toolCalls=[toolCall(
                "call-1", "run_command",
                {"argv": [sys.executable, "-c", script]},
            )],
            finish="tool_calls",
        )

    server = modelServer(respond)
    agent = agentFor(
        tmp_path, server, workspace=work,
        allowedTools=["run_command"], requestTimeout=10,
    )
    result = agent.run(agent.newContext(), "create the file")
    assert result.status == "succeeded", result.error
    assert result.text == "finished"
    assert (work / "made.txt").read_text() == "tool wrote this"
    assert len(server.requests) == 2
    first, second = server.requests
    assert first["path"] == "/chat/completions"
    assert first["body"]["stream"] is False
    assert [tool["function"]["name"] for tool in first["body"]["tools"]] == [
        "run_command",
    ]
    assert "Authorization" not in first["headers"]
    toolMessage = next(
        message for message in second["body"]["messages"]
        if message["role"] == "tool"
    )
    assert "written" in toolMessage["content"]


def test_non_utf8_tool_output_is_replaced_and_model_continues(
    tmp_path, modelServer,
):
    work = tmp_path / "work"
    work.mkdir()
    script = "import sys; sys.stdout.buffer.write(b'ok\\xff\\n')"

    def respond(body, server):
        if any(message.get("role") == "tool" for message in body["messages"]):
            return 200, completion("recovered")
        return 200, completion(
            toolCalls=[toolCall(
                "call-1", "run_command",
                {"argv": [sys.executable, "-c", script]},
            )],
            finish="tool_calls",
        )

    server = modelServer(respond)
    agent = agentFor(
        tmp_path, server, workspace=work,
        allowedTools=["run_command"], requestTimeout=10,
    )
    result = agent.run(agent.newContext(), "run the encoder")
    assert result.status == "succeeded", result.error
    assert result.text == "recovered"
    toolMessageContent = next(
        message["content"] for message in server.requests[1]["body"]["messages"]
        if message["role"] == "tool"
    )
    assert "\ufffd" in toolMessageContent


def test_observer_failure_keeps_real_text_and_stops_the_run(
    tmp_path, modelServer,
):
    def respond(body, server):
        return 200, completion("real answer")

    server = modelServer(respond)
    agent = agentFor(tmp_path, server, workspace=tmp_path, requestTimeout=10)

    def fail(kind, content):
        raise ValueError("observer failed")

    context = agent.newContext()
    context.setObserver(fail)
    result = agent.run(context, "task")
    assert result.status == "failed"
    assert result.text == "real answer"
    assert "observer failed" in result.error
    assert len(server.requests) == 1


def test_http_error_body_and_authorization_do_not_leak(tmp_path, modelServer):
    def respond(body, server):
        return 401, b"provider body says TOPSECRET"

    server = modelServer(respond)
    agent = nativeAgent(
        tmp_path,
        provider=ProviderConfig(
            server.url, "NATIVE_TEST_KEY", provider="native",
        ),
        policy=hostPolicy(tmp_path),
        environment={"NATIVE_TEST_KEY": "sk-super-secret"},
        requestTimeout=10,
    )
    result = agent.run(agent.newContext(), "task")
    assert result.status == "failed"
    assert "401" in result.error
    assert "sk-super-secret" not in result.error
    assert "TOPSECRET" not in result.error
    assert server.requests[0]["headers"]["Authorization"] == (
        "Bearer sk-super-secret"
    )
