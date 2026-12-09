// The TypeScript compiler half of scripts/code_nav.py. code_nav.py runs it with bun (else node) when the target
// repository has `typescript` (with its JavaScript API) in a node_modules between the file and the repository root.
// One request as JSON on stdin, one answer as JSON on stdout. Offsets are UTF-16 code units, as the compiler counts
// them; code_nav.py converts them.
//
//   {"op":"parse","ts":"<typescript.js>","files":[...]}
//       -> {"files": {"<path>": {"items": [Item...]} | {"error": "..."}}}
//   {"op":"callers","ts":"<typescript.js>","file":F,"pos":N}
//       -> {"project": "<tsconfig.json or null>", "files": [program files], "sites": [{"file","line"}]}
//          the incoming calls of the declaration at F:N, from the LanguageService of the tsconfig nearest F
//   {"op":"references","ts":"<typescript.js>","file":F,"pos":N}
//       -> {"project": ..., "files": [...], "sites": [{"file","line"}]}
//          the uses of the property, field, accessor or constant declared at F:N (findReferences: member access and
//          destructuring included), the declarations themselves left out
//   {"op":"check","ts":"<typescript.js>","file":F,"text":"..."}  -> {"errors": ["line N: message", ...]}  (syntax only)
//
// Item: {kind, name, qname, head, attr, sig_start, sig_end, end, open, docs: [[s,e]...], children: [Item...], aliases}
// Runs under bun or node; standard library only, plus the typescript module it is given.
import { createRequire } from "node:module"
import { readFileSync } from "node:fs"
import { dirname, resolve } from "node:path"

const require = createRequire(import.meta.url)
const input = JSON.parse(readFileSync(0, "utf8"))
const ts = require(input.ts)

function kindOfScript(file) {
  const f = file.toLowerCase()
  if (f.endsWith(".tsx")) return ts.ScriptKind.TSX
  if (f.endsWith(".jsx")) return ts.ScriptKind.JSX
  if (/\.(m|c)?js$/.test(f)) return ts.ScriptKind.JS
  return ts.ScriptKind.TS
}

const sourceOf = (file, text) => ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, kindOfScript(file))

function docsOf(text, node) {
  const out = []
  for (const r of ts.getLeadingCommentRanges(text, node.pos) ?? []) {
    const t = text.slice(r.pos, r.end)
    if (r.kind === ts.SyntaxKind.MultiLineCommentTrivia && t.startsWith("/**") && !t.startsWith("/***") && t !== "/**/") out.push([r.pos, r.end])
  }
  return out
}

const isDecorator = (m) => m.kind === ts.SyntaxKind.Decorator
const decorators = (node) => (node.modifiers ?? []).filter(isDecorator)

function nameText(sf, node) {
  const n = node.name
  if (!n) return ""
  if (ts.isIdentifier(n) || ts.isPrivateIdentifier(n) || ts.isStringLiteral(n) || ts.isNumericLiteral(n)) return n.text
  return n.getText(sf)
}

function rtrim(text, p) {
  while (p > 0 && /\s/.test(text[p - 1])) p--
  return p
}

function base(sf, node, kind, name, prefix, docNode = node) {
  const text = sf.text
  const attr = node.getStart(sf)
  const decs = decorators(node)
  let sig = attr
  if (decs.length) {
    sig = decs[decs.length - 1].end
    while (sig < text.length && /\s/.test(text[sig])) sig++
  }
  const docs = docsOf(text, docNode)
  const head = Math.min(attr, ...docs.map((d) => d[0]))
  return { kind, name, qname: prefix + name, head, attr, sig_start: sig, sig_end: node.end, end: node.end, open: null, docs, children: [], aliases: [] }
}

const braceAfter = (sf, node, from) => {
  const i = sf.text.indexOf("{", from)
  return i < 0 || i >= node.end ? null : i
}

function fnLike(sf, node, kind, name, prefix, docNode) {
  const it = base(sf, node, kind, name, prefix, docNode)
  if (node.body) {
    const b = node.body.getStart(sf)
    if (ts.isBlock(node.body)) {
      it.open = b
      it.sig_end = rtrim(sf.text, b)
    } else it.sig_end = rtrim(sf.text, b) // an arrow's expression body: the signature runs through `=>`
  }
  return it
}

// Overloads (bodiless signatures, then the implementation) are one item: head of the first, end of the last.
function mergeOverloads(items) {
  const out = []
  for (const it of items) {
    const prev = out[out.length - 1]
    if (prev && prev.qname === it.qname && prev._overload && ["function", "method", "constructor"].includes(it.kind)) {
      prev.end = it.end
      prev.sig_end = it.sig_end
      prev.open = it.open
      prev.docs = prev.docs.concat(it.docs)
      prev._overload = it.open === null && it.sig_end === it.end
      continue
    }
    it._overload = ["function", "method", "constructor"].includes(it.kind) && it.open === null && it.sig_end === it.end
    out.push(it)
  }
  for (const it of out) delete it._overload
  // get/set pairs share a name: both stay reachable as `X.name:get` / `X.name:set`
  const count = new Map()
  for (const it of out) if (it.kind === "get" || it.kind === "set") count.set(it.qname, (count.get(it.qname) ?? 0) + 1)
  for (const it of out)
    if ((it.kind === "get" || it.kind === "set") && count.get(it.qname) > 1) {
      it.aliases.push(`${it.qname}:${it.kind}`)
      it.qname = `${it.qname}:${it.kind}`
    }
  return out
}

function isFnInit(e) {
  while (e && (ts.isParenthesizedExpression(e) || ts.isAsExpression(e) || ts.isSatisfiesExpression?.(e))) e = e.expression
  return e && (ts.isArrowFunction(e) || ts.isFunctionExpression(e)) ? e : null
}

function members(sf, node, prefix) {
  const out = []
  for (const m of node.members ?? []) {
    let it
    if (ts.isConstructorDeclaration(m)) it = fnLike(sf, m, "constructor", "constructor", prefix)
    else if (ts.isMethodDeclaration(m) || ts.isMethodSignature(m)) it = fnLike(sf, m, "method", nameText(sf, m), prefix)
    else if (ts.isGetAccessorDeclaration(m)) it = fnLike(sf, m, "get", nameText(sf, m), prefix)
    else if (ts.isSetAccessorDeclaration(m)) it = fnLike(sf, m, "set", nameText(sf, m), prefix)
    else if (ts.isPropertyDeclaration(m) || ts.isPropertySignature(m)) {
      const fn = m.initializer ? isFnInit(m.initializer) : null
      if (fn) {
        it = fnLike(sf, fn, "method", nameText(sf, m), prefix)
        const whole = base(sf, m, "method", nameText(sf, m), prefix)
        Object.assign(it, { head: whole.head, attr: whole.attr, sig_start: whole.sig_start, end: m.end, docs: whole.docs })
      } else it = base(sf, m, "property", nameText(sf, m), prefix)
    } else if (ts.isIndexSignatureDeclaration(m)) it = base(sf, m, "index", "[index]", prefix)
    else if (ts.isCallSignatureDeclaration(m) || ts.isConstructSignatureDeclaration(m)) it = base(sf, m, "call", "()", prefix)
    else if (ts.isClassStaticBlockDeclaration?.(m)) continue
    else if (ts.isEnumMember(m)) continue
    else continue
    out.push(it)
  }
  return mergeOverloads(out)
}

function container(sf, node, kind, name, prefix) {
  const it = base(sf, node, kind, name, prefix)
  const open = node.members ? node.members.pos - 1 : null
  if (open !== null && sf.text[open] === "{") {
    it.open = open
    it.sig_end = rtrim(sf.text, open)
  } else if (open !== null) {
    const b = braceAfter(sf, node, it.sig_start)
    if (b !== null) {
      it.open = b
      it.sig_end = rtrim(sf.text, b)
    }
  }
  if (kind !== "enum") it.children = members(sf, node, it.qname + ".")
  return it
}

function statements(sf, list, prefix) {
  const out = []
  for (const s of list) {
    if (ts.isFunctionDeclaration(s)) out.push(fnLike(sf, s, "function", s.name ? s.name.text : "default", prefix))
    else if (ts.isClassDeclaration(s)) out.push(container(sf, s, "class", s.name ? s.name.text : "default", prefix))
    else if (ts.isInterfaceDeclaration(s)) out.push(container(sf, s, "interface", s.name.text, prefix))
    else if (ts.isEnumDeclaration(s)) out.push(container(sf, s, "enum", s.name.text, prefix))
    else if (ts.isTypeAliasDeclaration(s)) out.push(base(sf, s, "type", s.name.text, prefix))
    else if (ts.isModuleDeclaration(s)) {
      let body = s.body
      let name = s.name.getText(sf)
      while (body && ts.isModuleDeclaration(body)) {
        name += "." + body.name.getText(sf)
        body = body.body
      }
      const it = base(sf, s, "namespace", name.replace(/^["']|["']$/g, ""), prefix)
      if (body && ts.isModuleBlock(body)) {
        it.open = body.getStart(sf)
        it.sig_end = rtrim(sf.text, it.open)
        it.children = statements(sf, body.statements, it.qname + ".")
      }
      out.push(it)
    } else if (ts.isVariableStatement(s)) {
      const flags = s.declarationList.flags
      const kw = flags & ts.NodeFlags.Const ? "const" : flags & ts.NodeFlags.Let ? "let" : "var"
      const decls = s.declarationList.declarations
      for (const d of decls) {
        if (!ts.isIdentifier(d.name)) continue
        const fn = d.initializer ? isFnInit(d.initializer) : null
        const cls = d.initializer && ts.isClassExpression(d.initializer) ? d.initializer : null
        const one = decls.length === 1
        const whole = base(sf, s, kw, d.name.text, prefix)
        let it
        if (fn) {
          it = fnLike(sf, fn, "function", d.name.text, prefix)
          Object.assign(it, { head: whole.head, attr: whole.attr, sig_start: one ? whole.sig_start : d.getStart(sf), end: one ? s.end : d.end, docs: whole.docs })
        } else if (cls) {
          it = container(sf, cls, "class", d.name.text, prefix)
          Object.assign(it, { head: whole.head, attr: whole.attr, sig_start: whole.sig_start, end: s.end, docs: whole.docs })
        } else {
          it = whole
          if (!one) Object.assign(it, { sig_start: d.getStart(sf), sig_end: d.end, end: d.end })
        }
        out.push(it)
      }
    } else if (ts.isExportDeclaration(s)) {
      const from = s.moduleSpecifier ? ` from ${s.moduleSpecifier.getText(sf)}` : ""
      if (s.exportClause && ts.isNamedExports(s.exportClause))
        for (const e of s.exportClause.elements) out.push(base(sf, s, "re-export", e.name.text, prefix))
      else if (s.exportClause && ts.isNamespaceExport(s.exportClause)) out.push(base(sf, s, "re-export", s.exportClause.name.text, prefix))
      else out.push(base(sf, s, "re-export", `*${from}`, prefix))
    } else if (ts.isExportAssignment(s)) {
      const fn = isFnInit(s.expression)
      out.push(fn ? Object.assign(fnLike(sf, fn, "function", "default", prefix), (({ head, attr, sig_start, docs }) => ({ head, attr, sig_start, end: s.end, docs }))(base(sf, s, "default", "default", prefix))) : base(sf, s, "default", "default", prefix))
    }
  }
  return mergeOverloads(out)
}

function parse(files) {
  const res = {}
  for (const f of files) {
    try {
      const text = readFileSync(f, "utf8").replace(/^﻿/, "")
      const sf = sourceOf(f, text)
      res[f] = { items: statements(sf, sf.statements, "") }
    } catch (e) {
      res[f] = { error: String(e?.message ?? e) }
    }
  }
  return { files: res }
}

function check(file, text) {
  const sf = sourceOf(file, text)
  return { errors: (sf.parseDiagnostics ?? []).map((d) => `line ${sf.getLineAndCharacterOfPosition(d.start).line + 1}: ${ts.flattenDiagnosticMessageText(d.messageText, " ")}`) }
}

function service(file) {
  const abs = resolve(file)
  const config = ts.findConfigFile(dirname(abs), ts.sys.fileExists, "tsconfig.json")
  let options = { allowJs: true, jsx: ts.JsxEmit.Preserve }
  let names = [abs]
  if (config) {
    const parsed = ts.getParsedCommandLineOfConfigFile(config, {}, { ...ts.sys, onUnRecoverableConfigFileDiagnostic: () => {} })
    if (parsed) {
      options = parsed.options
      names = parsed.fileNames.includes(abs) ? parsed.fileNames : parsed.fileNames.concat(abs)
    }
  }
  const host = {
    getScriptFileNames: () => names,
    getScriptVersion: () => "0",
    getScriptSnapshot: (f) => (ts.sys.fileExists(f) ? ts.ScriptSnapshot.fromString(ts.sys.readFile(f) ?? "") : undefined),
    getCurrentDirectory: () => (config ? dirname(config) : dirname(abs)),
    getCompilationSettings: () => options,
    getDefaultLibFileName: (o) => ts.getDefaultLibFilePath(o),
    fileExists: ts.sys.fileExists,
    readFile: ts.sys.readFile,
    readDirectory: ts.sys.readDirectory,
    directoryExists: ts.sys.directoryExists,
    getDirectories: ts.sys.getDirectories,
  }
  return { abs, config, names, ls: ts.createLanguageService(host, ts.createDocumentRegistry()) }
}

function references(file, pos) {
  const { abs, config, names, ls } = service(file)
  const sites = []
  const seen = new Set()
  for (const group of ls.findReferences(abs, pos) ?? []) {
    for (const r of group.references) {
      if (r.isDefinition) continue
      const sf = ls.getProgram().getSourceFile(r.fileName)
      const line = sf ? sf.getLineAndCharacterOfPosition(r.textSpan.start).line + 1 : 0
      const key = `${r.fileName}:${line}`
      if (seen.has(key)) continue
      seen.add(key)
      sites.push({ file: r.fileName, line })
    }
  }
  return { project: config ?? null, files: names, sites }
}

function callers(file, pos) {
  const { abs, config, names, ls } = service(file)
  const sites = []
  const seen = new Set()
  let prepared = ls.prepareCallHierarchy(abs, pos)
  prepared = Array.isArray(prepared) ? prepared : prepared ? [prepared] : []
  for (const item of prepared) {
    for (const c of ls.provideCallHierarchyIncomingCalls(item.file, item.selectionSpan.start)) {
      const sf = ls.getProgram().getSourceFile(c.from.file)
      for (const span of c.fromSpans) {
        const line = sf ? sf.getLineAndCharacterOfPosition(span.start).line + 1 : 0
        const key = `${c.from.file}:${line}`
        if (seen.has(key)) continue
        seen.add(key)
        sites.push({ file: c.from.file, line })
      }
    }
  }
  return { project: config ?? null, files: names, sites }
}

let out
if (input.op === "parse") out = parse(input.files)
else if (input.op === "callers") out = callers(input.file, input.pos)
else if (input.op === "references") out = references(input.file, input.pos)
else if (input.op === "check") out = check(input.file, input.text)
else out = { error: `unknown op ${input.op}` }
process.stdout.write(JSON.stringify(out))
