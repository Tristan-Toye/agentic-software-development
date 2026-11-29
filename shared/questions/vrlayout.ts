// Visual review (VR-03): the server-side layout of a change graph (references/visual-review/graph.schema.json 1.0.0).
// ELK runs in a Bun Worker from the vendored elk-api.js + elk-worker.min.js. NEVER import elk.bundled.js: under Bun it
// starts a Worker it cannot terminate and the process never exits (research/d0/REPORT.md, 1.2).
// The page never lays out: it gets boxes and edge points from here and only draws them.
import { createHash } from "node:crypto"
import { existsSync, lstatSync, readdirSync, readFileSync, statSync } from "node:fs"
import { join } from "node:path"
import { checkLayout } from "./vrcheck.ts"
import { vrBoxHeight, vrFitLabel, vrNodeWidth, vrShapeWidth, VR_TEXT } from "./vrtext.ts"
// @ts-ignore: vendored CommonJS build, no types
import ElkModule from "./vendor/elk/elk-api.js"

const ElkClass: any = (ElkModule as any)?.default ?? ElkModule
const WORKER_FILE = new URL("./vendor/elk/elk-worker.min.js", import.meta.url)

export type Box = { x: number; y: number; w: number; h: number }
export type Layout = {
  view: string
  /** The ELK settings used: `thorough` up to FAST_ABOVE nodes, `fast` (cheaper) above. */
  mode: "thorough" | "fast"
  direction: "RIGHT" | "DOWN"
  width: number
  height: number
  boxes: Record<string, Box>
  edges: Record<string, [number, number][]>
  /** Where ELK put each labelled edge's label (the box it kept free for it). */
  labels?: Record<string, Box>
  /** seq: the box around each frame's first..last steps (see frameBoxes), by frame id. */
  frames?: Record<string, Box>
  /** seq: the sender-to-receiver arrow of each message node, by node id (see seqLayout). */
  arrows?: Record<string, SeqArrow>
  /** seq: the status glyph slot of each message (left of its label) and the review badge slot (right of it); the label never intersects either. */
  marks?: Record<string, Box>
  badges?: Record<string, Box>
  /** seq: the box of each expanded ref group (author or mechanical group of consecutive messages), by group id; the page draws its header with the fold button. */
  refs?: Record<string, Box>
  /** seq: the wrapped label lines of each message and each lane header, by node or lane id (the page draws exactly these). */
  texts?: Record<string, string[]>
  /** seq: the height of the lane headers; a lifeline starts below it. */
  headH?: number
  /** The drawn shape of every node that is not a plain rectangle, by node id (see nodeShape). Absent when all nodes are rectangles. */
  shapes?: Record<string, Shape>
}
export type Issue = { code: string; where: string; message: string }
/** One view as the page gets it. `layout` is null when the graph could not be laid out (see `issues`). */
export type ViewResult = { file: string; view?: string; title?: string; graph: any | null; layout: Layout | null; issues: Issue[]; /** seq: the ref groups folded on open (see seqFold). */ collapsed?: string[] }
export type VisualReview = { dossier: string; dir: string; rev: string; views: Record<string, ViewResult | null>; issues: Issue[]; hasReview: boolean }

/** Above this many nodes the layout uses ELK's cheaper settings (scenario S9). */
export const FAST_ABOVE = 150
/** A layout that takes longer than this is abandoned and the worker is replaced. */
export const LAYOUT_TIMEOUT_MS = 20_000
const IDLE_MS = 15_000

/** Drop every `$`-prefixed key at any depth ($schema, $comment, …): they carry no layout and would break determinism. */
export function stripDollar<T>(v: T): T {
  if (Array.isArray(v)) return v.map(stripDollar) as any
  if (v && typeof v === "object") {
    const o: any = {}
    for (const k of Object.keys(v as any)) if (!k.startsWith("$")) o[k] = stripDollar((v as any)[k])
    return o
  }
  return v
}
function canon(v: any): any {
  if (Array.isArray(v)) return v.map(canon)
  if (v && typeof v === "object") { const o: any = {}; for (const k of Object.keys(v).sort()) o[k] = canon(v[k]); return o }
  return v
}
/** sha256 over the canonical JSON of the stripped graph: the cache key of its layout. */
export const graphHash = (g: unknown): string => createHash("sha256").update(JSON.stringify(canon(stripDollar(g)))).digest("hex")

/** The pure metadata an approval ignores: the commit the diagram was drawn on (`meta.commit`, `base_sha`, `branch`, `generated_at`) and the code link of a source evidence entry (`path`, `line`, `end_line`, `note`) and any `path:LINE` inside a `detail` or `text`. Mirrors `strip_metadata` in scripts/vr_promote.py. */
const META_IGNORED = new Set(["commit", "base_sha", "branch", "generated_at"])
const EVIDENCE_IGNORED = new Set(["path", "line", "end_line", "note"])
const ANCHOR_RE = /[A-Za-z0-9_./-]+\.[A-Za-z0-9]+:[0-9]+(?:-[0-9]+)?/g
const ANCHOR_TEXT_KEYS = new Set(["detail", "text"])
export function stripMetadata(v: any, key?: string): any {
  if (Array.isArray(v)) return v.map((x) => stripMetadata(x, key))
  if (v && typeof v === "object") {
    const o: any = {}
    for (const k of Object.keys(v)) {
      if (key === "meta" && META_IGNORED.has(k)) continue
      if (key === "evidence" && EVIDENCE_IGNORED.has(k) && v.tier === "source") continue
      o[k] = stripMetadata(ANCHOR_TEXT_KEYS.has(k) && typeof v[k] === "string" ? v[k].replace(ANCHOR_RE, "<anchor>") : v[k], k)
    }
    return o
  }
  return v
}
/** The key a verdict is recorded under (`anchor.graph_hash`): graphHash of the graph without its pure metadata, so an approval carries over when only metadata moved and never when a step, lane, arrow, label or element changed. The layout cache keeps graphHash. */
export const approvalHash = (g: unknown): string => graphHash(stripMetadata(stripDollar(g)))

const STATUS = new Set(["added", "changed", "removed", "context"])
const VIEWS = new Set(["L0", "L1", "L2", "decision", "map", "full", "c1", "c2", "c3", "c4", "seq"])
/** Views drawn as lanes top to bottom (steps in order) instead of groups left to right: the L1 flow and a sequence diagram. */
export const isLaneView = (view: unknown): boolean => view === "L1" || view === "seq"
/** The decision flow (start, steps, conditions, ends): read top to bottom like a flowchart, with no lanes and no groups. Never promoted to docs/architecture. */
export const isDecisionView = (view: unknown): boolean => view === "decision"
/** The views of the architecture diagrams kept as JSON beside their Markdown (scripts/vr_mermaid.py). */
export const isDiagramView = (view: unknown): boolean => typeof view === "string" && /^(c[1-4]|seq)$/.test(view)
/** Structural checks the page and the layout rely on. The full rules (budgets, evidence paths) stay in scripts/vr_graph.py. */
export function checkGraph(g: any, expectView?: string): Issue[] {
  const out: Issue[] = []
  const bad = (code: string, where: string, message: string) => out.push({ code, where, message })
  if (!g || typeof g !== "object" || Array.isArray(g)) { bad("not_object", "", "the file is not a JSON object"); return out }
  if (typeof g.schema_version !== "string" || !/^\d+\.\d+\.\d+$/.test(g.schema_version)) bad("schema_version", "schema_version", "missing or malformed schema_version")
  else if (g.schema_version.split(".")[0] !== "1") bad("schema_version", "schema_version", "unsupported major version " + g.schema_version + " (this reader handles 1.x)")
  if (!VIEWS.has(g.view)) bad("view", "view", "view must be L0, L1, L2, decision, map, full, c1, c2, c3, c4 or seq")
  else if (expectView && g.view !== expectView) bad("view_mismatch", "view", "the file holds view " + g.view + ", expected " + expectView)
  if (typeof g.title !== "string") bad("missing_field", "title", "title is required")
  for (const k of ["nodes", "edges"]) if (!Array.isArray(g[k])) bad("missing_field", k, k + " must be an array")
  if (out.length) return out
  const ids = new Set<string>()
  const take = (kind: string, x: any, i: number) => {
    const w = kind + "[" + i + "]"
    if (!x || typeof x !== "object") return bad("not_object", w, kind + " entry is not an object")
    if (typeof x.id !== "string" || !x.id) return bad("missing_field", w + ".id", "id is required")
    if (ids.has(x.id)) bad("duplicate_id", w, "duplicate id " + x.id)
    ids.add(x.id)
    if (typeof x.label !== "string" && kind !== "edges") bad("missing_field", w + ".label", "label is required")
    if (!STATUS.has(x.status)) bad("status", w + ".status", "status must be added, changed, removed or context")
  }
  ;(g.groups ?? []).forEach((x: any, i: number) => take("groups", x, i))
  ;(g.lanes ?? []).forEach((x: any, i: number) => { if (!x || typeof x.id !== "string") bad("missing_field", "lanes[" + i + "]", "lane needs an id"); else ids.add(x.id) })
  g.nodes.forEach((x: any, i: number) => take("nodes", x, i))
  g.edges.forEach((x: any, i: number) => {
    take("edges", x, i)
    if (x && typeof x === "object") for (const end of ["source", "target"]) if (!ids.has(x[end])) bad("dangling_edge", "edges[" + i + "]." + end, "edge " + x.id + " points at unknown " + x[end])
  })
  return out
}

// ---- the worker ----
let elk: any = null
let idleTimer: ReturnType<typeof setTimeout> | null = null
/** Layouts running in the worker now: the idle timer only closes a worker nobody is waiting on. */
let inflight = 0
function client(): any {
  if (idleTimer) { clearTimeout(idleTimer); idleTimer = null }
  if (!elk) {
    elk = new ElkClass({ workerFactory: () => { const w: any = new Worker(WORKER_FILE.href); w.unref?.(); return w } })
  }
  return elk
}
function armIdle(): void {
  if (idleTimer) clearTimeout(idleTimer)
  idleTimer = null
  if (inflight > 0 || !elk) return
  idleTimer = setTimeout(closeLayout, IDLE_MS)
  idleTimer.unref?.()
}
/** Terminate the worker. The process can exit afterwards; the next layout starts a new one. */
export function closeLayout(): void {
  if (idleTimer) { clearTimeout(idleTimer); idleTimer = null }
  const e = elk
  elk = null
  try { e?.terminateWorker() } catch { /* already gone */ }
}

/** A folded box draws a ▸ before its label and a fold button after it: room for both (vrNodeWidth). */
const size = (g: any, label: string, folded = false, stereotype = false): { width: number; height: number } => {
  const width = vrNodeWidth(label, folded), base = isLaneView(g.view) ? 62 : 50
  // A sequence message or note grows in height to the lines its label needs (up to the seq maximum): its rows stack, so there is room.
  return { width, height: g.view === "seq" ? vrBoxHeight(vrFitLabel(label, width, stereotype, "seq").needed, base) : base }
}

// ---- node shapes: shape carries the node's type, colour carries its change status ----
/** The silhouettes the page draws. `rect` is the default; `round` a rect with big corners; `terminal` a stadium (start/end); `diamond` a decision; `io` a parallelogram; `junction` a small filled dot (no text); `circle` a ringed label; `cylinder` a store; `subroutine` a rect with side bars; `asymmetric` a flag. */
export type Shape = "rect" | "round" | "terminal" | "diamond" | "io" | "junction" | "circle" | "cylinder" | "subroutine" | "asymmetric"
/** Every `node.shape` value that is accepted: the schema's (Mermaid import) names plus the flow vocabulary of the design report. */
const SHAPE_NAMES: Record<string, Shape> = {
  rect: "rect", process: "rect", bare: "rect", implicit: "rect", round: "round", rounded: "round",
  stadium: "terminal", terminal: "terminal", oval: "terminal", diamond: "diamond", decision: "diamond", rhombus: "diamond",
  io: "io", parallelogram: "io", junction: "junction", dot: "junction", circle: "circle",
  cylinder: "cylinder", database: "cylinder", subroutine: "subroutine", asymmetric: "asymmetric",
}
/** The shape a node of this `kind` gets when it names none. Every other kind stays a rectangle. */
const KIND_SHAPES: Record<string, Shape> = {
  decision: "diamond", terminal: "terminal", start: "terminal", end: "terminal",
  database: "cylinder", datastore: "cylinder", db: "cylinder", io: "io", junction: "junction",
}
/** The shape one node is drawn in: its own `shape` when known, else by its `kind`, else a rectangle. A folded group is always a rectangle. Pure. */
export function nodeShape(n: any, view?: string): Shape {
  if (!n || n.collapsed === true) return "rect"
  const own = typeof n.shape === "string" ? (view === "decision" && n.shape.toLowerCase() === "circle" ? "junction" : SHAPE_NAMES[n.shape.toLowerCase()]) : undefined
  return own ?? KIND_SHAPES[String(n.kind ?? "").toLowerCase()] ?? "rect"
}
/** A step label that starts with one of these verbs moves data in or out (a read, a write, a send): drawn as an input/output parallelogram. */
export const L1_IO_VERB = /^(read|write|send|publish|fetch|receive|emit|store|save|load|query|request|return)(s|es)?\b/i
/**
 * The shape each L1 step gets when its author names none (the Flow view drawn in the flow-chart vocabulary), by node id. Mechanical, so
 * a dossier written before shapes existed is drawn the same way without regeneration:
 * - the first and the last step of a flow with at least three steps are terminals (where it starts and ends);
 * - a step that calls another lane (`call_kind` with a `to` other than its own lane), or whose label starts with a data verb (L1_IO_VERB), is io;
 * - every other step stays a plain box (process).
 * A node with its own `shape`, or a kind other than `step`, keeps what it has. Only the L1 view; any other view gets {}. Mirrored in vr_graph.py (l1_default_shapes),
 * pinned by references/visual-review/l1-shapes.fixtures.json. Pure.
 */
export function l1DefaultShapes(g: any): Record<string, "terminal" | "io"> {
  const out: Record<string, "terminal" | "io"> = {}
  if (!g || g.view !== "L1" || !Array.isArray(g.nodes)) return out
  const fixed = (n: any) => !n || typeof n !== "object" || n.shape != null || n.collapsed === true || !["", "step"].includes(String(n.kind ?? "").toLowerCase())
  const byId = new Map<string, any>(g.nodes.map((n: any) => [n.id, n]))
  for (const n of g.nodes) {
    if (fixed(n)) continue
    if ((n.call_kind != null && n.to != null && n.to !== n.lane) || L1_IO_VERB.test(String(n.label ?? "").trim())) out[n.id] = "io"
  }
  for (const f of Array.isArray(g.flows) ? g.flows : []) {
    const ids: string[] = (Array.isArray(f.after) && f.after.length ? f.after : Array.isArray(f.before) ? f.before : []).filter((i: string) => byId.has(i))
    if (ids.length < 3) continue
    for (const id of [ids[0], ids[ids.length - 1]]) if (!fixed(byId.get(id))) out[id] = "terminal"
  }
  return out
}
/** The graph with the default L1 shapes written into the steps that name none (a copy; the file is never changed). Other views come back as they are. Pure. */
export function withDefaultShapes(g: any): any {
  const d = l1DefaultShapes(g)
  return Object.keys(d).length ? { ...g, nodes: g.nodes.map((n: any) => (d[n.id] ? { ...n, shape: d[n.id] } : n)) } : g
}
/** The box a node of this shape needs, from the plain-box size `base` for the same label (the width comes from the shared text rule, vrShapeWidth). A diamond needs far more room than a box for the same text. Pure. */
export function shapeSize(shape: Shape, label: string, base: { width: number; height: number }): { width: number; height: number } {
  const width = vrShapeWidth(label, shape)
  switch (shape) {
    case "terminal": case "io": return { width, height: base.height }
    case "cylinder": return { width: base.width, height: base.height + 14 }
    case "junction": return { width: 14, height: 14 }
    case "circle": return { width, height: width }
    case "diamond": return { width, height: Math.max(84, base.height + 22) }
    default: return base
  }
}
/**
 * How far an orthogonal edge that touches the box `b` at point `p` must go inward (along its own axis) to reach the outline of
 * `shape` instead of the bounding box. 0 for a rectangle-like shape and for a point not on the box boundary. Pure.
 */
export function outlineInset(shape: Shape, b: Box, p: [number, number]): number {
  const hw = b.w / 2, hh = b.h / 2, cx = b.x + hw, cy = b.y + hh
  const dx = p[0] - cx, dy = p[1] - cy
  const onSide = Math.abs(Math.abs(dx) - hw) <= 1 && Math.abs(dy) <= hh + 1 // the left or right side
  const onEnd = Math.abs(Math.abs(dy) - hh) <= 1 && Math.abs(dx) <= hw + 1 // the top or bottom
  if (!onSide && !onEnd) return 0
  switch (shape) {
    case "diamond": return onSide ? hw * Math.min(1, Math.abs(dy) / hh) : hh * Math.min(1, Math.abs(dx) / hw)
    case "circle": case "junction": return onSide ? hw - hw * Math.sqrt(Math.max(0, 1 - (dy / hh) ** 2)) : hh - hh * Math.sqrt(Math.max(0, 1 - (dx / hw) ** 2))
    case "terminal": {
      const r = hh // semicircle ends, a flat run between them
      if (onSide) return r - Math.sqrt(Math.max(0, r * r - dy * dy))
      const o = Math.abs(dx) - (hw - r)
      return o > 0 ? r - Math.sqrt(Math.max(0, r * r - o * o)) : 0
    }
    case "io": { const f = (p[1] - b.y) / b.h; return onSide ? (dx < 0 ? VR_TEXT.ioSkew * (1 - f) : VR_TEXT.ioSkew * f) : 0 }
    default: return 0
  }
}
/** Edges of an orthogonal layout end on the bounding box: move each end that touches a non-rectangular node inward to its outline. Pure; mutates `edges`. */
export function clipEdgesToShapes(edges: Record<string, [number, number][]>, ends: Record<string, [string, string]>, boxes: Record<string, Box>, shapes: Record<string, Shape>): void {
  for (const id of Object.keys(edges)) {
    const pts = edges[id], e = ends[id]
    if (!e || pts.length < 2) continue
    const fix = (i: number, j: number, node: string) => {
      const sh = shapes[node], b = boxes[node]
      if (!sh || !b) return
      const p = pts[i], q = pts[j]
      const inset = outlineInset(sh, b, p)
      if (inset <= 0.5) return
      const cx = b.x + b.w / 2, cy = b.y + b.h / 2
      if (p[1] === q[1] && Math.abs(q[0] - p[0]) > inset) p[0] = Math.round(p[0] + (p[0] < cx ? inset : -inset)) // a horizontal end
      else if (p[0] === q[0] && Math.abs(q[1] - p[1]) > inset) p[1] = Math.round(p[1] + (p[1] < cy ? inset : -inset)) // a vertical end
    }
    fix(0, 1, e[0])
    fix(pts.length - 1, pts.length - 2, e[1])
  }
}

/** The size of an edge label as the page draws it (11 px text on a backing rect). */
export const edgeLabelSize = (label: string): { width: number; height: number } => ({ width: Math.ceil(label.length * 6.1) + 8, height: 15 })

/** The width-to-height ratio a wrapped layout aims for: about the canvas's shape. */
export const WRAP_ASPECT = 1.8
/** A left-to-right layout wider than this and more than WRAP_FLAT times as wide as tall is laid out again, wrapped onto more rows. */
export const WRAP_WIDTH = 1020
export const WRAP_FLAT = 3

/** The ELK input for a graph: groups (or L1 lanes) as compound nodes, model order on. Pure. */
export function elkInput(g: any, mode: "thorough" | "fast", wrap = false): { root: any; direction: "RIGHT" | "DOWN" } {
  const direction = isLaneView(g.view) || isDecisionView(g.view) ? "DOWN" : "RIGHT"
  const opts: Record<string, string> = {
    "elk.algorithm": "layered", "elk.direction": direction, "elk.hierarchyHandling": "INCLUDE_CHILDREN",
    "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES", "elk.spacing.nodeNode": "28",
    "elk.layered.spacing.nodeNodeBetweenLayers": "28", "elk.edgeRouting": "ORTHOGONAL", "elk.json.shapeCoords": "ROOT", "elk.json.edgeCoords": "ROOT",
  }
  // A long left-to-right chain wraps onto more rows near the canvas shape, instead of one strip the canvas must shrink to fit.
  if (direction === "RIGHT" && wrap) Object.assign(opts, { "elk.layered.wrapping.strategy": "MULTI_EDGE", "elk.aspectRatio": String(WRAP_ASPECT) })
  // A decision flow starts on top and its retry loops run backwards: break cycles depth first from the first node, and pin the start to the first layer.
  if (isDecisionView(g.view)) opts["elk.layered.cycleBreaking.strategy"] = "DEPTH_FIRST"
  if (mode === "fast") Object.assign(opts, { "elk.layered.thoroughness": "1", "elk.layered.nodePlacement.strategy": "SIMPLE", "elk.edgeRouting": "POLYLINE" })
  const lanes: any[] = isLaneView(g.view) ? g.lanes ?? [] : []
  const containers: any[] = [...(g.groups ?? []), ...lanes]
  const known = new Set<string>(containers.map((c) => c.id))
  const nodeIds = new Set<string>(g.nodes.map((n: any) => n.id))
  const all = new Set<string>([...known, ...nodeIds])
  const parentOf = (n: any, isGroup: boolean): string | undefined => {
    const p = isGroup ? n.parent : (isLaneView(g.view) && lanes.length ? n.lane : n.group)
    return p && known.has(p) && p !== n.id ? p : undefined
  }
  const mk = new Map<string, any>()
  for (const c of containers) mk.set(c.id, { id: c.id, layoutOptions: { "elk.padding": "[top=30,left=14,bottom=14,right=14]" }, children: [] })
  for (const n of g.nodes) {
    const base = size(g, n.label, n.collapsed === true)
    const start = isDecisionView(g.view) && n.terminal === "start" ? { layoutOptions: { "elk.layered.layering.layerConstraint": "FIRST" } } : {}
    mk.set(n.id, { id: n.id, ...(g.view === "seq" ? base : shapeSize(nodeShape(n, g.view), n.label, base)), ...start })
  }
  const root: any = { id: "root", layoutOptions: opts, children: [], edges: [] }
  // A parent cycle (a -> b -> a) would drop both groups out of the tree: break it by hanging the group on the root.
  const cyc = (id: string): boolean => { const seen = new Set<string>([id]); let p = parentOf(containers.find((c) => c.id === id) ?? {}, true); while (p) { if (seen.has(p)) return true; seen.add(p); p = parentOf(containers.find((c) => c.id === p) ?? {}, true) } return false }
  for (const c of containers) { const p = isLaneView(g.view) && lanes.some((l) => l.id === c.id) ? undefined : parentOf(c, true); (p && !cyc(c.id) ? mk.get(p).children : root.children).push(mk.get(c.id)) }
  for (const n of g.nodes) { const p = parentOf(n, false); (p ? mk.get(p).children : root.children).push(mk.get(n.id)) }
  // A labelled edge carries its label at the size the page draws it, so ELK keeps room for it instead of the page squeezing it in later.
  for (const e of g.edges) if (all.has(e.source) && all.has(e.target)) {
    const ed: any = { id: e.id, sources: [e.source], targets: [e.target] }
    // The happy path (a yes exit, or the one exit of a step) runs as a straight spine; the other exits bend away from it.
    if (isDecisionView(g.view) && (e.branch === "yes" || !e.branch)) ed.layoutOptions = { "elk.layered.priority.straightness": "10" }
    if (typeof e.label === "string" && e.label) ed.labels = [{ id: e.id + "#label", text: e.label, ...edgeLabelSize(e.label), layoutOptions: { "elk.edgeLabels.inline": "true" } }]
    root.edges.push(ed)
  }
  return { root, direction }
}

/**
 * seq: the box of each frame, from the laid-out boxes of the steps it spans (flows[0].after from `first` to `last`; a step the
 * layout has no box for is skipped). A frame that holds other frames is padded wider, so nested boxes do not share an edge; the
 * top keeps room for the label. Pure. Undefined when the graph has no frame with a box.
 */
export function frameBoxes(g: any, boxes: Record<string, Box>): Record<string, Box> | undefined {
  if (!Array.isArray(g.frames) || !g.frames.length) return undefined
  const order: string[] = Array.isArray(g.flows?.[0]?.after) ? g.flows[0].after : g.nodes.filter((n: any) => n.order !== undefined).sort((a: any, b: any) => a.order - b.order).map((n: any) => n.id)
  const at = new Map<string, number>(order.map((id, i) => [id, i]))
  const rng = new Map<string, [number, number]>()
  for (const f of g.frames) { const a = at.get(f.first), b = at.get(f.last); if (a !== undefined && b !== undefined && a <= b) rng.set(f.id, [a, b]) }
  // frame o sits inside frame f: its range is within f's, and when the ranges are equal it comes later in the array (outer before inner)
  const idx = new Map<string, number>(g.frames.map((f: any, i: number) => [f.id, i]))
  const inside = (o: any, f: any): boolean => { const q = rng.get(o.id), r = rng.get(f.id); return !!q && !!r && o.id !== f.id && q[0] >= r[0] && q[1] <= r[1] && (q[0] !== r[0] || q[1] !== r[1] || idx.get(o.id)! > idx.get(f.id)!) }
  const memo = new Map<string, number>()
  const depth = (f: any): number => { let d = memo.get(f.id); if (d === undefined) { d = 0; for (const o of g.frames) if (inside(o, f)) d = Math.max(d, 1 + depth(o)); memo.set(f.id, d) } return d }
  const res: Record<string, Box> = {}
  for (const f of g.frames) {
    const r = rng.get(f.id)
    if (!r) continue
    const below = depth(f)
    const bs = order.slice(r[0], r[1] + 1).map((id) => boxes[id]).filter(Boolean)
    if (!bs.length) continue
    const pad = 8 + 5 * Math.min(below, 4)
    const x0 = Math.min(...bs.map((b) => b.x)) - pad, y0 = Math.min(...bs.map((b) => b.y)) - pad - 14
    const x1 = Math.max(...bs.map((b) => b.x + b.w)) + pad, y1 = Math.max(...bs.map((b) => b.y + b.h)) + pad
    const x = Math.max(0, Math.round(x0)), y = Math.max(0, Math.round(y0))
    res[f.id] = { x, y, w: Math.round(x1) - x, h: Math.round(y1) - y }
  }
  return Object.keys(res).length ? res : undefined
}

export type SeqArrow = {
  /** The sender lane (the message's own lane) and the receiver lane. Equal for a self-call. */
  from: string; to: string
  /** call: solid line, filled head. reply: dashed, open head. async: solid, open (half) head. */
  kind: "call" | "reply" | "async"
  self: boolean
  /** The polyline from the sender's lifeline to the receiver's (a self-call: out, down, back). The head is at the last point. */
  points: [number, number][]
}
/** The arrow kind of a message node: `call_kind` (an L1 step) or the Mermaid arrow of `seq.arrow`. `publish` is async. Undefined arrow is a call. */
export function seqKind(n: any): SeqArrow["kind"] {
  const k = n?.call_kind
  if (k === "reply" || k === "async") return k
  if (k === "publish") return "async"
  if (k === "call") return "call"
  const a = String(n?.seq?.arrow ?? "")
  return a.includes(")") ? "async" : a.startsWith("--") ? "reply" : "call"
}
/** The receiver lane of a message node: `seq.to` (a seq graph) or `to` (an L1 step); undefined for a note or a node with neither. */
export const seqReceiver = (n: any): string | undefined => (n?.kind === "note" ? undefined : n?.seq?.to ?? n?.to) || undefined

/** seq text metrics: a label is 12 px text on the arrow (SEQ_CHAR px a character), wrapped at SEQ_WRAP characters, SEQ_LINE px a line; a lane header wraps at SEQ_LANE_WRAP characters. */
/** The slots beside a message label: the status glyph before it, the review badge after it. */
const MARK_W = 22, BADGE_W = 52
const SEQ_CHAR = 6.3, SEQ_WRAP = 44, SEQ_LANE_WRAP = 24, SEQ_LINE = 15, SEQ_REF_H = 28, HEAD_MIN = 120
/** Words wrapped greedily at `max` characters; a word longer than a line is broken. Never drops text. */
export function wrapWords(label: string, max: number): string[] {
  const out: string[] = []
  let l = ""
  for (let w of String(label ?? "").split(/\s+/).filter(Boolean)) {
    while (w.length > max) { if (l) { out.push(l); l = "" } out.push(w.slice(0, max)); w = w.slice(max) }
    if ((l + " " + w).trim().length > max && l) { out.push(l); l = w } else l = (l + " " + w).trim()
  }
  if (l) out.push(l)
  return out.length ? out : [""]
}
const seqTextWidth = (lines: string[]): number => Math.ceil(Math.max(...lines.map((t) => t.length)) * SEQ_CHAR) + 8
/** The text of a folded ref: its label and the count of messages it holds. */
const seqRefLabel = (n: any): string => "ref  " + String(n.label ?? "") + "  (" + (n.members ?? 0) + " msg" + (n.members === 1 ? "" : "s") + ")"

/** The seq budget: at most SEQ_BUDGET.lanes lanes and SEQ_BUDGET.messages messages are drawn flat; a bigger diagram folds its messages into refs of at most SEQ_BUDGET.group messages (scripts/vr_graph.py SEQ_* holds the same numbers). Labels: lane <= laneLabel, message <= msgLabel characters. */
export const SEQ_BUDGET = { lanes: 6, messages: 10, group: 6, laneLabel: 24, msgLabel: 32, maxLevels: 2 }
/**
 * seq: the layout of a sequence diagram, computed here and not by ELK. Participants are columns in file order, each with a lifeline
 * (the lane box is the full-height column; its centre line is the lifeline). Each message is one row in flows[0].after order: its node box
 * is the label, centred between the sender's and the receiver's lifeline, and `arrows[id]` is the line under it from the sender to the
 * receiver (a self-call is a loop to the right of the lifeline, the label beside it). A note sits beside or over its lane. The columns are
 * spaced so every label fits between its two lifelines. A frame that opens or closes at a row adds room above or below it. Pure and deterministic.
 */
export function seqLayout(g: any): Layout {
  const lanes: any[] = g.lanes ?? []
  const ids = new Set<string>(g.nodes.map((n: any) => n.id))
  const order: string[] = [...(Array.isArray(g.flows?.[0]?.after) ? g.flows[0].after.filter((id: string) => ids.has(id)) : [])]
  const seen = new Set<string>(order)
  for (const n of [...g.nodes].sort((a: any, b: any) => (a.order ?? 1e9) - (b.order ?? 1e9))) if (!seen.has(n.id)) { seen.add(n.id); order.push(n.id) }
  const node = new Map<string, any>(g.nodes.map((n: any) => [n.id, n]))
  const laneIdx = (id: unknown): number => lanes.findIndex((l) => l.id === id)
  const laneOf = (n: any): number => Math.max(0, laneIdx(n.lane))
  const recvOf = (n: any): number => { const r = seqReceiver(n); const i = r === undefined ? -1 : laneIdx(r); return i < 0 ? laneOf(n) : i }
  const isRef = (n: any): boolean => n.collapsed === true
  const isMsg = (n: any): boolean => n.kind !== "note"
  const texts: Record<string, string[]> = {}
  // A message is one line of text on its arrow (wrapped at SEQ_WRAP chars only when longer); a ref is a band with its label; a note keeps its card.
  const sz = new Map<string, { width: number; height: number }>(order.map((id) => {
    const n = node.get(id)
    if (isRef(n)) { texts[id] = [seqRefLabel(n)]; return [id, { width: seqTextWidth(texts[id]) + 56, height: SEQ_REF_H }] }
    if (!isMsg(n)) return [id, size(g, n.label, false, !!n.stereotype)]
    texts[id] = wrapWords(n.label, SEQ_WRAP)
    return [id, { width: seqTextWidth(texts[id]), height: SEQ_LINE * texts[id].length }]
  }))
  // Lane headers: the label wrapped, the column as wide as its widest line (the status mark sits at the right), never narrower than HEAD_MIN.
  const head = lanes.map((l) => wrapWords(String(l.label ?? l.id), SEQ_LANE_WRAP))
  const hw = head.map((h) => Math.max(HEAD_MIN, Math.ceil(Math.max(...h.map((t) => t.length)) * 7.6) + 40))
  lanes.forEach((l, i) => { texts[l.id] = head[i] })
  const headH = 14 + 16 * Math.max(1, ...head.map((h) => h.length)) + 14
  // Gap between neighbouring lifelines: wide enough for the two column headers and, for every message, the label across the lifelines it spans.
  const COL = 150
  const gap: number[] = lanes.map((_, i) => (i < lanes.length - 1 ? Math.max(COL, (hw[i] + hw[i + 1]) / 2 + 12) : COL))
  const refSpan = (n: any): [number, number] => {
    const over: number[] = (n.seq?.over ?? []).map(laneIdx).filter((k: number) => k >= 0)
    return over.length ? [Math.min(...over), Math.max(...over)] : [laneOf(n), laneOf(n)]
  }
  const need = order.map((id) => {
    const n = node.get(id)
    if (isRef(n)) { const [lo, hi] = refSpan(n); return { lo, hi, w: sz.get(id)!.width, self: false, msg: true } }
    const a = laneOf(n), b = recvOf(n)
    return { lo: Math.min(a, b), hi: Math.max(a, b), w: sz.get(id)!.width + 24 + (isMsg(n) ? MARK_W + BADGE_W : 0), self: a === b, msg: isMsg(n) }
  })
  for (const r of [...need].filter((x) => x.msg).sort((p, q) => (p.hi - p.lo) - (q.hi - q.lo))) {
    if (r.self) { if (r.lo < lanes.length - 1) gap[r.lo] = Math.max(gap[r.lo], 28 + r.w); continue }
    if (r.lo === r.hi) continue
    let have = 0
    for (let i = r.lo; i < r.hi; i++) have += gap[i]
    if (have < r.w) for (let i = r.lo; i < r.hi; i++) gap[i] += (r.w - have) / (r.hi - r.lo)
  }
  const cx: number[] = []
  lanes.reduce((x, _, i) => (cx[i] = x, x + gap[i]), (hw[0] ?? HEAD_MIN) / 2 + 10)
  const at = new Map<string, number>(order.map((id, i) => [id, i]))
  // Ref groups that are open (their members are rows): one box around the rows, like a frame; the rows of a group need room above and below.
  const grpOf = (n: any): string[] => { const out: string[] = []; const gm = new Map<string, any>((g.groups ?? []).map((x: any) => [x.id, x])); for (let p = n.group, k = 0; p && gm.has(p) && k < 50; k++) { out.push(p); p = gm.get(p).parent } return out }
  const grange = new Map<string, [number, number]>()
  order.forEach((id, i) => { for (const gid of grpOf(node.get(id))) { const r = grange.get(gid); grange.set(gid, r ? [Math.min(r[0], i), Math.max(r[1], i)] : [i, i]) } })
  const gframes = (g.groups ?? []).filter((x: any) => grange.has(x.id)).map((x: any) => ({ id: x.id, kind: "ref", label: x.label, first: order[grange.get(x.id)![0]], last: order[grange.get(x.id)![1]] }))
  const starts = order.map(() => 0), ends = order.map(() => 0)
  for (const f of [...(g.frames ?? []), ...gframes]) { const a = at.get(f.first), b = at.get(f.last); if (a !== undefined && b !== undefined && a <= b) { starts[a]++; ends[b]++ } }
  const boxes: Record<string, Box> = {}, span: Record<string, Box> = {}, arrows: Record<string, SeqArrow> = {}, marks: Record<string, Box> = {}, badges: Record<string, Box> = {}
  let y = headH + 14 + 18 * Math.min(starts[0] ?? 0, 4)
  order.forEach((id, i) => {
    if (i) y += 4 + 18 * Math.min(starts[i], 4) + 8 * Math.min(ends[i - 1], 4)
    const n = node.get(id), l = laneOf(n), r = recvOf(n), s = sz.get(id)!
    let bx: number
    if (isRef(n)) {
      const [lo, hi] = refSpan(n), mid = (cx[lo] + cx[hi]) / 2, w = Math.max(s.width, cx[hi] - cx[lo] + 28)
      boxes[id] = { x: Math.round(mid - w / 2), y, w: Math.round(w), h: s.height }; span[id] = boxes[id]
      y += s.height + 8
      return
    }
    if (!isMsg(n)) {
      const pos = n.seq?.position, over: number[] = (n.seq?.over ?? []).map(laneIdx).filter((k: number) => k >= 0)
      bx = pos === "right of" ? cx[l] + 14 : pos === "left of" ? cx[l] - 14 - s.width : over.length ? (Math.min(...over.map((k) => cx[k])) + Math.max(...over.map((k) => cx[k]))) / 2 - s.width / 2 : cx[l] - s.width / 2
      boxes[id] = { x: Math.round(bx), y, w: s.width, h: s.height }; span[id] = boxes[id]
      y += s.height + 6
      return
    }
    const self = l === r, ay = y + s.height + 6
    let strip: number // the left end of glyph + label + badge
    if (self) {
      strip = cx[l] + 28
      boxes[id] = { x: Math.round(strip + MARK_W), y, w: s.width, h: s.height }
      const pts: [number, number][] = [[cx[l], y + 4], [cx[l] + 22, y + 4], [cx[l] + 22, ay], [cx[l], ay]]
      arrows[id] = { from: lanes[l]?.id, to: lanes[r]?.id, kind: seqKind(n), self, points: pts.map(([a, b]) => [Math.round(a), Math.round(b)] as [number, number]) }
    } else {
      // The label sits on the arrow beside the sender (left-aligned for an arrow to the right, right-aligned for one to the left).
      strip = l < r ? cx[l] + 8 : cx[l] - 8 - (MARK_W + s.width + BADGE_W)
      bx = strip + MARK_W
      boxes[id] = { x: Math.round(bx), y, w: s.width, h: s.height }
      arrows[id] = { from: lanes[l]?.id, to: lanes[r]?.id, kind: seqKind(n), self, points: [[Math.round(cx[l]), ay], [Math.round(cx[r]), ay]] }
    }
    const bb = boxes[id]
    marks[id] = { x: Math.round(bb.x - MARK_W), y: y - 1, w: 18, h: 18 }
    badges[id] = { x: Math.round(bb.x + bb.w + 4), y, w: BADGE_W - 8, h: 14 }
    const xs = [marks[id].x, bb.x + bb.w + BADGE_W, ...arrows[id].points.map((p) => p[0])]
    span[id] = { x: Math.min(...xs), y, w: Math.max(...xs) - Math.min(...xs), h: ay - y + 6 }
    y = ay + 8
  })
  const bottom = y + 20
  const last = lanes.length - 1
  const maxX = Math.max(last < 0 ? 0 : cx[last] + hw[last] / 2 + 10, ...Object.values(span).map((b) => b.x + b.w + 10))
  const L: Layout = { view: g.view, mode: "thorough", direction: "DOWN", width: Math.round(maxX), height: bottom, boxes, edges: {}, arrows, texts, headH, marks, badges }
  lanes.forEach((l, i) => { L.boxes[l.id] = { x: Math.round(cx[i] - hw[i] / 2), y: 0, w: hw[i], h: bottom } })
  const fr = frameBoxes(g, span)
  if (fr) { L.frames = fr; for (const b of Object.values(fr)) { L.width = Math.max(L.width, b.x + b.w); L.height = Math.max(L.height, b.y + b.h) } }
  if (gframes.length) {
    const rf = frameBoxes({ frames: gframes, flows: [{ after: order }], nodes: g.nodes }, span)
    if (rf) { L.refs = rf; for (const b of Object.values(rf)) { L.width = Math.max(L.width, b.x + b.w); L.height = Math.max(L.height, b.y + b.h) } }
  }
  return L
}
const cache = new Map<string, Layout>()
/** Cached layouts held at most. */
const CACHE_MAX = 64
export const layoutCacheSize = (): number => cache.size

/**
 * Lay out one valid graph through ELK in the worker. Deterministic: the same graph gives the same boxes and points.
 * Cached on graphHash. Rejects after `timeoutMs` (the worker is then replaced).
 */
/** Layouts in progress by graphHash: a second request for the same graph waits on the first instead of running it again. */
const pending = new Map<string, Promise<Layout>>()
export async function layoutGraph(graph: any, timeoutMs = LAYOUT_TIMEOUT_MS): Promise<Layout> {
  const g = stripDollar(graph)
  const key = graphHash(g)
  const hit = cache.get(key)
  if (hit) return hit
  const running = pending.get(key)
  if (running) return running
  const p = runLayout(withDefaultShapes(g), key, timeoutMs).finally(() => pending.delete(key))
  pending.set(key, p)
  return p
}
async function runLayout(g: any, key: string, timeoutMs: number): Promise<Layout> {
  // A long flat strip (one chain of layers) is laid out again wrapped onto rows near the canvas shape. A small graph is never wrapped: its
  // edges would loop around the rows. Wrapping is an ELK extra that can throw on some graphs: then the unwrapped layout stays.
  if (g.view === "seq" && (g.lanes ?? []).length) { const L = seqLayout(g); cache.set(key, L); return L }
  const flat = await runLayoutOnce(g, key, timeoutMs, false)
  if (flat.direction !== "RIGHT" || flat.mode !== "thorough" || flat.width <= WRAP_WIDTH || flat.width / Math.max(flat.height, 1) <= WRAP_FLAT) return flat
  let wrapped: Layout
  try { wrapped = await runLayoutOnce(g, key, timeoutMs, true) } catch (e) { if (/timed out/.test((e as Error).message)) throw e; return flat }
  // ELK does not route a wrapped edge that crosses into a group: its pieces then join with a diagonal. Keep the flat layout then.
  return hasDiagonal(wrapped) ? flat : wrapped
}
/** Whether any edge of an orthogonal layout has a segment that is neither horizontal nor vertical. */
export function hasDiagonal(L: Layout): boolean {
  return Object.values(L.edges).some((p) => p.some((q, i) => i > 0 && q[0] !== p[i - 1][0] && q[1] !== p[i - 1][1]))
}
/** The sections of one edge from source to target: the one with no incoming section first, then each `outgoingSections` in turn. */
export function chainSections(secs: any[]): any[] {
  if (secs.length < 2) return secs
  const byId = new Map<string, any>(secs.map((x) => [x.id, x]))
  let cur = secs.find((x) => !(x.incomingSections ?? []).length) ?? secs[0]
  const out: any[] = [], seen = new Set<string>()
  while (cur && !seen.has(cur.id)) { out.push(cur); seen.add(cur.id); cur = byId.get((cur.outgoingSections ?? [])[0]) }
  return out.length === secs.length ? out : secs
}
async function runLayoutOnce(g: any, key: string, timeoutMs: number, wrap: boolean): Promise<Layout> {
  const mode: "thorough" | "fast" = g.nodes.length > FAST_ABOVE ? "fast" : "thorough"
  const { root, direction } = elkInput(g, mode, wrap)
  let timer: ReturnType<typeof setTimeout> | undefined
  const worker = client()
  inflight++
  // A timeout replaces the worker only if it is still the one this layout ran in (a hung worker is hung for every layout in it).
  const out: any = await Promise.race([
    worker.layout(root),
    new Promise((_, rej) => { timer = setTimeout(() => { if (elk === worker) closeLayout(); rej(new Error("layout timed out after " + timeoutMs + " ms")) }, timeoutMs) }),
  ]).finally(() => { clearTimeout(timer); inflight--; armIdle() })
  const L: Layout = { view: g.view, mode, direction, width: Math.ceil(out.width), height: Math.ceil(out.height), boxes: {}, edges: {} }
  const walk = (n: any) => { for (const c of n.children ?? []) { L.boxes[c.id] = { x: Math.round(c.x), y: Math.round(c.y), w: Math.round(c.width), h: Math.round(c.height) }; walk(c) } }
  walk(out)
  const fr = frameBoxes(g, L.boxes)
  if (fr) { L.frames = fr; for (const b of Object.values(fr)) { L.width = Math.max(L.width, b.x + b.w); L.height = Math.max(L.height, b.y + b.h) } }
  const ends: Record<string, [string, string]> = {}
  for (const e of out.edges ?? []) {
    ends[e.id] = [e.sources?.[0], e.targets?.[0]]
    // A wrapped edge comes in several sections, one per row it crosses: the drawn line is all of them in order.
    const pts = chainSections(e.sections ?? []).flatMap((s: any) => [s.startPoint, ...(s.bendPoints ?? []), s.endPoint])
    if (pts.length) L.edges[e.id] = pts.map((p: any) => [Math.round(p.x), Math.round(p.y)] as [number, number])
    const lb = (e.labels ?? [])[0]
    if (lb && typeof lb.x === "number") (L.labels ??= {})[e.id] = { x: Math.round(lb.x), y: Math.round(lb.y), w: Math.round(lb.width), h: Math.round(lb.height) }
  }
  if (g.view !== "seq") {
    const shapes: Record<string, Shape> = {}
    for (const n of g.nodes) { const sh = nodeShape(n, g.view); if (sh !== "rect" && L.boxes[n.id]) shapes[n.id] = sh }
    if (Object.keys(shapes).length) { L.shapes = shapes; if (mode === "thorough") clipEdgesToShapes(L.edges, ends, L.boxes, shapes) }
  }
  if (cache.size >= CACHE_MAX) cache.delete(cache.keys().next().value as string)
  cache.set(key, L)
  return L
}

// ---- seq: hierarchical folding (a too-big sequence is folded into refs, never cropped) ----
/**
 * A seq graph over the budget (more than SEQ_BUDGET.messages messages, or more than SEQ_BUDGET.lanes lanes with more than SEQ_BUDGET.group messages)
 * drawn folded: consecutive messages grouped into `ref` boxes that expand in place. The groups are the author's (`groups` with `group` on the
 * messages, `parent` for a second level) when the draft has them; else a mechanical grouping: consecutive runs of at most SEQ_BUDGET.group
 * messages (balanced), and, when that gives more than SEQ_BUDGET.group refs, runs of refs, so at most two levels. Returns the graph with its groups
 * and the ids folded on open (the top level). A graph within the budget is returned as it is with nothing folded. Pure.
 */
export function seqFold(g: any): { graph: any; fold: string[] } {
  if (g?.view !== "seq" || !(g.lanes ?? []).length) return { graph: g, fold: [] }
  const ids = new Set<string>(g.nodes.map((n: any) => n.id))
  const order: string[] = Array.isArray(g.flows?.[0]?.after) ? g.flows[0].after.filter((id: string) => ids.has(id)) : []
  const seen = new Set<string>(order)
  for (const n of [...g.nodes].sort((a: any, b: any) => (a.order ?? 1e9) - (b.order ?? 1e9))) if (!seen.has(n.id)) { seen.add(n.id); order.push(n.id) }
  const node = new Map<string, any>(g.nodes.map((n: any) => [n.id, n]))
  const msgs = order.filter((id) => node.get(id).kind !== "note")
  const over = msgs.length > SEQ_BUDGET.messages || ((g.lanes ?? []).length > SEQ_BUDGET.lanes && msgs.length > SEQ_BUDGET.group)
  if (!over) return { graph: g, fold: [] }
  const gids = new Set<string>((g.groups ?? []).map((x: any) => x.id))
  if (g.nodes.some((n: any) => n.group && gids.has(n.group))) {
    const top = (g.groups ?? []).filter((x: any) => !(x.parent && gids.has(x.parent)) && g.nodes.some((n: any) => n.group && gids.has(n.group)))
    return { graph: g, fold: top.map((x: any) => x.id).sort() }
  }
  const st = (list: any[]): string => (list.every((x) => x.status === "context") ? "context" : list.every((x) => x.status === "added") ? "added" : list.every((x) => x.status === "removed") ? "removed" : "changed")
  const chunk = <T,>(xs: T[], max: number): T[][] => { const k = Math.ceil(xs.length / max), size = Math.ceil(xs.length / k); const o: T[][] = []; for (let i = 0; i < xs.length; i += size) o.push(xs.slice(i, i + size)); return o }
  const short = (t: string): string => (t.length > 28 ? t.slice(0, 27).trimEnd() + "…" : t)
  const groups: any[] = [], member = new Map<string, string>()
  const mk = (id: string, label: string, members: any[]): any => ({ id, label, status: st(members), evidence: [], synthesized: true })
  const level1 = chunk(msgs, SEQ_BUDGET.group)
  const refs = level1.map((c, i) => { const a = msgs.indexOf(c[0]) + 1; const grp = mk("ref:" + (i + 1), a + "-" + (a + c.length - 1) + ": " + short(String(node.get(c[0]).label)), c.map((id) => node.get(id))); c.forEach((id) => member.set(id, grp.id)); groups.push(grp); return { grp, from: a, to: a + c.length - 1 } })
  const fold: string[] = []
  if (refs.length > SEQ_BUDGET.group) {
    chunk(refs, SEQ_BUDGET.group).forEach((c, i) => {
      const p = mk("ref:" + (i + 1) + "x", "Steps " + c[0].from + "-" + c[c.length - 1].to, c.flatMap((r) => level1[refs.indexOf(r)].map((id) => node.get(id))))
      groups.push(p); fold.push(p.id); c.forEach((r) => { r.grp.parent = p.id })
    })
  } else refs.forEach((r) => fold.push(r.grp.id))
  const nodes = g.nodes.map((n: any) => (member.has(n.id) ? { ...n, group: member.get(n.id) } : n))
  return { graph: { ...g, groups: [...(g.groups ?? []), ...groups], nodes }, fold: fold.sort() }
}

// ---- collapsed groups (VR-03) ----
/** Most collapsed ids one request may carry. */
export const COLLAPSE_MAX = 200
/**
 * The graph with the given groups drawn as one box each. Pure; unknown ids are ignored; an empty set returns `graph` itself.
 * A collapsed group becomes a node under its own id (`collapsed: true`, `members` = member nodes at any depth, label
 * "Name (n)", status = the group's, or `changed` for a context group that holds changes). Its members and subgroups go away.
 * Every edge that touched a hidden element is re-routed to the outermost collapsed box and aggregated per (source, target):
 * one edge keeps its id and data (its own, even an edge already between those two ends), several become `agg:source>target` labelled by aggLabel ("builds on ×n", "N links") (status = the common one, else
 * `changed`; `inferred` only when all are). An edge that ends inside one box on both sides is dropped.
 */
export function collapseGraph(graph: any, ids: string[]): any {
  const groups: any[] = graph.groups ?? []
  const gmap = new Map<string, any>(groups.map((x) => [x.id, x]))
  const want = new Set<string>(ids.filter((i) => gmap.has(i)))
  if (!want.size) return graph
  const top = (start: string | undefined): string | undefined => {
    let t: string | undefined
    let p = start
    for (let n = 0; p && n < 100; n++) { if (want.has(p)) t = p; p = gmap.get(p)?.parent }
    return t
  }
  const repOf = (id: string, isNode: boolean, g?: string): string => (isNode ? top(g) : top(id)) ?? id
  const nodeRep = new Map<string, string>()
  for (const n of graph.nodes) nodeRep.set(n.id, repOf(n.id, true, n.group))
  const rep = (id: string): string => nodeRep.get(id) ?? (gmap.has(id) ? repOf(id, false) : id)
  const stats = new Map<string, { n: number; added: number; changed: number; removed: number; kinds: string[] }>()
  for (const w of want) stats.set(w, { n: 0, added: 0, changed: 0, removed: 0, kinds: [] })
  for (const n of graph.nodes) {
    const r = nodeRep.get(n.id)!
    const s = r !== n.id ? stats.get(r) : undefined
    if (s) { s.n++; s.kinds.push(String(n.kind ?? "item")); if (n.status in s) (s as any)[n.status]++ }
  }
  const boxNode = (w: string): any => {
    const g = gmap.get(w), s = stats.get(w)!
    const status = g.status === "context" && s.added + s.changed + s.removed > 0 ? "changed" : g.status
    const parts = (["added", "changed", "removed"] as const).filter((k) => s[k]).map((k) => s[k] + " " + k)
    const out: any = { id: w, label: g.label + " (" + s.n + ")", kind: "group", status, evidence: g.evidence ?? [], collapsed: true, members: s.n, member_kinds: s.kinds,
      detail: { after: "Collapsed group of " + s.n + " element" + (s.n === 1 ? "" : "s") + (parts.length ? ": " + parts.join(", ") : "") + ". Click to open it." } }
    if (g.parent && gmap.has(g.parent)) out.group = g.parent
    if (g.label_source) out.label_source = g.label_source
    if (graph.view === "seq") {
      // A folded ref: a band across the lanes its messages touch, labelled with the group and the number of messages (notes do not count).
      const mem = graph.nodes.filter((n: any) => nodeRep.get(n.id) === w && n.id !== w)
      const lanesIn = new Set<string>()
      for (const n of mem) { if (n.lane) lanesIn.add(n.lane); const r = seqReceiver(n); if (r) lanesIn.add(r) }
      const msgN = mem.filter((n: any) => n.kind !== "note").length
      out.label = g.label; out.members = msgN
      out.lane = mem.find((n: any) => n.lane)?.lane
      out.seq = { ref: true, over: [...lanesIn] }
    }
    return out
  }
  const nodes: any[] = []
  const placed = new Set<string>()
  for (const n of graph.nodes) {
    const r = nodeRep.get(n.id)!
    if (r === n.id) nodes.push(n)
    else if (!placed.has(r)) { placed.add(r); nodes.push(boxNode(r)) }
  }
  for (const w of want) if (!placed.has(w) && rep(w) === w) nodes.push(boxNode(w))
  const keptGroups = groups.filter((x) => !want.has(x.id) && rep(x.id) === x.id)
  const bucket = new Map<string, any[]>()
  for (const e of graph.edges) {
    const s = rep(e.source), t = rep(e.target)
    if (s === t && (s !== e.source || t !== e.target)) continue
    const k = s + "\u0000" + t
    if (!bucket.has(k)) bucket.set(k, [])
    bucket.get(k)!.push(e)
  }
  const out: any[] = [...bucket.entries()].map(([k, list]) => {
    const [s, t] = k.split("\u0000")
    if (list.length === 1) return list[0].source === s && list[0].target === t ? list[0] : { ...list[0], source: s, target: t }
    const sts = new Set(list.map((x) => x.status))
    return { id: "agg:" + s + ">" + t, source: s, target: t, kind: "aggregate", label: aggLabel(list), status: sts.size === 1 ? [...sts][0] : "changed",
      resolution: list.every((x) => (x.resolution ?? "static") === "inferred") ? "inferred" : "static", count: list.length,
      evidence: list.flatMap((x) => x.evidence ?? []).slice(0, 50) }
  })
  const res = { ...graph, groups: keptGroups, nodes, edges: out.length > MERGE_ABOVE ? mergeDirections(out, nodes) : out }
  if (graph.view === "seq") {
    // The order of a sequence is its flow list: a folded ref takes the place of its first message; a frame's ends move to the ref that holds them.
    const list = (l: unknown) => { if (!Array.isArray(l)) return l; const o: string[] = [], d = new Set<string>(); for (const id of l) { const r = nodeRep.get(id) ?? id; if (r !== id) { if (d.has(r)) continue; d.add(r) } o.push(r) } return o }
    if (Array.isArray(graph.flows)) res.flows = graph.flows.map((f: any) => ({ ...f, ...(f.before !== undefined ? { before: list(f.before) } : {}), ...(f.after !== undefined ? { after: list(f.after) } : {}) }))
    if (Array.isArray(graph.frames)) res.frames = graph.frames.map((f: any) => ({ ...f, first: nodeRep.get(f.first) ?? f.first, last: nodeRep.get(f.last) ?? f.last }))
  }
  return res
}

/** Longest edge label the page draws (graph.schema.json). */
export const EDGE_LABEL_MAX = 40
/** A collapsed graph with more edges than this folds both directions of a pair into one edge (a dense folded map, scenario VR-10). */
export const MERGE_ABOVE = 8
const KIND_VERB: Record<string, string> = { depends: "builds on", calls: "calls", contains: "contains" }
const clip = (s: string): string => (s.length > EDGE_LABEL_MAX ? s.slice(0, EDGE_LABEL_MAX - 1) + "…" : s)
/**
 * What an aggregate says, as one phrase: the base label once and the total count ("builds on ×5"). Merged edges that carry different labels
 * read "<most common label> +N more" (N = the merged edges with another label). With no usable label, the shared kind's verb, else "N links".
 * Edges that are aggregates already count for their `count`.
 */
export function aggLabel(list: any[]): string {
  const total = list.reduce((a, x) => a + (x.count ?? 1), 0)
  const tally = new Map<string, number>()
  for (const x of list) { const v = verbOf(x, false); if (v) tally.set(v, (tally.get(v) ?? 0) + (x.count ?? 1)) }
  if (tally.size) {
    const [top, n] = [...tally.entries()].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))[0]
    return clip(tally.size === 1 && n === total ? top + " ×" + total : top + " +" + (total - n) + " more")
  }
  const kinds = new Set(list.map((x) => x.kind))
  const verb = kinds.size === 1 ? KIND_VERB[[...kinds][0]] : ""
  return verb ? clip(verb + " ×" + total) : total + " links"
}

/** The words of an edge without its count: "builds on" for "builds on ×3"; "" for "N links" or a bare number (or, with `byKind`, the kind's verb). */
const verbOf = (e: any, byKind = true): string => {
  const l = typeof e.label === "string" ? e.label.replace(/ ×\d+$/, "").trim() : ""
  return l && !/^\d+( links)?$/.test(l) && !l.startsWith("×") && !/ \+\d+ more$/.test(l) ? l : byKind ? KIND_VERB[e.kind] ?? "" : ""
}

/**
 * Fold the two directions of one pair of boxes into a single edge `agg:a<>b` (source = the end listed first in the graph), drawn with an arrow at
 * both ends. `counts` = [a to b, b to a] keeps both numbers, the label shows the total ("builds on ×5"), the evidence of both sides stays.
 */
function mergeDirections(edges: any[], nodes: any[]): any[] {
  const order = new Map<string, number>(nodes.map((n, i) => [n.id, i]))
  const by = new Map<string, any>(edges.map((e) => [e.source + "\u0000" + e.target, e]))
  const done = new Set<any>()
  const res: any[] = []
  for (const e of edges) {
    if (done.has(e)) continue
    const back = by.get(e.target + "\u0000" + e.source)
    if (!back || back === e) { res.push(e); continue }
    done.add(e); done.add(back)
    const [f, b] = (order.get(e.source) ?? 0) <= (order.get(e.target) ?? 0) ? [e, back] : [back, e]
    const cf = f.count ?? 1, cb = b.count ?? 1
    const sts = new Set([f.status, b.status])
    res.push({ id: "agg:" + f.source + "<>" + f.target, source: f.source, target: f.target, kind: "aggregate", bidirectional: true, counts: [cf, cb],
      label: aggLabel([f, b]), status: sts.size === 1 ? [...sts][0] : "changed",
      resolution: f.resolution === "inferred" && b.resolution === "inferred" ? "inferred" : "static", count: cf + cb,
      evidence: [...(f.evidence ?? []), ...(b.evidence ?? [])].slice(0, 50) })
  }
  return res
}

/**
 * L1 and seq give the order of its steps in `flows` (before and after lists), not as edges. Each step after the next in a flow gets
 * an edge, so the layout runs the flow top to bottom and the page draws the arrows: `context` when the pair is in both lists,
 * `added` when only in the after list, `removed` when only in the before list. A pair an edge of the file already joins is left alone.
 */
export function withFlowEdges(g: any): any {
  if (!isLaneView(g.view) || !Array.isArray(g.flows) || !g.flows.length) return g
  const nodes = new Set<string>(g.nodes.map((n: any) => n.id))
  const have = new Set<string>(g.edges.map((e: any) => e.source + "\u0000" + e.target))
  const added: any[] = []
  for (const f of g.flows) {
    const pairs = (l: unknown) => { const a = Array.isArray(l) ? l.filter((x) => nodes.has(x)) : []; return a.slice(1).map((t, i) => a[i] + "\u0000" + t) }
    const before = new Set(pairs(f.before)), after = pairs(f.after)
    const seq = [...after, ...[...before].filter((k) => !after.includes(k))]
    for (const k of seq) {
      if (have.has(k)) continue
      have.add(k)
      const [source, target] = k.split("\u0000")
      added.push({ id: "flow:" + (f.id ?? "") + ":" + source + "->" + target, source, target, kind: "flow", status: !after.includes(k) ? "removed" : before.has(k) ? "context" : "added", evidence: Array.isArray(f.evidence) ? f.evidence : [], derived: true })
    }
  }
  return added.length ? { ...g, edges: [...g.edges, ...added] } : g
}

/** A parsed graph file with `collapsed` groups drawn as boxes, and its layout. Shared by the dossier views and the committed maps. */
export async function collapseLoaded(g: any, view: string, collapsed: string[]): Promise<{ graph: any; layout: Layout; collapsed: string[] }> {
  if (checkGraph(g, view).some((i) => i.code !== "dangling_edge")) throw new Error(view + " is not a valid graph")
  const ids = [...new Set(collapsed)].slice(0, COLLAPSE_MAX)
  const clean = stripDollar(g)
  const known = new Set<string>([...(clean.groups ?? []).map((x: any) => x.id), ...clean.nodes.map((x: any) => x.id), ...(clean.lanes ?? []).map((x: any) => x.id)])
  clean.edges = clean.edges.filter((e: any) => known.has(e.source) && known.has(e.target))
  const base = view === "seq" ? seqFold(clean).graph : clean
  const flowed = withFlowEdges(base)
  // A lane view has no foldable groups, except a sequence diagram: its groups are refs.
  const lanes = isLaneView(view) && view !== "seq" && (clean.lanes ?? []).length > 0
  const use = lanes ? [] : ids.filter((i) => (base.groups ?? []).some((x: any) => x.id === i))
  const graph = collapseGraph(flowed, use)
  return { graph, layout: await layoutGraph(graph), collapsed: use }
}

/** One view of a dossier directory with `collapsed` groups drawn as boxes, and its layout (cached on the collapsed graph's hash). */
export async function collapsedView(dir: string, view: string, collapsed: string[]): Promise<{ graph: any; layout: Layout; collapsed: string[] }> {
  const file = viewFile(dir, view)
  if (!file) throw new Error("view must be L0, L1, L2, decision, arch:<stem> or seqpreview:<stem>")
  if (!existsSync(file) || !statSync(file).isFile()) throw new Error("no " + view + " diagram")
  const g = JSON.parse(readFileSync(file, "utf8"))
  if (archStemOf(view) !== null || previewStemOf(view) !== null) {
    if (!ARCH_VIEWS.has(g?.view)) throw new Error(view + " must be a c1, c4 or seq graph")
    return collapseLoaded(g, g.view, collapsed)
  }
  return collapseLoaded(g, view, collapsed)
}

// ---- the three files of a dossier ----
export const VR_VIEWS = ["L0", "L1", "L2"] as const
/** The decision flow file of a dossier directory (decision.json): a fourth tab, drawn from the file when it exists. It is never an architecture draft and is never promoted. */
export const DECISION_VIEW = "decision"
export const vrDir = (root: string, dossier: string): string => join(root, ".discovery", "visual-review", dossier)

// ---- the architecture-impact diagrams: the NEW diagrams the dossier adds, drafted in <dir>/arch/<stem>.json ----
export const ARCH_DIR = "arch"
/** Views an architecture draft may have: the context (c1) and class (c4) diagrams and a sequence diagram. */
export const ARCH_VIEWS = new Set(["c1", "c4", "seq"])
/** A stem is a plain file name part (no dot, no slash): it cannot leave the arch folder. */
export const ARCH_STEM = /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/
/** The stem of an `arch:<stem>` diagram name, or null for anything else (L0, L1, L2, a malformed stem). */
export const archStemOf = (d: unknown): string | null => typeof d === "string" && d.startsWith("arch:") && ARCH_STEM.test(d.slice(5)) ? d.slice(5) : null
/** The stems of the regular files `<stem>.json` in <dir>/arch (symlinks and other names are ignored), sorted. */
export function archStems(dir: string): string[] {
  const folder = join(dir, ARCH_DIR)
  try {
    if (!lstatSync(folder).isDirectory()) return []
    return readdirSync(folder).filter((f) => f.endsWith(".json") && ARCH_STEM.test(f.slice(0, -5)) && lstatSync(join(folder, f)).isFile()).map((f) => f.slice(0, -5)).sort()
  } catch { return [] }
}
// ---- the auto-drafted sequence previews: <dir>/seq-preview/<stem>.json, written by `vr_promote.py --shadow-all` when the driver vr_promote_preview is on ----
export const PREVIEW_DIR = "seq-preview"
/** The view name of a sequence preview: `seqpreview:<stem>`. It takes verdicts and is part of the approval (the sequence part is mandatory); it is never promoted into docs/architecture. */
export const PREVIEW_PREFIX = "seqpreview:"
export const previewStemOf = (d: unknown): string | null => typeof d === "string" && d.startsWith(PREVIEW_PREFIX) && ARCH_STEM.test(d.slice(PREVIEW_PREFIX.length)) ? d.slice(PREVIEW_PREFIX.length) : null
/** The stems of the regular files `<stem>.json` in <dir>/seq-preview (symlinks and other names are ignored), sorted. */
export function previewStems(dir: string): string[] {
  const folder = join(dir, PREVIEW_DIR)
  try {
    if (!lstatSync(folder).isDirectory()) return []
    return readdirSync(folder).filter((f) => f.endsWith(".json") && ARCH_STEM.test(f.slice(0, -5)) && lstatSync(join(folder, f)).isFile()).map((f) => f.slice(0, -5)).sort()
  } catch { return [] }
}
/** The file of a view of the dossier directory: `L0`/`L1`/`L2`, `arch:<stem>` when that stem is a file in arch/, or `seqpreview:<stem>` when it is a file in seq-preview/. null for any other name. */
export function viewFile(dir: string, view: string): string | null {
  if ((VR_VIEWS as readonly string[]).includes(view) || view === DECISION_VIEW) return join(dir, view.toLowerCase() + ".json")
  const stem = archStemOf(view)
  if (stem !== null) return archStems(dir).includes(stem) ? join(dir, ARCH_DIR, stem + ".json") : null
  const prev = previewStemOf(view)
  return prev !== null && previewStems(dir).includes(prev) ? join(dir, PREVIEW_DIR, prev + ".json") : null
}
/** Whether the dossier directory holds a decision.json (a regular file). */
export const hasDecision = (dir: string): boolean => { try { return lstatSync(join(dir, DECISION_VIEW + ".json")).isFile() } catch { return false } }
/** The views a review covers, in tab order: L0, the decision flow when decision.json exists, the sequence previews, L2, then one `arch:<stem>` per draft in arch/. Every one needs the owner's verdict. L1 is no review view: it is hidden input to the sequence previews. */
export const reviewViews = (dir: string): string[] => tabViews(dir)
/** The views the page draws, in tab order: L0, the decision flow when decision.json exists, the sequence previews (seq-preview/), L2, then the architecture drafts. Every one of them takes verdicts. No L1 (Flow) tab. */
export const tabViews = (dir: string): string[] => [VR_VIEWS[0], ...(hasDecision(dir) ? [DECISION_VIEW] : []), ...previewStems(dir).map((s) => PREVIEW_PREFIX + s), VR_VIEWS[2], ...archStems(dir).map((s) => "arch:" + s)]

/** Whether `root` holds a visual-review folder for the dossier with at least one of l0/l1/l2/decision.json. */
export const hasVisualReview = (root: string, dossier: string): boolean => VR_VIEWS.some((v) => existsSync(join(vrDir(root, dossier), v.toLowerCase() + ".json"))) || hasDecision(vrDir(root, dossier))

/**
 * Read, validate and lay out l0/l1/l2.json of one dossier directory. A missing file is a null view; a broken one carries
 * its issues and no layout. `review.json` (VR-04) is noted and otherwise ignored.
 */
export async function visualReview(dir: string, dossier: string): Promise<VisualReview> {
  const res: VisualReview = { dossier, dir, rev: "", views: { L0: null, L1: null, L2: null }, issues: [], hasReview: existsSync(join(dir, "review.json")) }
  const h = createHash("sha256")
  const previews = previewStems(dir).map((s) => PREVIEW_PREFIX + s)
  // L1 (l1.json) is no tab and no review view: the scripts still author and validate it, the sequence previews derive from it.
  for (const v of [...new Set([...tabViews(dir), ...previews])]) {
    const file = viewFile(dir, v)!
    if (!existsSync(file)) continue
    const isPreview = previewStemOf(v) !== null
    const isArch = archStemOf(v) !== null || isPreview
    const out: ViewResult = { file: isPreview ? PREVIEW_DIR + "/" + v.slice(PREVIEW_PREFIX.length) + ".json" : isArch ? ARCH_DIR + "/" + v.slice(5) + ".json" : v.toLowerCase() + ".json", graph: null, layout: null, issues: [] }
    if (isPreview) out.preview = true
    res.views[v] = out
    let g: any
    try {
      if (!statSync(file).isFile()) throw new Error("not a file")
      const text = readFileSync(file, "utf8")
      h.update(v + ":" + text)
      g = JSON.parse(text)
    } catch (e) { out.issues.push({ code: "unreadable", where: "", message: "cannot read " + out.file + ": " + (e as Error).message }); continue }
    out.issues.push(...checkGraph(g, isArch ? undefined : v))
    if (isPreview && !out.issues.length && g.view !== "seq") out.issues.push({ code: "view", where: "view", message: "a sequence preview must have view seq, not " + g.view })
    else if (isArch && !out.issues.length && !ARCH_VIEWS.has(g.view)) out.issues.push({ code: "view", where: "view", message: "an architecture draft must have view c1, c4 or seq, not " + g.view })
    if (isPreview && typeof g?.meta?.auto_draft === "string") out.note = g.meta.auto_draft
    // A dangling edge is dropped by the layout and reported; every other issue means no layout.
    const fatal = out.issues.some((i) => i.code !== "dangling_edge")
    if (typeof g?.title === "string") out.title = g.title
    if (fatal) continue
    const clean = stripDollar(g)
    // The dangling edges are found from the id sets, not by parsing the issue messages (an id may hold spaces).
    const known = new Set<string>([...(clean.groups ?? []), ...(clean.lanes ?? []), ...clean.nodes].map((x: any) => x.id))
    clean.edges = clean.edges.filter((e: any) => known.has(e.source) && known.has(e.target))
    out.view = clean.view
    // A sequence over the budget opens folded (refs); the page asks for the folded layout, the unfolded one is what Expand all shows.
    const sf = seqFold(clean)
    out.graph = withFlowEdges(sf.graph)
    if (sf.fold.length) out.collapsed = sf.fold
    try { out.layout = await layoutGraph(out.graph); out.issues.push(...checkLayout(out.graph, out.layout)) } catch (e) { out.issues.push({ code: "layout_failed", where: "", message: (e as Error).message }) }
  }
  res.rev = h.digest("hex").slice(0, 16)
  res.issues = Object.keys(res.views).flatMap((v) => (res.views[v]?.issues ?? []).map((i) => ({ ...i, where: v + (i.where ? "." + i.where : "") })))
  return res
}
