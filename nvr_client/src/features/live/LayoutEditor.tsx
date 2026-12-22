import { Minus, Plus, RotateCcw, Trash2 } from "lucide-react"
import { useRef, useState } from "react"
import { ConfirmDialog } from "@/components/common"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { cn } from "@/lib/utils"
import {
  cellRect, cssArea, type GridLayout, MAX_CELLS, MAX_NAME, MAX_TILES, mergeRect, resizeGrid, singleCells, splitTile, tileAt,
  type TileRect, validateLayout,
} from "./layouts"

type Cell = [row: number, col: number]

interface Draft {
  id?: string
  name: string
  cols: number
  rows: number
  tiles: TileRect[]
}

const NEW = "__new__"
const fromLayout = (l: GridLayout | null, start?: GridLayout): Draft =>
  l ? { id: l.id, name: l.name, cols: l.cols, rows: l.rows, tiles: l.tiles }
    : start ? { name: "", cols: start.cols, rows: start.rows, tiles: start.tiles }
      : { name: "", cols: 3, rows: 3, tiles: singleCells(3, 3) }

/**
 * Layout editor (docs/CUSTOM_GRID_PLAN.md §2): pick columns and rows, drag over cells to merge them into one tile,
 * click a merged tile to split it. Save as a new layout or over the one being edited.
 */
export function LayoutEditor({ open, onOpenChange, editing, start, custom, viewsUsing, onSave, onDelete }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** the custom layout to edit, or null for a new one */
  editing: GridLayout | null
  /** a new layout starts as a copy of this one (the current layout) */
  start?: GridLayout
  custom: GridLayout[]
  viewsUsing: (layoutId: string) => number
  /** returns an error text, or null when saved */
  onSave: (draft: Omit<GridLayout, "id"> & { id?: string }) => string | null
  onDelete: (id: string) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        {/* remount for every opening: the draft starts fresh */}
        {open && <EditorBody editing={editing} start={start} custom={custom} viewsUsing={viewsUsing} onSave={onSave}
          onDelete={onDelete} onClose={() => onOpenChange(false)} />}
      </DialogContent>
    </Dialog>
  )
}

function EditorBody({ editing, start, custom, viewsUsing, onSave, onDelete, onClose }: {
  editing: GridLayout | null
  start?: GridLayout
  custom: GridLayout[]
  viewsUsing: (layoutId: string) => number
  onSave: (draft: Omit<GridLayout, "id"> & { id?: string }) => string | null
  onDelete: (id: string) => void
  onClose: () => void
}) {
  const [draft, setDraft] = useState<Draft>(() => fromLayout(editing, start))
  const [error, setError] = useState<string | null>(null)
  const [drag, setDrag] = useState<{ from: Cell; to: Cell } | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const gridRef = useRef<HTMLDivElement>(null)
  const problem = validateLayout({ ...draft, name: draft.name || "x" })

  const change = (next: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...next }))
    setError(null)
  }
  const resize = (cols: number, rows: number) => {
    if (cols < 1 || rows < 1 || cols > MAX_CELLS || rows > MAX_CELLS) return
    change({ cols, rows, tiles: resizeGrid(draft.tiles, cols, rows) })
  }
  const cellAt = (e: React.PointerEvent): Cell | null => {
    const box = gridRef.current?.getBoundingClientRect()
    if (!box) return null
    const col = Math.floor(((e.clientX - box.left) / box.width) * draft.cols)
    const row = Math.floor(((e.clientY - box.top) / box.height) * draft.rows)
    return [Math.min(draft.rows - 1, Math.max(0, row)), Math.min(draft.cols - 1, Math.max(0, col))]
  }
  const finish = () => {
    if (!drag) return
    const rect = cellRect(drag.from, drag.to)
    setDrag(null)
    if (rect[2] === 1 && rect[3] === 1) {
      // a click: split the merged tile under it
      const i = tileAt(draft.tiles, rect[0], rect[1])
      if (i >= 0 && (draft.tiles[i][2] > 1 || draft.tiles[i][3] > 1)) change({ tiles: splitTile(draft.tiles, i) })
      return
    }
    change({ tiles: mergeRect(draft.tiles, rect) })
  }
  const save = (asNew: boolean) => {
    const err = onSave({ id: asNew ? undefined : draft.id, name: draft.name, cols: draft.cols, rows: draft.rows, tiles: draft.tiles })
    if (err) setError(err)
    else onClose()
  }
  const selection = drag ? cellRect(drag.from, drag.to) : null
  const used = draft.id ? viewsUsing(draft.id) : 0

  return (
    <>
      <DialogHeader>
        <DialogTitle>{draft.id ? `Edit layout “${editing?.name}”` : "New layout"}</DialogTitle>
        <DialogDescription>Drag over cells to merge them into one tile. Click a merged tile to split it. Up to {MAX_TILES} tiles.</DialogDescription>
      </DialogHeader>

      <div className="grid gap-3 sm:grid-cols-[1fr_auto_auto] sm:items-end">
        <div className="space-y-1.5">
          <Label htmlFor="layout-name">Name</Label>
          <Input id="layout-name" value={draft.name} maxLength={MAX_NAME} placeholder="e.g. Lobby 1 + 5" autoFocus
            onChange={(e) => change({ name: e.target.value })} />
        </div>
        <Stepper label="Columns" value={draft.cols} onChange={(v) => resize(v, draft.rows)} />
        <Stepper label="Rows" value={draft.rows} onChange={(v) => resize(draft.cols, v)} />
      </div>

      {custom.length > 0 && (
        <div className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">Edit</span>
          <Select value={draft.id ?? NEW} onValueChange={(v) => {
            const l = custom.find((c) => c.id === v) ?? null
            setDraft(fromLayout(l, l ? undefined : start))
            setError(null)
          }}>
            <SelectTrigger size="sm" className="w-56"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={NEW}>New layout</SelectItem>
              {custom.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
      )}

      <div
        ref={gridRef}
        data-testid="layout-editor-grid"
        className="relative grid aspect-video w-full touch-none gap-1 rounded-md bg-border/60 p-1 select-none"
        style={{ gridTemplateColumns: `repeat(${draft.cols}, minmax(0, 1fr))`, gridTemplateRows: `repeat(${draft.rows}, minmax(0, 1fr))` }}
        onPointerDown={(e) => {
          const c = cellAt(e)
          if (!c) return
          e.currentTarget.setPointerCapture(e.pointerId)
          setDrag({ from: c, to: c })
        }}
        onPointerMove={(e) => {
          if (!drag) return
          const c = cellAt(e)
          if (c && (c[0] !== drag.to[0] || c[1] !== drag.to[1])) setDrag({ ...drag, to: c })
        }}
        onPointerUp={finish}
        onPointerCancel={() => setDrag(null)}
      >
        {draft.tiles.map((t, i) => (
          <div key={`${t.join("-")}`} style={cssArea(t)}
            className={cn("grid place-items-center rounded bg-video text-sm font-medium text-white/80",
              (t[2] > 1 || t[3] > 1) && "bg-primary/25 ring-1 ring-primary/50")}>
            {i + 1}
          </div>
        ))}
        {selection && (
          <div style={cssArea(selection)} className="pointer-events-none rounded bg-primary/30 ring-2 ring-primary" />
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span className={cn(draft.tiles.length > MAX_TILES && "font-medium text-danger")}>{draft.tiles.length} tiles</span>
        <Button variant="ghost" size="sm" onClick={() => change({ tiles: singleCells(draft.cols, draft.rows) })}>
          <RotateCcw className="size-3.5" /> Split all
        </Button>
        {(error ?? (draft.name.trim() ? problem : null)) && (
          <span className="font-medium text-danger" role="alert">{error ?? problem}</span>
        )}
      </div>

      <DialogFooter className="gap-2 sm:justify-between">
        <div>
          {draft.id && (
            <Button variant="ghost" className="text-danger" onClick={() => setConfirmDelete(true)}>
              <Trash2 className="size-4" /> Delete
            </Button>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          {draft.id && <Button variant="outline" disabled={!!problem || !draft.name.trim()} onClick={() => save(true)}>Save as new</Button>}
          <Button disabled={!!problem || !draft.name.trim()} onClick={() => save(false)} data-testid="layout-save">Save</Button>
        </div>
      </DialogFooter>

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={`Delete layout “${editing?.name ?? draft.name}”?`}
        description={used
          ? `${used} saved ${used === 1 ? "view uses" : "views use"} this layout. ${used === 1 ? "It" : "They"} will open as 4 × 4.`
          : "This cannot be undone."}
        confirmLabel="Delete"
        destructive
        onConfirm={() => {
          onDelete(draft.id!)
          onClose()
        }}
      />
    </>
  )
}

function Stepper({ label, value, onChange }: { label: string; value: number; onChange: (v: number) => void }) {
  return (
    <div className="space-y-1.5">
      <Label>{label}</Label>
      <div className="flex items-center gap-1">
        <Button variant="outline" size="icon-sm" aria-label={`Fewer ${label.toLowerCase()}`} disabled={value <= 1}
          onClick={() => onChange(value - 1)}><Minus /></Button>
        <span className="w-6 text-center text-sm tabular-nums">{value}</span>
        <Button variant="outline" size="icon-sm" aria-label={`More ${label.toLowerCase()}`} disabled={value >= MAX_CELLS}
          onClick={() => onChange(value + 1)}><Plus /></Button>
      </div>
    </div>
  )
}
