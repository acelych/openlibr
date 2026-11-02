"""Process-local native sessions owned by one descriptor registration.

This is deliberately not a cross-harness history format and it never writes a
host file. A restart therefore cannot recover these sessions; a missing id is
an explicit error rather than a new conversation.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from threading import Lock
from uuid import uuid4


@dataclass
class _Session:
    fingerprint: tuple
    messages: list[dict] = field(default_factory=list)


class SessionStore:
    def __init__(self) -> None:
        self._lock = Lock()
        self._sessions: dict[str, _Session] = {}
        self._active: set[str] = set()

    def acquire(self, sessionID: str | None, fingerprint: tuple) -> tuple[str, list[dict]]:
        with self._lock:
            if sessionID is None:
                identifier = uuid4().hex
                while identifier in self._sessions:
                    identifier = uuid4().hex
                self._sessions[identifier] = _Session(fingerprint)
                self._active.add(identifier)
                return identifier, []
            session = self._sessions.get(sessionID)
            if session is None:
                raise ValueError(f"Unknown native session: {sessionID}")
            if session.fingerprint != fingerprint:
                raise ValueError(
                    f"Native session {sessionID} was created with incompatible settings"
                )
            if sessionID in self._active:
                raise RuntimeError(f"Native session {sessionID} is already running")
            history = deepcopy(session.messages)
            self._active.add(sessionID)
            return sessionID, history

    def commit(self, sessionID: str, messages: list[dict]) -> None:
        """Publish history without releasing the acquiring runtime's ownership."""
        snapshot = deepcopy(list(messages))
        with self._lock:
            session = self._sessions.get(sessionID)
            if session is None:
                raise ValueError(f"Unknown native session: {sessionID}")
            if sessionID not in self._active:
                raise RuntimeError(f"Native session {sessionID} has not been acquired")
            session.messages = snapshot

    def release(self, sessionID: str) -> None:
        with self._lock:
            self._active.discard(sessionID)

    def messages(self, sessionID: str) -> list[dict]:
        with self._lock:
            session = self._sessions.get(sessionID)
            if session is None:
                raise ValueError(f"Unknown native session: {sessionID}")
            return deepcopy(session.messages)

    def isActive(self, sessionID: str) -> bool:
        with self._lock:
            return sessionID in self._active
