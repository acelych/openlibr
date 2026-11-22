"""Projection of exception text into bounded, value-free API messages."""

from __future__ import annotations

class MessageSanitizer:
    """Project known validation failures to fixed, value-free messages."""

    _KNOWN = frozenset({
        "Provider gateway must be a nonempty HTTP or HTTPS URL",
        "Provider gateway must be an absolute HTTP or HTTPS URL",
        "Provider gateway must not contain user information",
        "Provider gateway must not contain a query or fragment",
        "Provider gateway has an invalid port",
        "Provider api_key must be a nonempty string",
        "Provider name is required and must be a nonempty string",
        "Model name must be a nonempty string",
        "Model reasoning must be a nonempty string or None",
        "Configuration provider_config must be a mapping",
        "The selected model provider is not configured",
    })

    @classmethod
    def sanitize(cls, error: object, limit: int = 200) -> str:
        text = str(error)
        if text in cls._KNOWN:
            return text
        if text.startswith("Duplicate model name: "):
            return "Provider models contain duplicate model names"
        if text.startswith("Provider ") and " missing required fields: " in text:
            return "Provider gateway and api_key are required"
        return "Configuration or operation is invalid"
