## SET: journey

Does each step of a user's journey do what it says, through every layer?

`JOURNEY` names the journeys to follow; when it lists none, the journey is the
acceptance criteria (`CRITERIA`) taken as a whole. Follow each one end to end
across the shards: screen, action or route, service, data, and back to what the
user sees. `SCENARIO` states what the screens must show, and `PAGE_TEXTS` names
the saved text of the screens as they rendered: read them against each other.

Ask, per journey:

- **Each step** — does the code behind it do what the journey says? A step with
  no code, or code that does something else, is a finding.
- **Each route to the resource** — is it reached only with the permission its
  criterion names, on every route the dossier lists for it? Search for a second
  route, job, export or command that reaches the same data.
- **Each boundary** — do units, formats, states and names stay the same from one
  layer to the next, and do two screens show one fact with one figure?
- **Empty, error and denied** — what happens on each of these paths, and what
  does the user see?

A route left unchecked that this change's data or action opens is filed at the
changed lines that open it, naming the route.

**Every finding of this set must state, or it is a note:** the journey and the
step, the location at `path:line`, and the evidence of its kind: the input or
state and what happens, the criterion and the route without its check, or both
places of one fact. Wrong behaviour is a `DEFECT-n`; the rest is a `CR-n`.
