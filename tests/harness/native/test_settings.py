"""NativeHarness resources and configuration snapshots without a model call."""

import json
from pathlib import Path
import sys
import sysconfig

import pytest

from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.harness.native import NativeHarness
from openlibr.agent.utils import AgentContext, ProviderConfig, ModelSpec

from .support import nativeConfig


def configFile(tmp_path, value):
    path = tmp_path / "native.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def executableFile(tmp_path, *, executable=True):
    path = tmp_path / "custom-python"
    path.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' '{\"stdlib\":null,\"platstdlib\":null,"
        "\"LIBDIR\":null,\"LDLIBRARY\":null,\"INSTSONAME\":null,"
        "\"LIBRARY\":null,\"PY3LIBRARY\":null}'\n",
        encoding="utf-8",
    )
    path.chmod(0o755 if executable else 0o644)
    return path


pytestmark = pytest.mark.unit


def test_config_schema_is_the_closed_native_option_set():
    assert NativeHarness.configSchema() == (
        "requestTimeout", "allowedTools",
    )


def test_provider_is_required_but_a_missing_model_fails_the_run(tmp_path):
    harness = NativeHarness(nativeConfig(tmp_path, model=None))
    context = AgentContext("no-model", tmp_path / "work")
    context.appendUser("task")
    harness._runInContext(context)
    assert harness.status == "failed"
    assert "Native harness requires a model" in harness.error
    with pytest.raises(ValueError, match="requires a provider"):
        NativeHarness(nativeConfig(tmp_path, defaults=False))


@pytest.mark.parametrize("reasoning", ["", "   ", 5, ["high"]])
def test_invalid_model_reasoning_is_rejected(reasoning):
    with pytest.raises(ValueError, match="Model reasoning"):
        ModelSpec("native", "test/model", reasoning=reasoning)


def test_endpoint_appends_one_completion_path(tmp_path):
    for base in (
        "http://127.0.0.1:1",
        "http://127.0.0.1:1/",
        "http://127.0.0.1:1/v1/",
    ):
        harness = NativeHarness(nativeConfig(
            tmp_path, provider=ProviderConfig(base, provider="native"),
        ))
        assert harness._endpoint.endswith("/chat/completions")
        assert "/v1/v1" not in harness._endpoint


def test_declared_values_are_snapshotted(tmp_path):
    tools = ["run_command"]
    config = nativeConfig(
        tmp_path, allowedTools=tools,
        environment={"TOKEN": "one"},
    )
    harness = NativeHarness(config)
    tools.append("other")
    assert harness._allowedTools == ("run_command",)
    assert harness.cfg.environment == {"TOKEN": "one"}


def test_custom_executable_is_the_declared_interpreter(tmp_path):
    executable = executableFile(tmp_path)
    harness = NativeHarness(nativeConfig(
        tmp_path, executable=str(executable),
    ))
    requirements = harness._requirements()
    assert requirements.executable == str(executable)
    declared = set(requirements.readOnlyPaths)
    assert executable in declared
    assert executable.resolve() in declared


def test_missing_custom_executable_is_reported(tmp_path):
    missing = tmp_path / "missing-python"
    with pytest.raises(FileNotFoundError, match="missing-python"):
        NativeHarness(nativeConfig(tmp_path, executable=str(missing)))


def test_non_executable_custom_interpreter_is_reported(tmp_path):
    executable = executableFile(tmp_path, executable=False)
    with pytest.raises(PermissionError, match="custom-python"):
        NativeHarness(nativeConfig(tmp_path, executable=str(executable)))


def test_public_executable_validation_matches_construction(tmp_path):
    missing = tmp_path / "missing-python"
    with pytest.raises(FileNotFoundError):
        NativeHarness.resolveExecutable(str(missing))

    nonExecutable = executableFile(tmp_path, executable=False)
    with pytest.raises(PermissionError):
        NativeHarness.validateExecutable(str(nonExecutable))

    broken = tmp_path / "broken-python"
    broken.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    broken.chmod(0o755)
    with pytest.raises(RuntimeError, match="exited with code"):
        NativeHarness.validateExecutable(str(broken))


def test_config_file_merges_residual_options_and_explicit_values_win(
    tmp_path,
):
    path = configFile(tmp_path, {
        "requestTimeout": 9,
        "allowedTools": ["run_command"],
    })

    configured = NativeHarness(nativeConfig(
        tmp_path,
        config_file=path,
        defaults=False,
        provider=ProviderConfig(
            "http://gateway.example/v1", "GATEWAY_KEY", provider="native",
        ),
    ))
    assert configured._baseUrl == "http://gateway.example/v1"
    assert configured._apiKeyEnv == "GATEWAY_KEY"
    assert configured._requestTimeout == 9.0
    assert configured._allowedTools == ("run_command",)

    overridden = NativeHarness(nativeConfig(
        tmp_path,
        config_file=path,
        defaults=False,
        provider=ProviderConfig(
            "http://gateway.example/v1", "GATEWAY_KEY", provider="native",
        ),
        requestTimeout=7,
        allowedTools=[],
    ))
    assert overridden._baseUrl == "http://gateway.example/v1"
    assert overridden._apiKeyEnv == "GATEWAY_KEY"
    assert overridden._requestTimeout == 7.0
    assert overridden._allowedTools == ()


def test_config_file_rejects_legacy_provider_options(tmp_path):
    for name in ("baseUrl", "apiKeyEnv"):
        path = configFile(tmp_path, {name: "legacy"})
        with pytest.raises(ValueError, match="Unknown native option"):
            NativeHarness(nativeConfig(
                tmp_path, config_file=path, defaults=False,
                provider=ProviderConfig(
                    "http://gateway.example/v1", provider="native",
                ),
            ))


def test_config_file_is_a_declared_read_only_resource(tmp_path):
    path = configFile(tmp_path, {"requestTimeout": 3})
    harness = NativeHarness(nativeConfig(
        tmp_path, config_file=path, defaults=False,
        provider=ProviderConfig("http://gateway.example/v1", provider="native"),
    ))
    declared = set(harness._requirements().readOnlyPaths)
    assert path in declared
    assert path.resolve() in declared


def test_missing_config_file_is_reported(tmp_path):
    missing = tmp_path / "missing.json"
    with pytest.raises(FileNotFoundError, match="does not exist"):
        NativeHarness(nativeConfig(tmp_path, config_file=missing))


def test_config_file_must_be_utf8_json_object(tmp_path):
    path = tmp_path / "native.json"
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match="not valid UTF-8"):
        NativeHarness(nativeConfig(tmp_path, config_file=path))

    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must contain a JSON object"):
        NativeHarness(nativeConfig(tmp_path, config_file=path))

    path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        NativeHarness(nativeConfig(tmp_path, config_file=path))


def test_config_file_rejects_unknown_native_options(tmp_path):
    path = configFile(tmp_path, {"unknownOption": True})
    with pytest.raises(ValueError, match="Unknown native option"):
        NativeHarness(nativeConfig(tmp_path, config_file=path))


def test_public_config_file_validation_matches_construction(tmp_path):
    invalid = configFile(tmp_path, {"requestTimeout": -1})
    with pytest.raises(ValueError, match="requestTimeout"):
        NativeHarness.validateConfigFile(invalid, {})

    valid = configFile(tmp_path, {"requestTimeout": 9})
    NativeHarness.validateConfigFile(valid, {"requestTimeout": 7})
    with pytest.raises(ValueError, match="Unknown native option"):
        NativeHarness.validateConfigFile(valid, {"unknownOption": True})


def test_only_the_expected_native_python_resources_are_declared(tmp_path):
    harness = NativeHarness(nativeConfig(tmp_path))
    declared = set(harness._requirements().readOnlyPaths)
    assert Path(sys.executable) in declared
    assert Path(sys.executable).resolve() in declared
    assert Path(sysconfig.get_path("stdlib")) in declared
    assert Path(sys.prefix) / "lib" not in declared
    assert NativeHarness.transportPath().resolve() in {
        path.resolve() for path in declared
    }


def test_missing_transport_resource_is_reported_at_construction(
    tmp_path, monkeypatch,
):
    missing = tmp_path / "missing-transport.py"
    monkeypatch.setattr(
        NativeHarness, "transportPath", classmethod(lambda cls: missing),
    )
    with pytest.raises(FileNotFoundError, match="transport resource is missing"):
        NativeHarness(nativeConfig(tmp_path))


def test_host_mode_cannot_silently_use_the_host_network(tmp_path):
    policy = EnvironmentPolicy(
        mode="host",
        temp_root=tmp_path / "tmp",
        artifact_directory=tmp_path / "artifacts",
        network=False,
    )
    with pytest.raises(ValueError, match="cannot enforce network=False"):
        NativeHarness(nativeConfig(tmp_path, policy=policy))
