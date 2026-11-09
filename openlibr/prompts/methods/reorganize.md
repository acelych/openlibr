# Tag Reorganization

## Goal

After the problem scope has closed, use this round's facts and marks to propose one final tag-organization change, or confirm that the existing organization needs no change. You adjust associations between facts and tags only; you do not edit fact content and you do not read derived content.

## Input and readable scope

- Run `task --get` first to confirm the reorganization stage, that the scope is closed, the submission format, and the mark reasons in its task details. Then use `seek --exp ID`, `seek --tag`, and `seek --tag NAME` to inspect facts in the closed scope, current tags, and associations; `seek` does not supply mark reasons.
- Use only this round's facts and problem marks. Do not read derived prose, titles, cues, summaries, or paraphrases, and do not recover them through history, project background, or an old session summary.
- The old organization may be revised, but only through association changes. Renaming a tag, deleting a tag, or adding an alias or definition is not a current CLI capability, so do not plan around such an operation.

## Organizational principles

- Better organization changes how facts are discovered, distinguished, or used: it separates cases with different conditions, lets related facts be reached along supported relations, and preserves counterexamples and limits.
- Do not aim for exhaustive prose, a definition for every tag, or a fixed taxonomy or hierarchy. A tag name expresses a distinction; its scope is carried by actual fact associations.
- Preserve useful distinctions. If an old tag carries a real difference in conditions, objects, or methods, do not remove it merely to make the organization look uniform.
- Do not force a split. A tag with mixed members does not automatically need splitting; change the organization only when facts and marks show that conditions, results, or relational roles need separation.
- Different or even opposite conditions do not by themselves require separate tags. Require a concrete effect on discovery, distinction, or use, and keep contextual judgment rather than applying a mechanical rule.
- Do not oscillate between candidates. The scope is closed, so submit one evidence-based final judgment. Do not submit one proposal and then another, and do not use this stage for repeated experiments.
- Do not invent tag definitions, aliases, or synonymous names. Use a new name only when no existing name expresses a concrete distinction, and only when facts in scope support it.
- A reorganization is an evidence-based organizational judgment, not a permanent taxonomy. Preserve unresolved conflicts instead of forcing them into a tidier scheme.

## Change decisions

- Connect: a fact has a concrete relation to an existing name, or to a new name that is genuinely needed, and that association is currently absent. The connection needs factual support and a testable reason.
- Primary or Related: use Primary when the fact's conditions, results, or role fall within the tag's problem scope, so a later mark on that tag can expand review through this association. Use Related for a concrete organizational or query connection that does not place the fact in that scope. The reason must state why the association applies and why that level is chosen; it is not evidence, a tag definition, or recursion depth.
- Detach: an old association links a fact to a tag that no longer applies or would mislead. Detach only when the association itself is wrong; a more precise tag alone is not enough reason to remove a still-correct broader connection.
- Revise: a connection exists, but its relation level or reason clearly misstates the fact's role. Change only the relation or reason, not the name.
- Overbroad or mixed: connect facts that expose different conditions to more specific names, and detach from the broad tag only when it no longer applies. Keep the broad tag if it remains a valid entry point.
- Missing distinction: create a name that expresses a distinction shared by facts with concrete conditions or results. Do not name each fact separately, and do not create several tags for synonymous descriptions.
- Valid connection with stale reasoning: revise the reason without changing topology when that is all that is needed. If the wording is merely imperfect and has no organizational effect, leave it alone.
- Counterexamples and unresolved conflicts: keep connections that distinguish conditions, failures, or exceptions. Do not merge conflicting cases into one tag that erases the difference.

## No change and uncertainty

- Submit `noChange` only when facts and marks in scope genuinely support no concrete association change. It means "the organization remains as it is"; it is not a generic answer for avoiding analysis, concealing uncertainty, or handling resource failure.
- If a concrete problem exists but the final associations still need more information, submit the smallest supported change. If even the smallest change cannot be determined, stop and report the work as incomplete. Do not use `noChange` as if the problem were resolved, and do not alternate between candidates.
- Changes must stay within the closed scope. Do not tidy unrelated facts, edit fact descriptions or derived content, or rename tags.

## Submission and boundaries

- Submit either a non-empty set of changes or an explicit no-change result. Correct format errors in the current session. Out-of-scope or unavailable operations are CLI errors; do not work around them.
- Derived content becomes readable only after the CLI consumes the reorganization result (or confirms no change) and returns the follow-up task. Do not read it before then, and do not return to this stage after it opens.
- Success boundary: every change is supported by facts in scope and a testable reason; necessary distinctions and counterexamples are preserved; no tag was renamed or deleted, no definition was invented, and no derived content was read early.
