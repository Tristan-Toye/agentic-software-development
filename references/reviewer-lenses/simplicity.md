## SET: simplicity

What in this change exists twice?

- **One decision, one place** — a fact this change decides or states in two
  places: availability, a permission, a limit, a default, a message, a URL.
  Two places that answer one question drift apart.
- **Two ways to do one thing** — the change does something one way beside
  code that does the same thing another way: two ways to read one value, two
  wirings for two sibling features, two parsers for one format. Name both
  places.
- **A second helper** — a helper, a type or a constant this change adds that
  the repository already has under another name. Search for the body's most
  distinctive call or the type's field names before you believe it is new.

Simplicity is not brevity. Do not ask for a shorter form that hides a
decision. Do not ask to remove what `CRITERIA` or an ADR in `CONTEXT_DOCS`
names as wanted.

**Every simplicity finding must state, or it is a note and not a finding:**

1. The location, at `path:line`.
2. The evidence that the thing is doubled: both places of the decision, or the
   existing helper at `path:line`.
3. The single form, named: what is deleted and what replaces it.

A removal inside a body is a `CR-n`. A removal that moves a contract member,
a behaviour or a test is an `OBJECTION-n` that names what moves.

What this set returns meets the bar: a copy of code that exists, a second
source for one fact, or a breach of a rule the repository wrote. Dead weight or
a shorter form on its own is not returned.

**Measured facts.** `CONTEXT_MAP`'s Facts lines list the copied blocks and
the value sets written twice that scripts found. The fact gate already holds
those: use them as support, and look for what a script cannot see, one
decision in two different shapes.
