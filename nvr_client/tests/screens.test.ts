import assert from "node:assert/strict"
import { test } from "node:test"
import {
  clampAllowed, readMessage, ScreenRegistry, screenTitle, SessionFollower, shouldWarn, validSlot,
} from "../src/lib/screensCore.ts"

test("slot numbers 2-5 and the cap from Settings", () => {
  const r = new ScreenRegistry()
  assert.equal(r.nextSlot(0), null) // setting off
  assert.equal(r.nextSlot(2), 2)
  r.seen(2, 4, "", 1)
  assert.equal(r.nextSlot(2), 3)
  r.seen(3, 4, "", 2)
  assert.equal(r.nextSlot(2), null) // cap reached
  assert.equal(r.nextSlot(4), 4)
  r.gone(2)
  assert.equal(r.nextSlot(2), 2) // the lowest free number is reused
  assert.equal(r.nextSlot(99), 2) // clamped to 4
  assert.equal(clampAllowed(7), 4)
  assert.equal(clampAllowed(-1), 0)
  assert.equal(clampAllowed("3"), 0)
  assert.deepEqual([1, 2, 5, 6].map(validSlot), [false, true, true, false])
})

test("hello updates the tile count; the windows opened last close first", () => {
  const r = new ScreenRegistry()
  assert.equal(r.seen(2, 16, "A", 10), true)
  assert.equal(r.seen(4, 9, "B", 20), true)
  assert.equal(r.seen(3, 4, "C", 30), true)
  assert.equal(r.seen(2, 6, "A2", 10), false) // known: the tile count changes (the window sends its own open time)
  assert.equal(r.tiles(), 19)
  assert.deepEqual(r.list().map((s) => s.slot), [2, 3, 4])
  assert.equal(r.list()[0].since, 10)
  assert.deepEqual(r.overCap(1), [3, 4]) // opened last: slot 3 (30), then slot 4 (20)
  assert.deepEqual(r.overCap(3), [])
  assert.deepEqual(r.overCap(0), [3, 4, 2])
})

test("load warning: more than 32 tiles, once per session", () => {
  assert.equal(shouldWarn(32, false), false)
  assert.equal(shouldWarn(33, false), true)
  assert.equal(shouldWarn(48, true), false)
})

test("messages: only ours, for this main tab, with valid slots", () => {
  assert.equal(readMessage(null, "m1"), null)
  assert.equal(readMessage({ type: "hello", main: "m2", slot: 2, tiles: 1, title: "" }, "m1"), null) // other main tab
  assert.equal(readMessage({ type: "evil", main: "m1" }, "m1"), null)
  assert.equal(readMessage({ type: "hello", main: "m1", slot: 9, tiles: 1, title: "" }, "m1"), null)
  assert.deepEqual(readMessage({ type: "close", main: "m1", slot: null }, "m1"), { type: "close", main: "m1", slot: null })
  assert.equal(readMessage({ type: "back", main: "m1", slot: 3, grid: {}, request: "x" }, "m1")?.type, "back")
})

test("follower session: never refreshes itself, takes the answer to its own request", async () => {
  const sent: { type: string; request: string }[] = []
  const f = new SessionFollower<{ token: string }>((m) => sent.push(m), 50)
  const p = f.request()
  assert.equal(sent.length, 1)
  assert.equal(sent[0].type, "need-session")
  f.received({ token: "other" }, "not-mine") // someone else's answer is ignored
  f.received({ token: "push" }) // a plain push (no request) does not answer a request
  assert.equal(f.pending, 1)
  f.received({ token: "fresh" }, sent[0].request)
  assert.deepEqual(await p, { token: "fresh" })
  assert.equal(f.pending, 0)
  // no answer: rejected like a network error (the session is kept, the window closes if the main tab is gone)
  await assert.rejects(f.request(), /did not answer/)
  assert.equal(f.pending, 0)
})

test("window title", () => {
  assert.equal(screenTitle(2, "Night patrol"), "Live 2 · Night patrol")
  assert.equal(screenTitle(5, ""), "Live 5")
})
