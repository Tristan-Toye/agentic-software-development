#!/usr/bin/env python3
"""A local OpenTelemetry receiver for runner sessions: Claude Code's events, one JSON line each.

Claude Code exports its events (API requests with tokens and cost, tool results, API errors,
finished subagents) over OTLP. This receiver accepts the `http/json` form on 127.0.0.1 and
appends every event to `<telemetry dir>/<run key>.jsonl`, so a run's telemetry is one file that
`jq` and `grep` read. Standard library only: no collector to install.

    otel_receiver.py serve              the receiver (the LaunchAgent dev.tristan.asd-otel runs this)
    otel_receiver.py report <run key>   tokens, cost, requests and errors per agent of one run
    otel_receiver.py env <run key> [<command>]   the variables a session needs, as `export` lines
    otel_receiver.py --selftest

The runner (`run_dossier.py`) turns the export on for the sessions it starts when this receiver
answers on its port, and says so in the run's updates; interactive sessions are not touched.
`ASD_OTEL=0` keeps a run's export off. `ASD_OTEL_PORT` (default 4318) is the port;
`ASD_TELEMETRY_DIR` (default ~/.agentic/telemetry) is where the files go.

Only events are received (`/v1/logs`). A line holds `ts`, `event`, `run`, `command`, `session`,
`agent_id`, `parent_agent_id` (both absent on the main session), then the event's own attributes
under the names Claude Code gives them, without the account's identity (`user.*`,
`organization.*`). Tool details are exported (`OTEL_LOG_TOOL_DETAILS=1`:
without it a plugin agent's name reads `custom`), so the files hold tool parameters and Bash
commands; prompt and response text are not exported. The files stay on this machine.
"""
import datetime
import gzip
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SERVICE = "asd-otel-receiver"
HOST = "127.0.0.1"
DEFAULT_PORT = 4318
UNATTRIBUTED = "_no-run"
MAX_BODY = 64 * 1024 * 1024
# Attributes Claude Code sends as text that are numbers.
NUMERIC = re.compile(r"(_tokens|_ms|_usd|_usd_micros|_bytes|_length|_uses)$|^(attempt|status_code|event\.sequence)$")
NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][-+]?\d+)?")
# Who ran the session: the same on every line of a machine, and personal data. Not stored.
IDENTITY = re.compile(r"^(user\.|organization\.|anthropic\.|terminal\.)")
WRITE_LOCK = threading.Lock()


def port() -> int:
    try:
        return int(os.environ.get("ASD_OTEL_PORT") or DEFAULT_PORT)
    except ValueError:
        return DEFAULT_PORT


def telemetry_dir() -> str:
    return os.environ.get("ASD_TELEMETRY_DIR") or os.path.expanduser("~/.agentic/telemetry")


def run_file(run: str) -> str:
    """The file of one run; a run key is `<repo>.<ID>`, anything outside [A-Za-z0-9._-] becomes `_`."""
    name = re.sub(r"[^A-Za-z0-9._-]", "_", run or "") or UNATTRIBUTED
    return os.path.join(telemetry_dir(), name.lstrip(".") + ".jsonl")


# ---------------------------------------------------------------- what a session needs

def alive(timeout: float = 0.5) -> bool:
    """Whether this receiver (and not another service on the port) answers."""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port()}/health", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8")).get("service") == SERVICE
    except (OSError, ValueError):
        return False


def session_env(run: str, command: str = "", base: dict | None = None) -> dict:
    """The variables that make a Claude Code session export its events here, tagged with the run.
    A variable `base` (the runner's own environment) already sets is left as it is, except
    OTEL_RESOURCE_ATTRIBUTES, which keeps its pairs and gains `asd.run` and `asd.command`."""
    base = base or {}
    env = {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_LOGS_PROTOCOL": "http/json",
        "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": f"http://{HOST}:{port()}/v1/logs",
        "OTEL_LOG_TOOL_DETAILS": "1",
    }
    env = {k: v for k, v in env.items() if not base.get(k)}
    pairs = [p for p in (base.get("OTEL_RESOURCE_ATTRIBUTES") or "").split(",")
             if p and not p.startswith(("asd.run=", "asd.command="))]
    pairs.append("asd.run=" + urllib.parse.quote(run, safe=""))
    if command:
        pairs.append("asd.command=" + urllib.parse.quote(command, safe=""))
    env["OTEL_RESOURCE_ATTRIBUTES"] = ",".join(pairs)
    return env


# ---------------------------------------------------------------- OTLP JSON to lines

def any_value(v):
    """An OTLP AnyValue as a plain Python value."""
    if not isinstance(v, dict):
        return v
    if "stringValue" in v:
        return v["stringValue"]
    if "intValue" in v:
        try:
            return int(v["intValue"])
        except (TypeError, ValueError):
            return v["intValue"]
    if "doubleValue" in v:
        return v["doubleValue"]
    if "boolValue" in v:
        return v["boolValue"]
    if "arrayValue" in v:
        return [any_value(x) for x in (v["arrayValue"] or {}).get("values") or []]
    if "kvlistValue" in v:
        return attributes((v["kvlistValue"] or {}).get("values"))
    return v.get("bytesValue")


def attributes(items) -> dict:
    return {a.get("key"): any_value(a.get("value")) for a in items or [] if isinstance(a, dict) and a.get("key")}


def number(key: str, value):
    if isinstance(value, str) and NUMERIC.search(key) and NUMBER.fullmatch(value):
        return float(value) if re.search(r"[.eE]", value) else int(value)
    return value


def timestamp(record: dict, attrs: dict) -> str:
    stamp = attrs.get("event.timestamp")
    if isinstance(stamp, str) and stamp:
        return stamp
    try:
        nanos = int(record.get("timeUnixNano") or record.get("observedTimeUnixNano") or 0)
    except (TypeError, ValueError):
        nanos = 0
    when = datetime.datetime.fromtimestamp(nanos / 1e9, datetime.timezone.utc) if nanos else datetime.datetime.now(datetime.timezone.utc)
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + f"{when.microsecond // 1000:03d}Z"


def lines_of(payload: dict) -> list[dict]:
    """One flat line per log record of an OTLP `ExportLogsServiceRequest`."""
    out = []
    for resource_logs in payload.get("resourceLogs") or []:
        resource = attributes((resource_logs.get("resource") or {}).get("attributes"))
        for scope_logs in resource_logs.get("scopeLogs") or []:
            for record in scope_logs.get("logRecords") or []:
                attrs = attributes(record.get("attributes"))
                name = attrs.get("event.name") or record.get("eventName") or any_value(record.get("body")) or "unknown"
                if not isinstance(name, str):
                    name = "unknown"
                line = {
                    "ts": timestamp(record, attrs),
                    "event": name.removeprefix("claude_code."),
                    "run": urllib.parse.unquote(str(resource.get("asd.run") or attrs.get("asd.run") or "")) or None,
                    "command": urllib.parse.unquote(str(resource.get("asd.command") or attrs.get("asd.command") or "")) or None,
                    "session": attrs.get("session.id") or resource.get("session.id"),
                }
                for key in ("agent_id", "parent_agent_id"):
                    if attrs.get(key):
                        line[key] = attrs[key]
                for key, value in attrs.items():
                    if key in ("event.name", "event.timestamp", "session.id", "asd.run", "asd.command") or key in line or IDENTITY.search(key):
                        continue
                    line[key] = number(key, value)
                out.append(line)
    return out


def store(lines: list[dict]) -> int:
    by_file: dict[str, list[str]] = {}
    for line in lines:
        by_file.setdefault(run_file(line.get("run") or ""), []).append(json.dumps(line, ensure_ascii=False, separators=(",", ":")))
    with WRITE_LOCK:
        os.makedirs(telemetry_dir(), exist_ok=True)
        for path, rows in by_file.items():
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("\n".join(rows) + "\n")
    return len(lines)


# ---------------------------------------------------------------- the server

class Handler(BaseHTTPRequestHandler):
    server_version = SERVICE

    def reply(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.split("?")[0] == "/health":
            self.reply(200, {"service": SERVICE, "dir": telemetry_dir()})
        else:
            self.reply(404, {"error": "only /health and POST /v1/logs"})

    def do_POST(self):
        if self.path.split("?")[0] != "/v1/logs":
            self.reply(404, {"error": "only events are received: POST /v1/logs"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            self.reply(400, {"error": "a body with a Content-Length is required"})
            return
        body = self.rfile.read(length)
        try:
            if (self.headers.get("Content-Encoding") or "").lower() == "gzip":
                body = gzip.decompress(body)
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("not an object")
        except (OSError, ValueError, EOFError) as e:
            # protobuf arrives here when a session exports without OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/json
            print(f"refused a body that is not OTLP JSON ({self.headers.get('Content-Type')}): {e}", file=sys.stderr, flush=True)
            self.reply(400, {"error": "the body is not OTLP JSON; set OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/json"})
            return
        try:
            store(lines_of(payload))
        except OSError as e:
            print(f"could not write: {e}", file=sys.stderr, flush=True)
            self.reply(500, {"error": str(e)})
            return
        self.reply(200, {})

    def log_message(self, format, *args):   # one stderr line per request would bury the refusals
        pass


def serve() -> int:
    try:
        server = ThreadingHTTPServer((HOST, port()), Handler)
    except OSError as e:
        print(f"cannot listen on {HOST}:{port()}: {e}", file=sys.stderr)
        return 1
    print(f"{SERVICE} on http://{HOST}:{port()} writing to {telemetry_dir()}", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


# ---------------------------------------------------------------- report

def read_run(run: str) -> list[dict]:
    out = []
    try:
        with open(run_file(run), encoding="utf-8") as fh:
            for row in fh:
                try:
                    out.append(json.loads(row))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def summarise(lines: list[dict]) -> list[dict]:
    """One row per agent (the main session is `main`), largest cost first."""
    rows: dict[str, dict] = {}
    names: dict[str, str] = {}
    for line in lines:
        if line.get("event") == "subagent_completed" and line.get("agent_id"):
            names[line["agent_id"]] = line.get("agent_type") or line.get("agent.name") or ""
    for line in lines:
        who = line.get("agent_id") or "main"
        row = rows.setdefault(who, {"agent_id": who, "agent": names.get(who) or ("main" if who == "main" else ""), "models": set(),
                                    "requests": 0, "errors": 0, "tool_failures": 0, "input": 0, "output": 0,
                                    "cache_read": 0, "cache_creation": 0, "cost_usd": 0.0})
        if not row["agent"] and line.get("agent.name"):
            row["agent"] = line["agent.name"]
        event = line.get("event")
        if event == "api_request":
            row["requests"] += 1
            if line.get("model"):
                row["models"].add(line["model"])
            for col, key in (("input", "input_tokens"), ("output", "output_tokens"),
                             ("cache_read", "cache_read_tokens"), ("cache_creation", "cache_creation_tokens")):
                value = line.get(key)
                row[col] += value if isinstance(value, (int, float)) else 0
            cost = line.get("cost_usd")
            row["cost_usd"] += cost if isinstance(cost, (int, float)) else 0
        elif event == "api_error":
            row["errors"] += 1
        elif event == "tool_result" and str(line.get("success")).lower() == "false":
            row["tool_failures"] += 1
    out = sorted(rows.values(), key=lambda r: -r["cost_usd"])
    for row in out:
        row["models"] = sorted(row["models"])
        row["cost_usd"] = round(row["cost_usd"], 4)
    return out


def report(run: str, as_json: bool) -> int:
    lines = read_run(run)
    if not lines:
        print(f"no telemetry for {run} in {run_file(run)}", file=sys.stderr)
        return 1
    rows = summarise(lines)
    if as_json:
        print(json.dumps(rows, indent=2))
        return 0
    cols = ("agent", "agent_id", "requests", "input", "output", "cache_read", "cache_creation", "cost_usd", "errors", "tool_failures", "models")
    table = [cols] + [tuple(", ".join(r[c]) if c == "models" else str(r[c]) for c in cols) for r in rows]
    widths = [max(len(row[i]) for row in table) for i in range(len(cols))]
    for row in table:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    return 0


# ---------------------------------------------------------------- selftest

def selftest() -> int:
    import tempfile
    failures = []

    def check(name: str, ok: bool) -> None:
        print(("ok   " if ok else "FAIL ") + name, flush=True)
        if not ok:
            failures.append(name)

    tmp = tempfile.mkdtemp(prefix="asd-otel-")
    os.environ["ASD_TELEMETRY_DIR"] = tmp
    server = ThreadingHTTPServer((HOST, 0), Handler)
    os.environ["ASD_OTEL_PORT"] = str(server.server_address[1])
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def attr(key, value):
        kind = "boolValue" if isinstance(value, bool) else "intValue" if isinstance(value, int) else "stringValue"
        return {"key": key, "value": {kind: str(value) if kind == "intValue" else value}}

    def record(name, **attrs):
        return {"timeUnixNano": "1796300000000000000", "body": {"stringValue": "claude_code." + name},
                "attributes": [attr("event.name", name), attr("session.id", "s-1")] + [attr(k.replace("__", "."), v) for k, v in attrs.items()]}

    def post(path, payload, zipped=False, raw=None):
        data = raw if raw is not None else json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if zipped:
            data, headers["Content-Encoding"] = gzip.compress(data), "gzip"
        req = urllib.request.Request(f"http://{HOST}:{port()}{path}", data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    env = session_env("repo.W-1", "work-on", {"OTEL_RESOURCE_ATTRIBUTES": "team=x,asd.run=old", "OTEL_LOG_TOOL_DETAILS": "0"})
    check("env: the run and command join the resource attributes already set",
          env["OTEL_RESOURCE_ATTRIBUTES"] == "team=x,asd.run=repo.W-1,asd.command=work-on")
    check("env: a variable the runner's environment sets is left alone", "OTEL_LOG_TOOL_DETAILS" not in env)
    check("env: events go to this receiver as http/json",
          env["OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"] == f"http://{HOST}:{port()}/v1/logs" and env["OTEL_EXPORTER_OTLP_LOGS_PROTOCOL"] == "http/json")
    check("env: a run key with a comma or a space is escaped",
          "asd.run=a%2Cb%20c" in session_env("a,b c")["OTEL_RESOURCE_ATTRIBUTES"])
    check("alive: this receiver answers", alive())

    resource = {"attributes": [attr("asd.run", "repo.W-1"), attr("asd.command", "work-on")]}
    payload = {"resourceLogs": [{"resource": resource, "scopeLogs": [{"logRecords": [
        record("api_request", model="claude-sonnet-5-5", input_tokens="100", output_tokens="20", cache_read_tokens="1000",
               cache_creation_tokens="0", cost_usd="0.0125", duration_ms="900"),
        record("api_request", model="claude-haiku-5-5", input_tokens="10", output_tokens="5", cost_usd="0.001",
               agent_id="a1", parent_agent_id="p0", agent__name="implementer"),
        record("api_error", agent_id="a1", status_code="529", attempt="2", user__email="someone@example.com", organization__id="o-1"),
        record("tool_result", agent_id="a1", tool_name="Bash", success="false", duration_ms="40"),
        record("subagent_completed", agent_id="a1", agent_type="implementer", total_tool_uses=7, model_swapped=False),
    ]}]}]}
    check("post: an OTLP JSON body is accepted", post("/v1/logs", payload) == 200)
    check("post: a gzip body is accepted", post("/v1/logs", {"resourceLogs": [{"scopeLogs": [{"logRecords": [record("user_prompt", prompt_length="12")]}]}]}, zipped=True) == 200)
    check("post: a body that is not JSON is refused", post("/v1/logs", None, raw=b"\x0a\x04\x08\x01") == 400)
    check("post: metrics are not received", post("/v1/metrics", {}) == 404)

    lines = read_run("repo.W-1")
    first = lines[0] if lines else {}
    check("store: one line per event in the run's file", len(lines) == 5 and os.path.basename(run_file("repo.W-1")) == "repo.W-1.jsonl")
    check("store: a line starts with ts, event, run, command, session",
          list(first)[:5] == ["ts", "event", "run", "command", "session"] and first.get("event") == "api_request" and first.get("command") == "work-on")
    check("store: counts and costs are numbers", first.get("input_tokens") == 100 and first.get("cost_usd") == 0.0125 and first.get("model") == "claude-sonnet-5-5")
    check("store: the main session has no agent_id, a subagent has both ids",
          "agent_id" not in first and lines[1].get("agent_id") == "a1" and lines[1].get("parent_agent_id") == "p0")
    check("store: typed values keep their type", lines[4].get("total_tool_uses") == 7 and lines[4].get("model_swapped") is False)
    check("store: the account's identity is not stored", not any(k.startswith(("user.", "organization.")) for k in lines[2]) and lines[2].get("status_code") == 529)
    check("store: an event without a run goes to the no-run file", len(read_run("")) == 1 and run_file("").endswith(UNATTRIBUTED + ".jsonl"))
    check("store: a run key cannot leave the telemetry directory", os.path.dirname(run_file("../../x")) == tmp)

    rows = {r["agent_id"]: r for r in summarise(lines)}
    check("report: tokens and cost per agent", rows["main"]["input"] == 100 and rows["main"]["cache_read"] == 1000
          and rows["main"]["cost_usd"] == 0.0125 and rows["a1"]["cost_usd"] == 0.001)
    check("report: a subagent carries its name, errors and failed tools",
          rows["a1"]["agent"] == "implementer" and rows["a1"]["errors"] == 1 and rows["a1"]["tool_failures"] == 1
          and rows["a1"]["models"] == ["claude-haiku-5-5"])

    server.shutdown()
    check("alive: nothing answers once the receiver stopped", not alive(0.3))
    print("selftest: " + ("FAILED: " + "; ".join(failures) if failures else "all ok"))
    return 1 if failures else 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    if not argv or argv[0] == "serve":
        return serve()
    if argv[0] == "report" and len(argv) >= 2:
        return report(argv[1], "--json" in argv)
    if argv[0] == "env" and len(argv) >= 2:
        for key, value in session_env(argv[1], argv[2] if len(argv) > 2 else "", dict(os.environ)).items():
            print(f"export {key}='{value}'")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
