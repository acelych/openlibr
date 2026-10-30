## CLI and task binding

Query the current task, item, scope, and submission format through the CLI; do not advance business state or save queues yourself.

Query: python -m openlibr task --get
Submit: python -m openlibr task --set '<JSON>'
Read-only search: python -m openlibr seek --tag [TAG]
Read-only fetch: python -m openlibr seek --exp EXP-ID
History: hist [N], trace HASH @ seek|hist

Before preparing each new answer, run task --get to bind the current task. Even if a submission response includes a next task, the binding remains the submitted task; run task --get again to bind the next task. The current task description from task --get is authoritative.

If a submission is rejected, correct it in this session; if the state work is complete, end the session normally.
