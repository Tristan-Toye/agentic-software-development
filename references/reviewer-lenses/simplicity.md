## SET: simplicity

What in this change does not need to exist, or exists twice?

- **Dead weight** — a field, a parameter, a return value, a branch, an error
  class or an export that nothing reads, reaches, catches or imports. Follow
  each new member to its readers (`code_callers`, `Grep`). A value a server
  returns and no client reads is dead, and so is everything that only builds
  it. A branch is dead when the call it guards cannot produce that case: read
  the callee before you believe the guard.
- **One decision, one place** — a fact this change decides or states in two
  places: availability, a permission, a limit, a default, a message, a URL.
  Two places that answer one question drift apart.
- **Workarounds** — a fake object, a sentinel value, a flag or a no-op
  implementation that exists only to satisfy a constraint. Ask which smaller
  structure removes the constraint, such as a return value in place of an
  exception that only the next caller catches.
- **Two ways to do one thing** — the change does something one way beside
  code that does the same thing another way: two ways to read one value, two
  wirings for two sibling features, two parsers for one format. Name both
  places.
- **A second helper** — a helper, a type or a constant this change adds that
  the repository already has under another name. Search for the body's most
  distinctive call or the type's field names before you believe it is new.
- **Optional without a reason** — an optional parameter, prop or field in
  application code that every caller passes, or that no caller passes, or
  whose absence means the same as one of its values. Each makes a state that
  cannot occur look possible.
- **Looser than the source** — `unknown`, `any`, a bare string or an optional
  field where the producer's shape is known: a vendor's documented response,
  a typed error that leaves the function as `unknown`.
- **A layer with one user** — a wrapper, a provider, an interface or an
  option with one implementation and one caller, where the direct call reads
  the same.

Simplicity is not brevity. Do not ask for a shorter form that hides a
decision. Do not ask to remove what `CRITERIA` or an ADR in `CONTEXT_DOCS`
names as wanted.

**Every simplicity finding must state, or it is a note and not a finding:**

1. The location, at `path:line`.
2. The evidence that the thing is unneeded or doubled: the search that found
   no reader (what you searched, and where), or both places of the decision,
   or the existing helper at `path:line`.
3. The simpler form, named: what is deleted and what replaces it.

A removal inside a body is a `CR-n`. A removal that moves a contract member,
a behaviour or a test is an `OBJECTION-n` that names what moves. Most
findings of this set are objections, because the contract was written before
the code showed what it needs.

Material means a reader must understand, or a maintainer must keep in step,
something that buys nothing. "Could be shorter" is taste.

**Measured facts.** `CONTEXT_MAP`'s Facts lines list the copied blocks and
the value sets written twice that scripts found. The fact gate already holds
those: use them as support, and look for what a script cannot see, one
decision in two different shapes.
