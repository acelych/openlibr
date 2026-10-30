"""Compose prompt sources for one already-authorized workflow action.

The workflow controller is the only authority for legal activity/action pairs
and derived visibility. This package maps actions and data to resource files
under ``openlibr/prompts/`` and renders them; it never imports the controller,
reads knowledge, or decides whether a stage is permitted. All English prompt
bodies live in those resource files, not in this module.
"""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
from pathlib import Path
import re


SYSTEM_REFERENCE = "prompts/system.md"

_SOURCE_ROOT = Path(__file__).resolve().parent

_METHOD_BY_ACTION = {
    "prepare_input": "ingest.md",
    "tag_fact": "tag.md",
    "judge_current": "question.md",
    "reorganize_tags": "reorganize.md",
    "edit_derived": "maintain_derived.md",
    "tag_derived": "retag.md",
    "tag_facts": "retag.md",
    "edit_description": "maintain_factual.md",
    "compose_answer": "retrieve.md",
}

_ALWAYS_ON_SOURCES = ("auxiliary/tools.md",)

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")


class PromptError(RuntimeError):
    """A required prompt source or a prompt argument is invalid."""


def _revision(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _readSource(relative: str) -> str:
    path = _SOURCE_ROOT / relative
    if path.is_symlink() or not path.is_file():
        raise PromptError(f"Required prompt source is unavailable: {relative}")
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise PromptError(f"Required prompt source is unavailable: {relative}") from error
    if not content.strip():
        raise PromptError(f"Required prompt source is empty: {relative}")
    return content


def _source(relative: str) -> tuple[str, str, str]:
    content = _readSource(relative)
    return f"prompts/{relative}", _revision(content), content


def sourcePath(reference: str) -> str:
    """Map a prompt source reference to its real filesystem path."""
    if not isinstance(reference, str) or not reference:
        raise PromptError("Prompt source reference must be nonempty text")
    prefix = "prompts/"
    relative = reference[len(prefix):] if reference.startswith(prefix) else reference
    return str(_SOURCE_ROOT / relative)


def _methodFile(action: str) -> str:
    if not isinstance(action, str):
        raise PromptError("Action must be text")
    filename = _METHOD_BY_ACTION.get(action)
    if filename is None:
        raise PromptError(f"No method source is mapped for action: {action}")
    return filename


def _requireBoolean(derivedVisible: bool) -> None:
    if type(derivedVisible) is not bool:
        raise PromptError("Derived visibility must be an explicit boolean")


def _readAccess(derivedVisible: bool) -> str:
    return "allowed" if derivedVisible else "denied"


def renderStartup(template: str, data: Mapping[str, object]) -> str:
    """Render one prompt template from structured data.

    This is a plain placeholder substitution entry. Values are inserted
    verbatim and never re-rendered, so caller material keeps its own language
    and any braces it contains.
    """
    if not isinstance(template, str) or not template.strip():
        raise PromptError("Prompt template is empty")
    if not isinstance(data, Mapping):
        raise PromptError("Prompt template data must be a mapping")

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in data or data[key] is None:
            raise PromptError(f"Prompt template value is missing: {key}")
        value = data[key]
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    return _PLACEHOLDER.sub(replace, template)


def systemSource() -> tuple[str, str, str]:
    """Return ``(sourceReference, sha256Revision, content)`` for the system text."""
    return _source("system.md")


def stageMethod(action: str, derivedVisible: bool) -> tuple[str, str, str]:
    """Return the single method source for an already-authorized action."""
    filename = _methodFile(action)
    _requireBoolean(derivedVisible)
    return _source(f"methods/{filename}")


def stageBoundary(
    activity: str, action: str, derivedVisible: bool, *, finishOnly: bool = False,
) -> tuple[str, str, str]:
    """Render the current action's permission boundary from its resource file."""
    _methodFile(action)
    _requireBoolean(derivedVisible)
    relative = "boundaries/finish.md" if finishOnly else f"boundaries/{action}.md"
    template = _readSource(relative)
    content = renderStartup(template, {
        "activity": activity,
        "action": action,
        "readAccess": _readAccess(derivedVisible),
    })
    return f"prompts/{relative}", _revision(content), content


def taskGuidance(activity: str, action: str, derivedVisible: bool) -> str:
    """Compose the complete frozen task instruction from prompt resources."""
    _methodFile(action)
    _requireBoolean(derivedVisible)
    taskReference, taskRevision, task = _source(f"tasks/{action}.md")
    methodReference, methodRevision, method = stageMethod(action, derivedVisible)
    boundaryReference, boundaryRevision, boundary = stageBoundary(
        activity, action, derivedVisible,
    )
    template = _readSource("task-instruction.md")
    return renderStartup(template, {
        "taskReference": taskReference,
        "taskRevision": taskRevision,
        "task": task.strip(),
        "methodReference": methodReference,
        "methodRevision": methodRevision,
        "method": method.strip(),
        "boundaryReference": boundaryReference,
        "boundaryRevision": boundaryRevision,
        "boundary": boundary.strip(),
    })


taskInstruction = taskGuidance


def alwaysOnSources() -> tuple[tuple[str, str, str], ...]:
    """Return stable system-adjacent auxiliary sources for AlwaysOnContext."""
    return tuple(_source(relative) for relative in _ALWAYS_ON_SOURCES)


def startupSource(*, finishOnly: bool = False) -> tuple[str, str, str]:
    """Return the startup or finish template as a source triple."""
    return _source("finish.md" if finishOnly else "startup.md")


def referenceLocation(sourceReference: str, loadedRange: str = "none") -> str:
    """Render the location notice for a reference-only context source."""
    if not isinstance(sourceReference, str) or not sourceReference:
        raise PromptError("Reference source must be nonempty text")
    if not isinstance(loadedRange, str) or not loadedRange:
        raise PromptError("Reference range must be nonempty text")
    return renderStartup(
        _readSource("auxiliary/reference-location.md"),
        {"sourceReference": sourceReference, "loadedRange": loadedRange},
    ).strip()


def _materialSections(data: Mapping[str, object]) -> str:
    parts: list[str] = []
    if data.get("text"):
        parts.append(renderStartup(
            _readSource("auxiliary/material-text.md"), {"value": data["text"]},
        ).strip())
    if data.get("question"):
        parts.append(renderStartup(
            _readSource("auxiliary/material-question.md"), {"value": data["question"]},
        ).strip())
    mergeIds = data.get("mergeIds")
    if mergeIds:
        parts.append(renderStartup(
            _readSource("auxiliary/material-merge.md"),
            {"value": ", ".join(str(value) for value in mergeIds)},
        ).strip())
    if data.get("materialsFile"):
        parts.append(renderStartup(
            _readSource("auxiliary/material-file.md"),
            {"path": data["materialsFile"]},
        ).strip())
    if data.get("workDirectory"):
        parts.append(renderStartup(
            _readSource("auxiliary/material-work.md"),
            {"path": data["workDirectory"]},
        ).strip())
    directories = data.get("materialDirectories") or ()
    if directories:
        entryTemplate = _readSource("auxiliary/material-entry.md")
        moreTemplate = _readSource("auxiliary/material-more.md")
        unreadable = _readSource("auxiliary/material-unreadable.md").strip()
        directoryTemplate = _readSource("auxiliary/material-directories.md")
        for directory in directories:
            entries: list[str] = []
            if directory.get("unreadable"):
                entries.append(unreadable)
            else:
                for entry in directory.get("entries") or ():
                    entries.append(renderStartup(entryTemplate, {
                        "name": entry["name"],
                        "suffix": entry.get("suffix", ""),
                    }))
                if directory.get("more"):
                    entries.append(renderStartup(
                        moreTemplate, {"count": directory["more"]},
                    ))
            parts.append(renderStartup(directoryTemplate, {
                "path": directory["path"],
                "entries": "\n".join(entries),
            }).strip())
    template = _readSource("auxiliary/materials.md")
    return renderStartup(template, {"sections": "\n\n".join(parts)}).strip()


def composeStartup(
    data: Mapping[str, object], *, finishOnly: bool = False,
    template: str | None = None,
) -> str:
    """Render the startup or finish message from structured invocation data."""
    if template is None:
        template = _readSource("finish.md" if finishOnly else "startup.md")
    if finishOnly:
        return renderStartup(template, data).strip()
    values = dict(data)
    values["materials"] = _materialSections(data)
    return renderStartup(template, values).strip()


def chatSubmission(command: str) -> str:
    """Render the generic chat submission guidance for one command string."""
    return renderStartup(
        _readSource("auxiliary/chat-submission.md"), {"command": command},
    ).strip()
