# Writing for agents

How to write text that an agent reads and acts on: a rules file, a skill, a
sub-agent card, a prompt, the prose of a payload. `/work-on` Phase 8b uses it
to write learned rules. The document drafter uses it for every MODE that
writes agent-facing text. Prose also follows `formats/writing.md`.

## The rule itself

- **Lead with the rule, then the reason.** The first words say what to do.
  One short clause of why follows, so that the agent can apply the rule to a
  case the text does not name.
- **One rule per bullet.** Two rules in one bullet make the agent obey the
  first and skip the second.
- **Concrete over abstract.** Name the command, the file, the field, the
  value. "Run `cargo test -p store`" beats "test the affected code".
- **Say when it applies, and when it does not.** A rule with no scope fires
  everywhere. Name the condition: "In a migration file, …".
- **State the positive target.** "Write one-line comments" works better than
  "do not write long comments": a prohibition puts the forbidden behaviour in
  context. Use a prohibition only for a hard guardrail, and pair it with the
  target.
- **No history in the rule.** Not "since the incident of March", not "we used
  to". The agent needs the current rule; the history goes in the commit
  message or an ADR.
- **Examples only where the rule is ambiguous without one.** Give one bad and
  one good form, side by side. An example that repeats the rule is waste.
- **One term per concept.** Use the term the glossary or the existing text
  uses, every time. A synonym reads as a second concept.

## Where the text goes

- **Always-loaded text costs on every turn.** A rules file line, a skill
  description, a lens: each line is read on every run, whether it fires or
  not. Prune it hardest.
- **Inline what every path needs; point to what only some paths need.** Put
  material for one branch in a separate file, behind a pointer line that
  names the condition for reading it.
- **Keep one meaning in one place.** A second copy goes stale and gives the
  meaning more weight than it has. Point to the first copy.
- **Do not restate the environment.** A config file, a `--help` output or a
  directory listing is the source. Write down only what the agent cannot find
  by looking: the unwritten convention, the reason, the trap.
- **Keep related material together.** A concept's definition, its rules and
  its exceptions sit under one heading.

## Steps

- Each step ends on a completion criterion that the agent can check: "every
  changed public member has a test", not "the tests are sufficient".
- A demanding criterion ("every writer listed") drives the digging; a vague
  one ("understand the code") invites a step closed too early.

## Skill trigger descriptions

The description is the pointer that decides when the agent loads the skill.

- Put the main trigger word first.
- Give one trigger per distinct case; synonyms of one case are one trigger.
- Do not repeat in the description what the body says.
- A skill that only a person starts needs no trigger list: a one-line
  summary is enough, and it costs no context.

## Length budget

- A rule: one bullet, at most three lines.
- A rules file: under 200 lines. Past that, split it by branch and point to
  the parts.
- Test each sentence: does it change what the agent does compared with its
  default? If not, delete the whole sentence. Do not trim words from it.

## Test the rule

A rule is a guess until an agent runs on it. Give a fresh agent the text and
a task the rule is about, and read what it does. Run it on a case where the
rule must not apply too. When two readers disagree on whether a sentence
changes behaviour, run it; do not debate it.
