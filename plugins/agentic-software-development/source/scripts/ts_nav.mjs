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
//   {"op":"semantics","ts":"<typescript.js>","files":{F:[line...]},"limit":N}
//       -> {"discarded": [{"file","line","callee","returns","awaited","declared"}],
//           "write_only": [{"file","line","name","owner","writes","test_reads","project"}],
//           "unmeasured": [{"file","why"}], "programs": {"<tsconfig or empty>": [source files of its program]},
//           "calls": N, "props": N, "props_searched": N,
//           "unresolved": {"<tsconfig or empty>": N}}   (imports of the given files the checker cannot name, per program;
//                                                        such a program gets no write_only search)
//          two facts the type checker has and a text scan does not, for the given (added) lines of each file: a call
//          statement that drops the outcome its own-repository callee returns (boolean, a Result, a union of shapes
//          told apart by one literal property), and a property of a declared type that is written and never read in
//          the program of the nearest tsconfig. One program per tsconfig; at most `limit` properties are searched.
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

function service(file, more = []) {
  const abs = resolve(file)
  const config = ts.findConfigFile(dirname(abs), ts.sys.fileExists, "tsconfig.json")
  let options = { allowJs: true, jsx: ts.JsxEmit.Preserve }
  let names = [abs, ...more]
  if (config) {
    const parsed = ts.getParsedCommandLineOfConfigFile(config, {}, { ...ts.sys, onUnRecoverableConfigFileDiagnostic: () => {} })
    if (parsed) {
      options = parsed.options
      const have = new Set(parsed.fileNames)
      names = parsed.fileNames.concat(names.filter((n) => !have.has(n)))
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

const TEST_FILE = /(^|[\\/])(tests?|__tests__|__mocks__|e2e|fixtures|stories)[\\/]|\.(spec|test|stories|e2e)\.[cm]?[jt]sx?$/
const inRepo = (sf) => !sf.isDeclarationFile && !/[\\/]node_modules[\\/]/.test(sf.fileName)
const clip = (text, n) => (text.length > n ? text.slice(0, n - 1) + "…" : text).replace(/\s+/g, " ")

// "" unless a caller must read this type: boolean, a Result, or a union of shapes told apart by one literal property.
function outcomeOf(checker, type, at) {
  if (type.flags & ts.TypeFlags.Boolean) return "boolean"
  const alias = type.aliasSymbol?.name ?? ""
  if (/(Result|Outcome)$/.test(alias)) return clip(checker.typeToString(type), 70)
  if (!type.isUnion()) return ""
  const shapes = type.types.filter((m) => !(m.flags & (ts.TypeFlags.Undefined | ts.TypeFlags.Null | ts.TypeFlags.Void)))
  if (shapes.length < 2 || !shapes.every((m) => m.flags & ts.TypeFlags.Object)) return ""
  for (const p of shapes[0].getProperties()) {
    const values = shapes.map((m) => {
      const q = m.getProperty(p.name)
      if (!q) return null
      const t = checker.getTypeOfSymbolAtLocation(q, at)
      return t.isLiteral() || t.flags & ts.TypeFlags.BooleanLiteral ? checker.typeToString(t) : null
    })
    if (values.every((v) => v !== null) && new Set(values).size >= 2) return clip(checker.typeToString(type), 70)
  }
  return ""
}

function discardedIn(sf, added, checker, out) {
  let calls = 0
  const visit = (node) => {
    if (ts.isExpressionStatement(node)) {
      let e = node.expression
      let awaited = false
      while (ts.isParenthesizedExpression(e)) e = e.expression
      if (ts.isAwaitExpression(e)) {
        awaited = true
        e = e.expression
        while (ts.isParenthesizedExpression(e)) e = e.expression
      }
      const line = sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1
      if (ts.isCallExpression(e) && added.has(line)) {
        calls++
        const sig = checker.getResolvedSignature(e)
        const decl = sig?.declaration
        if (decl && decl.kind !== ts.SyntaxKind.JSDocSignature && inRepo(decl.getSourceFile())) {
          const ret = checker.getReturnTypeOfSignature(sig)
          const settled = checker.getAwaitedType?.(ret) ?? ret
          const returns = outcomeOf(checker, settled, e)
          if (returns) {
            const dsf = decl.getSourceFile()
            out.push({
              file: sf.fileName,
              line,
              callee: clip(e.expression.getText(sf), 60),
              returns: settled === ret ? returns : `Promise<${returns}>`,
              awaited: awaited || settled === ret,
              declared: `${dsf.fileName}:${dsf.getLineAndCharacterOfPosition(decl.getStart(dsf)).line + 1}`,
            })
          }
        }
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return calls
}

function nodeAt(sf, pos) {
  let node = sf
  for (;;) {
    let next
    ts.forEachChild(node, (c) => {
      if (!next && c.getStart(sf) <= pos && pos < c.end) next = c
    })
    if (!next) return node
    node = next
  }
}

function ownerOf(node) {
  for (let p = node.parent; p; p = p.parent) {
    if (ts.isTypeAliasDeclaration(p) || ts.isInterfaceDeclaration(p) || ts.isClassDeclaration(p)) return p.name?.text ?? ""
    if (ts.isFunctionLike(p) || ts.isVariableDeclaration(p)) return p.name && ts.isIdentifier(p.name) ? `${p.name.text}()` : ""
  }
  return ""
}

// How one reference uses the property: "write" (it is given a value), "decl" (a declaration), else "read".
function useOf(node) {
  const p = node.parent
  if (!p) return "read"
  if (ts.isPropertySignature(p) || ts.isPropertyDeclaration(p) || ts.isMethodSignature(p) || ts.isParameter(p)) return "decl"
  if (ts.isBindingElement(p)) return "read"
  if (ts.isPropertyAssignment(p) && p.name === node) {
    // `({ a: x } = value)` reads `a`; an object literal that is a value writes it
    let o = p.parent
    while (o.parent && (ts.isParenthesizedExpression(o.parent) || ts.isPropertyAssignment(o.parent) || ts.isObjectLiteralExpression(o.parent) || ts.isArrayLiteralExpression(o.parent))) o = o.parent
    const up = o.parent
    return up && ts.isBinaryExpression(up) && up.left === o && up.operatorToken.kind === ts.SyntaxKind.EqualsToken ? "read" : "write"
  }
  if (ts.isShorthandPropertyAssignment(p)) return "write"
  if (ts.isJsxAttribute(p)) return "write"
  if (ts.isPropertyAccessExpression(p) && p.name === node) {
    const up = p.parent
    return up && ts.isBinaryExpression(up) && up.left === p && up.operatorToken.kind === ts.SyntaxKind.EqualsToken ? "write" : "read"
  }
  return "read"
}

// True when a value that holds this property leaves for a place where the search cannot follow it: it is spread, or it
// goes where another declared type (with its own property of this name) or any value at all is expected. The reads
// then happen through that other type, so the property counts as read.
function flowsOut(program, checker, files, name, decl) {
  // the type itself, the members of a union, what a promise settles to, and the type arguments (the element of an
  // array, the value of a map), two levels deep: a list of shapes carries the property as much as one shape does
  const parts = (t, depth = 2, out = []) => {
    if (!t) return out
    out.push(t)
    if (t.isUnion()) for (const m of t.types) parts(m, depth, out)
    if (depth > 0) {
      const settled = checker.getAwaitedType?.(t)
      if (settled && settled !== t) parts(settled, depth - 1, out)
      if (t.flags & ts.TypeFlags.Object && t.objectFlags & ts.ObjectFlags.Reference) for (const a of checker.getTypeArguments(t)) parts(a, depth - 1, out)
      for (const a of t.aliasTypeArguments ?? []) parts(a, depth - 1, out)
    }
    return out
  }
  const holdsOne = (t) => Boolean(checker.getPropertyOfType(checker.getApparentType(t), name)?.declarations?.includes(decl))
  const holds = (t) => parts(t).some(holdsOne)
  const opaque = (t) =>
    Boolean(t.flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown | ts.TypeFlags.TypeParameter | ts.TypeFlags.NonPrimitive)) ||
    (Boolean(t.flags & ts.TypeFlags.Object) && (checker.getPropertiesOfType(t).length === 0 || Boolean(t.getStringIndexType())))
  const foreign = (t) => {
    const prop = checker.getPropertyOfType(checker.getApparentType(t), name)
    return Boolean(prop) && !prop.declarations?.includes(decl)
  }
  const through = (p) => ts.isAwaitExpression(p) || ts.isParenthesizedExpression(p) || ts.isNonNullExpression(p) || ts.isAsExpression(p) || Boolean(ts.isSatisfiesExpression?.(p))
  const carrier = (n) =>
    ts.isIdentifier(n) || ts.isPropertyAccessExpression(n) || ts.isElementAccessExpression(n) || ts.isCallExpression(n) || ts.isAwaitExpression(n) || n.kind === ts.SyntaxKind.ThisKeyword
  // "spread", "value" (a place that can expect a type) or "" for the place this expression stands in
  const place = (n) => {
    const p = n.parent
    if (!p) return ""
    if (ts.isSpreadAssignment(p) || ts.isSpreadElement(p) || ts.isJsxSpreadAttribute(p)) return "spread"
    if (through(p)) return place(p)
    if (ts.isCallExpression(p) || ts.isNewExpression(p)) return p.arguments?.includes(n) ? "value" : ""
    if (ts.isReturnStatement(p) || ts.isJsxExpression(p) || ts.isArrayLiteralExpression(p)) return "value"
    if (ts.isVariableDeclaration(p) || ts.isPropertyAssignment(p) || ts.isPropertyDeclaration(p) || ts.isParameter(p)) return p.initializer === n ? "value" : ""
    if (ts.isShorthandPropertyAssignment(p)) return "value"
    if (ts.isArrowFunction(p)) return p.body === n ? "value" : ""
    if (ts.isConditionalExpression(p)) return p.whenTrue === n || p.whenFalse === n ? place(p) : ""
    if (ts.isBinaryExpression(p)) return p.right === n && p.operatorToken.kind === ts.SyntaxKind.EqualsToken ? "value" : ""
    return ""
  }
  for (const f of files) {
    const sf = program.getSourceFile(f)
    if (!sf) continue
    let found = false
    const visit = (node) => {
      if (found) return
      if (carrier(node)) {
        const where = place(node)
        if (where) {
          let type
          try {
            type = checker.getTypeAtLocation(node)
          } catch {
            type = undefined
          }
          if (type && holds(type)) {
            if (where === "spread") found = true
            else {
              let expected
              try {
                if (ts.isShorthandPropertyAssignment(node.parent)) {
                  const slot = checker.getContextualType(node.parent.parent)?.getProperty(node.text)
                  expected = slot && checker.getTypeOfSymbolAtLocation(slot, node)
                } else expected = checker.getContextualType(node)
              } catch {
                expected = undefined
              }
              if (expected && parts(expected).some((t) => opaque(t) || foreign(t))) found = true
            }
          }
        }
      }
      if (!found) ts.forEachChild(node, visit)
    }
    visit(sf)
    if (found) return true
  }
  return false
}

function writeOnlyIn(sf, added, ls, checker, config, budget, out) {
  const program = ls.getProgram()
  const props = []
  // Two shapes are not asked about, because their reads go through other declarations. A shape in the parameter list
  // of a callback type: whoever implements the callback reads it, under that function's own types. A shape that only
  // checks a value (`satisfies T`, `as T`): the value keeps its own properties, and the reads name those.
  const ofCallback = (node) => {
    for (let p = node.parent; p && !ts.isStatement(p); p = p.parent) {
      if (ts.isParameter(p)) return ts.isFunctionTypeNode(p.parent) || ts.isConstructorTypeNode(p.parent) || ts.isMethodSignature(p.parent) || ts.isCallSignatureDeclaration(p.parent)
      if (ts.isAsExpression(p) || Boolean(ts.isSatisfiesExpression?.(p))) return true
    }
    return false
  }
  const collect = (node) => {
    if ((ts.isPropertySignature(node) || ts.isPropertyDeclaration(node)) && node.name && ts.isIdentifier(node.name)) {
      if (added.has(sf.getLineAndCharacterOfPosition(node.name.getStart(sf)).line + 1) && !ofCallback(node)) props.push(node)
    }
    ts.forEachChild(node, collect)
  }
  collect(sf)
  budget.total += props.length
  for (const decl of props) {
    if (budget.left <= 0) break
    budget.left--
    budget.searched++
    let writes = 0
    let reads = 0
    let testReads = 0
    const files = new Set([sf.fileName])
    for (const group of ls.findReferences(sf.fileName, decl.name.getStart(sf)) ?? []) {
      for (const r of group.references) {
        const rsf = program.getSourceFile(r.fileName)
        if (!rsf) continue
        const use = useOf(nodeAt(rsf, r.textSpan.start))
        if (use === "decl") continue
        files.add(r.fileName)
        if (use === "write") writes++
        else if (TEST_FILE.test(r.fileName)) testReads++
        else reads++
      }
      if (reads) break
    }
    if (reads || !writes) continue
    // a value of this type can leave in any file that names the type or touches one of its other properties
    const anchors = (decl.parent.members ?? []).filter((m) => m !== decl && m.name).map((m) => m.name)
    for (let p = decl.parent; p && !ts.isSourceFile(p); p = p.parent) {
      if ((ts.isPropertySignature(p) || ts.isPropertyDeclaration(p)) && p.name) anchors.push(p.name)
      else if ((ts.isTypeAliasDeclaration(p) || ts.isInterfaceDeclaration(p) || ts.isClassDeclaration(p) || ts.isFunctionDeclaration(p) || ts.isMethodDeclaration(p)) && p.name) {
        anchors.push(p.name)
        break
      } else if (ts.isVariableDeclaration(p) && ts.isIdentifier(p.name)) {
        anchors.push(p.name)
        break
      }
    }
    for (const anchor of anchors.slice(0, 16)) {
      for (const group of ls.findReferences(sf.fileName, anchor.getStart(sf)) ?? []) for (const r of group.references) files.add(r.fileName)
    }
    if (flowsOut(program, checker, [...files].filter((f) => !/[\\/]node_modules[\\/]/.test(f)).slice(0, 40), decl.name.text, decl)) continue
    out.push({
      file: sf.fileName,
      line: sf.getLineAndCharacterOfPosition(decl.name.getStart(sf)).line + 1,
      name: decl.name.text,
      owner: ownerOf(decl),
      writes,
      test_reads: testReads,
      project: config ?? "",
    })
  }
}

function semantics(files, limit) {
  const groups = new Map()
  for (const f of Object.keys(files)) {
    const abs = resolve(f)
    const config = ts.findConfigFile(dirname(abs), ts.sys.fileExists, "tsconfig.json") ?? ""
    if (!groups.has(config)) groups.set(config, [])
    groups.get(config).push([abs, new Set(files[f])])
  }
  const res = { discarded: [], write_only: [], unmeasured: [], programs: {}, calls: 0, props: 0, props_searched: 0, unresolved: {} }
  const budget = { left: limit ?? 400, total: 0, searched: 0 }
  for (const [config, list] of groups) {
    let ls
    try {
      ls = service(list[0][0], list.slice(1).map(([abs]) => abs)).ls
    } catch (e) {
      for (const [abs] of list) res.unmeasured.push({ file: abs, why: String(e?.message ?? e) })
      continue
    }
    const program = ls.getProgram()
    const checker = program.getTypeChecker()
    res.programs[config] = program.getSourceFiles().filter(inRepo).map((f) => f.fileName)
    const held = []
    for (const [abs, added] of list) {
      const sf = program.getSourceFile(abs)
      if (!sf) {
        res.unmeasured.push({ file: abs, why: "not in the program of " + (config || "no tsconfig") })
        continue
      }
      held.push([sf, added])
      // an import the checker cannot name makes its types `any`: a read through one is invisible. The checker's own
      // answer counts, not a file lookup: `node:crypto` is an ambient module with no file of its own.
      for (const stmt of sf.statements) {
        if (ts.isImportDeclaration(stmt) && stmt.importClause && ts.isStringLiteral(stmt.moduleSpecifier) && !checker.getSymbolAtLocation(stmt.moduleSpecifier)) {
          res.unresolved[config] = (res.unresolved[config] ?? 0) + 1
        }
      }
    }
    for (const [sf, added] of held) {
      try {
        res.calls += discardedIn(sf, added, checker, res.discarded)
        // a program with an unresolved import is not searched for write-only properties: its answer would be a guess
        if (!res.unresolved[config]) writeOnlyIn(sf, added, ls, checker, config, budget, res.write_only)
      } catch (e) {
        res.unmeasured.push({ file: sf.fileName, why: clip(String(e?.message ?? e), 120) })
      }
    }
  }
  res.props = budget.total
  res.props_searched = budget.searched
  return res
}

let out
if (input.op === "parse") out = parse(input.files)
else if (input.op === "callers") out = callers(input.file, input.pos)
else if (input.op === "references") out = references(input.file, input.pos)
else if (input.op === "check") out = check(input.file, input.text)
else if (input.op === "semantics") out = semantics(input.files, input.limit)
else out = { error: `unknown op ${input.op}` }
process.stdout.write(JSON.stringify(out))
