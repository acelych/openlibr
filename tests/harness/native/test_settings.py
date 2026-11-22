"""NativeHarness resources and configuration without a model call."""

import pytest

from openlibr.agent.harness.native import NativeHarness
from openlibr.agent.utils import AgentContext, ModelSpec

from .support import nativeHarness, nativeProvider


pytestmark = pytest.mark.unit


def test_provider_is_required_but_a_missing_model_fails_the_run(tmp_path):
    harness = nativeHarness(tmp_path, model=None)
    context = AgentContext("no-model")
    context.appendUser("task")
    harness._runInContext(context)
    assert harness.status == "failed"
    assert "Native harness requires a model" in harness.error
    with pytest.raises(ValueError, match="requires a provider"):
        nativeHarness(tmp_path, defaults=False)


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
        harness = nativeHarness(
            tmp_path, provider=nativeProvider(base),
        )
        assert harness._endpoint.endswith("/chat/completions")
        assert "/v1/v1" not in harness._endpoint


def test_environment_values_are_snapshotted(tmp_path):
    environment = {"TOKEN": "one"}
    harness = nativeHarness(tmp_path, environment=environment)
    environment["TOKEN"] = "two"
    assert harness.cfg.env.env_vals == {"TOKEN": "one"}
    assert harness._allowed_tools == ()
    assert harness._tool_definitions == []


def test_no_python_resources_are_projected_implicitly(tmp_path):
    harness = nativeHarness(tmp_path)
    assert harness.cfg.env.paths == ()


def test_options_drive_the_request_timeout_and_allowed_tools(tmp_path):
    harness = nativeHarness(tmp_path, requestTimeout=2.5)
    assert harness._request_timeout == 2.5
    assert harness._allowed_tools == ()

    tools = nativeHarness(tmp_path, allowedTools=["run_command"])
    assert tools._allowed_tools == ("run_command",)
    assert tools._tool_definitions


@pytest.mark.parametrize(
    "options,message",
    [
        ({"timeout": 5}, "Unsupported Native harness options"),
        ({"requestTimeout": 0}, "finite and positive"),
        ({"requestTimeout": True}, "finite and positive"),
        ({"requestTimeout": "5"}, "finite and positive"),
        ({"allowedTools": "run_command"}, "array of tool names"),
        ({"allowedTools": ["missing"]}, "Unknown Native tools"),
    ],
)
def test_unknown_or_invalid_options_fail_closed(tmp_path, options, message):
    with pytest.raises(ValueError, match=message):
        nativeHarness(tmp_path, options=options)


def test_missing_transport_resource_is_reported_at_construction(
    tmp_path, monkeypatch,
):
    missing = tmp_path / "missing-transport.py"
    monkeypatch.setattr(
        NativeHarness, "transportPath", classmethod(lambda cls: missing),
    )
    with pytest.raises(FileNotFoundError, match="transport resource is missing"):
        nativeHarness(tmp_path)


def test_product_default_does_not_grant_tools(tmp_path):
    from .support import nativeBuilder

    builder = nativeBuilder(tmp_path)
    NativeHarness.default(builder)
    cfg = builder.build()
    assert cfg.harness.options == {}
    harness = NativeHarness(cfg)
    assert harness._allowed_tools == ()
    assert harness._tool_definitions == []
    harness.close()


def test_business_boundary_can_grant_allowed_tools_explicitly(tmp_path):
    from .support import nativeBuilder

    builder = nativeBuilder(tmp_path)
    builder.harness.options({"allowedTools": ["run_command"]})
    harness = NativeHarness(builder.build())
    assert harness._allowed_tools == ("run_command",)
    assert harness._tool_definitions
    harness.close()
