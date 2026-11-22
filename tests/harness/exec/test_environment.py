"""Execution scope projected from EnvConfig; host and real sandbox paths."""

import json
from pathlib import Path
import subprocess
import sys
import sysconfig

import pytest

from openlibr.agent import AgentConfigBuilder, Harness
from openlibr.agent.exec import (
    EnvironmentUnavailable,
    ExecutionEnvironment,
    ProcessRunner,
)


pytestmark = pytest.mark.integration


class ProbeHarness(Harness):
    name = "exec-probe"
    features = ("alwaysOn", "scopedEnvironment")

    def listModels(self):
        return []

    def execute(self):
        pass


def config(
    tmp_path, *, mode="host", workspace=None, paths=(), env_vals=None,
):
    work = Path(workspace) if workspace is not None else tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    builder = AgentConfigBuilder()
    builder.harness(ProbeHarness)
    builder.env.workspace(work)
    builder.env.mode(mode)
    builder.env.paths(tuple(paths))
    if env_vals:
        builder.env.env_vals.update(env_vals)
    return builder.build()


def pythonResources():
    """Declare the interpreter and libraries an isolated Python needs."""
    executable = Path(sys.executable)
    candidates = [executable, executable.resolve()]
    for name in ("stdlib", "platstdlib"):
        value = sysconfig.get_path(name)
        if value:
            path = Path(value)
            if path.exists():
                candidates.append(path)
                dynamic = path / "lib-dynload"
                if dynamic.exists():
                    candidates.append(dynamic)
    libdir = sysconfig.get_config_var("LIBDIR")
    if libdir:
        directory = Path(libdir)
        for name in ("LDLIBRARY", "INSTSONAME", "LIBRARY", "PY3LIBRARY"):
            value = sysconfig.get_config_var(name)
            if value:
                library = directory / value
                if library.exists():
                    candidates.extend((library, library.resolve()))
    unique = []
    for path in candidates:
        if path.exists() and path not in unique:
            unique.append(path)
    return tuple(unique)


def systemResources():
    return tuple(
        Path(path) for path in (
            "/usr", "/bin", "/lib", "/lib64", "/etc/ssl/certs",
            "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf",
            "/etc/localtime",
        )
        if Path(path).exists()
    )


def isolated(tmp_path, paths=(), **kwargs):
    declarations = tuple(
        (path, False)
        for path in (*systemResources(), *pythonResources())
    )
    declarations = tuple(dict.fromkeys(declarations))
    cfg = config(
        tmp_path, mode="sandbox",
        paths=(*declarations, *paths), **kwargs,
    )
    try:
        return ExecutionEnvironment(cfg)
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))


def test_host_mode_uses_configured_workspace_and_host_environment(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HOST_VALUE", "host")
    work = tmp_path / "work"
    manager = ExecutionEnvironment(config(
        tmp_path, workspace=work, env_vals={"EXPLICIT": "configured"},
    ))
    runner = ProcessRunner(manager)
    with manager:
        execution = runner.run(
            [sys.executable, "-c", (
                'import json,os; print(json.dumps({'
                '"cwd":os.getcwd(),"host":os.getenv("HOST_VALUE"),'
                '"explicit":os.getenv("EXPLICIT")}))'
            )],
            input="", timeout=10,
        )
    assert execution.status == "exited" and execution.returncode == 0, (
        execution.stderr
    )
    assert json.loads(execution.stdout) == {
        "cwd": str(work), "host": "host", "explicit": "configured",
    }
    manager.close()


def test_each_run_cleans_private_resources_but_keeps_the_workspace(tmp_path):
    work = tmp_path / "work"
    manager = ExecutionEnvironment(config(tmp_path, workspace=work))
    markers = []
    for _ in range(2):
        with manager:
            marker = manager._contextPath("temporary.txt")
            marker.write_text("private")
            markers.append(marker)
            (work / "persistent.txt").write_text("workspace")
        assert not markers[-1].exists()
    assert markers[0] != markers[1]
    assert (work / "persistent.txt").read_text() == "workspace"
    manager.close()


def test_context_path_is_a_single_filename_in_the_run_scope(tmp_path):
    manager = ExecutionEnvironment(config(tmp_path))
    with manager:
        assert manager._contextPath("AGENTS.md").parent != manager.env.workspace
        with pytest.raises(ValueError, match="single filename"):
            manager._contextPath("nested/file")
    manager.close()


def test_host_does_not_apply_the_sandbox_whitelist_to_missing_paths(tmp_path):
    missing = tmp_path / "missing.txt"
    manager = ExecutionEnvironment(config(
        tmp_path, paths=((missing, False),),
    ))
    with manager:
        ProcessRunner(manager).run(
            [sys.executable, "-c", "print('host ok')"],
            input="", timeout=10,
        )
    assert not missing.exists()
    manager.close()


def test_sandbox_rejects_missing_declarations_without_creating_them(tmp_path):
    missing = tmp_path / "missing.txt"
    with pytest.raises(FileNotFoundError):
        ExecutionEnvironment(config(
            tmp_path, mode="sandbox", paths=((missing, False),),
        ))
    assert not missing.exists()


def test_unavailable_backend_never_falls_back(tmp_path, monkeypatch):
    import openlibr.agent.exec.environment as environmentModule

    monkeypatch.setattr(environmentModule.shutil, "which", lambda *args, **kwargs: None)
    with pytest.raises(EnvironmentUnavailable, match="backend not found"):
        ExecutionEnvironment(config(tmp_path, mode="sandbox"))


def test_closed_environment_is_unusable(tmp_path):
    manager = ExecutionEnvironment(config(tmp_path))
    with manager:
        marker = manager._contextPath("marker")
        marker.write_text("value")
    with pytest.raises(RuntimeError, match="not active"):
        manager.environment()
    assert not marker.exists()
    manager.close()
    with pytest.raises(RuntimeError, match="closed"):
        with manager:
            pass


@pytest.mark.unit
def test_declared_symlink_reads_its_target_at_the_declared_path(
    tmp_path, monkeypatch,
):
    import types

    import openlibr.agent.exec.environment as environmentModule

    monkeypatch.setattr(
        environmentModule.shutil, "which", lambda *args, **kwargs: "/bin/true",
    )
    monkeypatch.setattr(
        environmentModule.subprocess, "run",
        lambda *args, **kwargs: types.SimpleNamespace(
            returncode=0, stderr="",
        ),
    )
    link = tmp_path / "python-link"
    link.symlink_to(sys.executable)
    manager = ExecutionEnvironment(config(
        tmp_path, mode="sandbox", paths=((link, False),),
    ))
    with manager:
        command = manager._command(["/bin/true"])
    resolved = Path(sys.executable).resolve()
    target = command.index(str(link.absolute()))
    assert command[target - 2] == "--ro-bind"
    assert command[target - 1] == str(resolved)
    manager.close()


@pytest.mark.unit
def test_sandbox_derives_mounts_from_original_authorizations_only(
    tmp_path, monkeypatch,
):
    import types

    import openlibr.agent.exec.environment as environmentModule

    monkeypatch.setattr(
        environmentModule.shutil, "which", lambda *args, **kwargs: "/bin/true",
    )
    monkeypatch.setattr(
        environmentModule.subprocess, "run",
        lambda *args, **kwargs: types.SimpleNamespace(
            returncode=0, stderr="",
        ),
    )
    work = tmp_path / "work"
    work.mkdir()
    output = tmp_path / "output"
    output.mkdir()
    manager = ExecutionEnvironment(config(
        tmp_path, mode="sandbox", workspace=work,
        paths=((Path("/"), False), (output, True)),
    ))
    try:
        with manager:
            assert not hasattr(manager, "_bindings")
            assert not hasattr(manager, "_project")
            command = manager._command(["/bin/true"])
        root = command.index("/")
        writable = next(
            index for index, value in enumerate(command)
            if value == str(output.absolute())
            and command[index - 2] == "--bind"
        )
        workspace = next(
            index for index, value in enumerate(command)
            if value == str(work.absolute())
            and command[index - 2] == "--bind"
        )
        assert root < writable
        assert command[writable - 1] == str(output.resolve())
        assert command[workspace - 1] == str(work.resolve())
    finally:
        manager.close()


@pytest.mark.unit
def test_sandbox_probe_timeout_is_an_explicit_environment_error(
    tmp_path, monkeypatch,
):
    import openlibr.agent.exec.environment as environmentModule

    monkeypatch.setattr(
        environmentModule.shutil, "which", lambda *args, **kwargs: "/bin/true",
    )

    def timeout(command, **kwargs):
        assert kwargs.get("timeout") == 5
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(environmentModule.subprocess, "run", timeout)
    with pytest.raises(
        EnvironmentUnavailable,
        match="namespace probe timed out after 5 seconds",
    ):
        ExecutionEnvironment(config(tmp_path, mode="sandbox"))


@pytest.mark.unit
def test_sandbox_launch_orders_root_tmp_workspace_then_private_devices(
    tmp_path, monkeypatch,
):
    import types

    import openlibr.agent.exec.environment as environmentModule

    monkeypatch.setattr(
        environmentModule.shutil, "which", lambda *args, **kwargs: "/bin/true",
    )
    monkeypatch.setattr(
        environmentModule.subprocess, "run",
        lambda *args, **kwargs: types.SimpleNamespace(
            returncode=0, stderr="",
        ),
    )
    work = tmp_path / "work"
    work.mkdir()
    manager = ExecutionEnvironment(config(
        tmp_path, mode="sandbox", workspace=work,
        paths=((Path("/"), False),),
    ))
    with manager:
        command = manager._command(["/bin/true"])
    root = command.index("/")
    tmp = command.index("/tmp")
    log = command.index(str(work.absolute()))
    assert root < tmp < log
    assert log < command.index("--proc")
    assert command.index("--proc") < command.index("--chdir")
    manager.close()


@pytest.mark.unit
def test_sandbox_explicit_home_and_xdg_override_private_defaults(
    tmp_path, monkeypatch,
):
    import types

    import openlibr.agent.exec.environment as environmentModule

    monkeypatch.setattr(
        environmentModule.shutil, "which", lambda *args, **kwargs: "/bin/true",
    )
    monkeypatch.setattr(
        environmentModule.subprocess, "run",
        lambda *args, **kwargs: types.SimpleNamespace(
            returncode=0, stderr="",
        ),
    )
    manager = ExecutionEnvironment(config(
        tmp_path, mode="sandbox",
        env_vals={
            "HOME": "/explicit-home",
            "XDG_CONFIG_HOME": "/explicit-config",
        },
    ))
    with manager:
        values = manager.environment()
        assert values["HOME"] == "/explicit-home"
        assert values["XDG_CONFIG_HOME"] == "/explicit-config"
        assert values["XDG_DATA_HOME"].endswith("/.local/share")
        assert values["XDG_DATA_HOME"] != "/explicit-home/.local/share"
    manager.close()


def test_real_sandbox_blocks_external_reads_and_readonly_writes(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    allowed = work / "allowed.txt"
    allowed.write_text("allowed")
    secret = tmp_path / "outside.txt"
    secret.write_text("must not be visible")
    output = tmp_path / "output"
    output.mkdir()
    manager = isolated(
        tmp_path, paths=((allowed, False), (output, True)), workspace=work,
    )
    runner = ProcessRunner(manager)
    with manager:
        code = f'''
import json, pathlib
allowed=pathlib.Path({str(allowed)!r})
secret=pathlib.Path({str(secret)!r})
workspace=pathlib.Path({str(work)!r})
result={{"allowed":allowed.read_text(), "outsideExists":secret.exists()}}
try:
    allowed.write_text("forbidden")
    result["readonly"] = False
except OSError:
    result["readonly"] = True
workspace.joinpath("writable.txt").write_text("workspace writable")
result["workspaceWritable"] = workspace.joinpath("writable.txt").read_text()
pathlib.Path({str(output / "result.txt")!r}).write_text("written")
print(json.dumps(result))
'''
        execution = runner.run(
            [sys.executable, "-c", code], input="", timeout=10,
        )
    assert execution.status == "exited" and execution.returncode == 0, (
        execution.stderr
    )
    assert json.loads(execution.stdout) == {
        "allowed": "allowed", "outsideExists": False, "readonly": True,
        "workspaceWritable": "workspace writable",
    }
    manager.close()
    assert secret.read_text() == "must not be visible"
    assert allowed.read_text() == "allowed"
    assert (work / "writable.txt").read_text() == "workspace writable"
    assert (output / "result.txt").read_text() == "written"


def test_real_sandbox_readonly_file_does_not_expose_siblings(tmp_path):
    directory = tmp_path / "native"
    directory.mkdir()
    declared = directory / "config.jsonc"
    declared.write_text("{}", encoding="utf-8")
    sibling = directory / "auth.json"
    sibling.write_text("secret", encoding="utf-8")
    manager = isolated(tmp_path, paths=((declared, False),))
    code = f'''
import json, pathlib
declared = pathlib.Path({str(declared)!r})
sibling = pathlib.Path({str(sibling)!r})
print(json.dumps({{"declared": declared.read_text(), "sibling": sibling.exists()}}))
'''
    with manager:
        execution = ProcessRunner(manager).run(
            [sys.executable, "-c", code], input="", timeout=10,
        )
    assert execution.status == "exited" and execution.returncode == 0, (
        execution.stderr
    )
    assert json.loads(execution.stdout) == {"declared": "{}", "sibling": False}
    manager.close()


def test_real_sandbox_uses_a_private_environment_and_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOST_VALUE_MUST_NOT_LEAK", "secret")
    manager = isolated(tmp_path, env_vals={"EXPLICIT": "configured"})
    runner = ProcessRunner(manager)
    homes = []
    for _ in range(2):
        with manager:
            execution = runner.run(
                [sys.executable, "-c", (
                    'import os,json; print(json.dumps({'
                    '"secret":os.getenv("HOST_VALUE_MUST_NOT_LEAK"),'
                    '"explicit":os.getenv("EXPLICIT"),'
                    '"home":os.getenv("HOME")}))'
                )],
                input="", timeout=10,
            )
            assert execution.status == "exited" and execution.returncode == 0, (
                execution.stderr
            )
            values = json.loads(execution.stdout)
            homes.append(values["home"])
            assert values["secret"] is None
            assert values["explicit"] == "configured"
    manager.close()
    assert homes[0] != homes[1]
    assert all(not Path(home).exists() for home in homes)


def test_real_sandbox_runs_symlinked_interpreter_at_declared_path(tmp_path):
    link = tmp_path / "python-link"
    link.symlink_to(sys.executable)
    library = Path(sys.base_prefix).resolve() / "lib"
    if not library.is_dir():
        pytest.skip("Interpreter library directory is unavailable")
    manager = isolated(tmp_path, paths=((link, False), (library, False)))
    with manager:
        execution = ProcessRunner(manager).run(
            [str(link), "-c", "print('symlink-ok')"],
            input="", timeout=10,
        )
    assert execution.status == "exited" and execution.returncode == 0, (
        execution.stderr
    )
    assert execution.stdout.strip() == "symlink-ok"
    manager.close()
