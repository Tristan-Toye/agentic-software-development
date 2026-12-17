# Design principles

The owner's standing design principles (owner ruling 2026-12-01). This file is
the one place they are written: `/plan` Phase 3 chooses and recommends by
them, and the reviewer's plan lens checks a dossier against them. They are
about the shape of a solution; the coding rules are in the engineering
standards, and a repository's own ADRs and product rules outrank both.

When two principles pull apart, the earlier one wins.

## The principles

1. **Secure and isolated.** Tenants, publishers, graphs and users are kept
   apart by a structural boundary (a key, a constraint, a row rule, a separate
   identity), never by a convention or a check the caller could skip.
2. **Never hidden.** A failure, a refusal or a dropped input is visible: an
   error the caller sees, a log or audit line, an alarm where a person must
   act. No silent drop, no swallowed error, no fallback that changes
   behaviour without saying so.
3. **The long-term design.** Recommend the shape you would want in a year,
   also when it is more work now. The cheap shape ("keep", "for now", "accept
   the gap until …") is the alternative, and its line says what it costs
   later. You may recommend it only when the long-term shape depends on
   something that does not exist yet; name that thing.
4. **Explicit over implicit.** What runs is what is written down. Absent
   means off. No default that takes effect because something was left out, no
   second place that can also turn a thing on, no flag where the presence of
   the data already says it.
5. **One source of truth.** Every name, list, limit and rule is defined once
   and everything else reads it. A second hand-kept copy (in another service,
   another language, the page) is a defect: a FIX row here, or the generated
   copy.
6. **Use the abstraction; keep coupling low.** A new case is a new
   implementation of the interface that is there (or of one this plan adds
   because a second case now exists), not a special path beside it. A module
   does one job and knows its neighbours only through their contract; a
   change that makes two modules know each other's insides needs a row that
   says why.
7. **The standard approach, when it fits.** A solved problem (rate limiting,
   retries, access control, validating model output, log storage, …) has a
   known way to do it; know it before you design one. Fit decides, not fame:
   the standard is proposed when it integrates with the code as it is and
   follows principles 1 to 6. When it fits awkwardly it is named as
   considered, with what does not fit, and not proposed. A library or
   framework already in use comes first: its default is the plan, and the
   dossier records what the default provides and why it is not enough before
   it adds anything beside it.
8. **In this dossier when possible.** Work the change needs, or that touches
   the same files, goes in: more packages, not a follow-up. A follow-up
   dossier is for work that a hard merge-ordering dependency or the size
   budget forces out (`/plan` Phase 3, "Scope: one dossier by default"), or that is a
   feature of its own; then log it (`FOLLOW-UP-DOSSIER:`), so it is planned
   and not only mentioned. With `auto_work.followups: approve` the marker only
   proposes the dossier; the owner's approval starts it.

## Before launch

While the product model says `launch: pre-launch`
(`formats/product-model.md`), compatibility with stored data or existing
callers is not a reason for anything: take the simpler shape. That one line
is the switch; when the owner sets it to `live`, compatibility counts again.

## Going against one

A plan may go against a principle only in the open: the decision row says
which one and why (`against 3: …`). A choice that goes against one with no
such line is a defect of the plan, not a style point.
