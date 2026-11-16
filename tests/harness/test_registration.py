"""Named Harness subclasses register with the base; entry import is explicit."""

from inspect import isabstract

import pytest

from openlibr.agent.harness import Harness
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness


pytestmark = pytest.mark.unit


def test_entry_harnesses_register_automatically():
    catalog = Harness.implementations()
    assert catalog["opencode"] is OpenCodeHarness
    assert catalog["native"] is NativeHarness
    assert {"native", "opencode"} <= set(Harness.names())


def test_new_named_subclass_is_listed():
    class Probe(Harness):
        name = "probe-registration"

        def listModels(self):
            return []

        def _executeNative(self):
            pass

    assert Harness.implementations()["probe-registration"] is Probe
    assert "probe-registration" in Harness.names()


def test_resolve_is_not_a_public_entry():
    assert not hasattr(Harness, "resolve")
    with pytest.raises(KeyError):
        Harness.implementations()["missing"]


def test_failed_entry_import_is_cached_without_a_loaded_state(monkeypatch):
    import sys

    import openlibr.agent.harness as harnessPackage

    monkeypatch.setattr(Harness, "_entryLoaded", False)
    monkeypatch.setattr(Harness, "_entryError", None)
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "openlibr.agent.harness.entry", None)
        patch.delattr(harnessPackage, "entry", raising=False)
        with pytest.raises(ImportError):
            Harness.names()
        assert Harness._entryLoaded is False
        assert isinstance(Harness._entryError, ImportError)
        with pytest.raises(ImportError):
            Harness.names()
    Harness._entryError = None
    assert {"native", "opencode"} <= set(Harness.names())


def test_duplicate_name_is_rejected():
    with pytest.raises(TypeError, match="already registered"):
        class Duplicate(Harness):
            name = "opencode"

            def listModels(self):
                return []

            def _executeNative(self):
                pass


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
        "validateInstallation",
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
