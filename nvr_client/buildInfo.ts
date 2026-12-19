/** Version of this web build (docs/VERSIONING_PLAN.md §3): BUILD.json in a release bundle, else the repository's
 *  VERSION + commit, read from the .git files. Same rules as central_manager/utilities/version.py. Used by vite.config.ts only. */
import fs from "node:fs"
import path from "node:path"

export interface BuildInfo {
  version: string
  commit: string | null
}

const SEMVER = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/

function text(file: string): string | null {
  try {
    return fs.readFileSync(file, "utf8").replace(/^\uFEFF/, "").trim()
  } catch {
    return null
  }
}

const short = (commit: unknown) => (typeof commit === "string" && /^[0-9a-f]{7,64}$/.test(commit) ? commit.slice(0, 7) : null)

function gitCommit(folder: string): string | null {
  let git = path.join(folder, ".git")
  const pointer = text(git) // a file in a worktree, unreadable (a folder) otherwise
  if (pointer?.startsWith("gitdir:")) git = path.resolve(folder, pointer.slice(7).trim())
  const head = text(path.join(git, "HEAD"))
  if (!head) return null
  if (!head.startsWith("ref:")) return short(head)
  const ref = head.slice(4).trim()
  const common = text(path.join(git, "commondir"))
  for (const base of common ? [git, path.resolve(git, common)] : [git]) {
    const commit = short(text(path.join(base, ref)))
    if (commit) return commit
    const line = text(path.join(base, "packed-refs"))?.split(/\r?\n/).find((l) => l.endsWith(` ${ref}`))
    if (line) return short(line.split(" ")[0])
  }
  return null
}

export function readBuild(webDir: string): BuildInfo {
  try {
    const bundle = JSON.parse(text(path.join(webDir, "BUILD.json")) ?? "null") as { version?: unknown; commit?: unknown } | null
    if (typeof bundle?.version === "string" && SEMVER.test(bundle.version)) return { version: bundle.version, commit: short(bundle.commit) }
  } catch {
    // broken file: use the repository
  }
  const root = path.resolve(webDir, "..")
  const version = text(path.join(root, "VERSION"))
  return version && SEMVER.test(version) ? { version, commit: gitCommit(root) } : { version: "0.0.0", commit: null }
}
