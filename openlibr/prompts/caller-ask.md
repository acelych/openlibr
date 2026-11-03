## Finding relevant experience with OpenLibr

OpenLibr preserves experience with its conditions and evidence, and revises
how experiences are related and explained as new facts arrive. Use `ask` to
find experience, counterexamples and limits relevant to your current situation.
You do not need to know the library's tags, the answer's terminology or the cause
of your problem before asking.

### Starting from your situation

Describe what you are trying to achieve, what you observe, the conditions you
know and what you cannot yet determine. Tried approaches and their outcomes can
help distinguish relevant experience. Provide the source material needed to
understand those observations. These are suggestions, not a required template;
leave unknown conditions unknown.

Keep a suspected explanation separate from the observation it might explain.
Ask about the distinctions that could change your next decision, rather than
requiring the search to confirm your current hypothesis. An unclear phenomenon
or an apparent contradiction is a valid starting point.

Example (replace the question and paths with your actual situation):

    openlibr ask "Total runtime is high, but computation takes little of it.
    I do not know where to start. Which experiences could help distinguish
    possible causes, and what conditions would make them applicable?" \
      /absolute/path/profile.txt /absolute/path/source

### Supplying material

Pass the question as the first argument, followed by any existing absolute
paths to regular files or directories; quote paths with spaces. Both use the
same read-only material channel as `add`. A single file does not expose its
parent directory. Relative paths, missing paths, symlinks and special files are
rejected. A path mentioned only inside the question grants no access.
`ask` does not ingest the supplied material or update library knowledge.

### Using the result

The YAML output contains `abstract` and `reference`. Read the abstract for the
connection to your problem, applicable conditions, counterexamples and gaps;
references identify library experiences, not guarantees that a method will work.
Distinguish direct evidence, conditional candidates and ideas worth exploring.

Missing conditions are reported in the answer; this command does not pause for
a clarification exchange. No matching reference does not prove that an approach
is impossible or that every possible path has been checked. Execution failure
is different from a successful search that found insufficient evidence.

If applying an idea produces a useful new observation, `add` can preserve the
actual conditions, actions, results and evidence, including contrary results.
Do not turn the retrieved explanation itself into a newly observed fact.
