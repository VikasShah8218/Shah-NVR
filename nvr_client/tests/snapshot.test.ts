import test from "node:test"
import assert from "node:assert/strict"
import { frameReady, saveFrame, saveRecordedFrame, snapshotName } from "../src/lib/snapshot.ts"

const AT = new Date(2026, 11, 19, 4, 2, 5, 7) // local time

test("the file name has the recorded local time", () => {
  assert.equal(snapshotName("Main Gate", AT), "Main Gate_2026-12-19_04-02-05-007.png")
  assert.equal(snapshotName("मुख्य द्वार", AT), "मुख्य द्वार_2026-12-19_04-02-05-007.png")
  assert.equal(snapshotName("Gate", null), "Gate_snapshot.png")
})

test("characters Windows refuses are replaced", () => {
  assert.equal(snapshotName('A/B\\C:D*E?"<F>|\n', null), "A-B-C-D-E---F---_snapshot.png")
  assert.equal(snapshotName("  ", null), "camera_snapshot.png")
})

test("no frame: nothing is saved", async () => {
  assert.equal(saveFrame(null, "x.png"), false)
  assert.equal((await saveRecordedFrame({ videoWidth: 0 } as HTMLVideoElement, "Gate", () => 0)).ok, false)
})

test("a running seek is waited for; one that hangs gives up", async () => {
  ;(globalThis as { window?: unknown }).window ??= globalThis
  const video = Object.assign(new EventTarget(), { seeking: true, readyState: 1 }) as unknown as HTMLVideoElement & { readyState: number }
  const waiting = frameReady(video)
  Object.assign(video, { seeking: false, readyState: 2 })
  video.dispatchEvent(new Event("seeked"))
  assert.equal(await waiting, true)
  Object.assign(video, { seeking: true })
  assert.equal(await frameReady(video, 10), false)
})
