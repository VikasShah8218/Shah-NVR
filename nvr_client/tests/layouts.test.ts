import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { test } from "node:test"
import {
  BUILTIN_LAYOUTS, cellRect, cssArea, findLayout, isBigTile, mergeRect, migrateLayoutId, resizeGrid, singleCells, splitTile,
  tileAt, tileCount, tileRects, type TileRect, validateLayout,
} from "../src/features/live/layouts.ts"
import {
  addView, type KeyValueStorage, migrateState, readLayouts, readViews, removeView, renameView, stateFromView, updateView,
  upsertLayout, viewsUsingLayout, writeLayouts, writeViews, MAX_VIEWS,
} from "../src/features/live/liveStore.ts"

const byId = (id: string) => BUILTIN_LAYOUTS.find((l) => l.id === id)!

test("built-in layouts equal the shared JSON file (the desktop app checks the same file)", () => {
  const json = JSON.parse(readFileSync(new URL("../src/features/live/layouts.builtin.json", import.meta.url), "utf8"))
  assert.deepEqual(BUILTIN_LAYOUTS, json)
})

test("every built-in layout is valid and in reading order", () => {
  for (const l of BUILTIN_LAYOUTS) {
    assert.equal(validateLayout(l), null, l.id)
    const sorted = [...l.tiles].sort((a, b) => a[0] - b[0] || a[1] - b[1])
    assert.deepEqual(l.tiles, sorted, l.id)
  }
  assert.deepEqual(BUILTIN_LAYOUTS.map(tileCount), [1, 4, 9, 16, 6, 8, 10, 13, 3, 6])
})

test("validateLayout refuses broken layouts", () => {
  const base = { name: "x", cols: 2, rows: 1 }
  assert.match(validateLayout({ ...base, tiles: [[0, 0, 1, 2], [0, 1, 1, 1]] })!, /overlap/)
  assert.match(validateLayout({ ...base, tiles: [[0, 0, 1, 1]] })!, /gap/)
  assert.match(validateLayout({ ...base, tiles: [[0, 0, 1, 1], [0, 1, 1, 2]] })!, /outside/)
  assert.match(validateLayout({ ...base, name: "  ", tiles: [[0, 0, 1, 2]] })!, /name/)
  assert.match(validateLayout({ ...base, name: "n".repeat(41), tiles: [[0, 0, 1, 2]] })!, /40/)
  assert.match(validateLayout({ name: "x", cols: 7, rows: 1, tiles: singleCells(7, 1) })!, /1 to 6/)
  assert.match(validateLayout({ name: "x", cols: 5, rows: 4, tiles: singleCells(5, 4) })!, /at most 16/)
  assert.equal(validateLayout({ name: "x", cols: 4, rows: 4, tiles: singleCells(4, 4) }), null)
})

test("big tiles (main stream) are larger than a quarter of the grid", () => {
  assert.equal(isBigTile(byId("1"), 0), true)
  assert.equal(isBigTile(byId("2x2"), 0), false)
  assert.equal(isBigTile(byId("1+5"), 0), true)
  assert.equal(isBigTile(byId("1+5"), 1), false)
  assert.equal(isBigTile(byId("1+7"), 0), true)
  assert.equal(isBigTile(byId("2+8"), 0), false) // same size as a 2×2 tile
  assert.equal(isBigTile(byId("3c"), 2), true)
  assert.equal(isBigTile(byId("1+5"), 99), false)
})

test("cssArea and tileRects", () => {
  assert.deepEqual(cssArea([1, 2, 2, 1]), { gridRow: "2 / span 2", gridColumn: "3 / span 1" })
  assert.deepEqual(tileRects(byId("1+5"))[0], { x: 0, y: 0, w: 2 / 3, h: 2 / 3 })
  assert.deepEqual(tileRects(byId("2c+4"))[1], { x: 0.25, y: 0, w: 0.25, h: 1 })
})

test("old numeric layouts are migrated; unknown ids fall back", () => {
  assert.equal(migrateLayoutId(1), "1")
  assert.equal(migrateLayoutId(4), "2x2")
  assert.equal(migrateLayoutId(9), "3x3")
  assert.equal(migrateLayoutId(16), "4x4")
  assert.equal(migrateLayoutId(5), "2x2")
  assert.equal(findLayout(9, []).id, "3x3")
  assert.equal(findLayout("c-gone", [], "4x4").id, "4x4")
  const state = migrateState({ layout: 9, tiles: [3, null, 5], page: 2, scope: { groupId: 4, name: "Gate" } }, "2x2")
  assert.equal(state.layoutId, "3x3")
  assert.equal(state.tiles.length, 16)
  assert.deepEqual(state.tiles.slice(0, 3), [3, null, 5])
  assert.equal(state.page, 2)
  assert.deepEqual(state.scope, { groupId: 4, name: "Gate" })
  assert.equal(migrateState(null, "1").layoutId, "1")
  assert.equal(migrateState({ scope: { name: "bad" } }, "1").scope, undefined)
})

test("editor: merge a rectangle, split it again, resize the grid", () => {
  let tiles: TileRect[] = singleCells(3, 3)
  tiles = mergeRect(tiles, cellRect([1, 1], [0, 0]))
  assert.equal(tiles.length, 6)
  assert.deepEqual(tiles, byId("1+5").tiles)
  assert.equal(tileAt(tiles, 1, 1), 0)
  // merging across the big tile splits what is left of it into single cells
  const cut = mergeRect(tiles, cellRect([1, 1], [1, 2]))
  assert.equal(validateLayout({ name: "x", cols: 3, rows: 3, tiles: cut }), null)
  assert.equal(cut.length, 8)
  assert.deepEqual(splitTile(tiles, 0), singleCells(3, 3))
  const smaller = resizeGrid(tiles, 2, 2)
  assert.deepEqual(smaller, [[0, 0, 2, 2]])
  const bigger = resizeGrid(tiles, 4, 3)
  assert.equal(validateLayout({ name: "x", cols: 4, rows: 3, tiles: bigger }), null)
})

class MemoryStorage implements KeyValueStorage {
  data = new Map<string, string>()
  getItem(k: string) { return this.data.get(k) ?? null }
  setItem(k: string, v: string) { this.data.set(k, v) }
}

test("custom layouts: add, rename clash, update, limits, broken storage", () => {
  const added = upsertLayout([], { name: "Lobby", cols: 2, rows: 1, tiles: [[0, 0, 1, 2]] })
  assert.ok("list" in added)
  assert.match(added.id, /^c-[0-9a-f]{8}$/)
  const clash = upsertLayout(added.list, { name: "lobby", cols: 1, rows: 1, tiles: [[0, 0, 1, 1]] })
  assert.ok("error" in clash && /already exists/.test(clash.error))
  const updated = upsertLayout(added.list, { id: added.id, name: "Lobby", cols: 2, rows: 1, tiles: [[0, 1, 1, 1], [0, 0, 1, 1]] })
  assert.ok("list" in updated)
  assert.deepEqual(updated.list[0].tiles, [[0, 0, 1, 1], [0, 1, 1, 1]]) // sorted
  const bad = upsertLayout([], { name: "Gap", cols: 2, rows: 1, tiles: [[0, 0, 1, 1]] })
  assert.ok("error" in bad)

  const s = new MemoryStorage()
  writeLayouts(s, "u1", updated.list)
  assert.deepEqual(readLayouts(s, "u1"), updated.list)
  assert.deepEqual(readLayouts(s, "u2"), []) // per user
  s.setItem("shah-nvr.live.layouts.u1", "{broken")
  assert.deepEqual(readLayouts(s, "u1"), [])
  s.setItem("shah-nvr.live.layouts.u1", JSON.stringify([{ id: "c-1", name: "x", cols: 2, rows: 1, tiles: [[0, 0, 1, 1]] }]))
  assert.deepEqual(readLayouts(s, "u1"), []) // invalid layouts are dropped
})

test("views: save, update, rename, delete, open, limits", () => {
  const state = { layoutId: "1+5", tiles: [7, 8, ...Array(14).fill(null)], scope: { groupId: 2, name: "Gate" } }
  const a = addView([], "Main gate", state)
  assert.ok("list" in a)
  assert.match(a.id, /^v-[0-9a-f]{8}$/)
  assert.ok("error" in addView(a.list, " main GATE ", state))
  assert.ok("error" in addView(a.list, "", state))
  const opened = stateFromView(a.list[0])
  assert.deepEqual(opened, { layoutId: "1+5", tiles: state.tiles, scope: state.scope, viewId: a.id })

  const changed = updateView(a.list, a.id, { layoutId: "2x2", tiles: [1, 2, 3, 4] })
  assert.equal(changed[0].layoutId, "2x2")
  assert.equal(changed[0].scope, null)
  assert.equal(changed[0].tiles.length, 16)
  const renamed = renameView(changed, a.id, "Gate 2")
  assert.ok("list" in renamed && renamed.list[0].name === "Gate 2")
  assert.equal(viewsUsingLayout(changed, "2x2"), 1)
  assert.deepEqual(removeView(changed, a.id), [])

  let many: ReturnType<typeof readViews> = []
  for (let i = 0; i < MAX_VIEWS; i++) {
    const r = addView(many, `v${i}`, state)
    assert.ok("list" in r)
    many = r.list
  }
  assert.ok("error" in addView(many, "one more", state))

  const s = new MemoryStorage()
  writeViews(s, null, a.list)
  assert.deepEqual(readViews(s, null), a.list)
  s.setItem("shah-nvr.live.views", "[1, {\"id\": 5}]")
  assert.deepEqual(readViews(s, null), [])
})
