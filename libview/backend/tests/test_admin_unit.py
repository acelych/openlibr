from __future__ import annotations

import pytest

from libview.admin.harnesses import HarnessSettings
from libview.admin.paths import PathSafety
from libview.admin.settings import Redaction

pytestmark = pytest.mark.unit


def test_redaction_nulls_environment_and_credential_fields():
    values = {
        "paths": {"library": "library"},
        "environment": {
            "common": {"API_TOKEN": "secret", "PLAIN": "value"},
            "opencode": {"OPENCODE_DISABLE_PROJECT_CONFIG": "true"},
        },
        "harnesses": {
            "opencode": {"model": "provider/model", "secretKey": "hidden"},
        },
    }
    redacted, fields = Redaction.apply(values)
    assert redacted["paths"]["library"] == "library"
    assert redacted["environment"]["common"]["API_TOKEN"] is None
    assert redacted["environment"]["common"]["PLAIN"] is None
    assert redacted["environment"]["opencode"]["OPENCODE_DISABLE_PROJECT_CONFIG"] is None
    assert redacted["harnesses"]["opencode"]["model"] == "provider/model"
    assert redacted["harnesses"]["opencode"]["secretKey"] is None
    assert "environment.common.API_TOKEN" in fields
    assert "environment.common.PLAIN" in fields
    assert "harnesses.opencode.secretKey" in fields
    assert values["environment"]["common"]["API_TOKEN"] == "secret"


def test_redaction_covers_nested_harness_environments_and_credential_lists():
    secret = "SYNTHETIC-NATIVE-SECRET"
    values = {
        "environment": {"native": {"CUSTOM_BEARER": secret}},
        "harnesses": {
            "native": {
                "model": "local/model",
                "apiKeyEnv": "CUSTOM_BEARER",
                "environment": {
                    "CUSTOM_BEARER": secret,
                    "PLAIN_SETTING": "not-secret-but-still-environment",
                },
                "allowedTools": [
                    "run_command",
                    {
                        "name": "tool",
                        "secret": secret,
                        "nested": [{"accessKey": secret}],
                    },
                ],
            },
        },
    }
    redacted, fields = Redaction.apply(values)
    assert redacted["environment"]["native"]["CUSTOM_BEARER"] is None
    assert redacted["harnesses"]["native"]["environment"]["CUSTOM_BEARER"] is None
    assert redacted["harnesses"]["native"]["environment"]["PLAIN_SETTING"] is None
    assert redacted["harnesses"]["native"]["allowedTools"][1]["secret"] is None
    assert redacted["harnesses"]["native"]["allowedTools"][1]["nested"][0]["accessKey"] is None
    assert "harnesses.native.environment.CUSTOM_BEARER" in fields
    assert "harnesses.native.environment.PLAIN_SETTING" in fields
    assert "harnesses.native.allowedTools.1.secret" in fields
    assert "harnesses.native.allowedTools.1.nested.0.accessKey" in fields
    assert values["harnesses"]["native"]["environment"]["CUSTOM_BEARER"] == secret
    assert values["harnesses"]["native"]["allowedTools"][1]["secret"] == secret


def test_native_harness_options_exclude_gateway_and_fixed_fields():
    from openlibr.agent.harness.native import NativeHarness

    options = HarnessSettings.options(NativeHarness, {
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
        "model": "local/model",
        "requestTimeout": 12.0,
        "allowedTools": ["run_command"],
    })
    assert options == {"requestTimeout": 12.0, "allowedTools": ["run_command"]}


def test_native_gateway_comes_only_from_the_fixed_field():
    gateway = HarnessSettings.gateway({
        "gateway": "http://127.0.0.1:8080/v1",
    })
    assert gateway is not None
    assert gateway.base_url == "http://127.0.0.1:8080/v1"
    assert gateway.api_key_env is None

    assert HarnessSettings.gateway({
        "baseUrl": "http://127.0.0.1:8080/v1",
        "apiKeyEnv": "LEGACY_KEY",
    }) is None


def test_overlap_detects_equal_and_nested_paths(tmp_path):
    first = tmp_path / "library"
    second = tmp_path / "library" / "nested"
    third = tmp_path / "other"
    assert PathSafety.overlaps(first, first)
    assert PathSafety.overlaps(first, second)
    assert PathSafety.overlaps(second, first)
    assert not PathSafety.overlaps(first, third)
