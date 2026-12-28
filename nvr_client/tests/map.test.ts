import assert from "node:assert/strict"
import { test } from "node:test"
import {
  boundsOf, groupByPoint, health, type KeyValueStorage, levelShown, nodeCollection, parseIds, readLayers, readView, writeLayers,
} from "../src/features/map/mapData.ts"

// docs/ESSI-Service-doc/70_MAP_PLAN.md §4.4: cameras on one point become one feature with a count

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
  const st = store({ "nvr.map.layers": "{bad", "nvr.map.view": JSON.stringify({ center: ["x", 1], zoom: 3 }) })
  assert.deepEqual(readLayers(st, "dark"), { style: "dark", cameras: true, levels: {} })
  assert.equal(readView(st), null)
  writeLayers(st, { style: "satellite", cameras: false, levels: { "4": false } })
  assert.deepEqual(readLayers(st, "dark"), { style: "satellite", cameras: false, levels: { "4": false } })
})
