# Experience Retagging

This source serves two actions: derived tagging first, then fact tagging. Work only on the action returned by `task --get`, and do not mix both stages in one submission.

## Goal and order

- This is a dual-action method. If `task --get` reports derived tagging, do that work now. If it reports fact tagging, derived tagging was already consumed in this state; do not redo it, wait for it, or submit it again.
- Apply the current organization only. Do not reopen problem-scope discovery in either action.
- Change tag associations only. Do not edit a derived description, fact body, or editable description, and do not redo tag reorganization.
- In derived tagging, the next action becomes available only through a fresh `task --get` after submission. In fact tagging, work only on affected facts under the current binding. Do not assume that a next task in the response is already bound.

## Common read boundaries

- Run `task --get` first to confirm the current action, object, readable scope, and format.
- Read only objects and content authorized for the current action. Do not pre-read later stages, out-of-scope experiences, or content not yet opened. Run `task --get` again when the next object is needed.
- Do not recover unauthorized content through history, summaries, project background, or an old session. Historical queries inherit current-stage permissions and grant no write access.
- Do not modify content fields. A tag's name is unique lookup and submission input, not its identity; do not attach definitions, aliases, or hierarchy declarations.

## Current action: derived tagging

- Read retained and newly created derived content, related facts, and the new organization. Use `seek --exp ID` for current associations and `seek --tag NAME` for facts and reasons under a tag.
- Determine which conditions, objects, methods, and fact relations each derived explanation actually depends on, then connect, detach, or revise its tag associations accordingly.
- New derived experiences were created with empty associations; add the necessary associations now according to their content. Deleted derived experiences are not tagged.
- Do not mechanically keep old associations merely because a tag still exists after reorganization, and do not attach unrelated tags for recall. The explanation's scope and evidence must support each association.
- If derived content clearly conflicts with the new organization, do not edit the prose in this stage and do not use tags to hide the conflict. State the problem honestly in the reason and defer content work to a future round; do not return to `edit_derived` in this state.

## Current action: fact tagging

- Read fixed content, editable descriptions, current associations, and the new organization for affected facts. Use fixed facts as primary evidence; editable text helps understanding but is not additional observation.
- Connect affected facts to the updated organization. Detach an old association that no longer holds, revise a relation value or reason that clearly misstates the role, and retain associations that remain valid.
- Do not use a tag as a substitute for the fact's conclusion, do not attach tags by keyword, and do not modify facts outside scope.
- If a fact has no supportable association in the new organization, do not invent a synonymous definition to fill the gap. Report the gap honestly and defer the unresolved distinction to a future round; do not reopen problem discovery, edit derived content, or create a tag merely to fill the gap.

## Relation values as tentative semantic cues

These six values are provisional semantic cues, not a finalized interpretation mapping in DATA and not a canonical taxonomy. Use them to express the meaning of a connection; do not add values or treat them as strength rankings.

- Dependency: conditions, results, or usability depend on the premise denoted by the tag.
- Association: the item has a parallel connection to the object or background denoted by the tag.
- Aggregation: the item involves several component instances of, or a summary within, the whole denoted by the tag.
- Composition: the item describes a whole-part relation between the tag's referent and its components.
- Generalization: the item is an instance, special case, or more specific situation of the concept denoted by the tag.
- Realization: the item demonstrates or realizes the method, process, or convention denoted by the tag.

Choose the closest value and make the reason concrete. If several fit, state the condition that makes the reason testable.

## Names, reasons, success, and failure

- Prefer names from the applied organization. Connecting a name not currently present is allowed when the applied organization and the current task scope support a genuine distinction; the graph resolves the name at its boundary. Do not use that allowance to create synonyms, aliases, or definitions.
- Every association or revision needs a testable one-sentence reason pointing to a fact condition, a concrete relation in a derived explanation, or a counterexample. Do not write a vague "related".
- Success is conditional on the current action. In derived tagging, only derived associations change, with facts reserved for the next action; in fact tagging, derived associations are already complete and must not be redone, and only fact associations change. In both actions, objects stay in scope, no content is edited, no tag is renamed or deleted, and every reason is testable.
- If the format is wrong or the action does not match, correct the CLI error and run `task --get` again. Do not submit an answer for the old action to a new task. If resources are insufficient or recording fails, stop and report rather than skipping unprocessed objects.
