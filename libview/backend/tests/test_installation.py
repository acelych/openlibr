"""Installation boundary: real Bash scripts, isolated package-manager doubles.

Never install/uninstall packages in the test runner's Python environment.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

pytestmark = pytest.mark.integration
SCRIPTS = Path(__file__).resolve().parents[2]


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "project with spaces"
    view = root / "libview"
    frontend = view / "frontend"
    backend = view / "backend"
    frontend.mkdir(parents=True)
    backend.mkdir()
    (root / "openlibr").mkdir()
    (root / "openlibr/config.py").write_text("# source\n")
    for target in (root / "pyproject.toml", backend / "pyproject.toml", frontend / "package.json", frontend / "package-lock.json"):
        target.write_text("{}\n")
    for name in ("install.sh", "uninstall.sh"):
        shutil.copyfile(SCRIPTS / name, view / name)
    tools = tmp_path / "tools"
    tools.mkdir()
    log = tmp_path / "commands.jsonl"
    interpreter = tools / "chosen-python"
    interpreter.write_text(f"#!{sys.executable}\n" + '''
import json, os, pathlib, sys
args = sys.argv[1:]
if args[:2] == ["-m", "pip"]:
    with open(os.environ["COMMAND_LOG"], "a") as stream:
        stream.write(json.dumps(["pip", *args[2:]]) + "\\n")
    if args[2:4] == ["show", "libview"] and os.environ.get("PACKAGE_MISSING"):
        sys.exit(1)
    if args[2] == "install" and os.environ.get("PIP_FAIL"):
        sys.exit(9)
elif args[0] == "-c":
    code = args[1]
    if "version_info" in code and os.environ.get("OLD_PYTHON"):
        sys.exit(1)
    if "sysconfig" in code:
        print(os.environ["TOOLS_DIR"])
    else:
        exec(code)
else:
    sys.exit(99)
''')
    interpreter.chmod(0o755)
    npm = tools / "npm"
    npm.write_text(f"#!{sys.executable}\n" + '''
import json, os, pathlib, sys
args = sys.argv[1:]
with open(os.environ["COMMAND_LOG"], "a") as stream:
    stream.write(json.dumps(["npm", *args]) + "\\n")
if args == ["--version"]:
    print("11.0.0")
else:
    root = pathlib.Path(args[1])
    if "ci" in args:
        if os.environ.get("NPM_FAIL"):
            sys.exit(8)
        (root / "node_modules").mkdir(exist_ok=True)
    elif args[-2:] == ["run", "build"]:
        (root / "dist").mkdir(exist_ok=True)
        (root / "dist/index.html").write_text("built frontend")
''')
    npm.chmod(0o755)
    node = tools / "node"
    node.write_text('#!/bin/sh\nif [ "$1" = "-e" ] && [ -n "${OLD_NODE:-}" ]; then exit 1; fi\nprintf "v24.0.0\\n"\n')
    node.chmod(0o755)
    for name in ("git", "libview"):
        path = tools / name
        path.write_text("#!/bin/sh\nexit 0\n")
        path.chmod(0o755)
    for name in ("dirname", "rm"):
        (tools / name).symlink_to(shutil.which(name))
    env = {**os.environ, "PATH": str(tools), "COMMAND_LOG": str(log), "TOOLS_DIR": str(tools), "PYTHON": str(interpreter)}
    for key in ("OLD_PYTHON", "OLD_NODE", "NPM_FAIL", "PIP_FAIL", "PACKAGE_MISSING"):
        env.pop(key, None)
    return root, view, tools, log, env


def invoke(checkout, script, *args, **overrides):
    root, view, tools, log, env = checkout
    return subprocess.run(["/bin/bash", str(view / script), *args],
        cwd=root.parent, env={**env, **overrides}, text=True, capture_output=True)


def commands(checkout):
    log = checkout[3]
    return [] if not log.exists() else [json.loads(line) for line in log.read_text().splitlines()]


def test_check_only_never_installs_builds_or_removes(checkout):
    view = checkout[1]
    (view / "frontend/dist").mkdir()
    marker = view / "frontend/dist/index.html"
    marker.write_text("keep")
    for script in ("install.sh", "uninstall.sh"):
        result = invoke(checkout, script, "--check")
        assert result.returncode == 0, result.stderr
    assert commands(checkout) == [["pip", "--version"], ["npm", "--version"], ["pip", "--version"]]
    assert marker.read_text() == "keep"
    assert not (view / "frontend/node_modules").exists()


def test_install_from_other_directory_handles_spaces_and_builds(checkout):
    root, view = checkout[:2]
    result = invoke(checkout, "install.sh")
    assert result.returncode == 0, result.stderr
    calls = commands(checkout)
    assert ["pip", "install", "-e", str(root), "-e", str(view / "backend")] in calls
    assert ["npm", "--prefix", str(view / "frontend"), "ci", "--include=dev"] in calls
    assert ["npm", "--prefix", str(view / "frontend"), "run", "build"] in calls
    assert (view / "frontend/dist/index.html").is_file()
    assert not (view / "backend/.venv").exists()


@pytest.mark.parametrize("flag,message", [("OLD_PYTHON", "Python 3.11"), ("OLD_NODE", "Node.js 20.19")])
def test_unsupported_runtime_stops_before_install(checkout, flag, message):
    result = invoke(checkout, "install.sh", **{flag: "1"})
    assert result.returncode != 0
    assert message in result.stderr
    assert not any(call[:2] == ["pip", "install"] for call in commands(checkout))
    assert not (checkout[1] / "frontend/node_modules").exists()


def test_missing_build_tool_stops_before_install(checkout):
    (checkout[2] / "npm").unlink()
    result = invoke(checkout, "install.sh")
    assert result.returncode != 0
    assert "未找到 npm" in result.stderr
    assert not any(call[:2] == ["pip", "install"] for call in commands(checkout))


@pytest.mark.parametrize("flag", ["PIP_FAIL", "NPM_FAIL"])
def test_package_manager_failure_is_not_reported_as_success(checkout, flag):
    result = invoke(checkout, "install.sh", **{flag: "1"})
    assert result.returncode != 0
    assert "安装失败" in result.stderr
    assert "安装完成" not in result.stdout
    assert not (checkout[1] / "frontend/dist/index.html").exists()


@pytest.mark.parametrize("missing", [False, True])
def test_uninstall_cleans_only_libview_outputs_without_node(checkout, missing):
    root, view, tools = checkout[:3]
    for tool in ("node", "npm", "git"):
        (tools / tool).unlink()
    for name in ("frontend/node_modules", "frontend/dist", "frontend/coverage", "frontend/.vite", "backend/libview.egg-info"):
        path = view / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "generated").write_text("generated")
    knowledge = root / "user-library"
    knowledge.mkdir()
    (knowledge / "fact.jsonl").write_text("keep knowledge")
    result = invoke(checkout, "uninstall.sh", PACKAGE_MISSING="1" if missing else "")
    assert result.returncode == 0, result.stderr
    calls = commands(checkout)
    assert (["pip", "uninstall", "-y", "libview"] in calls) is not missing
    assert not any("openlibr" in call for call in calls)
    assert (root / "openlibr/config.py").exists()
    assert (view / "install.sh").exists()
    assert (knowledge / "fact.jsonl").read_text() == "keep knowledge"
    assert not (view / "frontend/node_modules").exists()
    assert not (view / "frontend/dist").exists()
    assert not (view / "backend/libview.egg-info").exists()


@pytest.mark.parametrize("script", ["install.sh", "uninstall.sh"])
def test_bad_arguments_fail_before_commands(checkout, script):
    result = invoke(checkout, script, "--python")
    assert result.returncode != 0
    assert "缺少解释器路径" in result.stderr
    assert commands(checkout) == []
