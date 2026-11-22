"""Dependency and lifecycle boundaries are executable architecture constraints."""

import ast
from importlib.util import resolve_name
from inspect import isabstract
from pathlib import Path
import subprocess
import sys

import pytest

from openlibr.agent.harness import Harness, HarnessProducts
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness
from openlibr.agent import AgentConfigBuilder
from openlibr.agent.utils import ModelSpec


pytestmark = pytest.mark.unit


class NeutralHarness(Harness):
    name = "neutral"

    def listModels(self):
        return []

    def execute(self):
        pass


def test_configuration_modules_are_split_by_responsibility():
    import importlib

    config = importlib.import_module("openlibr.agent.utils.config")
    builder = importlib.import_module("openlibr.agent.utils.configbuilder")

    assert config.AgentConfig is builder.AgentConfig
    assert builder.AgentConfigBuilder is not None
    for removed in (
        "openlibr.agent.configuration",
        "openlibr.agent.utils.configuration",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(removed)


def test_single_abstract_harness_and_shared_lifecycle():
    assert isabstract(Harness)
    assert Harness.__abstractmethods__ == {"execute", "listModels"}
    assert not hasattr(Harness, "_executeNative")
    assert not hasattr(Harness, "_setRuntime")
    assert not hasattr(Harness, "validateInstallation")
    assert not hasattr(Harness, "copyWorkspace")
    for name in ("implementations", "names", "unregister"):
        assert not hasattr(Harness, name)
    assert not isabstract(OpenCodeHarness)
    assert not isabstract(NativeHarness)
    assert OpenCodeHarness._runInContext is Harness._runInContext
    assert NativeHarness._runInContext is Harness._runInContext
    with pytest.raises(TypeError, match="Override execute"):
        class Bypass(Harness):
            def _runInContext(self, context, **options):
                pass


def test_product_names_resolve_to_explicit_types():
    assert HarnessProducts.resolve("opencode") is OpenCodeHarness
    assert HarnessProducts.resolve("native") is NativeHarness
    with pytest.raises(KeyError):
        HarnessProducts.resolve("missing")


def test_products_are_explicit_types_not_a_catalog():
    assert OpenCodeHarness.name == "opencode"
    assert NativeHarness.name == "native"
    for name in ("implementations", "names", "unregister", "resolve"):
        assert not hasattr(Harness, name)


@pytest.mark.parametrize(
    "method",
    [
        "_runInContext", "_runLocked", "_startRun", "_validateContext",
        "_validateRunArguments", "_executeWithScope", "_listModelsGuarded",
        "tokenUsage", "validate", "complete", "fail", "cancel",
    ],
)
def test_shared_lifecycle_methods_cannot_be_overridden(method):
    with pytest.raises(TypeError, match="Override execute"):
        type(
            f"LifecycleOverride_{method.lstrip('_')}",
            (Harness,),
            {
                "name": f"lifecycle-override-{method.lstrip('_')}",
                method: lambda self: None,
                "execute": lambda self: None,
            },
        )


def test_subclasses_may_implement_hooks():
    class HookHarness(Harness):
        name = "hook-harness-test"

        def _supports(self, feature):
            return super()._supports(feature)

        def listModels(self):
            return [ModelSpec("hook", "model")]

        def _createSerializer(self):
            return super()._createSerializer()

        def execute(self):
            pass

    assert HookHarness.name == "hook-harness-test"
    assert not hasattr(Harness, "implementations")


def test_provider_required_is_inherited_by_subclasses():
    class InheritedProviderHarness(NativeHarness):
        name = "inherited-provider"

    assert InheritedProviderHarness.providerRequired is True
    assert InheritedProviderHarness.providerId == "native"


def test_fixed_provider_id_requires_provider_required():
    with pytest.raises(TypeError, match="providerId requires providerRequired"):
        class InvalidProviderMetadata(Harness):
            name = "invalid-provider-metadata"
            providerId = "third"

            @classmethod
            def assembleConfig(cls, cfg):
                return None

            def listModels(self):
                return []

            def execute(self):
                pass


def test_adapter_extension_defaults_are_product_neutral():
    builder = AgentConfigBuilder()
    builder.harness(NeutralHarness)
    config = builder.build()
    assert not hasattr(Harness, "executable")
    assert not hasattr(NativeHarness, "executable")
    assert not hasattr(OpenCodeHarness, "executable")
    assert Harness.supportedVersion is None
    assert OpenCodeHarness.supportedVersion == "1.19.4"
    assert NativeHarness.supportedVersion is None
    assert Harness.prerequisitePaths(config) == ()
    Harness.validateExecutionPolicy(object())
    assert Harness.modelSelector(ModelSpec("vendor", "model")) == "vendor/model"
    assert Harness.formatModel(ModelSpec("vendor", "model")) == "vendor/model"
    assert NativeHarness.modelSelector(ModelSpec("native", "model")) == "model"
    assert NativeHarness.formatModel(ModelSpec("native", "model")) == "model"
    assert ("HTTP worker", NativeHarness.transportPath()) in (
        NativeHarness.prerequisitePaths(config)
    )


def test_run_scope_is_not_a_public_execution_contract():
    import openlibr.agent.exec as execution

    assert not hasattr(execution, "RunEnvironment")
    assert not hasattr(Harness, "runEnvironment")
    assert not hasattr(Harness, "modelEnvironment")
    assert not hasattr(Harness, "_environment")


def imports(path):
    return [
        node for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.ImportFrom)
    ]


def module_imports(path, root):
    relative = path.relative_to(root).with_suffix("")
    package = ".".join(("openlibr", "agent", *relative.parts[:-1]))
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            name = "." * node.level + (node.module or "")
            yield resolve_name(name, package) if node.level else name


def test_upstream_dependencies_and_construction_boundary():
    root = Path(__file__).resolve().parents[2] / "openlibr" / "agent"
    downstream = (
        "openlibr.agent.agent",
    )
    for file in root.rglob("*.py"):
        dependencies = set(module_imports(file, root))
        assert not any(
            name == "openlibr"
            or (
                name.startswith("openlibr.")
                and name != "openlibr.agent"
                and not name.startswith("openlibr.agent.")
            )
            for name in dependencies
        ), file
        if file.is_relative_to(root / "harness"):
            assert not any(
                name == "openlibr.agent"
                or any(
                    name == item or name.startswith(item + ".")
                    for item in downstream
                )
                for name in dependencies
            ), file
        if file.is_relative_to(root / "exec"):
            assert not any(
                name == "openlibr.agent"
                or name == "openlibr.agent.harness"
                or name.startswith("openlibr.agent.harness.")
                for name in dependencies
            ), file
    dependencies = set(module_imports(root / "agent.py", root))
    assert any(
        name == "openlibr.agent.utils.configbuilder"
        or name.startswith("openlibr.agent.utils.configbuilder.")
        for name in dependencies
    )
    assert not any(
        name.startswith("openlibr.agent.harness.entry")
        for name in dependencies
    )


def test_execution_facilities_do_not_import_entries_or_harness():
    package = Path(__file__).resolve().parents[2] / "openlibr" / "agent"
    assert (package / "harness" / "entry" / "opencode.py").is_file()
    for file in (package / "exec").glob("*.py"):
        dependencies = set(module_imports(file, package))
        assert not any(
            name == "openlibr.agent"
            or name == "openlibr.agent.harness"
            or name.startswith("openlibr.agent.harness.")
            for name in dependencies
        ), file


@pytest.mark.integration
def test_public_import_is_independent_of_downstream_and_products(tmp_path):
    root = Path(__file__).resolve().parents[2]
    code = '''
import importlib.abc
import sys
class NoApplication(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if (
            fullname.startswith("openlibr.")
            and fullname != "openlibr.agent"
            and not fullname.startswith("openlibr.agent.")
        ):
            raise ImportError("Upstream must not load the application")
sys.meta_path.insert(0, NoApplication())
sys.path.insert(0, sys.argv[1])
from openlibr import agent
for name in agent.__all__:
    getattr(agent, name)
assert "openlibr.agent.harness.entry" not in sys.modules
assert "openlibr.config" not in sys.modules
assert "openlibr.core" not in sys.modules
assert "openlibr.workflows" not in sys.modules
assert "RunEnvironment" not in agent.__all__
'''
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(root)], cwd=tmp_path,
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_cli_workflow_entry_delegates_to_the_business_invocation():
    package = Path(__file__).resolve().parents[2] / "openlibr"
    nodes = imports(package / "cli" / "workflows.py")
    assert all(
        not node.module or "harness" not in node.module.split(".")
        for node in nodes
    )
    assert any(
        node.module in {"workflows", "workflows.invocation"}
        and any(name.name == "WorkflowInvocation" for name in node.names)
        for node in nodes
    )


def test_workflow_controller_does_not_import_terminal_rendering():
    package = Path(__file__).resolve().parents[2] / "openlibr"
    tree = ast.parse((package / "workflows" / "controller.py").read_text())
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.extend(node.module.split("."))
    assert not {"yaml", "cli", "channel", "output"}.intersection(modules)


def test_hook_callable_kind_is_enforced():
    class_hooks = (
        "parseModel", "modelSelector", "formatModel",
        "prerequisitePaths", "_validateOptions", "_validateFixedConfig",
        "validateExecutionPolicy", "default", "_configure",
    )
    for hook in class_hooks:
        with pytest.raises(TypeError, match="class-level hook"):
            type(
                f"WrongClassHook_{hook.lstrip('_')}",
                (Harness,), {hook: lambda self, *args: None},
            )

    instance_hooks = (
        "_createSerializer", "listModels", "execute",
    )
    for hook in instance_hooks:
        with pytest.raises(TypeError, match="instance-level hook"):
            type(
                f"WrongInstanceHook_{hook.lstrip('_')}",
                (Harness,), {hook: classmethod(lambda cls, *args: None)},
            )


def test_failed_harness_construction_releases_the_execution_binding(
    tmp_path, monkeypatch,
):
    import openlibr.agent.harness.base as baseModule

    closed = []

    class FakeExecution:
        def __init__(self, cfg):
            self.cfg = cfg

        def close(self):
            closed.append(True)

    class BrokenSerializerHarness(Harness):
        name = "broken-serializer"

        def listModels(self):
            return []

        def execute(self):
            pass

        def _createSerializer(self):
            raise RuntimeError("serializer failed")

    monkeypatch.setattr(baseModule, "ExecutionEnvironment", FakeExecution)
    builder = AgentConfigBuilder()
    builder.harness(BrokenSerializerHarness)
    builder.env.workspace(tmp_path)
    cfg = builder.build()

    with pytest.raises(RuntimeError, match="serializer failed"):
        BrokenSerializerHarness(cfg)
    assert closed == [True]
