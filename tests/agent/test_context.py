"""Context resolution and assembly behavior."""

import hashlib
import os
from pathlib import Path

import pytest

from openlibr.agent.context import (
    AlwaysOnContext,
    ContextAssembler,
    ContextManifest,
    ContextPlan,
    ContextProfile,
    ContextSource,
    ReferenceResolver,
    StartupMessage,
)
from openlibr.agent.executor import AgentInvocation


pytestmark = pytest.mark.unit


def text(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def source(path: Path, mode, *, purpose="test", required=True, revision=None):
    return ContextSource(str(path), purpose, mode, required, revision)


def startupProfile(tmp_path: Path, template: str = "activity={{activity}}"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    system = text(tmp_path / "system.md", "system")
    tools = text(tmp_path / "tools.md", "tools")
    startup = text(tmp_path / "startup.md", template)
    return ContextProfile(
        "librarian",
        source(system, "full", purpose="system"),
        (),
        (
            source(tools, "full", purpose="tools"),
            source(startup, "full", purpose="startup"),
        ),
    )


def test_reference_resolver_supports_declared_load_modes(tmp_path):
    path = text(tmp_path / "source.txt", "alpha\nbeta\ngamma\n")
    resolver = ReferenceResolver()
    revision = hashlib.sha256(path.read_bytes()).hexdigest()

    full = resolver.resolve(source(path, "full"))
    assert full.content == "alpha\nbeta\ngamma\n"
    assert full.loadedRange == "full" and full.resolvedRevision == revision

    reference = resolver.resolve(source(path, "reference"))
    assert reference.content == ""
    assert reference.loadedRange == "none" and reference.resolvedRevision == revision

    excerpt = resolver.resolve(source(path, ("excerpt", 2, 3)))
    assert excerpt.content == "beta\ngamma" and excerpt.loadedRange == (2, 3)


@pytest.mark.parametrize("mode", [("excerpt", 0, 1), ("excerpt", 2, 4)])
def test_reference_resolver_rejects_invalid_or_out_of_range_excerpt(tmp_path, mode):
    path = text(tmp_path / "source.txt", "one\ntwo\nthree\n")
    with pytest.raises(ValueError, match="load mode|out of range"):
        ReferenceResolver().resolve(source(path, mode))


def test_reference_resolver_rejects_revision_mismatch_and_non_utf8(tmp_path):
    path = text(tmp_path / "source.txt", "text")
    with pytest.raises(ValueError, match="revision"):
        ReferenceResolver().resolve(
            source(path, "full", required=False, revision="0" * 64)
        )

    binary = tmp_path / "binary.txt"
    binary.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match="UTF-8"):
        ReferenceResolver().resolve(source(binary, "full", required=False))


def test_reference_resolver_rejects_symlinks_and_non_regular_files(tmp_path):
    real = text(tmp_path / "real.txt", "real")
    link = tmp_path / "link.txt"
    os.symlink(real, link)
    resolver = ReferenceResolver()

    with pytest.raises(ValueError, match="symlink"):
        resolver.resolve(source(link, "full"))
    with pytest.raises(ValueError, match="symlink"):
        resolver.resolve(source(link, "full", required=False))

    directory = tmp_path / "directory"
    directory.mkdir()
    with pytest.raises(ValueError, match="regular file"):
        resolver.resolve(source(directory, "full", required=False))

    realDirectory = tmp_path / "real-directory"
    realDirectory.mkdir()
    text(realDirectory / "file.txt", "linked")
    directoryLink = tmp_path / "directory-link"
    os.symlink(realDirectory, directoryLink)
    with pytest.raises(ValueError, match="symlink"):
        resolver.resolve(source(directoryLink / "file.txt", "full", required=False))


def test_optional_missing_source_is_recorded_without_failing_the_plan(tmp_path):
    profile = startupProfile(tmp_path)
    missing = tmp_path / "missing.md"
    profile = ContextProfile(
        profile.role,
        profile.systemPromptReference,
        (),
        (*profile.alwaysOnSources, source(missing, "full", purpose="background", required=False)),
    )
    invocation = AgentInvocation(
        "work", profile=profile, startupData={"activity": "tagging"},
    )
    plan = ContextAssembler().assemble(invocation)

    assert plan.assemblyStatus == "ready"
    assert plan.startupMessage.content == "activity=tagging"
    assert [block.sourceReference for block in plan.alwaysOnContext.blocks] == [
        profile.systemPromptReference.reference,
        profile.alwaysOnSources[0].reference,
    ]
    assert plan.manifest.unresolvedReferences == (str(missing),)
    assert any(
        state["source"] == str(missing) and state["state"] == "unresolved"
        for state in plan.manifest.sourceStates
    )
    assert any(
        decision["source"] == str(missing) and decision["decision"] == "skip"
        for decision in plan.manifest.loadDecisions
    )
    assert ContextAssembler().assemble(
        AgentInvocation("work", contextPlan=plan)
    ) is plan


def test_manifest_records_actual_sources_including_startup_template(tmp_path):
    profile = startupProfile(tmp_path)
    startup = profile.alwaysOnSources[-1]
    invocation = AgentInvocation(
        "work", profile=profile, startupData={"activity": "checking"},
    )
    plan = ContextAssembler().assemble(invocation)

    states = {state["source"]: state for state in plan.manifest.sourceStates}
    assert states[profile.systemPromptReference.reference]["state"] == "loaded"
    assert states[profile.alwaysOnSources[0].reference]["state"] == "loaded"
    assert states[startup.reference]["state"] == "loaded"
    assert states[startup.reference]["revision"] == hashlib.sha256(
        Path(startup.reference).read_bytes()
    ).hexdigest()
    decisions = {decision["source"]: decision for decision in plan.manifest.loadDecisions}
    assert decisions[startup.reference]["decision"] == "include"
    assert plan.manifest.unresolvedReferences == ()


def test_startup_data_is_rendered_once_from_the_resolved_template(tmp_path):
    profile = startupProfile(tmp_path, "value={{value}}\n{{materials}}")
    invocation = AgentInvocation(
        "work", profile=profile,
        startupData={"value": "{{value}}", "text": "hello"},
    )
    plan = ContextAssembler().assemble(invocation)

    assert "value={{value}}" in plan.startupMessage.content
    assert "hello" in plan.startupMessage.content
    assert all(
        "{{value}}" not in block.content
        for block in plan.alwaysOnContext.blocks
    )
    assert profile.alwaysOnSources[-1].reference not in {
        block.sourceReference for block in plan.alwaysOnContext.blocks
    }


def test_finish_only_renders_the_finish_template_without_materials(tmp_path):
    profile = startupProfile(tmp_path, "finish: {{note}}")
    invocation = AgentInvocation(
        "work", profile=profile,
        startupData={"finishOnly": True, "note": "{{note}}", "text": "ignored"},
    )
    plan = ContextAssembler().assemble(invocation)

    assert plan.startupMessage.content == "finish: {{note}}"


def test_profile_drives_assembly_even_when_a_resolved_plan_is_present(tmp_path):
    first = startupProfile(tmp_path / "first", "first={{activity}}")
    second = startupProfile(tmp_path / "second", "second={{activity}}")
    old = ContextPlan(
        "work", "ready", AlwaysOnContext(()), StartupMessage("old"),
        ContextManifest((), (), ()),
    )
    invocation = AgentInvocation(
        "work", contextPlan=old, profile=first,
        startupData={"activity": "tagging"},
    )

    plan = ContextAssembler().assemble(invocation, first)
    assert plan is not old
    assert plan.startupMessage.content == "first=tagging"
    assert [block.content for block in plan.alwaysOnContext.blocks] == ["system", "tools"]

    plan = ContextAssembler().assemble(invocation)
    assert plan.startupMessage.content == "first=tagging"

    with pytest.raises(ValueError, match="profiles differ"):
        ContextAssembler().assemble(invocation, second)


def test_plan_without_profile_is_validated_but_profile_is_never_ignored(tmp_path):
    old = ContextPlan(
        "work", "ready", AlwaysOnContext(()), StartupMessage("old"),
        ContextManifest((), (), ()),
    )
    plan = ContextAssembler().assemble(AgentInvocation("work", contextPlan=old))
    assert plan is old

    profile = startupProfile(tmp_path, "new={{activity}}")
    invocation = AgentInvocation(
        "work", contextPlan=old, profile=profile,
        startupData={"activity": "tagging"},
    )
    assert ContextAssembler().assemble(invocation).startupMessage.content == "new=tagging"

    with pytest.raises(ValueError, match="context plan or context profile"):
        AgentInvocation("work")


def readyPlan(manifest=None):
    return ContextPlan(
        "work", "ready", AlwaysOnContext(()), StartupMessage("go"),
        manifest if manifest is not None else ContextManifest((), (), ()),
    )


def test_explicit_plan_allows_only_recorded_optional_skip():
    valid = readyPlan(ContextManifest(
        ({"source": "missing", "state": "unresolved", "required": "false"},),
        ({"source": "missing", "decision": "skip", "reason": "not found"},),
        ("missing",),
    ))
    assert ContextAssembler().assemble(AgentInvocation("work", contextPlan=valid)) is valid

    with pytest.raises(ValueError, match="optional skip"):
        ContextAssembler().assemble(AgentInvocation(
            "work", contextPlan=readyPlan(ContextManifest((), (), ("required",))),
        ))

    incomplete = readyPlan(ContextManifest(
        ({"source": "missing", "state": "unresolved", "required": "true"},),
        ({"source": "missing", "decision": "skip", "reason": "not found"},),
        ("missing",),
    ))
    with pytest.raises(ValueError, match="optional skip"):
        ContextAssembler().assemble(AgentInvocation("work", contextPlan=incomplete))


def test_ready_plan_rejects_invalid_context_types():
    with pytest.raises(TypeError, match="alwaysOnContext"):
        ContextAssembler().assemble(AgentInvocation(
            "work", contextPlan=ContextPlan(
                "work", "ready", object(), StartupMessage("go"), ContextManifest((), (), ()),
            ),
        ))
    with pytest.raises(TypeError, match="startupMessage"):
        ContextAssembler().assemble(AgentInvocation(
            "work", contextPlan=ContextPlan(
                "work", "ready", AlwaysOnContext(()), object(), ContextManifest((), (), ()),
            ),
        ))
    with pytest.raises(TypeError, match="manifest"):
        ContextAssembler().assemble(AgentInvocation(
            "work", contextPlan=ContextPlan(
                "work", "ready", AlwaysOnContext(()), StartupMessage("go"), object(),
            ),
        ))
    with pytest.raises(TypeError, match="block 0"):
        ContextAssembler().assemble(AgentInvocation(
            "work", contextPlan=ContextPlan(
                "work", "ready", AlwaysOnContext((object(),)), StartupMessage("go"),
                ContextManifest((), (), ()),
            ),
        ))


def test_optional_source_with_file_ancestor_is_not_treated_as_missing(tmp_path):
    parent = text(tmp_path / "parent", "file")
    with pytest.raises(ValueError, match="ancestor is not a directory"):
        ReferenceResolver().resolve(source(parent / "child", "full", required=False))

    profile = startupProfile(tmp_path)
    profile = ContextProfile(
        profile.role, profile.systemPromptReference, (),
        (*profile.alwaysOnSources, source(
            parent / "child", "full", purpose="background", required=False,
        )),
    )
    with pytest.raises(ValueError, match="ancestor is not a directory"):
        ContextAssembler().assemble(AgentInvocation(
            "work", profile=profile, startupData={"activity": "tagging"},
        ))


def test_required_system_and_auxiliary_sources_reject_empty_text(tmp_path):
    system = text(tmp_path / "system.md", "")
    tools = text(tmp_path / "tools.md", "tools")
    startup = text(tmp_path / "startup.md", "go {{activity}}")
    emptySystem = ContextProfile(
        "role",
        source(system, "full", purpose="system"),
        (),
        (source(tools, "full", purpose="auxiliary"), source(startup, "full", purpose="startup")),
    )
    with pytest.raises(ValueError, match="Required context source is empty"):
        ContextAssembler().assemble(AgentInvocation(
            "work", profile=emptySystem, startupData={"activity": "tagging"},
        ))

    system = text(tmp_path / "system-ok.md", "system")
    emptyTools = text(tmp_path / "tools-empty.md", "   \n")
    emptyAuxiliary = ContextProfile(
        "role",
        source(system, "full", purpose="system"),
        (),
        (source(emptyTools, "full", purpose="auxiliary"), source(startup, "full", purpose="startup")),
    )
    with pytest.raises(ValueError, match="Required context source is empty"):
        ContextAssembler().assemble(AgentInvocation(
            "work", profile=emptyAuxiliary, startupData={"activity": "tagging"},
        ))

    background = text(tmp_path / "background.md", "")
    profile = ContextProfile(
        "role",
        source(system, "full", purpose="system"),
        (),
        (
            source(tools, "full", purpose="auxiliary"),
            source(background, "reference", purpose="background"),
            source(startup, "full", purpose="startup"),
        ),
    )
    plan = ContextAssembler().assemble(AgentInvocation(
        "work", profile=profile, startupData={"activity": "tagging"},
    ))
    referenceBlock = next(
        block for block in plan.alwaysOnContext.blocks
        if block.sourceReference == str(background)
    )
    assert referenceBlock.content == "" and referenceBlock.loadedRange == "none"


@pytest.mark.parametrize("value", [
    object(), [object()], {1: "value"}, float("nan"), ("tuple",),
])
def test_invocation_rejects_non_json_startup_data(value):
    with pytest.raises(ValueError, match="JSON|keys|finite"):
        AgentInvocation(
            "work", contextPlan=readyPlan(), startupData={"value": value},
        )


def test_invocation_accepts_nested_json_startup_data():
    data = {"a": [1, True, None, {"b": "c"}]}
    invocation = AgentInvocation("work", contextPlan=readyPlan(), startupData=data)
    assert invocation.startupData == data
