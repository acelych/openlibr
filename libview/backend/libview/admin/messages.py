"""Projection of exception text into bounded, value-free API messages."""

from __future__ import annotations

import re


class MessageSanitizer:
    """Replace quoted user values and collapse whitespace in error details."""

    _QUOTED_TEXT = re.compile(r"'[^']*'|\"[^\"]*\"")

    @classmethod
    def sanitize(cls, error: object, limit: int = 200) -> str:
        text = " ".join(str(error).split())
        text = cls._QUOTED_TEXT.sub("'?'", text)
        return text[:limit]
