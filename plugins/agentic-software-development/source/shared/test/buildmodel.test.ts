import { expect, test } from "bun:test"
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { buildModelFile, buildModelViewsAsync, policyModels, refereeOn, setReferee } from "../questions/buildmodel.ts"

const fresh = (): string => join(mkdtempSync(join(tmpdir(), "asd-buildmodel-")), "build-model.json")

test("the switch is on when the file, the repository or the key is missing", () => {
  const f = fresh()
  expect(refereeOn("app", f)).toBe(true)
  expect(existsSync(f)).toBe(false)
  writeFileSync(f, JSON.stringify({ app: {}, lib: { referee: false } }))
  expect(refereeOn("app", f)).toBe(true)
  expect(refereeOn("other", f)).toBe(true)
  expect(refereeOn("lib", f)).toBe(false)
})

test("the entry `*` is the switch of a repository with no entry of its own", () => {
  const f = fresh()
  writeFileSync(f, JSON.stringify({ "*": { referee: false }, app: { referee: true } }))
  expect(refereeOn("other", f)).toBe(false)
  expect(refereeOn("app", f)).toBe(true)
})

test("a file that does not parse reads as on, and a write to it is refused", () => {
  const f = fresh()
  writeFileSync(f, "{not json")
  expect(refereeOn("app", f)).toBe(true)
  const r = setReferee("app", false, f)
  expect(r.ok).toBe(false)
  expect(r.error).toContain("is not valid JSON")
  expect(readFileSync(f, "utf8")).toBe("{not json")
})

test("a write changes the `referee` key of one repository and keeps every other entry and key", () => {
  const f = fresh()
  writeFileSync(f, JSON.stringify({ app: { note: "kept" }, lib: { referee: false } }))
  expect(setReferee("app", false, f)).toEqual({ ok: true, referee: false })
  expect(JSON.parse(readFileSync(f, "utf8"))).toEqual({ app: { note: "kept", referee: false }, lib: { referee: false } })
  expect(setReferee("app", true, f)).toEqual({ ok: true, referee: true })
  expect(refereeOn("app", f)).toBe(true)
  expect(refereeOn("lib", f)).toBe(false)
})

test("the views carry the switch and the two model ids of the model policy", async () => {
  const f = fresh()
  writeFileSync(f, JSON.stringify({ lib: { referee: false } }))
  const p = policyModels()
  // model_policy.py pins family aliases (`opus`), or an id (`claude-opus-5-5`).
  expect(p.judge).toMatch(/^(?:claude-|opus$|sonnet$|haiku$)/)
  expect(p.driver).toMatch(/^(?:claude-|opus$|sonnet$|haiku$)/)
  expect(p.driver).not.toBe(p.judge)
  expect(await buildModelViewsAsync(["app", "lib"], f)).toEqual([{ repo: "app", referee: true, ...p }, { repo: "lib", referee: false, ...p }])
  expect(policyModels('DEFAULT_MODEL = "a"\nREFEREED_MODEL = "b"\n')).toEqual({ judge: "a", driver: "b" })
})

test("ASD_BUILD_MODEL_FILE names the file", () => {
  const prev = process.env.ASD_BUILD_MODEL_FILE
  process.env.ASD_BUILD_MODEL_FILE = "/tmp/elsewhere.json"
  expect(buildModelFile()).toBe("/tmp/elsewhere.json")
  if (prev === undefined) delete process.env.ASD_BUILD_MODEL_FILE
  else process.env.ASD_BUILD_MODEL_FILE = prev
})
