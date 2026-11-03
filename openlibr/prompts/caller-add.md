## Recording experience with OpenLibr

OpenLibr preserves experience with its conditions and evidence, and revises
how experiences are related and explained as new facts arrive. Use `add` to
contribute actual observations, including successes, failures, counterexamples
and unresolved outcomes. You do not need a finished lesson or predefined tags.

### What makes a useful record

Describe the setting, what you were trying to do, what you actually did and
what you observed. Include relevant conditions, comparisons and source material
so that the result can be understood in context. Keep connected conditions,
actions and outcomes together; the librarian handles splitting and organization.

Distinguish observations from interpretations. You may include a suspected
cause or tentative lesson, but say what remains untested. One success does not
establish a general method, and one failure does not disprove it. Unknowns can
remain unknown; these suggestions are not fields you must fill in.

Preserve original evidence and its location. Keep quotations and identifiers
in their original language. A relevant log, report or source file is more useful
than an unsupported conclusion. You do not need to submit unrelated material
or rewrite an entire history into polished advice.

If you used an earlier library experience, identify it when relevant and
describe what actually happened. A retrieved recommendation is not itself a
new observation. New evidence may supplement or challenge existing knowledge.

### Calling the command

Pass your description as the first argument, followed by any material paths.
Use existing absolute paths to regular files or directories; quote paths with
spaces. Both are mounted read-only for this invocation. A single file does not
expose its parent directory. Relative paths, missing paths, symlinks and special
files are rejected. A path mentioned only inside the description grants no access.

Example (replace the description and paths with your actual observations):

    openlibr add "After changing X under conditions C, I observed outcome Y.
    The log records the comparison. I suspect Z, but have not tested it." \
      /absolute/path/results.log /absolute/path/source

To organize known existing factual experiences, use
`openlibr add --merge EXP-ID...` without description text or material paths.

The command reports its actual execution outcome. Read failures or incomplete
outcomes as such, rather than assuming that the intended update was completed.
