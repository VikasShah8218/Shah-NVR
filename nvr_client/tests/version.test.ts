import test from "node:test"
import assert from "node:assert/strict"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { readBuild } from "../buildInfo.ts"
import { needsReload, nodeVersionLabel, plainVersion, versionBadge, versionLabel } from "../src/lib/version.ts"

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

test("plain version out of labels and node versions", () => {
  assert.equal(plainVersion("1.2.3 (61c3017)"), "1.2.3")
  assert.equal(plainVersion("1.10.0+61c3017"), "1.10.0")
  assert.equal(plainVersion("v2.0.1"), "2.0.1")
  assert.equal(plainVersion(""), null)
  assert.equal(plainVersion(undefined), null)
})

test("node version badges (V2)", () => {
  assert.deepEqual(versionBadge("needed"), { label: "Update needed", tone: "danger" })
  assert.deepEqual(versionBadge("recommended"), { label: "Update recommended", tone: "warning" })
  assert.deepEqual(versionBadge("unknown"), { label: "Old version", tone: "warning" })
  assert.equal(versionBadge("ok"), null)
  assert.equal(versionBadge(undefined), null)  // older central: no field, no badge
})

test("reload only when web and central really differ", () => {
  assert.equal(needsReload("1.0.0 (61c3017)", "1.0.0"), false)
  assert.equal(needsReload("1.0.0 (61c3017)", "1.1.0"), true)
  assert.equal(needsReload("1.0.0", "1.0.1"), true)
  assert.equal(needsReload("0.0.0", "1.1.0"), false)  // page built without a version: can't tell
  assert.equal(needsReload("1.0.0", undefined), false)  // central not answered yet
})
