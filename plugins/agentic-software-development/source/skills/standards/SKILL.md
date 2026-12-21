---
name: engineering-standards
description: >-
  Organizational coding standards. Consult whenever writing, modifying,
  reviewing or refactoring code in any language, in ANY session, and when
  asked what the standards are or whether code conforms.
---

# Engineering standards

The standards come in three layers. A payload names each layer in its own
field; in a session of your own, read them in this order:

1. **Core** — [engineering-standards.md](engineering-standards.md): priority →
   CR severity, how the standards apply, the citable rules (`TCG`), the plugin
   rules (`ASD`), security, and C#/backend conventions. With it,
   `references/design-principles.md` and the reviewer's question sets.
2. **Technology packs** — [packs/](packs/README.md): one file per technology
   family (React, SQL migrations, authorisation, ...). A pack applies when the
   repository's manifests declare its technology and the change touches its
   paths.
3. **Repository standards** — the files the repository profile names under
   `standards` (`references/formats/repo-profile.md`), its rules file and its
   ADRs.

`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/compose_payloads.py --standards-for implementer --root .`
lists the three layers for one role in this repository.

Apply them as constraints, not suggestions, and cite the ID (`TCG 1002`,
`ASD 4`, `REACT 3`) whenever one drives a choice or a change request.

**The repository wins.** On one point, the order is: arbitrations, the
repository's ADRs, the repository's standards, a pack, the core. A repository
rule may tighten a core security or isolation rule; it loosens one only through
an ADR or an arbitration that names it. `/work-on` Phase 8 extracts what a
build decided into the repository it ran in. Nothing is promoted back here
without the user asking for it.
