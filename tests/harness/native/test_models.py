"""Native model discovery parsing through a scripted transport runner."""

import json
import sys

import pytest

from openlibr.agent.exec import ProcessExecution
from openlibr.agent.harness.native import NativeHarness

from .support import nativeHarness, nativeProvider


pytestmark = pytest.mark.unit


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


def test_list_models_sends_the_models_operation_and_parses_ids(tmp_path):
    harness = nativeHarness(
        tmp_path,
        provider=nativeProvider(
            "http://127.0.0.1:9/v1/", api_key="listing-secret",
        ),
        requestTimeout=12.5,
    )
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
    assert call["timeout"] == 12.5


@pytest.mark.parametrize("identifier", ["", "   ", 5, None])
def test_list_models_rejects_invalid_model_ids(tmp_path, identifier):
    harness = nativeHarness(tmp_path)
    harness._runner = FakeTransportRunner(stdout={
        "ok": True, "body": {"data": [{"id": "ok"}, {"id": identifier}]},
    })

    with pytest.raises(RuntimeError, match="invalid model entry"):
        harness.listModels()


def test_list_models_defers_environment_and_cwd_to_the_runner(tmp_path):
    harness = nativeHarness(
        tmp_path,
        provider=nativeProvider("http://127.0.0.1:9/v1"),
        environment={"STATIC": "value"},
    )
    runner = FakeTransportRunner()
    harness._runner = runner

    assert harness.listModels() == []

    call = runner.calls[0]
    assert call["cancellation"] is None
    assert "environment" not in call
    assert "cwd" not in call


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
    harness = nativeHarness(tmp_path)
    harness._runner = FakeTransportRunner(stdout=stdout)

    with pytest.raises(RuntimeError, match=message):
        harness.listModels()


def test_list_models_reports_worker_failure_and_timeout(tmp_path):
    failed = nativeHarness(tmp_path)
    failed._runner = FakeTransportRunner(
        response=ProcessExecution("failed", None, error="worker blew up"),
    )
    with pytest.raises(RuntimeError, match="worker blew up"):
        failed.listModels()

    timedOut = nativeHarness(tmp_path, requestTimeout=2.5)
    timedOut._runner = FakeTransportRunner(
        response=ProcessExecution("timed_out", None),
    )
    with pytest.raises(RuntimeError, match="timed out after 2.5 seconds"):
        timedOut.listModels()


def test_provider_models_are_discovered_without_a_default_model(tmp_path):
    from openlibr.agent.utils import ModelEntry, ProviderConfig, ProviderEntry

    provider = ProviderConfig({
        "native": ProviderEntry(
            "http://127.0.0.1:9/v1", "secret",
            (ModelEntry("alpha"), ModelEntry("beta")),
        ),
    })
    harness = nativeHarness(tmp_path, model=None, provider=provider)
    harness._runner = FakeTransportRunner(stdout={
        "ok": True,
        "body": {"data": [{"id": "alpha"}, {"id": "beta"}]},
    })

    models = harness.listModels()

    assert [(model.provider, model.name) for model in models] == [
        ("native", "alpha"), ("native", "beta"),
    ]
