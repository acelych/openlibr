"""AgentContext owns history explicitly; history is not held in a process-local store."""

from threading import Thread

import pytest

from openlibr.agent.harness.native import NativeHarness
from openlibr.agent.utils import AgentContext, ProviderConfig

from .support import completion, nativeConfig


pytestmark = pytest.mark.integration


def test_history_roundtrips_through_the_context_document(tmp_path):
    context = AgentContext("context", tmp_path)
    context.setAlwaysOnText("system")
    context.appendUser("first question")
    context.appendAssistant("first answer")

    restored = AgentContext.fromDocument(context.toDocument())
    assert [entry.role for entry in restored._body.entries()] == [
        "system", "user", "assistant",
    ]
    assert restored.id == "context"
    assert restored.productSessionID is None

    fresh = AgentContext("fresh", tmp_path)
    assert fresh._body.entries() == ()


def test_reusing_a_context_sends_prior_history_and_a_new_context_does_not(
    tmp_path, modelServer,
):
    answers = iter(["first answer", "second answer", "third answer"])

    def respond(body, server):
        return 200, completion(next(answers))

    server = modelServer(respond)
    harness = NativeHarness(nativeConfig(
        tmp_path, provider=ProviderConfig(server.url + "/v1", provider="native"),
    ))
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


def test_after_turn_rules_apply_after_a_successful_native_run(
    tmp_path, modelServer,
):
    def respond(body, server):
        return 200, completion("answer")

    server = modelServer(respond)
    harness = NativeHarness(nativeConfig(
        tmp_path, provider=ProviderConfig(server.url + "/v1", provider="native"),
    ))
    context = AgentContext("context", tmp_path / "work")
    context.appendUser("old question")
    context.appendAssistant("old answer")
    context.onEachTurn().turns().last(1).keep()

    context.appendUser("new question")
    harness._runInContext(context)

    assert harness.succeeded and harness.text == "answer"
    assert len(context.turns()) == 1
    assert [entry.role for entry in context._body.entries()] == [
        "user", "assistant",
    ]


def test_a_context_cannot_be_run_twice_concurrently(tmp_path, modelServer):
    def respond(body, server):
        server.release.wait(5)
        return 200, completion("answer")

    server = modelServer(respond)
    harness = NativeHarness(nativeConfig(
        tmp_path, provider=ProviderConfig(server.url + "/v1", provider="native"),
    ))
    context = AgentContext("context", tmp_path / "work")
    context.appendUser("first")
    errors = []

    def run():
        try:
            harness._runInContext(context)
        except BaseException as error:
            errors.append(error)

    thread = Thread(target=run)
    thread.start()
    try:
        assert server.received.wait(5)
        with pytest.raises(RuntimeError, match="already running"):
            harness._runInContext(context)
    finally:
        server.release.set()
        thread.join(5)
    assert not thread.is_alive() and errors == []
    assert harness.succeeded and harness.text == "answer"
    assert [entry.role for entry in context._body.entries()] == [
        "user", "assistant",
    ]
