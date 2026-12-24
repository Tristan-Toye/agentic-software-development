#!/usr/bin/env python3
"""The stdio JSON-RPC transport of the language-server clients (vr_ra.RaClient, ts_lsp.TsClient).

One `LspClient` is one server process for one short session. It gives: ONE deadline for the whole session, the server
killed rather than asked to shut down on expiry; the server in its own process group, so its children (tsserver,
proc-macro servers) die with it; a resident-memory cap on that group, polled while the session runs; and a guard
process that kills the group when this process dies without closing it (a SIGKILLed caller).

A client with `slots` also takes one of that many machine-wide (per user) slots of its `slot_set` before it starts its
server: an flock on a file under ~/.cache/asd/code-nav-slots (CODE_NAV_SLOT_DIR replaces it), which the kernel releases
when the holder exits, however it exits. No slot free within `slot_wait` seconds, a wait that counts against the
session's deadline, raises `busy: N sessions running`. Stdlib only.

    lsp_client.py --selftest
"""

from __future__ import annotations

import fcntl
import json
import os
import pwd
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, unquote, urlparse

POLL_SECONDS = 0.5
SLOT_POLL_SECONDS = 0.2
SLOT_DIR_ENV = "CODE_NAV_SLOT_DIR"
SLOT_WAIT = 10.0
# Reads the guard pipe: "done" means the owner killed the group itself; a bare EOF means the owner died.
_GUARD = ("import os,signal,sys\n"
          "if sys.stdin.read()!='done':\n"
          "    try: os.killpg(int(sys.argv[1]),signal.SIGKILL)\n"
          "    except OSError: pass\n")


class LspError(Exception):
    """The language server died, timed out, grew over its memory cap or answered with an error."""


def uri_of(path: str) -> str:
    return "file://" + quote(path)


def path_of(uri: str) -> str:
    return unquote(urlparse(uri).path)


def write_message(stream, msg: dict) -> None:
    """One JSON-RPC message with its Content-Length header, flushed."""
    body = json.dumps(msg).encode()
    stream.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    stream.flush()


def read_message(stream) -> dict | None:
    """The next message of `stream`, or None at its end. A broken header or body raises KeyError or ValueError."""
    headers = {}
    while True:
        line = stream.readline()
        if not line:
            return None
        if line == b"\r\n":
            break
        k, _, v = line.decode().partition(":")
        headers[k.lower()] = v.strip()
    return json.loads(stream.read(int(headers["content-length"])))


def slot_dir() -> str:
    """One directory per user, whatever HOME a sandboxed or per-account session sets."""
    if os.environ.get(SLOT_DIR_ENV):
        return os.environ[SLOT_DIR_ENV]
    try:
        home = pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:  # a uid with no user entry (a container)
        home = os.path.expanduser("~")
    return os.path.join(home, ".cache", "asd", "code-nav-slots")


def usable_slot_dir(slot_set: str) -> str:
    """`slot_dir`, or a per-user directory under the temp dir when its slot files cannot be created or written (a
    sandbox with a read-only home)."""
    fallback = os.path.join(tempfile.gettempdir(), "asd-code-nav-slots-%d" % os.getuid())
    folders = (slot_dir(), fallback)
    for folder in folders:
        try:
            os.makedirs(folder, mode=0o700, exist_ok=True)
            if folder == fallback and os.stat(folder).st_uid != os.getuid():
                raise PermissionError("%s belongs to another user" % folder)
            os.close(os.open(os.path.join(folder, "%s-0.lock" % slot_set), os.O_RDWR | os.O_CREAT, 0o600))
            return folder
        except OSError:
            if folder == folders[-1]:
                raise
    return fallback


def take_slot(slot_set: str, slots: int, wait: float) -> int | None:
    """An open descriptor that holds one of the `slots` slot files of `slot_set` (close it to release), or None when
    all stayed held for `wait` seconds."""
    folder = usable_slot_dir(slot_set)
    until = time.time() + wait
    while True:
        for n in range(slots):
            fd = os.open(os.path.join(folder, "%s-%d.lock" % (slot_set, n)), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                os.close(fd)
            except OSError:
                os.close(fd)
                raise
        if time.time() >= until:
            return None
        time.sleep(SLOT_POLL_SECONDS)


def env_seconds(env_name: str, default: float) -> float:
    """Seconds from the environment, else `default`; 0 is a value (do not wait)."""
    try:
        value = float(os.environ.get(env_name, ""))
    except ValueError:
        return default
    return value if value >= 0 else default


def cap_mb(env_name: str, default: int) -> int:
    """A memory cap (or another positive count) from the environment, else `default`; anything that is not a positive number is the default."""
    try:
        value = int(os.environ.get(env_name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def group_rss_mb(pgid: int) -> float:
    """Resident memory of every process of the group `pgid`, in MB (0 when `ps` cannot be read)."""
    try:
        out = subprocess.run(["ps", "-A", "-o", "pgid=,rss="], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0
    total = 0
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == str(pgid) and parts[1].isdigit():
            total += int(parts[1])
    return total / 1024


class LspClient:
    """Subclasses set `name` (used in error texts) and `error_class`, and do their own `initialize`."""

    name = "language server"
    error_class = LspError

    slot_set = ""

    def __init__(self, root: str, cmd, timeout: float, max_rss_mb: int = 0, rss_reader=group_rss_mb,
                 slots: int = 0, slot_wait: float = SLOT_WAIT, wait_in_deadline: bool = True):
        self.wait_in_deadline = wait_in_deadline
        self._reader_thread = None
        self.slots = slots
        self.slot_wait = slot_wait
        self._slot = None
        self.root = os.path.abspath(root)
        self.cmd = list(cmd)
        self.timeout = timeout
        self.max_rss_mb = max_rss_mb
        self.peak_rss_mb = 0.0
        self._rss_reader = rss_reader
        self._deadline = 0.0
        self._next_id = 0
        self._q: queue.Queue = queue.Queue()
        self._proc = None
        self._guard = None
        self._stderr = None
        self._failure = ""
        self._writing = False
        self._stop = threading.Event()

    # -- process
    def spawn(self, env: dict | None = None) -> None:
        """Take a slot, then start the server and its guard and watcher. The deadline of the session starts here,
        so the wait for a slot counts against it; with `wait_in_deadline` off (a batch run) it starts after the slot."""
        self._deadline = time.time() + self.timeout
        if self.slots > 0 and self._slot is None:
            try:
                wait = min(self.slot_wait, self.timeout) if self.wait_in_deadline else self.slot_wait
                self._slot = take_slot(self.slot_set, self.slots, max(0.0, wait))
            except OSError as exc:
                raise self.error_class("cannot use the slot files: %s" % exc)
            if self._slot is None:
                raise self.error_class("busy: %d sessions running" % self.slots)
        if not self.wait_in_deadline:
            self._deadline = time.time() + self.timeout
        self._stderr = tempfile.TemporaryFile()
        try:
            self._proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=self._stderr, cwd=self.root, env=env, start_new_session=True)
        except OSError as exc:
            raise self.error_class("cannot start %s: %s" % (self.cmd[0], exc))
        try:
            self._guard = subprocess.Popen([sys.executable, "-I", "-S", "-c", _GUARD, str(self._proc.pid)],
                                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as exc:
            self.kill()
            raise self.error_class("cannot start the guard of %s: %s" % (self.name, exc))
        self._reader_thread = threading.Thread(target=self._reader, daemon=True)
        self._reader_thread.start()
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self) -> None:
        while not self._stop.is_set() and self._proc and self._proc.poll() is None:
            if self.max_rss_mb > 0:
                used = self._rss_reader(self._proc.pid)
                self.peak_rss_mb = max(self.peak_rss_mb, used)
                if used > self.max_rss_mb and not self._stop.is_set():
                    self._failure = "memory cap %d MB" % self.max_rss_mb
                    self.kill()
                    return
            if self._writing and time.time() > self._deadline:  # a server that stopped reading blocks the write
                self._failure = self._timeout_text()
                self.kill()
                return
            self._stop.wait(POLL_SECONDS)

    def kill(self) -> None:
        """Kill the server's whole process group, also when the server itself has already exited."""
        if not self._proc:
            return
        try:
            os.killpg(self._proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def dispose(self) -> None:
        """Kill what is left, reap the server and release the guard. Safe to call twice."""
        self._stop.set()
        if self._proc:
            self.kill()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            if self._reader_thread:
                self._reader_thread.join(timeout=5)
            # closing stdout under a reader still blocked in it (a grandchild holds the pipe) would block here
            reading = self._reader_thread is not None and self._reader_thread.is_alive()
            for stream in (self._proc.stdin, None if reading else self._proc.stdout):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass
        if self._guard:
            try:
                self._guard.communicate(b"done", timeout=10)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
            self._guard = None
        if self._stderr:
            self._stderr.close()
            self._stderr = None
        if self._slot is not None:  # last: the server is gone before the next session may start
            os.close(self._slot)
            self._slot = None

    # -- transport
    def _timeout_text(self) -> str:
        return "%s timed out after %.0f s" % (self.name, self.timeout)

    def _exit_text(self) -> str:
        last = ""
        try:
            if self._stderr:
                self._proc.wait(timeout=1)
                self._stderr.seek(0)
                lines = [x.strip() for x in self._stderr.read()[-2000:].decode("utf-8", "replace").splitlines() if x.strip()]
                why = [x for x in lines if re.search(r"^(\w*Error\b|mise ERROR)|out of memory", x)]
                last = (why or lines[::-1] or [""])[0][:200]
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        return "%s exited%s" % (self.name, ": " + last if last else "")

    def _send(self, msg: dict) -> None:
        stdin = self._proc.stdin if self._proc else None
        if stdin is None:
            raise self.error_class("language server is not running")
        self._writing = True
        try:
            write_message(stdin, msg)
        except (BrokenPipeError, OSError, ValueError) as exc:
            raise self.error_class(self._failure or "%s (%s)" % (self._exit_text(), exc))
        finally:
            self._writing = False

    def notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _reader(self) -> None:
        out = self._proc.stdout if self._proc else None
        try:
            while out is not None:
                msg = read_message(out)
                if msg is None:
                    return
                self._q.put(msg)
        except (KeyError, ValueError, OSError):
            return
        finally:
            self._q.put(None)

    def _on_message(self, msg: dict) -> None:
        """Hook: every message the server sends."""

    def _recv(self):
        left = self._deadline - time.time()
        try:
            if left <= 0:
                raise queue.Empty
            msg = self._q.get(timeout=left)
        except queue.Empty:
            self.kill()
            raise self.error_class(self._failure or self._timeout_text())
        if self._failure:
            raise self.error_class(self._failure)
        if msg is None:
            raise self.error_class(self._exit_text())
        self._on_message(msg)
        return msg

    def _request(self, method: str, params: dict) -> dict:
        self._next_id += 1
        rid = self._next_id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        retries = 0
        while True:
            m = self._recv()
            if "method" in m and "id" in m:  # server -> client request: acknowledge
                self._send({"jsonrpc": "2.0", "id": m["id"], "result": None})
                continue
            if m.get("id") == rid:
                if "error" in m and m["error"].get("code") in (-32801, -32802) and retries < 20:
                    # ContentModified / ServerCancelled: the server reloaded the workspace under the request. Ask again.
                    retries += 1
                    time.sleep(1)
                    self._next_id += 1
                    rid = self._next_id
                    self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
                    continue
                if "error" in m:
                    raise self.error_class("%s: %s" % (method, m["error"].get("message", m["error"])))
                return m


# ------------------------------------------------------------ selftest

def _selftest() -> int:
    fails = []
    # a server that allocates and then hangs, with a child of its own in the same group
    hog = ("import subprocess,sys,time\n"
           "c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
           "open(sys.argv[1],'w').write(str(c.pid))\n"
           "b=bytearray(b'x')*(200*1024*1024)\n"
           "time.sleep(60)\n")

    def gone(pid: int) -> bool:
        for _ in range(50):
            state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
            if not state or state.startswith("Z"):
                return True
            time.sleep(0.1)
        return False

    with tempfile.TemporaryDirectory() as d:
        os.environ[SLOT_DIR_ENV] = os.path.join(d, "slots")
        idle = [sys.executable, "-c", "import time; time.sleep(60)"]

        class Slotted(LspClient):
            slot_set = "t"

        first = Slotted(d, idle, timeout=30, slots=1, slot_wait=0.5)
        second = Slotted(d, idle, timeout=30, slots=1, slot_wait=0.5)
        try:
            first.spawn()
            t0 = time.time()
            try:
                second.spawn()
                fails.append("a second session started while the slot was held")
            except LspError as exc:
                if "busy: 1 sessions running" not in str(exc) or not 0.4 <= time.time() - t0 < 5 or second._proc:
                    fails.append("busy: %s after %.1fs" % (exc, time.time() - t0))
            first.dispose()
            second.spawn()
        finally:
            first.dispose()
            second.dispose()

        holder = subprocess.Popen([sys.executable, "-c",
                                   "import sys,time; sys.path.insert(0,sys.argv[1]); from lsp_client import take_slot\n"
                                   "take_slot('t',1,0); print('held',flush=True); time.sleep(60)", os.path.dirname(os.path.abspath(__file__))],
                                  stdout=subprocess.PIPE)
        holder.stdout.readline()
        if take_slot("t", 1, 0) is not None:
            fails.append("a slot held by another process was taken")
        holder.kill()
        holder.wait()
        holder.stdout.close()
        freed = take_slot("t", 1, 2)
        if freed is None:
            fails.append("a killed holder kept its slot")
        else:
            os.close(freed)

        pidfile = os.path.join(d, "child")
        client = LspClient(d, [sys.executable, "-c", hog, pidfile], timeout=30, max_rss_mb=80)
        t0 = time.time()
        try:
            client.spawn()
            client._request("initialize", {})
            fails.append("memory cap not enforced")
        except LspError as exc:
            if "memory cap 80 MB" not in str(exc) or time.time() - t0 > 15:
                fails.append("memory cap: %s after %.1fs" % (exc, time.time() - t0))
        finally:
            client.dispose()
        if not gone(int(open(pidfile).read())):
            fails.append("the server's child outlived the memory cap")

        # an owner that is SIGKILLed: the guard ends the server's group
        os.remove(pidfile)
        owner = ("import sys,time; sys.path.insert(0,sys.argv[1]); from lsp_client import LspClient\n"
                 "c=LspClient(sys.argv[2],[sys.executable,'-c',sys.argv[3],sys.argv[4]],timeout=60); c.spawn(); time.sleep(60)\n")
        p = subprocess.Popen([sys.executable, "-c", owner, os.path.dirname(os.path.abspath(__file__)), d, hog, pidfile],
                             start_new_session=True)
        for _ in range(100):
            if os.path.exists(pidfile) and open(pidfile).read():
                break
            time.sleep(0.1)
        p.kill()
        p.wait()
        if not (os.path.exists(pidfile) and gone(int(open(pidfile).read()))):
            fails.append("the server's group outlived a killed owner")

        blocked = os.path.join(d, "not-a-dir")
        open(blocked, "w").close()
        os.environ[SLOT_DIR_ENV] = blocked
        fallback = os.path.join(tempfile.gettempdir(), "asd-code-nav-slots-%d" % os.getuid())
        if usable_slot_dir("selftest") != fallback:
            fails.append("an unusable slot dir has no fallback")
        os.environ[SLOT_DIR_ENV] = os.path.join(d, "slots")

        client = LspClient(d, [sys.executable, "-c", "import sys; sys.exit('no node here')"], timeout=10)
        try:
            client.spawn()
            client._request("initialize", {})
            fails.append("a server that exits was accepted")
        except LspError as exc:
            if "exited: no node here" not in str(exc):
                fails.append("exit reason: %s" % exc)
        finally:
            client.dispose()
    if fails:
        print("lsp_client selftest FAILED:\n  " + "\n  ".join(fails), file=sys.stderr)
        return 1
    print("lsp_client selftest ok")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print(__doc__)
    sys.exit(2)
