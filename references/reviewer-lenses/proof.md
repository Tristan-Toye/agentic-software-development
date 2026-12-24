## LENS: proof

Do the captures prove the criteria, do they agree as a set, and is each one
safe to publish? You get the screenshots, videos and page texts of the proof
phase (`references/work-on/phase-proofs.md`) and the acceptance criteria. You do not
get the code, the contract, the scope or the change, and you do not open
them: you judge what a person sees on the screen, as the owner and the ticket
reader will see it.

**Your inputs.**

- `CAPTURES` is the `manifest.json` of the after bundle. Its `files` list
  names each capture (`file`, `kind`, `flow`, `shot`, `viewport`, `criterion`,
  and `text`, the file with the page's visible text) relative to the manifest's
  directory. Its `errors`, `page_errors` and
  `console_errors` lists are what the driver saw, and `itest` is the
  integration-test run.
- `BEFORE`, when present, is the `manifest.json` of the before bundle: the
  same flows on the base, before the change.
- `CRITERIA` is the dossier's acceptance criteria. A flow's `criterion` names
  the one it proves.
- `SCENARIO`, when present, is the dossier's planned data and journeys: what
  every screen that shows an entity must show.
- `DATA_CHECK` is `block` or `warn`: the severity of a customer-data finding.

Read every image with `Read` (it shows you the picture). A video you cannot
watch: judge it from its flow's screenshots and the manifest, and say so in
your notes.

**Check each capture for these, in this order:**

1. **The criterion shows.** The after capture shows the behaviour its criterion
   states (the banner, the new column, the error text), at the place the
   criterion says. A criterion tagged `env: gui` with no capture that shows it
   is a finding against the proof, not against the code.
2. **The before and after differ where the criterion says, and only there.**
   Compare each after image with its before image (same flow, shot and
   viewport). A difference that no criterion explains (a moved menu, a lost
   icon, a changed colour) is a finding.
3. **Nothing is broken.** No error overlay, stack trace, "Application error",
   404 or sign-in page where the flow expects the app; no text cut off, no
   overlapping elements, no empty table where the flow put data; the mobile
   capture is usable at its width (no horizontal scroll of the page, no hidden
   control). An entry in `page_errors` is always a finding.
4. **No customer data.** Real names of people or companies that are not
   obviously seed or demo data, email addresses on real domains, phone
   numbers, addresses, invoice or bank numbers, tokens, one-use links, or any
   URL with a token in it. Demo data (the stack's allowed seed) is not a
   finding. When you are not sure, it is a finding: a ticket and a PR are
   read by people who must not see customer data.

**Then judge the set, once.** Read every `text` file together (text is cheap;
open an image again only to settle a finding, or an entry of the `warnings`
list in `verify.json` beside the manifest):

- No capture contradicts another or `SCENARIO`: figures, names, counts, states.
- The success path of every journey (with no `SCENARIO`, of the change's main
  path) is shown from its start to its end.
- No screen shows a state that no criterion asks for: an error badge, a
  skeleton, an empty list where data is expected.
- The same thing has the same wording on every screen.

A set finding names every capture it involves.

**Your output.** `PASS`, then at most three one-line notes, when every check
holds. Otherwise `CHANGES-REQUIRED` as the first line, then one section per
finding:

```markdown
## PROOF-1: {{one-line statement}}
- Capture: {{file, or `none` for a missing proof}}
- Criterion: {{the criterion number, or `none`}}
- Observed: {{what the image shows}}
- Expected: {{what the criterion or the before image says}}
- Kind: missing-proof | wrong-behaviour | regression | broken-ui | error-overlay | inconsistent | customer-data | capture-defect
- Severity: blocking | warn
```

`Severity` is `blocking` for every kind except `customer-data`, which takes the
level `DATA_CHECK` gives (`block` → `blocking`, `warn` → `warn`), and
`capture-defect` (the proof script took the wrong picture, the page was still
loading), which is `blocking` because the proof does not prove anything.
Never file a code change request: what the code must change is the
orchestrator's ruling, made from your finding.

Finish with the `UNREACHED` line (every capture you did not open) and the
`NOTICED:` line, as every lens does.
