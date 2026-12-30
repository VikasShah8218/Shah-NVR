import assert from "node:assert/strict"
import { test } from "node:test"
import {
  boundsOf, groupByPoint, health, type KeyValueStorage, levelShown, nodeCollection, parseIds, readLayers, readView, writeLayers,
} from "../src/features/map/mapData.ts"

// docs/MAP_PLAN.md §4.4: cameras on one point become one feature with a count

function store(init: Record<string, string> = {}): KeyValueStorage {
  const m = new Map(Object.entries(init))
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => void m.set(k, v) }
}

test("cameras on the same pole merge into one point with a count", () => {
  const fc = groupByPoint([
    { id: 1, lat: 33.83, lon: 75.07, state: "online" },
    { id: 2, lat: 33.83, lon: 75.07, state: "offline" },
    { id: 3, lat: 33.8300000004, lon: 75.07, state: "online" }, // float noise: same pole
    { id: 4, lat: 33.9, lon: 75.2, state: "disabled" }, // own point: separate
  ])
  assert.equal(fc.features.length, 2)
  const pole = fc.features.find((f) => f.properties.count === 3)!
  assert.deepEqual(parseIds(pole.properties.ids), [1, 2, 3])
  assert.equal(pole.properties.offline, 1)
  assert.deepEqual(pole.geometry.coordinates, [75.07, 33.83])
  const own = fc.features.find((f) => f.properties.count === 1)!
  assert.equal(own.properties.offline, 0) // disabled is not "offline"
})

test("health ring: all online, some offline, all offline", () => {
  assert.equal(health(3, 0), "ok")
  assert.equal(health(3, 1), "some")
  assert.equal(health(3, 3), "down")
})

test("node layers follow the level switches", () => {
  const nodes = [
    { id: 1, level_id: 4, lat: 33, lon: 75, name: "P1", cameras: 2 },
    { id: 2, level_id: 5, lat: 34, lon: 75, name: "L1", cameras: 0 },
  ]
  assert.deepEqual(nodeCollection(nodes, new Set([4])).features.map((f) => f.properties.name), ["P1"])
  const s = readLayers(store(), "dark")
  assert.equal(levelShown(s, 4), true) // missing = shown
  assert.equal(levelShown({ ...s, levels: { "4": false } }, 4), false)
})

test("bounds pad a single point and are null without points", () => {
  assert.equal(boundsOf([]), null)
  const [w, s, e, n] = boundsOf([{ lat: 33, lon: 75 }])!
  assert.ok(w < 75 && e > 75 && s < 33 && n > 33)
  assert.deepEqual(boundsOf([{ lat: 32, lon: 74 }, { lat: 34.5, lon: 76 }]), [74, 32, 76, 34.5])
})

test("layer choices and view survive bad storage", () => {
  const st = store({ "nvr.map.layers.v2": "{bad", "nvr.map.view": JSON.stringify({ center: ["x", 1], zoom: 3 }) })
  assert.deepEqual(readLayers(st, "dark"), { style: "dark", cameras: true, levels: {}, view3d: true, borders: true, stateNames: true })
  assert.equal(readView(st), null)
  writeLayers(st, { style: "satellite", cameras: false, levels: { "4": false }, view3d: false, borders: false, stateNames: true })
  assert.deepEqual(readLayers(st, "dark"), { style: "satellite", cameras: false, levels: { "4": false }, view3d: false, borders: false, stateNames: true })
})

// ---------------------------------------------------------------- M2: filter, search, URL (docs/MAP_M2_PLAN.md §2.1)
import {
  cameraType, chainOf, choose, countsByPlace, deepest, filterLevels, optionsFor, readUrl, search, within, writeUrl,
} from "../src/features/map/mapFilter.ts"

const LEVELS = [
  { id: 1, name: "Region", depth: 0, has_geo: false }, { id: 2, name: "District", depth: 1, has_geo: false },
  { id: 3, name: "Landmark", depth: 2, has_geo: false }, { id: 4, name: "Pole", depth: 3, has_geo: true },
]
const PLACES = [
  { id: 10, level_id: 1, name: "Kashmir", code: "KA", parent_id: null }, { id: 11, level_id: 1, name: "Jammu", code: "JA", parent_id: null },
  { id: 20, level_id: 2, name: "Anantnag", code: "AN", parent_id: 10 }, { id: 21, level_id: 2, name: "Kathua", code: "KA", parent_id: 11 },
  { id: 30, level_id: 3, name: "PP Sangam", code: "J1", parent_id: 20 }, { id: 31, level_id: 3, name: "Palli", code: "C2", parent_id: 21 },
]

test("cascading filter: options follow the choice above, picking clears below", () => {
  assert.deepEqual(filterLevels(LEVELS).map((l) => l.name), ["Region", "District", "Landmark"])
  const chain = chainOf(30, PLACES, LEVELS)
  assert.deepEqual(chain, [10, 20, 30])
  assert.deepEqual(optionsFor(1, [10, null, null], PLACES, LEVELS).map((p) => p.name), ["Anantnag"])
  assert.deepEqual(optionsFor(2, [11, null, null], PLACES, LEVELS).map((p) => p.name), ["Palli"]) // grandchildren of Jammu
  assert.deepEqual(optionsFor(1, [null, null, null], PLACES, LEVELS).map((p) => p.name), ["Anantnag", "Kathua"])
  assert.deepEqual(choose(chain, 0, 11), [11, null, null])
  assert.equal(deepest(choose(chain, 1, null)), 10)
  assert.equal(deepest([null, null, null]), null)
})

test("within + counts use the ancestors", () => {
  const cams = [{ ancestors: [10, 20, 30, 100] }, { ancestors: [11, 21, 31, 101] }, { ancestors: [10, 20, 30, 100] }]
  const nodes = [{ ancestors: [10, 20, 30] }, { ancestors: [11, 21, 31] }]
  assert.equal(within(cams, 20).length, 2)
  assert.equal(within(cams, null).length, 3)
  assert.deepEqual(countsByPlace(nodes, cams).get(10), { poles: 1, cameras: 2 })
})

test("search ranks exact and prefix first, matches codes, needs 2 letters", () => {
  const cams = [{ id: 1, name: "ka_an_j1_p0130_f_1" }, { id: 2, name: "ja_ka_c2_p0020_a_1" }]
  const nodes = [{ id: 5, name: "P0130", code: "P0130", path: "Kashmir / Anantnag / PP Sangam / P0130" }]
  assert.deepEqual(search("p", cams, nodes, PLACES, () => ""), [])
  const hits = search("p0130", cams, nodes, PLACES, () => "")
  assert.deepEqual(hits.map((h) => `${h.kind}:${h.id}`), ["camera:1", "node:5"])
  assert.deepEqual(search("ka", cams, nodes, PLACES, (id) => (id === 1 ? "Region" : "District")).filter((h) => h.kind === "place").map((h) => h.label),
    ["Kashmir", "Kathua"])
})

test("URL state and camera type", () => {
  const u = readUrl(new URLSearchParams("place=20&camera=7&pole=x"))
  assert.deepEqual(u, { place: 20, camera: 7, pole: null })
  assert.equal(writeUrl(new URLSearchParams("place=20&camera=7"), { camera: null }).toString(), "place=20")
  assert.equal(cameraType("ka_an_j1_p0130_a_2"), "ANPR")
  assert.equal(cameraType("lobby", true), "PTZ")
  assert.equal(cameraType("lobby"), null)
})

// ---------------------------------------------------------------- M2c: first available stream, first view
import { liveStream, otherStream } from "../src/features/map/mapFilter.ts"
import { globeZoom, readLayers as readL } from "../src/features/map/mapData.ts"

test("live plays the first working stream, not the sub stream", () => {
  assert.equal(liveStream([{ profile: "main", status: "RECORDING" }, { profile: "sub", status: "STREAMING" }]), "main")
  assert.equal(liveStream([{ profile: "main", status: "UNASSIGNED" }, { profile: "sub", status: "IDLE" }]), "sub")
  assert.equal(liveStream([{ profile: "main", status: "DISABLED" }]), "main")
  assert.equal(liveStream([]), null)
  assert.equal(otherStream([{ profile: "main" }, { profile: "sub" }], "main"), "sub")
  assert.equal(otherStream([{ profile: "main" }], "main"), null)
})

test("first view: the globe fits the window, fresh visits start satellite + 3D + all layers", () => {
  assert.ok(globeZoom(850) > 1.5 && globeZoom(850) < 2.6)
  assert.ok(globeZoom(400) < globeZoom(850))
  assert.deepEqual(readL(store({}), "satellite"), { style: "satellite", cameras: true, levels: {}, view3d: true, borders: true, stateNames: true })
})

// ---------------------------------------------------------------- M2d P1: measure + cameras along a line
import { alongLine, bearing, compass, formatDistance, metersBetween, readRoute, toSegment, writeRoute } from "../src/features/map/mapRoute.ts"

test("distances and bearings", () => {
  // Lal Chowk -> Dal Gate (Srinagar): 2.32 km great-circle
  const d = metersBetween([74.8093, 34.0700], [74.8306, 34.0811])
  assert.ok(d > 2300 && d < 2335, String(d))
  assert.ok(Math.abs(metersBetween([74, 34], [74, 35]) - 111_195) < 50) // 1° of latitude
  assert.equal(compass(bearing([74, 34], [74, 35])), "N")
  assert.equal(compass(bearing([74, 34], [75, 34])), "E")
  assert.equal(formatDistance(842.4), "842 m")
  assert.equal(formatDistance(2216), "2.22 km")
  assert.equal(formatDistance(15430), "15.4 km")
})

test("point to segment: off the line and how far along", () => {
  const a: [number, number] = [74, 34], b: [number, number] = [74.01, 34] // ~922 m east
  const s = toSegment([74.005, 34.0009], a, b) // ~100 m north of the middle
  assert.ok(Math.abs(s.off - 100) < 2, String(s.off))
  assert.ok(Math.abs(s.along - 461) < 3, String(s.along))
  assert.ok(toSegment([73.99, 34], a, b).off > 900) // before the start: distance to the start point
})

test("cameras along: inside the buffer, ordered along the path, capped", () => {
  const line: [number, number][] = [[74, 34], [74.01, 34], [74.01, 34.01]]
  const cams = [
    { id: 1, lon: 74.0095, lat: 34.008, }, // on leg 2, near its end
    { id: 2, lon: 74.002, lat: 34.0004 }, // ~45 m off leg 1, early
    { id: 3, lon: 74.005, lat: 34.003 }, // ~330 m off: outside 100 m
    { id: 4, lon: 74.0105, lat: 34.002 }, // ~46 m off leg 2
  ]
  assert.deepEqual(alongLine(cams, line, 100).map((a) => a.item.id), [2, 4, 1])
  assert.deepEqual(alongLine(cams, line, 500).map((a) => a.item.id), [2, 3, 4, 1])
  assert.equal(alongLine(cams, line, 500, 2).length, 2)
  assert.deepEqual(alongLine(cams, [[74, 34]], 100), [])
})

test("route link read / write", () => {
  const p = writeRoute(new URLSearchParams("place=3"), { points: [[74.1234567, 34.1], [74.2, 34.2]], buffer: 200 })
  assert.equal(p.get("route"), "74.123457,34.100000;74.200000,34.200000")
  assert.equal(p.get("buffer"), "200")
  assert.deepEqual(readRoute(p), { points: [[74.123457, 34.1], [74.2, 34.2]], buffer: 200 })
  assert.equal(readRoute(new URLSearchParams("route=74,34")), null) // one point is not a line
  assert.equal(readRoute(new URLSearchParams("route=74,34;74,95"))?.points, undefined) // lat 95 dropped -> 1 point
  assert.equal(readRoute(new URLSearchParams("route=74,34;75,35&buffer=7"))?.buffer, 100)
  assert.equal(writeRoute(p, null).toString(), "place=3")
})

// ---------------------------------------------------------------- M2d P2: place search on the map
import { nearestCameras, zoomForKind } from "../src/features/map/mapFilter.ts"

test("place search: zoom by kind, cameras near a place", () => {
  assert.equal(zoomForKind("ADM1"), 7)
  assert.equal(zoomForKind("ADM2"), 9)
  assert.ok(zoomForKind("PPL") > zoomForKind("PPLA2"))
  assert.ok(zoomForKind("PSTP") > zoomForKind("PPL")) // a police post: closest
  const cams = [{ id: 1, lat: 34.0, lon: 74.0 }, { id: 2, lat: 34.009, lon: 74.0 }, { id: 3, lat: 34.05, lon: 74.0 }]
  const r = nearestCameras(cams, 34.0, 74.0)
  assert.deepEqual(r.near.map((n) => n.item.id), [1, 2]) // ~0 m and ~1 km; the 5.6 km one is out
  assert.equal(r.nearest, null)
  const far = nearestCameras(cams, 35.0, 74.0)
  assert.deepEqual([far.near.length, far.nearest?.item.id], [0, 3]) // none within 2 km: the nearest one
  assert.ok(Math.abs((far.nearest?.m ?? 0) - 105_636) < 200)
})

// ---------------------------------------------------------------- M2b B-a: live status
import { mergeStates, pulseColor, PULSE, sinceText, wentOffline } from "../src/features/map/mapActivity.ts"

test("live status: merge, went offline, since text, pulse colours", () => {
  const cam = (id: number, state: "online" | "offline" | "disabled") => ({ id, state }) as never
  const data = { cameras: [cam(1, "online"), cam(2, "online"), cam(3, "disabled")] } as never as Parameters<typeof mergeStates>[0]
  const same = mergeStates(data, { offline: new Set(), disabled: new Set([3]) })
  assert.equal(same, data) // nothing changed: the same object, the map is not rebuilt
  const next = mergeStates(data, { offline: new Set([2]), disabled: new Set() })!
  assert.deepEqual(next.cameras.map((c) => c.state), ["online", "offline", "online"])
  assert.equal(next.cameras[0], data!.cameras[0]) // unchanged cameras kept
  assert.deepEqual(wentOffline(new Map([[1, "online"], [2, "online"]]), next.cameras), [2])
  assert.deepEqual(wentOffline(new Map(), next.cameras), []) // new on the map: no pulse
  const now = Date.parse("2026-12-29T12:00:00Z")
  assert.equal(sinceText("2026-12-29T11:59:30Z", now), "just now")
  assert.equal(sinceText("2026-12-29T11:46:00Z", now), "14 min")
  assert.equal(sinceText("2026-12-29T08:55:00Z", now), "3 h 5 min")
  assert.equal(sinceText("2026-12-26T12:00:00Z", now), "3 days")
  assert.equal(sinceText(null, now), "")
  assert.equal(pulseColor("motion"), PULSE.motion)
  assert.equal(pulseColor("video_loss"), PULSE.offline)
  assert.equal(pulseColor("ANPR"), PULSE.anpr)
  assert.equal(pulseColor("manual"), PULSE.other)
})

// ---------------------------------------------------------------- M2b B-b: deep links
import { linkView, shareLink } from "../src/features/map/mapFilter.ts"

test("deep links: view / style from a link, share link", () => {
  const stored = { view3d: true, style: "satellite", cameras: true }
  const q = (s: string) => new URLSearchParams(s)
  assert.deepEqual(linkView(stored, q("view=2d&style=dark"), ["satellite", "dark"]), { view3d: false, style: "dark", cameras: true })
  assert.deepEqual(linkView(stored, q("view=sideways&style=nope"), ["satellite", "dark"]), stored) // unknown: ignored
  assert.equal(shareLink("http://h:5180", q("camera=12&place=3"), false, "dark"),
    "http://h:5180/map?camera=12&place=3&view=2d&style=dark")
})

test("map code copies and links through the host, so the desktop app can embed it (DESKTOP_MAP_PLAN §3.1)", async () => {
  const fs = await import("node:fs")
  const path = await import("node:path")
  const dir = path.resolve(import.meta.dirname, "../src/features/map")
  for (const f of fs.readdirSync(dir).filter((n: string) => /\.tsx?$/.test(n))) {
    const src = fs.readFileSync(path.join(dir, f), "utf8")
    assert.ok(!src.includes("navigator.clipboard"), `${f}: use host().copy`)
    assert.ok(!src.includes("window.location"), `${f}: use host().origin`)
  }
})
