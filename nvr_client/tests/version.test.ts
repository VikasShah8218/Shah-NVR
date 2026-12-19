import test from "node:test"
import assert from "node:assert/strict"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { readBuild } from "../buildInfo.ts"
import { nodeVersionLabel, versionLabel } from "../src/lib/version.ts"

const SHA = "61c30173" + "a".repeat(32)

function repo(files: Record<string, string>) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "nvr-version-"))
  for (const [name, content] of Object.entries({ "web/x": "", ...files })) {
    fs.mkdirSync(path.dirname(path.join(root, name)), { recursive: true })
    fs.writeFileSync(path.join(root, name), content)
  }
  const build = readBuild(path.join(root, "web"))
  fs.rmSync(root, { recursive: true })
  return build
}

const HEAD = { VERSION: "\uFEFF1.2.3\r\n", ".git/HEAD": "ref: refs/heads/a/b\n" }

test("VERSION with a branch, packed refs or a detached tag", () => {
  const want = { version: "1.2.3", commit: "61c3017" }
  assert.deepEqual(repo({ ...HEAD, ".git/refs/heads/a/b": SHA }), want)
  assert.deepEqual(repo({ ...HEAD, ".git/packed-refs": `# x\n${"0".repeat(40)} refs/heads/a\n${SHA} refs/heads/a/b\n` }), want)
  assert.deepEqual(repo({ ...HEAD, ".git/HEAD": SHA }), want)
})

test("worktree", () => {
  assert.deepEqual(repo({ VERSION: "1.2.3", ".git": "gitdir: m/worktrees/w", "m/worktrees/w/HEAD": "ref: refs/heads/a",
    "m/worktrees/w/commondir": "../..", "m/refs/heads/a": SHA }), { version: "1.2.3", commit: "61c3017" })
})

test("BUILD.json wins, a broken one is skipped, nothing at all is 0.0.0", () => {
  assert.deepEqual(repo({ ...HEAD, "web/BUILD.json": `{"version":"2.0.0","commit":"${SHA}"}` }), { version: "2.0.0", commit: "61c3017" })
  assert.deepEqual(repo({ ...HEAD, "web/BUILD.json": "{" }), { version: "1.2.3", commit: null })
  assert.deepEqual(repo({}), { version: "0.0.0", commit: null })
})

test("labels", () => {
  assert.equal(versionLabel("1.0.0", "61c3017"), "1.0.0 (61c3017)")
  assert.equal(versionLabel("1.0.0", null), "1.0.0")
  assert.equal(nodeVersionLabel("1.0.0+61c3017"), "1.0.0 (61c3017)")
  assert.equal(nodeVersionLabel("0.1.0"), "0.1.0")
  assert.equal(nodeVersionLabel(null, "?"), "?")
})
