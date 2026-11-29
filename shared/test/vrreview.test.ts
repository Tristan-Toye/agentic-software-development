// VR-04: verdicts per element (review.json), the batch answer, the run-detail `diagrams` field, and the VR-06 banner and
// repo view on the dashboard. Run: bun test shared/test/vrreview.test.ts
import { afterAll, describe, expect, test } from "bun:test"
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { approveAll, buildAnswer, diagramsOf, dossierIntent, isReviewQuestion, MAX_ANSWER, MAX_COMMENT, readReview, reviewOptions, reviewState, setVerdict, ReviewError } from "../questions/vrreview.ts"
import { questionBlocks } from "../questions/slack.ts"
import { parseQuestion } from "../questions/store.ts"
import { PAGE } from "../questions/page.ts"
import { archStems, collapsedView, graphHash, viewFile, visualReview } from "../questions/vrlayout.ts"

const FIX = join(import.meta.dir, "..", "..", "references", "visual-review", "fixtures")
const load = (n: string) => JSON.parse(readFileSync(join(FIX, n), "utf8"))
/** The sequence of the fixture dossier (an auto draft built from w145-l1): the mandatory part, and the review's second diagram. L1 is no review view. */
const SEQ = "seqpreview:seq-auto-w145", SEQ_FILE = join("seq-preview", "seq-auto-w145.json")
const dirWith = (): string => {
  const d = mkdtempSync(join(tmpdir(), "vrr-"))
  for (const v of ["l0", "l1", "l2"]) cpSync(join(FIX, `w145-${v}.json`), join(d, `${v}.json`))
  mkdirSync(join(d, "seq-preview"))
  cpSync(join(FIX, "w145-seq.json"), join(d, SEQ_FILE))
  return d
}
const nodes = (v: string): string[] => load(`w145-${v === SEQ ? "seq" : v.toLowerCase()}.json`).nodes.map((n: any) => n.id)
const fails = (f: () => unknown): ReviewError => { try { f() } catch (e) { return e as ReviewError } throw new Error("did not throw") }

describe("setVerdict and review.json", () => {
  test("a valid verdict is written with its anchor {diagram, element, graph_hash} and counted", () => {
    const d = dirWith(), id = nodes("seq")[0]
    const r = setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "ok" })
    const file = JSON.parse(readFileSync(join(d, "review.json"), "utf8"))
    expect(file.schema_version).toBe("1.0.0")
    expect(file.dossier).toBe("W-145")
    expect(file.lines).toHaveLength(1)
    expect(file.lines[0].anchor).toEqual({ diagram: SEQ, element: id, graph_hash: reviewState(d, "W-145").hashes[SEQ] })
    expect(file.lines[0].anchor.graph_hash).toMatch(/^[0-9a-f]{64}$/)
    expect(r.followup).toBeNull()
    expect(r.state.summary.checked).toBe(1)
    expect(r.state.summary.total).toBe(nodes("l0").length + nodes("seq").length + nodes("l2").length)
    expect(r.state.summary.text).toBe(`1 of ${r.state.summary.total} elements checked`)
  })
  test("a new verdict on the same element replaces the line; unset clears it", () => {
    const d = dirWith(), id = nodes("l2")[0]
    setVerdict(d, "W-145", { diagram: "L2", element: id, verdict: "ok" })
    setVerdict(d, "W-145", { diagram: "L2", element: id, verdict: "change", comment: "split it" })
    const rv = readReview(d, "W-145")!
    expect(rv.lines).toHaveLength(1)
    expect(rv.lines[0].verdict).toBe("change")
    expect(setVerdict(d, "W-145", { diagram: "L2", element: id, verdict: "unset" }).state.summary.checked).toBe(0)
  })
  test("an unknown element, diagram, verdict or a non-text comment is refused", () => {
    const d = dirWith()
    expect(fails(() => setVerdict(d, "W-145", { diagram: SEQ, element: "nope", verdict: "ok" })).status).toBe(400)
    expect(fails(() => setVerdict(d, "W-145", { diagram: SEQ, element: nodes("l2")[0], verdict: "ok" })).message).toMatch(/unknown element/)
    expect(fails(() => setVerdict(d, "W-145", { diagram: "L9", element: "x", verdict: "ok" })).status).toBe(400)
    expect(fails(() => setVerdict(d, "W-145", { diagram: SEQ, element: nodes("seq")[0], verdict: "approve" })).status).toBe(400)
    expect(fails(() => setVerdict(d, "W-145", { diagram: SEQ, element: nodes("seq")[0], verdict: "ok", comment: 5 })).status).toBe(400)
    expect(existsSync(join(d, "review.json"))).toBe(false)
  })
  test("an oversize comment or element id is refused (413 / 400)", () => {
    const d = dirWith()
    expect(fails(() => setVerdict(d, "W-145", { diagram: SEQ, element: nodes("seq")[0], verdict: "change", comment: "x".repeat(MAX_COMMENT + 1) })).status).toBe(413)
    expect(fails(() => setVerdict(d, "W-145", { diagram: SEQ, element: "e".repeat(201), verdict: "ok" })).status).toBe(400)
  })
  test("a Question with a comment asks for a follow-up with the anchor, once", () => {
    const d = dirWith(), id = nodes("seq")[1]
    const a = setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "question", comment: "why here?" })
    expect(a.followup?.anchor.element).toBe(id)
    expect(a.followup?.text).toBe("why here?")
    expect(setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "question", comment: "why here?" }).followup).toBeNull()
    expect(setVerdict(d, "W-145", { diagram: SEQ, element: nodes("seq")[2], verdict: "question" }).followup).toBeNull()
  })
  test("a review.json of another shape is ignored, not fatal", () => {
    const d = dirWith()
    writeFileSync(join(d, "review.json"), JSON.stringify({ anything: ["goes"] }))
    expect(reviewState(d, "W-145").summary.checked).toBe(0)
    // The file exists but is unusable: a write would lose it, so it is refused (409) and the file stays as it was.
    expect(() => setVerdict(d, "W-145", { diagram: "L0", element: nodes("l0")[0], verdict: "ok" })).toThrow(/not overwritten/)
    try { setVerdict(d, "W-145", { diagram: "L0", element: nodes("l0")[0], verdict: "ok" }) } catch (e) { expect((e as ReviewError).status).toBe(409) }
    expect(readFileSync(join(d, "review.json"), "utf8")).toBe(JSON.stringify({ anything: ["goes"] }))
  })
  test("an unparseable or oversize review.json is refused, a missing one is created", () => {
    const d = dirWith()
    writeFileSync(join(d, "review.json"), "{not json")
    expect(() => setVerdict(d, "W-145", { diagram: "L0", element: nodes("l0")[0], verdict: "ok" })).toThrow(ReviewError)
    expect(readFileSync(join(d, "review.json"), "utf8")).toBe("{not json")
    writeFileSync(join(d, "review.json"), " ".repeat(600 * 1024))
    expect(() => setVerdict(d, "W-145", { diagram: "L0", element: nodes("l0")[0], verdict: "ok" })).toThrow(/larger than/)
    rmSync(join(d, "review.json"))
    expect(setVerdict(d, "W-145", { diagram: "L0", element: nodes("l0")[0], verdict: "ok" }).state.summary.checked).toBe(1)
  })
  test("a verdict carries the hash the owner saw: a different hash is refused with 409, the right one is stamped", () => {
    const d = dirWith(), id = nodes("l0")[0]
    const seen = reviewState(d, "W-145").hashes.L0!
    let err: any
    try { setVerdict(d, "W-145", { diagram: "L0", element: id, verdict: "ok", graph_hash: "0".repeat(64) }) } catch (e) { err = e }
    expect(err).toBeInstanceOf(ReviewError)
    expect(err.status).toBe(409)
    expect(err.message).toMatch(/changed since you opened it/)
    expect(reviewState(d, "W-145").summary.checked).toBe(0)
    const st = setVerdict(d, "W-145", { diagram: "L0", element: id, verdict: "ok", graph_hash: seen }).state
    expect(st.lines[0].anchor.graph_hash).toBe(seen)
    // clearing never needs the hash to match
    expect(setVerdict(d, "W-145", { diagram: "L0", element: id, verdict: "unset", graph_hash: "x" }).state.summary.checked).toBe(0)
  })
})

describe("outdated and gone anchors", () => {
  test("a verdict on an older graph shows as outdated and is not counted as checked", () => {
    const d = dirWith(), id = nodes("seq")[0]
    setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "ok" })
    expect(reviewState(d, "W-145").lines[0].state).toBe("current")
    const g = load("w145-seq.json"); g.title = "regenerated"
    writeFileSync(join(d, SEQ_FILE), JSON.stringify(g))
    const st = reviewState(d, "W-145")
    expect(st.lines[0].state).toBe("outdated")
    expect(st.summary.checked).toBe(0)
    expect(st.summary.outdated).toBe(1)
    expect(st.summary.text).toContain("1 outdated")
    // saving it again confirms it on the new graph
    expect(setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "ok" }).state.lines[0].state).toBe("current")
  })
  test("a comment on an element the new graph no longer has stays in the file and shows as gone (S7, VC-08)", () => {
    const d = dirWith(), id = nodes("seq")[1]
    setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "change", comment: "keep this note" })
    const g = load("w145-seq.json"); g.nodes = g.nodes.filter((n: any) => n.id !== id); g.edges = g.edges.filter((e: any) => e.source !== id && e.target !== id)
    writeFileSync(join(d, SEQ_FILE), JSON.stringify(g))
    const st = reviewState(d, "W-145")
    expect(st.lines[0].state).toBe("gone")
    expect(st.lines[0].comment).toBe("keep this note")
    expect(st.summary.gone).toBe(1)
    expect(readReview(d, "W-145")!.lines).toHaveLength(1)
  })
  test("a gone line can be cleared with unset; a new verdict on a gone element is still refused", () => {
    const d = dirWith(), id = nodes("seq")[1]
    setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "change", comment: "old" })
    const g = load("w145-seq.json"); g.nodes = g.nodes.filter((n: any) => n.id !== id); g.edges = g.edges.filter((e: any) => e.source !== id && e.target !== id)
    writeFileSync(join(d, SEQ_FILE), JSON.stringify(g))
    expect(fails(() => setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "ok" })).status).toBe(400)
    const r = setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "unset" })
    expect(r.state.lines).toHaveLength(0)
    expect(r.state.summary.gone).toBe(0)
  })
  test("element ids stay the same across a regeneration, so the comment stays attached (S6, VC-05)", () => {
    const d = dirWith(), id = nodes("l2")[0]
    setVerdict(d, "W-145", { diagram: "L2", element: id, verdict: "change", comment: "c" })
    const g = load("w145-l2.json"); g.nodes.find((n: any) => n.id === id).label += " (renamed)"
    writeFileSync(join(d, "l2.json"), JSON.stringify(g))
    const l = reviewState(d, "W-145").lines[0]
    expect(l.anchor.element).toBe(id)
    expect(l.state).toBe("outdated")
  })
})

describe("answer text", () => {
  const okAll = (d: string) => { for (const v of ["L0", SEQ, "L2"]) for (const id of nodes(v)) setVerdict(d, "W-145", { diagram: v, element: id, verdict: "ok" }) }
  test("every element OK gives A, approved", () => {
    const d = dirWith(); okAll(d)
    const a = buildAnswer(reviewState(d, "W-145"), "W-145")
    expect(a.option).toBe("A")
    expect(a.text).toMatch(/approved/)
    expect(a.text).not.toMatch(/changes requested/)
  })
  test("all OK but one diagram file unreadable (mid-write) is B, never approved, and names the file", () => {
    const d = dirWith(); okAll(d)
    writeFileSync(join(d, "l2.json"), "{\"nodes\": [")
    const st = reviewState(d, "W-145")
    expect(st.broken).toEqual(["L2"])
    const a = buildAnswer(st, "W-145")
    expect(a.option).toBe("B")
    expect(a.text).toMatch(/unreadable diagram file \(not reviewed\): L2/)
  })
  test("anything else gives B, changes requested, with element ids, comments, and what is unchecked", () => {
    const d = dirWith(); okAll(d)
    const c = nodes("seq")[0], r = nodes("l2")[0], q = nodes("l0")[0]
    setVerdict(d, "W-145", { diagram: SEQ, element: c, verdict: "change", comment: "use a queue" })
    setVerdict(d, "W-145", { diagram: "L2", element: r, verdict: "remove" })
    setVerdict(d, "W-145", { diagram: "L0", element: q, verdict: "question", comment: "is this in scope?" })
    setVerdict(d, "W-145", { diagram: "L2", element: nodes("l2")[1], verdict: "unset" })
    const a = buildAnswer(reviewState(d, "W-145"), "W-145")
    expect(a.option).toBe("B")
    expect(a.text).toMatch(/^W-145 visual review: changes requested\./)
    expect(a.text).toContain(`- change ${SEQ} ${c}: use a queue`)
    expect(a.text).toContain(`- remove from scope L2 ${r}`)
    expect(a.text).toContain(`- question L0 ${q}: is this in scope?`)
    expect(a.text).toContain(`not yet looked at: L2 ${nodes("l2")[1]}`)
    expect(a.text).toContain("review.json")
    expect(a.text.length).toBeLessThanOrEqual(MAX_ANSWER)
  })
  test("no verdict at all is B, never approved; a long list is cut to fit the store line", () => {
    const d = dirWith()
    expect(buildAnswer(reviewState(d, "W-145"), "W-145").option).toBe("B")
    for (const v of ["L0", SEQ, "L2"]) for (const id of nodes(v)) setVerdict(d, "W-145", { diagram: v, element: id, verdict: "change", comment: "x".repeat(900) })
    const a = buildAnswer(reviewState(d, "W-145"), "W-145")
    expect(a.text.length).toBeLessThanOrEqual(MAX_ANSWER)
    expect(a.text).toContain("cut")
  })
  test("the option keys come from the labels the Phase 3 step sets, and the question has 2 options, labelled Approved and Changes requested (VC-07 is waived by owner decision 2026-11-13)", () => {
    const opts = [{ key: "A", label: "Approved" }, { key: "B", label: "Changes requested" }]
    expect(reviewOptions(opts)).toEqual({ A: "A", B: "B" })
    expect(reviewOptions([{ key: "A", label: "Yes" }, { key: "B", label: "No" }])).toBeNull()
    const ph = ["phase-3.md", "phase-3-conditional.md"].map((f) => readFileSync(join(import.meta.dir, "..", "..", "references", "work-on", f), "utf8")).join("\n")
    expect(ph).toContain("`A|Approved|fan-out starts`")
    expect(ph).toContain("`B|Changes requested|back to the contract`")
    expect(ph).toContain("review.json")
    expect(ph).toContain("--topic visual-review")
  })
  test("the marker is required: labels alone are not the visual-review question; the labels stay a secondary guard", () => {
    const opts = [{ key: "A", label: "Approved" }, { key: "B", label: "Changes requested" }]
    expect(isReviewQuestion({ topic: "visual-review", qkind: "product", options: opts })).toBe(true)
    expect(isReviewQuestion({ qkind: "product", options: opts })).toBe(false)
    expect(isReviewQuestion({ topic: "", qkind: "product", options: opts })).toBe(false)
    expect(isReviewQuestion({ topic: "visual-review", qkind: "product", options: [{ key: "A", label: "Keep" }, { key: "B", label: "Rename" }] })).toBe(false)
    expect(isReviewQuestion({ topic: "visual-review", qkind: "design", options: opts })).toBe(false)
    const line = (extra: object) => JSON.stringify({ ts: "1", from: "agent", kind: "question", text: "t", qkind: "product", repo: "r", dossier: "W-1", options: opts, ...extra })
    expect(parseQuestion("r.W-1.Q1", line({ topic: "visual-review" }))!.topic).toBe("visual-review")
    expect(parseQuestion("r.W-1.Q1", line({}))!.topic).toBe("")
  })
})

describe("the Intent tab", () => {
  test("intent.md with the dossier's title; none without intent.md; an empty or oversize file is none", () => {
    const root = mkdtempSync(join(tmpdir(), "vrr-int-"))
    const dir = join(root, ".discovery", "visual-review", "W-145")
    mkdirSync(dir, { recursive: true }); mkdirSync(join(root, ".discovery", "dossiers"), { recursive: true })
    writeFileSync(join(root, ".discovery", "dossiers", "W-145-a-thing.md"), "---\nid: W-145\ntitle: \"Do the thing\"\nstatus: building\n---\n## Approach\nX.\n")
    expect(dossierIntent(root, dir, "W-145")).toBeNull()
    writeFileSync(join(dir, "intent.md"), "  \n")
    expect(dossierIntent(root, dir, "W-145")).toBeNull()
    writeFileSync(join(dir, "intent.md"), "The change makes X faster.\n- callers unchanged\n")
    expect(dossierIntent(root, dir, "W-145")).toEqual({ title: "Do the thing", text: "The change makes X faster.\n- callers unchanged", file: "intent.md" })
    writeFileSync(join(dir, "intent.md"), "x".repeat(20000))
    expect(dossierIntent(root, dir, "W-145")).toBeNull()
    rmSync(join(root, ".discovery", "dossiers"), { recursive: true }); writeFileSync(join(dir, "intent.md"), "Short.")
    expect(dossierIntent(root, dir, "W-145")!.title).toBe("")
    rmSync(root, { recursive: true, force: true })
  })
})

describe("approve all (one click)", () => {
  const total = () => nodes("l0").length + nodes("seq").length + nodes("l2").length
  test("every element of every diagram becomes OK in one write, and the answer is A", () => {
    const d = dirWith()
    const st = approveAll(d, "W-145")
    expect(st.summary.ok).toBe(total())
    expect(st.summary.unchecked).toBe(0)
    expect(buildAnswer(st, "W-145").option).toBe("A")
    expect(JSON.parse(readFileSync(join(d, "review.json"), "utf8")).lines).toHaveLength(total())
  })
  test("an OK already given keeps its comment; an outdated verdict is replaced; a gone line is kept", () => {
    const d = dirWith(), id = nodes("seq")[0]
    setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "ok", comment: "nice" })
    const f = JSON.parse(readFileSync(join(d, "review.json"), "utf8"))
    f.lines.push({ anchor: { diagram: "L2", element: nodes("l2")[0], graph_hash: "0".repeat(64) }, verdict: "change", comment: "old", ts: "t" })
    f.lines.push({ anchor: { diagram: "L2", element: "no-such-node", graph_hash: "0".repeat(64) }, verdict: "change", comment: "gone one", ts: "t" })
    writeFileSync(join(d, "review.json"), JSON.stringify(f))
    const st = approveAll(d, "W-145")
    expect(st.summary.ok).toBe(total())
    expect(st.lines.find((l) => l.anchor.element === id)!.comment).toBe("nice")
    expect(st.lines.filter((l) => l.state === "gone").map((l) => l.comment)).toEqual(["gone one"])
    expect(st.lines.some((l) => l.state === "outdated")).toBe(false)
  })
  test("refused, writing nothing, while an element is flagged, a file is unreadable, or the shown hash is stale", () => {
    const d = dirWith()
    setVerdict(d, "W-145", { diagram: "L2", element: nodes("l2")[0], verdict: "question", comment: "why?" })
    const before = readFileSync(join(d, "review.json"), "utf8")
    const e = fails(() => approveAll(d, "W-145"))
    expect(e.status).toBe(409)
    expect(e.message).toContain("marked question")
    expect(readFileSync(join(d, "review.json"), "utf8")).toBe(before)
    const d2 = dirWith()
    expect(fails(() => approveAll(d2, "W-145", { [SEQ]: "f".repeat(64) })).status).toBe(409)
    expect(existsSync(join(d2, "review.json"))).toBe(false)
    writeFileSync(join(d2, "l2.json"), "{not json")
    expect(fails(() => approveAll(d2, "W-145")).message).toContain("unreadable")
    expect(fails(() => approveAll(mkdtempSync(join(tmpdir(), "vrr-")), "W-145")).status).toBe(404)
  })
})

describe("diagramsOf (run detail)", () => {
  test("paths of l0/l1/l2 and the review counts; null without a visual review", () => {
    const root = mkdtempSync(join(tmpdir(), "vrr-root-"))
    expect(diagramsOf(root, "W-145")).toBeNull()
    const dir = join(root, ".discovery", "visual-review", "W-145")
    mkdirSync(dir, { recursive: true })
    cpSync(join(FIX, "w145-l0.json"), join(dir, "l0.json"))
    setVerdict(dir, "W-145", { diagram: "L0", element: nodes("l0")[0], verdict: "ok" })
    const d = diagramsOf(root, "W-145")!
    expect(d.l0).toBe(".discovery/visual-review/W-145/l0.json")
    expect(d.l1).toBeNull()
    expect(d.review.checked).toBe(1)
    expect(d.review.exists).toBe(true)
  })
})

describe("Slack gets the question text only", () => {
  const q = (answer: any) => parseQuestion("r.W-145.Q1", [
    JSON.stringify({ ts: "1", from: "agent", kind: "question", text: "Does this picture match what the feature should do?", qkind: "product", topic: "visual-review", repo: "r", dossier: "W-145", options: [{ key: "A", label: "Approved", consequence: "fan-out starts" }, { key: "B", label: "Changes requested", consequence: "back to the contract" }] }),
    JSON.stringify({ ts: "2", from: "owner", kind: "followup", text: "Element s1 (L1): why?", anchor: { diagram: SEQ, element: "s1" } }),
    JSON.stringify(answer)].join("\n"))!
  test("the question blocks have no verdicts, and an answered review shows the option only", () => {
    const open = parseQuestion("r.W-145.Q1", JSON.stringify({ ts: "1", from: "agent", kind: "question", text: "Does this picture match what the feature should do?", qkind: "product", topic: "visual-review", repo: "r", dossier: "W-145", options: [{ key: "A", label: "Approved" }, { key: "B", label: "Changes requested" }] }))!
    expect(JSON.stringify(questionBlocks(open, 7317))).toContain("Does this picture match")
    // The canvas is on the dossier page: the Slack link goes there, not to the question list.
    expect(JSON.stringify(questionBlocks(open, 7317))).toContain("http://127.0.0.1:7317/repo/r/W-145|open the diagrams")
    const ans = q({ ts: "3", from: "owner", kind: "answer", option: "B", text: "changes requested\n- change L1 s2: secret comment", review: true })
    expect(ans.state).toBe("answered")
    const blocks = JSON.stringify(questionBlocks(ans, 7317, true))
    expect(blocks).toContain("Answered (B)")
    expect(blocks).not.toContain("secret comment")
    // an ordinary answer is still echoed, as before
    expect(JSON.stringify(questionBlocks(q({ ts: "3", from: "owner", kind: "answer", option: "A", text: "plain" }), 7317, true))).toContain("plain")
  })
})

// ---------------------------------------------------------------------------------------------------- the server
describe("the dashboard routes", () => {
  const root = mkdtempSync(join(tmpdir(), "vrr-srv-"))
  const repo = join(root, "repoV"), bare = join(root, "repoN")
  for (const r of [repo, bare]) mkdirSync(join(r, ".discovery", "dossiers"), { recursive: true })
  for (const id of ["W-145", "W-146"]) writeFileSync(join(repo, ".discovery", "dossiers", id + ".md"), `---\nid: ${id}\ntitle: T ${id}\nstatus: ready\n---\nbody\n`)
  writeFileSync(join(bare, ".discovery", "dossiers", "N-1.md"), "---\nid: N-1\ntitle: T N-1\nstatus: ready\n---\nbody\n")
  const vdir = join(repo, ".discovery", "visual-review", "W-145")
  mkdirSync(vdir, { recursive: true })
  for (const v of ["l0", "l1", "l2"]) cpSync(join(FIX, `w145-${v}.json`), join(vdir, `${v}.json`))
  mkdirSync(join(vdir, "seq-preview")); cpSync(join(FIX, "w145-seq.json"), join(vdir, SEQ_FILE))
  // the committed map and diagrams of repoV; the fake vr_map reports two stale elements and logs each call
  mkdirSync(join(repo, "docs", "architecture"), { recursive: true })
  const mapFile = join(repo, "docs", "architecture", "product-map.json")
  cpSync(join(FIX, "w145-l0.json"), mapFile)
  writeFileSync(join(repo, "docs", "architecture", "c4-context.md"), "# Context\n\n```mermaid\nflowchart LR\n  A --> B\n```\n")
  const cdir = mkdtempSync(join(tmpdir(), "vrr-x-"))
  const log = join(cdir, "fake-vr-map.log")
  const fake = join(cdir, "fake_vr_map.py")
  writeFileSync(fake, `import json, os, sys
open(${JSON.stringify(log)}, "a").write(sys.argv[1] + " " + sys.argv[2] + "\\n")
root = sys.argv[2]
if sys.argv[1] == "list":
    d = os.path.join(root, "docs", "architecture")
    out = []
    if os.path.exists(os.path.join(d, "product-map.json")):
        out.append({"path": "docs/architecture/product-map.json", "kind": "product-map", "view": "L0", "title": "Product map"})
    if os.path.exists(os.path.join(d, "c4-context.md")):
        out.append({"path": "docs/architecture/c4-context.md", "kind": "c4", "title": "Context"})
    has = any(e["kind"] == "product-map" for e in out)
    print(json.dumps({"dir": "docs/architecture", "diagrams": out, "has_map": has, "message": "" if has else "no committed product map yet in docs/architecture"}))
else:
    s = [{"id": "feature:H-01", "reasons": []}, {"id": "feature:H-04", "reasons": []}]
    print(json.dumps({"elements": 5, "stale": s, "cosmetic": [], "moved": [], "fresh": 3, "count": 2, "banner": "2 stale elements: feature:H-01, feature:H-04"}))
    sys.exit(1)
`)
  let proc: ReturnType<typeof Bun.spawn> | undefined
  let base = ""
  const qdir = join(cdir, "q")
  async function start(): Promise<void> {
    if (base) return
    mkdirSync(qdir, { recursive: true })
    const J = (o: any) => JSON.stringify(o)
    writeFileSync(join(qdir, "repoV.W-145.Q1.jsonl"), J({ ts: "2026-11-12T10:00:00Z", from: "agent", kind: "question", repo: "repoV", dossier: "W-145", root: repo, qkind: "product", topic: "visual-review", text: "Does this picture match what the feature should do?", recommendation: "A", blocks: "Phase 4 fan-out",
      options: [{ key: "A", label: "Approved", consequence: "fan-out starts" }, { key: "B", label: "Changes requested", consequence: "back to the contract" }] }) + "\n")
    writeFileSync(join(qdir, "repoV.W-145.Q2.jsonl"), J({ ts: "2026-11-12T10:01:00Z", from: "agent", kind: "question", repo: "repoV", dossier: "W-145", root: repo, qkind: "product", text: "Which name?", recommendation: "A", blocks: "naming",
      options: [{ key: "A", label: "Keep", consequence: "none" }, { key: "B", label: "Rename", consequence: "rename" }] }) + "\n")
    writeFileSync(join(qdir, "repoV.W-145.Q3.jsonl"), J({ ts: "2026-11-12T10:02:00Z", from: "agent", kind: "question", repo: "repoV", dossier: "W-145", root: repo, qkind: "product", text: "Labels but no marker", recommendation: "A", blocks: "x",
      options: [{ key: "A", label: "Approved", consequence: "x" }, { key: "B", label: "Changes requested", consequence: "y" }] }) + "\n")
    proc = Bun.spawn([process.execPath, "--no-install", join(import.meta.dir, "..", "questions", "server.ts")], {
      env: { ...process.env, ASD_QUESTIONS_DIR: qdir, ASD_QUESTIONS_PORT: "0", ASD_QUESTIONS_NO_NOTIFY: "1", ASD_DISK_WATCH: "0", ASD_LAG_WATCH: "0", ASD_QUESTIONS_NO_SLACK: "1", ASD_SLACK_USER: "", ASD_RUNS_ROOTS: repo + ":" + bare, ASD_OPEN_WORK_DIR: join(cdir, "ow"), ASD_RUNS_DIR: join(cdir, "runs"), ASD_CLAUDE_PROJECTS: join(cdir, "projects"), ASD_RUNS_NO_GH: "1", ASD_BLOCK_LOG: join(cdir, "blocks.jsonl"), ASD_CHAT_DIR: join(cdir, "chats"), ASD_DM_AGENT_FILE: join(cdir, "dm.json"), ASD_VR_MAP_BIN: fake },
      stdout: "pipe", stderr: "ignore",
    })
    const reader = (proc.stdout as ReadableStream).getReader()
    let out = ""
    while (!/listening http:\/\/127\.0\.0\.1:(\d+)/.test(out)) {
      const { value, done } = await reader.read()
      if (done) break
      out += new TextDecoder().decode(value)
    }
    base = out.match(/listening (http:\/\/127\.0\.0\.1:\d+)/)?.[1] ?? ""
  }
  afterAll(() => { proc?.kill() })
  const post = (body: unknown, headers: Record<string, string> = {}) => fetch(`${base}/api/visual-review/review`, { method: "POST", headers: { "content-type": "application/json", ...headers }, body: typeof body === "string" ? body : JSON.stringify(body) })
  const ok = { dossier: "W-145", repo: "repoV", diagram: SEQ, element: nodes("seq")[0], verdict: "ok" }
  const question = async () => (await (await fetch(`${base}/api/questions/repoV.W-145.Q1`)).json()) as any

  test("GET layout: the collapsed graph and its layout; bad names and views are refused", async () => {
    await start()
    const r = await fetch(`${base}/api/visual-review/layout?dossier=W-145&repo=repoV&view=L2&collapsed=g-protocol,nope`)
    expect(r.status).toBe(200)
    const j: any = await r.json()
    expect(j.collapsed).toEqual(["g-protocol"])
    expect(j.graph.nodes.find((n: any) => n.id === "g-protocol")).toMatchObject({ collapsed: true, members: 2 })
    expect(j.layout.boxes["g-protocol"]).toBeDefined()
    expect(j.layout.boxes["c-set"]).toBeUndefined()
    expect((await fetch(`${base}/api/visual-review/layout?dossier=W-145&repo=repoV&view=L9`)).status).toBe(400)
    expect((await fetch(`${base}/api/visual-review/layout?dossier=..%2Fx&view=L2`)).status).toBe(400)
    expect((await fetch(`${base}/api/visual-review/layout?dossier=NOPE&view=L2`)).status).toBe(404)
  })
  test("a sequence draft in arch/ is served with its arrows; only real draft files are, anything else is refused", async () => {
    await start()
    const ev = [{ tier: "inferred", note: "t" }]
    const draft = { schema_version: "1.0.0", view: "seq", title: "seq - new", meta: {}, lanes: [{ id: "lane:A", label: "A" }, { id: "lane:B", label: "B" }],
      nodes: [{ id: "s1", label: "call", kind: "message", status: "added", lane: "lane:A", order: 1, seq: { to: "lane:B", arrow: "->>" }, evidence: ev },
              { id: "s2", label: "reply", kind: "message", status: "added", lane: "lane:B", order: 2, seq: { to: "lane:A", arrow: "-->>" }, evidence: ev }],
      edges: [], flows: [{ id: "flow:x", label: "x", status: "added", after: ["s1", "s2"], evidence: ev }] }
    const arch = join(vdir, "arch")
    mkdirSync(arch, { recursive: true })
    try {
      writeFileSync(join(arch, "seq-new.json"), JSON.stringify(draft))
      writeFileSync(join(arch, "notes.txt"), "x")
      writeFileSync(join(repo, "outside.json"), JSON.stringify(draft))
      symlinkSync(join(repo, "outside.json"), join(arch, "seq-link.json"))
      const all: any = await (await fetch(`${base}/api/visual-review?dossier=W-145`)).json()
      expect(Object.keys(all.views)).toContain("arch:seq-new")
      expect(Object.keys(all.views)).not.toContain("arch:seq-link")
      expect(all.views["arch:seq-new"].layout.arrows.s1).toMatchObject({ from: "lane:A", to: "lane:B", kind: "call" })
      const r = await fetch(`${base}/api/visual-review/layout?dossier=W-145&repo=repoV&view=arch:seq-new`)
      expect(r.status).toBe(200)
      expect(((await r.json()) as any).layout.arrows.s2.kind).toBe("reply")
      for (const v of ["arch:seq-link", "arch:notes", "arch:..%2Foutside", "arch:missing", "arch:"]) expect((await fetch(`${base}/api/visual-review/layout?dossier=W-145&repo=repoV&view=${v}`)).status, v).toBe(400)
    } finally { rmSync(arch, { recursive: true, force: true }); rmSync(join(repo, "outside.json"), { force: true }) }
  })
  test("POST review: a valid verdict is saved under the run's repo root and the response counts it", async () => {
    await start()
    const r = await post(ok)
    expect(r.status).toBe(200)
    const j: any = await r.json()
    expect(j.review.summary.checked).toBe(1)
    const f = JSON.parse(readFileSync(join(vdir, "review.json"), "utf8"))
    expect(f.lines[0].anchor.diagram).toBe(SEQ)
    expect(f.lines[0].anchor.element).toBe(ok.element)
    const g: any = await (await fetch(`${base}/api/visual-review?dossier=W-145`)).json()
    expect(g.review.summary.checked).toBe(1)
    expect(g.hasReview).toBe(true)
  })
  test("POST review: unknown element 400, oversize 413, bad JSON 400, bad origin 403, GET 405", async () => {
    await start()
    expect((await post({ ...ok, element: "ghost" })).status).toBe(400)
    expect((await post({ ...ok, comment: "x".repeat(2000) })).status).toBe(413)
    expect((await post("y".repeat(9000))).status).toBe(413)
    expect((await post("{ nope")).status).toBe(400)
    expect((await post(ok, { origin: "http://evil.example" })).status).toBe(403)
    expect((await fetch(`${base}/api/visual-review/review`)).status).toBe(405)
  })
  test("POST review: no path traversal from the dossier id or the repo", async () => {
    await start()
    for (const dossier of ["../W-145", "..", ".", "W-145/../W-146", "..%2f..", "a b", ""]) expect((await post({ ...ok, dossier })).status, dossier).toBe(400)
    expect((await post({ ...ok, repo: "../repoV" })).status).toBe(400)
    expect((await post({ ...ok, dossier: "W-999" })).status).toBe(404)
    expect((await post({ ...ok, dossier: "W-146" })).status).toBe(404)
    expect(existsSync(join(repo, ".discovery", "visual-review", "W-146"))).toBe(false)
  })
  test("a Question verdict stores a follow-up with the anchor and the question stays open (S2, VC-01, VC-04)", async () => {
    await start()
    const el = nodes("seq")[1]
    const r = await post({ ...ok, element: el, verdict: "question", comment: "why a queue here?" })
    expect(((await r.json()) as any).followup).toBe(true)
    const q = await question()
    expect(q.state).toBe("open")
    const l = q.lines.find((x: any) => x.kind === "followup")
    expect(l.anchor).toEqual({ diagram: SEQ, element: el, graph_hash: expect.stringMatching(/^[0-9a-f]{64}$/) })
    expect(l.text).toContain("why a queue here?")
  })
  test("POST feedback: asset notes and viewed marks are saved to review.json, a Question reaches the agent as a follow-up, origin and bad anchors are refused, and the run detail carries them", async () => {
    await start()
    const fb = (body: unknown, headers: Record<string, string> = {}) => fetch(`${base}/api/visual-review/feedback`, { method: "POST", headers: { "content-type": "application/json", ...headers }, body: JSON.stringify(body) })
    expect((await fb({ dossier: "W-145", repo: "repoV", viewed_add: ["summary"] }, { origin: "http://evil.example" })).status).toBe(403)
    expect((await fetch(`${base}/api/visual-review/feedback`)).status).toBe(405)
    expect((await fb({ dossier: "W-145", repo: "repoV", notes: [{ anchor: "L1:x", verdict: "ok" }] })).status).toBe(400)
    expect((await fb({ dossier: "NOPE", repo: "repoV", viewed_add: ["summary"] })).status).toBe(404)
    const r = await fb({ dossier: "W-145", repo: "repoV", notes: [{ anchor: "doc:problem", verdict: "question", comment: "why this?", blocking: true }], viewed_add: ["summary", "doc:problem"] })
    expect(r.status).toBe(200)
    const j: any = await r.json()
    expect(j.followups).toBe(1)
    expect(j.review.notes[0]).toMatchObject({ anchor: "doc:problem", verdict: "question", blocking: true })
    expect(j.review.viewed).toEqual(["summary", "doc:problem"])
    const f = JSON.parse(readFileSync(join(vdir, "review.json"), "utf8"))
    expect(f.notes).toHaveLength(1)
    expect(f.viewed).toEqual(["summary", "doc:problem"])
    const fl = (await question()).lines.filter((x: any) => x.kind === "followup" && x.anchor.diagram === "doc")
    expect(fl).toHaveLength(1)
    expect(fl[0].text).toContain("Blocking question on doc:problem: why this?")
    // the shared fixture is left as it was: clear the note and the marks
    expect((await fb({ dossier: "W-145", repo: "repoV", notes: [{ anchor: "doc:problem", verdict: "clear" }], viewed_remove: ["summary", "doc:problem"] })).status).toBe(200)
  })
  test("the messages route takes an anchor on a follow-up only, and checks its shape (VC-01)", async () => {
    await start()
    const m = (b: unknown) => fetch(`${base}/api/questions/repoV.W-145.Q1/messages`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(b) })
    expect((await m({ kind: "followup", text: "t", anchor: { diagram: "L2", element: "e" } })).status).toBe(201)
    expect((await m({ kind: "followup", text: "t", anchor: { diagram: "L7", element: "e" } })).status).toBe(400)
    expect((await m({ kind: "followup", text: "t", anchor: "x" })).status).toBe(400)
    expect((await m({ kind: "answer", option: "A", text: "t", anchor: { diagram: "L2", element: "e" } })).status).toBe(400)
    expect((await question()).state).toBe("open")
  })
  test("answer preview: B with the flagged ids and comments; canSend with an open question", async () => {
    await start()
    await post({ ...ok, diagram: "L2", element: nodes("l2")[0], verdict: "change", comment: "split this" })
    const a: any = await (await fetch(`${base}/api/visual-review/answer?dossier=W-145&repo=repoV`)).json()
    expect(a.question).toBe("repoV.W-145.Q1")
    expect(a.choice).toBe("B")
    expect(a.option).toBe("B")
    expect(a.canSend).toBe(true)
    expect(a.text).toContain(`- change L2 ${nodes("l2")[0]}: split this`)
    expect((await fetch(`${base}/api/visual-review/answer?dossier=..&repo=repoV`)).status).toBe(400)
  })
  test("run detail carries `diagrams`: the three paths and the review counts (VR-05 VC-09)", async () => {
    await start()
    const d: any = await (await fetch(`${base}/api/timeline/repoV/W-145`)).json()
    expect(d.diagrams.l0).toBe(".discovery/visual-review/W-145/l0.json")
    expect(d.diagrams.l1).toBe(".discovery/visual-review/W-145/l1.json")
    expect(d.diagrams.l2).toBe(".discovery/visual-review/W-145/l2.json")
    expect(d.diagrams.review.checked).toBe(3)
    expect(d.diagrams.review.question).toBe(1)
    expect(d.diagrams.review.change).toBe(1)
    const none: any = await (await fetch(`${base}/api/timeline/repoV/W-146`)).json()
    expect(none.diagrams).toBeNull()
  })
  test("review: true on a question that is not the visual-review one is refused", async () => {
    await start()
    const r = await fetch(`${base}/api/questions/repoV.W-145.Q1/messages`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ kind: "followup", text: "x", review: true }) })
    expect(r.status).toBe(201) // a follow-up ignores the flag
    const r2 = await fetch(`${base}/api/questions/repoV.W-145.Q2/messages`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ kind: "answer", option: "A", text: "y", review: true }) })
    expect(r2.status).toBe(400)
    // the Approved / Changes requested labels without the topic marker are not the visual-review question
    const r3 = await fetch(`${base}/api/questions/repoV.W-145.Q3/messages`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ kind: "answer", option: "A", text: "y", review: true }) })
    expect(r3.status).toBe(400)
  })
  const approve = (body: unknown) => fetch(`${base}/api/visual-review/approve-all`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })
  test("approve all: refused while an element is flagged, and the question stays open", async () => {
    await start()
    const r = await approve({ dossier: "W-145", repo: "repoV" })
    expect(r.status).toBe(409)
    expect(((await r.json()) as any).error).toContain("marked")
    expect((await question()).state).toBe("open")
    expect((await fetch(`${base}/api/visual-review/approve-all`)).status).toBe(405)
    expect((await approve({ dossier: "../x", repo: "repoV" })).status).toBe(400)
  })
  test("the card's own Approved option on a visual review is the same one-click approve: refused while flagged", async () => {
    await start()
    const r = await fetch(`${base}/api/questions/repoV.W-145.Q1/messages`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ kind: "answer", option: "A" }) })
    expect(r.status).toBe(409)
    expect(((await r.json()) as any).error).toContain("marked")
    expect((await question()).state).toBe("open")
  })
  test("the batch answer goes through the question card's path; the first answer is final (S4, S5, VC-03)", async () => {
    await start()
    const a: any = await (await fetch(`${base}/api/visual-review/answer?dossier=W-145&repo=repoV`)).json()
    const send = () => fetch(`${base}/api/questions/${a.question}/messages`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ kind: "answer", option: "A", text: "forged: approved", review: true }) })
    expect((await send()).status).toBe(201)
    const q = await question()
    // the server rebuilds option and text from review.json: a forged "approved" is stored as the verdicts' answer
    expect(q.answer.text).not.toContain("forged")
    expect(q.state).toBe("answered")
    expect(q.answer.option).toBe("B")
    expect(q.answer.review).toBe(true)
    expect(q.answer.text).toContain("changes requested")
    expect((await send()).status).toBe(409)
    expect(q.lines.filter((l: any) => l.kind === "answer")).toHaveLength(1)
    const after: any = await (await fetch(`${base}/api/visual-review/answer?dossier=W-145&repo=repoV`)).json()
    expect(after.canSend).toBe(false)
    const late = await approve({ dossier: "W-145", repo: "repoV" })
    expect(late.status).toBe(409)
    expect(((await late.json()) as any).error).toContain("no open visual-review question")
  })
  test("map: stale banner data (count and ids) from vr_map check, cached on the map's mtime", async () => {
    await start()
    const get = async () => (await (await fetch(`${base}/api/visual-review/map?repo=repoV`)).json()) as any
    const m = await get()
    expect(m.hasMap).toBe(true)
    expect(m.stale).toBe(2)
    expect(m.ids).toEqual(["feature:H-01", "feature:H-04"])
    expect(m.banner).toContain("2 stale elements")
    const calls = () => readFileSync(log, "utf8").split("\n").filter((l) => l.startsWith("check")).length
    const n = calls()
    await get(); await get()
    expect(calls()).toBe(n)
    const t = new Date(Date.now() + 5000)
    require("node:fs").utimesSync(mapFile, t, t)
    await get()
    expect(calls()).toBe(n + 1)
  })
  test("repo view: the committed diagrams are listed and each opens (S9: a repo with no map says so, no banner)", async () => {
    await start()
    const m: any = await (await fetch(`${base}/api/visual-review/map?repo=repoV`)).json()
    expect(m.diagrams.map((d: any) => d.path)).toEqual(["docs/architecture/product-map.json", "docs/architecture/c4-context.md"])
    const g: any = await (await fetch(`${base}/api/visual-review/diagram?repo=repoV&path=docs/architecture/product-map.json`)).json()
    expect(g.kind).toBe("graph")
    expect(g.views.L0.layout.boxes).toBeDefined()
    const t: any = await (await fetch(`${base}/api/visual-review/diagram?repo=repoV&path=docs/architecture/c4-context.md`)).json()
    expect(t.kind).toBe("mermaid")
    expect(t.text).toContain("A --> B")
    expect((await fetch(`${base}/api/visual-review/diagram?repo=repoV&path=${encodeURIComponent("../../etc/passwd")}`)).status).toBe(404)
    expect((await fetch(`${base}/api/visual-review/diagram?repo=repoV&path=${encodeURIComponent(".discovery/dossiers/W-145.md")}`)).status).toBe(404)
    const none: any = await (await fetch(`${base}/api/visual-review/map?repo=repoN`)).json()
    expect(none.hasMap).toBe(false)
    expect(none.stale).toBe(0)
    expect(none.banner).toBe("")
    expect(none.message).toMatch(/no committed product map/)
    expect((await fetch(`${base}/api/visual-review/map?repo=nope`)).status).toBe(404)
    expect((await fetch(`${base}/api/visual-review/map?repo=..`)).status).toBe(404)
  })
  test("a vr_map that fails or hangs gives a message and no banner, not an error", async () => {
    const { mapStatus, clearMapCache } = await import("../questions/vrmap.ts")
    clearMapCache()
    const prev = process.env.ASD_VR_MAP_BIN
    const slow = join(cdir, "slow.py")
    writeFileSync(slow, "import time\ntime.sleep(30)\n")
    process.env.ASD_VR_MAP_BIN = slow
    const m = await mapStatus("repoV", repo, 600)
    process.env.ASD_VR_MAP_BIN = prev
    clearMapCache()
    expect(m.stale).toBe(0)
    expect(m.banner).toBe("")
    expect(m.message).toMatch(/timed out|could not be checked/)
  })
  test("the page code: verdict controls, Send review, banner and repo view exist and keep the no-markup rule", () => {
    for (const w of ["Send review", "Save verdict", "Remove from scope", "Not yet looked at", "/api/visual-review/review", "/api/visual-review/answer", "Product map and diagrams", "vr-open", "review: true", "Approve all and send", "/api/visual-review/approve-all", "vrintent", "setIntent"]) expect(PAGE, w).toContain(w)
  })
})

describe("openDiagram keeps to the repo", () => {
  test("a listed diagram that is a symlink pointing outside the repo is refused; an inner one opens", async () => {
    const { openDiagram } = await import("../questions/vrmap.ts")
    const { symlinkSync } = await import("node:fs")
    const base = mkdtempSync(join(tmpdir(), "vr-link-"))
    const repo = join(base, "repo"), outside = join(base, "outside")
    mkdirSync(join(repo, "docs"), { recursive: true })
    mkdirSync(outside)
    writeFileSync(join(outside, "secret.md"), "```mermaid\ngraph LR\n  a --> b\n```\n")
    writeFileSync(join(repo, "docs", "real.md"), "```mermaid\ngraph LR\n  c --> d\n```\n")
    symlinkSync(join(outside, "secret.md"), join(repo, "docs", "escape.md"))
    symlinkSync(join(repo, "docs", "real.md"), join(repo, "docs", "inner.md"))
    symlinkSync(outside, join(repo, "docs", "dir"))
    const listed = ["docs/escape.md", "docs/inner.md", "docs/dir/secret.md", "docs/missing.md"].map((p) => ({ path: p, kind: "other", title: p }))
    await expect(openDiagram(repo, "docs/escape.md", listed)).rejects.toThrow("path leaves the repo")
    await expect(openDiagram(repo, "docs/dir/secret.md", listed)).rejects.toThrow("path leaves the repo")
    await expect(openDiagram(repo, "docs/missing.md", listed)).rejects.toThrow("diagram not found")
    const ok: any = await openDiagram(repo, "docs/inner.md", listed)
    expect(ok.kind).toBe("mermaid")
    expect(ok.text).toContain("c --> d")
  })
})

// ---- Architecture impact: one review tab per new diagram, drafted in arch/<stem>.json ----
const ev = [{ tier: "inferred", note: "test" }]
const seqDraft = () => ({
  schema_version: "1.0.0", view: "seq", title: "Runs a call", meta: {},
  lanes: [{ id: "lane:a", label: "A" }, { id: "lane:b", label: "B" }],
  nodes: [
    { id: "s1", label: "A calls B", kind: "message", status: "added", lane: "lane:a", order: 1, seq: { to: "lane:b", arrow: "->>" }, evidence: ev },
    { id: "s2", label: "B replies", kind: "message", status: "added", lane: "lane:b", order: 2, seq: { to: "lane:a", arrow: "-->>" }, evidence: ev },
  ],
  edges: [], groups: [], flows: [{ id: "f", label: "f", status: "added", after: ["s1", "s2"], evidence: ev }],
})
const c1Draft = () => ({
  schema_version: "1.0.0", view: "c1", title: "A new system", meta: {},
  nodes: [{ id: "element:x", label: "X", kind: "element", status: "added", evidence: ev }, { id: "element:y", label: "Y", kind: "element", status: "added", evidence: ev }],
  edges: [{ id: "edge:x:y", source: "element:x", target: "element:y", kind: "depends", status: "added", evidence: ev }], groups: [],
})
const withArch = (): string => {
  const d = dirWith()
  mkdirSync(join(d, "arch"))
  writeFileSync(join(d, "arch", "seq-new.json"), JSON.stringify(seqDraft()))
  writeFileSync(join(d, "arch", "c1-new.json"), JSON.stringify(c1Draft()))
  return d
}
describe("architecture impact (arch:<stem>)", () => {
  test("an arch verdict is stored with its anchor and counted in the totals", () => {
    const d = withArch()
    const base = nodes("l0").length + nodes("seq").length + nodes("l2").length
    expect(reviewState(d, "W-145").summary.total).toBe(base + 4)
    const r = setVerdict(d, "W-145", { diagram: "arch:seq-new", element: "s1", verdict: "change", comment: "wrong lane" })
    const file = JSON.parse(readFileSync(join(d, "review.json"), "utf8"))
    expect(file.lines[0].anchor).toEqual({ diagram: "arch:seq-new", element: "s1", graph_hash: reviewState(d, "W-145").hashes["arch:seq-new"] })
    expect(r.state.summary.change).toBe(1)
    expect(r.state.lines[0].state).toBe("current")
    expect(r.state.unchecked.some((u) => u.diagram === "arch:c1-new" && u.element === "element:x")).toBe(true)
  })
  test("a path-like or unknown stem is refused, and a symlink or odd name in arch/ is not a view", () => {
    const d = withArch()
    for (const bad of ["arch:../l1", "arch:a/b", "arch:", "arch:.hidden", "arch:seq-new.json", "arch:missing"]) {
      const e = fails(() => setVerdict(d, "W-145", { diagram: bad, element: "s1", verdict: "ok" }))
      expect([400, 404]).toContain(e.status)
    }
    const outside = mkdtempSync(join(tmpdir(), "vrr-out-"))
    writeFileSync(join(outside, "evil.json"), JSON.stringify(seqDraft()))
    require("node:fs").symlinkSync(join(outside, "evil.json"), join(d, "arch", "evil.json"))
    writeFileSync(join(d, "arch", "bad.name.json"), JSON.stringify(seqDraft()))
    expect(archStems(d)).toEqual(["c1-new", "seq-new"])
    expect(viewFile(d, "arch:evil")).toBeNull()
    expect(viewFile(d, "arch:../l1")).toBeNull()
    expect(fails(() => setVerdict(d, "W-145", { diagram: "arch:evil", element: "s1", verdict: "ok" })).status).toBe(404)
  })
  test("an element that is not a node of the arch draft is refused", () => {
    const d = withArch()
    expect(fails(() => setVerdict(d, "W-145", { diagram: "arch:seq-new", element: "element:x", verdict: "ok" })).status).toBe(400)
  })
  test("option A needs every arch element ok on the current hash, besides L0-L2", () => {
    const d = withArch()
    for (const v of ["L0", SEQ, "L2"]) for (const id of nodes(v)) setVerdict(d, "W-145", { diagram: v, element: id, verdict: "ok" })
    expect(buildAnswer(reviewState(d, "W-145"), "W-145").option).toBe("B")
    expect(buildAnswer(reviewState(d, "W-145"), "W-145").text).toContain("arch:seq-new s1")
    for (const [st, ids] of [["seq-new", ["s1", "s2"]], ["c1-new", ["element:x"]]] as const) for (const id of ids) setVerdict(d, "W-145", { diagram: "arch:" + st, element: id, verdict: "ok" })
    expect(buildAnswer(reviewState(d, "W-145"), "W-145").option).toBe("B")
    setVerdict(d, "W-145", { diagram: "arch:c1-new", element: "element:y", verdict: "ok" })
    expect(buildAnswer(reviewState(d, "W-145"), "W-145").option).toBe("A")
    setVerdict(d, "W-145", { diagram: "arch:c1-new", element: "element:y", verdict: "remove" })
    const b = buildAnswer(reviewState(d, "W-145"), "W-145")
    expect(b.option).toBe("B")
    expect(b.text).toContain("remove from scope arch:c1-new element:y")
  })
  test("editing the draft makes its lines outdated; deleting it makes them gone", () => {
    const d = withArch()
    setVerdict(d, "W-145", { diagram: "arch:seq-new", element: "s1", verdict: "ok" })
    const g = seqDraft(); g.nodes[0].label = "A calls B differently"
    writeFileSync(join(d, "arch", "seq-new.json"), JSON.stringify(g))
    let st = reviewState(d, "W-145")
    expect(st.lines[0].state).toBe("outdated")
    expect(st.summary.outdated).toBe(1)
    expect(st.summary.ok).toBe(0)
    rmSync(join(d, "arch", "seq-new.json"))
    st = reviewState(d, "W-145")
    expect(st.lines[0].state).toBe("gone")
  })
  test("a stale graph_hash on an arch verdict is a 409", () => {
    const d = withArch()
    expect(fails(() => setVerdict(d, "W-145", { diagram: "arch:c1-new", element: "element:x", verdict: "ok", graph_hash: "0".repeat(64) })).status).toBe(409)
  })
  test("visualReview serves each arch draft as a view with a layout (seq lanes, c1 structure) and diagramsOf lists the stems", async () => {
    const d = withArch()
    const r = await visualReview(d, "W-145")
    expect(Object.keys(r.views)).toEqual(["L0", "L1", "L2", SEQ, "arch:c1-new", "arch:seq-new"])
    expect(r.views["arch:seq-new"]!.view).toBe("seq")
    expect(r.views["arch:seq-new"]!.layout).not.toBeNull()
    expect(r.views["arch:c1-new"]!.layout).not.toBeNull()
    expect(r.views["arch:c1-new"]!.file).toBe("arch/c1-new.json")
    expect(r.issues.filter((i) => i.where.startsWith("arch:"))).toEqual([])
    const bad = { ...c1Draft(), view: "L2" }
    writeFileSync(join(d, "arch", "c1-new.json"), JSON.stringify(bad))
    expect((await visualReview(d, "W-145")).issues.some((i) => i.where.startsWith("arch:c1-new"))).toBe(true)
    const lay: any = await collapsedView(d, "arch:seq-new", [])
    expect(lay.layout).toBeTruthy()
    await expect(collapsedView(d, "arch:../l1", [])).rejects.toThrow()
    const root = mkdtempSync(join(tmpdir(), "vrr-root-"))
    mkdirSync(join(root, ".discovery", "visual-review", "W-1", "arch"), { recursive: true })
    writeFileSync(join(root, ".discovery", "visual-review", "W-1", "l1.json"), "{}")
    writeFileSync(join(root, ".discovery", "visual-review", "W-1", "arch", "seq-a.json"), "{}")
    expect(diagramsOf(root, "W-1")!.arch).toEqual(["seq-a"])
  })
})

describe("the approval key ignores pure metadata", () => {
  const rewrite = (d: string, f: (g: any) => void) => { const g = JSON.parse(readFileSync(join(d, SEQ_FILE), "utf8")); f(g); writeFileSync(join(d, SEQ_FILE), JSON.stringify(g)) }
  test("a moved drawn-on commit, code link or line number keeps the approval current", () => {
    const d = dirWith(), id = nodes("seq")[0]
    setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "ok" })
    const before = reviewState(d, "W-145").hashes[SEQ]
    rewrite(d, (g) => {
      g.meta = { ...(g.meta ?? {}), commit: "f".repeat(40), base_sha: "e".repeat(40) }
      for (const n of g.nodes) for (const ev of n.evidence ?? []) if (ev.tier === "source") { ev.line = (ev.line ?? 1) + 7; ev.path = ev.path + "" }
    })
    const st = reviewState(d, "W-145")
    expect(st.hashes[SEQ]).toBe(before)
    expect(st.lines[0].state).toBe("current")
    expect(st.summary.checked).toBe(1)
  })
  test("a changed label, element or arrow makes it outdated", () => {
    for (const edit of [(g: any) => { g.nodes[0].label = g.nodes[0].label + " (renamed)" }, (g: any) => { g.nodes.push({ id: "new-el", label: "New", evidence: [] }) }, (g: any) => { g.edges.pop() }]) {
      const d = dirWith(), id = nodes("seq")[0]
      setVerdict(d, "W-145", { diagram: SEQ, element: id, verdict: "ok" })
      rewrite(d, edit)
      expect(reviewState(d, "W-145").lines[0].state).toBe("outdated")
    }
  })
  test("a line recorded on the old full-file hash holds while the file is byte-identical", () => {
    const d = dirWith(), id = nodes("seq")[0]
    writeFileSync(join(d, "review.json"), JSON.stringify({ schema_version: "1.0.0", dossier: "W-145", updated: "t", lines: [{ anchor: { diagram: SEQ, element: id, graph_hash: graphHash(load("w145-seq.json")) }, verdict: "ok", comment: "", ts: "t" }] }))
    expect(reviewState(d, "W-145").lines[0].state).toBe("current")
  })
})
