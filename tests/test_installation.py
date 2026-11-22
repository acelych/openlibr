"""Real installer Bash/Config/PATH integration with isolated pip and HOME."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys

import pytest

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[1]
COMMAND_TIMEOUT = 60


def run_bounded(command, *, input=None, timeout=COMMAND_TIMEOUT, **kwargs):
    process = subprocess.Popen(
        command, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True, **kwargs,
    )
    try:
        stdout, stderr = process.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()
        raise AssertionError(f"Command timed out after {timeout}s: {command!r}") from None
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def populate_scripts(scripts):
    scripts.mkdir(parents=True)
    entry = scripts / "openlibr"
    entry.write_text('#!/bin/sh\nprintf "OpenLibr fixture entry\\n"\n')
    entry.chmod(0o755)
    return scripts


def write_interpreter(tools, name, scripts):
    python = tools / name
    body = '''
import json, os, pathlib, sys, sysconfig
sys.executable = os.path.abspath(__file__)
original_get_path = sysconfig.get_path
sysconfig.get_path = lambda name, *a, **kw: SCRIPTS_LITERAL if name == "scripts" else original_get_path(name, *a, **kw)
args = sys.argv[1:]
if args[:2] == ["-m", "pip"]:
    with open(os.environ["PIP_LOG"], "a") as stream:
        stream.write(json.dumps(args[2:]) + "\\n")
    if len(args) > 2 and args[2] == "install" and os.environ.get("PIP_FAIL"):
        sys.exit(9)
    if args[2:4] == ["show", "openlibr"] and os.environ.get("PACKAGE_MISSING"):
        sys.exit(1)
elif args[:1] == ["-c"]:
    if os.environ.get("OLD_PYTHON") and "version_info" in args[1]:
        sys.exit(1)
    exec(args[1])
elif args == ["-"]:
    exec(sys.stdin.read(), {"__name__": "__main__"})
elif args and args[0].endswith("setup.py"):
    import runpy
    sys.argv = args
    runpy.run_path(args[0], run_name="__main__")
else:
    sys.exit(99)
'''.replace("SCRIPTS_LITERAL", repr(str(scripts)))
    python.write_text(f"#!{sys.executable}\n" + body)
    python.chmod(0o755)
    return python


@pytest.fixture
def installation(tmp_path):
    root = tmp_path / "source with spaces"
    root.mkdir()
    (root / "openlibr").mkdir()
    (root / "openlibr/config.py").write_text("# source marker\n")
    (root / "pyproject.toml").write_text("# project marker\n")
    shutil.copytree(ROOT / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    home = tmp_path / "home with spaces"
    home.mkdir()
    (home / ".bashrc").write_text("# user settings\nexport USER_SENTINEL=preserved\n")
    tools = tmp_path / "tools"
    tools.mkdir()
    scripts = populate_scripts(tmp_path / "python environment/bin")
    log = tmp_path / "pip.jsonl"
    python = write_interpreter(tools, "chosen-python", scripts)
    (tools / "dirname").symlink_to(shutil.which("dirname"))
    git = tools / "git"
    git.write_text('#!/bin/sh\nprintf "git version fixture\\n"\n')
    git.chmod(0o755)
    env = {**os.environ, "HOME": str(home), "SHELL": "/bin/bash", "PATH": str(tools),
           "PYTHON": str(python), "PIP_LOG": str(log), "PYTHONPATH": str(ROOT)}
    for key in ("OLD_PYTHON", "PIP_FAIL", "PACKAGE_MISSING", "ZDOTDIR", "OPENLIBR_AGENT_DIR"):
        env.pop(key, None)
    return root, home, scripts, tools, log, env


def invoke(fixture, script, *args, **overrides):
    root, _, _, _, _, env = fixture
    script = {"install.sh": "install-openlibr.sh", "uninstall.sh": "uninstall-openlibr.sh"}.get(script, script)
    return run_bounded(["/bin/bash", str(root / "scripts" / script), *args], cwd=root.parent,
                       env={**env, **overrides})


def calls(fixture):
    log = fixture[4]
    return [] if not log.exists() else [json.loads(line) for line in log.read_text().splitlines()]


def fake_version_tool(tools, name, version):
    tool = tools / name
    tool.write_text(f"#!/bin/sh\nprintf '%s\\n' '{version}'\n")
    tool.chmod(0o755)
    return tool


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


@pytest.mark.parametrize("version", ["1.19.4", "1.19.5", "1.19.10"])
def test_check_accepts_opencode_at_or_above_minimum(installation, version):
    fake_version_tool(installation[3], "opencode", version)
    result = invoke(installation, "install.sh", "--check")
    assert result.returncode == 0, result.stderr
    assert f"opencode: {version}" in result.stdout
    assert "Agent not ready: opencode" not in result.stdout


def test_check_reports_opencode_older_than_minimum(installation):
    fake_version_tool(installation[3], "opencode", "1.19.3")
    result = invoke(installation, "install.sh", "--check")
    assert result.returncode == 0, result.stderr
    assert "opencode version 1.19.3 is too old (requires >= 1.19.4)" in result.stdout


@pytest.mark.parametrize("version", ["1.19.5-beta.1", "development", ""])
def test_check_reports_unstable_or_invalid_opencode_version(installation, version):
    fake_version_tool(installation[3], "opencode", version)
    result = invoke(installation, "install.sh", "--check")
    assert result.returncode == 0, result.stderr
    assert f"opencode returned an unrecognized version: '{version}'" in result.stdout


def test_check_reports_missing_opencode(installation):
    result = invoke(installation, "install.sh", "--check")
    assert result.returncode == 0, result.stderr
    assert "opencode not found" in result.stdout


def test_install_initializes_config_and_new_shell_finds_command(installation):
    root, home, scripts, _, _, env = installation
    result = invoke(installation, "install.sh")
    assert result.returncode == 0, result.stderr
    assert ["install", "-e", str(root)] in calls(installation)
    config_path = home / ".config/openlibr/config.json"
    value = json.loads(config_path.read_text())
    assert value["model"] is None
    assert "harnesses" not in value
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
    assert not (home / ".config/openlibr/library").exists()
    launcher = home / ".local/bin/openlibr"
    assert launcher.is_file() and launcher.stat().st_mode & 0o111
    shell = subprocess.run(["/bin/bash", "--noprofile", "--norc", "-c",
        '. "$HOME/.bashrc"; command -v openlibr; openlibr --help'], env=env, text=True, capture_output=True)
    assert shell.returncode == 0, shell.stderr
    assert str(launcher) in shell.stdout
    assert "OpenLibr fixture entry" in shell.stdout
    assert "Agent configuration missing" in result.stdout
    assert str(home / ".agents" / "adapter" / "config.json") in result.stdout


def test_install_reports_the_configured_agent_directory(installation):
    home = installation[1]
    agentRoot = home / "custom-agent"

    result = invoke(
        installation, "install.sh", OPENLIBR_AGENT_DIR=str(agentRoot),
    )

    assert result.returncode == 0, result.stderr
    assert "Agent configuration missing" in result.stdout
    assert str(agentRoot / "config.json") in result.stdout


def test_existing_config_and_shell_settings_survive_repeat_install(installation):
    home = installation[1]
    path = home / ".config/openlibr/config.json"
    path.parent.mkdir(parents=True)
    original = '{"model":"custom/model","paths":{"library":"knowledge"}}\n'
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
    assert "Agent-owned configuration sections" in result.stderr
    assert str(home / ".agents" / "adapter" / "config.json") in result.stderr
    assert "not rewritten automatically" in result.stderr
    assert path.read_bytes() == original
    assert not (home / ".local/bin/openlibr").exists()


def test_command_already_on_path_needs_no_shell_changes(installation):
    _, home, scripts, tools, _, _ = installation
    original = (home / ".bashrc").read_bytes()
    result = invoke(installation, "install.sh", PATH=f"{scripts}:{tools}")
    assert result.returncode == 0, result.stderr
    assert "already on PATH" in result.stdout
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
    assert "Refusing to overwrite" in result.stderr
    assert launcher.read_text() == "user-owned command"


@pytest.mark.parametrize("flag", ["OLD_PYTHON", "PIP_FAIL"])
def test_failed_install_does_not_initialize_home_or_report_success(installation, flag):
    home = installation[1]
    result = invoke(installation, "install.sh", **{flag: "1"})
    assert result.returncode != 0
    assert "Installation complete" not in result.stdout
    assert not (home / ".config").exists()
    assert not (home / ".local").exists()


@pytest.mark.parametrize("script", ["install.sh", "uninstall.sh"])
def test_missing_python_argument_fails_without_side_effects(installation, script):
    result = invoke(installation, script, "--python")
    assert result.returncode != 0
    assert "requires an interpreter path" in result.stderr
    assert calls(installation) == []


def setup_sh(fixture, *args, input="", **overrides):
    root, _, _, _, _, env = fixture
    return run_bounded(["/bin/bash", str(root / "scripts/setup.sh"), *args],
                       cwd=root.parent, env={**env, **overrides}, input=input)


def setup(fixture, *args, input="", **overrides):
    return setup_sh(fixture, "--component", "openlibr", *args, input=input, **overrides)


def receipt(fixture):
    return fixture[2] / ".openlibr-installation.json"


def selected_interpreter(fixture, name="selected-python"):
    scripts = populate_scripts(fixture[0].parent / f"{name} scripts/bin")
    return write_interpreter(fixture[3], name, scripts), scripts


@pytest.mark.parametrize("style", ["equals", "spaced"])
def test_python_argument_selects_manager_and_receipt_environment(installation, style):
    selected, selected_scripts = selected_interpreter(installation)
    if style == "equals":
        arguments = (f"--python={selected}",)
    else:
        arguments = ("--python", str(selected))
    result = setup(installation, *arguments, PACKAGE_MISSING="1")
    assert result.returncode == 0, result.stderr
    assert f"Python: {selected}" in result.stdout
    assert (selected_scripts / ".openlibr-installation.json").exists()
    assert not receipt(installation).exists()
    assert ["install", "-e", str(installation[0])] in calls(installation)


@pytest.mark.parametrize("arguments", [
    ("--python=",),
    ("--python", ""),
    ("--python=--check",),
    ("--python", "--check"),
    ("--python",),
])
def test_empty_or_malformed_python_argument_fails_before_any_change(installation, arguments):
    home = installation[1]
    result = setup(installation, *arguments, PACKAGE_MISSING="1")
    assert result.returncode != 0
    assert "requires an interpreter path" in result.stderr
    assert calls(installation) == []
    assert not receipt(installation).exists()
    assert not (home / ".config").exists()
    assert not (home / ".local").exists()


def test_python_from_path_is_used_without_argument_or_environment(installation):
    tools = installation[3]
    (tools / "python").symlink_to(tools / "chosen-python")
    result = setup_sh(installation, "--component", "openlibr", "--check", PYTHON="", PACKAGE_MISSING="1")
    assert result.returncode == 0, result.stderr
    assert f"Python: {tools / 'python'}" in result.stdout
    assert not receipt(installation).exists()
    assert not (installation[1] / ".config").exists()


@pytest.mark.parametrize("arguments", [
    ("--component", "openlibr", "--check"),
    ("--component", "openlibr", "--action", "status"),
])
def test_non_python_arguments_are_consumed_by_shell_preparse(installation, arguments):
    result = setup_sh(installation, *arguments, PACKAGE_MISSING="1")
    assert result.returncode == 0, result.stderr
    assert not receipt(installation).exists()
    assert not (installation[1] / ".config").exists()


def git_commit(fixture, text):
    root, _, _, tools = fixture[:4]
    (tools / "git").unlink(missing_ok=True)
    (tools / "git").symlink_to(shutil.which("git"))
    def git(*args):
        return subprocess.run([shutil.which("git"), "-C", str(root), *args],
                              check=True, text=True, capture_output=True).stdout.strip()
    if not (root / ".git").exists():
        git("init")
    (root / "version.txt").write_text(text)
    git("add", ".")
    git("-c", "user.name=Installer Test", "-c", "user.email=installer@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-m", text)
    return git("rev-parse", "HEAD")


def test_first_setup_installs_and_records_real_commit(installation):
    commit = git_commit(installation, "initial")
    result = setup(installation, PACKAGE_MISSING="1")
    assert result.returncode == 0, result.stderr
    assert "First setup: installing automatically" in result.stdout
    record = json.loads(receipt(installation).read_text())["openlibr"]
    assert record == {"source": str(installation[0]), "commit": commit, "dirty": False}
    assert ["install", "-e", str(installation[0])] in calls(installation)


def test_menu_exit_and_eof_do_not_change_installation(installation):
    for answer in ("5\n", ""):
        result = setup(installation, input=answer)
        assert result.returncode == (0 if answer else 1)
    assert not receipt(installation).exists()
    assert not any(call[0] in {"install", "uninstall"} for call in calls(installation))


@pytest.mark.parametrize("tagged", [False, True])
def test_update_compares_history_and_records_new_commit(installation, tagged):
    old = git_commit(installation, "initial")
    if tagged:
        subprocess.run([shutil.which("git"), "-C", str(installation[0]), "tag", "v0.1.0"],
                       check=True, capture_output=True)
    assert setup(installation, "--action", "install").returncode == 0
    new = git_commit(installation, "newer")
    result = setup(installation, input="1\n")
    assert result.returncode == 0, result.stderr
    assert "checkout is newer (update available)" in result.stdout
    assert old in result.stdout and new in result.stdout
    if tagged:
        assert "Current commit: v0.1.0-1-g" in result.stdout
        assert f"Last installed commit: v0.1.0 ({old})" in result.stdout
    else:
        assert f"Current commit: {new}\n" in result.stdout
        assert f"Last installed commit: {old}\n" in result.stdout
    assert json.loads(receipt(installation).read_text())["openlibr"]["commit"] == new
    result = setup(installation, "--action", "status")
    assert result.returncode == 0 and "same commit" in result.stdout


def test_tag_names_do_not_override_commit_ancestry(installation):
    old = git_commit(installation, "initial")
    subprocess.run([shutil.which("git"), "-C", str(installation[0]), "tag", "v9.0.0"],
                   check=True, capture_output=True)
    assert setup(installation, "--action", "install").returncode == 0
    new = git_commit(installation, "newer")
    subprocess.run([shutil.which("git"), "-C", str(installation[0]), "tag", "v0.1.0"],
                   check=True, capture_output=True)
    result = setup(installation, "--action", "update")
    assert result.returncode == 0, result.stderr
    assert f"Current commit: v0.1.0 ({new})" in result.stdout
    assert f"Last installed commit: v9.0.0 ({old})" in result.stdout
    assert "checkout is newer (update available)" in result.stdout
    assert json.loads(receipt(installation).read_text())["openlibr"]["commit"] == new


def test_tag_display_does_not_apply_current_repository_tags_to_another_source(installation):
    commit = git_commit(installation, "initial")
    subprocess.run([shutil.which("git"), "-C", str(installation[0]), "tag", "v0.1.0"],
                   check=True, capture_output=True)
    record = {"source": str(installation[0].parent / "another source"),
              "commit": commit, "dirty": False}
    receipt(installation).write_text(json.dumps({"openlibr": record}))
    before = receipt(installation).read_bytes()
    result = setup(installation, "--action", "status")
    assert result.returncode == 0, result.stderr
    assert f"Current commit: v0.1.0 ({commit})" in result.stdout
    assert f"Last installed commit: {commit}\n" in result.stdout
    assert "unknown (no matching installation receipt)" in result.stdout
    assert receipt(installation).read_bytes() == before


def test_unknown_installation_requires_explicit_reinstall(installation):
    result = setup(installation, "--action", "update")
    assert result.returncode != 0
    assert "Cannot update" in result.stderr
    assert not any(call[0] == "install" for call in calls(installation))
    result = setup(installation, input="2\n")
    assert result.returncode == 0, result.stderr
    assert receipt(installation).exists()


def test_check_does_not_write_receipt_or_config(installation):
    result = setup(installation, "--check")
    assert result.returncode == 0, result.stderr
    assert not receipt(installation).exists()
    assert not (installation[1] / ".config").exists()
    assert not any(call[0] in {"install", "uninstall"} for call in calls(installation))


def test_failure_does_not_advance_receipt(installation):
    git_commit(installation, "initial")
    assert setup(installation, "--action", "install").returncode == 0
    before = receipt(installation).read_bytes()
    git_commit(installation, "newer")
    result = setup(installation, "--action", "update", PIP_FAIL="1")
    assert result.returncode != 0
    assert "Setup complete" not in result.stdout
    assert receipt(installation).read_bytes() == before


def test_uninstall_refuses_to_break_libview_dependency(installation):
    result = setup(installation, "--action", "uninstall")
    assert result.returncode != 0
    assert "LibView depends on OpenLibr" in result.stderr
    assert not any(call[0] == "uninstall" for call in calls(installation))


@pytest.mark.parametrize("history", ["older", "diverged", "unavailable"])
def test_update_rejects_downgrade_divergence_and_missing_history(installation, history):
    initial = git_commit(installation, "initial")
    newer = git_commit(installation, "newer")
    record = {"source": str(installation[0]), "commit": newer, "dirty": False}
    if history == "unavailable":
        record["commit"] = "f" * 40
    else:
        subprocess.run([shutil.which("git"), "-C", str(installation[0]),
                        "checkout", "--detach", initial], check=True, capture_output=True)
        if history == "diverged":
            git_commit(installation, "different branch")
    receipt(installation).write_text(json.dumps({"openlibr": record}))
    before = receipt(installation).read_bytes()
    result = setup(installation, "--action", "update")
    assert result.returncode != 0
    assert {"older": "downgrade", "diverged": "diverged histories",
            "unavailable": "absent from local history"}[history] in result.stderr
    assert receipt(installation).read_bytes() == before
    assert not any(call[0] == "install" for call in calls(installation))


def test_modified_checkout_is_reported_and_recorded(installation):
    commit = git_commit(installation, "initial")
    (installation[0] / "version.txt").write_text("uncommitted changes")
    result = setup(installation, "--action", "install")
    assert result.returncode == 0, result.stderr
    assert "Working tree: modified" in result.stdout
    assert "Selected action: reinstall" in result.stdout
    record = json.loads(receipt(installation).read_text())["openlibr"]
    assert record["commit"] == commit and record["dirty"] is True


def test_invalid_receipt_fails_before_installation(installation):
    receipt(installation).write_text('{"openlibr":{"source":"somewhere","commit":123}}')
    result = setup(installation, "--action", "install")
    assert result.returncode != 0
    assert "Invalid installation receipt" in result.stderr
    assert not any(call[0] == "install" for call in calls(installation))
