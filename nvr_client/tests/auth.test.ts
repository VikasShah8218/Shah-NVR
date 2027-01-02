import assert from "node:assert/strict"
import { test } from "node:test"
import { allows, CAMERA_READ, Perm } from "../src/lib/auth/permissions.ts"

const viewer = { is_admin: false, permissions: [Perm.LIVE, Perm.PLAYBACK, Perm.DASHBOARD] }
const admin = { is_admin: true, permissions: [] }

test("permission checks mirror the server rules", () => {
  assert.equal(allows(viewer, [Perm.LIVE]), true)
  assert.equal(allows(viewer, [Perm.CAMERAS_MANAGE]), false)
  assert.equal(allows(viewer, CAMERA_READ), true) // any one of them
  assert.equal(allows(viewer, []), true) // any signed-in user
  assert.equal(allows(admin, [Perm.AUDIT_VIEW]), true)
  assert.equal(allows(null, []), false)
})

test("server-side sign-in: the cookie and CSRF header only go to that central", async () => {
  const s = await import("../src/lib/auth/cookie.ts")
  s.setCookieCentral("http://192.168.1.3:8001/")
  assert.deepEqual(s.centralInit("http://192.168.1.3:8001/api/v1/cameras"),
    { credentials: "include", headers: { "X-Requested-With": "fetch" } })
  assert.deepEqual(s.centralInit("http://192.168.1.3:7100/api/v1/ping"), { headers: {} }) // a media node
  assert.equal(s.usesCookie("http://192.168.1.3:80011/x"), false) // another port that only starts the same
  assert.equal(s.usesCookie("http://192.168.1.3:8001"), true)
  s.setCookieCentral(null)
  assert.deepEqual(s.centralInit("http://192.168.1.3:8001/api/v1/cameras"), { headers: {} })
})
