# Derived Content Maintenance

## Authorization and goal

- Read derived content only when `task --get` explicitly returns the derived-maintenance stage and confirms that tag reorganization has been applied or that no change is needed. Before that, derived prose, titles, cues, summaries, and paraphrases are unreadable.
- Revise, extend, create, or delete derived explanations after the new facts and organization are known, so that they remain testable posterior understanding with explicit scope. Content comes first; tag associations wait for the later retagging stage.

## Readable material

- Read the relevant old derived experiences named by the current task: title, cue, conclusion, description, and existing tag associations, together with related facts and the reorganization result.
- Read fixed observations and editable conclusions in the facts as different things. Distinguish "what was recorded" from "how we explain it"; never turn a derived explanation back into a fact observation.
- Work only on derived experiences within the authorized scope. Do not read, change, or delete out-of-scope experiences.

## Reviewing old models

- For each old derived experience, identify the phenomenon it explains, the facts it rests on, its applicability conditions, and its counterexamples. Then judge whether it still holds under the new organization, holds only partly, needs additional conditions, is contradicted by new facts, or duplicates another explanation.
- Check especially for: a limited result stated as a universal rule; ignored failures, anomalies, or counterexamples; an unobserved cause stated as fact; old tags treated as definitions; and an earlier unknown, accident, or failure rewritten as retrospective necessity.
- Preserve supported disagreement and unresolved conflict. When evidence is insufficient, keep competing explanations or lower confidence; do not delete a counterexample to make the narrative coherent.
- Do not rewrite an explanation merely because tags changed. Organizational change calls for content revision only when it affects the explanation's scope, relations, or discoverability.

## Revise, create, and delete

- Revise when an explanation conflicts with facts or the new organization, omits a key condition, treats correlation as causation, or needs counterexamples and boundaries. Update editable fields or the description, and keep the result traceable to concrete facts and evidence.
- Create only when existing derived content cannot cover a relation or explanation required by the new facts or organization. State the phenomenon, conditions, possible relations, and limits; do not invent evidence. Create new derived content with empty tag associations first; associations belong to retagging.
- Delete only derived content within the authorized scope, and only when it is refuted by facts, superseded by a fuller explanation, duplicate with no independent value, or genuinely unsupported. Do not delete facts. Do not delete a derived experience merely because a tag was renamed, its content is inconvenient, or a counterexample exists; deletion corrects explanation, not evidence.
- Do not add fields, `base.json`, `desc.json`, an evidence tree, or `furtherThoughts`. The derived body is its description field.
- If no derived content needs revision and existing explanations still cover the new facts and organization, an empty content change may be submitted. That must follow an actual review; it is not a generic way to avoid reading old derived material.

## Boundaries and completion

- Do not change tag associations or fact content in this stage, and do not reopen this round's problem-scope discovery. Leave newly noticed questions for later work.
- Success boundary: every retained or new explanation has factual support, applicability conditions, and counterexample awareness; facts are unchanged; tags are unchanged; deletion occurred only within authorized derived scope.
- Correct format errors as the CLI instructs. If resources are insufficient or recording fails, stop and report. Do not silently skip unmaintained derived content or enter retagging early.
