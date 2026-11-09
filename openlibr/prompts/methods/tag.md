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

## Relation levels

These two levels describe whether the fact belongs to the tag's problem scope. They are not strength rankings, a taxonomy, or recursion depth. Use only these values.

- Primary: the fact's conditions, results, or role fall within the scope the tag currently covers. When the tag is marked for problem-scope review, this association may bring the fact into that review.
- Related: the fact has a concrete connection that is useful for organization or retrieval, but it does not place the fact inside the tag's problem scope. It must not trigger scope expansion.

Choose the level from the fact's actual relation to existing members, not from word similarity. Make the reason concrete in one sentence: state why the association applies and why this level is chosen. It explains this experience-to-tag association; it is not evidence, a tag definition, or recursion depth.

## Reasons and boundaries

- A reason must point to a concrete condition, object, result, or role in the current fact. "It is related" or "belongs to this topic" is not enough, and a vague connection does not justify Primary. One sentence is sufficient; do not expose step-by-step reasoning.
- Do not use a tag as a substitute for the fact's conclusion, and do not ignore condition differences because names look similar.
- After submission, follow the CLI response. Run `task --get` again when a next task is needed. Correct format errors as instructed. If the necessary fact cannot be read or resources are insufficient, stop and report rather than guessing associations.
- Write reasons in English; tag names themselves may be Chinese or another language.
