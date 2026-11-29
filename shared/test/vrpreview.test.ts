// VR Sequence previews: the auto-drafted seq graphs in <dossier>/seq-preview/ are tabs right after Decisions, and a mandatory part of the review (verdicts, approval).
// Run: bun test shared/test/vrpreview.test.ts
import { afterAll, describe, expect, test } from "bun:test"
import { mkdirSync, mkdtempSync, symlinkSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { collapsedView, closeLayout, l1DefaultShapes, previewStemOf, previewStems, reviewViews, tabViews, viewFile, visualReview } from "../questions/vrlayout.ts"
import { approveAll, reviewState, setVerdict } from "../questions/vrreview.ts"
import { PAGE } from "../questions/page.ts"

afterAll(() => closeLayout())

const ev = [{ tier: "inferred", note: "test" }]
const meta = { repo: "r", commit: "c", generated_by: "agent" }
const msg = (id: string, lane: string, to: string, order: number) => ({ id, label: "Step " + id, kind: "message", status: "added", lane, order, seq: { to, arrow: "->>" }, evidence: ev })
const seq = (extra: any = {}): any => ({
  schema_version: "1.0.0", view: "seq", title: "Read a page of events", meta: { ...meta, auto_draft: "built mechanically from the L1 flow", routing_inferred: 2, ...extra },
  lanes: [{ id: "lane:A", label: "A" }, { id: "lane:B", label: "B" }],
  nodes: [msg("m1", "lane:A", "lane:B", 1), msg("m2", "lane:B", "lane:A", 2), msg("m3", "lane:A", "lane:A", 3)], edges: [],
  flows: [{ id: "flow:x", label: "x", status: "added", lanes: ["lane:A", "lane:B"], after: ["m1", "m2", "m3"], evidence: ev }],
})
const l1 = () => ({
  schema_version: "1.0.0", view: "L1", title: "t", meta, lanes: [{ id: "la", label: "A" }],
  nodes: [1, 2, 3].map((i) => ({ id: "s" + i, label: i === 2 ? "Reads the rows" : "Step " + i, kind: "step", status: "added", lane: "la", evidence: ev })), edges: [],
  flows: [{ id: "f", label: "F", status: "added", after: ["s1", "s2", "s3"], evidence: ev }],
})
const setup = (): string => {
  const dir = mkdtempSync(join(tmpdir(), "vrpv-"))
  writeFileSync(join(dir, "l1.json"), JSON.stringify(l1()))
  mkdirSync(join(dir, "seq-preview"))
  writeFileSync(join(dir, "seq-preview", "seq-auto-f.json"), JSON.stringify(seq()))
  return dir
}

describe("sequence previews", () => {
  test("a preview is a view of its own, found by stem; bad stems, links and other names are not", () => {
    const dir = setup()
    expect(previewStems(dir)).toEqual(["seq-auto-f"])
    expect(previewStemOf("seqpreview:seq-auto-f")).toBe("seq-auto-f")
    expect(previewStemOf("seqpreview:../x")).toBeNull()
    expect(previewStemOf("arch:seq-auto-f")).toBeNull()
    expect(viewFile(dir, "seqpreview:seq-auto-f")).toBe(join(dir, "seq-preview", "seq-auto-f.json"))
    expect(viewFile(dir, "seqpreview:other")).toBeNull()
    symlinkSync(join(dir, "l1.json"), join(dir, "seq-preview", "link.json"))
    writeFileSync(join(dir, "seq-preview", "bad name.json"), "{}")
    writeFileSync(join(dir, "seq-preview", "notes.txt"), "x")
    expect(previewStems(dir)).toEqual(["seq-auto-f"])
  })
  test("it is a review view: a tab, an approval hash, verdicts, and part of the one-click approval", () => {
    const dir = setup()
    expect(tabViews(dir)).toContain("seqpreview:seq-auto-f")
    expect(reviewViews(dir)).toEqual(["L0", "seqpreview:seq-auto-f", "L2"])
    const st = reviewState(dir, "W-1")
    expect(st.hashes["seqpreview:seq-auto-f"]).toMatch(/^[0-9a-f]{64}$/)
    expect(st.sequenceMissing).toBe(false)
    expect(st.unchecked.map((u) => u.diagram)).toEqual(["seqpreview:seq-auto-f", "seqpreview:seq-auto-f", "seqpreview:seq-auto-f"])
    const r = setVerdict(dir, "W-1", { diagram: "seqpreview:seq-auto-f", element: "m1", verdict: "change", comment: "wrong order" })
    expect(r.state.lines[0].anchor.diagram).toBe("seqpreview:seq-auto-f")
    expect(() => approveAll(dir, "W-1")).toThrow(/marked change/)
    setVerdict(dir, "W-1", { diagram: "seqpreview:seq-auto-f", element: "m1", verdict: "ok" })
    expect(approveAll(dir, "W-1").lines.filter((l) => l.anchor.diagram === "seqpreview:seq-auto-f")).toHaveLength(3)
  })
  test("L1 is no review view: its file is hidden input, a verdict on it is refused, an old verdict on it reads as gone", () => {
    const dir = setup()
    expect(tabViews(dir)).not.toContain("L1")
    expect(reviewViews(dir)).not.toContain("L1")
    expect(() => setVerdict(dir, "W-1", { diagram: "L1", element: "s1", verdict: "ok" })).toThrow(/no L1 diagram/)
    writeFileSync(join(dir, "review.json"), JSON.stringify({ schema_version: "1.0.0", dossier: "W-1", updated: "t", lines: [{ anchor: { diagram: "L1", element: "s1", graph_hash: "x" }, verdict: "ok", comment: "", ts: "t" }] }))
    const st = reviewState(dir, "W-1")
    expect(st.lines.map((l) => l.state)).toEqual(["gone"])
    expect(st.summary.checked).toBe(0)
  })
  test("visualReview lays it out as a view marked preview with the auto-draft note; its issues are not the review's", async () => {
    const dir = setup()
    const r = await visualReview(dir, "W-1")
    const v = r.views["seqpreview:seq-auto-f"]!
    expect(v.preview).toBe(true)
    expect(v.note).toContain("mechanically")
    expect(v.title).toBe("Read a page of events")
    expect(v.graph.view).toBe("seq")
    expect(v.layout).not.toBeNull()
    expect(r.views.L1).toBeNull()
    // negative: a broken preview is a tab with its issue, and the issue counts against the change like any other diagram
    writeFileSync(join(dir, "seq-preview", "seq-auto-g.json"), JSON.stringify({ ...seq(), view: "L1" }))
    const r2 = await visualReview(dir, "W-1")
    const bad = r2.views["seqpreview:seq-auto-g"]!
    expect(bad.layout).toBeNull()
    expect(bad.issues.length).toBeGreaterThan(0)
    expect(r2.issues.some((i) => i.where.startsWith("seqpreview:seq-auto-g"))).toBe(true)
  })
  test("the rev changes with a preview", async () => {
    const dir = setup()
    const a = await visualReview(dir, "W-1")
    writeFileSync(join(dir, "seq-preview", "seq-auto-f.json"), JSON.stringify(seq({ routing_inferred: 3 })))
    const b = await visualReview(dir, "W-1")
    expect(b.rev).not.toBe(a.rev)
    expect(b.views.L1).toBeNull()
  })
  test("the L1 default shapes (hidden input, no tab) are still computed for its steps", () => {
    expect(l1DefaultShapes(l1())).toEqual({ s1: "terminal", s2: "io", s3: "terminal" })
  })
  test("collapsedView serves a preview and refuses an unknown one", async () => {
    const dir = setup()
    const c = await collapsedView(dir, "seqpreview:seq-auto-f", [])
    expect(c.graph.view).toBe("seq")
    await expect(collapsedView(dir, "seqpreview:nope", [])).rejects.toThrow()
  })
  test("the page draws the Sequence tab with the auto-draft banner and the verdict box like any diagram", () => {
    expect(PAGE).toContain("seqpreview:")
    expect(PAGE).toContain("(auto draft)")
    expect(PAGE).toContain("Auto-drafted sequence")
    expect(PAGE).not.toContain("st.view.indexOf('seqpreview:') !== 0")
    expect(PAGE).not.toContain("not part of the review")
  })
})
