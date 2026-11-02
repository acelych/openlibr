"""The native harness's explicit first-version system tool set.

Only names already bound by the caller are exposed to the model. Validation is
separate from execution: an unknown, unauthorized or malformed request becomes
a tool result and never starts a child process.
"""

import json
from copy import deepcopy
from importlib.resources import files

from .model import parseToolArguments


RUN_COMMAND = "run_command"
KNOWN_TOOLS = (RUN_COMMAND,)
_DEFINITIONS = {
    RUN_COMMAND: {
        "type": "function",
        "function": {
            "name": RUN_COMMAND,
            "parameters": {
                "type": "object",
                "properties": {
                    "argv": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                    },
                    "input": {"type": "string"},
                },
                "required": ["argv"],
                "additionalProperties": False,
            },
        },
    },
}


def toolDefinitions(allowedTools: tuple[str, ...]) -> list[dict]:
    if RUN_COMMAND not in allowedTools:
        return []
    description = files("openlibr.agent").joinpath(
        "prompts", "native-run-command.md",
    ).read_text(encoding="utf-8").strip()
    definition = deepcopy(_DEFINITIONS[RUN_COMMAND])
    definition["function"]["description"] = description
    return [definition]


def validateRunCommand(arguments: str) -> dict:
    values = parseToolArguments(arguments)
    unknown = set(values) - {"argv", "input"}
    if unknown:
        raise ValueError(f"unknown run_command parameters: {sorted(unknown)}")
    argv = values.get("argv")
    if not isinstance(argv, list) or not argv:
        raise ValueError("run_command argv must be a nonempty array of strings")
    if any(not isinstance(item, str) for item in argv):
        raise ValueError("run_command argv must contain only strings")
    if not argv[0]:
        raise ValueError("run_command argv must start with a nonempty string")
    if any("\x00" in item for item in argv):
        raise ValueError("run_command argv must not contain NUL")
    input = values.get("input", "")
    if not isinstance(input, str):
        raise ValueError("run_command input must be a string")
    try:
        for item in argv:
            item.encode("utf-8")
        input.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("run_command argv and input must be UTF-8 encodable") from error
    return {"argv": list(argv), "input": input}


def failureContent(status: str, message: str) -> str:
    return json.dumps({"status": status, "error": message}, ensure_ascii=False)


def executionContent(returncode: int | None, stdout: str, stderr: str) -> str:
    return json.dumps(
        {"returncode": returncode, "stdout": stdout, "stderr": stderr},
        ensure_ascii=False,
    )
