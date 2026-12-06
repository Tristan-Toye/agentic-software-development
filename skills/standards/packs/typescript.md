---
pack: typescript
summary: TypeScript result and state unions, branded types, schema parsing at the boundary, no escape hatches.
detect:
  - package.json :: "typescript"\s*:
  - tsconfig*.json :: "compilerOptions"
diff:
  - "**/*.ts"
  - "**/*.tsx"
  - "**/*.mts"
  - "**/*.cts"
roles: [implementer, unit-test-author, integration-test-author, reviewer:style, reviewer:architecture]
---

# TypeScript

These rules apply ASD 1 to ASD 7 of the core to TypeScript.

- **TS 1.** Model a result or a state as a discriminated union with a literal
  discriminant (for example, `status: "success" | "error"`). Never use a bag
  of optional fields (`{ data?: T; error?: E }`): it allows states that the
  domain forbids.
- **TS 2.** Give each function its own error union, discriminated by `type`.
  Each variant carries the data that the caller needs. Translate a variant to
  a message for an audience only at the boundary.
- **TS 3.** Narrow a union by its discriminant. Never narrow by the presence
  of a field (`"error" in x`, `x.data !== undefined`), because fields change.
- **TS 4.** A `switch` over a union handles every variant. Its `default`
  passes the value to a function that takes `never` and throws (TCG 2002).
  A new variant then fails the build.
- **TS 5.** Give an identifier or a checked value a branded type (for
  example, `string & { readonly __brand: "UserId" }`). Only the parser or the
  check creates it. Never brand raw input with a cast.
- **TS 6.** Parse data from outside the process (requests, files, storage,
  model output) with a schema library at the boundary (for example, `zod`,
  `valibot`). Infer the type from the schema; do not write the type a second
  time. Do not parse again a value that already has its type.
- **TS 7.** Use the parse that throws for data that must be valid (a fault).
  Use the safe parse when invalid input is an expected outcome, and return it
  as a result (ASD 1).
- **TS 8.** Type data of unknown shape as `unknown`, not `any`. Do not use
  `any`, an `as` cast, a non-null assertion (`!`) or a compiler suppression
  comment unless a comment on the same line says why. Narrow instead.
- **TS 9.** Declare a registry `as const satisfies` its record type, and
  derive the key union from it (`keyof typeof registry`). Do not write the
  list of keys a second time.
- **TS 10.** Make domain data `readonly` (fields, `ReadonlyArray`). A domain
  command returns a new value; it does not change its input. Where an empty
  list is not legal, use a non-empty array type.
- **TS 11.** A parameter or a property of application code is required.
  Show absence with `null` or a union variant, not with an optional field.
  Only an input that a library defines may be optional.
- **TS 12.** Keep `strict` on. Turn on `noUncheckedIndexedAccess`, so that
  an index read can be `undefined` in the type too.
