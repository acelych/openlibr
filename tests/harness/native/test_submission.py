"""A real tool process reaches the generic loopback submission channel."""

import sys

import pytest

from openlibr.agent import Agent

from .support import completion, hostPolicy, toolCall


pytestmark = pytest.mark.integration


def test_require_submission_uses_the_real_agent_environment(tmp_path, modelServer):
    script = (
        "import json, os, urllib.request\n"
        "request = urllib.request.Request(\n"
        "    os.environ['AGENT_SUBMISSION_URL'],\n"
        "    data=json.dumps({'invocationId': os.environ['AGENT_INVOCATION_ID'], "
        "'payload': {'answer': 42}}).encode('utf-8'),\n"
        "    headers={'Content-Type': 'application/json', "
        "'Authorization': 'Bearer ' + os.environ['AGENT_SUBMISSION_TOKEN']},\n"
        "    method='POST',\n"
        ")\n"
        "opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))\n"
        "with opener.open(request, timeout=10) as response:\n"
        "    print(response.read().decode('utf-8'))\n"
    )

    def respond(body, server):
        if any(message.get("role") == "tool" for message in body["messages"]):
            return 200, completion("submitted")
        return 200, completion(
            toolCalls=[toolCall(
                "submit-1", "run_command", {"argv": [sys.executable, "-c", script]},
            )],
            finish="tool_calls",
        )

    server = modelServer(respond)
    agent = Agent(
        harness="native",
        workspace=tmp_path,
        model="test/model",
        harnessOptions={
            "baseUrl": server.url,
            "allowedTools": ["run_command"],
            "requestTimeout": 10,
        },
        environmentPolicy=hostPolicy(tmp_path),
    )
    result = agent.run("submit the answer", requireSubmission=True)
    assert result.status == "succeeded", result.error
    assert result.text == "submitted"
    assert result.submitted and result.complete
    assert result.submission.payload == {"answer": 42}
    assert result.submission.invocationId == result.invocationId
    toolMessage = next(
        message for message in server.requests[1]["body"]["messages"]
        if message["role"] == "tool"
    )
    assert result.invocationId in toolMessage["content"]
