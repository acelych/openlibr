"""Library enumeration, graph initialization and coordinated JSONL saving."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..core.derived import DerivedExperience
from ..core.factual import FactualExperience
from ..core.graph import KnowledgeGraph
from ..core.experience import JsonObject
from .derived import decodeDerived, encodeDerived
from .factual import decodeFactual, encodeFactual


class KnowledgeLibrary:
    """Holds one graph backed by exactly ``fact.jsonl`` and ``deriv.jsonl``."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.factFile = self.root / "fact.jsonl"
        self.derivFile = self.root / "deriv.jsonl"
        self.graph = KnowledgeGraph()
        self.reload()

    @classmethod
    def load(cls, source) -> "KnowledgeLibrary":
        if hasattr(source, "getPath"):
            path = source.getPath("library")
            if path is None:
                raise ValueError("paths.library must be configured")
            return cls(path)
        return cls(source)

    def reload(self) -> None:
        graph = KnowledgeGraph()
        seen: set[str] = set()
        for record in self._read(self.factFile):
            self._addFactual(graph, record, seen)
        for record in self._read(self.derivFile):
            self._addDerived(graph, record, seen)
        self.graph = graph

    def save(self) -> None:
        facts, derived = [], []
        for experience in self.graph.getExperiences():
            if isinstance(experience, FactualExperience):
                facts.append(encodeFactual(experience))
            elif isinstance(experience, DerivedExperience):
                derived.append(encodeDerived(experience))
            else:  # pragma: no cover - graph only holds the two subclasses
                raise TypeError(f"Unknown experience type: {type(experience).__name__}")
        self.root.mkdir(parents=True, exist_ok=True)
        self._write(self.factFile, facts)
        self._write(self.derivFile, derived)

    @staticmethod
    def _read(path: Path) -> list[tuple[str, object]]:
        if not path.exists():
            return []
        records = []
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line, parse_constant=_invalid)
            except ValueError as error:
                raise ValueError(f"Invalid JSON in {path}:{number}: {error}") from error
            if not isinstance(value, dict) or len(value) != 1:
                raise ValueError(f"Each {path.name} line must contain exactly one record")
            records.append(next(iter(value.items())))
        return records

    @staticmethod
    def _addFactual(graph: KnowledgeGraph, record, seen: set[str]) -> None:
        id, body = record
        if not isinstance(id, str) or not id:
            raise ValueError("Factual record ids must be nonempty strings")
        if id in seen:
            raise ValueError(f"Duplicate experience id: {id}")
        experience = decodeFactual(id, body)
        graph.registerExperience(experience)
        seen.add(id)

    @staticmethod
    def _addDerived(graph: KnowledgeGraph, record, seen: set[str]) -> None:
        id, body = record
        if not isinstance(id, str) or not id:
            raise ValueError("Derived record ids must be nonempty strings")
        if id in seen:
            raise ValueError(f"Duplicate experience id: {id}")
        experience = decodeDerived(id, body)
        graph.registerExperience(experience)
        seen.add(id)

    @staticmethod
    def _write(path: Path, records: list[dict[str, JsonObject]]) -> None:
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                for record in records:
                    stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False))
                    stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _invalid(value: str):
    raise ValueError(f"Non-JSON numeric constant: {value}")
