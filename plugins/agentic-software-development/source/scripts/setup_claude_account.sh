#!/usr/bin/env bash
# Add a second (or third) Claude login the runner can switch to when an
# account hits its usage limit. Each login lives in its own config dir
# (CLAUDE_CONFIG_DIR, the documented way to run several accounts side by
# side); this script makes that dir share everything but the login with
# ~/.claude, and registers it in ~/.agentic/accounts.json.
#
#   setup_claude_account.sh NAME [DIR] [--current CNAME] [--repos R1,R2]
#   setup_claude_account.sh --reserve NAME [R1,R2]
#   setup_claude_account.sh --list
#
# --repos reserves the account for those repositories (the main checkout's
# directory name): only their runs use it, and runs of other repos never do.
# --reserve sets that on an account already registered; with no list it
# lifts the reservation. The runner reads the file at each account choice.
#
# DIR defaults to ~/.claude-NAME. The login already in ~/.claude is
# registered as "main" unless --current names it otherwise; with --current
# the new account NAME is registered first, so it is preferred. Example —
# make the new login "main" and the current one "b":
#   setup_claude_account.sh main --current b
#
# Shared by symlink: settings.json, CLAUDE.md, RTK.md, plugins/, hooks/,
# commands/, skills/, agents/ — so the plugin, hooks and settings are the
# same on every account. Not shared: the login (.credentials.json and the
# Keychain entry, both keyed to the dir), .claude.json, projects/ (session
# history), and caches.
#
# After it runs, log in once: `CLAUDE_CONFIG_DIR=DIR claude`, then /login
# with the other account. The runner then switches by itself; for an
# interactive session use the `claude-NAME` alias it prints.
set -euo pipefail

REG="$HOME/.agentic/accounts.json"
if [[ "${1:-}" == "--list" ]]; then
  [[ -f "$REG" ]] && cat "$REG" || echo "no accounts registered (one account: ~/.claude)"
  exit 0
fi
if [[ "${1:-}" == "--reserve" ]]; then
  RNAME="${2:?--reserve needs an account name}"
  python3 - "$REG" "$RNAME" "${3:-}" <<'PY'
import json, re, sys
reg, name, repos = sys.argv[1:]
try:
    j = json.load(open(reg))
except (OSError, ValueError):
    sys.exit(f"{reg}: no accounts registered")
acc = [a for a in j.get("accounts") or [] if a.get("name") == name]
if not acc:
    sys.exit(f"no account named {name} in {reg}")
names = [r.strip() for r in repos.split(",") if r.strip()]
bad = [r for r in names if not re.fullmatch(r"[A-Za-z0-9._-]+", r)]
if bad:
    sys.exit(f"not a repository name: {', '.join(bad)}")
if names:
    acc[0]["repos"] = names
else:
    acc[0].pop("repos", None)
json.dump(j, open(reg, "w"), indent=2)
print(f"{name}: " + (f"reserved for {', '.join(names)}" if names else "open to every repo"))
if names and all(a.get("repos") for a in j["accounts"]):
    print("note: every account is now reserved; a run of any other repo will be refused")
PY
  exit 0
fi
CURRENT=""
REPOS=""
ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --current) CURRENT="${2:?--current needs a name}"; shift 2 ;;
    --repos) REPOS="${2:?--repos needs a comma-separated list of repository names}"; shift 2 ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
set -- "${ARGS[@]}"
NAME="${1:?usage: setup_claude_account.sh NAME [DIR] [--current CNAME]}"
[[ -z "$CURRENT" || "$CURRENT" =~ ^[a-z0-9_-]+$ ]] || { echo "--current must be lower-case letters, digits, - or _" >&2; exit 2; }
[[ "$CURRENT" != "$NAME" ]] || { echo "--current must differ from NAME" >&2; exit 2; }
[[ "$NAME" =~ ^[a-z0-9_-]+$ ]] || { echo "NAME must be lower-case letters, digits, - or _" >&2; exit 2; }
[[ -z "$REPOS" || "$REPOS" =~ ^[A-Za-z0-9._-]+(,[A-Za-z0-9._-]+)*$ ]] || { echo "--repos takes repository names separated by commas" >&2; exit 2; }
DIR="${2:-$HOME/.claude-$NAME}"
SRC="$HOME/.claude"

mkdir -p "$DIR"
for item in settings.json CLAUDE.md RTK.md plugins hooks commands skills agents; do
  [[ -e "$SRC/$item" ]] || continue
  if [[ -e "$DIR/$item" && ! -L "$DIR/$item" ]]; then
    echo "keep   $DIR/$item (exists, not a link)"
  else
    ln -sfn "$SRC/$item" "$DIR/$item"
    echo "link   $DIR/$item -> $SRC/$item"
  fi
done

mkdir -p "$(dirname "$REG")"
python3 - "$REG" "$NAME" "$DIR" "$CURRENT" "$REPOS" <<'PY'
import json, os, sys
reg, name, d, current, repos = sys.argv[1:]
try:
    j = json.load(open(reg))
except (OSError, ValueError):
    j = {}
acc = j.get("accounts") or [{"name": "main", "dir": "~/.claude"}]
if current:  # rename the ~/.claude login
    for a in acc:
        if os.path.expanduser(a["dir"]) == os.path.expanduser("~/.claude"):
            a["name"] = current
new = {"name": name, "dir": d.replace(os.path.expanduser("~"), "~", 1)}
if repos:
    new["repos"] = repos.split(",")
acc = [a for a in acc if a.get("name") != name]
acc = [new] + acc if current else acc + [new]
j["accounts"] = acc
json.dump(j, open(reg, "w"), indent=2)
print("registered:", ", ".join(f"{a['name']} ({a['dir']})" + (f" only for {', '.join(a['repos'])}" if a.get("repos") else "") for a in acc))
PY

cat <<EOF

Next, once:  CLAUDE_CONFIG_DIR=$DIR claude      then /login with the other account, then /exit.
Alias for interactive use (add to ~/.zshrc):  alias claude-$NAME='CLAUDE_CONFIG_DIR=$DIR claude'
The runner (work-on) now switches to the other account when one hits its limit.
EOF
