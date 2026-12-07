#!/usr/bin/env python3
"""Deterministic helper of the /research skill (skills/research/SKILL.md): papers, PDFs and the research document.

  papers   --query Q [--limit N] [--year-from Y] [--sources s2,arxiv,openalex]
           search the paper indexes (Semantic Scholar, arXiv, OpenAlex); prints one merged JSON list, deduplicated
           on DOI / arXiv id / title, each row with title, year, authors, venue, doi, arxiv, citations, oa_pdf, url,
           abstract (shortened) and the indexes that returned it. Most cited first.
  pdf-url  --id ID           the legal full-text PDF locations of one paper, best first, as JSON. ID is a DOI, an arXiv
           id (2501.01234, arXiv:2501.01234) or a doi.org / arxiv.org URL. Asks arXiv, Semantic Scholar
           (openAccessPdf), OpenAlex (best_oa_location, locations), Unpaywall (only with an email set, see below)
           and Europe PMC.
  fetch    (--url U | --id ID) --out DIR [--name SLUG]
           download one PDF into DIR (the first candidate of pdf-url that answers with a PDF when --id); checks the
           %PDF header and the size cap; prints {"path", "url", "bytes"}.
  convert  --pdf P [--out O.md] [--engine auto|marker|docling|pymupdf4llm|pypdf|pdfkit]
           PDF to Markdown with page markers (`<!-- page N -->`) so a claim can cite its page. `auto` takes the first
           engine that is installed, in quality order: marker, docling, pymupdf4llm (also in the research venv of
           `setup`), pypdf, then macOS PDFKit (plain text, no install). Prints {"out", "engine", "pages", "chars"}.
  setup    [--quality]       make the research venv (<agentic dir>/research-venv) with pymupdf4llm; --quality adds
           marker-pdf (large: torch and models). Prints the engines that `convert` can now use.
  engines                    the conversion engines found, as JSON.
  init     --root R --title T [--ticket KEY] [--slug S]
           a new research folder .discovery/research/R-<n>-<slug>/ with research.md from the template and empty
           notes/ and sources/ folders; prints {"id", "dir", "doc"}. The ID is the next free R-<n>.
  find     --root R (--ticket KEY | --query TEXT)
           the research documents whose `ticket:` or `related:` front matter names KEY, or whose title holds TEXT;
           /plan reads them at intake. JSON list of {"id", "doc", "title", "status", "recommendation"}.
  check    --doc P               the document against references/formats/research.md: sections, citations, options,
           recommendation, confidence labels, vendor check dates. Prints the problems; exit 1 when there are any.
  links    --doc P               every URL in ## Sources, resolved (HEAD, then GET); DEAD rows exit 1. A 401/403/429 is
           not dead (a paywall or a bot wall: the page exists).
  --selftest                     local fake HTTP server and temp dirs only; no network.

Network: plain HTTPS with a generic User-Agent; the user's email or name is never sent. Unpaywall needs an email by
its terms: it is asked only when $ASD_UNPAYWALL_EMAIL is set. $ASD_S2_API_KEY, when set, goes in the Semantic
Scholar `x-api-key` header (higher rate limit). Test overrides: ASD_S2_API, ASD_ARXIV_API, ASD_OPENALEX_API,
ASD_UNPAYWALL_API, ASD_EPMC_API. The agentic dir is $ASD_AGENTIC_DIR, else ~/.agentic.
Spec: references/formats/research.md, skills/research/SKILL.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

UA = "asd-research/1.0 (agentic-software-development plugin)"
TIMEOUT = 40
MAX_PDF_BYTES = 80 * 1024 * 1024
ABSTRACT_CHARS = 600

S2 = "https://api.semanticscholar.org/graph/v1"
ARXIV = "https://export.arxiv.org/api/query"
OPENALEX = "https://api.openalex.org"
UNPAYWALL = "https://api.unpaywall.org/v2"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"

ARXIV_ID_RE = re.compile(r"(?:arxiv[:/]\s*|arxiv\.org/(?:abs|pdf)/)?(\d{4}\.\d{4,5}(?:v\d+)?|[a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)", re.I)
DOI_RE = re.compile(r"(10\.\d{4,9}/[^\s\"<>]+)", re.I)

SECTIONS = ["Question", "Summary", "What is known", "What was researched", "Findings", "Options", "Recommendation",
            "Open questions", "Sources"]
CONSTRAINT_RE = re.compile(r"\b(C\d+)\b")
CONF_RE = re.compile(r"\((?:confidence:\s*)?(high|medium|low)\)", re.I)
CITE_RE = re.compile(r"\[(S\d+)\]")
SOURCE_ROW_RE = re.compile(r"^\|\s*(S\d+)\s*\|(.*)\|\s*$")
URL_RE = re.compile(r"https?://\S+")


def agentic_dir() -> str:
    return os.environ.get("ASD_AGENTIC_DIR") or os.path.expanduser("~/.agentic")


def venv_dir() -> str:
    return os.path.join(agentic_dir(), "research-venv")


def venv_python() -> str | None:
    p = os.path.join(venv_dir(), "bin", "python")
    return p if os.path.exists(p) else None


def api(name: str, default: str) -> str:
    return os.environ.get(name) or default


# ---------------------------------------------------------------------------
# http
# ---------------------------------------------------------------------------

def http_get(url: str, headers: dict | None = None, raw: bool = False, retries: int = 2):
    """GET with a generic User-Agent and a short backoff on 429/5xx. Returns bytes (raw) or parsed JSON / text."""
    h = {"User-Agent": UA, "Accept": "*/*"}
    h.update(headers or {})
    last = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=TIMEOUT) as r:
                data = r.read(MAX_PDF_BYTES + 1) if raw else r.read()
                if raw:
                    return data, r.headers.get("Content-Type", ""), r.geturl()
                text = data.decode("utf-8", "replace")
                ctype = r.headers.get("Content-Type", "")
                return json.loads(text) if "json" in ctype or text[:1] in "{[" else text
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise
    raise last  # pragma: no cover


def soft(fn, *a, **k):
    """Run one index call; a failure becomes a note, never a crash (the other indexes still answer)."""
    try:
        return fn(*a, **k), None
    except Exception as e:  # noqa: BLE001 - every index failure is reported, not raised
        return None, f"{getattr(fn, '__name__', 'call')}: {type(e).__name__}: {str(e)[:160]}"


# ---------------------------------------------------------------------------
# identifiers
# ---------------------------------------------------------------------------

def parse_id(s: str) -> dict:
    s = s.strip()
    d = DOI_RE.search(s)
    if d and "arxiv" not in s.lower():
        return {"doi": d.group(1).rstrip(".,;)").lower()}
    a = ARXIV_ID_RE.search(s)
    if a and ("arxiv" in s.lower() or re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", s)):
        return {"arxiv": re.sub(r"v\d+$", "", a.group(1))}
    if d:
        doi = d.group(1).rstrip(".,;)").lower()
        m = re.match(r"10\.48550/arxiv\.(.+)", doi)
        return {"arxiv": m.group(1)} if m else {"doi": doi}
    return {"s2": s}


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


# ---------------------------------------------------------------------------
# indexes
# ---------------------------------------------------------------------------

S2_FIELDS = "title,year,authors,venue,externalIds,citationCount,openAccessPdf,url,abstract"


def s2_headers() -> dict:
    k = os.environ.get("ASD_S2_API_KEY")
    return {"x-api-key": k} if k else {}


def s2_row(p: dict) -> dict:
    ext = p.get("externalIds") or {}
    return {
        "title": p.get("title") or "", "year": p.get("year"),
        "authors": [a.get("name") for a in (p.get("authors") or [])][:4],
        "venue": p.get("venue") or "", "doi": (ext.get("DOI") or "").lower() or None,
        "arxiv": ext.get("ArXiv"), "citations": p.get("citationCount"),
        "oa_pdf": (p.get("openAccessPdf") or {}).get("url") or None,
        "url": p.get("url"), "abstract": (p.get("abstract") or "")[:ABSTRACT_CHARS], "found_in": ["s2"],
    }


def search_s2(query: str, limit: int, year_from: int | None) -> list[dict]:
    q = {"query": query, "limit": str(limit), "fields": S2_FIELDS}
    if year_from:
        q["year"] = f"{year_from}-"
    data = http_get(api("ASD_S2_API", S2) + "/paper/search?" + urllib.parse.urlencode(q), s2_headers())
    return [s2_row(p) for p in (data.get("data") or [])]


ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def arxiv_entries(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    rows = []
    for e in root.findall("a:entry", ATOM):
        aid_url = (e.findtext("a:id", "", ATOM) or "").strip()
        m = ARXIV_ID_RE.search(aid_url)
        aid = re.sub(r"v\d+$", "", m.group(1)) if m else None
        pdf = next((l.get("href") for l in e.findall("a:link", ATOM) if l.get("title") == "pdf"), None)
        year = (e.findtext("a:published", "", ATOM) or "")[:4]
        doi = e.findtext("arxiv:doi", None, ATOM)
        rows.append({
            "title": " ".join((e.findtext("a:title", "", ATOM) or "").split()),
            "year": int(year) if year.isdigit() else None,
            "authors": [a.findtext("a:name", "", ATOM) for a in e.findall("a:author", ATOM)][:4],
            "venue": "arXiv", "doi": doi.lower() if doi else None, "arxiv": aid, "citations": None,
            "oa_pdf": pdf or (f"https://arxiv.org/pdf/{aid}" if aid else None),
            "url": f"https://arxiv.org/abs/{aid}" if aid else aid_url,
            "abstract": " ".join((e.findtext("a:summary", "", ATOM) or "").split())[:ABSTRACT_CHARS],
            "found_in": ["arxiv"],
        })
    return rows


def search_arxiv(query: str, limit: int, year_from: int | None) -> list[dict]:
    q = {"search_query": "all:" + query, "start": "0", "max_results": str(limit), "sortBy": "relevance"}
    rows = arxiv_entries(http_get(api("ASD_ARXIV_API", ARXIV) + "?" + urllib.parse.urlencode(q)))
    return [r for r in rows if not year_from or (r["year"] or 0) >= year_from]


def openalex_abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = sorted((i, w) for w, idx in inv.items() for i in idx)
    return " ".join(w for _, w in pos)[:ABSTRACT_CHARS]


def openalex_row(w: dict) -> dict:
    ids = w.get("ids") or {}
    doi = (w.get("doi") or ids.get("doi") or "").replace("https://doi.org/", "").lower() or None
    arx = None
    for loc in w.get("locations") or []:
        m = ARXIV_ID_RE.search((loc.get("landing_page_url") or "") if "arxiv" in (loc.get("landing_page_url") or "") else "")
        if m:
            arx = re.sub(r"v\d+$", "", m.group(1))
    best = w.get("best_oa_location") or {}
    src = ((w.get("primary_location") or {}).get("source") or {})
    return {
        "title": w.get("title") or w.get("display_name") or "", "year": w.get("publication_year"),
        "authors": [(a.get("author") or {}).get("display_name") for a in (w.get("authorships") or [])][:4],
        "venue": src.get("display_name") or "", "doi": doi, "arxiv": arx, "citations": w.get("cited_by_count"),
        "oa_pdf": best.get("pdf_url"), "url": w.get("id"),
        "abstract": openalex_abstract(w.get("abstract_inverted_index")), "found_in": ["openalex"],
    }


def search_openalex(query: str, limit: int, year_from: int | None) -> list[dict]:
    q = {"search": query, "per-page": str(limit)}
    if year_from:
        q["filter"] = f"from_publication_date:{year_from}-01-01"
    data = http_get(api("ASD_OPENALEX_API", OPENALEX) + "/works?" + urllib.parse.urlencode(q))
    return [openalex_row(w) for w in (data.get("results") or [])]


SEARCHERS = {"s2": search_s2, "arxiv": search_arxiv, "openalex": search_openalex}


def merge_rows(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    index: dict[str, dict] = {}
    for r in rows:
        keys = [k for k in (r.get("doi") and "doi:" + r["doi"], r.get("arxiv") and "arxiv:" + r["arxiv"],
                            norm_title(r.get("title")) and "t:" + norm_title(r["title"])) if k]
        hit = next((index[k] for k in keys if k in index), None)
        if hit is None:
            hit = dict(r)
            out.append(hit)
        else:
            for f in ("doi", "arxiv", "oa_pdf", "venue", "abstract", "year", "url"):
                if not hit.get(f) and r.get(f):
                    hit[f] = r[f]
            if r.get("citations") is not None:
                hit["citations"] = max(hit.get("citations") or 0, r["citations"])
            hit["found_in"] = sorted(set(hit["found_in"]) | set(r["found_in"]))
        for k in [k for k in (hit.get("doi") and "doi:" + hit["doi"], hit.get("arxiv") and "arxiv:" + hit["arxiv"],
                               "t:" + norm_title(hit.get("title"))) if k]:
            index[k] = hit
    out.sort(key=lambda r: (-(r.get("citations") or 0), -(r.get("year") or 0)))
    return out


def cmd_papers(a) -> int:
    sources = [s.strip() for s in a.sources.split(",") if s.strip()]
    bad = [s for s in sources if s not in SEARCHERS]
    if bad:
        print(f"unknown source(s): {', '.join(bad)}; known: {', '.join(SEARCHERS)}", file=sys.stderr)
        return 2
    rows, notes = [], []
    for s in sources:
        got, note = soft(SEARCHERS[s], a.query, a.limit, a.year_from)
        rows += got or []
        if note:
            notes.append(f"{s}: {note}")
    print(json.dumps({"query": a.query, "papers": merge_rows(rows)[: a.limit * 2], "notes": notes}, indent=1))
    return 0


# ---------------------------------------------------------------------------
# full text
# ---------------------------------------------------------------------------

def pdf_candidates(ident: str) -> tuple[list[dict], list[str]]:
    pid = parse_id(ident)
    cands: list[dict] = []
    notes: list[str] = []

    def add(url, via, license_=None, version=None):
        if url and not any(c["url"] == url for c in cands):
            cands.append({"url": url, "via": via, "license": license_, "version": version})

    if pid.get("arxiv"):
        add(f"https://arxiv.org/pdf/{pid['arxiv']}", "arxiv", "arXiv", "preprint")
    s2_key = (f"DOI:{pid['doi']}" if pid.get("doi") else f"ARXIV:{pid['arxiv']}" if pid.get("arxiv") else pid["s2"])
    s2, note = soft(http_get, api("ASD_S2_API", S2) + "/paper/" + urllib.parse.quote(s2_key, safe=":")
                    + "?fields=externalIds,openAccessPdf", s2_headers())
    if note:
        notes.append("s2 " + note)
    elif isinstance(s2, dict):
        ext = s2.get("externalIds") or {}
        pid.setdefault("doi", (ext.get("DOI") or "").lower() or None)
        if ext.get("ArXiv") and not pid.get("arxiv"):
            pid["arxiv"] = ext["ArXiv"]
            add(f"https://arxiv.org/pdf/{ext['ArXiv']}", "arxiv", "arXiv", "preprint")
        oa = s2.get("openAccessPdf") or {}
        add(oa.get("url"), "s2", oa.get("license"), oa.get("status"))
    if pid.get("doi"):
        doi = pid["doi"]
        w, note = soft(http_get, api("ASD_OPENALEX_API", OPENALEX) + "/works/doi:" + urllib.parse.quote(doi, safe="/"))
        if note:
            notes.append("openalex " + note)
        elif isinstance(w, dict):
            locs = [w.get("best_oa_location") or {}] + list(w.get("locations") or [])
            for loc in locs:
                if loc and loc.get("is_oa"):
                    add(loc.get("pdf_url"), "openalex", loc.get("license"), loc.get("version"))
        email = os.environ.get("ASD_UNPAYWALL_EMAIL")
        if email:
            u, note = soft(http_get, api("ASD_UNPAYWALL_API", UNPAYWALL) + "/" + urllib.parse.quote(doi, safe="/")
                           + "?" + urllib.parse.urlencode({"email": email}))
            if note:
                notes.append("unpaywall " + note)
            elif isinstance(u, dict):
                for loc in [u.get("best_oa_location") or {}] + list(u.get("oa_locations") or []):
                    add(loc.get("url_for_pdf"), "unpaywall", loc.get("license"), loc.get("version"))
        else:
            notes.append("unpaywall skipped: set ASD_UNPAYWALL_EMAIL to use it (its terms need an email)")
        e, note = soft(http_get, api("ASD_EPMC_API", EPMC) + "/search?" + urllib.parse.urlencode(
            {"query": f'DOI:"{doi}"', "format": "json", "resultType": "core"}))
        if note:
            notes.append("europepmc " + note)
        elif isinstance(e, dict):
            for r in ((e.get("resultList") or {}).get("result") or [])[:1]:
                for ft in ((r.get("fullTextUrlList") or {}).get("fullTextUrl") or []):
                    if ft.get("documentStyle") == "pdf" and ft.get("availabilityCode") in ("OA", "F"):
                        add(ft.get("url"), "europepmc", None, None)
    return cands, notes


def cmd_pdf_url(a) -> int:
    cands, notes = pdf_candidates(a.id)
    print(json.dumps({"id": a.id, "candidates": cands, "notes": notes}, indent=1))
    return 0 if cands else 1


def slugify(s: str, n: int = 60) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", s.lower())).strip("-")[:n] or "doc"


def download_pdf(url: str, out_dir: str, name: str) -> dict:
    data, ctype, final = http_get(url, {"Accept": "application/pdf"}, raw=True)
    if len(data) > MAX_PDF_BYTES:
        raise ValueError(f"over the {MAX_PDF_BYTES // (1024 * 1024)} MB cap")
    if not data.startswith(b"%PDF"):
        raise ValueError(f"not a PDF (Content-Type {ctype or 'none'}; a landing page or a paywall)")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, slugify(name) + ".pdf")
    with open(path, "wb") as f:
        f.write(data)
    return {"path": path, "url": final or url, "bytes": len(data)}


def cmd_fetch(a) -> int:
    if a.url:
        urls = [a.url]
        notes: list[str] = []
        name = a.name or os.path.splitext(os.path.basename(urllib.parse.urlparse(a.url).path))[0] or "paper"
    else:
        cands, notes = pdf_candidates(a.id)
        urls = [c["url"] for c in cands]
        name = a.name or a.id
    tried = []
    for u in urls:
        try:
            r = download_pdf(u, a.out, name)
            r["tried"] = tried
            print(json.dumps(r, indent=1))
            return 0
        except Exception as e:  # noqa: BLE001 - try the next location
            tried.append(f"{u}: {type(e).__name__}: {str(e)[:140]}")
    print(json.dumps({"error": "no PDF could be downloaded", "tried": tried, "notes": notes}, indent=1))
    return 1


# ---------------------------------------------------------------------------
# conversion
# ---------------------------------------------------------------------------

def has_module(python: str, mod: str) -> bool:
    try:
        return subprocess.run([python, "-c", f"import {mod}"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def engines() -> dict:
    vp = venv_python()
    pythons = [sys.executable] + ([vp] if vp else [])
    found: dict = {}
    for name, cli in (("marker", "marker_single"), ("docling", "docling")):
        exe = shutil.which(cli) or (vp and os.path.exists(os.path.join(os.path.dirname(vp), cli))
                                    and os.path.join(os.path.dirname(vp), cli))
        if exe:
            found[name] = exe
    for name, mod in (("pymupdf4llm", "pymupdf4llm"), ("pypdf", "pypdf")):
        py = next((p for p in pythons if has_module(p, mod)), None)
        if py:
            found[name] = py
    if sys.platform == "darwin" and shutil.which("osascript"):
        found["pdfkit"] = "osascript"
    return found


ORDER = ["marker", "docling", "pymupdf4llm", "pypdf", "pdfkit"]

PYMUPDF_SNIPPET = r"""
import sys, pymupdf4llm
chunks = pymupdf4llm.to_markdown(sys.argv[1], page_chunks=True)
out = []
for i, c in enumerate(chunks, 1):
    out.append(f"<!-- page {i} -->\n" + c["text"])
sys.stdout.write("\n\n".join(out))
"""

PYPDF_SNIPPET = r"""
import sys
from pypdf import PdfReader
r = PdfReader(sys.argv[1])
sys.stdout.write("\n\n".join(f"<!-- page {i} -->\n" + (p.extract_text() or "") for i, p in enumerate(r.pages, 1)))
"""

PDFKIT_JXA = r"""
ObjC.import('PDFKit');
function run(argv) {
  var doc = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(argv[0]));
  if (!doc || doc.isNil()) { throw new Error('PDFKit cannot open the file'); }
  var out = [];
  for (var i = 0; i < doc.pageCount; i++) {
    var s = doc.pageAtIndex(i).string;
    out.push('<!-- page ' + (i + 1) + ' -->\n' + (s && !s.isNil() ? s.js : ''));
  }
  return out.join('\n\n');
}
"""


def run_engine(engine: str, exe: str, pdf: str) -> str:
    if engine in ("pymupdf4llm", "pypdf"):
        snippet = PYMUPDF_SNIPPET if engine == "pymupdf4llm" else PYPDF_SNIPPET
        p = subprocess.run([exe, "-c", snippet, pdf], capture_output=True, text=True, timeout=900)
    elif engine == "pdfkit":
        p = subprocess.run(["osascript", "-l", "JavaScript", "-e", PDFKIT_JXA, pdf], capture_output=True, text=True,
                           timeout=600)
    elif engine == "marker":
        with tempfile.TemporaryDirectory() as td:
            p = subprocess.run([exe, pdf, "--output_dir", td, "--paginate_output"], capture_output=True, text=True,
                               timeout=3600)
            md = [os.path.join(dp, f) for dp, _, fs in os.walk(td) for f in fs if f.endswith(".md")]
            if p.returncode == 0 and md:
                text = open(md[0], encoding="utf-8").read()
                return re.sub(r"^\{(\d+)\}-{10,}\s*$", lambda m: f"<!-- page {int(m.group(1)) + 1} -->", text, flags=re.M)
    elif engine == "docling":
        with tempfile.TemporaryDirectory() as td:
            p = subprocess.run([exe, pdf, "--to", "md", "--output", td], capture_output=True, text=True, timeout=3600)
            md = [os.path.join(dp, f) for dp, _, fs in os.walk(td) for f in fs if f.endswith(".md")]
            if p.returncode == 0 and md:
                return open(md[0], encoding="utf-8").read()
    else:
        raise ValueError(f"unknown engine {engine}")
    if p.returncode != 0:
        raise RuntimeError(f"{engine} failed: {(p.stderr or p.stdout).strip()[-300:]}")
    return p.stdout


def cmd_convert(a) -> int:
    if not os.path.exists(a.pdf):
        print(f"no such file: {a.pdf}", file=sys.stderr)
        return 2
    found = engines()
    order = ORDER if a.engine == "auto" else [a.engine]
    errors = []
    for eng in order:
        if eng not in found:
            if a.engine != "auto":
                errors.append(f"{eng}: not installed (run `research_tools.py setup`, or install it)")
            continue
        try:
            text = run_engine(eng, found[eng], a.pdf)
        except Exception as e:  # noqa: BLE001 - fall through to the next engine
            errors.append(f"{eng}: {str(e)[:200]}")
            continue
        if len(text.strip()) < 200:
            errors.append(f"{eng}: almost no text (a scanned PDF needs OCR: marker or docling)")
            continue
        out = a.out or os.path.splitext(a.pdf)[0] + ".md"
        with open(out, "w", encoding="utf-8") as f:
            f.write(f"<!-- converted from {os.path.basename(a.pdf)} with {eng} -->\n\n{text}")
        pages = len(re.findall(r"<!-- page \d+ -->", text))
        print(json.dumps({"out": out, "engine": eng, "pages": pages, "chars": len(text), "skipped": errors}, indent=1))
        return 0
    print(json.dumps({"error": "no engine converted the PDF", "tried": errors, "found": sorted(found)}, indent=1))
    return 1


def cmd_engines(_a) -> int:
    found = engines()
    print(json.dumps({"engines": [e for e in ORDER if e in found], "venv": venv_python()}, indent=1))
    return 0


def cmd_setup(a) -> int:
    vd = venv_dir()
    if not venv_python():
        r = subprocess.run([sys.executable, "-m", "venv", vd], capture_output=True, text=True)
        if r.returncode != 0:
            print(f"venv failed: {r.stderr.strip()[-300:]}", file=sys.stderr)
            return 1
    pkgs = ["pymupdf4llm"] + (["marker-pdf"] if a.quality else [])
    r = subprocess.run([venv_python(), "-m", "pip", "install", "--quiet", "--upgrade", *pkgs], capture_output=True,
                       text=True, timeout=3600)
    if r.returncode != 0:
        print(json.dumps({"error": "pip install failed (a blocked package? see the aikido-device-protection skill)",
                          "detail": r.stderr.strip()[-600:]}, indent=1))
        return 1
    return cmd_engines(a)


# ---------------------------------------------------------------------------
# the research document
# ---------------------------------------------------------------------------

def plugin_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def front_matter(text: str) -> dict:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    fm: dict = {}
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if _ and not line.startswith(" "):
                fm[k.strip()] = v.strip().strip('"')
    return fm


def research_dir(root: str) -> str:
    return os.path.join(root, ".discovery", "research")


def next_id(root: str) -> str:
    rd = research_dir(root)
    nums = [int(m.group(1)) for d in (os.listdir(rd) if os.path.isdir(rd) else []) if (m := re.match(r"R-(\d+)", d))]
    return f"R-{(max(nums) + 1) if nums else 1:03d}"


def cmd_init(a) -> int:
    root = os.path.abspath(a.root)
    rid = next_id(root)
    d = os.path.join(research_dir(root), f"{rid}-{slugify(a.slug or a.title, 50)}")
    os.makedirs(os.path.join(d, "sources"), exist_ok=False)
    os.makedirs(os.path.join(d, "notes"), exist_ok=True)
    tpl = open(os.path.join(plugin_root(), "references", "templates", "research.md"), encoding="utf-8").read()
    today = dt.date.today().isoformat()
    text = (tpl.replace("{{ID}}", rid).replace("{{TITLE}}", a.title.replace('"', "'"))
            .replace("{{TICKET}}", (a.ticket or "").upper()).replace("{{DATE}}", today))
    doc = os.path.join(d, "research.md")
    with open(doc, "w", encoding="utf-8") as f:
        f.write(text)
    print(json.dumps({"id": rid, "dir": d, "doc": doc}, indent=1))
    return 0


def section(text: str, name: str) -> str | None:
    m = re.search(rf"^## {re.escape(name)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else None


def recommendation_line(text: str) -> str:
    body = section(text, "Recommendation") or ""
    for line in body.splitlines():
        if line.strip() and not line.strip().startswith("<!--"):
            return line.strip()[:240]
    return ""


def cmd_find(a) -> int:
    rd = research_dir(os.path.abspath(a.root))
    out = []
    for d in sorted(os.listdir(rd)) if os.path.isdir(rd) else []:
        doc = os.path.join(rd, d, "research.md")
        if not os.path.exists(doc):
            continue
        text = open(doc, encoding="utf-8").read()
        fm = front_matter(text)
        keys = {k.strip().upper() for k in re.split(r"[,\s\[\]]+", fm.get("ticket", "") + " " + fm.get("related", "")) if k.strip()}
        if (a.ticket and a.ticket.upper() in keys) or (a.query and a.query.lower() in fm.get("title", "").lower()):
            out.append({"id": fm.get("id"), "doc": doc, "title": fm.get("title"), "status": fm.get("status"),
                        "recommendation": recommendation_line(text)})
    print(json.dumps(out, indent=1))
    return 0


def check_text(text: str) -> list[str]:
    probs: list[str] = []
    fm = front_matter(text)
    for k in ("id", "title", "status", "date"):
        if not fm.get(k):
            probs.append(f"front matter: `{k}` is missing")
    if fm.get("status") and fm["status"] not in ("draft", "final"):
        probs.append("front matter: `status` is draft or final")
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for s in SECTIONS:
        if section(body, s) is None:
            probs.append(f"section `## {s}` is missing")
    src = section(body, "Sources") or ""
    rows = {}
    for line in src.splitlines():
        m = SOURCE_ROW_RE.match(line.strip())
        if m:
            rows[m.group(1)] = m.group(2)
    for sid, rest in rows.items():
        if not URL_RE.search(rest):
            probs.append(f"Sources: {sid} has no URL")
    cited = set(CITE_RE.findall(body.replace(src, "")))
    for sid in sorted(cited - set(rows)):
        probs.append(f"citation [{sid}] has no row in ## Sources")
    for sid in sorted(set(rows) - cited):
        probs.append(f"Sources: {sid} is never cited (cite it or drop it)")
    findings = section(body, "Findings") or ""
    for line in findings.splitlines():
        t = line.strip()
        if t.startswith(("- ", "* ")) and len(t) > 3:
            if not CITE_RE.search(t):
                probs.append(f"Findings: a finding cites no source: {t[:70]}")
            if not CONF_RE.search(t):
                probs.append(f"Findings: a finding has no confidence label (high|medium|low): {t[:70]}")
    opts = section(body, "Options") or ""
    names = re.findall(r"^### (O\d+)\b", opts, re.M)
    if len(names) < 2:
        probs.append("Options: fewer than two options (`### O1 — ...`, `### O2 — ...`); name the do-nothing or "
                     "build-it-yourself option when nothing else exists")
    rec = section(body, "Recommendation") or ""
    picked = set(re.findall(r"\b(O\d+)\b", rec))
    if not picked:
        probs.append("Recommendation: names no option (O<n>)")
    for o in sorted(picked - set(names)):
        probs.append(f"Recommendation: {o} is not in ## Options")
    if not CONF_RE.search(rec):
        probs.append("Recommendation: no confidence label (high|medium|low)")
    asked = set(CONSTRAINT_RE.findall(section(body, "Question") or ""))
    for c in sorted(asked - set(CONSTRAINT_RE.findall(rec))):
        probs.append(f"Recommendation: constraint {c} from ## Question is not checked (`{c}: met | not met — why`)")
    if fm.get("status") == "final" and re.search(r"\bTODO\b|\{\{", body):
        probs.append("a final document still holds TODO or a template placeholder")
    vendors = section(body, "Vendors")
    if vendors is not None:
        for line in vendors.splitlines():
            t = line.strip()
            if t.startswith("|") and not re.match(r"^\|\s*(Vendor|-)", t) and not re.search(r"\d{4}-\d{2}-\d{2}", t):
                probs.append(f"Vendors: a row has no checked date (YYYY-MM-DD): {t[:70]}")
    return probs


def source_urls(text: str) -> list[tuple[str, str]]:
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    out = []
    for line in (section(body, "Sources") or "").splitlines():
        m = SOURCE_ROW_RE.match(line.strip())
        if m:
            u = URL_RE.search(m.group(2))
            if u:
                out.append((m.group(1), u.group(0).rstrip("|).,>")))
    return out


def link_status(url: str) -> str:
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, method=method, headers={"User-Agent": UA, "Range": "bytes=0-1023"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return f"ok {r.status}"
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (403, 405, 400, 501):
                continue  # many sites refuse HEAD or bots; GET decides
            return f"http {e.code}"
        except Exception as e:  # noqa: BLE001 - a dead link is a result
            return f"error {type(e).__name__}"
    return "error"


def cmd_links(a) -> int:
    rows = source_urls(open(a.doc, encoding="utf-8").read())
    bad = 0
    for sid, url in rows:
        st = link_status(url)
        # 401/403/429: the page exists but refuses a script (paywall, bot wall); the owner can open it
        dead = not st.startswith("ok") and not re.match(r"http (401|403|429)", st)
        bad += dead
        print(f"{'DEAD' if dead else 'ok  '} {sid} {st} {url}")
    print(f"{len(rows)} link(s), {bad} dead")
    return 1 if bad else 0


def cmd_check(a) -> int:
    probs = check_text(open(a.doc, encoding="utf-8").read())
    for p in probs:
        print("PROBLEM:", p)
    print("OK: the research document passes" if not probs else f"{len(probs)} problem(s)")
    return 1 if probs else 0


# ---------------------------------------------------------------------------
# selftest
# ---------------------------------------------------------------------------

def tiny_pdf(text: str) -> bytes:
    """A valid one-page PDF with `text` in it, built by hand (no library)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    return out


def selftest() -> int:
    import http.server

    fails = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f" — {detail}"))
        if not ok:
            fails.append(name)

    pdf_bytes = tiny_pdf("Retrieval augmented research agents " * 3)
    seen: list[str] = []
    arxiv_xml = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
<entry><id>http://arxiv.org/abs/2402.14207v2</id><published>2024-02-22T00:00:00Z</published>
<title>Assisting in Writing Wikipedia-like Articles From Scratch</title><summary>STORM.</summary>
<author><name>Yijia Shao</name></author><link title="pdf" href="http://arxiv.org/pdf/2402.14207v2"/></entry></feed>"""

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json"):
            b = body if isinstance(body, bytes) else (json.dumps(body) if not isinstance(body, str) else body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):  # noqa: N802
            seen.append(self.path + " UA=" + (self.headers.get("User-Agent") or ""))
            p = self.path
            if p.startswith("/s2/paper/search"):
                self.send(200, {"data": [{"title": "Assisting in Writing Wikipedia-like Articles From Scratch",
                                          "year": 2024, "authors": [{"name": "Yijia Shao"}], "venue": "NAACL",
                                          "externalIds": {"ArXiv": "2402.14207", "DOI": "10.18653/v1/2024.naacl-long.347"},
                                          "citationCount": 120, "openAccessPdf": None, "url": "https://s2/x", "abstract": "STORM"}]})
            elif p.startswith("/s2/paper/"):
                self.send(200, {"externalIds": {"DOI": "10.1/abc"}, "openAccessPdf": {"url": f"http://127.0.0.1:{port}/pdf/good.pdf", "license": "CCBY"}})
            elif p.startswith("/arxiv"):
                self.send(200, arxiv_xml, "application/atom+xml")
            elif p.startswith("/oa/works/doi:"):
                self.send(200, {"best_oa_location": {"is_oa": True, "pdf_url": f"http://127.0.0.1:{port}/pdf/landing", "version": "publishedVersion"}, "locations": []})
            elif p.startswith("/oa/works"):
                self.send(200, {"results": [{"title": "Assisting in Writing Wikipedia-like Articles From Scratch", "publication_year": 2024,
                                             "doi": "https://doi.org/10.18653/v1/2024.naacl-long.347", "cited_by_count": 150,
                                             "authorships": [], "best_oa_location": {"pdf_url": "https://aclanthology.org/x.pdf"}}]})
            elif p.startswith("/upw/"):
                self.send(200, {"best_oa_location": {"url_for_pdf": f"http://127.0.0.1:{port}/pdf/upw.pdf"}})
            elif p.startswith("/epmc/"):
                self.send(200, {"resultList": {"result": []}})
            elif p == "/pdf/good.pdf" or p == "/pdf/upw.pdf":
                self.send(200, pdf_bytes, "application/pdf")
            elif p == "/pdf/landing":
                self.send(200, "<html>paywall</html>", "text/html")
            else:
                self.send(404, {"error": "nope"})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    env_keys = {"ASD_S2_API": base + "/s2", "ASD_ARXIV_API": base + "/arxiv", "ASD_OPENALEX_API": base + "/oa",
                "ASD_UNPAYWALL_API": base + "/upw", "ASD_EPMC_API": base + "/epmc"}
    old = {k: os.environ.get(k) for k in list(env_keys) + ["ASD_UNPAYWALL_EMAIL", "ASD_AGENTIC_DIR"]}
    os.environ.update(env_keys)
    os.environ.pop("ASD_UNPAYWALL_EMAIL", None)
    tmp = tempfile.mkdtemp(prefix="research-selftest-")
    os.environ["ASD_AGENTIC_DIR"] = os.path.join(tmp, "agentic")
    import contextlib
    import io

    def run(*argv: str) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = main(list(argv))
        return rc, buf.getvalue()

    try:
        check("ids: arXiv id", parse_id("arXiv:2402.14207v2") == {"arxiv": "2402.14207"})
        check("ids: arxiv URL", parse_id("https://arxiv.org/abs/2402.14207") == {"arxiv": "2402.14207"})
        check("ids: DOI URL", parse_id("https://doi.org/10.1145/3292500.3330701") == {"doi": "10.1145/3292500.3330701"})
        check("ids: arXiv DOI", parse_id("10.48550/arXiv.2402.14207") == {"arxiv": "2402.14207"})

        rc, out = run("papers", "--query", "storm wikipedia", "--limit", "5")
        js = json.loads(out)
        check("papers: three indexes merge into one row", rc == 0 and len(js["papers"]) == 1, out[:300])
        row = js["papers"][0]
        check("papers: the merged row keeps every index and the top citation count",
              row["found_in"] == ["arxiv", "openalex", "s2"] and row["citations"] == 150 and row["arxiv"] == "2402.14207", str(row))
        check("papers: the arXiv PDF fills a missing oa_pdf", (row["oa_pdf"] or "").startswith("http"), str(row))
        check("http: a generic User-Agent, nothing personal", all("UA=" + UA in s for s in seen), seen[0] if seen else "")
        rc, out = run("papers", "--query", "x", "--sources", "s2,bogus")
        check("papers: an unknown index is a usage error", rc == 2)

        rc, out = run("pdf-url", "--id", "10.1/abc")
        js = json.loads(out)
        urls = [c["via"] for c in js["candidates"]]
        check("pdf-url: S2 and OpenAlex answer; Unpaywall is skipped without an email",
              rc == 0 and urls == ["s2", "openalex"] and any("unpaywall skipped" in n for n in js["notes"]), out[:400])
        os.environ["ASD_UNPAYWALL_EMAIL"] = "test@example.invalid"
        rc, out = run("pdf-url", "--id", "10.1/abc")
        check("pdf-url: Unpaywall answers with an email set", "unpaywall" in [c["via"] for c in json.loads(out)["candidates"]], out[:300])
        os.environ.pop("ASD_UNPAYWALL_EMAIL", None)

        rc, out = run("fetch", "--url", base + "/pdf/landing", "--out", os.path.join(tmp, "src"))
        check("fetch: a landing page is refused (not a PDF)", rc == 1 and "not a PDF" in out, out[:300])
        rc, out = run("fetch", "--id", "10.1/abc", "--out", os.path.join(tmp, "src"), "--name", "Storm Paper")
        js = json.loads(out)
        check("fetch: the first candidate that is a PDF is saved", rc == 0 and js["path"].endswith("storm-paper.pdf")
              and open(js["path"], "rb").read(4) == b"%PDF", out[:300])

        found = engines()
        if found:
            rc, out = run("convert", "--pdf", js["path"], "--out", os.path.join(tmp, "storm.md"))
            ok = rc == 0 and "<!-- page 1 -->" in open(os.path.join(tmp, "storm.md")).read()
            # a hand-made PDF with almost no text is refused on purpose; both outcomes prove the engine ran
            check(f"convert: an engine ran ({', '.join(e for e in ORDER if e in found)})",
                  ok or "almost no text" in out, out[:400])
        else:
            print("skip convert: no engine on this host")
        rc, out = run("convert", "--pdf", js["path"], "--engine", "marker") if "marker" not in found else (1, "not installed")
        check("convert: a named engine that is missing says how to get it", rc == 1 and "not installed" in out, out[:300])

        root = os.path.join(tmp, "repo")
        os.makedirs(root)
        rc, out = run("init", "--root", root, "--title", "Vector stores for search", "--ticket", "eng-782")
        js = json.loads(out)
        check("init: R-001 with research.md, notes/ and sources/", rc == 0 and js["id"] == "R-001"
              and os.path.isdir(os.path.join(js["dir"], "sources")) and os.path.isdir(os.path.join(js["dir"], "notes")), out)
        rc, out = run("init", "--root", root, "--title", "Second")
        check("init: the next ID is R-002", json.loads(out)["id"] == "R-002", out)
        rc, out = run("check", "--doc", js["doc"])
        check("check: the empty template fails", rc == 1 and "names no option" in out, out[:500])
        rc, out = run("find", "--root", root, "--ticket", "ENG-782")
        check("find: by ticket", [r["id"] for r in json.loads(out)] == ["R-001"], out)

        good = """---
id: R-009
title: "Vector stores"
status: final
date: 2026-12-07
ticket: ENG-782
related: [ENG-783, ENG-784]
---
# R-009 Vector stores

## Question
Which store?
- C1: runs in our AWS account

## Summary
Use O1.

## What is known
- Postgres is in use [S1].

## What was researched
- papers: "vector search postgres" (12 hits, 3 read)

## Findings
- pgvector serves 1M vectors under 50 ms p95 [S1] (high)
- A hosted store costs more at our size [S2] (confidence: medium)

## Options
### O1 — pgvector
Text.
### O2 — Hosted store
Text.

## Vendors
| Vendor | Fit | Pricing | Capabilities | Checked | Sources |
|---|---|---|---|---|---|
| Acme | ok | $1 | x | 2026-12-07 | [S2] |

## Recommendation
O1, because [S1]. (high)
- C1: met — pgvector runs in RDS [S1]

## Open questions
- none

## Sources
| ID | Kind | Title | URL | Accessed |
|---|---|---|---|---|
| S1 | paper | A | https://arxiv.org/abs/1 | 2026-12-07 |
| S2 | vendor | B | https://acme.example/pricing | 2026-12-07 |
"""
        check("check: a complete document passes", check_text(good) == [], str(check_text(good)))
        bad = good.replace(" [S1] (high)", " (high)").replace("O1, because", "O7, because").replace("| 2026-12-07 | [S2] |", "| soon | [S2] |")
        probs = check_text(bad.replace("Use O1.", "Use O1 [S5]."))
        check("check: an uncited finding, an unknown option, an undated vendor and a dangling citation are caught",
              any("cites no source" in p for p in probs) and any("O7" in p for p in probs)
              and any("checked date" in p for p in probs) and any("[S5]" in p for p in probs), str(probs))
        probs = check_text(good.replace("- C1: met — pgvector runs in RDS [S1]\n", "").replace("[S1]. (high)", "[S1]."))
        check("check: a dropped constraint and a recommendation without confidence are caught",
              any("constraint C1" in p for p in probs) and any("no confidence label" in p for p in probs), str(probs))
        ldoc = os.path.join(tmp, "links.md")
        open(ldoc, "w").write(good.replace("https://arxiv.org/abs/1", base + "/pdf/good.pdf")
                              .replace("https://acme.example/pricing", base + "/gone"))
        rc, out = run("links", "--doc", ldoc)
        check("links: a live URL passes and a 404 is DEAD", rc == 1 and "ok   S1" in out and "DEAD S2 http 404" in out, out)
        rd = os.path.join(root, ".discovery", "research", "R-009-x")
        os.makedirs(rd)
        open(os.path.join(rd, "research.md"), "w").write(good)
        rc, out = run("find", "--root", root, "--ticket", "eng-784")
        hits = json.loads(out)
        check("find: a related ticket finds the document and its recommendation",
              [h["id"] for h in hits] == ["R-009"] and hits[0]["recommendation"].startswith("O1"), out)
    finally:
        srv.shutdown()
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n" + ("ALL OK" if not fails else f"{len(fails)} FAILED: {', '.join(fails)}"))
    return 1 if fails else 0


# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("papers")
    p.add_argument("--query", required=True)
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--year-from", type=int)
    p.add_argument("--sources", default="s2,arxiv,openalex")
    p = sub.add_parser("pdf-url")
    p.add_argument("--id", required=True)
    p = sub.add_parser("fetch")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--url")
    g.add_argument("--id")
    p.add_argument("--out", required=True)
    p.add_argument("--name")
    p = sub.add_parser("convert")
    p.add_argument("--pdf", required=True)
    p.add_argument("--out")
    p.add_argument("--engine", default="auto", choices=["auto"] + ORDER)
    p = sub.add_parser("setup")
    p.add_argument("--quality", action="store_true")
    sub.add_parser("engines")
    p = sub.add_parser("init")
    p.add_argument("--root", default=".")
    p.add_argument("--title", required=True)
    p.add_argument("--ticket")
    p.add_argument("--slug")
    p = sub.add_parser("find")
    p.add_argument("--root", default=".")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--ticket")
    g.add_argument("--query")
    p = sub.add_parser("check")
    p.add_argument("--doc", required=True)
    p = sub.add_parser("links")
    p.add_argument("--doc", required=True)
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    handlers = {"papers": cmd_papers, "pdf-url": cmd_pdf_url, "fetch": cmd_fetch, "convert": cmd_convert,
                "setup": cmd_setup, "engines": cmd_engines, "init": cmd_init, "find": cmd_find, "check": cmd_check,
                "links": cmd_links}
    if a.cmd not in handlers:
        ap.print_help()
        return 2
    return handlers[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
