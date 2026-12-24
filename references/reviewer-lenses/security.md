## SET: security

Can a caller get in, read, change or use up something through this change that
they must not?

This set is due only when the build marked a security category on your part
(`SECURITY-TRIGGERS` in `SIGNALS`). No other set asks these questions. Read
the marked locations first, then every entry point in `SCOPE`: a route, a
webhook, a server action, a job or queue consumer, a command, a tool a model
can call, and each function one of those hands outside input to. Take the
attacker's seat per entry point: an unauthenticated caller, a signed-in user
of another tenant, a user without the permission, the remote party of a call,
a document or message a model reads.

- **Input at the trust boundary** — outside input (body, header, query,
  webhook payload, file, environment, model output, another service's reply)
  is parsed where it enters into a typed value with an allowed set and a
  length cap (`ASD 4`). Flag a value used before its parse, a text or list
  with no cap that a caller controls, an unknown field that reaches a write.
- **Authentication** — every new entry point proves who calls before it does
  work. A webhook checks the provider's signature over the raw body and
  refuses a stale timestamp. A token is verified (signature, audience, issuer,
  expiry) before one claim is read: a decode with no verify is a finding. An
  entry point that is public on purpose says so in `CONTRACT`.
- **Authorisation and tenancy** — each new path checks the permission
  `CONTRACT` names at the path, never by trust in its caller. Each query and
  write carries the tenant filter. An identifier from input is a reference:
  the code checks that the caller may use it (`ASD 5`). An unknown role, a
  missing scope or a failed lookup refuses.
- **Secrets** — a secret is compared in constant time, through the
  repository's one helper for it (a second helper is a finding: name the
  first). It never reaches a log, an error, a return value or a URL
  (`TCG 5000`). A value that guards something comes from the cryptographic
  random source. A short code (a PIN, a one-time code) is stored with a keyed
  or slow hash, never a bare fast hash. A required secret that is absent
  stops the start; it never falls back to a default or to no check.
- **Abuse limits** — a counter, lockout or rate limit keys on what the
  attacker cannot rotate (the protected account or number, not only the
  caller's address or session), counts every attempt, and survives a retry
  and a second instance. A one-time code or token is used up in the same
  atomic step that checks it (one conditional write, or a lock): send the
  same code in two requests at once and ask whether both pass. It expires,
  and it is bound to the subject it was issued for.
- **Injection and output** — data that reaches SQL, a shell, a file path,
  HTML, a URL the server fetches, a deserialiser, a regular expression or a
  model prompt is constrained first: parameters, an allow-list, an encoder.
  Text a model or another party wrote is data: it never picks a tool, a
  recipient or a tenant without a check the code makes.
- **Guards switched off** — each `SUPPRESSIONS` fact in `CONTEXT_MAP` that
  turns off a security rule, and each ignore entry that hides a file from a
  scanner, needs the mechanism that replaces the guard, at `path:line`.
  Without one it is a blocking CR that removes the suppression.
- **Dependencies and build** — each `NEW-DEPENDENCIES` fact: the change uses
  the package, it is the maintained package of that name, and the lockfile
  pins it. An install step uses the lockfile and fails on drift. Nothing
  downloaded runs unverified (`curl | sh`). A base image has an exact tag or
  a digest. A CI job has the least permissions that work, and no secret
  enters a build argument or an image layer.
- **Data exposure** — for each new field of personal or customer data that
  the change stores, logs, returns or sends to a third party: the feature
  needs it, the response holds only what this caller may see, and the data
  has the retention or delete path the repository gives its neighbours. A
  cache key holds the tenant and the principal (`ASD 8`).
- **Fail closed** — when the check itself fails (the lookup errors, the
  verifier throws, the configuration is absent, the limiter's store is down)
  the request is refused. Flag a `catch` that continues, a check skipped
  when its secret is unset, a default role.

**Every security CR must state, or it is a note and not a CR:**

1. The location, at `path:line`.
2. The concrete misuse: who (one of the callers above), the input they send,
   where it enters, and what it reaches. "Could be abused" is not a misuse.
3. The change, and the boundary it restores.

A concrete misuse is a **blocking** CR with the standard cited (`STANDARDS`
holds the secure-coding rules; `PACKS` the technology's own).

**A security CR changes behaviour only for the misuse it names.** `Behaviour
held fixed` says what every legitimate caller still gets, and why the change
cannot move it. Where `CONTRACT` states the promise the code breaks and you
can give the input, file a `DEFECT-n`: the orchestrator proves it with a
failing test first. Where the fix changes what a legitimate caller gets, or
`CONTRACT` promises the unsafe behaviour, file no CR: write a contract
objection in your notes and one line `NOTICED: <path:line> — security — <the
misuse>`. That line holds the pull request until the owner rules.

**Answer every trigger on the record.** Your answer for this set (`code.md`,
"Answer every set") holds one clause for each category `SECURITY-TRIGGERS`
names: `<category>: <what you checked> — clean | CR-n | DEFECT-n | NOTICED`.
A trigger without its clause was not reviewed.

Material means a caller named above gets, changes or uses up something the
contract does not give them, through an input they can send: an access or
security problem, or a defect of the bar. Defence in depth on a path that already holds its
boundary, and a hardening with no misuse, are notes.

**Measured facts.** `CONTEXT_MAP` lists, tagged `security`: the suppressions
and ignore entries this change added, and the dependencies it added with
whether the code uses each. A fact is a place to look, never a finding.
