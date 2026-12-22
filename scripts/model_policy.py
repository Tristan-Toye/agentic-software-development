#!/usr/bin/env python3
"""The one statement of which model the pipeline runs on.

An orchestrator (the session that runs /plan, /work-on, /fix-deferred or /stub) runs on DEFAULT_MODEL. One exception:
a fresh /work-on of a repository whose build-model switch is on runs on REFEREED_MODEL, and so do Phases 5 to 8 of a
fresh /plan (REFEREED_DEFAULTS). Each ruling of such a session goes to the `referee`, which runs on DEFAULT_MODEL
(run_dossier.py `initial_model`, `referee_models`). No session of
the pipeline runs on a model FORBIDDEN_MODEL matches: on one account the alias `opus` resolved to a Fable model, at a
multiple of the price, and ran every orchestrator on it for a day. Four places enforce this and all read it here:

    run_dossier.py          pins the model of a runner session and stops a stage that reports another one
    hooks/spawn_guard.py    refuses a sub-agent spawn that names a forbidden model
    hooks/model_guard.py    refuses the pipeline's own calls in a session that runs on a forbidden model
    hooks/referee_guard.py  refuses a ruling with no verdict of the referee in a session on another model than the
                            default one; its selftest holds the referee's agent file to DEFAULT_MODEL

# Usage

    model_policy.py --selftest

No third-party imports: the hooks import this file on every tool call.
"""

from __future__ import annotations

import re
import sys

# The pins are family aliases, not ids, like the sub-agents' `model: sonnet`: the next Opus or Sonnet is picked up
# without an edit here. A session reports the id it resolved to; `in_family` reads it, and FORBIDDEN_MODEL still
# refuses a login on which an alias resolves to a model the pipeline never runs on (it once did: `opus` -> Fable).
DEFAULT_MODEL = "opus"
# The model of a session that does not rule alone: each of its rulings goes to the referee, on DEFAULT_MODEL.
REFEREED_MODEL = "sonnet"
# The build-model switch's default, as one table: (command, phases, model). "*" is every phase: the run starts on the
# model. A tuple names the phases that run on it while the run starts on DEFAULT_MODEL (run_dossier.py
# `referee_models`). Another command or phase is one more entry.
REFEREED_DEFAULTS = (
    ("work-on", "*", REFEREED_MODEL),
    ("plan", (5, 6, 7, 8), REFEREED_MODEL),
)
FORBIDDEN_MODEL = re.compile(r"fable", re.I)


def forbidden(model: object) -> bool:
    """Whether MODEL (an id or an alias, any case) is one the pipeline never runs on."""
    return isinstance(model, str) and bool(FORBIDDEN_MODEL.search(model))


ALIASES = ("opus", "sonnet", "haiku")


def in_family(model: object, pinned: str) -> bool:
    """Whether MODEL, as a session reports it, is the one PINNED names: for an alias (`opus`) any model of that family
    (`claude-opus-5-6`, `claude-opus-5-5[1m]`), else the same id, a longer one that starts with it included."""
    if not isinstance(model, str) or not model:
        return False
    if pinned in ALIASES:
        return re.search(rf"(?:^|-){pinned}(?:-|$|\[)", model, re.I) is not None
    return model.startswith(pinned)


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)
            print(f"FAIL {name}")

    check("a Fable id and the alias are forbidden, in any case", forbidden("claude-fable-5-2") and forbidden("Fable") and forbidden("claude-fable-5-1[1m]"))
    check("Opus, Sonnet and Haiku ids are allowed", not forbidden("claude-opus-5-5") and not forbidden("claude-sonnet-5-5") and not forbidden("claude-haiku-5-5"))
    check("every default entry names an allowed model that is not the default one",
          all(not forbidden(m) and m != DEFAULT_MODEL and (ph == "*" or all(isinstance(n, int) for n in ph)) for _, ph, m in REFEREED_DEFAULTS))
    check("no model is not a forbidden model", not forbidden(None) and not forbidden("") and not forbidden(5))
    check("the default model is allowed", not forbidden(DEFAULT_MODEL))
    check("a family alias covers every id of its family and no other",
          in_family("claude-opus-5-5", "opus") and in_family("claude-opus-5-6[1m]", "opus") and in_family("opus", "opus")
          and not in_family("claude-sonnet-5-5", "opus") and not in_family("claude-fable-5-2", "opus") and not in_family("", "opus")
          and in_family("claude-opus-5-5", "claude-opus-5") and not in_family("claude-opus-5-5", "sonnet"))
    check("the refereed model is allowed, and it is another model than the default one", not forbidden(REFEREED_MODEL) and REFEREED_MODEL != DEFAULT_MODEL)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(selftest() if sys.argv[1:] == ["--selftest"] else (print(__doc__) or 0))
