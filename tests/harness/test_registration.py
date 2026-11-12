"""Named Harness subclasses register with the base; entry import is explicit."""

from inspect import isabstract

import pytest

from openlibr.agent.harness import Harness
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness


pytestmark = pytest.mark.unit


def test_entry_harnesses_register_automatically():
    assert Harness.resolve("opencode") is OpenCodeHarness
    assert Harness.resolve("native") is NativeHarness
    assert {"native", "opencode"} <= set(Harness.names())


def test_new_named_subclass_is_resolvable():
    class Probe(Harness):
        name = "probe-registration"

        @classmethod
        def assembleConfig(cls, cfg) -> None:
            return None

        def _executeNative(self):
            pass

    assert Harness.resolve("probe-registration") is Probe
    assert "probe-registration" in Harness.names()


def test_unknown_name_is_rejected():
    with pytest.raises(KeyError):
        Harness.resolve("missing")


def test_duplicate_name_is_rejected():
    with pytest.raises(TypeError, match="already registered"):
        class Duplicate(Harness):
            name = "opencode"

            @classmethod
            def assembleConfig(cls, cfg) -> None:
                return None

            def _executeNative(self):
                pass


def test_harness_config_schemas_are_explicit():
    assert OpenCodeHarness.configSchema() == (
        "executable", "configFile", "database", "permissions", "agent",
        "promptMode", "alwaysOnFile",
    )
    assert NativeHarness.configSchema() == (
        "baseUrl", "apiKeyEnv", "requestTimeout", "allowedTools",
    )
    with pytest.raises(ValueError, match="Unknown opencode option"):
        OpenCodeHarness.validateConfig({"timeout": 1})
    with pytest.raises(ValueError, match="Unknown native option"):
        NativeHarness.validateConfig({"timeout": 1})
    with pytest.raises(ValueError, match="mapping"):
        NativeHarness.validateConfig([])


def test_abstract_base_requires_the_native_step():
    assert isabstract(Harness)
    assert Harness.__abstractmethods__ == {"_executeNative", "assembleConfig"}
    with pytest.raises(TypeError, match="Override _executeNative"):
        class Bypass(Harness):
            name = "probe-bypass"

            @classmethod
            def assembleConfig(cls, cfg) -> None:
                return None

            def run(self):
                pass


@pytest.mark.parametrize("method", ["load", "eject", "_executeWithScope", "tokenUsage"])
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
