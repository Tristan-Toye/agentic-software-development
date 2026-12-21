---
pack: js-vitest
summary: JavaScript test runners - spec placement, per-file reset, settled promises, shuffled seeds, DOM environment, slow specs.
detect:
  - package.json :: "(vitest|jest)"\s*:
diff:
  - "**/*.spec.*"
  - "**/*.test.*"
  - "**/__tests__/**"
  - "**/*.ts"
  - "**/*.tsx"
  - "**/*.js"
  - "**/*.jsx"
  - "**/*.mts"
  - "**/*.mjs"
roles: [unit-test-author, integration-test-author, reviewer:tests, implementer]
---

# JavaScript tests

These rules apply the test rules of the core (TCG 4001, ASD 9 to ASD 12) to
a JavaScript test runner (for example, `vitest`, `jest`).

- **JSTEST 1.** Put a unit spec beside the code that it tests, with the
  repository's spec suffix (for example, `price.ts` and `price.spec.ts`).
- **JSTEST 2.** Change a global, an environment variable or a module export
  only through the runner's helpers (`vi.spyOn`, `vi.stubEnv`,
  `vi.stubGlobal`, or the `jest` equivalents). The reset after each file then
  restores it. Never assign to a global or to `process.env` by hand.
- **JSTEST 3.** Restore mocks, stubs, timers and the DOM after each file
  in one shared setup file, not in each spec. A spec does not depend on the
  state that an earlier file left.
- **JSTEST 4.** To hold an async operation open, use a deferred helper (a
  promise with its `resolve` and `reject` exposed). Resolve or reject it
  before the spec ends (ASD 11). Never use `new Promise(() => {})`.
- **JSTEST 5.** With fake timers, advance them until the work is done, then
  restore real timers in the same spec. Never wait on a real timer to
  synchronize.
- **JSTEST 6.** Turn on file-order shuffle with a seed in the runner
  configuration (for example, `sequence.shuffle` and `sequence.seed`). CI
  shows the seed of each run. Document the command that replays a seed
  (ASD 10).
- **JSTEST 7.** Choose the DOM environment for each spec file with the
  environment comment at the top. Use the lighter environment (for example,
  `happy-dom`). Use the heavier one (for example, `jsdom`) only when the spec
  needs behavior that the lighter one does not have. Neither does layout: a
  spec that needs sizes uses a measurement helper.
- **JSTEST 8.** Give a slow spec that need not run on each change its own
  suffix (for example, `*.slow.spec.ts`). CI skips that suffix by default; a
  direct run of the path still runs it. A skipped slow spec is not a skipped
  broken test: it passes when it runs.
- **JSTEST 9.** For an expected domain failure, assert the returned result
  variant (`expect(result).toEqual({ status: "error", ... })`), not
  `toThrow` (ASD 12). Use `toThrow` only for a fault.
- **JSTEST 10.** Keep integration specs that call an outside provider in a
  separate runner configuration, so that the unit run never calls the
  network.
