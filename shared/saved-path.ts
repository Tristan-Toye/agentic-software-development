// Where the saved returns of sub-agents live: one directory of this machine, outside every checkout and worktree, so no
// agent reads another's return from the tree it works in. The hook that writes them, the read guards that refuse them
// and scripts/verify_return.py (`saved_path`) compute the same names from HOME alone: a sub-agent's shell may lack any
// other variable.
import { createHash } from "node:crypto"
import { homedir } from "node:os"
import { join, resolve } from "node:path"

export const returnsDir = () => join(process.env.HOME || homedir(), ".agentic", "returns")

export const savedPathOf = (payload: string) => join(returnsDir(), createHash("sha256").update(resolve(payload)).digest("hex") + ".json")

// ABS is the directory or a file of it. Letter case is ignored: the default file system of macOS does.
export function inReturns(abs: string): boolean {
  const dir = returnsDir().toLowerCase()
  const path = abs.toLowerCase()
  return path === dir || path.startsWith(dir + "/")
}

// A search of ABS would reach the directory.
export const holdsReturns = (abs: string) => (returnsDir().toLowerCase() + "/").startsWith(abs.toLowerCase().replace(/\/*$/, "/"))
