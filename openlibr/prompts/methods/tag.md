# Provisional Fact Tags

## Goal

Propose provisional tag associations for the current entry fact so the program can apply them. The aim is to make the fact discoverable within the existing organization without completing this round's reorganization. You judge only how this fact relates provisionally to existing tags.

## Readable material

- Run `task --get` first to obtain the current fact, object, and submission format. Then use `seek --exp ID` to read that fact's fixed content, editable description, and existing fact associations.
- Use `seek --tag` to list all tags, and `seek --tag NAME` to inspect the facts and association reasons under a tag. Learn what scope the tag actually covers in current facts; do not look for a tag definition.
- Read only facts, tags, and fact associations. Do not read derived prose, titles, cues, summaries, or paraphrases, and do not recover them indirectly through history, summaries, or project background.
- Do not modify fact content, reorganize tags, or process another entry fact.

## Method

- Read the fixed fact first: what are its conditions, objects, process, and results? Then read the editable title, cue, and conclusion as fallible understanding, not as additional observation.
- For each candidate tag, inspect the conditions under which its existing members appear and what their association reasons claim. Propose a relation only when the current fact has a concrete connection to that actual scope.
- Prefer reusing an existing name. When an existing name expresses the same distinction, do not create a synonym or alias; when different facts share a real condition, use the same name.
- A tag's name is a unique lookup and submission input, not its identity. Renaming is an authorized graph operation that retains the stable id and associations, but the current tagging task has no rename action; do not treat a new name as a new identity or a renamed name as a different tag.
- Propose a new provisional name only when no existing tag expresses a concrete distinction in the current fact and that distinction would affect discovery, separation, or use. A tag is a stable identity plus a unique name, not a definition-bearing category: do not attach definitions, boundaries, alias lists, hierarchy, or a taxonomy. Do not create a name for every fact.
- An empty set of associations is a valid result. Do not force a connection merely to attach a tag, and do not treat a broad topic word as a relation.

## Relation values as tentative semantic cues

These six values are provisional semantic cues, not a finalized interpretation mapping in DATA and not a canonical taxonomy. Use them to express the meaning of a connection; do not add values or treat them as strength rankings.

- Dependency: conditions, results, or usability depend on the premise denoted by the tag.
- Association: the item has a parallel connection to the object or background denoted by the tag.
- Aggregation: the item involves several component instances of, or a summary within, the whole denoted by the tag.
- Composition: the item describes a whole-part relation between the tag's referent and its components.
- Generalization: the item is an instance, special case, or more specific situation of the concept denoted by the tag.
- Realization: the item demonstrates or realizes the method, process, or convention denoted by the tag.

Choose the closest value and make the reason concrete. If several fit, state the condition that makes the reason testable.

## Reasons and boundaries

- A reason must point to a concrete condition, object, result, or role in the current fact. "Related" or "belongs to this topic" is not enough. One sentence is sufficient; do not expose step-by-step reasoning.
- Do not use a tag as a substitute for the fact's conclusion, and do not ignore condition differences because names look similar.
- After submission, follow the CLI response. Run `task --get` again when a next task is needed. Correct format errors as instructed. If the necessary fact cannot be read or resources are insufficient, stop and report rather than guessing associations.
- Write reasons in English; tag names themselves may be Chinese or another language.
