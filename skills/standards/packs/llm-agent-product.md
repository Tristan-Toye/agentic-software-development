---
pack: llm-agent-product
summary: Products that call a language model - prompts as code, evals before ship, tool design, untrusted model output, bounded loops.
detect:
  - package.json :: "(@anthropic-ai/sdk|openai|ai|@ai-sdk/[\w-]+|langchain|@langchain/[\w-]+|llamaindex)"\s*:
  - pyproject.toml :: (?m)(^|["'\s,\[])(anthropic|openai|langchain[\w-]*|llama[-_]index[\w-]*)\b
  - requirements*.txt :: (?m)^\s*(anthropic|openai|langchain[\w-]*|llama[-_]index[\w-]*)\b
  - Pipfile :: (?m)^\s*(anthropic|openai|langchain[\w-]*|llama[-_]index[\w-]*)\s*=
roles: [implementer, plan, reviewer:architecture, reviewer:correctness, reviewer:security]
---

# Language-model products

The text that a model sees (prompts, tool definitions, tool results, skill
bodies) is code. A change to it is a behavior change.

- **LLM 1.** Keep every prompt, tool description and skill body in version
  control. Review a change in the rendered text that the model sees, not in
  the source that builds it.
- **LLM 2.** Prove a model-policy change (prompt, model, tool description,
  sampling settings) with an eval before it ships. Run repeated trials
  against the current version, and report intervals, not one pass rate.
  Compare tool calls, tool errors and tokens too: a tie in pass rate can
  hide retries. A deterministic change uses a regression test instead.
- **LLM 3.** Put a behavior change of an agent behind a flag that a person
  can turn off without a deploy, until its eval and its first live results
  agree.
- **LLM 4.** Model output is untrusted input. Parse it through a schema into
  a domain type before code acts on it (ASD 4). Content that the model
  reads (user text, files, tool results, retrieved pages) is data, never
  instructions.
- **LLM 5.** Code, not the prompt, decides which tools, credentials and
  tenant an agent can use. Text that the model reads or writes never grants
  a permission.
- **LLM 6.** Give a tool few, concrete input fields. A field that the model
  fills is required and nullable, never optional or defaulted, so the model
  states each choice. Code turns `null` into the default.
- **LLM 7.** A tool result gives usable identifiers and state. An expected
  model mistake (a missing, conflicting or invalid input) returns a
  structured error that the model can read and correct. A fault throws
  (ASD 1, ASD 2).
- **LLM 8.** The model makes the semantic choice from evidence; code checks
  and executes it. Add expressiveness to the tool. Do not hard-code synonym
  or mapping tables to make up for a narrow tool.
- **LLM 9.** Bound every agent loop: a step limit, a token or cost budget,
  and a time limit. A loop that reaches a bound ends with an outcome that
  the caller and the logs can see.
- **LLM 10.** Keep workflow progress, approvals and resume points in durable
  state, not only in the conversation. Context compaction must not lose them.
- **LLM 11.** Budget always-on context. Measure the serialized size of tool
  definitions, results and skill bodies before you add to them; the number
  of tools alone misleads. Write only what the model cannot know.
- **LLM 12.** Pair each prohibition in a prompt with what it permits and the
  fallback path; a prohibition alone becomes a refusal. Each example in a
  prompt is a valid input.
- **LLM 13.** A stored model or tool output keeps every shape that it had.
  To change a stored shape, add a migration and a test over fixtures of the
  old shapes.
- **LLM 14.** Unit and integration tests replace the model with fixed
  fixtures. Only an eval calls a live model.
