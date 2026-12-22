#!/usr/bin/env node
// The generic Playwright driver of the proof phase. scripts/proof_run.py writes a spec file and runs
//
//     node proof_driver.mjs --spec <file>
//
// The spec holds the base URL, the output directory, the viewports, the directory to resolve Playwright
// from, and the flows of the dossier's saved step list (.discovery/proofs/<ID>/steps.json, format in
// references/work-on/phase-proofs.md). A one-use login URL comes in the environment
// (ASD_PROOF_LOGIN_URL), never in the spec: it is a credential. The login runs in a context with no
// video, and every flow context starts from its storage state, so no capture shows the login link.
// Before the capture, `warmup` URLs are visited once; with `rehearse`, each flow's steps also run once, discarded.
//
// Output: one JSON object on stdout, {files, errors, page_errors, console_errors, warmup_log}. Exit 0 when the
// driver ran (step failures are in `errors`), 2 when Playwright or a browser cannot start.
// No dependency of its own: Playwright comes from the target repository's node_modules.
import { createRequire } from "node:module"
import { existsSync, mkdirSync, readFileSync, renameSync, rmSync } from "node:fs"
import { join, resolve, sep } from "node:path"

const STEP_TIMEOUT = 30000
const ACTIONS = new Set(["goto", "click", "fill", "press", "hover", "select", "check", "wait_for", "wait_for_url",
  "wait", "expect_text", "screenshot", "scroll_to", "upload"])

function fail(message) {
  process.stdout.write(JSON.stringify({ fatal: message }) + "\n")
  process.exit(2)
}

function loadPlaywright(from) {
  const req = createRequire(join(resolve(from), "package.json"))
  for (const name of ["playwright", "playwright-core", "@playwright/test"]) {
    try {
      const mod = req(name)
      if (mod && mod.chromium) return mod
    } catch {}
  }
  return null
}

async function launch(pw) {
  try {
    return await pw.chromium.launch()
  } catch (first) {
    // No downloaded browser: the installed Chrome is the same engine.
    try {
      return await pw.chromium.launch({ channel: "chrome" })
    } catch {
      throw first
    }
  }
}

function target(base, path) {
  if (/^https?:\/\//.test(path)) return path
  return new URL(path, base).toString()
}

async function runStep(page, step, ctx) {
  const [action] = Object.keys(step)
  const arg = step[action]
  const pair = Array.isArray(arg) ? arg : [arg]
  switch (action) {
    case "goto":
      await page.goto(target(ctx.base, String(arg)), { waitUntil: "load", timeout: STEP_TIMEOUT })
      return
    case "click":
      await page.locator(String(arg)).first().click({ timeout: STEP_TIMEOUT })
      return
    case "fill":
      await page.locator(String(pair[0])).first().fill(String(pair[1] ?? ""), { timeout: STEP_TIMEOUT })
      return
    case "press":
      await page.locator(String(pair[0])).first().press(String(pair[1]), { timeout: STEP_TIMEOUT })
      return
    case "hover":
      await page.locator(String(arg)).first().hover({ timeout: STEP_TIMEOUT })
      return
    case "select":
      await page.locator(String(pair[0])).first().selectOption(String(pair[1]), { timeout: STEP_TIMEOUT })
      return
    case "check":
      await page.locator(String(arg)).first().check({ timeout: STEP_TIMEOUT })
      return
    case "wait_for":
      await page.locator(String(arg)).first().waitFor({ state: "visible", timeout: STEP_TIMEOUT })
      return
    case "wait_for_url":
      await page.waitForURL(String(arg), { timeout: STEP_TIMEOUT })
      return
    case "wait":
      await page.waitForTimeout(Math.min(Number(arg) || 0, 10000))
      return
    case "expect_text":
      await page.getByText(String(arg)).first().waitFor({ state: "visible", timeout: STEP_TIMEOUT })
      return
    case "upload": {
      const base = resolve(ctx.filesDir)
      const file = resolve(base, String(pair[1] ?? ""))
      if (!file.startsWith(base + sep) || !existsSync(file)) throw new Error(`upload file ${pair[1]} is not in the proofs folder`)
      await page.locator(String(pair[0])).first().setInputFiles(file, { timeout: STEP_TIMEOUT })
      return
    }
    case "scroll_to":
      await page.locator(String(arg)).first().scrollIntoViewIfNeeded({ timeout: STEP_TIMEOUT })
      return
    case "screenshot": {
      const name = typeof arg === "object" && arg !== null ? String(arg.name) : String(arg)
      const fullPage = typeof arg === "object" && arg !== null && arg.full_page === false ? false : true
      const file = `${ctx.flow.name}-${name}-${ctx.vp.name}.png`
      await page.screenshot({ path: join(ctx.out, file), fullPage })
      ctx.files.push({ kind: "image", file, flow: ctx.flow.name, shot: name, viewport: ctx.vp.name,
        width: ctx.vp.width, criterion: ctx.flow.criterion ?? null })
      ctx.shots += 1
      return
    }
    default:
      throw new Error(`unknown step ${action}`)
  }
}

// The steps one flow runs at one viewport in this phase, or null when the flow does not run there.
function plannedSteps(flow, vp, specPhase) {
  if (Array.isArray(flow.viewports) && !flow.viewports.includes(vp.name)) return null
  const phase = specPhase === "replay" ? "after" : specPhase
  if (Array.isArray(flow.phases) && !flow.phases.includes(phase)) return null
  if (phase === "before" && flow.before) {
    // The base has no new element to act on: the before run stops at the flow's `before` shot.
    const at = flow.steps.findIndex((s) => s.screenshot === flow.before || (s.screenshot && s.screenshot.name === flow.before))
    if (at >= 0) return flow.steps.slice(0, at + 1)
  }
  return flow.steps
}

// Throwaway run of every flow's steps at its first viewport: a dev server compiles a lazily loaded component
// only when a step uses it, and then reloads the page, which drops unsaved client state. No video, no
// screenshots, no result; a failed step ends that flow's run and is logged.
async function rehearse(browser, spec, storageState, log) {
  const budgetEnd = Date.now() + (spec.warmup_budget_ms || 300000)
  for (const flow of spec.flows) {
    const vp = spec.viewports.find((v) => plannedSteps(flow, v, spec.phase))
    if (!vp) continue
    if (Date.now() >= budgetEnd) {
      log.push(`budget spent, skipped flow ${flow.name}`)
      continue
    }
    const options = { viewport: { width: vp.width, height: vp.height }, ignoreHTTPSErrors: true }
    if (storageState) options.storageState = storageState
    const context = await browser.newContext(options)
    const page = await context.newPage()
    const ctx = { base: spec.base_url, filesDir: spec.files_dir || "." }
    let index = 0
    try {
      for (const step of plannedSteps(flow, vp, spec.phase)) {
        index += 1
        if (Date.now() >= budgetEnd) throw new Error("budget spent")
        if (!("screenshot" in step)) await runStep(page, step, ctx)
      }
      log.push(`ran flow ${flow.name} (${vp.name})`)
    } catch (e) {
      log.push(`failed flow ${flow.name} step ${index}: ${String(e && e.name || "error")}`)
    }
    await context.close().catch(() => {})
  }
}

async function main() {
  const at = process.argv.indexOf("--spec")
  if (at < 0 || !process.argv[at + 1]) fail("usage: proof_driver.mjs --spec <file>")
  const spec = JSON.parse(readFileSync(process.argv[at + 1], "utf8"))
  const pw = loadPlaywright(spec.playwright_from || ".")
  if (!pw) fail(`Playwright is not resolvable from ${spec.playwright_from} (proofs.gui.playwright_from)`)
  let browser
  try {
    browser = await launch(pw)
  } catch (e) {
    fail(`no browser starts: ${String(e && e.message || e).split("\n")[0]}`)
  }
  mkdirSync(spec.out, { recursive: true })
  const files = [], errors = [], pageErrors = [], consoleErrors = []
  let storageState
  const loginUrl = process.env.ASD_PROOF_LOGIN_URL
  if (loginUrl && spec.login !== false) {
    const ctx = await browser.newContext({ ignoreHTTPSErrors: true })
    const page = await ctx.newPage()
    try {
      await page.goto(loginUrl, { waitUntil: "load", timeout: 60000 })
      await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {})
      storageState = await ctx.storageState()
    } catch (e) {
      // The message can carry the URL: keep only its first words.
      errors.push({ flow: "login", viewport: "-", step: 0, message: "login failed: " + String(e.name || "error") })
    }
    await ctx.close()
  }
  const warmupLog = []
  if (Array.isArray(spec.warmup) && spec.warmup.length && spec.viewports.length) {
    // Throwaway pass: a dev server compiles each route on its first request, which can outlast the step
    // timeouts. One context (the login state, the first viewport, no video, no screenshots) visits each URL
    // once; errors are logged and ignored, and the pass stops at its time budget.
    const vp = spec.viewports[0]
    const options = { viewport: { width: vp.width, height: vp.height }, ignoreHTTPSErrors: true }
    if (storageState) options.storageState = storageState
    const budgetEnd = Date.now() + (spec.warmup_budget_ms || 300000)
    const each = spec.warmup_url_timeout_ms || 90000
    const wctx = await browser.newContext(options)
    const wpage = await wctx.newPage()
    for (const url of spec.warmup) {
      const left = budgetEnd - Date.now()
      if (left <= 0) {
        warmupLog.push(`budget spent, skipped ${url}`)
        continue
      }
      try {
        await wpage.goto(target(spec.base_url, url), { waitUntil: "load", timeout: Math.min(each, left) })
        await wpage.waitForLoadState("networkidle", { timeout: Math.min(10000, Math.max(left, 1)) }).catch(() => {})
        warmupLog.push(`ok ${url}`)
      } catch (e) {
        warmupLog.push(`failed ${url}: ${String(e && e.name || "error")}`)
      }
    }
    await wctx.close().catch(() => {})
  }
  if (spec.rehearse) await rehearse(browser, spec, storageState, warmupLog)
  for (const specFlow of spec.flows) {
    for (const vp of spec.viewports) {
      let flow = specFlow
      const steps = plannedSteps(flow, vp, spec.phase)
      if (!steps) continue
      const videoDir = join(spec.out, `.video-${flow.name}-${vp.name}`)
      const options = { viewport: { width: vp.width, height: vp.height }, ignoreHTTPSErrors: true }
      if (storageState) options.storageState = storageState
      if (flow.video) options.recordVideo = { dir: videoDir, size: { width: vp.width, height: vp.height } }
      let context, page
      try {
        context = await browser.newContext(options)
        page = await context.newPage()
      } catch (e) {
        if (!options.recordVideo) throw e
        // No video encoder here: the flow still runs, and the missing video is an error the check reports.
        errors.push({ flow: flow.name, viewport: vp.name, step: 0, message: "video not recorded: " + String(e && e.message || e).split("\n")[0] })
        if (context) await context.close().catch(() => {})
        delete options.recordVideo
        flow = { ...flow, video: false }
        context = await browser.newContext(options)
        page = await context.newPage()
      }
      page.on("pageerror", (e) => pageErrors.push({ flow: flow.name, viewport: vp.name, message: String(e.message).slice(0, 300) }))
      page.on("console", (m) => {
        if (m.type() === "error") consoleErrors.push({ flow: flow.name, viewport: vp.name, message: m.text().slice(0, 300) })
      })
      const ctx = { base: spec.base_url, out: spec.out, filesDir: spec.files_dir || ".", flow, vp, files, shots: 0 }
      let index = 0
      try {
        for (const step of steps) {
          index += 1
          const keys = Object.keys(step)
          if (keys.length !== 1 || !ACTIONS.has(keys[0])) throw new Error(`step ${index} is not one known action`)
          await runStep(page, step, ctx)
        }
        if (ctx.shots === 0) await runStep(page, { screenshot: "final" }, ctx)
      } catch (e) {
        errors.push({ flow: flow.name, viewport: vp.name, step: index, message: String(e && e.message || e).split("\n")[0].slice(0, 300) })
        const file = `${flow.name}-error-${vp.name}.png`
        await page.screenshot({ path: join(spec.out, file), fullPage: true }).catch(() => {})
        if (existsSync(join(spec.out, file))) files.push({ kind: "error-image", file, flow: flow.name, viewport: vp.name, width: vp.width })
      }
      const video = flow.video ? page.video() : null
      await context.close()
      if (video) {
        try {
          const file = `${flow.name}-${vp.name}.webm`
          renameSync(await video.path(), join(spec.out, file))
          files.push({ kind: "video", file, flow: flow.name, viewport: vp.name, width: vp.width, criterion: flow.criterion ?? null })
        } catch (e) {
          errors.push({ flow: flow.name, viewport: vp.name, step: 0, message: "video not saved: " + String(e && e.message || e).split("\n")[0] })
        }
        rmSync(videoDir, { recursive: true, force: true })
      }
    }
  }
  await browser.close()
  process.stdout.write(JSON.stringify({ files, errors, page_errors: pageErrors, console_errors: consoleErrors, warmup_log: warmupLog }) + "\n")
}

main().catch((e) => fail(String(e && e.message || e).split("\n")[0]))
