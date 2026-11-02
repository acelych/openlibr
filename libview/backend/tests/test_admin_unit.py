from __future__ import annotations

import pytest

from libview.admin import _modelIdentifiers, _overlaps, _redact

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
    fields: list[str] = []
    redacted = _redact(values, "", fields)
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
    fields: list[str] = []
    redacted = _redact(values, "", fields)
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


def test_native_model_output_is_filtered_to_identifiers_only():
    output = "\n".join([
        "openai/gpt-5.4",
        "  cannbot/DeepSeek-V4.1-Flash  ",
        "not a model",
        "provider/model/extra",
        "provider/model:variant",
        "openai/gpt-5.4",
    ])
    assert _modelIdentifiers(output) == [
        "cannbot/DeepSeek-V4.1-Flash",
        "openai/gpt-5.4",
        "provider/model:variant",
    ]


def test_overlap_detects_equal_and_nested_paths(tmp_path):
    first = tmp_path / "library"
    second = tmp_path / "library" / "nested"
    third = tmp_path / "other"
    assert _overlaps(first, first)
    assert _overlaps(first, second)
    assert _overlaps(second, first)
    assert not _overlaps(first, third)
