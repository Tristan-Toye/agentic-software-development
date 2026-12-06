---
pack: durable-workflows
summary: Durable step functions: replay safety, idempotent steps, payloads, batches, waits and versioning.
detect:
  - package.json :: "(inngest|@temporalio/[\w-]+|@restatedev/[\w-]+|@trigger\.dev/[\w-]+|durable-functions|@upstash/workflow|@dbos-inc/[\w-]+|@hatchet-dev/[\w-]+)"\s*:
  - pyproject.toml :: (^|["'\s,\[])(temporalio|inngest|restate[-_]sdk|azure-functions-durable|dbos|hatchet-sdk)\b
  - requirements*.txt :: (?im)^\s*(temporalio|inngest|restate[-_]sdk|azure-functions-durable|dbos|hatchet-sdk)\b
  - Cargo.toml :: (?m)^\s*(temporal-sdk|temporal-sdk-core|restate-sdk|inngest)\s*=
  - go.mod :: (go\.temporal\.io/sdk|github\.com/inngest/inngestgo|github\.com/restatedev/sdk-go|github\.com/hatchet-dev/hatchet)
  - *.csproj :: Include="(Temporalio|Microsoft\.Azure\.WebJobs\.Extensions\.DurableTask|Microsoft\.Azure\.Functions\.Worker\.Extensions\.DurableTask|Microsoft\.DurableTask[\w.]*|Inngest)"
  - Directory.Packages.props :: Include="(Temporalio|Microsoft\.Azure\.WebJobs\.Extensions\.DurableTask|Microsoft\.Azure\.Functions\.Worker\.Extensions\.DurableTask|Microsoft\.DurableTask[\w.]*)"
  - pom.xml :: (io\.temporal|dev\.restate)
  - build.gradle* :: (io\.temporal|dev\.restate)
diff:
  - "**/workflows/**"
  - "**/workflow/**"
  - "**/functions/**"
  - "**/activities/**"
  - "**/jobs/**"
  - "**/inngest/**"
  - "**/temporal/**"
  - "**/trigger/**"
roles: [implementer, plan, unit-test-author, integration-test-author, reviewer:architecture, reviewer:correctness]
---

# Durable workflows

- **DURABLE 1.** The engine runs the function body again on every replay. Code outside a step is deterministic: it does not read the clock, a random value, a new id, the network or the database.
- **DURABLE 2.** Get each non-deterministic value inside a step, so the engine records it and the replay reads the recorded value.
- **DURABLE 3.** Do every side effect inside a step: writes, external calls, messages and notifications. A side effect outside a step runs again on each replay.
- **DURABLE 4.** A step can run more than once, for example after a timeout when its effect already happened. Make each step idempotent: use an upsert, a unique constraint or an idempotency key from the run id and the step id.
- **DURABLE 5.** Put in its own step each slow call, each external side effect that is not idempotent, and each time-budgeted slice of a batch. Group cheap reads with the step that uses them: each step costs a round trip and a history entry.
- **DURABLE 6.** Give each step a stable, unique id. Do not build it from the clock or from a position in a list that can change between replays.
- **DURABLE 7.** Runs that started on the old code replay on the new code. A change that adds, removes, renames or reorders steps uses the engine's versioning, or keeps the old path until the old runs end.
- **DURABLE 8.** Events and step results carry ids, cursors and short status values. Store large data (documents, transcripts, pages) inside the step, and load it again by reference. Engines limit payload and history size.
- **DURABLE 9.** Process a batch as several items per step, within a wall-clock budget below the step timeout. Store the cursor durably after each page, and resume from the stored cursor on retry.
- **DURABLE 10.** Do not make one step per item for a large set, because the history grows without a limit. Do not process the full set in one step, because the step times out.
- **DURABLE 11.** Use the engine's event deduplication key for duplicate events, and a concurrency key to serialise work on one entity. Do not build a lock by hand for this.
- **DURABLE 12.** A wait for an event has a timeout. After each wake, read the durable state again, because the event can be late, lost or stale.
- **DURABLE 13.** Use cancel-on-event to end a long-lived waiter when its work finishes early, so it does not wake and use resources.
- **DURABLE 14.** Mark a permanent failure as not retriable, so it does not retry until the limit. A failure handler makes the final failure visible: a status, a log line or an alert.
- **DURABLE 15.** A scheduled run is safe when the previous run is still active or did not run. Limit its concurrency to one, and make it idempotent. Put periodic repair sweeps in one scheduled function.
- **DURABLE 16.** Prefer a push event from the source system to a frequent poll.
- **DURABLE 17.** Register functions against the exact deployment, not against an alias. An alias can point to the previous build during a promotion.
- **DURABLE 18.** Do not claim that a run, an environment or an archive is in a state from an empty list. An empty result can mean that the key cannot see it.
- **DURABLE 19.** Test a function with the engine's test runner or a step mock that replays it. Run each step's effect twice in a test to prove that it is idempotent.
