"""Harness products bind explicitly; the base exposes no product catalog."""

from inspect import isabstract

import pytest

from openlibr.agent.harness import Harness
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness


pytestmark = pytest.mark.unit


def test_products_are_explicit_types_not_a_catalog():
    assert OpenCodeHarness.name == "opencode"
    assert NativeHarness.name == "native"
    for name in ("implementations", "names", "unregister", "resolve"):
        assert not hasattr(Harness, name)


def test_harness_config_schemas_are_explicit():
    assert OpenCodeHarness.configSchema() == (
        "database", "permissions", "agent", "promptMode", "alwaysOnFile",
    )
    assert NativeHarness.configSchema() == ("requestTimeout", "allowedTools")
    with pytest.raises(ValueError, match="Unknown opencode option"):
        OpenCodeHarness.validateConfig({"timeout": 1})
    with pytest.raises(ValueError, match="Unknown native option"):
        NativeHarness.validateConfig({"timeout": 1})
    with pytest.raises(ValueError, match="mapping"):
        NativeHarness.validateConfig([])


def test_abstract_base_requires_the_native_step():
    assert isabstract(Harness)
    assert Harness.__abstractmethods__ == {"_executeNative", "listModels"}
    with pytest.raises(TypeError, match="Override _executeNative"):
        class Bypass(Harness):
            name = "probe-bypass"

            def _runInContext(self, context, **options):
                pass


@pytest.mark.parametrize(
    "method",
    [
        "_runInContext", "_runLocked", "_startRun", "_validateContext",
        "_validateRunArguments", "_executeWithScope", "tokenUsage",
        "validate",
    ],
)
def test_shared_lifecycle_methods_cannot_be_overridden(method):
    with pytest.raises(TypeError, match="Override _executeNative"):
        type(
            f"LifecycleOverride_{method.lstrip('_')}",
            (Harness,),
            {
                "name": f"lifecycle-override-{method.lstrip('_')}",
                method: lambda self: None,
                "_executeNative": lambda self: None,
            },
        )
