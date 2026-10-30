# Factual Description Maintenance

## Goal

The new tag associations for the affected facts have been applied. In this stage, revise only the shared editable fields `title`, `cue`, and `conclusion` so that descriptions match the fixed facts and updated organization. Fixed facts and embedded evidence do not change.

## Readable material

- Run `task --get` first to obtain the current fact, object, and format. Read the fact's fixed content, current editable fields, new tag associations, and relevant evidence.
- You may read necessary posterior understanding when judging whether a description is still accurate, but distinguish fixed observation, editable conclusion, and derived explanation. A derived explanation must not be rewritten as fact observation.
- Work only on facts in the affected scope. Do not read or change out-of-scope experiences.

## Revision judgment

- `title` should let a reader identify the fact's phenomenon, object, or distinction rather than list keywords. Adjust it when the new organization reveals a more accurate entry point.
- `cue` should state the problem, conditions, notable result, or limit that helps a reader decide whether to go deeper. It is a clue, not lossless prose.
- `conclusion` states only the limited understanding supported by fixed facts. If an old conclusion turns one result into a universal rule, ignores conditions, or presents a cause as proven, narrow the scope or state the uncertainty.
- If a new tag changes how the fact is located, adjust the description to reflect the new distinction. Do not rewrite results to fit a tag, and do not move a derived model into the fact's conclusion.
- When the current text is accurate, locatable, and not misleading, preserve it. Do not polish merely to produce a change, and do not repeatedly rewrite the same fact.
- Every modification needs support: identify which fixed fact, condition, or result justifies the new wording.

## Immutable content

- `environment`, `background`, `process`, `results`, and their embedded evidence are fixed facts. They cannot be changed, supplemented by invention, or deleted.
- Do not delete a factual experience wholesale, rewrite results to fit a new model, create an evidence file tree, or add fields.
- Do not change tag associations, edit derived content, rename tags, or reopen this round's problem-scope discovery in this stage.

## No change, gaps, and failure

- After review, if the description remains accurate, an empty content change may be submitted. An empty result must be the conclusion of an actual review, not a generic way to avoid reading or to dodge a contradiction.
- If fixed facts do not support a definite conclusion, keep the limited wording and state the uncertainty. Do not use new tags or derived explanations to fill an evidence gap.
- Correct format errors as the CLI instructs. Attempts to change fixed fields are rejected; do not work around them. If resources are insufficient or recording fails, stop and report. Do not count unexamined facts as maintained.

## Success boundary

- Only the authorized facts' `title`, `cue`, and `conclusion` change. Every new description traces back to fixed facts. No conclusion is expanded into a universal rule, and no explanation is written as observation.
- Tag associations remain unchanged, fixed facts and evidence remain unchanged, and out-of-scope experiences are unaffected.
