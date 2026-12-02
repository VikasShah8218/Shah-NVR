import { ChevronsUpDown, Inbox, Loader2, MapPin, Search } from "lucide-react"
import { useState } from "react"
import { useHierarchySchema, useLocation, useLocationSearch } from "@/api/queries"
import type { LocationNode } from "@/api/types"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { LocationTree } from "@/features/hierarchy/LocationTree"
import { useTreeExpanded } from "@/features/groups/useTreeExpanded"
import { useDebounced } from "@/lib/usePaged"
import { cn } from "@/lib/utils"

/** Location select (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md): a lazy tree plus server-side search by name or
 *  code, optionally on one level ("District", "Pole"...). Any level can be picked. `noneLabel` adds a null choice. */
export function LocationPicker({
  value,
  onChange,
  noneLabel,
  placeholder = "Select location",
  className,
}: {
  value: number | null
  onChange: (nodeId: number | null, node?: LocationNode) => void
  noneLabel?: string
  placeholder?: string
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState("")
  const [level, setLevel] = useState<string>("")
  const query = useDebounced(search)
  const expanded = useTreeExpanded(null)
  const schema = useHierarchySchema()
  const current = useLocation(value)
  const found = useLocationSearch(query, level || undefined)
  const label = value == null ? noneLabel : current.data?.path_label ?? `Location #${value}`
  const levels = schema.data?.levels ?? []
  const searching = query !== "" || level !== ""

  const pick = (id: number | null, n?: LocationNode) => {
    onChange(id, n)
    setOpen(false)
    setSearch("")
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="outline" role="combobox" aria-expanded={open} className={cn("justify-between font-normal", className)}>
          <span className={cn("flex min-w-0 items-center gap-2", !label && "text-muted-foreground")}>
            {value != null && <MapPin className="size-4 shrink-0 text-primary/80" />}
            <span className="truncate">{label ?? placeholder}</span>
          </span>
          <ChevronsUpDown className="size-4 opacity-50" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-96 max-w-[calc(100vw-2rem)] p-2">
        {levels.length === 0 ? (
          <div className="p-3 text-sm text-muted-foreground">
            No location hierarchy yet. Set it up on the <b>Locations</b> page.
          </div>
        ) : (
          <>
            <div className="mb-2 flex gap-2">
              <div className="relative flex-1">
                <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
                <Input autoFocus className="pl-8" placeholder="Search name or code" value={search}
                  onChange={(e) => setSearch(e.target.value)} />
              </div>
              <select aria-label="Level" value={level} onChange={(e) => setLevel(e.target.value)}
                className="h-9 rounded-md border bg-transparent px-2 text-sm">
                <option value="">All levels</option>
                {levels.map((lv) => <option key={lv.key} value={lv.key}>{lv.name}</option>)}
              </select>
            </div>
            <div className="max-h-80 overflow-y-auto">
              {noneLabel && !searching && (
                <button type="button" onClick={() => pick(null)}
                  className={cn("flex min-h-8 w-full items-center gap-2 rounded-md px-2 text-left text-sm hover:bg-accent",
                    value == null && "bg-accent font-medium")}>
                  <Inbox className="size-4 text-muted-foreground" /> <span className="italic">{noneLabel}</span>
                </button>
              )}
              {searching ? (
                <>
                  {found.isFetching && !found.data && <div className="flex justify-center p-3"><Loader2 className="size-4 animate-spin" /></div>}
                  {found.data?.items.map((n) => (
                    <button key={n.id} type="button" onClick={() => pick(n.id, n)}
                      className={cn("flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent",
                        value === n.id && "bg-accent")}>
                      <MapPin className="mt-0.5 size-4 shrink-0 text-primary/80" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate">
                          {n.name}{n.code && n.code !== n.name && <span className="ml-1.5 text-xs text-muted-foreground">{n.code}</span>}
                        </span>
                        <span className="block truncate text-xs text-muted-foreground">{n.path_label}</span>
                      </span>
                      <span className="shrink-0 text-[10px] uppercase tracking-wide text-muted-foreground/70">{n.level_name}</span>
                    </button>
                  ))}
                  {found.data?.total === 0 && <div className="p-3 text-sm text-muted-foreground">No locations match.</div>}
                  {found.data && found.data.total > found.data.items.length && (
                    <div className="px-2 py-1 text-xs text-muted-foreground">
                      {found.data.items.length} of {found.data.total} shown: type more to narrow down.
                    </div>
                  )}
                </>
              ) : (
                <LocationTree expanded={expanded} selectedId={value} onSelect={(n) => pick(n.id, n)}
                  emptyText="No locations yet." />
              )}
            </div>
          </>
        )}
      </PopoverContent>
    </Popover>
  )
}
