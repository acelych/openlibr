"""Context declarations, strict source resolution and input-mode assembly."""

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


def source(path: Path, mode="full", *, purpose="auxiliary", required=True, revision=None):
    return ContextSource(str(path), purpose, mode, required, revision)


def profile(tmp_path: Path, *, withStartup: bool = False) -> ContextProfile:
    tmp_path.mkdir(parents=True, exist_ok=True)
    system = text(tmp_path / "system.md", "system")
    tools = text(tmp_path / "tools.md", "tools")
    sources = [source(tools, purpose="auxiliary")]
    if withStartup:
        sources.append(source(text(tmp_path / "startup.md", "go"), purpose="startup"))
    return ContextProfile(
        "librarian",
        source(system, purpose="system"),
        (),
        tuple(sources),
    )


def readyPlan(*, message="go", blocks=(), manifest=None) -> ContextPlan:
    return ContextPlan(
        "work",
        "ready",
        AlwaysOnContext(tuple(blocks)),
        StartupMessage(message),
        manifest if manifest is not None else ContextManifest((), (), ()),
    )


def test_reference_resolver_supports_declared_load_modes(tmp_path):
    path = text(tmp_path / "source.txt", "alpha\nbeta\ngamma\n")
    resolver = ReferenceResolver()
    revision = hashlib.sha256(path.read_bytes()).hexdigest()

    full = resolver.resolve(source(path))
    assert full.content == "alpha\nbeta\ngamma\n"
    assert full.loadedRange == "full" and full.resolvedRevision == revision

    reference = resolver.resolve(source(path, "reference", purpose="background"))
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
        ReferenceResolver().resolve(source(path, required=False, revision="0" * 64))

    binary = tmp_path / "binary.txt"
    binary.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match="UTF-8"):
        ReferenceResolver().resolve(source(binary, required=False))


def test_reference_resolver_rejects_symlinks_and_non_regular_files(tmp_path):
    real = text(tmp_path / "real.txt", "real")
    link = tmp_path / "link.txt"
    os.symlink(real, link)
    resolver = ReferenceResolver()

    with pytest.raises(ValueError, match="symlink"):
        resolver.resolve(source(link))
    with pytest.raises(ValueError, match="symlink"):
        resolver.resolve(source(link, required=False))

    directory = tmp_path / "directory"
    directory.mkdir()
    with pytest.raises(ValueError, match="regular file"):
        resolver.resolve(source(directory, required=False))

    realDirectory = tmp_path / "real-directory"
    realDirectory.mkdir()
    text(realDirectory / "file.txt", "linked")
    directoryLink = tmp_path / "directory-link"
    os.symlink(realDirectory, directoryLink)
    with pytest.raises(ValueError, match="symlink"):
        resolver.resolve(source(directoryLink / "file.txt", required=False))


def test_optional_source_with_file_ancestor_is_not_treated_as_missing(tmp_path):
    parent = text(tmp_path / "parent", "file")
    with pytest.raises(ValueError, match="ancestor is not a directory"):
        ReferenceResolver().resolve(source(parent / "child", required=False))


def test_direct_message_needs_no_profile_or_template(tmp_path):
    plan = ContextAssembler().assemble(AgentInvocation("work", message="hello"))

    assert plan.assemblyStatus == "ready"
    assert plan.startupMessage.content == "hello"
    assert plan.alwaysOnContext.blocks == ()
    assert plan.manifest.unresolvedReferences == ()


def test_direct_message_uses_stable_profile_sources_without_a_template(tmp_path):
    declared = profile(tmp_path)
    plan = ContextAssembler().assemble(
        AgentInvocation("work", message="hello", profile=declared)
    )

    assert plan.startupMessage.content == "hello"
    assert [block.content for block in plan.alwaysOnContext.blocks] == ["system", "tools"]
    assert plan.manifest.unresolvedReferences == ()
    assert plan.manifest.sourceStates[-1]["source"] == declared.alwaysOnSources[0].reference


def test_startup_sources_are_rejected_when_mixed_into_always_on(tmp_path):
    with pytest.raises(ValueError, match="Startup templates must not be mixed"):
        profile(tmp_path, withStartup=True)


def test_explicit_template_calls_the_generic_callback_and_records_the_source(tmp_path):
    declared = profile(tmp_path)
    template = text(tmp_path / "startup.md", "activity={{activity}}")
    calls = []

    def compose(body, data):
        calls.append((body, dict(data)))
        return body.replace("{{activity}}", data["activity"])

    invocation = AgentInvocation(
        "work",
        profile=declared,
        startupSource=source(template, purpose="startup"),
        startupData={"activity": "tagging"},
    )
    plan = ContextAssembler(compose).assemble(invocation)

    assert calls == [("activity={{activity}}", {"activity": "tagging"})]
    assert plan.startupMessage.content == "activity=tagging"
    assert [block.content for block in plan.alwaysOnContext.blocks] == ["system", "tools"]
    states = {state["source"]: state for state in plan.manifest.sourceStates}
    assert states[str(template)]["state"] == "loaded"
    assert states[str(template)]["revision"] == hashlib.sha256(
        template.read_bytes()
    ).hexdigest()


def test_explicit_template_requires_a_callback_and_a_nonempty_body(tmp_path):
    declared = profile(tmp_path)
    template = text(tmp_path / "startup.md", "go")
    invocation = AgentInvocation(
        "work", profile=declared, startupSource=source(template, purpose="startup"),
    )
    with pytest.raises(ValueError, match="composeStartup callback"):
        ContextAssembler().assemble(invocation)

    with pytest.raises(ValueError, match="empty text"):
        ContextAssembler(lambda body, data: "  ").assemble(invocation)

    referenceOnly = AgentInvocation(
        "work",
        profile=declared,
        startupSource=source(
            text(tmp_path / "reference.md", "body"), "reference", purpose="startup",
        ),
    )
    with pytest.raises(ValueError, match="no text body"):
        ContextAssembler(lambda body, data: body).assemble(referenceOnly)


def test_mixed_or_unused_explicit_inputs_fail_before_execution(tmp_path):
    declared = profile(tmp_path)
    template = text(tmp_path / "startup.md", "go")
    with pytest.raises(ValueError, match="cannot be combined with a direct message"):
        ContextAssembler(lambda body, data: body).assemble(AgentInvocation(
            "work", message="hello", profile=declared,
            startupSource=source(template, purpose="startup"),
        ))
    with pytest.raises(ValueError, match="Startup data is unused"):
        ContextAssembler().assemble(AgentInvocation(
            "work", message="hello", profile=declared, startupData={"x": 1},
        ))
    with pytest.raises(ValueError, match="message, startup source, or context plan"):
        ContextAssembler().assemble(AgentInvocation("work", profile=declared))


def test_explicit_plan_is_adopted_without_a_profile(tmp_path):
    plan = readyPlan()
    assert ContextAssembler().assemble(AgentInvocation("work", contextPlan=plan)) is plan
    assert ContextAssembler().assemble(
        AgentInvocation("work", message="go", contextPlan=plan)
    ) is plan

    with pytest.raises(ValueError, match="does not match"):
        ContextAssembler().assemble(
            AgentInvocation("work", message="different", contextPlan=plan)
        )
    with pytest.raises(ValueError, match="cannot be combined with startupSource"):
        ContextAssembler(lambda body, data: body).assemble(AgentInvocation(
            "work", contextPlan=plan,
            startupSource=source(tmp_path / "template.md", purpose="startup"),
        ))
    with pytest.raises(ValueError, match="does not use startupData"):
        ContextAssembler().assemble(AgentInvocation(
            "work", contextPlan=plan, startupData={"x": 1},
        ))


def test_profile_assembly_wins_and_the_candidate_plan_is_compared_in_full(tmp_path):
    declared = profile(tmp_path)
    candidate = readyPlan()
    with pytest.raises(ValueError, match="does not match the profile assembly"):
        ContextAssembler().assemble(AgentInvocation(
            "work", contextPlan=candidate, profile=declared,
        ))

    plan = ContextAssembler().assemble(
        AgentInvocation("work", message="go", profile=declared)
    )
    matched = ContextAssembler().assemble(AgentInvocation(
        "work", message="go", contextPlan=plan, profile=declared,
    ))
    assert matched == plan
    assert [block.content for block in matched.alwaysOnContext.blocks] == ["system", "tools"]

    replacement = profile(tmp_path / "other")
    with pytest.raises(ValueError, match="profiles differ"):
        ContextAssembler().assemble(
            AgentInvocation("work", message="go", profile=declared), replacement,
        )


def test_optional_missing_stable_source_is_recorded_without_failing(tmp_path):
    declared = profile(tmp_path)
    missing = tmp_path / "missing.md"
    declared = ContextProfile(
        declared.role,
        declared.systemPromptReference,
        (),
        (*declared.alwaysOnSources, source(missing, purpose="background", required=False)),
    )
    plan = ContextAssembler().assemble(
        AgentInvocation("work", message="hello", profile=declared)
    )

    assert plan.assemblyStatus == "ready"
    assert plan.manifest.unresolvedReferences == (str(missing),)
    assert any(
        state["source"] == str(missing) and state["state"] == "unresolved"
        for state in plan.manifest.sourceStates
    )
    assert any(
        decision["source"] == str(missing) and decision["decision"] == "skip"
        for decision in plan.manifest.loadDecisions
    )


def test_explicit_plan_allows_only_a_recorded_optional_skip():
    valid = readyPlan(manifest=ContextManifest(
        ({"source": "missing", "state": "unresolved", "required": "false"},),
        ({"source": "missing", "decision": "skip", "reason": "not found"},),
        ("missing",),
    ))
    assert ContextAssembler().assemble(AgentInvocation("work", contextPlan=valid)) is valid

    with pytest.raises(ValueError, match="optional skip"):
        ContextAssembler().assemble(AgentInvocation(
            "work", contextPlan=readyPlan(manifest=ContextManifest((), (), ("required",))),
        ))

    incomplete = readyPlan(manifest=ContextManifest(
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


def test_required_system_and_auxiliary_sources_reject_empty_text(tmp_path):
    system = text(tmp_path / "system.md", "")
    tools = text(tmp_path / "tools.md", "tools")
    emptySystem = ContextProfile(
        "role",
        source(system, purpose="system"),
        (),
        (source(tools, purpose="auxiliary"),),
    )
    with pytest.raises(ValueError, match="Required context source is empty"):
        ContextAssembler().assemble(
            AgentInvocation("work", message="hello", profile=emptySystem)
        )

    system = text(tmp_path / "system-ok.md", "system")
    emptyTools = text(tmp_path / "tools-empty.md", "   \n")
    emptyAuxiliary = ContextProfile(
        "role",
        source(system, purpose="system"),
        (),
        (source(emptyTools, purpose="auxiliary"),),
    )
    with pytest.raises(ValueError, match="Required context source is empty"):
        ContextAssembler().assemble(
            AgentInvocation("work", message="hello", profile=emptyAuxiliary)
        )


def test_reference_only_background_block_is_not_required_to_have_text(tmp_path):
    declared = profile(tmp_path)
    background = text(tmp_path / "background.md", "")
    declared = ContextProfile(
        declared.role,
        declared.systemPromptReference,
        (),
        (*declared.alwaysOnSources, source(background, "reference", purpose="background")),
    )
    plan = ContextAssembler().assemble(
        AgentInvocation("work", message="hello", profile=declared)
    )
    referenceBlock = next(
        block for block in plan.alwaysOnContext.blocks
        if block.sourceReference == str(background)
    )
    assert referenceBlock.content == "" and referenceBlock.loadedRange == "none"
