# Retrieval

## Goal and single submission

- In one `answer_question` task, perform three cognitive phases: locate an entry, explore along experiences, and compose the answer. Submit the final result only once. These names describe method order, not three separate tasks or intermediate submissions.
- Retrieval is read-only. Do not modify facts, tags, derived content, state, or checkpoints, and do not "incidentally" revise knowledge during retrieval.

## Start and readable scope

- Run `task --get` first to obtain the question, allowed scope, and submission format. You may read facts and derived content, but always under the current stage permissions.
- Use `seek --tag` to inspect tags, `seek --tag NAME` for a tag and its members, and `seek --exp ID` for an experience. For history, use read-only queries such as `seek --tag NAME @ hist N` or `trace HASH @ seek --exp ID`.
- A historical version context is read-only. It does not change the current graph and grants no write access; visible history is still limited by the current stage.
- An experience absent from the current view, including a deleted one, fails a normal `seek`. For a deleted object, run `hist N` to find the deletion record and its parent commit, then run `trace PARENT @ seek --exp ID`. Do not run `seek --exp ID @ hist` against a missing current object. History serves location and summary; do not treat an old object as a current reference.

## Locating an entry

- Extract conditions, objects, failure symptoms, and tried methods from the question, goals, constraints, project background, and read-only reference files or directories. Do not assume the caller supplied the answer's keywords.
- Choose tags or experiences that can explain those conditions as entry points. Prefer entries with factual members and specific association reasons over names that merely look similar.
- A cue is a selection clue, not lossless prose. Compare several entries instead of stopping at the first similar result.

## Exploring paths

- Read a candidate's cue, then its body, factual evidence, and other tag associations. Each crossing should be justifiable by naming, to yourself, the experience and shared condition or relation that supports continuing; graph reachability or word similarity alone is not enough. Do not turn retrieval into a transcript of every step.
- Follow fact paths back through conditions, results, and relations to see how the current understanding formed. Check whether related tags genuinely support applicability, and actively look for counterexamples, failure records, and limits.
- Withdraw a path when its conditions fail. Do not keep associating because the path was already visited, and do not pile up similar words in irrelevant branches.
- Keep three kinds of content distinct: fixed facts are observations, an editable conclusion is current understanding, and a derived description is a posterior explanation. Derived clues may help locate an entry, but derived content is not factual evidence and must not be cited as observation.
- Separate direct support, unconfirmed conditions, and mere inspiration. Compare different conditions for the same question instead of merging them into a universal conclusion.

## No evidence, counterexamples, and scope

- When no usable experience is found, state honestly that no supporting evidence or information was found. Do not fabricate references, experience IDs, titles, cues, or evidence.
- A known inapplicable experience may serve as a counterexample or grounds for exclusion; do not recommend it as a workable method. When something is related but its conditions do not match, offer a conditional candidate and explain the limit.
- Negative results are not exhaustive. If entry lookup fails, paths fail, or resources run out, state what was not covered. Do not claim that the library contains no such knowledge or that every path was checked. Report execution failure as failure rather than disguising it as a complete search.

## Composing the answer

- In the abstract, state the location of useful experiences, their connection to the question, applicability conditions, key distinctions, counterexamples, information gaps, and uncovered scope. Report decisive evidence and limits rather than a search log or hidden reasoning. Mention a historical source when relevant.
- The reference list must use only real current experiences, with IDs, titles, and cues exactly matching their current values. Do not cite deleted or history-only entries or rewritten values. Put historical location in the abstract text; do not add reference fields.
- When there are no references, submit an empty reference list if the task permits it, and still explain findings and gaps in the abstract. Do not use an empty list as a complete answer.
- Submit the final answer once. Do not submit intermediate conclusions before composing, and do not keep testing another version after submission. The CLI consumes the task through the current binding.
- If a key condition that would change the choice is missing, state it in the abstract and offer conditional candidates. There is no separate clarification turn with the backend, and you must not invent the caller's environment.

## Success and failure

- Success boundary: the answer locates real experiences, distinguishes observation, understanding, and explanation, states applicability and counterexamples, and reports gaps honestly. No knowledge was written, no citation was fabricated, and no uncovered scope was presented as fully checked.
- Correct format errors as the CLI instructs. On permission, resource, or recording failure, stop and report. Do not bypass stage permissions or present failure as an ordinary empty result.
