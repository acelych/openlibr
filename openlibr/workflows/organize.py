"""Seven-step organization workflow boundary.

Tag facts; question and mark; enqueue related facts; drain the deduplicated
queue without reorganizing; reorganize tags; maintain derived content before
tags; maintain factual tags before editable content. Steps 1–5 cannot expose
derived content. Queue persistence and result protocols are not implemented.
"""
