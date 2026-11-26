# Architecture decision records

Decisions that shaping sessions must not reopen.
A session reads this directory before it opens decisions, and proposes a new record in its `adr_candidates` only when a decision is all three of:

1. hard to reverse
2. surprising without context
3. a real trade-off between alternatives that can be named

A person writes the record once the spec is approved, as `adr/NNNN-short-title.md` with a title, the status, the context, the decision and what it costs.
Records are numbered in the order they are written, and one that is replaced says which record replaces it.
