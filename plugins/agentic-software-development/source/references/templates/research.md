---
id: {{ID}}
title: "{{TITLE}}"
status: draft
date: {{DATE}}
ticket: {{TICKET}}
related: []
depth: standard
---
# {{ID}} {{TITLE}}

<!-- The format: references/formats/research.md. Every comment in this file is guidance; check strips them. -->

## Question

<!-- The question in one or two sentences, as the owner confirmed it at the brief.
     Then each constraint the answer must satisfy, one line each: `- C1: <constraint>`.
     Then the decision this research feeds, and who takes it. -->
TODO

## Summary

<!-- At most 6 lines, for a reader who reads nothing else: the answer, the recommended option,
     the confidence, and the one thing that would change it. -->
TODO

## What is known

<!-- What was true before this research: the current system (path:line anchors when it is code),
     earlier decisions (ADRs, tickets), and facts the owner gave. Cite sources as [S<n>]. -->
TODO

## What was researched

<!-- The sub-questions and the perspective of each, the queries per lane (papers, vendors, web),
     the counts (found, read in full, abstract only, paywalled), the rounds and the stop reason. -->
TODO

## Findings

<!-- One bullet per claim: `- <claim> [S<n>] (high|medium|low)`. Group by sub-question with ### headings.
     Confidence: high = two or more independent primary sources agree; medium = one primary source, or
     self-reported numbers; low = secondary source only, old (> 6 months for prices), or indirect evidence.
     Say `self-reported` for a vendor's or an author's own benchmark. Note conflicts between sources. -->
TODO

## Options

<!-- One ### per option, `### O<n> — <name>`, MADR style: what it is, pros, cons, cost, risks, and
     the evidence for each [S<n>]. Always include the do-nothing or build-it-yourself option. -->

### O1 — TODO

### O2 — TODO

## Comparison

<!-- Optional. A matrix: options as rows, the decision drivers (with weights) as columns, a 1-5 score
     per cell from the findings, and any walk-away gate (a score that excludes an option). -->

## Vendors

<!-- Optional; only when vendors were examined. One row per vendor, from primary sources (pricing page,
     docs, changelog). Price in the vendor's unit and at our volume. Delete this section when unused. -->

| Vendor | Fit | Pricing (unit, at our volume) | Capabilities | Gaps / risks | Checked | Sources |
|---|---|---|---|---|---|---|

## Recommendation

<!-- First line: the option (O<n>), the reason, and the confidence (high|medium|low).
     Then `- C<n>: met | not met — why` for every constraint in ## Question.
     Then what would change the recommendation, and the next step (a /plan seed, a spike, a purchase). -->
TODO

## Open questions

<!-- What this research could not settle, and who or what can settle it. `- none` when none. -->
TODO

## Sources

<!-- Every source cited above, once. Kind: paper | vendor | docs | blog | code | ticket | other.
     For a paper: the full text read (`full`), the abstract only (`abstract`) or `paywalled`;
     the local copy under sources/ when one exists. -->

| ID | Kind | Title | URL | Accessed | Read |
|---|---|---|---|---|---|
