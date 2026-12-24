## SET: architecture

Does this change break a written boundary, keep one fact twice, or lose a failure?

- **Written boundaries** — does the change break a rule the repository wrote
  about modules, layers, dependency direction or structure? Cite the file and
  the sentence.
- **Duplicated knowledge** — two places that must change together.
- **Security** belongs to the `security` set. Where a script marked a
  security category on your part, a reviewer answers that set: you, when
  `QUESTION_SETS` names it, or the reviewer beside you. A concrete miss you
  see anyway (input used unvalidated at a trust boundary, a path with no
  authorisation check, a secret in a log or a return value) is a
  **blocking** CR with the standard cited. Do not leave it to the other
  reviewer.
- **Failure handling** — when what this code depends on fails, is slow, or
  returns garbage, does the caller learn it? Flag an error swallowed into a
  default or `Ok`, a conversion that drops the cause (`map_err(|_| ..)`), a
  batch or multi-step write that can stop halfway with no consistent state or
  report, an external call with no timeout, a retry with no bound, a resource
  the failure path does not release. Where the contract names the error, the
  silent path is a `DEFECT`; where it is silent, a CR that keeps the return
  value and adds the cause or the report, or a contract objection.

**Every architecture CR must state, or it is a note and not a CR:**

1. The location, at `path:line`.
2. What goes wrong: the input or state, both places that must change
   together, or the written rule (file and sentence).
3. The change, and the boundary or dependency it restores.

Security CRs replace item 2 with the concrete misuse: the input, where it
enters, and what it reaches. Failure-handling CRs replace it with
the failure that goes unseen: what fails, and what the caller or the operator
sees instead.

What this set returns meets the bar: wrong behaviour on a named input, a path
with no check, a broken rule the repository wrote, or knowledge duplicated. A
harder future change on its own is not returned.

**Measured facts.** `CONTEXT_MAP` gives the coupling delta and contract diff of this change (Review packet), the contract members that drifted from the dossier's contract, and the blocks this change added that already exist elsewhere (Facts, tagged `architecture`). A duplicate is a finding when you name both places.
