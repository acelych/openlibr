"""NativeHarness behavior through the real transport and HTTP test server."""

import json
import sys
from importlib.resources import files
from threading import Event, Thread

import pytest

from openlibr.agent.exec import ProcessExecution
from openlibr.agent.harness.native import NativeHarness
from openlibr.agent.utils import AgentContext, ProviderConfig, ModelSpec

from .support import completion, invoke, nativeConfig, toolCall


pytestmark = pytest.mark.integration


def harnessFor(tmp_path, server, provider=None, **options):
    return NativeHarness(nativeConfig(
        tmp_path,
        provider=provider or ProviderConfig(server.url + "/v1", provider="native"),
        **options,
    ))


def contextFor(tmp_path, *alwaysOn):
    context = AgentContext("native-context", tmp_path / "work")
    for item in alwaysOn:
        context.setAlwaysOnText(item)
    return context


def bodyEntries(context):
    return [
        entry for entry in context._body.entries()
        if entry.section == "body"
    ]


class FakeTransportRunner:
    """Stand in for the transport subprocess while recording its payload."""

    def __init__(self, stdout=None, response=None):
        self.calls = []
        if response is None:
            response = ProcessExecution(
                "exited", 0,
                stdout=json.dumps(
                    stdout if stdout is not None else {
                        "ok": True, "body": {"data": []},
                    }
                ),
            )
        self.response = response

    def run(self, command, **options):
        self.calls.append({"command": list(command), **options})
        return self.response


class BlockingTransportRunner(FakeTransportRunner):
    def __init__(self, started, release, response):
        super().__init__(response=response)
        self.started = started
        self.release = release

    def run(self, command, **options):
        self.started.set()
        assert self.release.wait(5)
        return super().run(command, **options)


def test_list_models_sends_the_models_operation_and_parses_ids(tmp_path):
    harness = NativeHarness(nativeConfig(
        tmp_path,
        provider=ProviderConfig(
            "http://127.0.0.1:9/v1/", "NATIVE_TEST_KEY", provider="native",
        ),
        environment={"NATIVE_TEST_KEY": "listing-secret"},
        requestTimeout=12.5,
    ))
    runner = FakeTransportRunner(stdout={
        "ok": True,
        "body": {"data": [
            {"id": "alpha"}, {"id": " beta "}, {"id": "alpha"},
            {"id": "gamma"},
        ]},
    })
    harness._runner = runner

    models = harness.listModels()

    assert [(model.provider, model.name) for model in models] == [
        ("native", "alpha"), ("native", "beta"), ("native", "gamma"),
    ]
    assert len(runner.calls) == 1
    call = runner.calls[0]
    assert call["command"] == [
        sys.executable, "-I", str(NativeHarness.transportPath()),
    ]
    assert json.loads(call["input"]) == {
        "operation": "models",
        "url": "http://127.0.0.1:9/v1/models",
        "apiKey": "listing-secret",
        "requestTimeout": 12.5,
    }
    assert "NATIVE_TEST_KEY" not in call["environment"]
    assert call["timeout"] == 12.5


@pytest.mark.parametrize("identifier", ["", "   ", 5, None])
def test_list_models_rejects_invalid_model_ids(tmp_path, identifier):
    harness = NativeHarness(nativeConfig(tmp_path))
    harness._runner = FakeTransportRunner(stdout={
        "ok": True, "body": {"data": [{"id": "ok"}, {"id": identifier}]},
    })

    with pytest.raises(RuntimeError, match="invalid model entry"):
        harness.listModels()


def test_list_models_is_rejected_while_run_is_in_progress(tmp_path):
    harness = NativeHarness(nativeConfig(tmp_path))
    started, release = Event(), Event()
    harness._runner = BlockingTransportRunner(
        started, release,
        ProcessExecution("exited", 0, stdout=json.dumps({
            "ok": True, "body": completion("done"),
        })),
    )
    errors = []

    def execute():
        try:
            invoke(harness, contextFor(tmp_path), "task")
        except BaseException as error:
            errors.append(error)

    thread = Thread(target=execute)
    thread.start()
    try:
        assert started.wait(5)
        with pytest.raises(
            RuntimeError,
            match="Cannot list models while the harness is running",
        ):
            harness.listModels()
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert errors == []


def test_list_models_uses_static_environment_without_run_state(tmp_path):
    harness = NativeHarness(nativeConfig(
        tmp_path,
        provider=ProviderConfig("http://127.0.0.1:9/v1", provider="native"),
        environment={"STATIC": "value"},
    ))
    harness._variables = {"RUN_ONLY": "value"}
    runner = FakeTransportRunner()
    harness._runner = runner

    assert harness.listModels() == []

    call = runner.calls[0]
    assert call["cancellation"] is None
    assert call["environment"].get("STATIC") == "value"
    assert "RUN_ONLY" not in call["environment"]


def test_list_models_requires_the_declared_api_key(tmp_path):
    harness = NativeHarness(nativeConfig(
        tmp_path,
        provider=ProviderConfig(
            "http://127.0.0.1:1/v1", "NATIVE_MISSING_KEY", provider="native",
        ),
    ))
    runner = FakeTransportRunner()
    harness._runner = runner

    with pytest.raises(
        RuntimeError, match="Missing API key environment variable",
    ):
        harness.listModels()
    assert runner.calls == []


@pytest.mark.parametrize(
    "stdout,message",
    [
        ({"ok": False, "error": "upstream rejected the key"},
         "upstream rejected the key"),
        ({"ok": True, "body": {"data": "not-a-list"}},
         "no OpenAI-compatible data array"),
        ({"ok": True, "body": {"data": [{"id": "ok"}, "bad"]}},
         "invalid model entry"),
    ],
)
def test_list_models_reports_invalid_results(tmp_path, stdout, message):
    harness = NativeHarness(nativeConfig(tmp_path))
    harness._runner = FakeTransportRunner(stdout=stdout)

    with pytest.raises(RuntimeError, match=message):
        harness.listModels()


def test_list_models_reports_worker_failure_and_timeout(tmp_path):
    failed = NativeHarness(nativeConfig(tmp_path))
    failed._runner = FakeTransportRunner(
        response=ProcessExecution("failed", None, error="worker blew up"),
    )
    with pytest.raises(RuntimeError, match="worker blew up"):
        failed.listModels()

    timedOut = NativeHarness(nativeConfig(tmp_path, requestTimeout=2.5))
    timedOut._runner = FakeTransportRunner(
        response=ProcessExecution("timed_out", None),
    )
    with pytest.raises(RuntimeError, match="timed out after 2.5 seconds"):
        timedOut.listModels()


def assistantCall(identifier="call-1", name="run_command", arguments=None):
    return toolCall(
        identifier, name,
        arguments or {"argv": [sys.executable, "-c", "print('hello')"]},
    )


def customExecutable(tmp_path):
    path = tmp_path / "custom-python"
    path.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' '{\"stdlib\":null,\"platstdlib\":null,"
        "\"LIBDIR\":null,\"LDLIBRARY\":null,\"INSTSONAME\":null,"
        "\"LIBRARY\":null,\"PY3LIBRARY\":null}'\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


def test_custom_executable_is_used_for_models_and_chat_transport(tmp_path):
    executable = customExecutable(tmp_path)
    harness = NativeHarness(nativeConfig(
        tmp_path,
        provider=ProviderConfig("http://127.0.0.1:9/v1", provider="native"),
        executable=str(executable),
    ))
    expected = [str(executable), "-I", str(NativeHarness.transportPath())]

    models = FakeTransportRunner(stdout={"ok": True, "body": {"data": []}})
    harness._runner = models
    assert harness.listModels() == []
    assert models.calls[0]["command"] == expected

    chat = FakeTransportRunner(
        stdout={"ok": True, "body": completion("done")},
    )
    harness._runner = chat
    invoke(harness, contextFor(tmp_path), "task")
    assert harness.succeeded and harness.text == "done"
    assert chat.calls[0]["command"] == expected


@pytest.mark.parametrize(
    "reasoning,expected",
    [(None, None), ("high", "high"), ("minimal", "minimal")],
)
def test_reasoning_is_sent_as_reasoning_effort(
    tmp_path, modelServer, reasoning, expected,
):
    def respond(body, server):
        return 200, completion("ok")

    server = modelServer(respond)
    config = nativeConfig(
        tmp_path, provider=ProviderConfig(server.url + "/v1", provider="native"),
        model=ModelSpec("native", "test/model", reasoning),
    )
    harness = NativeHarness(config)
    invoke(harness, contextFor(tmp_path), "task")

    assert harness.succeeded
    body = server.requests[0]["body"]
    if expected is None:
        assert "reasoning_effort" not in body
    else:
        assert body["reasoning_effort"] == expected


def test_tool_loop_returns_final_text_events_and_replayable_history(
    tmp_path, modelServer,
):
    def respond(body, server):
        if any(message.get("role") == "tool" for message in body["messages"]):
            return 200, completion("done")
        return 200, completion(
            toolCalls=[assistantCall()], finish="tool_calls",
        )

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=["run_command"])
    context = contextFor(tmp_path, "system prompt")
    events = []
    invoke(
        harness, context, "do the work",
        onEvent=lambda kind, content: events.append((kind, content)),
    )

    assert harness.succeeded and harness.text == "done"
    assert len(server.requests) == 2
    first = server.requests[0]["body"]
    assert first["stream"] is False
    assert first["model"] == "test/model"
    assert first["messages"] == [
        {"role": "system", "content": "system prompt"},
        {"role": "user", "content": "do the work"},
    ]
    assert [tool["function"]["name"] for tool in first["tools"]] == [
        "run_command",
    ]
    expected = files("openlibr.agent").joinpath(
        "prompts", "native-run-command.md",
    ).read_text(encoding="utf-8").strip()
    assert first["tools"][0]["function"]["description"] == expected
    assert first["tools"][0]["function"]["parameters"]["properties"]["argv"] == {
        "type": "array", "items": {"type": "string"}, "minItems": 1,
    }
    assert [kind for kind, _ in events] == ["tool", "text"]
    toolEvent = json.loads(events[0][1])
    assert toolEvent["name"] == "run_command"
    assert toolEvent["status"] == "completed"
    assert toolEvent["arguments"]["argv"][0] == sys.executable
    assert toolEvent["output"]["stdout"] == "hello\n"

    history = bodyEntries(context)
    assert [entry.role for entry in history] == [
        "user", "assistant", "tool", "assistant",
    ]
    assert history[1].toolCalls[0].id == "call-1"
    assert history[2].toolCallId == "call-1"
    assert json.loads(history[2].content)["returncode"] == 0


def test_multiple_tool_calls_execute_in_order_and_replay_every_result(
    tmp_path, modelServer,
):
    calls = [
        assistantCall("call-1", arguments={
            "argv": [sys.executable, "-c", "print('one')"],
        }),
        assistantCall("call-2", arguments={
            "argv": [sys.executable, "-c", "print('two')"],
        }),
    ]

    def respond(body, server):
        if any(message.get("role") == "tool" for message in body["messages"]):
            return 200, completion("all done")
        return 200, completion(toolCalls=calls, finish="tool_calls")

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=["run_command"])
    context = contextFor(tmp_path)
    invoke(harness, context, "task")

    assert harness.succeeded and harness.text == "all done"
    history = bodyEntries(context)
    assert [entry.role for entry in history] == [
        "user", "assistant", "tool", "tool", "assistant",
    ]
    assert [entry.toolCallId for entry in history if entry.role == "tool"] == [
        "call-1", "call-2",
    ]
    assert bodyEntries(context)[2].content != bodyEntries(context)[3].content


@pytest.mark.parametrize(
    "allowed,call,message",
    [
        ([], assistantCall(), "not allowed"),
        (["run_command"], assistantCall(arguments={"argv": "echo"}),
         "invalid run_command"),
        (["run_command"], assistantCall(arguments={
            "argv": ["echo"], "extra": 1,
        }), "invalid run_command"),
        (["run_command"], assistantCall(name="shell", arguments={
            "argv": ["echo"],
        }), "not allowed"),
        (["run_command"], assistantCall(arguments={"argv": []}),
         "invalid run_command"),
        (["run_command"], assistantCall(arguments={"argv": [""]}),
         "invalid run_command"),
        (["run_command"], assistantCall(arguments={
            "argv": ["echo", "a\x00b"],
        }), "invalid run_command"),
        (["run_command"], assistantCall(
            arguments='{"argv": ["echo"], "n": 1e999}',
        ), "invalid run_command"),
        (["run_command"], assistantCall(
            arguments='{"argv": ["echo"], "argv": ["bad"]}',
        ), "invalid run_command"),
    ],
)
def test_unauthorized_and_invalid_tools_are_fed_back_without_execution(
    tmp_path, modelServer, allowed, call, message,
):
    def respond(body, server):
        if any(item.get("role") == "tool" for item in body["messages"]):
            return 200, completion("corrected")
        return 200, completion(toolCalls=[call], finish="tool_calls")

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=allowed)
    context = contextFor(tmp_path)
    invoke(harness, context, "task")

    assert harness.succeeded and harness.text == "corrected"
    assert len(server.requests) == 2
    result = server.requests[1]["body"]["messages"][-1]
    assert result["role"] == "tool"
    assert message in json.loads(result["content"])["error"]


def test_no_tools_option_sends_no_tool_definitions(tmp_path, modelServer):
    def respond(body, server):
        return 200, completion("corrected")

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=[])
    context = contextFor(tmp_path)
    invoke(harness, context, "task")
    assert server.requests[0]["body"].get("tools", []) == []


def test_run_command_allows_empty_later_arguments_and_stdin_nul(
    tmp_path, modelServer,
):
    call = assistantCall(arguments={
        "argv": [
            sys.executable, "-c",
            "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
        ],
        "input": "a\x00b",
    })

    def respond(body, server):
        if any(item.get("role") == "tool" for item in body["messages"]):
            return 200, completion("done")
        return 200, completion(toolCalls=[call], finish="tool_calls")

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=["run_command"])
    context = contextFor(tmp_path)
    invoke(harness, context, "task")
    assert harness.succeeded and harness.text == "done"
    result = bodyEntries(context)[2]
    value = json.loads(result.content)
    assert value["returncode"] == 0
    assert "a\x00b" in value["stdout"]


@pytest.mark.parametrize(
    "body,message",
    [
        (completion("partial", finish="length"), "incomplete: length"),
        (completion("filtered", finish="content_filter"),
         "incomplete: content_filter"),
        (completion("odd", finish="unexpected"), "invalid finish reason"),
        (completion(toolCalls=[], finish="tool_calls"), "without requests"),
        ({"choices": []}, "no completion choice"),
        ({"choices": [{"finish_reason": "stop", "message": []}]},
         "no assistant message"),
    ],
)
def test_incomplete_or_invalid_protocol_is_a_failure_without_retry(
    tmp_path, modelServer, body, message,
):
    def respond(request, server):
        return 200, body

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, requestTimeout=2)
    context = contextFor(tmp_path)
    invoke(harness, context, "task")

    assert harness.status == "failed"
    assert message in harness.error
    assert harness.text == ""
    assert len(server.requests) == 1
    assert [entry.role for entry in bodyEntries(context)] == ["user"]


def test_invalid_tool_call_shape_is_a_protocol_failure(tmp_path, modelServer):
    call = assistantCall()
    call["function"]["arguments"] = {"argv": ["echo"]}

    def respond(body, server):
        return 200, completion(toolCalls=[call], finish="tool_calls")

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=["run_command"])
    invoke(harness, contextFor(tmp_path), "task")
    assert harness.status == "failed"
    assert "arguments must be JSON text" in harness.error
    assert len(server.requests) == 1


def test_nonzero_exit_is_a_tool_result_but_infrastructure_failure_stops(
    tmp_path, modelServer,
):
    exitCall = assistantCall(arguments={
        "argv": [
            sys.executable, "-c",
            "import sys; print('bad input', file=sys.stderr); sys.exit(3)",
        ],
    })

    def respond(body, server):
        if any(item.get("role") == "tool" for item in body["messages"]):
            return 200, completion("fixed")
        return 200, completion(toolCalls=[exitCall], finish="tool_calls")

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=["run_command"])
    context = contextFor(tmp_path)
    invoke(harness, context, "task")
    assert harness.succeeded and harness.text == "fixed"
    result = json.loads(bodyEntries(context)[2].content)
    assert result["returncode"] == 3 and result["stderr"] == "bad input\n"

    failureCall = assistantCall(arguments={
        "argv": ["/definitely/not/a/command"],
    })

    def fail(body, server):
        return 200, completion(toolCalls=[failureCall], finish="tool_calls")

    failedServer = modelServer(fail)
    failed = harnessFor(tmp_path, failedServer, allowedTools=["run_command"])
    failedContext = contextFor(tmp_path)
    invoke(failed, failedContext, "task")
    assert failed.status == "failed"
    assert "infrastructure failed" in failed.error
    assert len(failedServer.requests) == 1
    assert [entry.role for entry in bodyEntries(failedContext)] == [
        "user", "assistant", "tool",
    ]


def test_cancellation_fills_unexecuted_tool_calls_and_keeps_a_valid_turn(
    tmp_path, modelServer,
):
    calls = [
        assistantCall("call-1", arguments={
            "argv": [sys.executable, "-c", "print('one')"],
        }),
        assistantCall("call-2"),
        assistantCall("call-3"),
    ]

    def respond(body, server):
        return 200, completion(toolCalls=calls, finish="tool_calls")

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=["run_command"])
    context = contextFor(tmp_path)
    signal = Event()

    def onEvent(kind, content):
        if kind == "tool":
            signal.set()

    invoke(
        harness, context, "task",
        cancellation=signal, onEvent=onEvent,
    )
    assert harness.status == "cancelled"
    history = bodyEntries(context)
    assert [entry.role for entry in history] == [
        "user", "assistant", "tool", "tool", "tool",
    ]
    assert [entry.toolCallId for entry in history if entry.role == "tool"] == [
        "call-1", "call-2", "call-3",
    ]
    assert json.loads(history[-1].content)["status"] == "not_executed"

    def resume(body, server):
        return 200, completion("resumed")

    resumedServer = modelServer(resume)
    resumed = harnessFor(tmp_path, resumedServer, allowedTools=["run_command"])
    invoke(resumed, context, "continue")
    assert resumed.succeeded and resumed.text == "resumed"
    messages = resumedServer.requests[0]["body"]["messages"]
    assert [message["role"] for message in messages] == [
        "user", "assistant", "tool", "tool", "tool", "user",
    ]


def test_observer_failure_stops_further_model_work(tmp_path, modelServer):
    def respond(body, server):
        return 200, completion("real answer")

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server)
    context = contextFor(tmp_path)

    def fail(kind, content):
        raise ValueError("observer failed")

    invoke(harness, context, "task", onEvent=fail)
    assert harness.status == "failed"
    assert "observer failed" in harness.error
    assert harness.text == "real answer"
    assert len(server.requests) == 1
    history = bodyEntries(context)
    assert history[-1].role == "assistant"
    assert history[-1].content == "real answer"


def test_network_failure_and_missing_api_key_are_reported(tmp_path, modelServer):
    def respond(body, server):
        return 200, completion("must not arrive")

    server = modelServer(respond)
    harness = NativeHarness(nativeConfig(
        tmp_path, provider=ProviderConfig("http://127.0.0.1:1", provider="native"),
    ))
    invoke(harness, contextFor(tmp_path), "task")
    assert harness.status == "failed"
    assert "Model HTTP request failed" in harness.error
    assert server.requests == []

    missing = harnessFor(
        tmp_path, server,
        provider=ProviderConfig(
            server.url + "/v1", "NATIVE_TEST_KEY", provider="native",
        ),
    )
    invoke(missing, contextFor(tmp_path), "task")
    assert missing.status == "failed"
    assert "Missing API key environment variable" in missing.error
    assert server.requests == []


def test_api_key_from_configuration_is_sent_without_entering_worker_env(
    tmp_path, modelServer,
):
    def respond(body, server):
        return 200, completion("ok")

    server = modelServer(respond)
    harness = NativeHarness(nativeConfig(
        tmp_path,
        provider=ProviderConfig(
            server.url + "/v1", "NATIVE_TEST_KEY", provider="native",
        ),
        environment={"NATIVE_TEST_KEY": "run-secret"},
    ))
    invoke(harness, contextFor(tmp_path), "task")
    assert harness.succeeded
    assert server.requests[0]["headers"]["Authorization"] == (
        "Bearer run-secret"
    )


def test_capabilities_match_native_features(tmp_path):
    harness = NativeHarness(nativeConfig(
        tmp_path, allowedTools=["run_command"],
    ))
    for feature in (
        "alwaysOn", "nativeTools", "cancellation", "streaming",
        "scopedEnvironment", "loopback",
    ):
        assert harness._supports(feature)
    assert not harness._supports("sessionResume")
    with pytest.raises(ValueError, match="Unknown harness feature"):
        harness._supports("timeout")


@pytest.mark.parametrize("arguments", [
    '{"argv": ["echo", "\\ud800"]}',
    '{"argv": ["echo"], "input": "\\ud800"}',
])
def test_unencodable_tool_input_is_rejected_in_the_model_conversation(
    tmp_path, modelServer, arguments,
):
    def respond(body, server):
        if any(item.get("role") == "tool" for item in body["messages"]):
            return 200, completion("corrected")
        return 200, completion(
            toolCalls=[assistantCall(arguments=arguments)],
            finish="tool_calls",
        )

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=["run_command"])
    events = []
    invoke(
        harness, contextFor(tmp_path), "task",
        onEvent=lambda *event: events.append(event),
    )
    assert harness.succeeded and harness.text == "corrected"
    toolResult = server.requests[1]["body"]["messages"]
    result = next(message for message in toolResult if message["role"] == "tool")
    assert "UTF-8 encodable" in json.loads(result["content"])["error"]
    for _kind, content in events:
        content.encode("utf-8")


@pytest.mark.parametrize("content", [None, "", " \n "])
def test_empty_final_response_does_not_succeed_with_intermediate_text(
    tmp_path, modelServer, content,
):
    def respond(body, server):
        if any(item.get("role") == "tool" for item in body["messages"]):
            return 200, completion(content)
        return 200, completion(
            "I will inspect",
            toolCalls=[assistantCall(arguments={
                "argv": [sys.executable, "-c", "print('result')"],
            })],
            finish="tool_calls",
        )

    server = modelServer(respond)
    harness = harnessFor(tmp_path, server, allowedTools=["run_command"])
    context = contextFor(tmp_path)
    invoke(harness, context, "task")
    assert harness.status == "failed"
    assert "no final text" in harness.error
    assert len(server.requests) == 2
    assert [entry.role for entry in bodyEntries(context)] == [
        "user", "assistant", "tool",
    ]
