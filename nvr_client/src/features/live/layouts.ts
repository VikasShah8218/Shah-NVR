/**
 * Live grid layouts (docs/CUSTOM_GRID_PLAN.md §3). Pure module: no React, no browser APIs (unit-tested with node).
 *
 * A layout is a grid of `cols` × `rows` cells; each tile covers a rectangle of cells: [row, col, rowSpan, colSpan].
 * Tiles are in reading order (top-left first). The built-in list is the same as `layouts.builtin.json` (a test checks
 * it; the desktop app checks its own copy against that file too).
 */

export type TileRect = [row: number, col: number, rowSpan: number, colSpan: number]

export interface GridLayout {
  id: string
  name: string
  cols: number
  rows: number
  tiles: TileRect[]
  /** made by the user (editable / deletable) */
  custom?: boolean
}

export const MAX_TILES = 16
export const MAX_CELLS = 6
export const MAX_CUSTOM_LAYOUTS = 50
export const MAX_NAME = 40
export const DEFAULT_LAYOUT_ID = "2x2"
/** a view whose layout is gone opens with this one (16 tiles holds any view) */
export const FALLBACK_LAYOUT_ID = "4x4"

const square = (n: number): TileRect[] =>
  Array.from({ length: n * n }, (_, i): TileRect => [Math.floor(i / n), i % n, 1, 1])

export const BUILTIN_LAYOUTS: GridLayout[] = [
  { id: "1", name: "1", cols: 1, rows: 1, tiles: square(1) },
  { id: "2x2", name: "2 × 2", cols: 2, rows: 2, tiles: square(2) },
  { id: "3x3", name: "3 × 3", cols: 3, rows: 3, tiles: square(3) },
  { id: "4x4", name: "4 × 4", cols: 4, rows: 4, tiles: square(4) },
  { id: "1+5", name: "1 + 5", cols: 3, rows: 3, tiles: [[0, 0, 2, 2], [0, 2, 1, 1], [1, 2, 1, 1], [2, 0, 1, 1], [2, 1, 1, 1], [2, 2, 1, 1]] },
  {
    id: "1+7", name: "1 + 7", cols: 4, rows: 4,
    tiles: [[0, 0, 3, 3], [0, 3, 1, 1], [1, 3, 1, 1], [2, 3, 1, 1], [3, 0, 1, 1], [3, 1, 1, 1], [3, 2, 1, 1], [3, 3, 1, 1]],
  },
  {
    id: "2+8", name: "2 + 8", cols: 4, rows: 4,
    tiles: [[0, 0, 2, 2], [0, 2, 2, 2], [2, 0, 1, 1], [2, 1, 1, 1], [2, 2, 1, 1], [2, 3, 1, 1], [3, 0, 1, 1], [3, 1, 1, 1], [3, 2, 1, 1], [3, 3, 1, 1]],
  },
  {
    id: "1+12", name: "1 + 12", cols: 4, rows: 4,
    tiles: [[0, 0, 1, 1], [0, 1, 1, 1], [0, 2, 1, 1], [0, 3, 1, 1], [1, 0, 1, 1], [1, 1, 2, 2], [1, 3, 1, 1], [2, 0, 1, 1], [2, 3, 1, 1],
      [3, 0, 1, 1], [3, 1, 1, 1], [3, 2, 1, 1], [3, 3, 1, 1]],
  },
  { id: "3c", name: "3 corridor", cols: 3, rows: 1, tiles: [[0, 0, 1, 1], [0, 1, 1, 1], [0, 2, 1, 1]] },
  { id: "2c+4", name: "2 corridor + 4", cols: 4, rows: 2, tiles: [[0, 0, 2, 1], [0, 1, 2, 1], [0, 2, 1, 1], [0, 3, 1, 1], [1, 2, 1, 1], [1, 3, 1, 1]] },
]

/** Old saved grids stored the tile count (1 / 4 / 9 / 16). */
const OLD_LAYOUTS: Record<number, string> = { 1: "1", 4: "2x2", 9: "3x3", 16: "4x4" }

export const tileCount = (layout: GridLayout) => layout.tiles.length

/** Big tiles play the main stream: a tile larger than a quarter of the grid (2×2 tiles are not big). */
export function isBigTile(layout: GridLayout, index: number): boolean {
  const t = layout.tiles[index]
  if (!t) return false
  return (t[2] * t[3]) / (layout.cols * layout.rows) > 0.25
}

/** CSS grid placement of one tile (1-based lines). */
export function cssArea(t: TileRect): { gridRow: string; gridColumn: string } {
  return { gridRow: `${t[0] + 1} / span ${t[2]}`, gridColumn: `${t[1] + 1} / span ${t[3]}` }
}

/** Tile position as fractions of the grid (0..1). */
export function tileRects(layout: GridLayout): { x: number; y: number; w: number; h: number }[] {
  return layout.tiles.map(([r, c, rs, cs]) => ({ x: c / layout.cols, y: r / layout.rows, w: cs / layout.cols, h: rs / layout.rows }))
}

const byReadingOrder = (a: TileRect, b: TileRect) => a[0] - b[0] || a[1] - b[1]
export const sortTiles = (tiles: TileRect[]): TileRect[] => [...tiles].sort(byReadingOrder)

/** Why a layout is not valid, or null when it is. Checks: size, tile count, inside the grid, no overlap, no gap. */
export function validateLayout(l: Pick<GridLayout, "name" | "cols" | "rows" | "tiles">): string | null {
  const name = (l.name ?? "").trim()
  if (!name) return "Give the layout a name."
  if (name.length > MAX_NAME) return `The name can be at most ${MAX_NAME} characters.`
  const ok = (n: unknown, max: number) => Number.isInteger(n) && (n as number) >= 1 && (n as number) <= max
  if (!ok(l.cols, MAX_CELLS) || !ok(l.rows, MAX_CELLS)) return `Columns and rows must be 1 to ${MAX_CELLS}.`
  if (!Array.isArray(l.tiles) || l.tiles.length < 1) return "The layout has no tiles."
  if (l.tiles.length > MAX_TILES) return `A layout can have at most ${MAX_TILES} tiles (this one has ${l.tiles.length}).`
  const cells = Array.from({ length: l.rows }, () => Array<number>(l.cols).fill(0))
  for (const t of l.tiles) {
    if (!Array.isArray(t) || t.length !== 4 || !t.every((v) => Number.isInteger(v))) return "A tile is broken."
    const [r, c, rs, cs] = t
    if (r < 0 || c < 0 || rs < 1 || cs < 1 || r + rs > l.rows || c + cs > l.cols) return "A tile is outside the grid."
    for (let y = r; y < r + rs; y++) for (let x = c; x < c + cs; x++) {
      if (cells[y][x]) return "Two tiles overlap."
      cells[y][x] = 1
    }
  }
  if (cells.some((row) => row.some((v) => !v))) return "Every cell must belong to a tile (there is a gap)."
  return null
}

/** Built-ins first, then the user's own layouts. */
export const allLayouts = (custom: GridLayout[]): GridLayout[] => [...BUILTIN_LAYOUTS, ...custom.map((l) => ({ ...l, custom: true }))]

/** The layout for an id (old numeric layouts mapped); unknown ids fall back to `fallback`. */
export function findLayout(id: string | number | undefined | null, custom: GridLayout[], fallback = DEFAULT_LAYOUT_ID): GridLayout {
  const key = typeof id === "number" ? OLD_LAYOUTS[id] : id
  const all = allLayouts(custom)
  return all.find((l) => l.id === key) ?? all.find((l) => l.id === fallback) ?? BUILTIN_LAYOUTS[1]
}

/** The stored id for an old numeric layout (1 / 4 / 9 / 16), or the id itself. */
export function migrateLayoutId(id: unknown): string {
  if (typeof id === "number") return OLD_LAYOUTS[id] ?? DEFAULT_LAYOUT_ID
  return typeof id === "string" && id ? id : DEFAULT_LAYOUT_ID
}

export const newId = (prefix: "c" | "v") =>
  `${prefix}-${Array.from({ length: 8 }, () => Math.floor(Math.random() * 16).toString(16)).join("")}`

// ---------------------------------------------------------------- layout editor model (merge / split)

/** Split every tile of a layout into single cells (the editor's "start over"). */
export const singleCells = (cols: number, rows: number): TileRect[] =>
  Array.from({ length: cols * rows }, (_, i): TileRect => [Math.floor(i / cols), i % cols, 1, 1])

/** The rectangle spanned by two cells (drag from a to b). */
export function cellRect(a: [number, number], b: [number, number]): TileRect {
  const r = Math.min(a[0], b[0]), c = Math.min(a[1], b[1])
  return [r, c, Math.abs(a[0] - b[0]) + 1, Math.abs(a[1] - b[1]) + 1]
}

const covers = (t: TileRect, r: number, c: number) => r >= t[0] && r < t[0] + t[2] && c >= t[1] && c < t[1] + t[3]
const intersects = (a: TileRect, b: TileRect) =>
  a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3]

/** The index of the tile covering a cell, or -1. */
export const tileAt = (tiles: TileRect[], r: number, c: number) => tiles.findIndex((t) => covers(t, r, c))

/**
 * Merge a rectangle into one tile. Tiles touching it are split into single cells first, so the result never overlaps;
 * a merge that would cut a bigger tile in half therefore splits that tile.
 */
export function mergeRect(tiles: TileRect[], rect: TileRect): TileRect[] {
  const out: TileRect[] = []
  for (const t of tiles) {
    if (!intersects(t, rect)) {
      out.push(t)
      continue
    }
    for (let y = t[0]; y < t[0] + t[2]; y++) for (let x = t[1]; x < t[1] + t[3]; x++) {
      if (!covers(rect, y, x)) out.push([y, x, 1, 1])
    }
  }
  out.push(rect)
  return sortTiles(out)
}

/** Split one tile back into single cells. */
export function splitTile(tiles: TileRect[], index: number): TileRect[] {
  const t = tiles[index]
  if (!t) return tiles
  const out = tiles.filter((_, i) => i !== index)
  for (let y = t[0]; y < t[0] + t[2]; y++) for (let x = t[1]; x < t[1] + t[3]; x++) out.push([y, x, 1, 1])
  return sortTiles(out)
}

/** Change the grid size: tiles that no longer fit are cut to single cells inside the new grid. */
export function resizeGrid(tiles: TileRect[], cols: number, rows: number): TileRect[] {
  const out: TileRect[] = []
  for (const t of tiles) {
    if (t[0] + t[2] <= rows && t[1] + t[3] <= cols) out.push(t)
    else for (let y = t[0]; y < Math.min(rows, t[0] + t[2]); y++) for (let x = t[1]; x < Math.min(cols, t[1] + t[3]); x++) out.push([y, x, 1, 1])
  }
  for (let y = 0; y < rows; y++) for (let x = 0; x < cols; x++) if (tileAt(out, y, x) < 0) out.push([y, x, 1, 1])
  return sortTiles(out)
}
