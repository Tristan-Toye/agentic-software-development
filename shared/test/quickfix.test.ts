// The /quick-fix record's read side (shared/questions/quickfix.ts).
import { mkdtempSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { quickFixesOf } from "../questions/quickfix.ts"

const fails: string[] = []
const check = (name: string, ok: boolean) => { console.log((ok ? "PASS " : "FAIL ") + "quickfix: " + name); if (!ok) fails.push(name) }

const dir = mkdtempSync(join(tmpdir(), "quickfix-"))
check("no file is an empty list", quickFixesOf("a", 20, dir).length === 0)
const l1 = JSON.stringify({ at: "2026-12-01T10:00:00Z", branch: "fix/a", pr: "u1", base: "main", ticket: "ENG-1", cause: "c1", files: 2, summary: "" })
const l2 = JSON.stringify({ at: "2026-12-02T10:00:00Z", branch: "fix/b", pr: "u2", cause: "c2" })
writeFileSync(join(dir, "a.jsonl"), [l1, "{broken", l2, ""].join("\n"))
const r = quickFixesOf("a", 20, dir)
check("newest first, the broken line skipped", r.length === 2 && r[0].branch === "fix/b" && r[1].branch === "fix/a")
check("missing fields default", r[0].ticket === "" && r[0].files === 0 && r[1].files === 2)
check("limit keeps the newest", quickFixesOf("a", 1, dir)[0].branch === "fix/b")
check("a path-like repo name is refused", quickFixesOf("../a", 20, dir).length === 0)
if (fails.length) { console.log(`${fails.length} failed`); process.exit(1) }
