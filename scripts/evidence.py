#!/usr/bin/env python3
"""Signed evidence of a local verdict: the script that saw the verdict signs the line it logs.

A pull request into a stub branch gets no verdict from CI when the workflows start only for the main
branch: every check is skipped (`wait_ci.py` exit 9). The verdict then comes from a local run, and the
build log holds `GATES: run green on <sha> ...` and `SUITE: local on <sha> ... passed`. Such a line is
text: anybody can type it. A script that saw the verdict also logs

    EVIDENCE: <signer> <signature> — GATES: run green on <sha> — 5 passed, 0 failed, 0 skipped; full list

With `delivery.evidence: signed` in the repository profile, the PR gate (`plan_gates.py`) takes a local gate
run only when the build log holds this line with a signature that verifies, and the PR description holds
the same line. The signature is an OpenSSH signature (`ssh-keygen -Y sign`, namespace `asd-evidence`) made
with the key of this machine, `~/.agentic/keys/evidence_ed25519` (mode 0600).
`~/.agentic/keys/allowed_signers` lists the public keys that count. `keygen` adds the key of this machine;
copy its line to each machine that checks the evidence.

  evidence.py keygen          make the key when it does not exist; print the allowed-signers line
  evidence.py sign TEXT       print the EVIDENCE line for TEXT (a script that saw the verdict calls `sign`)
  evidence.py verify LINE     exit 0 when LINE is an EVIDENCE line with a good signature, 1 when not
  evidence.py --selftest

The limit. The key is a file that the operating-system user can read. An agent session of that user can
read the key and sign a false line. The signature stops a line that was typed, copied from another commit or
changed after the run. It does not stop a process that reads the key on purpose. Deny agent sessions read
access to `~/.agentic/keys` (a sandbox rule or a permission rule) to close that gap.
`ASD_KEYS_DIR` moves the directory.
"""
from __future__ import annotations

import contextlib
import getpass
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile

NAMESPACE = "asd-evidence"
LINE = re.compile(r"^\s*-?\s*EVIDENCE: (\S+) ([A-Za-z0-9+/=]+) — (.+?)\s*$")


def keys_dir() -> str:
    return os.environ.get("ASD_KEYS_DIR") or os.path.join(os.path.expanduser("~"), ".agentic", "keys")


def key_path() -> str:
    return os.path.join(keys_dir(), "evidence_ed25519")


def signers_path() -> str:
    return os.path.join(keys_dir(), "allowed_signers")


@contextlib.contextmanager
def no_host_key():
    """An empty keys folder while the block runs (also as a decorator): for a selftest, so this machine's own key
    never changes what a run logs. `keygen()` inside the block makes a key that only the block sees."""
    old = os.environ.get("ASD_KEYS_DIR")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["ASD_KEYS_DIR"] = os.path.join(tmp, "keys")
        try:
            yield os.environ["ASD_KEYS_DIR"]
        finally:
            if old is None:
                os.environ.pop("ASD_KEYS_DIR", None)
            else:
                os.environ["ASD_KEYS_DIR"] = old


def public_key() -> tuple[str, str, str] | None:
    """(key type, base64 key, signer id) of this machine's key; None without one."""
    try:
        with open(key_path() + ".pub", encoding="utf-8") as fh:
            parts = fh.read().split()
    except OSError:
        return None
    if len(parts) < 2:
        return None
    return parts[0], parts[1], (parts[2] if len(parts) > 2 else "unnamed")


def signer_line(pub: tuple[str, str, str]) -> str:
    return f'{pub[2]} namespaces="{NAMESPACE}" {pub[0]} {pub[1]}'


def keygen() -> tuple[bool, str]:
    """Make this machine's key when it does not exist, and list it in allowed_signers.
    Returns (a key was made, the allowed-signers line); the line is '' when ssh-keygen cannot make a key."""
    made = False
    os.makedirs(keys_dir(), mode=0o700, exist_ok=True)
    if not os.path.isfile(key_path()):
        ident = re.sub(r"[^A-Za-z0-9@._-]", "-", f"{getpass.getuser()}@{socket.gethostname().split('.')[0]}")
        done = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", ident, "-f", key_path()],
                              capture_output=True, text=True)
        if done.returncode != 0:
            return False, ""
        os.chmod(key_path(), 0o600)
        made = True
    pub = public_key()
    if pub is None:
        return made, ""
    line = signer_line(pub)
    try:
        with open(signers_path(), encoding="utf-8") as fh:
            have = fh.read()
    except OSError:
        have = ""
    if line not in have.splitlines():
        with open(signers_path(), "a", encoding="utf-8") as fh:
            fh.write(("" if not have or have.endswith("\n") else "\n") + line + "\n")
    return made, line


def sign(text: str) -> str | None:
    """The EVIDENCE line for TEXT, signed with this machine's key. None when the machine has no key or no
    ssh-keygen: a machine that never ran `keygen` logs no evidence, and its runs stay as before."""
    pub = public_key()
    if pub is None or not os.path.isfile(key_path()) or not shutil.which("ssh-keygen"):
        return None
    text = text.strip()
    done = subprocess.run(["ssh-keygen", "-Y", "sign", "-f", key_path(), "-n", NAMESPACE],
                          input=text.encode("utf-8"), capture_output=True)
    if done.returncode != 0:
        return None
    blob = "".join(ln.strip() for ln in done.stdout.decode("ascii", "replace").splitlines() if ln and not ln.startswith("-----"))
    return f"EVIDENCE: {pub[2]} {blob} — {text}" if blob else None


def verify(line: str) -> tuple[bool, str]:
    """(the signature is good, the signed text) for an EVIDENCE line; (False, the reason) when it is not."""
    m = LINE.match(line)
    if not m:
        return False, "not an `EVIDENCE: <signer> <signature> — <text>` line"
    signer, blob, text = m.group(1), m.group(2), m.group(3).strip()
    if not shutil.which("ssh-keygen"):
        return False, "ssh-keygen is not on PATH, so no signature can be checked"
    if not os.path.isfile(signers_path()):
        return False, (f"{signers_path()} does not exist: run `evidence.py keygen` on this machine, or copy the "
                       "signer's line into the file")
    armored = "-----BEGIN SSH SIGNATURE-----\n" + "\n".join(blob[i:i + 70] for i in range(0, len(blob), 70)) + "\n-----END SSH SIGNATURE-----\n"
    fd, sig = tempfile.mkstemp(prefix="asd-evidence-", suffix=".sig")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(armored)
        done = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", signers_path(), "-I", signer, "-n", NAMESPACE, "-s", sig],
                              input=text.encode("utf-8"), capture_output=True)
    finally:
        try:
            os.remove(sig)
        except OSError:
            pass
    if done.returncode == 0:
        return True, text
    why = (done.stderr.decode("utf-8", "replace").strip().splitlines() or ["no reason given"])[-1]
    return False, f"the signature of `{signer}` does not verify ({why[:140]})"


def find(log: str, statement: str) -> tuple[bool, str]:
    """Does LOG hold an EVIDENCE line for STATEMENT with a good signature? (yes, '') or (no, the reason)."""
    reason = "the text holds no `EVIDENCE:` line for it"
    want = statement.strip()
    for raw in log.splitlines():
        m = LINE.match(raw)
        if m and m.group(3).strip() == want:
            good, why = verify(raw)
            if good:
                return True, ""
            reason = why
    return False, reason


def selftest() -> int:
    bad = 0

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal bad
        print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not cond else ""))
        bad += 0 if cond else 1

    if not shutil.which("ssh-keygen"):
        print("SKIP  ssh-keygen not found; the signature scenarios were not run")
        return 0
    old = os.environ.get("ASD_KEYS_DIR")
    stmt = "GATES: run green on 0123456789ab — 5 passed, 0 failed, 0 skipped; full list"
    try:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other:
            os.environ["ASD_KEYS_DIR"] = os.path.join(tmp, "keys")
            check("no key: nothing is signed", sign(stmt) is None)
            check("no key: a line does not verify, and the reason names keygen",
                  not verify("EVIDENCE: a@b QUJD — " + stmt)[0] and "keygen" in verify("EVIDENCE: a@b QUJD — " + stmt)[1])
            made, line = keygen()
            check("keygen makes the key and lists it", made and NAMESPACE in line and os.path.isfile(key_path())
                  and line in open(signers_path(), encoding="utf-8").read(), line)
            check("the key file is readable by its owner only", (os.stat(key_path()).st_mode & 0o077) == 0)
            again, line2 = keygen()
            check("keygen keeps an existing key and lists it once", not again and line2 == line
                  and open(signers_path(), encoding="utf-8").read().count(line) == 1)
            signed = sign(stmt) or ""
            check("sign writes one EVIDENCE line that ends with the statement", signed.startswith("EVIDENCE: ") and signed.endswith(stmt)
                  and "\n" not in signed, signed[:80])
            check("a signed line verifies", verify(signed) == (True, stmt), str(verify(signed)))
            check("a build-log bullet of the line verifies", verify("- " + signed)[0])
            check("a changed statement does not verify", not verify(signed.replace("5 passed", "6 passed"))[0])
            check("a statement for another commit does not verify", not verify(signed.replace("0123456789ab", "ba9876543210"))[0])
            check("a typed line with no signature is not evidence", not verify("EVIDENCE: " + stmt)[0])
            log = "- a\n- " + stmt + "\n- " + signed + "\n"
            check("find: the log holds good evidence for the statement", find(log, stmt) == (True, ""), str(find(log, stmt)))
            check("find: the statement alone is not evidence", not find("- " + stmt + "\n", stmt)[0])
            check("find: evidence for another statement does not count", not find(log, stmt.replace("full list", "part of the list"))[0])
            os.environ["ASD_KEYS_DIR"] = os.path.join(other, "keys")
            keygen()
            foreign = sign(stmt) or ""
            os.environ["ASD_KEYS_DIR"] = os.path.join(tmp, "keys")
            check("a signature of a key that is not listed does not verify", bool(foreign) and not verify(foreign)[0], str(verify(foreign)))
    finally:
        if old is None:
            os.environ.pop("ASD_KEYS_DIR", None)
        else:
            os.environ["ASD_KEYS_DIR"] = old
    print(f"selftest: {bad} failure(s)")
    return 1 if bad else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--selftest"]:
        return selftest()
    if argv[:1] == ["keygen"]:
        made, line = keygen()
        if not line:
            print("evidence: ssh-keygen could not make a key", file=sys.stderr)
            return 2
        print(("made " if made else "kept ") + key_path())
        print("allowed-signers line (copy it to each machine that checks this machine's evidence):")
        print(line)
        return 0
    if argv[:1] == ["sign"] and len(argv) == 2:
        line = sign(argv[1])
        if line is None:
            print("evidence: this machine has no key; run `evidence.py keygen`", file=sys.stderr)
            return 2
        print(line)
        return 0
    if argv[:1] == ["verify"] and len(argv) == 2:
        good, why = verify(argv[1])
        print(("GOOD  " if good else "BAD   ") + why)
        return 0 if good else 1
    print(__doc__.strip().split("\n\n")[0] + "\n\nusage: evidence.py keygen | sign TEXT | verify LINE | --selftest", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
