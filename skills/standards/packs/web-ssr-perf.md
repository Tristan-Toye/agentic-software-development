---
pack: web-ssr-perf
summary: Server-rendered web performance: request path, streaming, bundles, navigation, caching and measurement.
detect:
  - package.json :: "(next|nuxt|@remix-run/[\w-]+|@react-router/dev|@sveltejs/kit|astro|@solidjs/start|@builder\.io/qwik-city|@tanstack/react-start|@tanstack/start|@analogjs/platform|@angular/ssr|gatsby)"\s*:
  - Cargo.toml :: (?m)^\s*(leptos|leptos_axum|dioxus-fullstack)\s*=
  - go.mod :: github\.com/a-h/templ
diff:
  - "**/*.tsx"
  - "**/*.jsx"
  - "**/*.ts"
  - "**/*.js"
  - "**/*.mjs"
  - "**/*.vue"
  - "**/*.svelte"
  - "**/*.astro"
  - "**/*.css"
  - "**/*.templ"
  - "**/*.config.*"
roles: [implementer, plan, reviewer:performance, reviewer:architecture]
---

# Server-rendered web performance

- **SSRPERF 1.** Measure the suspected bottleneck before you change it, and again after. The change description gives both numbers and the tool that made them.
- **SSRPERF 2.** Judge user speed by field p75 values, not by a local run. A fast server render does not prove a fast page: bundle size and hydration often cause the delay.
- **SSRPERF 3.** Hold these budgets: p75 field LCP below 2.5 s; initial route JavaScript stays flat or shrinks; no new blocking round trip per navigation.
- **SSRPERF 4.** In a lab measurement, start a buffered performance observer before the interaction. TTFB is not LCP. Report a metric that the browser does not support as not measured.
- **SSRPERF 5.** No synchronous third-party call, token refresh or external fetch on a request path that every route uses. Refresh in the background, or when the value is actually needed.
- **SSRPERF 6.** An await in a shared layout blocks every child route. Move per-section data into that section's own streaming boundary.
- **SSRPERF 7.** Redirect before render work starts. A page that renders and then redirects pays for the render twice.
- **SSRPERF 8.** Start independent reads together, then await them. Do not await one read before you start the next, on the server or in the client after navigation.
- **SSRPERF 9.** Send a meaningful shell first: navigation, frame and placeholders. Put a streaming boundary (for example, `Suspense`) around each slow leaf, so the slowest query does not block first paint.
- **SSRPERF 10.** Do not put one boundary around the whole page. It moves the blank screen and does not remove it. Confirm that the slow region is outside the streamed shell.
- **SSRPERF 11.** A client component imports types and narrow leaf modules only. It does not import a barrel of server code, domain logic or validation schemas. Mark server-only modules so that a leak fails the build.
- **SSRPERF 12.** Load a heavy render-only library (math, diagrams, rich-text editors, charts) on demand with a dynamic import. Load it only when the content needs it, and not in the initial chunk.
- **SSRPERF 13.** For a package that exports many modules from one barrel (icons, charts), use the framework's package-import optimisation or per-module imports.
- **SSRPERF 14.** Check the bundle cost of a new dependency before you add it. Compare the initial JavaScript of the same route before and after, with import attribution. Total chunk size is not the initial payload.
- **SSRPERF 15.** Persistent chrome (sidebar, header) does not fetch data or call a server action on mount. It would run again on each navigation. Load its data once in a stable owner, and pass it down.
- **SSRPERF 16.** Prefetch the likely next routes. Navigation paints from the cache or the shell first, then streams.
- **SSRPERF 17.** Deduplicate a read within one request with request-scoped memoisation. Cache across requests only data that is safe to share.
- **SSRPERF 18.** A cache key contains every input that changes the result, including the tenant and the user scope. A missing scope is a data leak, not only a performance defect. Invalidate the entry by tag when the source changes.
- **SSRPERF 19.** A list renders with a fixed number of queries, not one per row. Use a join or one batched `IN` read. Permission reads per row count as queries too.
- **SSRPERF 20.** Give each image its width and height, or an aspect ratio, so the layout does not shift. Load the LCP image with high priority, lazy-load images below the fold, and serve responsive sizes.
- **SSRPERF 21.** Self-host fonts, preload only the subsets that the first view uses, and set a font-display policy that shows text at once.
- **SSRPERF 22.** Work after the response that must finish goes to a durable job. An after-response callback can stop with the host process.
