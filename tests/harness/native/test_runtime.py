"""Scripted ProcessRunner proves the native loop without real model or child."""

from importlib.resources import files
import json
from threading import Event, Thread

import pytest

from openlibr.agent.exec import ProcessExecution
from openlibr.agent.harness.native import NativeRuntime, SessionStore

from .support import (
    ScriptRunner,
    completion,
    hostEnvironment,
    nativeConfig,
    runtimeFor,
    toolCall,
    toolCompleted,
    workerFailure,
    workerResponse,
)


pytestmark = pytest.mark.unit


def httpPayload(call):
    return json.loads(call[1]["input"])


def assistantCall(callID="call-1", name="run_command", arguments=None):
    return toolCall(callID, name, arguments or {"argv": ["echo", "hello"]})


def test_tool_loop_returns_final_text_events_and_replayable_history(tmp_path):
    runner = ScriptRunner([
        workerResponse(completion(
            toolCalls=[assistantCall()], finish="tool_calls",
        )),
        toolCompleted(0, "hello\n", ""),
        workerResponse(completion("done")),
    ])
    sessions = SessionStore()
    runtime = runtimeFor(
        tmp_path,
        nativeConfig(tmp_path, allowedTools=["run_command"]),
        sessions, runner,
    )
    events = []
    runtime.run(
        "invocation", "system prompt", "do the work",
        onEvent=lambda kind, content: events.append((kind, content)),
    )
    assert runtime.succeeded and runtime.text == "done"
    assert runtime.sessionID is not None
    assert len(runner.httpCalls) == 2 and len(runner.commandCalls) == 1
    first = httpPayload(runner.httpCalls[0])
    assert "stream" not in first
    assert first["model"] == "test/model"
    assert first["messages"] == [
        {"role": "system", "content": "system prompt"},
        {"role": "user", "content": "do the work"},
    ]
    assert [tool["function"]["name"] for tool in first["tools"]] == ["run_command"]
    expectedDescription = files("openlibr.agent").joinpath(
        "prompts", "native-run-command.md",
    ).read_text(encoding="utf-8").strip()
    assert first["tools"][0]["function"]["description"] == expectedDescription
    argvSchema = first["tools"][0]["function"]["parameters"]["properties"]["argv"]
    assert argvSchema == {"type": "array", "items": {"type": "string"}, "minItems": 1}
    command, options = runner.commandCalls[0]
    assert command == ["echo", "hello"]
    assert options["cwd"] == runtime._config.workDirectory
    assert options["input"] == ""
    assert options["timeout"] is None
    assert options["encodingErrors"] == "replace"
    assert options["runEnvironment"].workDirectory == runtime._config.workDirectory
    assert callable(options["cancellation"])
    assert [kind for kind, _ in events] == ["tool", "text"]
    toolEvent = json.loads(events[0][1])
    assert toolEvent["name"] == "run_command"
    assert toolEvent["status"] == "completed"
    assert toolEvent["arguments"] == {"argv": ["echo", "hello"]}
    assert toolEvent["output"]["stdout"] == "hello\n"
    history = sessions.messages(runtime.sessionID)
    assert [message["role"] for message in history] == [
        "user", "assistant", "tool", "assistant",
    ]
    assert history[2]["tool_call_id"] == "call-1"
    assert json.loads(history[2]["content"])["returncode"] == 0


def test_multiple_tool_calls_execute_in_order_and_replay_every_result(tmp_path):
    calls = [
        assistantCall("call-1", arguments={"argv": ["echo", "one"]}),
        assistantCall("call-2", arguments={"argv": ["echo", "two"]}),
    ]
    runner = ScriptRunner([
        workerResponse(completion(toolCalls=calls, finish="tool_calls")),
        toolCompleted(0, "one\n", ""),
        toolCompleted(0, "two\n", ""),
        workerResponse(completion("all done")),
    ])
    sessions = SessionStore()
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        sessions, runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.succeeded and runtime.text == "all done"
    assert [call[0] for call in runner.commandCalls] == [
        ["echo", "one"], ["echo", "two"],
    ]
    history = sessions.messages(runtime.sessionID)
    assert [message["role"] for message in history] == [
        "user", "assistant", "tool", "tool", "assistant",
    ]
    assert [message["tool_call_id"] for message in history if message["role"] == "tool"] == [
        "call-1", "call-2",
    ]


def test_resume_uses_current_always_on_and_keeps_only_explicit_history(tmp_path):
    sessions = SessionStore()
    firstRunner = ScriptRunner([workerResponse(completion("first answer"))])
    first = runtimeFor(
        tmp_path, nativeConfig(tmp_path), sessions, firstRunner,
    )
    first.run("first", "old system", "first question")
    assert first.succeeded
    secondRunner = ScriptRunner([workerResponse(completion("second answer"))])
    second = runtimeFor(
        tmp_path, nativeConfig(tmp_path), sessions, secondRunner,
    )
    second.run(
        "second", "new system", "second question", sessionID=first.sessionID,
    )
    assert second.succeeded and second.text == "second answer"
    payload = httpPayload(secondRunner.httpCalls[0])
    assert payload["messages"] == [
        {"role": "system", "content": "new system"},
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "first answer"},
        {"role": "user", "content": "second question"},
    ]
    history = sessions.messages(second.sessionID)
    assert not any(message["role"] == "system" for message in history)


def test_unauthorized_and_invalid_tools_are_fed_back_without_execution(tmp_path):
    cases = [
        ((), assistantCall(name="run_command"), "not allowed"),
        (("run_command",), assistantCall(arguments={"argv": "echo"}), "invalid run_command"),
        (("run_command",), assistantCall(arguments={"argv": ["echo"], "extra": 1}), "invalid run_command"),
        (("run_command",), assistantCall(name="shell", arguments={"argv": ["echo"]}), "not allowed"),
        (("run_command",), assistantCall(arguments={"argv": []}), "invalid run_command"),
        (("run_command",), assistantCall(arguments={"argv": [""]}), "invalid run_command"),
        (("run_command",), assistantCall(arguments={"argv": ["echo", "a\x00b"]}), "invalid run_command"),
        (("run_command",), assistantCall(arguments='{"argv": ["echo"], "n": 1e999}'), "invalid run_command"),
        (("run_command",), assistantCall(arguments='{"argv": ["echo"], "argv": ["bad"]}'), "invalid run_command"),
    ]
    for allowed, call, message in cases:
        runner = ScriptRunner([
            workerResponse(completion(toolCalls=[call], finish="tool_calls")),
            workerResponse(completion("corrected")),
        ])
        sessions = SessionStore()
        runtime = runtimeFor(
            tmp_path, nativeConfig(tmp_path, allowedTools=allowed), sessions, runner,
        )
        runtime.run("invocation", "", "task")
        assert runtime.succeeded and runtime.text == "corrected"
        assert runner.commandCalls == []
        history = sessions.messages(runtime.sessionID)
        assert message in json.loads(history[2]["content"])["error"]
    emptyRunner = ScriptRunner([
        workerResponse(completion(toolCalls=[assistantCall()], finish="tool_calls")),
        workerResponse(completion("corrected")),
    ])
    runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=[]), SessionStore(), emptyRunner,
    ).run("invocation", "", "task")
    assert httpPayload(emptyRunner.httpCalls[0])["tools"] == []


def test_run_command_allows_empty_later_arguments_and_stdin_nul(tmp_path):
    call = assistantCall(arguments={"argv": ["echo", ""], "input": "a\x00b"})
    runner = ScriptRunner([
        workerResponse(completion(toolCalls=[call], finish="tool_calls")),
        toolCompleted(0, "ok", ""),
        workerResponse(completion("done")),
    ])
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        SessionStore(), runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.succeeded and runtime.text == "done"
    command, options = runner.commandCalls[0]
    assert command == ["echo", ""]
    assert options["input"] == "a\x00b"


@pytest.mark.parametrize(
    "arguments,expected",
    [
        ('{"argv": ["echo"], "n": 1e999}', "finite"),
        ('{"argv": ["echo"], "argv": ["bad"]}', "Duplicate"),
    ],
)
def test_malformed_tool_json_keeps_feedback_and_emits_strict_event_json(
    tmp_path, arguments, expected,
):
    events = []
    runner = ScriptRunner([
        workerResponse(completion(
            toolCalls=[assistantCall(arguments=arguments)], finish="tool_calls",
        )),
        workerResponse(completion("corrected")),
    ])
    sessions = SessionStore()
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        sessions, runner,
    )
    runtime.run(
        "invocation", "", "task",
        onEvent=lambda kind, content: events.append((kind, content)),
    )
    assert runtime.succeeded and runtime.text == "corrected"
    assert runner.commandCalls == []
    toolEvent = json.loads(events[0][1], parse_constant=lambda value: pytest.fail(value))
    assert isinstance(toolEvent["arguments"], str)
    history = sessions.messages(runtime.sessionID)
    error = json.loads(history[2]["content"])["error"]
    assert "invalid run_command" in error
    assert expected in error


@pytest.mark.parametrize(
    "body,message",
    [
        (completion("partial", finish="length"), "incomplete: length"),
        (completion("filtered", finish="content_filter"), "incomplete: content_filter"),
        (completion("odd", finish="unexpected"), "invalid finish reason"),
        (completion(toolCalls=[], finish="tool_calls"), "without requests"),
        ({"choices": []}, "no completion choice"),
        ({"choices": [{"finish_reason": "stop", "message": []}]}, "no assistant message"),
    ],
)
def test_incomplete_or_invalid_protocol_is_a_failure_without_retry(tmp_path, body, message):
    runner = ScriptRunner([workerResponse(body)])
    sessions = SessionStore()
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, requestTimeout=2), sessions, runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.status == "failed"
    assert message in runtime.error
    assert runtime.text == ""
    assert len(runner.httpCalls) == 1
    assert sessions.messages(runtime.sessionID) == [
        {"role": "user", "content": "task"},
    ]


def test_invalid_tool_call_shape_is_a_protocol_failure(tmp_path):
    call = assistantCall()
    call["function"]["arguments"] = {"argv": ["echo"]}
    runner = ScriptRunner([
        workerResponse(completion(toolCalls=[call], finish="tool_calls")),
    ])
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        SessionStore(), runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.status == "failed"
    assert "arguments must be JSON text" in runtime.error
    assert runner.commandCalls == []


def test_nonzero_exit_is_a_tool_result_but_infrastructure_failure_stops(tmp_path):
    runner = ScriptRunner([
        workerResponse(completion(
            toolCalls=[assistantCall()], finish="tool_calls",
        )),
        toolCompleted(3, "", "bad input"),
        workerResponse(completion("fixed")),
    ])
    sessions = SessionStore()
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        sessions, runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.succeeded and runtime.text == "fixed"
    assert len(runner.commandCalls) == 1
    history = sessions.messages(runtime.sessionID)
    result = json.loads(history[2]["content"])
    assert result["returncode"] == 3 and result["stderr"] == "bad input"

    failedRunner = ScriptRunner([
        workerResponse(completion(
            toolCalls=[assistantCall()], finish="tool_calls",
        )),
        ProcessExecution("failed", None, error="spawn failed"),
    ])
    failedSessions = SessionStore()
    failed = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        failedSessions, failedRunner,
    )
    failed.run("invocation", "", "task")
    assert failed.status == "failed"
    assert "infrastructure failed" in failed.error
    assert len(failedRunner.httpCalls) == 1
    history = failedSessions.messages(failed.sessionID)
    assert [message["role"] for message in history] == ["user", "assistant", "tool"]


def test_cancellation_fills_unexecuted_tool_calls_and_keeps_a_valid_turn(tmp_path):
    calls = [
        assistantCall("call-1"),
        assistantCall("call-2"),
        assistantCall("call-3"),
    ]
    runner = ScriptRunner([
        workerResponse(completion(toolCalls=calls, finish="tool_calls")),
        toolCompleted(0, "one", ""),
        ProcessExecution("cancelled", None),
    ])
    sessions = SessionStore()
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        sessions, runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.status == "cancelled"
    assert len(runner.commandCalls) == 2
    history = sessions.messages(runtime.sessionID)
    assistant = next(message for message in history if message["role"] == "assistant")
    callIDs = [call["id"] for call in assistant["tool_calls"]]
    toolIDs = [message["tool_call_id"] for message in history if message["role"] == "tool"]
    assert callIDs == toolIDs == ["call-1", "call-2", "call-3"]
    assert json.loads(history[-1]["content"])["status"] == "not_executed"

    resumedRunner = ScriptRunner([workerResponse(completion("resumed"))])
    resumed = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        sessions, resumedRunner,
    )
    resumed.run("resumed", "", "continue", sessionID=runtime.sessionID)
    assert resumed.succeeded and resumed.text == "resumed"
    assert resumedRunner.commandCalls == []
    messages = httpPayload(resumedRunner.httpCalls[0])["messages"]
    assert [message["role"] for message in messages] == [
        "user", "assistant", "tool", "tool", "tool", "user",
    ]


def test_missing_session_and_incompatible_settings_are_rejected(tmp_path):
    sessions = SessionStore()
    runner = ScriptRunner([])
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path), sessions, runner,
    )
    runtime.run("invocation", "", "task", sessionID="missing")
    assert runtime.status == "failed"
    assert "Unknown native session" in runtime.error
    assert runner.calls == []

    firstRunner = ScriptRunner([workerResponse(completion("answer"))])
    first = runtimeFor(
        tmp_path, nativeConfig(tmp_path, model="one"), sessions, firstRunner,
    )
    first.run("first", "", "task")
    secondRunner = ScriptRunner([])
    second = runtimeFor(
        tmp_path, nativeConfig(tmp_path, model="two"), sessions, secondRunner,
    )
    second.run("second", "", "again", sessionID=first.sessionID)
    assert second.status == "failed"
    assert "incompatible settings" in second.error
    assert secondRunner.calls == []


def test_disabled_persistence_never_stores_a_recoverable_session(tmp_path):
    sessions = SessionStore()
    runner = ScriptRunner([workerResponse(completion("answer"))])
    runtime = NativeRuntime(
        nativeConfig(tmp_path), hostEnvironment(tmp_path, persistSessions=False),
        sessions, runner=runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.succeeded and runtime.sessionID is None
    assert sessions._sessions == {}
    resumedRunner = ScriptRunner([])
    resumed = NativeRuntime(
        nativeConfig(tmp_path), hostEnvironment(tmp_path, persistSessions=False),
        sessions, runner=resumedRunner,
    )
    resumed.run("resume", "", "again", sessionID="anything")
    assert resumed.status == "unsupported"
    assert resumedRunner.calls == []


def test_same_session_cannot_overlap_but_another_session_can(tmp_path):
    sessions = SessionStore()
    started, release = Event(), Event()

    def blocked(command, options):
        started.set()
        release.wait(5)
        return workerResponse(completion("answer"))

    firstRunner = ScriptRunner([blocked])
    first = runtimeFor(
        tmp_path, nativeConfig(tmp_path), sessions, firstRunner,
    )
    thread = Thread(target=lambda: first.run("first", "", "task"))
    thread.start()
    try:
        assert started.wait(5)
        secondRunner = ScriptRunner([])
        second = runtimeFor(
            tmp_path, nativeConfig(tmp_path), sessions, secondRunner,
        )
        second.run("second", "", "again", sessionID=first._sessionID)
        assert second.status == "failed"
        assert "already running" in second.error

        otherRunner = ScriptRunner([workerResponse(completion("parallel"))])
        other = runtimeFor(
            tmp_path, nativeConfig(tmp_path), sessions, otherRunner,
        )
        other.run("other", "", "independent")
        assert other.succeeded and other.text == "parallel"
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert first.succeeded


def test_observer_failure_stops_further_model_and_tool_work(tmp_path):
    runner = ScriptRunner([workerResponse(completion("answer"))])
    sessions = SessionStore()
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path), sessions, runner,
    )

    def fail(kind, content):
        raise ValueError("observer failed")

    runtime.run("invocation", "", "task", onEvent=fail)
    assert runtime.status == "failed"
    assert "observer failed" in runtime.error
    assert runtime.text == "answer"
    assert len(runner.httpCalls) == 1
    assert sessions.messages(runtime.sessionID)[-1] == {
        "role": "assistant", "content": "answer",
    }

    toolRunner = ScriptRunner([
        workerResponse(completion(
            toolCalls=[assistantCall()], finish="tool_calls",
        )),
        toolCompleted(0, "executed", ""),
    ])
    toolRuntime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        SessionStore(), toolRunner,
    )

    def failOnTool(kind, content):
        if kind == "tool":
            raise ValueError("tool observer failed")

    toolRuntime.run("invocation", "", "task", onEvent=failOnTool)
    assert "tool observer failed" in toolRuntime.error
    assert len(toolRunner.commandCalls) == 1
    assert len(toolRunner.httpCalls) == 1


def test_worker_failure_keeps_last_real_text_and_reports_os_diagnostic(tmp_path):
    runner = ScriptRunner([
        workerResponse(completion(
            "working", toolCalls=[assistantCall()], finish="tool_calls",
        )),
        toolCompleted(0, "ok", ""),
        ProcessExecution("failed", None, error="Operation not permitted"),
    ])
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        SessionStore(), runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.status == "failed"
    assert runtime.text == "working"
    assert "Model HTTP worker failed: Operation not permitted" in runtime.error
    assert len(runner.httpCalls) == 2


def test_http_timeout_is_a_failed_request_not_an_agent_timeout(tmp_path):
    runner = ScriptRunner([ProcessExecution("timed_out", None)])
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, requestTimeout=1.5),
        SessionStore(), runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.status == "failed"
    assert runtime.status != "timed_out"
    assert "timed out after 1.5 seconds" in runtime.error
    assert len(runner.httpCalls) == 1


def test_worker_error_is_returned_without_retrying(tmp_path):
    runner = ScriptRunner([workerFailure("HTTP request failed with status 401")])
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path), SessionStore(), runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.status == "failed"
    assert "401" in runtime.error
    assert len(runner.httpCalls) == 1


def test_api_key_from_run_environment_is_sent_without_entering_worker_env(tmp_path):
    runner = ScriptRunner([workerResponse(completion("ok"))])
    runtime = runtimeFor(
        tmp_path,
        nativeConfig(tmp_path, apiKeyEnv="NATIVE_TEST_KEY"),
        SessionStore(), runner,
    )
    runtime.run(
        "invocation", "", "task",
        environment={"NATIVE_TEST_KEY": "run-secret"},
    )
    assert runtime.succeeded
    payload = httpPayload(runner.httpCalls[0])
    assert payload["apiKey"] == "run-secret"
    assert "NATIVE_TEST_KEY" not in runner.httpCalls[0][1]["environment"]


def test_missing_declared_api_key_fails_before_http(tmp_path):
    runner = ScriptRunner([])
    runtime = runtimeFor(
        tmp_path,
        nativeConfig(tmp_path, apiKeyEnv="NATIVE_TEST_KEY"),
        SessionStore(), runner,
    )
    runtime.run("invocation", "", "task")
    assert runtime.status == "failed"
    assert "Missing API key environment variable" in runtime.error
    assert runner.calls == []


def test_recovery_rejects_changed_workspace_access_before_model_request(tmp_path):
    sessions = SessionStore()
    config = nativeConfig(tmp_path)
    firstRunner = ScriptRunner([workerResponse(completion("one"))])
    first = runtimeFor(tmp_path, config, sessions, firstRunner)
    first.run("first", "", "task")
    secondRunner = ScriptRunner([])
    second = NativeRuntime(
        config, hostEnvironment(tmp_path, workspaceAccess="read-only"),
        sessions, runner=secondRunner,
    )
    second.run("second", "", "again", sessionID=first.sessionID)
    assert second.status == "failed"
    assert "incompatible settings" in second.error
    assert secondRunner.calls == []


def test_recovery_rejects_changed_authorized_resources_before_model_request(tmp_path):
    resource = tmp_path / "resource.txt"
    resource.write_text("resource")
    sessions = SessionStore()
    config = nativeConfig(tmp_path)
    firstRunner = ScriptRunner([workerResponse(completion("one"))])
    first = NativeRuntime(
        config, hostEnvironment(tmp_path, readOnlyPaths=()),
        sessions, runner=firstRunner,
    )
    first.run("first", "", "task")
    secondRunner = ScriptRunner([])
    second = NativeRuntime(
        config, hostEnvironment(tmp_path, readOnlyPaths=(resource,)),
        sessions, runner=secondRunner,
    )
    second.run("second", "", "again", sessionID=first.sessionID)
    assert second.status == "failed"
    assert "incompatible settings" in second.error
    assert secondRunner.calls == []


def test_capabilities_match_tools_and_session_persistence(tmp_path):
    config = nativeConfig(tmp_path, allowedTools=["run_command"])
    sessions = SessionStore()
    runner = ScriptRunner([])
    runtime = runtimeFor(tmp_path, config, sessions, runner)
    for feature in (
        "alwaysOn", "sessionResume", "nativeTools", "cancellation",
        "streaming", "scopedEnvironment", "loopback",
    ):
        assert runtime.supports(feature)
    with pytest.raises(ValueError, match="Unknown runtime feature"):
        runtime.supports("timeout")

    ephemeral = NativeRuntime(
        config, hostEnvironment(tmp_path, persistSessions=False),
        SessionStore(), runner=runner,
    )
    assert not ephemeral.supports("sessionResume")
    assert ephemeral.supports("nativeTools")


@pytest.mark.parametrize("arguments", [
    {"argv": ["echo", "\ud800"]},
    {"argv": ["echo"], "input": "\ud800"},
])
def test_unencodable_tool_input_is_rejected_in_the_model_conversation(tmp_path, arguments):
    runner = ScriptRunner([
        workerResponse(completion(
            toolCalls=[assistantCall(arguments=arguments)], finish="tool_calls",
        )),
        workerResponse(completion("corrected")),
    ])
    events = []
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        SessionStore(), runner,
    )
    runtime.run("invalid-input", "", "task", onEvent=lambda *event: events.append(event))
    assert runtime.succeeded and runtime.text == "corrected"
    assert not runner.commandCalls
    toolResult = httpPayload(runner.httpCalls[1])["messages"][2]
    assert "UTF-8 encodable" in json.loads(toolResult["content"])["error"]
    for _kind, content in events:
        content.encode("utf-8")


def test_history_publication_failure_releases_the_session(tmp_path, monkeypatch):
    sessions = SessionStore()
    runner = ScriptRunner([workerResponse(completion("answer"))])
    runtime = runtimeFor(tmp_path, nativeConfig(tmp_path), sessions, runner)

    def failCommit(*args):
        raise MemoryError("history could not be published")

    monkeypatch.setattr(sessions, "commit", failCommit)
    runtime.run("publication-failure", "", "task")
    assert runtime.status == "failed"
    assert "history could not be published" in runtime.error
    assert not sessions.isActive(runtime.sessionID)


@pytest.mark.parametrize("content", [None, "", " \n "])
def test_empty_final_response_does_not_succeed_with_intermediate_text(tmp_path, content):
    runner = ScriptRunner([
        workerResponse(completion(
            "I will inspect", toolCalls=[assistantCall()], finish="tool_calls",
        )),
        toolCompleted(0, "result", ""),
        workerResponse(completion(content)),
    ])
    runtime = runtimeFor(
        tmp_path, nativeConfig(tmp_path, allowedTools=["run_command"]),
        SessionStore(), runner,
    )
    runtime.run("empty-final-response", "", "task")
    assert runtime.status == "failed"
    assert "no final text" in runtime.error
    assert len(runner.httpCalls) == 2
    assert len(runner.commandCalls) == 1
