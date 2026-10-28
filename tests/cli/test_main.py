"""First startup initializes configuration; chat consumes it without installation."""

import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import shutil
import sys

from openlibr import Config
from openlibr.cli.main import main
from openlibr.harness.exec.process import ProcessExecution, ProcessRunner


def test_entry_point_initializes_default_user_config(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert main([]) == 0
    path = tmp_path / ".config" / "openlibr" / "config.json"
    assert str(path) in capsys.readouterr().out
    assert path.is_file()


def test_config_command_uses_selected_file(capsys, tmp_path):
    path = tmp_path / "custom" / "config.json"
    assert main(["--config", str(path), "config"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["configFile"] == str(path)
    assert json.loads(path.read_text()) == Config.defaults()


def test_bad_config_returns_error_without_overwriting(capsys, tmp_path):
    path = tmp_path / "config.json"
    path.write_text("broken")
    assert main(["--config", str(path), "config"]) == 1
    assert "Invalid OpenLibr configuration" in capsys.readouterr().err
    assert path.read_text() == "broken"


def test_chat_consumes_shared_configuration_without_repeating_cli_settings(capsys, tmp_path, monkeypatch):
    native = tmp_path / "native.jsonc"
    native.write_text("{}")
    context = tmp_path / "always-on.txt"
    context.write_text("Configured always-on text")
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"opencodeConfig": "native.jsonc", "workDirectory": "work", "opencodeDatabase": "db/history.db", "alwaysOn": "always-on.txt"},
        "environment": {"opencode": {"OPENCODE_DISABLE_PROJECT_CONFIG": "true"}},
        "harnesses": {"opencode": {"model": "custom/model", "timeout": 30}},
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
    result = json.loads(capsys.readouterr().out)
    assert result["text"] == "configured reply"
    assert result["artifacts"]["database"] == str(tmp_path / "db" / "history.db")
    assert seen["cwd"] == tmp_path / "work"
    assert seen["environment"]["OPENCODE_CONFIG"] == str(native)
    assert seen["environment"]["OPENCODE_DISABLE_PROJECT_CONFIG"] == "true"
    overlay = json.loads(seen["environment"]["OPENCODE_CONFIG_CONTENT"])
    assert overlay["instructions"] == [str(seen["contextFile"])]
    assert seen["contextText"] == "Configured always-on text"
    assert not seen["contextFile"].exists()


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
