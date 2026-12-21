# Technology packs

A pack is layer 2 of the standards: the rules for one technology family. The
plugin loads a pack only for a repository that uses that technology, only for a
change that touches it, and only for the roles that need it.

| Layer | What | Who loads it |
|---|---|---|
| 1. Core | `skills/standards/engineering-standards.md`, `references/design-principles.md`, the reviewer's question sets (`references/reviewer-lenses/`) | Every repository, every build. |
| 2. Pack | `skills/standards/packs/<family>.md` | `compose_payloads.py`, when the pack's `detect:` matches a manifest and its `diff:` matches the change. |
| 3. Repository | The files the profile names under `standards` | `compose_payloads.py`, as the `REPO_STANDARDS` field of each role. |

Facts about a repository (its routes, limits, commands and local conventions)
are not a layer of the standards. They live in the repository's knowledge
files and reach the agents as `REPO_KNOWLEDGE`, which ranks with
`REPO_STANDARDS` (`references/formats/repo-knowledge.md`).

## Precedence

Highest first. A higher source wins on the point where two sources disagree;
on every other point, all sources apply.

1. `ARBITRATIONS` — the rulings of this build.
2. `CONTEXT_DOCS` — the repository's ADRs.
3. `REPO_STANDARDS` and `REPO_KNOWLEDGE` — the repository's own standards and facts.
4. A pack.
5. The plugin core.
6. `RULES` — the generic per-language checklist of `ocr`.

A repository rule may tighten a core security or isolation rule. It may loosen
one only through an ADR or an arbitration that names the core rule. An agent
that sets a pack rule aside because a repository standard contradicts it says
so in one line: `PACK-SET-ASIDE: <pack> <rule id> — <repo file>: <why>`.

## The file

```markdown
---
pack: react
summary: React state, effects and component ownership.
detect:
  - package.json :: "react"\s*:
diff:
  - "**/*.tsx"
  - "**/*.jsx"
roles: [implementer, unit-test-author, reviewer:architecture, reviewer:style]
---

# React

- **REACT 1.** <one rule, in the imperative, with the reason in one clause>.
```

- `pack` — the file name without `.md`. The profile names a pack by it.
- `summary` — one line. The session summary and the selftest show it.
- `detect` — a list of `<manifest file glob> :: <regular expression>`. The pack
  applies when one manifest at the repository root, or up to three directories
  down, matches its expression. It is the same scan as the property-testing
  library detection. An empty list means "only when the profile enables it".
- `diff` — a list of path globs. The pack loads only when one path of the
  change's scope (the owned paths of the dossier's work packages, and the
  contract paths) matches one glob. No `diff` key means every change.
- `roles` — the roles that get the pack: `implementer`, `unit-test-author`,
  `integration-test-author`, `plan`, `reviewer` (every lens), or
  `reviewer:<lens>`.

## Rules for the text

- One bullet per rule, with a citable ID: the family in capitals and a number
  (`REACT 3`). A change request cites it as it cites `TCG 4001`.
- 15 to 60 lines. A rule that a competent engineer follows by default is not
  written down.
- ASD-STE100 prose: one term per concept, active voice, short sentences.
- No product, repository or library name of one company. A name that makes a
  rule clear is marked as an example: "(for example, `drizzle-kit`)".

## The profile

`packs.enable` turns a pack on when detection does not find it.
`packs.disable` turns a pack off. `packs.override` maps a pack to the
repository files that replace it: the pack does not load, and those files go
into `REPO_STANDARDS` of every role the pack would have reached. Use it when the
repository's own skill is the source of the pack. See
`references/formats/repo-profile.md`.
