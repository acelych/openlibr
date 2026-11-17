"""AgentContext owns history explicitly; history is not held in a process-local store."""

import pytest

from openlibr.agent.utils import AgentContext

from .support import completion, nativeHarness, nativeProvider


pytestmark = pytest.mark.integration


def test_reusing_a_context_sends_prior_history_and_a_new_context_does_not(
    tmp_path, modelServer,
):
    answers = iter(["first answer", "second answer", "third answer"])

    def respond(body, server):
        return 200, completion(next(answers))

    server = modelServer(respond)
    harness = nativeHarness(
        tmp_path, provider=nativeProvider(server.url + "/v1"),
    )
    context = AgentContext("context", tmp_path / "work")
    context.setAlwaysOnText("old system")

    context.appendUser("first question")
    harness._runInContext(context)
    assert harness.succeeded and harness.text == "first answer"

    context.setAlwaysOnText("new system")
    context.appendUser("second question")
    harness._runInContext(context)
    assert harness.succeeded and harness.text == "second answer"
    assert server.requests[1]["body"]["messages"] == [
        {"role": "system", "content": "new system"},
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "first answer"},
        {"role": "user", "content": "second question"},
    ]

    other = AgentContext("other", tmp_path / "work")
    other.setAlwaysOnText("other system")
    other.appendUser("third question")
    harness._runInContext(other)
    assert harness.succeeded and harness.text == "third answer"
    assert server.requests[2]["body"]["messages"] == [
        {"role": "system", "content": "other system"},
        {"role": "user", "content": "third question"},
    ]
