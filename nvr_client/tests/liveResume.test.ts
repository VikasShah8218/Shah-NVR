import assert from "node:assert/strict"
import { test } from "node:test"
import {
  HLS_RESUME_MS, keepMs, resumeAction, Stagger, WEBRTC_WARM_MS,
} from "../src/features/live/liveResume.ts"

test("a playing connection is kept warm per protocol; nothing playing is dropped at once", () => {
  assert.equal(keepMs("webrtc", true), WEBRTC_WARM_MS)
  assert.equal(keepMs("hls", true), HLS_RESUME_MS)
  assert.equal(keepMs("webrtc", false), 0)
  assert.equal(keepMs(null, true), 0)
})

test("resume: unpause inside the window, reload after it or when the connection is gone", () => {
  assert.equal(resumeAction("webrtc", 3_000, true), "unpause")
  assert.equal(resumeAction("webrtc", WEBRTC_WARM_MS, true), "unpause")
  assert.equal(resumeAction("webrtc", WEBRTC_WARM_MS + 1, true), "reload")
  assert.equal(resumeAction("hls", 20_000, true), "unpause")
  assert.equal(resumeAction("hls", 40_000, true), "reload") // node dropped the HLS session (measured)
  assert.equal(resumeAction("hls", 1_000, false), "reload") // closed / failed while paused
  assert.equal(resumeAction(null, 0, true), "reload")
})

test("stagger spaces starts by the gap and forgets old ones", () => {
  const s = new Stagger(60)
  assert.deepEqual([s.delay(1000), s.delay(1000), s.delay(1010), s.delay(1200)], [0, 60, 110, 0])
  assert.equal(s.delay(5000), 0)
})
