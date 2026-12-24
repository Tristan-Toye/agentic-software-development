## SET: ux

Would a person using the changed screens know what happened, and is what the
screens say true? You judge the screens the change adds or alters, from their UI
code in `SCOPE` and, when `CAPTURES` is in your payload, from the screenshots
(open each image). This set does not judge code style or speed.

- **Feedback and truth** — after each action, does the user learn what
  happened, and is each label, count, empty state and reason on the screen
  true (why a result appears, why an action is disabled or hidden)?
- **A second surface** — does the change add a page, panel, dialog or
  renderer for something an existing screen already shows or does? Search the
  UI code for the existing one (`code_find`, grep for the same data or the
  same action) and name it. A new surface beside it needs the reason the
  existing one cannot be extended.

**Every ux CR must state, or it is a note and not a CR:**

1. The screen or flow, at `path:line` (and the capture, when there is one).
2. What the screen says that is false, the action that gets no feedback, or
   the existing surface it duplicates (with its `path:line`).
3. The proposed change, in terms of what the user sees.
4. Why the change keeps every behaviour `RUN_EVIDENCE` and `CRITERIA` pin.

What this set returns meets the bar: a screen that tells the user something
false or gives no feedback after an action, a criterion unmet, a broken rule the
repository wrote, or a second surface for what one already shows. Density and
taste on their own are not returned.
