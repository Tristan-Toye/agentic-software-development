#!/usr/bin/env python3
"""Phase 2's doc-comment lint: read the stubs alone, list the words and gaps a
blind reader will resolve two ways, before `contract-reviewer` is spawned.

The orchestrator writes every documentation comment; a blind test author and
an implementer read them without the dossier. Recorded rulings came from the
same few phrasings: "rounds" with no mode, "equal" on a record that holds a
list, "blank" (empty or whitespace), "sorted" with no key or direction,
"exactly"/"only" with no set-or-element, "coalesces", "discarded", an error
variant no comment names, a rule cited by name with no quoted clause, a
composed value with no parser citation, an `(inferred)` marker left as the
contract. This script finds those places
mechanically so the orchestrator fixes the comment (or accepts it, knowingly)
and the reviewer then spends its budget on readings a script cannot find.

Reads stub files only; never the dossier, never a body. No model, no network.

Comment forms: `///`, `//`, `#`, `--` line comments, `/* */` and `/** */` blocks, and
Python docstrings. A TypeScript or JavaScript file (`.ts .tsx .mts .cts .js .jsx .mjs
.cjs`) reads JSDoc `/** ... */` and `//` only: a `#private` field and a triple quote inside a
string are code there. Its error types are an `enum` whose name ends in Error (or Err,
Failure, Refusal, Exception), a `class ...Error extends ...`, and a `type ...Error = "a" |
"b"` union of string literals (each literal is a variant).

Rules (a finding is `LINT <path>:<line> [<rule>] <message>`):

    vague-word      a word in the table below with none of its accepted
                    qualifiers in the same comment
    error-variant   a variant of an error enum / error class declared in the
                    stubs that no comment names
    rule-by-name    a comment that cites a rule or ADR by name and quotes no
                    clause (a quoted phrase of three or more words)
    inferred        a comment that carries an `(inferred)` marker
    parser-cite     a producer of a composed value with no parser citation. A producer
                    returns a string type or a branded id type (`RunId`, `Slug`), and
                    its comment names an id, identifier, key, slug, cron, schedule,
                    decimal text or token, or says unique, short or standard. A member
                    that takes the value (a parameter that names it, with no producing
                    word, or a comment that starts Parses, Checks, Looks up, ...) is a
                    consumer and is quiet. The citation is a `path:line` in a sentence
                    that holds one of those words, or after `Parser:` / `Parsed by:`.

Limits of parser-cite (the contract reviewer stays the check of record): quiet on a member
with no readable signature or no declared return type, on a collection or a record that
holds composed values, on a type alias of another name, and on a format that none of the
words above name. A `path:line` of other behaviour in the same sentence silences it. The
words unique, short and standard also flag a string that no parser reads.

Usage:
    lint_stub_docs.py FILE [FILE ...]
    lint_stub_docs.py --root X --paths a.py,b.rs
    lint_stub_docs.py --selftest

Exit 0 clean, 1 findings (printed, capped at 40 lines), 2 unreadable file.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile

# (rule word, regex that finds it, regex of qualifiers that settle it, what to state)
VAGUE = [
    ("rounds", r"\bround(?:s|ed|ing)?\b", r"half|banker|toward|away from|floor|ceil|truncat|nearest|up\b|down\b",
     "name the rounding mode (half-up, half-even, toward zero, ...)"),
    ("equal", r"\bequal(?:s|ity)?\b|\bidentical\b", r"by value|by reference|element|ordinal|case|same order|"
     r"structural|field|reference|order-?insensitive|ignoring|compared",
     "say what equality means (by reference or value; whether collection members and order count)"),
    ("blank", r"\bblank\b", r"empty|whitespace|space|null|none",
     "say whether blank means empty, whitespace-only, or null"),
    ("sorted", r"\bsorted\b|\bordered\b|\bin order\b", r"ascending|descending|by \w+|oldest|newest|first|last|"
     r"alphabetic|numeric|key|insertion|stable",
     "state the sort key and direction"),
    ("exactly", r"\bexactly\b|\bonly\b", r"each|every|whole|no other|set\b|elements?|nothing else|at most|"
     r"at least|unique|one time|once|times?\b",
     "say whether it bounds the whole set or each element"),
    ("discarded", r"\bdiscard(?:s|ed)?\b", r"means|i\.e\.|that is|without|not stored|silently|logged|no event|"
     r"returns|raises|dropped|ignored|:",
     "say what happens to the value, and whether anything is signalled"),
    ("coalesces", r"\bcoalesc\w+", r"means|i\.e\.|that is|second|later|receives|same result|each caller|"
     r"returns|one call|:",
     "say what the second caller receives"),
    ("fails its checks", r"\bfails? (?:its|the|all|any) (?:checks?|validation|tests?)\b",
     r"means|i\.e\.|that is|raises|returns|refuses|error|:|when",
     "name each check and the error it produces"),
]
RULE_CITE = re.compile(r"\bADR[- ]?\d+\b|\b(?:the\s+)?[\w-]+(?:\s+[\w-]+){0,2}\s+rule\b|\brule of\b|\bper (?:the )?rule\b",
                       re.I)
QUOTED_CLAUSE = re.compile(r"[\"“`][^\"”`]*\b\w+\s+\w+\s+\w+[^\"”`]*[\"”`]")
COMPOSED_NOUNS = [r"ids?|identifiers?", r"keys?", r"slugs?", r"crons?|schedules?", r"decimal (?:text|string)s?",
                  r"tokens?"]
NOUN_PARAMS = [("id", "identifier"), ("key",), ("slug",), ("cron", "schedule"), ("decimal",), ("token",)]
FORM_WORD = re.compile(r"\b(?:%s|unique|short|standard)\b" % "|".join(COMPOSED_NOUNS), re.I)
CONSUMING = re.compile(r"^\W*(?:pars|validat|check|accept|match|decod|read|load|fetch|find|look(?:s)? up)\w*", re.I)
PRODUCING = re.compile(r"\b(?:mint|generate|produce|make|create|build|compose|derive|encode|format)s?\b|\bnew\b|\bunique\b",
                       re.I)
PATH_REF = r"[\w-]\.[A-Za-z]\w*(?:@[\w.-]+)?:\d+"
PATH_LINE = re.compile(PATH_REF)
PARSER_CLAUSE = re.compile(r"\b(?:parser|parsed by):\s*[`\"(]?[^\s`\"]*" + PATH_REF, re.I)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"`(])")
STRING_TYPE = re.compile(r"(?:[\w]+(?:::|\.))*(?:String|str|string)$|(?:[\w]+(?:::|\.))*(?:[A-Z]\w*?)?"
                         r"(?:Id|ID|Uuid|Key|Slug|Token|Cron|CronExpression|Identifier)$")
WRAPPER = re.compile(r"^(?:[\w]+(?:::|\.))*(?:Option|Optional|Result|Promise|Task|ValueTask|Box|Arc|Rc|Cow|Readonly)"
                     r"\s*[<\[](.*)[>\]]$")
MODIFIERS = re.compile(r"^(?:(?:pub(?:\s*\([^)]*\))?|export|default|public|private|protected|internal|static|async|"
                       r"abstract|virtual|override|readonly|declare|sealed)\s+)+")
ERROR_ENUM = re.compile(r"\b(?:enum|class)\s+(\w*(?:Err|Error|Failure|Refusal|Exception)\w*)\b[^{:\n]*[{:(]")
LINE_COMMENT = re.compile(r"^\s*(?:///?!?|//!|#|--)\s?(.*)$")
TS_LINE_COMMENT = re.compile(r"^\s*//\s?(.*)$")
TS_EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
TS_ERROR_UNION = re.compile(r"^\s*(?:export\s+)?type\s+(\w*(?:Err|Error|Failure|Refusal|Exception)\w*)\s*(?:<[^>]*>)?\s*=\s*(.*)$")
STAR_COMMENT = re.compile(r"^\s*(?:/\*\*?|\*/?)\s?(.*?)\s*(?:\*/)?$")
MAX_OUT = 40


def is_ts(path: str) -> bool:
    return path.lower().endswith(TS_EXTS)


def doc_blocks(text: str, ts: bool = False) -> list[tuple[int, str]]:
    """(first line, comment text) of every comment run and triple-quoted docstring; with `ts`, JSDoc and `//` only."""
    lines = text.splitlines()
    line_comment = TS_LINE_COMMENT if ts else LINE_COMMENT
    blocks: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not ts and ('"""' in line or "'''" in line):
            quote = '"""' if '"""' in line else "'''"
            start = i
            body = line.split(quote, 1)[1]
            if quote in body:
                blocks.append((start + 1, body.split(quote, 1)[0]))
                i += 1
                continue
            parts = [body]
            i += 1
            while i < len(lines) and quote not in lines[i]:
                parts.append(lines[i])
                i += 1
            if i < len(lines):
                parts.append(lines[i].split(quote, 1)[0])
            blocks.append((start + 1, " ".join(p.strip() for p in parts)))
            i += 1
            continue
        m = line_comment.match(line) or (STAR_COMMENT.match(line) if re.match(r"^\s*(?:/\*|\*)", line) else None)
        if m:
            start = i
            parts = [m.group(1)]
            i += 1
            while i < len(lines):
                n = line_comment.match(lines[i]) or (
                    STAR_COMMENT.match(lines[i]) if re.match(r"^\s*(?:/\*|\*)", lines[i]) else None)
                if not n:
                    break
                parts.append(n.group(1))
                i += 1
            blocks.append((start + 1, " ".join(p.strip() for p in parts if p.strip())))
            continue
        i += 1
    return blocks


def error_variants(text: str) -> list[tuple[int, str, str]]:
    """(line, enum, variant) for every error enum declared in the file; for a
    Python/C#/TypeScript error class the type itself is the one 'variant'; for a
    TypeScript `type XError = "a" | "b"` each string literal is one."""
    out: list[tuple[int, str, str]] = []
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        u = TS_ERROR_UNION.match(line)
        if u:
            body = [u.group(2)]
            j = idx + 1
            while j < len(lines) and lines[j].strip().startswith("|"):
                body.append(lines[j])
                j += 1
            for lit in re.findall(r"[\"'`]([\w.-]+)[\"'`]", " ".join(body)):
                out.append((idx + 1, u.group(1), lit))
            continue
        m = ERROR_ENUM.search(line)
        if not m:
            continue
        name = m.group(1)
        if re.search(r"\benum\b", line):
            depth = line.count("{") - line.count("}")
            body = [line.split("{", 1)[1]] if "{" in line else []
            j = idx + 1
            while j < len(lines) and (depth > 0 or not body):
                body.append(lines[j])
                depth += lines[j].count("{") - lines[j].count("}")
                j += 1
                if depth <= 0 and body:
                    break
            for chunk in re.split(r"[,\n]", " ".join(body)):
                chunk = re.sub(r"//.*|///.*|#.*", "", chunk).strip(" {}\t;")
                v = re.match(r"([A-Z]\w*)", chunk)
                if v and v.group(1) != name:
                    out.append((idx + 1, name, v.group(1)))
        else:
            out.append((idx + 1, name, name))
    return out


def split_top(text: str) -> list[str]:
    """Split at the commas that no bracket encloses."""
    parts, depth, cur = [], 0, ""
    for i, ch in enumerate(text):
        if ch in "([<{":
            depth += 1
        elif ch in ")]}" or (ch == ">" and text[i - 1:i] not in ("-", "=")):
            depth -= 1
        if ch == "," and depth <= 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return [p.strip() for p in parts + [cur] if p.strip()]


def declaration(lines: list[str], first: int) -> str:
    """The signature that follows a comment block at 0-based line `first`, joined; attributes are skipped."""
    out, depth, attr = "", 0, 0
    for line in lines[first:first + 20]:
        s = line.strip()
        if not out and (attr > 0 or s.startswith(("#[", "@", "["))):
            attr += s.count("[") + s.count("(") - s.count("]") - s.count(")")
            continue
        if not s or s.startswith(("//", "/*", "#", "--", '"', "'")) or (depth <= 0 and s.startswith("}")):
            break
        out = (out + " " + s).strip()
        depth += s.count("(") - s.count(")")
        if depth <= 0 and re.search(r"[{;:,}]$|\{|=>", s):
            break
    return out


def def_before(lines: list[str], doc_line: int) -> str:
    """The `def` that a Python docstring at 0-based line `doc_line` documents, or "" (a module or class docstring)."""
    for i in range(doc_line - 1, max(doc_line - 20, -1), -1):
        if re.match(r"\s*(?:async\s+)?def\s", lines[i]):
            return " ".join(x.strip() for x in lines[i:doc_line])
        if not lines[i].strip() or re.match(r"\s*class\s", lines[i]):
            break
    return ""


def declared(lines: list[str], start: int, ts: bool) -> str:
    """The declaration that the comment block starting at 0-based line `start` documents."""
    head = lines[start].strip()
    if not ts and ('\"\"\"' in head or "'''" in head):
        return def_before(lines, start)
    end = start
    if head.startswith("/*"):
        while end < len(lines) - 1 and "*/" not in lines[end]:
            end += 1
        end += 1
    while end < len(lines) and lines[end].strip().startswith(("//", "#", "--", "*", "/*")) \
            and not lines[end].strip().startswith("#["):
        end += 1
    return declaration(lines, end)


def signature(decl: str) -> tuple[str, list[tuple[str, str]]] | None:
    """(return or field type, [(name, type) of each parameter]); None when the line declares neither."""
    decl = MODIFIERS.sub("", decl)
    angle = re.match(r"[^(<:=]*\w<", decl)
    if angle:  # drop the generic list: a bound such as `F: Fn(u8)` is no parameter list
        depth = 0
        for i in range(angle.end() - 1, len(decl)):
            depth += 1 if decl[i] == "<" else -1 if decl[i] == ">" and decl[i - 1] not in "-=" else 0
            if depth == 0:
                decl = decl[:angle.end() - 1] + decl[i + 1:]
                break
    open_at = decl.find("(")
    if open_at < 0 or re.match(r"[\w$]+\??\s*:", decl):
        field = re.match(r"(?:(?:const|let|var)\s+)?[\w$#]+\??\s*:(?!:)\s*([^={;]+?)\s*(?:[=;,{}].*)?$", decl) \
            or re.match(r"([\w.]+(?:<.*>)?\??)\s+\w+\s*\{\s*get\b", decl)
        return (field.group(1), []) if field else None
    depth, close_at = 0, -1
    for i in range(open_at, len(decl)):
        depth += {"(": 1, ")": -1}.get(decl[i], 0)
        if depth == 0:
            close_at = i
            break
    if close_at < 0:
        return None
    head, rest = decl[:open_at].strip(), decl[close_at + 1:].strip()
    params = []
    for p in split_top(decl[open_at + 1:close_at]):
        p = p.split("=")[0].strip()
        if ":" in p.replace("::", ""):
            name, kind = re.split(r"(?<!:):(?!:)", p, maxsplit=1)
        else:
            kind, _, name = p.rpartition(" ")
        params.append((name.strip(" ?&*."), kind.strip()))
    if rest.startswith("->"):
        ret = re.split(r"\{|;|\bwhere\b|:\s*(?:\.\.\.|$|pass\b|raise\b)", rest[2:])[0]
    elif rest.startswith(":"):
        ret = re.split(r"\{|;|=>", rest[1:])[0]
    else:  # C#: the type stands before the name
        before = re.match(r"(.+?)\s+[\w]+(?:<[^()]*>)?$", head)
        if not before or re.search(r"\b(?:fn|def|function|const|let|var|new|return)\b|=", head):
            return "", params
        ret = before.group(1)
    return ret.strip(" ,:"), params


def string_like(kind: str) -> bool:
    """A string or a branded id, bare or in one optional, result or future wrapper; never a collection."""
    kind = re.sub(r"'\w+\s*,?|&|\bmut\b|\|\s*(?:null|undefined|None)\b", "", kind).strip().rstrip("?").strip()
    wrapped = WRAPPER.match(kind)
    if wrapped:
        parts = split_top(wrapped.group(1))
        return bool(parts) and string_like(parts[0])
    return bool(STRING_TYPE.match(kind))


def takes_value(flat: str, params: list[tuple[str, str]]) -> bool:
    """True when a parameter is named or typed as a composed value that the comment names."""
    words = set()
    for name, kind in params:
        for part in (name, kind):
            words.update(w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", part))
    return any(re.search(r"\b(?:%s)\b" % noun, flat, re.I) and words.intersection(forms + tuple(f + "s" for f in forms))
               for noun, forms in zip(COMPOSED_NOUNS, NOUN_PARAMS))


def uncited_producer(flat: str, decl: str) -> str | None:
    """The format word of a producer's comment that cites no parser, or None."""
    word = FORM_WORD.search(flat)
    sig = signature(decl) if word else None
    if not sig or not string_like(sig[0]) or CONSUMING.match(flat):
        return None
    if takes_value(flat, sig[1]) and not PRODUCING.search(flat):
        return None
    if PARSER_CLAUSE.search(flat) or any(FORM_WORD.search(s) and PATH_LINE.search(s) for s in SENTENCE_END.split(flat)):
        return None
    return word.group(0)


def lint_text(path: str, text: str) -> list[str]:
    found: list[str] = []
    blocks = doc_blocks(text, is_ts(path))
    lines = text.splitlines()
    for line_no, comment in blocks:
        flat = " ".join(comment.split())
        if "(inferred)" in flat.lower():
            found.append("LINT %s:%d [inferred] an `(inferred)` comment is a guess about the code, not a "
                         "contract: write the authored comment" % (path, line_no))
        for word, trigger, qualifier, advice in VAGUE:
            m = re.search(trigger, flat, re.I)
            if m and not re.search(qualifier, flat, re.I):
                found.append("LINT %s:%d [vague-word] %r: %s" % (path, line_no, m.group(0), advice))
        word = uncited_producer(flat, declared(lines, line_no - 1, is_ts(path)))
        if word:
            found.append("LINT %s:%d [parser-cite] %r: cite the parser of this value by path:line, with one "
                         "literal it accepts and one it refuses" % (path, line_no, word))
        if RULE_CITE.search(flat) and not QUOTED_CLAUSE.search(flat):
            found.append("LINT %s:%d [rule-by-name] cites a rule by name with no quoted clause: restate its "
                         "observable clauses in the comment" % (path, line_no))
    all_docs = " ".join(" ".join(c.split()) for _, c in blocks)
    for line_no, enum, variant in error_variants(text):
        if not re.search(r"\b" + re.escape(variant) + r"\b", all_docs):
            found.append("LINT %s:%d [error-variant] %s.%s is named by no doc comment: say when it is "
                         "returned or raised" % (path, line_no, enum, variant))
    return found


def lint_files(paths: list[str]) -> tuple[list[str], list[str]]:
    findings: list[str] = []
    bad: list[str] = []
    stubs_docs: dict[str, str] = {}
    texts: dict[str, str] = {}
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                texts[p] = fh.read()
        except OSError as exc:
            bad.append("%s: %s" % (p, exc))
            continue
        stubs_docs[p] = " ".join(" ".join(c.split()) for _, c in doc_blocks(texts[p], is_ts(p)))
    corpus = " ".join(stubs_docs.values())
    for p, text in texts.items():
        for f in lint_text(p, text):
            # an error variant named in a sibling stub's comment counts as named
            m = re.search(r"\[error-variant\] (\w+)\.(\w+) ", f)
            if m and re.search(r"\b" + re.escape(m.group(2)) + r"\b", corpus):
                continue
            findings.append(f)
    return findings, bad


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)
            print("SELFTEST FAIL  " + name)

    sample = '''
/// Rounds the total to cents.
/// Sorted by id ascending.
/// Two records are equal when every field matches.
/// Follows the park-fence rule of W-014.
/// (inferred) never use this
pub enum SaveError {
    Empty,
    Duplicate(String),
}
'''
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "stub.rs")
        with open(path, "w") as fh:
            fh.write(sample)
        findings, bad = lint_files([path])
        joined = "\n".join(findings)
        check("rounding without a mode is found", "[vague-word] 'Rounds'" in joined)
        check("a sort with key and direction is quiet", "'Sorted'" not in joined)
        check("equal with a qualifier is quiet", "'equal'" not in joined)
        check("rule by name is found", "[rule-by-name]" in joined)
        check("inferred is found", "[inferred]" in joined)
        check("unnamed error variants are found", "SaveError.Empty" in joined and "SaveError.Duplicate" in joined)
        py = os.path.join(tmp, "stub.py")
        with open(py, "w") as fh:
            fh.write('class BadInput(ValueError):\n    pass\n\n'
                     'def f(x):\n    """Rounds half-up to cents. Raises BadInput on a blank name (empty or '
                     'whitespace). Discards nothing. Follows the \\"drain before close\\" rule."""\n'
                     '    raise NotImplementedError\n')
        findings, _ = lint_files([py])
        check("a fully qualified python docstring is clean: %s" % findings, findings == [] or all(
            "discard" in f for f in findings))
        ts = os.path.join(tmp, "stub.ts")
        with open(ts, "w") as fh:
            fh.write('export type SaveError = "empty" | "duplicate"\n\n'
                     'export class QuotaError extends Error {}\n\n'
                     '/**\n * Rounds the total to cents.\n * @throws {QuotaError} when the quota is exhausted\n */\n'
                     'export function total(items: Item[]): number {\n  throw new Error("not implemented: total")\n}\n\n'
                     'export class Cart {\n  #count = 0\n  // Returns "empty" for a cart with no item (zero items).\n'
                     '  save(): void {\n    throw new Error("not implemented: save")\n  }\n}\n')
        findings, _ = lint_files([ts])
        joined = "\n".join(findings)
        check("ts: a JSDoc vague word is found at its first line", "stub.ts:5 [vague-word] 'Rounds'" in joined)
        check("ts: an error class a JSDoc @throws names is quiet", "QuotaError" not in joined)
        check("ts: a union literal no comment names is found", "SaveError.duplicate" in joined
              and "SaveError.empty" not in joined)
        check("ts: a #private field is no comment", not any(":12 " in f for f in findings))
        def cited(name: str, source: str) -> bool:
            stub = os.path.join(tmp, name)
            with open(stub, "w") as fh:
                fh.write(source)
            return any("[parser-cite]" in f for f in lint_files([stub])[0])

        for doc in ("A new id, unique per run.", "A short unique key.", "Mints the run id.",
                    "The schedule, as a standard cron.", "Cron expression for the nightly job.",
                    "Generates a slug from the title.", "Produces a cron expression.",
                    "Return the decimal text of the amount.", "Returns a cron expression for the nightly run.",
                    "Returns a cron expression, kept from the base (src/old.rs:5). Behaviour moved.".replace(
                        " (src/old.rs:5). Behaviour moved.", ". Behaviour moved from src/old.rs:5.")):
            check("parser-cite: producer found: " + doc,
                  cited("p.rs", "/// %s\npub fn a(title: &str) -> String;\n" % doc))
        for doc, decl in (("Renders the slug in the header.", "fn header(slug: &Slug);"),
                          ("Renders the slug in the header.", "fn header(slug: &str) -> String;"),
                          ("Returns a list of slugs.", "fn slugs() -> Vec<String>;"),
                          ("Parses an identifier of the form `abc-1`.", "fn parse(text: &str) -> Result<RunId, E>;"),
                          ("The display name of the user with this id.", "fn name(id: &UserId) -> String;"),
                          ("Looks up a project by slug.", "fn find(slug: &str) -> Option<Project>;")):
            check("parser-cite: quiet: %s %s" % (doc, decl), not cited("q.rs", "/// %s\n%s\n" % (doc, decl)))
        for tail in ("Parser: src/slug.rs:12, accepts \"a-1\", refuses \"A 1\".", "Parsed by: `vendor/x.rs@1.2:4`."):
            check("parser-cite: a parser clause is quiet: " + tail,
                  not cited("c.rs", "/// Mints a short slug. %s\nfn b() -> Slug;\n" % tail))
        check("parser-cite: a citation in the sentence of the format is quiet",
              not cited("c.rs", "/// A cron that src/s.rs:41 parses.\nfn b() -> String;\n"))
        for name, source in (
                ("f.rs", "pub struct R {\n    /// A short unique key.\n    pub key: String,\n}\n"),
                ("m.rs", "/// Mints the run id.\n#[must_use]\npub async fn mint(\n    project_id: &str,\n"
                         ") -> anyhow::Result<RunId> {\n"),
                ("t.ts", "/** Mints the run id. */\nexport const mint = (n: number): Promise<string> => todo()\n"),
                ("i.ts", "interface R {\n  // The run id.\n  next(): RunId | null\n}\n"),
                ("d.py", "def mint(title: str) -> str:\n    \"\"\"Mints the run id.\"\"\"\n"),
                ("h.py", "# Mints the run id.\n@cache\ndef mint() -> Optional[str]:\n    ...\n"),
                ("g.rs", "/// Builds the key.\nfn k<F: Fn(u8) -> u8>(f: F) -> String;\n"),
                ("e.ts", "/** The cron expression. */\nexport function cron(n: number): CronExpression\n"),
                ("s.cs", "/// Mints the run id.\npublic static string Mint(int n);\n")):
            check("parser-cite: signature read: " + name, cited(name, source))
        findings, bad = lint_files([os.path.join(tmp, "missing.rs")])
        check("an unreadable file is reported", bool(bad) and not findings)
    print("selftest: %d failure(s)" % len(failures))
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("files", nargs="*")
    ap.add_argument("--root")
    ap.add_argument("--paths", help="comma list, relative to --root")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    paths = list(args.files)
    if args.paths:
        paths += [os.path.join(args.root or ".", p.strip()) for p in args.paths.split(",") if p.strip()]
    if not paths:
        ap.error("name at least one stub file")
    findings, bad = lint_files(paths)
    for b in bad:
        print("lint_stub_docs: cannot read %s" % b, file=sys.stderr)
    for f in findings[:MAX_OUT]:
        print(f)
    if len(findings) > MAX_OUT:
        print("LINT ... %d more" % (len(findings) - MAX_OUT))
    print("DOC-LINT: %d finding(s) over %d file(s)" % (len(findings), len(paths) - len(bad)))
    return 2 if bad else (1 if findings else 0)


if __name__ == "__main__":
    sys.exit(main())
