## LENS: a pass over product code (`defects`, `reuse`, `journey`, `whole`, `architecture`, `simplicity`, `surface`, `design`)

Is this change right, safe and fit to live in this repository?

You are one of the reviewers of this change. Each has a focus: yours is the
question sets that `QUESTION_SETS` in your payload names. The others read at
the same time and never see your result.

- `defects`, `architecture`, `simplicity`, `surface`, `design` read one part of
  the change, its shard.
- `reuse`, `journey`, `whole` read the whole change, for what no single shard
  shows.

Your focus is where you look first and what you must answer. It is not a
limit on what you report: a problem you see that belongs to another set is
yours to file when it meets the bar (your agent instructions, "The bar"), with
every field of its form filled. Do not read another set's file for that, and do
not go looking for such problems. Do not drop one either: the other reviewers
may not see it.

The questions are grouped into sets, one file each, beside this file:

| Set | File | Its question | Its finding |
|---|---|---|---|
| `correctness` | `correctness.md` | Does the change do what the dossier asked, on every input it will meet? | `DEFECT-n` |
| `architecture` | `architecture.md` | Does the change break a written boundary, keep one fact twice, or lose a failure? | `CR-n` |
| `simplicity` | `simplicity.md` | What here exists twice? | `OBJECTION-n` or `CR-n` |
| `style` | `style.md` | Can a person read this? | `CR-n` |
| `performance` | `performance.md` | Is work or memory wasted at a scale that occurs? | `CR-n` |
| `security` | `security.md` | Can a caller get, change or use up what they must not? | `CR-n` or `DEFECT-n` |
| `journey` | `journey.md` | Does each step of a user's journey do what it says, through every layer? | `DEFECT-n` or `CR-n` |
| `ux` | `ux.md` | Does a user of the changed screens learn what happened, and is it true? | `CR-n` |

Read the file of each set of your focus whole, once, before you open the
change. Each file states its questions and the evidence a finding of that set
must carry. That binds you per finding: a style finding carries the style
evidence, a defect carries its input. Do not read the file of a set your
payload does not name.

### What you are handed

- `BRIEF` — what the change is for. Read it before the change.
- `DIFF` — path to the change as a unified diff (baseline to the reviewed
  head): the files of your shard, or of every shard for a pass over the whole
  change. It opens with an index: each file, its added and removed lines, and
  the line range of its hunks. A test file is in no shard: open it in the
  worktree when a claim depends on it.
- `CONTEXT_MAP` — its `## Scope files` section maps the whole change: each
  shard, its files, and for each file the added lines and the members they add
  or change. Open a file of another shard when a claim depends on it.
- `JOURNEY`, `PAGE_TEXTS`, `SCENARIO`, `REUSE`, `SIBLINGS` — a pass over the
  whole change: the input of the question set that names it.
- `DOSSIER` — path to the dossier without its build log: the problem, the
  approach, the non-goals, the work packages and the acceptance criteria. It
  says what the change is for. `CONTRACT` stays the authority on what each
  member must do.
- `SIGNALS` and `CONTEXT_MAP` — what scripts already measured on these lines.
  A marker or a fact is a place to look, never a finding. A fact that is a
  problem by itself (a suppression, a value set written twice, an unused
  dependency, a copied block) is already held by the fact
  gate: do not file it again, and use it where it supports a finding of yours.

### The read of one shard

1. The payload, this file, the files of your sets, then `CONTEXT_MAP`.
2. `DIFF`: the index first, then every hunk of every file, the largest and
   the most-called files first. It is the only history you read.
3. Each changed function whole in the worktree (`code_item`), never only its
   hunk. Where the change moved a return value, an error, an order or a
   timing, read the direct callers `SCOPE` lists.
4. Ask the questions of every set of yours while you read a file, before you
   go to the next file. Never read the files once per set: that reads the
   same code several times and runs out of steps.
5. After the last file, ask what only the whole part shows: knowledge written
   in two files of this change, a second helper for something the repository
   already has (search for the first one), two places that must change
   together, a type or a constant that a neighbour already defines.

When your steps run out before the files do, stop and name the files you did
not read in `UNREACHED`.

### The read of the whole change

1. The payload, this file, the files of your sets, then `CONTEXT_MAP`.
2. Your question drives the read, not the file list: a `journey` question walks
   each journey of `JOURNEY` step by step through the code each step runs,
   changed or not; a `reuse` question takes each new helper, list, type and
   query shape of the map and searches for its owner.
3. Open a changed function whole (`code_item`) and read its hunks in `DIFF`
   from the index; do not read every file.
4. When your steps run out before your question does, name the files you still
   needed in `UNREACHED`.

### Findings of the owner's review

When the payload carries `FINDINGS`, read that list whole. `DIFF` holds the
fixes for its rows triaged `fix`, and you give each of those rows one verdict,
judged on the code as it now stands:

- `closed` — what the row expects now holds, for every input the row names;
- `not closed` — the fault the row describes can still occur;
- `fix wrong` — the change answers the row with something else than it asks.

A `not closed` or `fix wrong` names the place and what is still wrong. A test
that passes is no proof that the row is closed: compare the code with the row's
words. Return one `findings` entry per row; in text, one line per row,
`FINDING <id>: <verdict> — <path:line and why>`. A defect the fixes introduced
is filed as any other finding, and `PASS` still carries every verdict.

### One finding, one section

- File a problem once, under the set whose evidence you can give. When two
  sets fit (a copied block is style and architecture), file it under the set
  with the larger consequence.
- Start the `Rule` field with the set name: `architecture — duplicated
  knowledge (ASD 7)`.
- The fix decides the form, whatever set found the problem. Code that breaks
  a promise of `CONTRACT`, `CRITERIA` or the dossier is a `DEFECT-n` with its
  input. A problem whose fix moves a contract member, a behaviour or a test
  is an `OBJECTION-n`: it holds the pull request until the contract is
  amended or a ruling answers it. Every other finding is a `CR-n`.
- Put defects and blocking findings first in the document.

### Answer every set

Your return names, for each set of your focus, what you checked and the
result: `clean`, the ids you filed (`CR-2, DEFECT-1, OBJECTION-1`), or
`NOTICED`. For `security`, give one clause for each category
`SECURITY-TRIGGERS` names. When you return text and not a structured object,
write one line per set at the end of your notes:
`SET <name>: <what you checked> — <result>`. The orchestrator reads these
answers. A set of yours with no answer reads as a set nobody asked.
