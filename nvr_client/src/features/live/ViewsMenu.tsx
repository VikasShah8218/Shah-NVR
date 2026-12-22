import { Bookmark, Check, ChevronDown, Pencil, Repeat, Save, SquareArrowOutUpRight, Trash2, Upload } from "lucide-react"
import { useState } from "react"
import { ConfirmDialog } from "@/components/common"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuSub,
  DropdownMenuSubContent, DropdownMenuSubTrigger, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Switch } from "@/components/ui/switch"
import { cn } from "@/lib/utils"
import { type GridLayout, MAX_NAME } from "./layouts"
import { LayoutThumb } from "./LayoutPicker"
import type { SavedView } from "./liveStore"

/**
 * Saved views (layout + the camera in each tile + played group / location): pick one and the whole grid switches.
 * Opening a view never changes it; "Update" writes the current grid into it.
 */
export function ViewsMenu({ views, currentId, tourRunning, layoutOf, onOpen, onOpenNew, onSave, onUpdate, onRename, onDelete }: {
  views: SavedView[]
  /** the view last opened (null after the user picked another layout) */
  currentId: string | null
  /** a camera tour runs: saving offers to include it */
  tourRunning: boolean
  layoutOf: (view: SavedView) => GridLayout
  onOpen: (view: SavedView) => void
  /** open the view in a new pop-out Live window (missing = not possible now) */
  onOpenNew?: (view: SavedView) => void
  /** these return an error text, or null when done */
  onSave: (name: string, includeTour: boolean) => string | null
  onUpdate: (view: SavedView) => void
  onRename: (view: SavedView, name: string) => string | null
  onDelete: (view: SavedView) => void
}) {
  const current = views.find((v) => v.id === currentId) ?? null
  const [naming, setNaming] = useState<{ mode: "save" } | { mode: "rename"; view: SavedView } | null>(null)
  const [deleting, setDeleting] = useState<SavedView | null>(null)

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size="sm" className="gap-1.5" title="Saved views" data-testid="views-menu">
            <Bookmark className="size-4" />
            <span className="max-w-36 truncate">{current ? current.name : "Views"}</span>
            <ChevronDown className="size-3.5 opacity-60" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="max-h-[70dvh] w-64 overflow-y-auto">
          <DropdownMenuLabel className="text-xs">Saved views</DropdownMenuLabel>
          {views.length === 0 && (
            <div className="px-2 pb-1.5 text-xs text-muted-foreground">None yet. Arrange the grid, then save it as a view.</div>
          )}
          {views.map((v) => (
            <DropdownMenuItem key={v.id} onClick={() => onOpen(v)}>
              <LayoutThumb layout={layoutOf(v)} />
              <span className="min-w-0 flex-1 truncate">{v.name}</span>
              {v.tour && <span title="Starts a camera tour"><Repeat className="size-3.5 text-primary" aria-label="with a tour" /></span>}
              <Check className={cn("size-3.5", v.id === currentId ? "opacity-100" : "opacity-0")} />
            </DropdownMenuItem>
          ))}
          {onOpenNew && views.length > 0 && (
            <DropdownMenuSub>
              <DropdownMenuSubTrigger data-testid="view-open-new">
                <SquareArrowOutUpRight className="size-4" /> Open in new window
              </DropdownMenuSubTrigger>
              <DropdownMenuSubContent className="max-h-[60dvh] w-56 overflow-y-auto">
                {views.map((v) => (
                  <DropdownMenuItem key={v.id} onClick={() => onOpenNew(v)}>
                    <LayoutThumb layout={layoutOf(v)} />
                    <span className="min-w-0 flex-1 truncate">{v.name}</span>
                    {v.tour && <Repeat className="size-3.5 text-primary" aria-label="with a tour" />}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuSubContent>
            </DropdownMenuSub>
          )}
          <DropdownMenuSeparator />
          <DropdownMenuItem onClick={() => setNaming({ mode: "save" })} data-testid="view-save">
            <Save className="size-4" /> Save as new view…
          </DropdownMenuItem>
          {current && (
            <>
              <DropdownMenuItem onClick={() => onUpdate(current)}>
                <Upload className="size-4" /> Update “{current.name}”
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => setNaming({ mode: "rename", view: current })}>
                <Pencil className="size-4" /> Rename “{current.name}”…
              </DropdownMenuItem>
              <DropdownMenuItem className="text-danger" onClick={() => setDeleting(current)}>
                <Trash2 className="size-4" /> Delete “{current.name}”…
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      <NameDialog
        open={naming != null}
        onOpenChange={(o) => !o && setNaming(null)}
        title={naming?.mode === "rename" ? "Rename view" : "Save view"}
        description={naming?.mode === "rename" ? undefined : "Saves the layout, the camera in each tile and the played group or location."}
        initial={naming?.mode === "rename" ? naming.view.name : ""}
        offerTour={naming?.mode === "save" && tourRunning}
        onSubmit={(name, includeTour) => (naming?.mode === "rename" ? onRename(naming.view, name) : onSave(name, includeTour))}
      />
      <ConfirmDialog
        open={deleting != null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete view “${deleting?.name ?? ""}”?`}
        description="The grid on screen stays as it is."
        confirmLabel="Delete"
        destructive
        onConfirm={() => {
          if (deleting) onDelete(deleting)
          setDeleting(null)
        }}
      />
    </>
  )
}

function NameDialog({ open, onOpenChange, title, description, initial, offerTour, onSubmit }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description?: string
  initial: string
  offerTour: boolean
  onSubmit: (name: string, includeTour: boolean) => string | null
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-sm">
        {open && <NameForm title={title} description={description} initial={initial} offerTour={offerTour} onSubmit={onSubmit}
          onDone={() => onOpenChange(false)} />}
      </DialogContent>
    </Dialog>
  )
}

function NameForm({ title, description, initial, offerTour, onSubmit, onDone }: {
  title: string
  description?: string
  initial: string
  offerTour: boolean
  onSubmit: (name: string, includeTour: boolean) => string | null
  onDone: () => void
}) {
  const [name, setName] = useState(initial)
  const [includeTour, setIncludeTour] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    const err = onSubmit(name, offerTour && includeTour)
    if (err) setError(err)
    else onDone()
  }
  return (
    <form onSubmit={submit} className="grid gap-4">
      <DialogHeader>
        <DialogTitle>{title}</DialogTitle>
        {description && <DialogDescription>{description}</DialogDescription>}
      </DialogHeader>
      <div className="space-y-1.5">
        <Input value={name} maxLength={MAX_NAME} autoFocus placeholder="e.g. Main gate" aria-label="View name"
          onChange={(e) => { setName(e.target.value); setError(null) }} />
        {error && <p className="text-xs font-medium text-danger" role="alert">{error}</p>}
      </div>
      {offerTour && (
        <label className="flex items-center justify-between gap-3 text-sm">
          <span>Include the running tour<span className="block text-xs text-muted-foreground">Opening the view starts it</span></span>
          <Switch checked={includeTour} onCheckedChange={setIncludeTour} data-testid="view-include-tour" />
        </label>
      )}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onDone}>Cancel</Button>
        <Button type="submit" disabled={!name.trim()}>Save</Button>
      </DialogFooter>
    </form>
  )
}
