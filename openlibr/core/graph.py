"""One graph owns its resources, adjacency maps and identity index."""

from collections.abc import Iterable
import hashlib
import time

from .builder import ExperienceBuilder, GraphExperienceBuilder
from .experience import Experience, JsonObject
from .tag import RelationType, Tag, TagAssociation


_MAX_TAG_NAME_LENGTH = 32


class KnowledgeGraph:
    """Owns tags, experiences and the tag-to-experience adjacency.

    Tags and experiences are resources with globally unique, stable ids. Tag
    names are a separate unique lookup key; an association references the Tag
    resource, so renaming a tag preserves its id and all existing associations.
    Resource ids removed during this graph's lifetime remain reserved so they
    are never allocated again.
    """

    _tags: list[Tag]
    _experiences: list[Experience]
    _tag_to_experiences: dict[str, list[Experience]]
    _resources: dict[str, Tag | Experience]
    _reserved_ids: set[str]
    _tags_by_name: dict[str, Tag]

    def __init__(self) -> None:
        self._tags: list[Tag] = []
        self._experiences: list[Experience] = []
        self._tag_to_experiences: dict[str, list[Experience]] = {}
        self._resources: dict[str, Tag | Experience] = {}
        self._reserved_ids: set[str] = set()
        self._tags_by_name: dict[str, Tag] = {}

    # -------------------------------------------------------------- resources
    def getTag(self, tagId: str) -> Tag:
        """Resource lookup: return the canonical tag with this stable id."""
        if not isinstance(tagId, str) or not tagId:
            raise ValueError("A nonempty tag id is required")
        resource = self._resources.get(tagId)
        if isinstance(resource, Tag):
            return resource
        raise KeyError(f"Unknown tag id: {tagId}")

    def getResource(self, resourceId: str) -> Tag | Experience:
        """Look up either resource kind by its globally unique id."""
        if not isinstance(resourceId, str) or not resourceId:
            raise ValueError("A nonempty resource id is required")
        try:
            return self._resources[resourceId]
        except KeyError:
            raise KeyError(f"Unknown resource: {resourceId}") from None

    def isResourceIdTaken(self, resourceId: str) -> bool:
        """True when an id is live or historically reserved."""
        if not isinstance(resourceId, str) or not resourceId:
            raise ValueError("A nonempty resource id is required")
        return resourceId in self._resources or resourceId in self._reserved_ids

    def reserveResourceId(self, resourceId: str) -> None:
        """Keep a removed/historical id unavailable for later allocation."""
        if not isinstance(resourceId, str) or not resourceId:
            raise ValueError("A nonempty resource id is required")
        if resourceId not in self._resources:
            self._reserved_ids.add(resourceId)

    def reserveResourceIds(self, resourceIds: Iterable[str]) -> None:
        for resourceId in resourceIds:
            self.reserveResourceId(resourceId)

    def reservedResourceIds(self) -> set[str]:
        return set(self._reserved_ids)

    # ------------------------------------------------------------------ tags
    def getAllTags(self) -> list[Tag]:
        return list(self._tags)

    def findTag(self, name: str) -> Tag | None:
        """Name lookup; distinct from resource identity."""
        self._validateTagName(name)
        return self._tags_by_name.get(name)

    def registerTag(self, tag: Tag) -> Tag:
        """Explicitly register a fully identified Tag resource."""
        if not isinstance(tag, Tag):
            raise TypeError("registerTag requires a Tag")
        self._validateTagFields(tag)
        if self.isResourceIdTaken(tag.id):
            raise ValueError(f"Resource id already exists or is reserved: {tag.id}")
        if tag.name in self._tags_by_name:
            raise ValueError(f"Tag name already exists: {tag.name}")
        self._validateLabel(tag.name, pendingIds={tag.id})
        self._validateNewId(tag.id, labels=self._currentLabels())
        self._addTag(tag)
        return tag

    def createTag(self, name: str, id: str | None = None) -> Tag:
        """Create a tag, allocating a hash id unless an id is explicitly given."""
        self._validateTagName(name)
        if name in self._tags_by_name:
            raise ValueError(f"Tag name already exists: {name}")
        tagId = self.nextResourceId("tag", name) if id is None else id
        return self.registerTag(Tag(tagId, name))

    def renameTag(self, tagId: str, name: str) -> Tag:
        """Rename a tag while preserving its id and every association."""
        tag = self.getTag(tagId)
        self._validateTagName(name)
        if name == tag.name:
            return tag
        existing = self._tags_by_name.get(name)
        if existing is not None and existing.id != tagId:
            raise ValueError(f"Tag name already exists: {name}")
        self._validateLabel(name, pendingIds={tagId})
        replacement = tag.renamed(name)
        index = self._tags.index(tag)
        self._tags[index] = replacement
        self._resources[tagId] = replacement
        del self._tags_by_name[tag.name]
        self._tags_by_name[name] = replacement
        for experience in self._experiences:
            associations = experience.tagAssociations
            if any(association.tag.id == tagId for association in associations):
                experience._replaceTagAssociations([
                    TagAssociation(
                        replacement, association.relation, association.reason
                    ) if association.tag.id == tagId else association
                    for association in associations
                ])
        return replacement

    def resolveTagName(
        self, name: str, pending: dict[str, Tag], reserved: Iterable[str] = (),
    ) -> Tag:
        """Resolve a CLI name to a canonical tag or an unregistered candidate.

        The returned candidate is only registered when the containing
        operation succeeds; loading stored data must use ids and ``getTag``
        instead of inventing an id from a name. Caller reservations keep a new
        candidate from taking an id already claimed by the surrounding
        experience.
        """
        self._validateTagName(name)
        existing = self._tags_by_name.get(name)
        if existing is not None:
            return existing
        candidate = pending.get(name)
        if candidate is not None:
            return candidate
        reservedIds = {tag.id for tag in pending.values()}
        reservedIds.update(reserved)
        candidate = Tag(
            self.nextResourceId("tag", name, reserved=reservedIds), name,
        )
        pending[name] = candidate
        return candidate

    def nextResourceId(
        self, prefix: str, source: str, reserved: Iterable[str] = (),
    ) -> str:
        """Allocate a stable hash id from a tag name or experience title.

        The first eight UTF-8 SHA-256 hex characters form ``prefix-XXXXXXXX``.
        A collision with a live/reserved/caller-pending id or a current label
        rehashes the original source with a fresh nanosecond timestamp until the
        id is available. Prefixes are limited to the two resource families.
        """
        if prefix not in {"tag", "exp"}:
            raise ValueError("A resource id prefix must be tag or exp")
        if not isinstance(source, str):
            raise ValueError("A resource id source must be text")
        if not isinstance(reserved, Iterable) or isinstance(reserved, (str, bytes)):
            raise ValueError("Reserved resource ids must be an iterable of strings")
        used = set(self._resources)
        used.update(self._reserved_ids)
        used.update(reserved)
        labels = self._currentLabels()
        original = source
        while True:
            digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:8]
            candidate = f"{prefix}-{digest}"
            if candidate not in used and candidate not in labels:
                return candidate
            source = original + str(time.time_ns())

    # ------------------------------------------------------------ experiences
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
        changed, so a rejected registration leaves the graph untouched. A Tag
        resource explicitly carried by an association may be registered in the
        same atomic step; persisted loading instead resolves ids first.
        """
        if not isinstance(experience, Experience):
            raise TypeError("registerExperience requires an Experience")
        expId = experience.id
        if not isinstance(expId, str) or not expId:
            raise ValueError("A nonempty experience id is required")
        if self.isResourceIdTaken(expId):
            raise ValueError(f"Experience id already exists or is reserved: {expId}")
        initial = experience.tagAssociations if associations is None else associations
        if not isinstance(initial, list):
            raise TypeError("associations must be a list")
        canonical, created = self._canonicalizeAssociations(initial)
        self._validateRegistrationIdentity(experience, created)

        self._experiences.append(experience)
        self._resources[expId] = experience
        for tag in created:
            self._addTag(tag)
        if canonical or associations is not None:
            experience._replaceTagAssociations(canonical)
        for association in canonical:
            values = self._tag_to_experiences.setdefault(association.tag.id, [])
            if experience not in values:
                values.append(experience)
        return experience

    def findExperiences(self, tag: Tag) -> list[Experience]:
        """Return shared experience references, never a writable adjacency list."""
        if not isinstance(tag, Tag):
            raise TypeError("findExperiences requires a Tag")
        resource = self._resources.get(tag.id)
        if not isinstance(resource, Tag):
            raise KeyError(f"Unknown tag: {tag.name}")
        return list(self._tag_to_experiences.get(tag.id, []))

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
        title = patch.get("title")
        if isinstance(title, str):
            self._validateLabel(title, pendingIds={expId})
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
        detachNames = [self._detachName(value) for value in detach]
        for association in [*connect, *revise]:
            if not isinstance(association, TagAssociation):
                raise TypeError("connect and revise require TagAssociation values")
        connectCanonical, connectCreated = self._canonicalizeAssociations(connect)
        reviseCanonical, reviseCreated = self._canonicalizeAssociations(revise)
        groups = [
            detachNames,
            [association.tag.name for association in connectCanonical],
            [association.tag.name for association in reviseCanonical],
        ]
        allNames = [name for group in groups for name in group]
        if len(allNames) != len(set(allNames)):
            raise ValueError("A tag cannot appear in more than one association group")
        allIds = [
            association.tag.id
            for association in [*connectCanonical, *reviseCanonical]
        ]
        if len(allIds) != len(set(allIds)):
            raise ValueError("A tag cannot appear in more than one association group")
        currentByName = {
            association.tag.name: association
            for association in experience.tagAssociations
        }
        for name in detachNames:
            if name not in currentByName:
                raise ValueError(f"Tag is not connected to {expId}: {name}")
        for association in connectCanonical:
            if any(
                item.tag.id == association.tag.id for item in experience.tagAssociations
            ):
                raise ValueError(f"Tag is already connected to {expId}: {association.tag.name}")
        for association in reviseCanonical:
            if not any(
                item.tag.id == association.tag.id for item in experience.tagAssociations
            ):
                raise ValueError(f"Tag is not connected to {expId}: {association.tag.name}")
        oldTags = {
            tag.id: tag for tag in self._tags
        }
        involved: list[Tag] = []
        seenInvolved: set[str] = set()
        for name in allNames:
            tag = self._tags_by_name.get(name)
            if tag is None:
                continue
            old = oldTags.get(tag.id)
            if old is not None and old.id not in seenInvolved:
                involved.append(old)
                seenInvolved.add(old.id)

        revised = {
            association.tag.id: TagAssociation(
                association.tag, association.relation, association.reason
            )
            for association in reviseCanonical
        }
        detached = set(detachNames)
        associations: list[TagAssociation] = []
        for association in experience.tagAssociations:
            if association.tag.name in detached:
                continue
            associations.append(revised.get(association.tag.id, association))
        for association in connectCanonical:
            associations.append(association)

        for tag in [*connectCreated, *reviseCreated]:
            if tag.id not in self._resources:
                self._addTag(tag)
        experience._replaceTagAssociations(associations)

        # Synchronize adjacency from the final association set in one pass.
        finalIds = {association.tag.id for association in associations}
        for tagId, values in list(self._tag_to_experiences.items()):
            if experience in values and tagId not in finalIds:
                values.remove(experience)
        for association in associations:
            values = self._tag_to_experiences.setdefault(association.tag.id, [])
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
        del self._resources[expId]
        self._reserved_ids.add(expId)
        for values in self._tag_to_experiences.values():
            if experience in values:
                values.remove(experience)
        return experience

    def createExperienceBuilder(self) -> ExperienceBuilder:
        return GraphExperienceBuilder(self)

    def _requireExperience(self, expId: str) -> Experience:
        if not isinstance(expId, str) or not expId:
            raise ValueError("A nonempty experience id is required")
        resource = self._resources.get(expId)
        if isinstance(resource, Experience):
            return resource
        raise KeyError(f"Unknown experience: {expId}")

    # --------------------------------------------------------------- internal
    def _addTag(self, tag: Tag) -> None:
        self._tags.append(tag)
        self._resources[tag.id] = tag
        self._tags_by_name[tag.name] = tag
        self._tag_to_experiences.setdefault(tag.id, [])

    def _currentLabels(self) -> set[str]:
        labels = {tag.name for tag in self._tags}
        labels.update(experience.title for experience in self._experiences)
        return labels

    def _validateLabel(
        self, label: str, *, pendingIds: Iterable[str] = (),
    ) -> None:
        if not isinstance(label, str):
            raise ValueError("Tag names and experience titles must be text")
        ids = set(self._resources)
        ids.update(self._reserved_ids)
        ids.update(pendingIds)
        if label and label in ids:
            raise ValueError(f"A name/title must not equal a resource id: {label}")

    def _validateNewId(self, resourceId: str, *, labels: Iterable[str]) -> None:
        if not isinstance(resourceId, str) or not resourceId:
            raise ValueError("Resource ids must be nonempty strings")
        if resourceId in labels:
            raise ValueError(
                f"A resource id must not equal a current name/title: {resourceId}"
            )

    def _validateRegistrationIdentity(
        self, experience: Experience, created: list[Tag],
    ) -> None:
        expId = experience.id
        if any(tag.id == expId for tag in created):
            raise ValueError(f"Resource id already exists: {expId}")
        pendingIds = {expId} | {tag.id for tag in created}
        pendingNames = {tag.name for tag in created}
        self._validateLabel(experience.title, pendingIds=pendingIds)
        self._validateNewId(
            expId, labels=self._currentLabels() | pendingNames | {experience.title},
        )
        for tag in created:
            self._validateLabel(tag.name, pendingIds=pendingIds)
            self._validateNewId(
                tag.id,
                labels=self._currentLabels() | pendingNames | {experience.title},
            )

    def _canonicalizeAssociations(
        self, associations: list[TagAssociation],
    ) -> tuple[list[TagAssociation], list[Tag]]:
        canonical: list[TagAssociation] = []
        created: list[Tag] = []
        byId: dict[str, Tag] = {}
        byName: dict[str, Tag] = {}
        for association in associations:
            if not isinstance(association, TagAssociation) or not isinstance(
                association.tag, Tag
            ):
                raise TypeError("associations require TagAssociation values")
            tag = association.tag
            self._validateTagFields(tag)
            if not isinstance(association.relation, RelationType):
                raise TypeError("Tag association relation must be a RelationType")
            if not isinstance(association.reason, str):
                raise TypeError("Tag association reason must be a string")
            resource = self._resources.get(tag.id)
            if isinstance(resource, Tag):
                if resource.name != tag.name:
                    raise ValueError(
                        f"Tag id {tag.id} already names {resource.name!r}, not {tag.name!r}"
                    )
                resolved = resource
            elif resource is not None:
                raise ValueError(f"Resource id already exists: {tag.id}")
            else:
                sameName = self._tags_by_name.get(tag.name)
                if sameName is not None and sameName.id != tag.id:
                    raise ValueError(f"Tag name already exists: {tag.name}")
                resolved = byId.get(tag.id)
                if resolved is None:
                    resolved = byName.get(tag.name)
                if resolved is None:
                    if tag.id in self._reserved_ids:
                        raise ValueError(f"Resource id is reserved: {tag.id}")
                    pendingIds = {item.id for item in created} | {tag.id}
                    pendingNames = {item.name for item in created}
                    self._validateLabel(tag.name, pendingIds=pendingIds)
                    self._validateNewId(
                        tag.id, labels=self._currentLabels() | pendingNames,
                    )
                    resolved = tag
                    created.append(tag)
            if resolved.id != tag.id or resolved.name != tag.name:
                raise ValueError(
                    "A tag id/name pair cannot identify two resources: "
                    f"{tag.id!r}/{tag.name!r}"
                )
            otherId = byId.get(resolved.id)
            otherName = byName.get(resolved.name)
            if otherId is not None and otherId.name != resolved.name:
                raise ValueError(
                    f"A tag id cannot identify two names: {resolved.id}"
                )
            if otherName is not None and otherName.id != resolved.id:
                raise ValueError(
                    f"A tag name cannot identify two resources: {resolved.name}"
                )
            byId[resolved.id] = resolved
            byName[resolved.name] = resolved
            canonical.append(
                TagAssociation(resolved, association.relation, association.reason)
            )
        names = [association.tag.name for association in canonical]
        if len(names) != len(set(names)):
            duplicate = next(
                name for name in names if names.count(name) > 1
            )
            raise ValueError(f"Duplicate tag association: {duplicate}")
        return canonical, created

    @classmethod
    def _validateTagFields(cls, tag: Tag) -> None:
        if not isinstance(tag.id, str) or not tag.id:
            raise ValueError("Tag ids must be nonempty strings")
        cls._validateTagName(tag.name)

    @staticmethod
    def _validateTagName(name: str) -> None:
        if not isinstance(name, str) or not name:
            raise ValueError("Tag names must be nonempty strings")
        if any(character.isspace() for character in name):
            raise ValueError("Tag names must not contain whitespace")
        if len(name) > _MAX_TAG_NAME_LENGTH:
            raise ValueError(
                f"Tag names must be at most {_MAX_TAG_NAME_LENGTH} characters"
            )

    def _detachName(self, value: Tag | str) -> str:
        if isinstance(value, Tag):
            resource = self._resources.get(value.id)
            if not isinstance(resource, Tag):
                raise ValueError(f"Unknown tag id: {value.id}")
            return resource.name
        if isinstance(value, str):
            self._validateTagName(value)
            return value
        raise TypeError("Tags are identified by Tag or name string")
