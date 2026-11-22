"""OpenCodeHarness protocol behavior through a scripted ProcessRunner."""

import json
from pathlib import Path
import subprocess
from uuid import uuid4

import pytest

from openlibr.agent import AgentConfigBuilder
from openlibr.agent.exec import ProcessExecution
from openlibr.agent.harness import Harness
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.agent.utils import (
    AgentConfig,
    AgentContext,
    ModelEntry,
    ModelSpec,
    ProviderConfig,
    ProviderEntry,
)


pytestmark = pytest.mark.unit


class FakeRunner:
    """Record process requests without starting OpenCode or its children."""

    def __init__(self):
        self.calls = []
        self.versionResponse = ProcessExecution("exited", 0, stdout="1.19.4")
        self.mainResponse = ProcessExecution("exited", 0)
        self.events = ()
        self.onMain = None

    def run(self, command, **options):
        self.calls.append({"command": list(command), **options})
        if "--version" in command:
            return self.versionResponse
        if self.onMain is not None:
            self.onMain(options)
        for event in self.events:
            options["onLine"](
                event if isinstance(event, str) else json.dumps(event)
            )
        return self.mainResponse

    @property
    def mainCalls(self):
        return [
            call for call in self.calls if "--version" not in call["command"]
        ]


def providers(name="vendor", api_key="secret"):
    return ProviderConfig({
        name: ProviderEntry(
            "http://127.0.0.1:9/v1", api_key, (ModelEntry("model"),),
        ),
    })


def modelConfig(value):
    if value is None or isinstance(value, ModelSpec):
        return value
    provider, name = value.split("/", 1) if "/" in value else (
        "opencode", value,
    )
    return ModelSpec(provider, name)


def providerDocument(provider):
    return {
        name: {
            "gateway": entry.gateway,
            "api_key": entry.api_key,
            "models": [
                {
                    key: value
                    for key, value in (
                        ("name", model.name),
                        ("reasoning", model.reasoning),
                        ("context_window", model.context_window),
                        ("max_tokens", model.max_tokens),
                    )
                    if value is not None
                }
                for model in entry.models
            ],
        }
        for name, entry in provider.providers.items()
    }


def config(
    tmp_path, *, model=None, provider_config=None,
    environment=None, config_file=None, database=None, options=None,
    mode="host",
):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    values = dict(environment or {})
    paths = []
    if config_file is not None:
        values["OPENCODE_CONFIG"] = str(config_file)
        paths.append((config_file, False))
    if database is not None:
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        values["OPENCODE_DB"] = str(database)
        paths.append((database, True))
    builder = AgentConfigBuilder()
    if provider_config is not None:
        loaded = AgentConfig.createFrom(
            tmp_path / f"agent-{uuid4().hex}",
            {"provider_config": providerDocument(provider_config)},
            impl=OpenCodeHarness,
        )
        builder = AgentConfigBuilder(loaded)
    builder.harness(OpenCodeHarness)
    if options is not None:
        builder.harness.options(options)
    builder.env.workspace(work)
    builder.env.paths(tuple(paths))
    if values:
        builder.env.env_vals.update(values)
    builder.env.mode(mode)
    resolved = modelConfig(model)
    if resolved is not None:
        builder.model(resolved)
    return builder.build()


def harness(tmp_path, **options):
    return OpenCodeHarness(config(tmp_path, **options))


def test_runtime_config_file_drives_the_process(tmp_path):
    fixedFile = tmp_path / "fixed.jsonc"
    fixedFile.write_text("{}", encoding="utf-8")
    instance = harness(tmp_path, config_file=fixedFile)
    runner = FakeRunner()
    runner.events = [{"type": "text", "part": {"text": "reply"}}]
    instance._runner = runner
    run(instance, loadedContext(tmp_path))

    assert instance.succeeded
    assert runner.calls[0]["command"] == ["opencode", "--version"]
    main = runner.mainCalls[0]
    assert main["command"][0] == "opencode"
    assert instance._config_file == fixedFile.resolve()
    assert "OPENCODE_CONFIG" not in main["environment"]


def test_provider_overlay_injects_provider_and_key(tmp_path):
    instance = harness(
        tmp_path,
        model="vendor/model",
        provider_config=providers("vendor", "secret"),
    )
    runner = FakeRunner()
    runner.events = [{"type": "text", "part": {"text": "reply"}}]
    instance._runner = runner
    run(instance, loadedContext(tmp_path))

    assert instance.succeeded
    environment = runner.mainCalls[0]["environment"]
    overlay = json.loads(environment["OPENCODE_CONFIG_CONTENT"])
    assert overlay["provider"]["vendor"]["options"] == {
        "baseURL": "http://127.0.0.1:9/v1",
        "apiKey": "secret",
    }


def test_list_models_without_a_default_model_exposes_every_provider(tmp_path):
    provider_config = ProviderConfig({
        "vendor": ProviderEntry(
            "http://127.0.0.1:9/v1", "secret",
            (ModelEntry("alpha"), ModelEntry("beta")),
        ),
        "other": ProviderEntry(
            "http://127.0.0.1:8/v1", "other-secret",
            (ModelEntry("gamma"),),
        ),
    })
    instance = harness(tmp_path, provider_config=provider_config)
    runner = FakeRunner()
    runner.mainResponse = ProcessExecution(
        "exited", 0, stdout="vendor/alpha\nvendor/beta\nother/gamma\n",
    )
    instance._runner = runner

    models = instance.listModels()

    assert [(model.provider, model.name) for model in models] == [
        ("vendor", "alpha"), ("vendor", "beta"), ("other", "gamma"),
    ]
    environment = runner.calls[0]["environment"]
    assert "OPENCODE_CONFIG" not in environment
    overlay = json.loads(environment["OPENCODE_CONFIG_CONTENT"])
    assert overlay["provider"]["vendor"]["options"] == {
        "baseURL": "http://127.0.0.1:9/v1", "apiKey": "secret",
    }
    assert overlay["provider"]["other"]["options"] == {
        "baseURL": "http://127.0.0.1:8/v1", "apiKey": "other-secret",
    }


def test_list_models_provider_with_a_model_applies_the_provider_overlay(tmp_path):
    instance = harness(
        tmp_path,
        model="vendor/model",
        provider_config=providers("vendor", "secret"),
    )
    runner = FakeRunner()
    runner.mainResponse = ProcessExecution(
        "exited", 0, stdout="vendor/model\n",
    )
    instance._runner = runner

    models = instance.listModels()

    assert [(model.provider, model.name) for model in models] == [
        ("vendor", "model"),
    ]
    environment = runner.calls[0]["environment"]
    overlay = json.loads(environment["OPENCODE_CONFIG_CONTENT"])
    assert overlay["provider"]["vendor"]["options"] == {
        "baseURL": "http://127.0.0.1:9/v1",
        "apiKey": "secret",
    }


def test_provider_without_a_model_is_rejected(tmp_path):
    instance = harness(tmp_path, provider_config=providers())
    instance._runner = FakeRunner()
    run(instance, loadedContext(tmp_path))

    assert instance.status == "failed"
    assert "requires a model" in instance.error


def test_model_reasoning_maps_to_the_native_variant(tmp_path):
    instance = harness(
        tmp_path, model=ModelSpec("vendor", "model", "high"),
    )
    runner = FakeRunner()
    runner.events = [{"type": "text", "part": {"text": "reply"}}]
    instance._runner = runner
    run(instance, loadedContext(tmp_path))

    assert instance.succeeded
    assert runner.mainCalls[0]["command"][-4:] == [
        "--model", "vendor/model", "--variant", "high",
    ]


def loadedContext(tmp_path, text="Context", session=None):
    context = AgentContext("opencode-context")
    context.setAlwaysOnText(text)
    if session is not None:
        context.setProductSessionID(session)
    return context


def run(harness, context, message="message", **options):
    context.appendUser(message)
    harness._runInContext(context, **options)
    return harness


def bodyEntries(context):
    return [
        entry for entry in context.entries()
        if entry.section == "body"
    ]


def test_append_overlay_preserves_native_file_and_base_prompt(tmp_path):
    file = tmp_path / "custom.jsonc"
    content = '// comment\n{"model":"custom/model","plugin":["./auth.js"]}'
    file.write_text(content, encoding="utf-8")
    database = tmp_path / "state" / "native.db"
    instance = harness(tmp_path, config_file=file, database=str(database))
    runner = FakeRunner()
    instance._runner = runner
    captured = {}

    def onMain(options):
        overlay = json.loads(options["environment"]["OPENCODE_CONFIG_CONTENT"])
        captured["overlay"] = overlay
        captured["context"] = Path(overlay["instructions"][-1]).read_text()
        Path(database).write_text("database")

    runner.onMain = onMain
    runner.events = [
        {"type": "text", "sessionID": "ses_example", "part": {"text": "reply"}},
    ]
    context = loadedContext(tmp_path)
    run(instance, context)

    assert instance.succeeded and instance.text == "reply"
    assert instance.artifacts == {"database": Path(database)}
    assert file.read_text() == content
    assert context.productSessionID == "ses_example"
    assert runner.calls[0]["command"] == ["opencode", "--version"]
    assert runner.calls[0]["timeout"] == 10

    main = runner.mainCalls[0]
    environment = main["environment"]
    assert instance.cfg.env.env_vals["OPENCODE_CONFIG"] == str(file)
    assert instance.cfg.env.env_vals["OPENCODE_DB"] == str(database)
    assert "OPENCODE_CONFIG" not in environment
    assert "OPENCODE_DB" not in environment
    assert captured["overlay"] == {
        "instructions": [captured["overlay"]["instructions"][0]],
    }
    assert captured["context"] == "Context"
    assert main["input"] == "message"
    assert "--agent" not in main["command"]
    assert main["command"][:3] == ["opencode", "run", "--format"]
    assert not Path(captured["overlay"]["instructions"][-1]).exists()


def test_host_mode_without_options_uses_native_defaults(tmp_path):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.events = [
        {"type": "text", "sessionID": "ses_native", "part": {"text": "reply"}},
    ]
    instance._runner = runner
    captured = {}

    def onMain(options):
        captured["environment"] = dict(options["environment"])

    runner.onMain = onMain
    context = loadedContext(tmp_path)
    run(instance, context)

    assert instance.succeeded and instance.text == "reply"
    assert instance.artifacts == {}
    environment = captured["environment"]
    assert "OPENCODE_CONFIG" not in environment
    assert "OPENCODE_DB" not in environment
    overlay = json.loads(environment["OPENCODE_CONFIG_CONTENT"])
    assert "permission" not in overlay
    assert context.productSessionID == "ses_native"


def test_append_preserves_other_native_settings(tmp_path):
    value = json.dumps({"instructions": ["old.md"], "plugins": ["./auth.js"]})
    instance = harness(
        tmp_path, environment={"OPENCODE_CONFIG_CONTENT": value},
    )
    runner = FakeRunner()
    instance._runner = runner
    captured = {}

    def onMain(options):
        captured["overlay"] = json.loads(
            options["environment"]["OPENCODE_CONFIG_CONTENT"]
        )

    runner.onMain = onMain
    run(instance, loadedContext(tmp_path))
    overlay = captured["overlay"]
    assert overlay["instructions"][0] == "old.md"
    assert len(overlay["instructions"]) == 2
    assert overlay["plugins"] == ["./auth.js"]


def test_list_models_runs_a_bounded_scoped_models_command(tmp_path):
    configFile = tmp_path / "opencode.json"
    configFile.write_text("{}", encoding="utf-8")
    instance = harness(tmp_path, config_file=configFile)
    runner = FakeRunner()
    runner.mainResponse = ProcessExecution(
        "exited", 0,
        stdout=(
            "vendor/model\nvendor2/name2\nvendor/model\n\n   \n"
        ),
    )
    instance._runner = runner

    models = instance.listModels()

    assert [(model.provider, model.name) for model in models] == [
        ("vendor", "model"), ("vendor2", "name2"),
    ]
    assert runner.calls[0]["command"] == ["opencode", "--version"]
    assert len(runner.calls) == 2
    call = runner.calls[1]
    assert call["command"] == ["opencode", "models"]
    assert call.get("environment") is None
    assert instance.cfg.env.env_vals["OPENCODE_CONFIG"] == str(configFile)
    assert call["timeout"] == 10
    assert call["input"] == ""


@pytest.mark.parametrize(
    "response,message",
    [
        (ProcessExecution("exited", 0, stdout="1.19.3"),
         r"1\.19\.4 or newer"),
        (ProcessExecution("exited", 0, stdout="1.19.4-rc.1"),
         "could not be determined"),
        (ProcessExecution("failed", None, error="opencode is missing"),
         "opencode is missing"),
        (ProcessExecution("timed_out", None), "timed out"),
    ],
)
def test_list_models_verifies_the_version_before_discovery(
    tmp_path, response, message,
):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.versionResponse = response
    runner.mainResponse = ProcessExecution(
        "exited", 0, stdout="vendor/model\n",
    )
    instance._runner = runner

    with pytest.raises(RuntimeError, match=message):
        instance.listModels()

    assert all(
        call["command"] != ["opencode", "models"] for call in runner.calls
    )


@pytest.mark.parametrize("line", ["not-a-model", " /empty", "empty/"])
def test_list_models_rejects_malformed_entries(tmp_path, line):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.mainResponse = ProcessExecution(
        "exited", 0, stdout=f"vendor/model\n{line}\n",
    )
    instance._runner = runner

    with pytest.raises(RuntimeError, match="malformed entry"):
        instance.listModels()


@pytest.mark.parametrize(
    "response,message",
    [
        (ProcessExecution("exited", 2), "exited with code 2"),
        (ProcessExecution("timed_out", None), "timed out after 10 seconds"),
        (ProcessExecution("failed", None, error="native failure"),
         "native failure"),
        (ProcessExecution("cancelled", None), "cancelled"),
    ],
)
def test_list_models_reports_process_failures(tmp_path, response, message):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.mainResponse = response
    instance._runner = runner

    with pytest.raises(RuntimeError, match=message):
        instance.listModels()


def test_session_resume_uses_context_and_writes_back_the_new_session(tmp_path):
    observed = []
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.events = [
        {"type": "text", "sessionID": "ses_example", "part": {"text": "reply"}},
    ]
    instance._runner = runner
    context = loadedContext(tmp_path, session="ses_previous")
    run(
        instance, context, onEvent=lambda kind, text: observed.append((kind, text)),
        environment={"CALL_VALUE": "value"},
    )
    assert runner.mainCalls[0]["command"][-2:] == [
        "--session", "ses_previous",
    ]
    assert "CALL_VALUE" not in runner.mainCalls[0]["environment"]
    assert observed == [("text", "reply")]
    assert context.productSessionID == "ses_example"


def test_successful_run_writes_the_final_assistant_text_back(tmp_path):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.events = [
        {"type": "text", "part": {"text": "first"}},
        {"type": "text", "part": {"text": "second"}},
    ]
    instance._runner = runner
    context = loadedContext(tmp_path)
    run(instance, context)

    assert instance.succeeded and instance.text == "first\nsecond"
    entries = bodyEntries(context)
    assert [entry.role for entry in entries] == ["user", "assistant"]
    assert entries[-1].content == "first\nsecond"


def test_each_run_appends_one_assistant_entry_to_the_same_context(tmp_path):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.events = [{"type": "text", "part": {"text": "first reply"}}]
    instance._runner = runner
    context = loadedContext(tmp_path)
    run(instance, context)

    runner.events = [{"type": "text", "part": {"text": "second reply"}}]
    run(instance, context, message="next message")

    entries = bodyEntries(context)
    assert [entry.role for entry in entries] == [
        "user", "assistant", "user", "assistant",
    ]
    assert [entry.content for entry in entries] == [
        "message", "first reply", "next message", "second reply",
    ]


def test_failed_run_without_text_appends_no_assistant_entry(tmp_path):
    instance = harness(tmp_path)
    runner = FakeRunner()
    instance._runner = runner
    context = loadedContext(tmp_path)
    run(instance, context)

    assert instance.status == "failed"
    assert [entry.role for entry in bodyEntries(context)] == ["user"]


def test_failed_run_with_partial_text_keeps_the_assistant_entry(tmp_path):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.events = [{"type": "text", "part": {"text": "partial"}}]
    runner.mainResponse = ProcessExecution(
        "exited", 3, error="Process exited with code 3",
    )
    instance._runner = runner
    context = loadedContext(tmp_path)
    run(instance, context)

    assert instance.status == "failed"
    entries = bodyEntries(context)
    assert [entry.role for entry in entries] == ["user", "assistant"]
    assert entries[-1].content == "partial"


def test_session_resume_requires_a_native_id(tmp_path):
    invalid = harness(tmp_path)
    runner = FakeRunner()
    invalid._runner = runner
    run(invalid, loadedContext(tmp_path, session="invalid"))
    assert invalid.status == "failed" and "Invalid native session id" in invalid.error
    assert runner.mainCalls == []


def opencodeScript(directory, output, *, exitCode=0):
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "opencode"
    script.write_text(
        f"#!/bin/sh\nprintf '%s\\n' '{output}'\nexit {exitCode}\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


@pytest.mark.parametrize("version", ["1.19.4", "1.19.5", "1.19.10"])
def test_validate_accepts_the_minimum_or_a_newer_version(tmp_path, version):
    binDirectory = tmp_path / "bin"
    opencodeScript(binDirectory, version)
    cfg = config(tmp_path, environment={"PATH": str(binDirectory)})

    Harness.validate(cfg)


@pytest.mark.parametrize("version", ["1.19.3", "1.18.20"])
def test_validate_rejects_an_older_version(tmp_path, version):
    binDirectory = tmp_path / "bin"
    opencodeScript(binDirectory, version)

    with pytest.raises(ValueError, match=r"1\.19\.4 or newer"):
        config(tmp_path, environment={"PATH": str(binDirectory)})


def test_validate_rejects_an_unparseable_version(tmp_path):
    binDirectory = tmp_path / "bin"
    opencodeScript(binDirectory, "opencode nightly")

    with pytest.raises(ValueError, match="could not be determined"):
        config(tmp_path, environment={"PATH": str(binDirectory)})


def test_validate_rejects_a_failed_version_probe(tmp_path):
    binDirectory = tmp_path / "bin"
    opencodeScript(binDirectory, "1.19.5", exitCode=2)

    with pytest.raises(ValueError, match="exited with status 2"):
        config(tmp_path, environment={"PATH": str(binDirectory)})


@pytest.mark.parametrize(
    "output", ["1.19.4-rc.1", "1.19.4.1", "1.19.4+build", "opencode nightly"],
)
def test_validate_rejects_unstable_or_garbled_versions(tmp_path, output):
    binDirectory = tmp_path / "bin"
    opencodeScript(binDirectory, output)

    with pytest.raises(ValueError, match="could not be determined"):
        config(tmp_path, environment={"PATH": str(binDirectory)})


def test_validate_does_not_execute_the_product_on_the_host_for_sandbox(
    tmp_path, monkeypatch,
):
    def forbidden(*args, **kwargs):
        raise AssertionError("sandbox validation ran the product on the host")

    monkeypatch.setattr(subprocess, "run", forbidden)
    cfg = config(tmp_path, mode="sandbox")
    Harness.validate(cfg)


@pytest.mark.parametrize("version", ["1.19.4", "1.19.5", "1.19.10"])
def test_version_probe_accepts_the_minimum_or_a_newer_version(tmp_path, version):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.versionResponse = ProcessExecution("exited", 0, stdout=version)
    runner.events = [{"type": "text", "part": {"text": "reply"}}]
    instance._runner = runner
    run(instance, loadedContext(tmp_path))

    assert instance.succeeded
    assert len(runner.mainCalls) == 1


def test_version_probe_mismatch_stops_before_the_native_session(tmp_path):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.versionResponse = ProcessExecution("exited", 0, stdout="1.19.3")
    instance._runner = runner
    run(instance, loadedContext(tmp_path))
    assert instance.status == "failed" and "1.19.4" in instance.error
    assert runner.mainCalls == []


def test_version_probe_unparseable_output_fails_closed(tmp_path):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.versionResponse = ProcessExecution(
        "exited", 0, stdout="opencode nightly",
    )
    instance._runner = runner
    run(instance, loadedContext(tmp_path))
    assert instance.status == "failed"
    assert "could not be determined" in instance.error
    assert runner.mainCalls == []


def test_version_probe_timeout_is_bounded_and_maps_to_failed(tmp_path):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.versionResponse = ProcessExecution(
        "timed_out", None, error="probe timed out",
    )
    instance._runner = runner
    run(instance, loadedContext(tmp_path))
    assert instance.status == "failed" and "timed out" in instance.error
    assert runner.mainCalls == []


@pytest.mark.parametrize(
    "events,response,message",
    [
        ((), ProcessExecution("exited", 0), "No OpenCode events received"),
        (("not-json",), ProcessExecution("exited", 0), "Expecting value"),
        (
            ({"type": "error", "error": {"data": {"message": "native failure"}}},),
            ProcessExecution("exited", 0), "native failure",
        ),
        (
            ({"type": "text", "part": {"text": "reply"}},),
            ProcessExecution(
                "exited", 3, error="Process exited with code 3",
            ),
            "exited with code 3",
        ),
    ],
)
def test_failed_or_malformed_native_output_cannot_succeed(
    tmp_path, events, response, message,
):
    instance = harness(tmp_path)
    runner = FakeRunner()
    runner.events = events
    runner.mainResponse = response
    instance._runner = runner
    run(instance, loadedContext(tmp_path))
    assert instance.status == "failed"
    assert message in instance.error


def test_invalid_overlays_are_failures_not_partial_runs(tmp_path):
    append = harness(
        tmp_path, environment={"OPENCODE_CONFIG_CONTENT": '{"instructions":[1]}'},
    )
    runner = FakeRunner()
    append._runner = runner
    run(append, loadedContext(tmp_path))
    assert append.status == "failed"
    assert "array of path or URL strings" in append.error


def test_replace_mode_uses_explicit_agent_and_permissions(tmp_path):
    instance = harness(
        tmp_path,
        options={
            "agent": "custom-agent",
            "promptMode": "replace",
            "permissions": {"*": "deny", "read": {"**/allowed.txt": "allow"}},
        },
    )
    runner = FakeRunner()
    runner.events = [{"type": "text", "part": {"text": "reply"}}]
    instance._runner = runner
    run(instance, loadedContext(tmp_path))

    assert instance.succeeded
    main = runner.mainCalls[0]
    assert main["command"][main["command"].index("--agent") + 1] == "custom-agent"
    overlay = json.loads(main["environment"]["OPENCODE_CONFIG_CONTENT"])
    assert overlay["permission"] == {
        "*": "deny", "read": {"**/allowed.txt": "allow"},
    }
    agent = overlay["agents"]["custom-agent"]
    assert agent["mode"] == "primary"
    assert agent["system"] == "Context"


@pytest.mark.parametrize(
    "options,message",
    [
        ({"unknown": True}, "Unsupported OpenCode harness options"),
        ({"promptMode": "other"}, "promptMode must be append or replace"),
        ({"agent": ""}, "agent must be a nonempty"),
        ({"permissions": "sometimes"}, "must be allow, deny or ask"),
        ({"permissions": ["allow"]}, "native object"),
        ({"permissions": {"read": "sometimes"}}, "must be allow, deny or ask"),
    ],
)
def test_invalid_options_fail_closed(tmp_path, options, message):
    with pytest.raises(ValueError, match=message):
        harness(tmp_path, options=options)


def test_prerequisite_path_uses_the_configured_environment_path(
    tmp_path, monkeypatch,
):
    host = tmp_path / "host"
    host.mkdir()
    hostExecutable = host / "opencode"
    hostExecutable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    hostExecutable.chmod(0o755)
    monkeypatch.setenv("PATH", str(host))
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    executable = isolated / "opencode"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o755)

    cfg = config(
        tmp_path, environment={"PATH": str(isolated)}, mode="sandbox",
    )
    assert OpenCodeHarness.prerequisitePaths(cfg) == (
        ("CLI executable", executable),
    )


def test_prerequisite_path_uses_the_ambient_path_without_a_configured_path(
    tmp_path, monkeypatch,
):
    host = tmp_path / "host"
    host.mkdir()
    hostExecutable = host / "opencode"
    hostExecutable.write_text("#!/bin/sh\necho 1.19.4\n", encoding="utf-8")
    hostExecutable.chmod(0o755)
    monkeypatch.setenv("PATH", str(host))

    for mode in ("host", "sandbox"):
        cfg = config(
            tmp_path, environment={"EXPLICIT": "value"}, mode=mode,
        )
        assert OpenCodeHarness.prerequisitePaths(cfg) == (
            ("CLI executable", hostExecutable),
        )
