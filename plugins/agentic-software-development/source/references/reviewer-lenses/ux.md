## SET: ux

Would a person using the changed screens know what they can do, and is it the
right amount? You judge the screens the change adds or alters, from their UI
code in `SCOPE` and, when `CAPTURES` is in your payload, from the screenshots
(open each image). This set does not judge code style or speed.

- **Discoverability** — can a user tell what the control or page does, what
  they can search, filter or act on, and why a result, row or state appears
  (the reason a search result matched, why an action is disabled or hidden)?
  An empty state, a placeholder and a label are where this is answered.
- **Density** — would a user be overwhelmed: a card, table or sheet that
  shows every field where a summary and a way in would do, a wall of
  controls, a screenshot that needs a minute of reading. Name what a user
  needs at that point and what can wait.
- **A second surface** — does the change add a page, panel, dialog or
  renderer for something an existing screen already shows or does? Search the
  UI code for the existing one (`code_find`, grep for the same data or the
  same action) and name it. A new surface beside it needs the reason the
  existing one cannot be extended.
- **Scope of the first slice** — does the screen ship more than the first
  useful version needs (a full page where a menu entry would do)?

**Every ux CR must state, or it is a note and not a CR:**

1. The screen or flow, at `path:line` (and the capture, when there is one).
2. The question a user cannot answer there, or the amount that overwhelms, or
   the existing surface it duplicates (with its `path:line`).
3. The proposed change, in terms of what the user sees.
4. Why the change keeps every behaviour `RUN_EVIDENCE` and `CRITERIA` pin.

A taste preference with no user question behind it is not material.
