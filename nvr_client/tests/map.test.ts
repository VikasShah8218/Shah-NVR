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
  assert.deepEqual(readLayers(st, "dark"), { style: "dark", cameras: true, levels: {}, view3d: true })
  assert.equal(readView(st), null)
  writeLayers(st, { style: "satellite", cameras: false, levels: { "4": false }, view3d: false })
  assert.deepEqual(readLayers(st, "dark"), { style: "satellite", cameras: false, levels: { "4": false }, view3d: false })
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
  assert.deepEqual(readL(store({}), "satellite"), { style: "satellite", cameras: true, levels: {}, view3d: true })
})
