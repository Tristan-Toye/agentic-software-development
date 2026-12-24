#!/usr/bin/env python3
"""A short TypeScript language server session for `code_nav.py callers`: typescript-language-server over LSP stdio.

The transport (one deadline, own process group, memory cap) is lsp_client.LspClient. `useSyntaxServer: never` keeps
one tsserver, and keeps a request from being answered by the syntax server while the project still loads.
`maxTsServerMemory` (typescript-language-server docs/configuration.md, v6: a number of MB, passed to tsserver as
--max-old-space-size) is the cap less 1024 MB, room for the rest of the process tree. Stdlib only.

    ts_lsp.py --selftest
    ts_lsp.py --fake-server [hang|hog|crash|noinit]   (used by the selftests)
"""

from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lsp_client import SLOT_DIR_ENV, LspClient, LspError, path_of, read_message, take_slot, uri_of, write_message  # noqa: E402

LANGUAGE_ID = {".tsx": "typescriptreact", ".jsx": "javascriptreact", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript"}


class TsError(LspError):
    """The language server died, timed out, grew over its memory cap or answered with an error."""


def nearest_typescript(path: str, root: str) -> str | None:
    """The `typescript/lib` of the closest node_modules above `path`, up to `root`, that has a tsserver.js."""
    here = os.path.dirname(os.path.abspath(path))
    top = os.path.abspath(root)
    while True:
        lib = os.path.join(here, "node_modules", "typescript", "lib")
        if os.path.isfile(os.path.join(lib, "tsserver.js")):
            return lib
        up = os.path.dirname(here)
        if here == top or up == here:
            return None
        here = up


class TsClient(LspClient):
    name = "typescript-language-server"
    error_class = TsError
    slot_set = "tsls"

    def start(self, tsserver_lib: str | None = None) -> "TsClient":
        try:
            self._start(tsserver_lib)
        except BaseException:  # a failed start leaves no server and no slot
            self.dispose()
            raise
        return self

    def _start(self, tsserver_lib: str | None) -> None:
        self.spawn()
        tsserver: dict = {"useSyntaxServer": "never"}
        if tsserver_lib:
            tsserver["path"] = tsserver_lib
        uri = uri_of(self.root)
        self._request("initialize", {
            "processId": os.getpid(), "rootUri": uri, "workspaceFolders": [{"uri": uri, "name": "ws"}],
            "initializationOptions": {"maxTsServerMemory": max(512, self.max_rss_mb - 1024),
                                      "disableAutomaticTypingAcquisition": True, "tsserver": tsserver,
                                      "preferences": {"disableSuggestions": True, "includeCompletionsForModuleExports": False}},
            "capabilities": {"textDocument": {"callHierarchy": {}, "references": {}}}})
        self.notify("initialized", {})

    def open(self, path: str, text: str) -> None:
        self.notify("textDocument/didOpen", {"textDocument": {
            "uri": uri_of(os.path.abspath(path)), "version": 1, "text": text,
            "languageId": LANGUAGE_ID.get(os.path.splitext(path)[1].lower(), "typescript")}})

    @staticmethod
    def _position(path: str, line: int, col: int) -> dict:
        """`line` 1-based, `col` 0-based in UTF-16 units, as LSP counts."""
        return {"textDocument": {"uri": uri_of(os.path.abspath(path))}, "position": {"line": line - 1, "character": col}}

    def incoming(self, path: str, line: int, col: int) -> list[tuple[str, int]]:
        """The call sites (path, 1-based line) of the function named at path:line:col."""
        items = self._request("textDocument/prepareCallHierarchy", self._position(path, line, col)).get("result") or []
        if not items:
            raise TsError("no call hierarchy item at %s:%d" % (path, line))
        sites = []
        for item in items:
            for call in self._request("callHierarchy/incomingCalls", {"item": item}).get("result") or []:
                ranges = call.get("fromRanges") or [call["from"]["selectionRange"]]
                sites += [(path_of(call["from"]["uri"]), r["start"]["line"] + 1) for r in ranges]
        return sites

    def references(self, path: str, line: int, col: int) -> list[tuple[str, int, int]]:
        """Every reference (path, 1-based line, 0-based col) to the name at path:line:col, the declaration included."""
        params = self._position(path, line, col)
        params["context"] = {"includeDeclaration": True}
        res = self._request("textDocument/references", params).get("result") or []
        if not res:
            raise TsError("no references at %s:%d, not even the declaration" % (path, line))
        return [(path_of(r["uri"]), r["range"]["start"]["line"] + 1, r["range"]["start"]["character"]) for r in res]


# ------------------------------------------------------------ fake server

def fake_server(mode: str = "") -> None:
    """A scripted TypeScript language server for the selftests. References: the asked position and every other word
    equal to the one there, in the opened files and `src/**` of the root. Incoming calls: every `word(` among them.
    Mode "hang" never answers a query, "hog" allocates 200 MB and then does not, "crash" exits at once."""
    if mode == "crash":
        sys.exit("fake: no node pinned here")
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    root, asked, hog = "/", None, None

    def read():
        return read_message(inp)

    def send(m):
        write_message(out, m)

    def rng(line, a, b):
        return {"start": {"line": line, "character": a}, "end": {"line": line, "character": b}}

    def uses(uri, pos):
        with open(path_of(uri), encoding="utf-8") as fh:
            line = fh.read().split("\n")[pos["line"]]
        word = next(m.group() for m in re.finditer(r"\w+", line) if m.start() <= pos["character"] <= m.end())
        found = []
        for base, _, names in sorted(os.walk(os.path.join(root, "src"))):
            for name in sorted(names):
                with open(os.path.join(base, name), encoding="utf-8") as fh:
                    for i, text in enumerate(fh.read().split("\n")):
                        for m in re.finditer(r"(?<!\w)%s(?!\w)" % word, text):
                            found.append((uri_of(os.path.join(base, name)), i, m.start(), m.end(), text[m.end():m.end() + 1] == "("))
        return word, found

    while True:
        m = read()
        if m is None:
            return
        meth, rid, params = m.get("method"), m.get("id"), m.get("params") or {}
        if meth == "initialize" and mode == "noinit":
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": "no project"}})
        elif meth == "initialize":
            root = path_of(params["rootUri"])
            send({"jsonrpc": "2.0", "id": rid, "result": {"capabilities": {}}})
        elif meth in ("textDocument/prepareCallHierarchy", "textDocument/references"):
            if mode == "hog":
                hog = bytearray(b"x") * (200 * 1024 * 1024)
            if mode in ("hang", "hog"):
                continue
            asked = (params["textDocument"]["uri"], params["position"])
            if meth.endswith("references"):
                _, found = uses(*asked)
                send({"jsonrpc": "2.0", "id": rid, "result": [{"uri": u, "range": rng(i, a, b)} for u, i, a, b, _ in found]})
            else:
                send({"jsonrpc": "2.0", "id": rid, "result": [{"name": "target"}]})
        elif meth == "callHierarchy/incomingCalls":
            _, found = uses(*asked)
            send({"jsonrpc": "2.0", "id": rid, "result": [
                {"from": {"uri": u, "selectionRange": rng(i, a, b)}, "fromRanges": [rng(i, a, b)]}
                for u, i, a, b, call in found if call and (u, i) != (asked[0], asked[1]["line"])]})
        elif rid is not None:
            send({"jsonrpc": "2.0", "id": rid, "result": None})
    del hog


def _selftest() -> int:
    import tempfile
    fails = []
    me = os.path.abspath(__file__)
    with tempfile.TemporaryDirectory() as d:
        os.environ[SLOT_DIR_ENV] = os.path.join(d, "slots")
        os.makedirs(os.path.join(d, "src"))
        path = os.path.join(d, "src", "a.ts")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("export function f() {}\nf()\n")

        def client(mode, **kw):
            return TsClient(d, [sys.executable, me, "--fake-server", mode], **{"timeout": 30, "max_rss_mb": 2000, **kw})

        c = client("")
        try:
            c.start()
            c.open(path, "export function f() {}\nf()\n")
            if c.incoming(path, 1, 16) != [(path, 2)]:
                fails.append("incoming: %r" % c.incoming(path, 1, 16))
            if [(line, col) for _, line, col in c.references(path, 1, 16)] != [(1, 16), (2, 0)]:
                fails.append("references: %r" % c.references(path, 1, 16))
        finally:
            c.dispose()
        c = client("noinit", slots=1)
        try:
            c.start()
            fails.append("a failed initialize was accepted")
        except TsError:
            pass
        freed = take_slot("tsls", 1, 0)
        if c._proc.poll() is None or freed is None:
            fails.append("a failed initialize left the server running or kept the slot")
        if freed is not None:
            os.close(freed)
        for mode, want, kw in (("hang", "timed out after 2 s", {"timeout": 2}), ("hog", "memory cap 80 MB", {"max_rss_mb": 80}),
                               ("crash", "no node pinned here", {})):
            c = client(mode, **kw)
            try:
                c.start()
                c.incoming(path, 1, 16)
                fails.append("%s: no error" % mode)
            except TsError as exc:
                if want not in str(exc):
                    fails.append("%s: %s" % (mode, exc))
            finally:
                c.dispose()
    if fails:
        print("ts_lsp selftest FAILED:\n  " + "\n  ".join(fails), file=sys.stderr)
        return 1
    print("ts_lsp selftest ok")
    return 0


if __name__ == "__main__":
    if "--fake-server" in sys.argv:
        fake_server(sys.argv[-1] if sys.argv[-1] != "--fake-server" else "")
    elif "--selftest" in sys.argv:
        sys.exit(_selftest())
    else:
        print(__doc__)
        sys.exit(2)
