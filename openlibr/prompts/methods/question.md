# Questioning the Current Fact

## Goal

Decide whether the current fact exposes a concrete problem in the fixed old organization, and submit only problem marks with reasons. You do not decide the reorganization here, and you do not write a new conclusion for the fact.

## Readable material and prohibited content

- Run `task --get` first to bind the current work item and submission format. Use `seek --exp ID` to read the current fact's fixed content, editable description, and old associations.
- You may read old tags, other facts, and their association reasons. Use `seek --tag`, `seek --tag NAME`, and `seek --exp ID` to learn what the old organization actually covers.
- Do not read derived prose, titles, cues, summaries, paraphrases, or related session history. Do not obtain them indirectly through historical queries, project background, or a "reminder" summary. Old derived content must not decide this round's fact division.
- Neither the old organization nor the current fact is rewritten in this stage. Pending facts, deduplication, and checked records are maintained by the program.

## How to test the old organization

- Use the fixed facts as primary evidence: environment, conditions, process, sentence-level results, and evidence. Editable title, cue, and conclusion help explain the author's earlier understanding, but they do not replace fixed observation, and an old conclusion that sounds factual is still not evidence.
- Reconstruct the scope each relevant tag currently covers by inspecting its member facts and association reasons, not by looking for a definition. Ask: in which conditions, objects, results, or relational roles do the current fact and those members agree, and where do they differ?
- Consider a mark only when a concrete mismatch appears:
  - The old tag mixes conditions, results, or applicability ranges that differ, and the current fact makes that mixing visible.
  - The current fact has a condition or relational role that affects discovery or distinction and that the old tag set cannot express.
  - An old relation or reason clearly misstates the fact's role, and that error affects organization.
  - The current fact presents a parallel problem frame or conflicting condition that the old organization must address.
- Do not mark merely because the fact is new. Do not mark because the title or cue uses different words from a tag. Do not turn a weakness in an editable description into a tag problem; wording alone is not sufficient grounds for questioning in this stage.
- Insufficient information in a record is a gap to state honestly. It is not automatically an "insufficient information" tag, and it is not permission to force the fact into an old tag. Mark only when you can state a concrete, testable organizational problem.
- Similar facts are not automatically applicable. Opposite conditions, different results, or purely surface-level topical similarity may indicate an overbroad group, or may be an independent case. Judge from fixed facts, not word similarity.
- Mark the problem, not the solution. Do not write the final split or merge proposal in the reason, and do not predict the reorganization result.

## Choosing a mark target

- Prefer an existing tag when one names the affected, overbroad, or misrelated grouping. Marking an existing name is a scope signal: it can expand review to unexamined facts whose Primary association places them in that tag's problem scope. Related associations remain readable for organization and query but do not enqueue facts. Use an existing mark when the problem is genuinely about that tag's current membership.
- A name not currently present is accepted as a flag, but it creates no tag resource and expands no adjacency scope. Use it only when no existing tag can name the concrete gap. Its reason must describe the gap in the current fact's conditions, results, or role, never a speculative final taxonomy.
- Do not pretend that a new mark's related scope was reviewed. A new flag has no members, so do not describe hypothetical members, unseen facts, or a future grouping as if they had been examined.
- There is no rule that only existing names may be marked, but an existing affected, overbroad, or misrelated tag is usually the more informative target when it applies.

## Marks, reasons, and not marking

- Submit problem marks and one-sentence reasons only where the format supports them. A reason must be testable against specific content in the current fact or old organization and state which condition, result, or relational role exposes the problem.
- If one fact has several independent problems, mark them separately. Do not repeat the same mark or stack several reasons for one judgment. The program performs monotonic deduplication; you do not maintain the queue.
- An empty result is normal and common: the existing organization may fully cover the fact, no concrete mismatch may exist, or the evidence may support only the old grouping. Submit no marks rather than inventing problems.
- When unsure, do not write an empty result as "confirmed no problem", and do not disguise uncertainty as a concrete problem. If the evidence supports only an empty result, leave it empty and state the limitation in the current session without adding fields.
- Do not use `noChange` or a made-up conclusion instead of a problem mark. This stage marks problems only.

## Submission and completion

- After you submit the current judgment, the CLI consumes it and returns the next fact to judge or a work-complete response. The same agent continues. To submit for the next item, run `task --get` again to bind it.
- A format error does not advance to the next item; correct it in the current session. If resources are insufficient or recording fails, stop and report. Do not count unexamined items as checked, and do not enter reorganization early.
- Success boundary: every mark has a testable reason, no experience was rewritten, no tag was reorganized, and no derived content was read. When there is no problem, leave the result empty.
