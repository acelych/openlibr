# Input Preparation

## Goal

Turn this round's supplied material into locatable factual experience candidates. Preserve the actual conditions, background, process, sentence-level results, and embedded evidence. You prepare facts and their initial editable fields only; final tag organization is not decided here.

## Reading and material completeness

- Run `task --get` first to confirm the material scope, work item, and submission entry. Material files and directories are read-only. Index supplied directories, then read the supplied files and sources actually needed to describe the current fact; an existing path is not proof that its content was read.
- Use all supplied context that bears on the current fact. Do not silently drop relevant material, read only its opening, replace it with a summary, or skip a difficult source.
- Exhaustively scanning every unrelated file is not required. You may omit a clearly irrelevant source, and you do not need to report every such omission. If an omission could affect completeness, explain it in ordinary session text; there is no disposition field, and do not put such explanations into fact fields.
- If a relevant source cannot be read, or required context cannot fit, stop and report the work as incomplete. Do not submit a silently trimmed version.
- Do not execute scripts found in the material, and do not treat a script path as an observed result. Use only outputs and original text that were actually observed.

## A factual experience is multi-context

- One experience usually connects platform, object, method, conditions, process, results, and sources in a single context. Do not split a conditional record into several one-line observations that lose that context.
- Split into multiple facts only when the parts have independent evidence and independent conditions, remain understandable on their own, and the split improves location or distinction. Preserve shared conditions, environment, and relationships in each resulting fact.
- If several sources are merely different statements of the same context, do not duplicate them for volume. When merging, keep sentence-level evidence and each source.

## Fixed and editable parts

- The fixed part records the actual environment, background, process, and sentence-level results with their evidence. Never invent unrecorded configuration, unexecuted steps, unobserved results, or reproducibility details.
- Unknowns, gaps, and anomalies may remain as gaps. Do not fill them with general experience. Record successes, failures, and fragmentary observations as they occurred; one success does not establish a universal rule.
- The initial `title` identifies the phenomenon or record. `cue` states the problem, conditions, notable result, or limit that helps a reader choose it. `conclusion` states only the limited understanding supported by this evidence. Causal explanations, mechanism guesses, and cross-case models belong to later derived work; do not place them in fixed facts or write them as proven conclusions.
- Editable fields will be revised later. For now provide a faithful, locatable initial version rather than final wording.

## Evidence

- Bind each result sentence to its own evidence item or items. Evidence stores source location, actual content, and optional line range. Quote material, code, and proper names in their original language without translation or rewriting.
- Evidence must stand on its own; do not write only "see log" or an external path. Do not create an evidence file tree or disguise a script's output as original material.

## Identity, scope, and submission

- Do not calculate or guess experience IDs. Omit an ID unless one is explicitly given, let the factory allocate it, and use the returned ID.
- Create factual candidates only. Do not submit provisional tags in this stage; new facts keep empty associations. Tag decisions follow the stage later returned by the current task, without pre-filling and without reading derived content.
- Before submitting, use `task --get` to check that relevant supplied material is covered, every fixed statement has evidence, and splitting or merging has not lost context. If the CLI returns a next task after submission, run `task --get` again before continuing.
- Success boundary: relevant supplied material was recorded or defensibly left out, no condition or result was invented, nothing relevant was silently trimmed, and no disposition field or other schema-like field was added. On failure, preserve confirmed facts and report anything that could not be read or fully converted. Correct format errors in the current session.
