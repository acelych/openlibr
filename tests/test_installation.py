"""Real installer Bash/Config/PATH integration with isolated pip and HOME."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

import pytest

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def installation(tmp_path):
    root = tmp_path / "source with spaces"
    root.mkdir()
    (root / "openlibr").mkdir()
    (root / "openlibr/config.py").write_text("# source marker\n")
    (root / "pyproject.toml").write_text("# project marker\n")
    for name in ("install.sh", "uninstall.sh"):
        shutil.copyfile(ROOT / name, root / name)
    home = tmp_path / "home with spaces"
    home.mkdir()
    (home / ".bashrc").write_text("# user settings\nexport USER_SENTINEL=preserved\n")
    tools = tmp_path / "tools"
    tools.mkdir()
    scripts = tmp_path / "python environment/bin"
    scripts.mkdir(parents=True)
    entry = scripts / "openlibr"
    entry.write_text('#!/bin/sh\nprintf "OpenLibr fixture entry\\n"\n')
    entry.chmod(0o755)
    log = tmp_path / "pip.jsonl"
    python = tools / "chosen-python"
    python.write_text(f"#!{sys.executable}\n" + '''
import json, os, pathlib, sys, sysconfig
args = sys.argv[1:]
if args[:2] == ["-m", "pip"]:
    with open(os.environ["PIP_LOG"], "a") as stream:
        stream.write(json.dumps(args[2:]) + "\\n")
    if args[2] == "install" and os.environ.get("PIP_FAIL"):
        sys.exit(9)
    if args[2:4] == ["show", "openlibr"] and os.environ.get("PACKAGE_MISSING"):
        sys.exit(1)
elif args[0] == "-c":
    if os.environ.get("OLD_PYTHON") and "version_info" in args[1]:
        sys.exit(1)
    exec(args[1])
elif args == ["-"]:
    original = sysconfig.get_path
    sysconfig.get_path = lambda name, *a, **kw: os.environ["SCRIPTS_DIR"] if name == "scripts" else original(name, *a, **kw)
    exec(sys.stdin.read(), {"__name__": "__main__"})
else:
    sys.exit(99)
''')
    python.chmod(0o755)
    (tools / "dirname").symlink_to(shutil.which("dirname"))
    git = tools / "git"
    git.write_text('#!/bin/sh\nprintf "git version fixture\\n"\n')
    git.chmod(0o755)
    env = {**os.environ, "HOME": str(home), "SHELL": "/bin/bash", "PATH": str(tools),
           "PYTHON": str(python), "PIP_LOG": str(log), "SCRIPTS_DIR": str(scripts)}
    for key in ("OLD_PYTHON", "PIP_FAIL", "PACKAGE_MISSING", "ZDOTDIR"):
        env.pop(key, None)
    return root, home, scripts, tools, log, env


def invoke(fixture, script, *args, **overrides):
    root, _, _, _, _, env = fixture
    return subprocess.run(["/bin/bash", str(root / script), *args], cwd=root.parent,
                          env={**env, **overrides}, text=True, capture_output=True)


def calls(fixture):
    log = fixture[4]
    return [] if not log.exists() else [json.loads(line) for line in log.read_text().splitlines()]


def test_check_only_does_not_initialize_or_change_shell(installation):
    _, home = installation[:2]
    before = (home / ".bashrc").read_bytes()
    for script in ("install.sh", "uninstall.sh"):
        result = invoke(installation, script, "--check")
        assert result.returncode == 0, result.stderr
    assert calls(installation) == [["--version"], ["--version"]]
    assert not (home / ".config").exists()
    assert not (home / ".local").exists()
    assert (home / ".bashrc").read_bytes() == before


def test_install_initializes_config_and_new_shell_finds_command(installation):
    root, home, scripts, _, _, env = installation
    result = invoke(installation, "install.sh")
    assert result.returncode == 0, result.stderr
    assert ["install", "-e", str(root)] in calls(installation)
    config_path = home / ".config/openlibr/config.json"
    value = json.loads(config_path.read_text())
    assert value["harnesses"]["opencode"]["model"] is None
    assert "timeout" not in value["harnesses"]["opencode"]
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
    assert not (home / ".config/openlibr/library").exists()
    launcher = home / ".local/bin/openlibr"
    assert launcher.is_file() and launcher.stat().st_mode & 0o111
    shell = subprocess.run(["/bin/bash", "--noprofile", "--norc", "-c",
        '. "$HOME/.bashrc"; command -v openlibr; openlibr --help'], env=env, text=True, capture_output=True)
    assert shell.returncode == 0, shell.stderr
    assert str(launcher) in shell.stdout
    assert "OpenLibr fixture entry" in shell.stdout
    assert "Agent 配置待补充" in result.stdout


def test_existing_config_and_shell_settings_survive_repeat_install(installation):
    home = installation[1]
    path = home / ".config/openlibr/config.json"
    path.parent.mkdir(parents=True)
    original = '{"harnesses":{"opencode":{"model":"custom/model"}},"paths":{"library":"knowledge"}}\n'
    path.write_text(original)
    for _ in range(2):
        result = invoke(installation, "install.sh")
        assert result.returncode == 0, result.stderr
        assert path.read_text() == original
    rc = (home / ".bashrc").read_text()
    assert rc.count("# >>> OpenLibr PATH >>>") == 1
    assert "export USER_SENTINEL=preserved" in rc


def test_existing_invalid_config_is_not_overwritten(installation):
    home = installation[1]
    path = home / ".config/openlibr/config.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"harnesses":{"opencode":{"timeout":120}}}')
    original = path.read_bytes()
    result = invoke(installation, "install.sh")
    assert result.returncode != 0
    assert "timeout" in result.stderr
    assert path.read_bytes() == original
    assert not (home / ".local/bin/openlibr").exists()


def test_command_already_on_path_needs_no_shell_changes(installation):
    _, home, scripts, tools, _, _ = installation
    original = (home / ".bashrc").read_bytes()
    result = invoke(installation, "install.sh", PATH=f"{scripts}:{tools}")
    assert result.returncode == 0, result.stderr
    assert "PATH 已能找到" in result.stdout
    assert not (home / ".local").exists()
    assert (home / ".bashrc").read_bytes() == original


@pytest.mark.parametrize("shell,rc_name", [("/bin/bash", ".bashrc"), ("/bin/zsh", ".zshrc")])
def test_uninstall_preserves_user_data_and_removes_owned_launcher(installation, shell, rc_name):
    root, home = installation[:2]
    result = invoke(installation, "install.sh", SHELL=shell)
    assert result.returncode == 0, result.stderr
    config = home / ".config/openlibr/config.json"
    before = config.read_bytes()
    state = config.parent / "state.json"
    state.write_text("retained checkpoint")
    library = config.parent / "library"
    library.mkdir()
    (library / "fact.jsonl").write_text("knowledge")
    result = invoke(installation, "uninstall.sh", SHELL=shell)
    assert result.returncode == 0, result.stderr
    assert ["uninstall", "-y", "openlibr"] in calls(installation)
    assert not any("libview" in call or "PyYAML" in call for call in calls(installation))
    assert not (home / ".local/bin/openlibr").exists()
    assert "# >>> OpenLibr PATH >>>" not in (home / rc_name).read_text()
    assert "export USER_SENTINEL=preserved" in (home / ".bashrc").read_text()
    assert config.read_bytes() == before
    assert state.read_text() == "retained checkpoint"
    assert (library / "fact.jsonl").read_text() == "knowledge"
    assert (root / "openlibr/config.py").exists()


def test_uninstall_preserves_shared_command_directory_path(installation):
    home = installation[1]
    assert invoke(installation, "install.sh").returncode == 0
    other = home / ".local/bin/other-app"
    other.write_text("other app")
    result = invoke(installation, "uninstall.sh")
    assert result.returncode == 0, result.stderr
    assert other.read_text() == "other app"
    assert "# >>> OpenLibr PATH >>>" in (home / ".bashrc").read_text()


def test_different_environment_launcher_is_preserved(installation):
    home = installation[1]
    launcher = home / ".local/bin/openlibr"
    launcher.parent.mkdir(parents=True)
    text = '#!/bin/sh\n# OpenLibr installer launcher\nexec /another/environment/bin/openlibr "$@"\n'
    launcher.write_text(text)
    result = invoke(installation, "uninstall.sh", PACKAGE_MISSING="1")
    assert result.returncode == 0, result.stderr
    assert launcher.read_text() == text
    assert ["uninstall", "-y", "openlibr"] not in calls(installation)


def test_unowned_launcher_is_never_overwritten(installation):
    home = installation[1]
    launcher = home / ".local/bin/openlibr"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("user-owned command")
    result = invoke(installation, "install.sh")
    assert result.returncode != 0
    assert "不覆盖" in result.stderr
    assert launcher.read_text() == "user-owned command"


@pytest.mark.parametrize("flag", ["OLD_PYTHON", "PIP_FAIL"])
def test_failed_install_does_not_initialize_home_or_report_success(installation, flag):
    home = installation[1]
    result = invoke(installation, "install.sh", **{flag: "1"})
    assert result.returncode != 0
    assert "安装完成" not in result.stdout
    assert not (home / ".config").exists()
    assert not (home / ".local").exists()


@pytest.mark.parametrize("script", ["install.sh", "uninstall.sh"])
def test_missing_python_argument_fails_without_side_effects(installation, script):
    result = invoke(installation, script, "--python")
    assert result.returncode != 0
    assert "缺少解释器路径" in result.stderr
    assert calls(installation) == []
