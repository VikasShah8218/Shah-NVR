import { Check, ChevronDown, LayoutGrid, Pencil, Plus } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { cn } from "@/lib/utils"
import { BUILTIN_LAYOUTS, cssArea, type GridLayout } from "./layouts"

/** Small picture of a layout: its tiles as boxes. */
export function LayoutThumb({ layout, className }: { layout: Pick<GridLayout, "cols" | "rows" | "tiles">; className?: string }) {
  return (
    <span
      aria-hidden
      className={cn("grid aspect-video w-8 shrink-0 gap-px rounded-[3px] bg-border p-px", className)}
      style={{ gridTemplateColumns: `repeat(${layout.cols}, minmax(0, 1fr))`, gridTemplateRows: `repeat(${layout.rows}, minmax(0, 1fr))` }}
    >
      {layout.tiles.map((t, i) => <span key={i} className="rounded-[1px] bg-muted-foreground/45" style={cssArea(t)} />)}
    </span>
  )
}

/** Layout dropdown: ready-made layouts, the user's own layouts, and the editor. */
export function LayoutPicker({ current, custom, compact, onPick, onNew, onEdit }: {
  current: GridLayout
  custom: GridLayout[]
  /** phones: only 1 and 2 × 2, no editor */
  compact?: boolean
  onPick: (id: string) => void
  onNew: () => void
  onEdit: (layout: GridLayout) => void
}) {
  const builtins = compact ? BUILTIN_LAYOUTS.filter((l) => l.id === "1" || l.id === "2x2") : BUILTIN_LAYOUTS
  const item = (l: GridLayout) => (
    <DropdownMenuItem key={l.id} onClick={() => onPick(l.id)} data-testid={`layout-${l.id}`}>
      <LayoutThumb layout={l} />
      <span className="min-w-0 flex-1 truncate">{l.name}</span>
      <span className="text-[11px] text-muted-foreground tabular-nums">{l.tiles.length}</span>
      <Check className={cn("size-3.5", l.id === current.id ? "opacity-100" : "opacity-0")} />
    </DropdownMenuItem>
  )
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm" className="gap-2" title="Grid layout" data-testid="layout-picker">
          <LayoutThumb layout={current} className="w-6" />
          <span className="max-w-32 truncate">{current.name}</span>
          <ChevronDown className="size-3.5 opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-[70dvh] w-60 overflow-y-auto">
        <DropdownMenuLabel className="text-xs">Layouts</DropdownMenuLabel>
        {builtins.map(item)}
        {!compact && (
          <>
            {custom.length > 0 && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuLabel className="text-xs">My layouts</DropdownMenuLabel>
                {custom.map(item)}
              </>
            )}
            <DropdownMenuSeparator />
            {current.custom && (
              <DropdownMenuItem onClick={() => onEdit(current)}>
                <Pencil className="size-4" /> Edit “{current.name}”…
              </DropdownMenuItem>
            )}
            <DropdownMenuItem onClick={onNew} data-testid="layout-new">
              {custom.length ? <LayoutGrid className="size-4" /> : <Plus className="size-4" />} Custom layouts…
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
