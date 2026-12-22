import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { test } from "node:test"
import {
  cleanTour, type ClockState, DEFAULT_TOUR, formatLeft, listPage, listTotal, nextPage, pageCount, pause, prefetchAt, restart,
  resume, startClock, tick, touch, type TourSettings, validateTour,
} from "../src/features/live/tour.ts"
import { addView, type KeyValueStorage, readTour, readViews, updateView, writeTour, writeViews } from "../src/features/live/liveStore.ts"

// The same file is read by nvr_desktop/tests/test_live_tour.py, so both apps page and count the same way.
const cases = JSON.parse(readFileSync(new URL("./fixtures/tour_cases.json", import.meta.url), "utf8"))

test("shared cases: pages, next page, list pages, prefetch time, validation", () => {
  for (const c of cases.pages) assert.equal(pageCount(c.total, c.tiles), c.pages, JSON.stringify(c))
  for (const c of cases.next) assert.equal(nextPage(c.page, c.pages), c.next, JSON.stringify(c))
  for (const c of cases.list) assert.deepEqual(listPage(c.ids, c.online, c.page, c.tiles), c.cameras, JSON.stringify(c))
  for (const c of cases.listTotals) assert.equal(listTotal(c.ids, c.online), c.total)
  for (const c of cases.prefetch) assert.equal(prefetchAt(c.seconds), c.at)
  for (const c of cases.validate) assert.equal(validateTour(c.settings) === null, c.valid, JSON.stringify(c.settings))
})

test("shared cases: the clock (countdown, prefetch, switch, pause on use, manual pause)", () => {
  for (const run of cases.clocks) {
    let c: ClockState = startClock(run.seconds, run.pauseOnUse)
    run.steps.forEach((s: { event: string; due: string; secondsLeft: number; paused: string; resumeIn: number }, i: number) => {
      let due = ""
      if (s.event === "tick") ({ clock: c, due } = tick(c))
      else c = ({ touch, pause, resume, restart } as Record<string, (x: ClockState) => ClockState>)[s.event](c)
      assert.deepEqual({ due, secondsLeft: c.secondsLeft, paused: c.paused, resumeIn: c.resumeIn },
        { due: s.due, secondsLeft: s.secondsLeft, paused: s.paused, resumeIn: s.resumeIn }, `step ${i} ${s.event}`)
    })
  }
})

test("100 cameras on a 13-tile layout: 8 pages, then page 1 again", () => {
  const pages = pageCount(100, 13)
  assert.equal(pages, 8)
  const seen: number[] = []
  let p = 0
  for (let i = 0; i < 10; i++) seen.push((p = nextPage(p, pages)))
  assert.deepEqual(seen, [1, 2, 3, 4, 5, 6, 7, 8, 1, 2])
})

test("cleanTour keeps only the fields of the source; formatLeft", () => {
  const raw = { source: "group", groupId: 4, locationId: 9, ids: [1], seconds: 30, skipOffline: false, pauseOnUse: true, name: "Gate", x: 1 }
  assert.deepEqual(cleanTour(raw), { source: "group", groupId: 4, seconds: 30, skipOffline: false, pauseOnUse: true, name: "Gate" })
  assert.equal(cleanTour({ ...raw, seconds: 5 }), null)
  assert.equal(formatLeft(42), "42 s")
  assert.equal(formatLeft(65), "1:05")
})

class MemoryStorage implements KeyValueStorage {
  data = new Map<string, string>()
  getItem(k: string) { return this.data.get(k) ?? null }
  setItem(k: string, v: string) { this.data.set(k, v) }
}

test("views carry a tour; last tour settings per user", () => {
  const tour: TourSettings = { source: "list", ids: [5, 2, 9], seconds: 10, skipOffline: true, pauseOnUse: false }
  const state = { layoutId: "1+5", tiles: [5, 2, 9] }
  const a = addView([], "Night patrol", state, tour)
  assert.ok("list" in a)
  assert.deepEqual(a.list[0].tour, tour)
  const kept = updateView(a.list, a.id, state) // tour undefined = keep
  assert.deepEqual(kept[0].tour, tour)
  assert.equal(updateView(a.list, a.id, state, null)[0].tour, null)

  const s = new MemoryStorage()
  writeViews(s, "u1", a.list)
  assert.deepEqual(readViews(s, "u1")[0].tour, tour)
  s.setItem("shah-nvr.live.views.u1", JSON.stringify([{ ...a.list[0], tour: { source: "list", ids: [], seconds: 10 } }]))
  assert.equal(readViews(s, "u1")[0].tour, null) // a broken tour is dropped, the view stays

  assert.deepEqual(readTour(s, "u1"), DEFAULT_TOUR)
  writeTour(s, "u1", tour)
  assert.deepEqual(readTour(s, "u1"), tour)
  assert.deepEqual(readTour(s, "u2"), DEFAULT_TOUR)
})
