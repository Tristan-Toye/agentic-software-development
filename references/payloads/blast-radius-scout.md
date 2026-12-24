### blast-radius-scout

One spawn per review shard, past the gate (`phase-2`, "The gate table"). The
file list is the shard's; the scout returns the direct callers only.

```
WORKTREE_DIR: /abs/path/repo-W-014
BASELINE: 3f2611f
HEAD: e09ab77
SHARD_FILE: /abs/path/repo-W-014/.agent-staging/reviews/shards.json
SHARD: 2
HINT: |
  FlushQueue.flush and its drain loop — the orchestrator's prior belief,
  checked first, overridden by what the code actually shows
```

After a merge (`phase-9`, step 1): `SHARD_FILE` is the delta's
`.incoming.json`, `SHARD` one of its entries, `BASELINE` the `base` and `HEAD`
the second of the `parents` in the delta file, `HINT: none`.
