"""OpenCodeHarness protocol behavior through a scripted ProcessRunner."""

import json
from pathlib import Path
import sys
from threading import Event, Thread

import pytest

from openlibr.agent import AgentConfigBuilder
from openlibr.agent.exec import EnvironmentPolicy, ProcessExecution
from openlibr.agent.harness import Harness
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.agent.utils import (
    AgentConfig,
    AgentContext,
    HarnessConfig,
    ModelSpec,
    PathConfig,
    ProviderConfig,
)


pytestmark = pytest.mark.integration


def test_prepared_null_file_survives_to_builder_and_repeated_prepare(
    tmp_path, monkeypatch,
):
    product = tmp_path / "ambient" / "opencode"
    product.mkdir(parents=True)
    (product / "opencode.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(product.parent))
    monkeypatch.delenv("OPENCODE_CONFIG", raising=False)
    builder = AgentConfigBuilder().harness(OpenCodeHarness)
    first = Harness.prepare(
        builder, paths={"opencodeConfig": None}, configDirectory=tmp_path,
    )
    second = Harness.prepare(first.toBuilder())
    assert first.harness.config_file is None
    assert second.harness.config_file is None
    assert first.harness.environment == second.harness.environment
    assert first.harness.options == second.harness.options
    assert "OPENCODE_CONFIG" not in builder.harness.environment()


def test_plain_host_prepare_uses_ambient_defaults_without_changing_source(
    tmp_path, monkeypatch,
):
    product = tmp_path / "ambient" / "opencode"
    product.mkdir(parents=True)
    native = product / "opencode.json"
    native.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(product.parent))
    monkeypatch.delenv("OPENCODE_CONFIG", raising=False)
    builder = AgentConfigBuilder().harness(OpenCodeHarness)
    prepared = Harness.prepare(builder)
    assert prepared.harness.config_file == native
    assert builder.harness.config_file() is None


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


def executionPolicy(tmp_path, *, persist_sessions=True):
    return EnvironmentPolicy(
        mode="host",
        temp_root=tmp_path / "private-runs",
        artifact_directory=tmp_path / "exports",
        workspace_access="read-write",
        persist_sessions=persist_sessions,
    )


def modelConfig(value, harness="opencode"):
    if value is None or isinstance(value, ModelSpec):
        return value
    provider, name = value.split("/", 1) if "/" in value else (harness, value)
    return ModelSpec(provider, name)


def config(tmp_path, *, persistent=True, environment=None, **options):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    executable = options.pop("executable", sys.executable)
    config_file = options.pop("config_file", None)
    return AgentConfig(
        PathConfig(work, tmp_path / "adapter"),
        environment or {},
        executionPolicy(tmp_path, persist_sessions=persistent),
        HarnessConfig(
            OpenCodeHarness, options,
            executable=executable, config_file=config_file,
        ),
    )


def groupConfig(tmp_path, *, model=None, options=None, **settings):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    settings = dict(settings)
    if "executable" not in settings:
        settings["executable"] = sys.executable
    selected = modelConfig(model)
    return AgentConfig(
        PathConfig(work, tmp_path / "adapter"),
        {},
        executionPolicy(tmp_path),
        HarnessConfig(OpenCodeHarness, options or {}, **settings),
        model=selected,
    )


def assembledOpenCodeConfig(tmp_path, monkeypatch, *, environment=None):
    monkeypatch.delenv("OPENCODE_CONFIG", raising=False)
    monkeypatch.delenv("OPENCODE_DB", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    for key, value in (environment or {}).items():
        monkeypatch.setenv(key, value)
    builder = AgentConfigBuilder().harness(OpenCodeHarness)
    OpenCodeHarness._configure(builder)
    return builder.build()


def test_assemble_config_skips_absent_environment_files(tmp_path, monkeypatch):
    config = assembledOpenCodeConfig(tmp_path, monkeypatch)
    options = config.harness.options

    assert config.harness.config_file is None
    assert "database" not in options


def test_assemble_config_uses_the_only_xdg_native_config(tmp_path, monkeypatch):
    base = tmp_path / "config" / "opencode"
    base.mkdir(parents=True)
    configFile = base / "opencode.json"
    configFile.write_text("{}", encoding="utf-8")

    config = assembledOpenCodeConfig(tmp_path, monkeypatch)

    assert config.harness.config_file == configFile.resolve()


def test_assemble_config_skips_ambiguous_xdg_native_configs(
    tmp_path, monkeypatch,
):
    base = tmp_path / "config" / "opencode"
    base.mkdir(parents=True)
    (base / "opencode.json").write_text("{}", encoding="utf-8")
    (base / "opencode.jsonc").write_text("{}", encoding="utf-8")

    config = assembledOpenCodeConfig(tmp_path, monkeypatch)

    assert config.harness.config_file is None


def test_assemble_config_environment_overrides_xdg_defaults(
    tmp_path, monkeypatch,
):
    base = tmp_path / "config" / "opencode"
    base.mkdir(parents=True)
    (base / "opencode.json").write_text("{}", encoding="utf-8")
    data = tmp_path / "data" / "opencode"
    data.mkdir(parents=True)
    (data / "opencode.db").write_text("", encoding="utf-8")
    configFile = tmp_path / "custom.json"
    configFile.write_text("{}", encoding="utf-8")
    database = tmp_path / "custom.db"

    config = assembledOpenCodeConfig(
        tmp_path,
        monkeypatch,
        environment={
            "OPENCODE_CONFIG": str(configFile),
            "OPENCODE_DB": str(database),
        },
    )

    assert config.harness.config_file == configFile.resolve()
    assert config.harness.options["database"] == str(database.resolve())


def test_assemble_config_skips_the_memory_database(tmp_path, monkeypatch):
    data = tmp_path / "data" / "opencode"
    data.mkdir(parents=True)
    (data / "opencode.db").write_text("", encoding="utf-8")

    config = assembledOpenCodeConfig(
        tmp_path, monkeypatch, environment={"OPENCODE_DB": ":memory:"},
    )

    assert "database" not in config.harness.options


def test_assemble_config_uses_the_default_xdg_database(tmp_path, monkeypatch):
    data = tmp_path / "data" / "opencode"
    data.mkdir(parents=True)
    database = data / "opencode.db"
    database.write_text("", encoding="utf-8")

    config = assembledOpenCodeConfig(tmp_path, monkeypatch)

    assert config.harness.options["database"] == str(database.resolve())


def test_assemble_config_keeps_an_explicit_config_file(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENCODE_CONFIG", raising=False)
    monkeypatch.delenv("OPENCODE_DB", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    base = tmp_path / "config" / "opencode"
    base.mkdir(parents=True)
    (base / "opencode.json").write_text("{}", encoding="utf-8")
    explicit = tmp_path / "explicit.json"
    explicit.write_text("{}", encoding="utf-8")

    builder = (
        AgentConfigBuilder()
        .harness(OpenCodeHarness)
        .harness.config_file(str(explicit))
    )
    OpenCodeHarness._configure(builder)

    assert builder.build().harness.config_file == explicit.resolve()


def test_fixed_executable_and_config_file_drive_the_process(tmp_path):
    fixedFile = tmp_path / "fixed.jsonc"
    fixedFile.write_text("{}", encoding="utf-8")
    instance = OpenCodeHarness(groupConfig(
        tmp_path,
        executable=sys.executable,
        config_file=str(fixedFile),
    ))
    runner = FakeRunner()
    runner.events = [{"type": "text", "part": {"text": "reply"}}]
    instance._runner = runner
    run(instance, loadedContext(tmp_path))

    assert instance.succeeded
    assert runner.calls[0]["command"] == [sys.executable, "--version"]
    main = runner.mainCalls[0]
    assert main["command"][0] == sys.executable
    assert main["environment"]["OPENCODE_CONFIG"] == str(fixedFile.resolve())


def test_legacy_executable_and_config_file_options_are_rejected(tmp_path):
    legacyFile = tmp_path / "legacy.json"
    legacyFile.write_text("{}", encoding="utf-8")
    for options in (
        {"executable": "/legacy/opencode"},
        {"configFile": str(legacyFile)},
    ):
        with pytest.raises(ValueError, match="Unknown opencode option"):
            OpenCodeHarness(groupConfig(tmp_path, options=options))


def test_provider_overlay_injects_provider_and_removes_the_api_key(tmp_path):
    instance = OpenCodeHarness(groupConfig(
        tmp_path,
        model="vendor/model",
        provider=ProviderConfig(
            "http://127.0.0.1:9/v1", "TEST_API_KEY", provider="vendor",
        ),
    ))
    runner = FakeRunner()
    runner.events = [{"type": "text", "part": {"text": "reply"}}]
    instance._runner = runner
    run(
        instance, loadedContext(tmp_path),
        environment={"TEST_API_KEY": "secret"},
    )

    assert instance.succeeded
    environment = runner.mainCalls[0]["environment"]
    overlay = json.loads(environment["OPENCODE_CONFIG_CONTENT"])
    assert overlay["provider"]["vendor"]["options"] == {
        "baseURL": "http://127.0.0.1:9/v1",
        "apiKey": "secret",
    }
    assert "TEST_API_KEY" not in environment


def test_list_models_provider_without_a_model_uses_the_native_catalog(tmp_path):
    instance = OpenCodeHarness(groupConfig(
        tmp_path,
        provider=ProviderConfig(
            "http://127.0.0.1:9/v1", "TEST_API_KEY", provider="vendor",
        ),
    ))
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
    assert "OPENCODE_CONFIG" not in environment
    assert "OPENCODE_CONFIG_CONTENT" not in environment


def test_list_models_provider_with_a_model_applies_the_provider_overlay(tmp_path):
    instance = OpenCodeHarness(groupConfig(
        tmp_path,
        model="vendor/model",
        provider=ProviderConfig(
            "http://127.0.0.1:9/v1", "TEST_API_KEY", provider="vendor",
        ),
        environment={"TEST_API_KEY": "secret"},
    ))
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
    assert "TEST_API_KEY" not in environment


def test_list_models_provider_with_a_model_requires_the_api_key(tmp_path):
    instance = OpenCodeHarness(groupConfig(
        tmp_path,
        model="vendor/model",
        provider=ProviderConfig(
            "http://127.0.0.1:9/v1", "TEST_API_KEY", provider="vendor",
        ),
    ))
    instance._runner = FakeRunner()

    with pytest.raises(RuntimeError, match="Missing API key"):
        instance.listModels()


def test_provider_without_a_model_is_rejected(tmp_path):
    instance = OpenCodeHarness(groupConfig(
        tmp_path,
        provider=ProviderConfig("http://127.0.0.1:9/v1", provider="vendor"),
    ))
    instance._runner = FakeRunner()
    run(instance, loadedContext(tmp_path))

    assert instance.status == "failed"
    assert "requires a model" in instance.error


def test_provider_id_is_required_before_saving(tmp_path):
    with pytest.raises(TypeError, match="provider"):
        ProviderConfig("http://127.0.0.1:9/v1")


def test_provider_must_match_the_model_provider(tmp_path):
    with pytest.raises(ValueError, match="does not match"):
        OpenCodeHarness(groupConfig(
            tmp_path,
            model="other/model",
            provider=ProviderConfig("http://127.0.0.1:9/v1", provider="vendor"),
        ))


def test_model_reasoning_maps_to_the_native_variant(tmp_path):
    instance = OpenCodeHarness(groupConfig(
        tmp_path, model=ModelSpec("vendor", "model", "high"),
    ))
    runner = FakeRunner()
    runner.events = [{"type": "text", "part": {"text": "reply"}}]
    instance._runner = runner
    run(instance, loadedContext(tmp_path))

    assert instance.succeeded
    assert runner.mainCalls[0]["command"][-4:] == [
        "--model", "vendor/model", "--variant", "high",
    ]


def loadedContext(tmp_path, text="Context", session=None):
    context = AgentContext("opencode-context", tmp_path / "work")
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
        entry for entry in context._body.entries()
        if entry.section == "body"
    ]


def test_append_overlay_preserves_native_file_and_base_prompt(tmp_path):
    file = tmp_path / "custom.jsonc"
    content = '// comment\n{"model":"custom/model","plugin":["./auth.js"]}'
    file.write_text(content)
    database = tmp_path / "state" / "native.db"
    instance = OpenCodeHarness(config(
        tmp_path, config_file=str(file), database=str(database),
    ))
    runner = FakeRunner()
    instance._runner = runner
    captured = {}

    def onMain(options):
        overlay = json.loads(options["environment"]["OPENCODE_CONFIG_CONTENT"])
        captured["overlay"] = overlay
        captured["context"] = Path(overlay["instructions"][-1]).read_text()
        Path(options["environment"]["OPENCODE_DB"]).write_text("database")

    runner.onMain = onMain
    runner.events = [
        {"type": "text", "sessionID": "ses_example", "part": {"text": "reply"}},
    ]
    context = loadedContext(tmp_path)
    run(instance, context)

    assert instance.succeeded and instance.text == "reply"
    assert instance.artifacts == {"database": database.resolve()}
    assert file.read_text() == content
    assert context.productSessionID == "ses_example"
    assert runner.calls[0]["command"] == [sys.executable, "--version"]
    assert runner.calls[0]["timeout"] == 10

    main = runner.mainCalls[0]
    environment = main["environment"]
    assert environment["OPENCODE_CONFIG"] == str(file.resolve())
    assert environment["OPENCODE_DB"] == str(database.resolve())
    assert captured["overlay"] == {
        "instructions": [captured["overlay"]["instructions"][0]],
    }
    assert captured["context"] == "Context"
    assert main["input"] == "message"
    assert "--agent" not in main["command"]
    assert main["command"][:3] == [sys.executable, "run", "--format"]
    assert not Path(captured["overlay"]["instructions"][-1]).exists()


def test_host_mode_without_options_uses_native_defaults(tmp_path):
    instance = OpenCodeHarness(config(tmp_path))
    assert instance._execution.requirements.statePaths == {}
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


def test_replace_overlay_uses_the_explicit_native_agent_slot(tmp_path):
    instance = OpenCodeHarness(config(
        tmp_path, promptMode="replace", agent="custom",
    ))
    runner = FakeRunner()
    runner.events = [
        {"type": "text", "part": {"text": "reply"}},
    ]
    instance._runner = runner
    run(instance, loadedContext(tmp_path))
    assert instance.succeeded

    main = runner.mainCalls[0]
    overlay = json.loads(main["environment"]["OPENCODE_CONFIG_CONTENT"])
    assert overlay == {
        "agents": {"custom": {"mode": "primary", "system": "Context"}},
    }
    assert main["command"][-4:-2] == ["--agent", "custom"]


def test_explicit_always_on_file_is_written_and_referenced(tmp_path):
    alwaysOn = tmp_path / "state" / "AGENTS.md"
    instance = OpenCodeHarness(config(tmp_path, alwaysOnFile=str(alwaysOn)))
    runner = FakeRunner()
    instance._runner = runner
    captured = {}

    def onMain(options):
        overlay = json.loads(options["environment"]["OPENCODE_CONFIG_CONTENT"])
        captured["overlay"] = overlay
        captured["context"] = Path(overlay["instructions"][-1]).read_text()

    runner.onMain = onMain
    run(instance, loadedContext(tmp_path, "System text"))
    assert captured["overlay"]["instructions"] == [str(alwaysOn.resolve())]
    assert captured["context"] == "System text"
    assert alwaysOn.read_text() == "System text"


def test_append_preserves_other_native_settings(tmp_path):
    value = json.dumps({"instructions": ["old.md"], "plugins": ["./auth.js"]})
    instance = OpenCodeHarness(config(
        tmp_path, environment={"OPENCODE_CONFIG_CONTENT": value},
    ))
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


@pytest.mark.parametrize("mode", ["append", "replace"])
def test_permissions_use_the_engine_supported_v1_key(tmp_path, mode):
    permissions = {"*": "deny", "bash": "allow"}
    instance = OpenCodeHarness(config(
        tmp_path, promptMode=mode, permissions=permissions,
    ))
    runner = FakeRunner()
    instance._runner = runner
    captured = {}

    def onMain(options):
        captured["overlay"] = json.loads(
            options["environment"]["OPENCODE_CONFIG_CONTENT"]
        )

    runner.onMain = onMain
    run(instance, loadedContext(tmp_path))
    assert captured["overlay"]["permission"] == permissions
    assert "permissions" not in captured["overlay"]


def test_list_models_runs_a_bounded_scoped_models_command(tmp_path):
    configFile = tmp_path / "opencode.json"
    configFile.write_text("{}", encoding="utf-8")
    instance = OpenCodeHarness(config(tmp_path, config_file=str(configFile)))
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
    assert len(runner.calls) == 1
    call = runner.calls[0]
    assert call["command"] == [sys.executable, "models"]
    assert call["cwd"] == (tmp_path / "work").resolve()
    assert call["environment"]["PWD"] == str((tmp_path / "work").resolve())
    assert call["environment"]["OPENCODE_CONFIG"] == str(configFile.resolve())
    assert call["timeout"] == 10
    assert call["input"] == ""


@pytest.mark.parametrize("line", ["not-a-model", " /empty", "empty/"])
def test_list_models_rejects_malformed_entries(tmp_path, line):
    instance = OpenCodeHarness(config(tmp_path))
    runner = FakeRunner()
    runner.mainResponse = ProcessExecution(
        "exited", 0, stdout=f"vendor/model\n{line}\n",
    )
    instance._runner = runner

    with pytest.raises(RuntimeError, match="malformed entry"):
        instance.listModels()


def test_list_models_is_rejected_while_run_is_in_progress(tmp_path):
    instance = OpenCodeHarness(config(tmp_path))
    runner = FakeRunner()
    instance._runner = runner
    started, release = Event(), Event()

    def onMain(options):
        started.set()
        assert release.wait(5)

    runner.onMain = onMain
    errors = []

    def execute():
        try:
            run(instance, loadedContext(tmp_path))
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
            instance.listModels()
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert errors == []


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
    instance = OpenCodeHarness(config(tmp_path))
    runner = FakeRunner()
    runner.mainResponse = response
    instance._runner = runner

    with pytest.raises(RuntimeError, match=message):
        instance.listModels()


def test_session_resume_uses_context_and_writes_back_the_new_session(tmp_path):
    observed = []
    instance = OpenCodeHarness(config(tmp_path))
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
    assert runner.mainCalls[0]["environment"]["CALL_VALUE"] == "value"
    assert observed == [("text", "reply")]
    assert context.productSessionID == "ses_example"


def test_successful_run_writes_the_final_assistant_text_back(tmp_path):
    instance = OpenCodeHarness(config(tmp_path))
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
    instance = OpenCodeHarness(config(tmp_path))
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
    instance = OpenCodeHarness(config(tmp_path))
    runner = FakeRunner()
    instance._runner = runner
    context = loadedContext(tmp_path)
    run(instance, context)

    assert instance.status == "failed"
    assert [entry.role for entry in bodyEntries(context)] == ["user"]


def test_failed_run_with_partial_text_keeps_the_assistant_entry(tmp_path):
    instance = OpenCodeHarness(config(tmp_path))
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


def test_session_resume_requires_persistence_and_a_native_id(tmp_path):
    instance = OpenCodeHarness(config(tmp_path, persistent=False))
    instance._runner = FakeRunner()
    run(instance, loadedContext(tmp_path, session="ses_previous"))
    assert instance.status == "unsupported"
    assert "sessionResume" in instance.error

    invalid = OpenCodeHarness(config(tmp_path))
    runner = FakeRunner()
    invalid._runner = runner
    run(invalid, loadedContext(tmp_path, session="invalid"))
    assert invalid.status == "failed" and "Invalid native session id" in invalid.error
    assert runner.mainCalls == []


def test_version_probe_mismatch_stops_before_the_native_session(tmp_path):
    instance = OpenCodeHarness(config(tmp_path))
    runner = FakeRunner()
    runner.versionResponse = ProcessExecution("exited", 0, stdout="0.0.0")
    instance._runner = runner
    run(instance, loadedContext(tmp_path))
    assert instance.status == "failed" and "1.19.4" in instance.error
    assert runner.mainCalls == []


def test_version_probe_timeout_is_bounded_and_maps_to_failed(tmp_path):
    instance = OpenCodeHarness(config(tmp_path))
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
    instance = OpenCodeHarness(config(tmp_path))
    runner = FakeRunner()
    runner.events = events
    runner.mainResponse = response
    instance._runner = runner
    run(instance, loadedContext(tmp_path))
    assert instance.status == "failed"
    assert message in instance.error
    assert not list((tmp_path / "private-runs").iterdir())


def test_invalid_overlays_are_failures_not_partial_runs(tmp_path):
    append = OpenCodeHarness(config(
        tmp_path, environment={"OPENCODE_CONFIG_CONTENT": '{"instructions":[1]}'},
    ))
    runner = FakeRunner()
    append._runner = runner
    run(append, loadedContext(tmp_path))
    assert append.status == "failed"
    assert "array of path or URL strings" in append.error

    replace = OpenCodeHarness(config(
        tmp_path, promptMode="replace",
        environment={"OPENCODE_CONFIG_CONTENT": '{"agents":{"custom":[]}}'},
        agent="custom",
    ))
    replace._runner = FakeRunner()
    run(replace, loadedContext(tmp_path))
    assert replace.status == "failed"
    assert "agents.custom" in replace.error
