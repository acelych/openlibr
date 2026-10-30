"""One graph owns its lists and adjacency map, sharing node references."""

from .builder import ExperienceBuilder, GraphExperienceBuilder
from .experience import Experience, JsonObject
from .tag import RelationType, Tag, TagAssociation


class KnowledgeGraph:
    """Owns three containers; their elements are references to shared nodes.

    No experience-to-tag map or separate graph for derived experiences is added.
    Tag names are unique; a Tag object in the adjacency map is the same object
    referenced by association records.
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

    def getExperiences(self) -> list[Experience]:
        """Return a shallow copy; the experience objects themselves are shared."""
        return list(self._experiences)

    def registerExperience(
        self,
        experience: Experience,
        associations: list[TagAssociation] | None = None,
    ) -> Experience:
        """Register an already built experience with initial associations.

        Validation and local canonicalization complete before any container is
        changed, so a rejected registration leaves the graph untouched.
        """
        if not isinstance(experience, Experience):
            raise TypeError("registerExperience requires an Experience")
        expId = experience.id
        if not isinstance(expId, str) or not expId:
            raise ValueError("A nonempty experience id is required")
        if any(existing.id == expId for existing in self._experiences):
            raise ValueError(f"Experience id already exists: {expId}")
        initial = experience.tagAssociations if associations is None else associations
        if not isinstance(initial, list):
            raise TypeError("associations must be a list")
        names: set[str] = set()
        canonical: list[TagAssociation] = []
        created: list[Tag] = []
        for association in initial:
            if not isinstance(association, TagAssociation) or not isinstance(association.tag, Tag):
                raise TypeError("associations require TagAssociation values")
            name = association.tag.name
            if not isinstance(name, str) or not name:
                raise ValueError("Tag names must be nonempty strings")
            if name in names:
                raise ValueError(f"Duplicate tag association: {name}")
            if not isinstance(association.relation, RelationType):
                raise TypeError("Tag association relation must be a RelationType")
            if not isinstance(association.reason, str):
                raise TypeError("Tag association reason must be a string")
            names.add(name)
            tag = next((item for item in self._tags if item.name == name), None)
            if tag is None:
                tag = next((item for item in created if item.name == name), None)
            if tag is None:
                tag = Tag(name)
                created.append(tag)
            canonical.append(TagAssociation(tag, association.relation, association.reason))

        self._experiences.append(experience)
        for tag in created:
            self._tags.append(tag)
            self._tagToExperiences[tag] = []
        if canonical or associations is not None:
            experience._replaceTagAssociations(canonical)
        for association in canonical:
            values = self._tagToExperiences.setdefault(association.tag, [])
            if experience not in values:
                values.append(experience)
        return experience

    def findExperiences(self, tag: Tag) -> list[Experience]:
        """Return shared experience references, never a writable adjacency list."""
        if tag not in self._tags:
            raise KeyError(f"Unknown tag: {tag.name}")
        return list(self._tagToExperiences.get(tag, []))

    def getExperience(self, expId: str) -> Experience:
        return self._requireExperience(expId)

    def updateExperience(self, expId: str, patch: JsonObject) -> None:
        experience = self._requireExperience(expId)
        if not isinstance(patch, dict):
            raise ValueError("Experience patch must be a JSON object")
        if "tagAsso" in patch:
            raise ValueError("tagAsso must be changed through updateTagAssociations")
        if "id" in patch:
            raise ValueError("Experience id cannot be changed by a content patch")
        experience.updateEditable(patch)

    def updateTagAssociations(
        self,
        expId: str,
        detach: list[Tag] | list[str],
        connect: list[TagAssociation],
        revise: list[TagAssociation],
    ) -> list[Tag]:
        """Validate first; update both sides and return directly involved old tags."""
        experience = self._requireExperience(expId)
        detachNames = [self._tagName(value) for value in detach]
        for association in [*connect, *revise]:
            if not isinstance(association, TagAssociation):
                raise TypeError("connect and revise require TagAssociation values")
        names = detachNames + [value.tag.name for value in connect] + [
            value.tag.name for value in revise
        ]
        if len(names) != len(set(names)):
            raise ValueError("A tag cannot appear in more than one association group")
        if any(not name for name in names):
            raise ValueError("Tag names must be nonempty strings")
        current = {association.tag.name: association for association in experience.tagAssociations}
        for name in detachNames:
            if name not in current:
                raise ValueError(f"Tag is not connected to {expId}: {name}")
        for association in connect:
            if association.tag.name in current:
                raise ValueError(f"Tag is already connected to {expId}: {association.tag.name}")
        for association in revise:
            if association.tag.name not in current:
                raise ValueError(f"Tag is not connected to {expId}: {association.tag.name}")
        oldTags = {
            tag.name: tag
            for tag in self._tags
        }
        involved = [
            oldTags[name] for name in names if name in oldTags
        ]
        # Preserve first-seen order while returning unique old tags.
        involved = list(dict.fromkeys(involved))

        revised = {
            association.tag.name: TagAssociation(
                oldTags[association.tag.name], association.relation, association.reason
            )
            for association in revise
        }
        detached = set(detachNames)
        associations: list[TagAssociation] = []
        for name, association in current.items():
            if name in detached:
                continue
            associations.append(revised.get(name, association))
        for association in connect:
            tag = oldTags.get(association.tag.name)
            if tag is None:
                tag = Tag(association.tag.name)
                self._tags.append(tag)
                oldTags[tag.name] = tag
                self._tagToExperiences[tag] = []
            associations.append(TagAssociation(tag, association.relation, association.reason))

        experience._replaceTagAssociations(associations)

        # Synchronize adjacency from the final association set in one pass.
        for tag in list(self._tagToExperiences):
            values = self._tagToExperiences[tag]
            if experience in values and all(
                association.tag.name != tag.name for association in associations
            ):
                values.remove(experience)
        for association in associations:
            values = self._tagToExperiences.setdefault(association.tag, [])
            if experience not in values:
                values.append(experience)
        return involved

    def removeExperience(self, expId: str) -> Experience:
        """Remove a derived experience and all adjacencies; facts are fixed."""
        from .factual import FactualExperience

        experience = self._requireExperience(expId)
        if isinstance(experience, FactualExperience):
            raise ValueError("Factual experiences cannot be deleted")
        self._experiences.remove(experience)
        for values in self._tagToExperiences.values():
            if experience in values:
                values.remove(experience)
        return experience

    def createExperienceBuilder(self) -> ExperienceBuilder:
        return GraphExperienceBuilder(self)

    def _requireExperience(self, expId: str) -> Experience:
        if not isinstance(expId, str) or not expId:
            raise ValueError("A nonempty experience id is required")
        for experience in self._experiences:
            if experience.id == expId:
                return experience
        raise KeyError(f"Unknown experience: {expId}")

    @staticmethod
    def _tagName(value: Tag | str) -> str:
        if isinstance(value, Tag):
            return value.name
        if isinstance(value, str):
            return value
        raise TypeError("Tags are identified by Tag or name string")
