# The project glossary

The glossary is the repository's list of domain terms: one name per concept,
and the synonyms that name must replace. Agents use it to name code, tests and
documents in the project's own language. It is a repository file; the profile
key `glossary` gives its path (default `null`: no glossary).

## Shape

```markdown
# <Context name>

<One or two sentences: what this context is.>

## Language

**Order**:
A request from a customer for one or more items.
Not: the payment for those items (that is an Invoice).
_Avoid_: purchase, transaction
```

## Rules

- **One term per entry.** When two words name one concept, pick one. List the
  others under `_Avoid_`.
- **Define what the term is**, in one or two sentences, not what it does.
- **Say what it is not** when a near concept exists, with the other term's name.
- **Domain terms only.** A general programming concept (timeout, retry, cache)
  does not go in, even when the code uses it often.
- **No implementation detail.** The glossary is not a spec and not a place for
  decisions; a decision goes to an ADR (`adr.md`).
- Group terms under subheadings when clusters occur; a flat list is correct
  for one small area.

## How the pipeline uses it

- `VOCABULARY` carries the glossary into the payloads of the unit test author,
  the integration test author, the implementer and the reviewer pass that
  answers the `style` questions.
  For the blind unit test author, the glossary file is staged into
  `.agent-staging/`, because that author reads nothing outside it and the
  test paths.
- That pass flags a name that uses a term the glossary lists under
  `_Avoid_` (`reviewer-lenses/style.md`).
- A build that introduces a new domain term adds its entry in the same PR.
- A product-model concept (`product-model.md`) and its glossary entry use the
  same term with the same meaning.
