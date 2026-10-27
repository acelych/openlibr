"""One graph owns its lists and adjacency map, sharing node references."""

from .builder import ExperienceBuilder, GraphExperienceBuilder
from .experience import Experience, JsonObject
from .tag import Tag, TagAssociation


class KnowledgeGraph:
    """Owns three containers; their elements are references to shared nodes.

    No experience-to-tag map or separate graph for derived experiences is added.
    Mutation and registration operations remain explicit unimplemented contracts.
    """

    _tags: list[Tag]
    _experiences: list[Experience]
    _tagToExperiences: dict[Tag, list[Experience]]

    def __init__(self) -> None:
        self._tags: list[Tag] = []
        self._experiences: list[Experience] = []
        self._tagToExperiences: dict[Tag, list[Experience]] = {}

    def getAllTags(self) -> list[Tag]:
        return list(self._tags)

    def findExperiences(self, tag: Tag) -> list[Experience]:
        """Return shared experience references, never a writable adjacency list."""
        if tag not in self._tags:
            raise KeyError(f"Unknown tag: {tag.name}")
        return list(self._tagToExperiences.get(tag, []))

    def updateExperience(self, expId: str, patch: JsonObject) -> None:
        raise NotImplementedError

    def updateTagAssociations(
        self,
        expId: str,
        detach: list[Tag],
        connect: list[TagAssociation],
        revise: list[TagAssociation],
    ) -> list[Tag]:
        """Validate first; update both sides and return directly involved old tags."""
        raise NotImplementedError

    def createExperienceBuilder(self) -> ExperienceBuilder:
        return GraphExperienceBuilder(self)
