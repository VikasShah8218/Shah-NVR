import { Download, Loader2, MapPin, MapPinned, MoreHorizontal, Pencil, Plus, Search, Settings2, Trash2, Upload, X } from "lucide-react"
import { useState } from "react"
import { useSearchParams } from "react-router"
import {
  useAssignLocation,
  useCameraOptionsPage,
  useCsvDownload,
  useHierarchySchema,
  useLocation,
  useLocationSearch,
} from "@/api/queries"
import type { HierarchyLevel, LocationNode } from "@/api/types"
import { EmptyState, ErrorState, Field, Loading, PageHeader } from "@/components/common"
import { Pager } from "@/components/Pager"
import { StatusDot } from "@/components/StatusBadge"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Switch } from "@/components/ui/switch"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import { useClampPage, useDebounced, usePaged } from "@/lib/usePaged"
import { cn } from "@/lib/utils"
import { useTreeExpanded } from "../groups/useTreeExpanded"
import { DeleteLocationDialog, ImportDialog, LocationFormDialog, SchemaDialog } from "./LocationDialogs"
import { LocationTree } from "./LocationTree"

type Form = { level: HierarchyLevel; parent?: LocationNode | null; node?: LocationNode | null }

/** Location hierarchy management (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md §7): the levels (schema), the tree,
 *  CSV import / export and the cameras at each location. Selection: ?loc=<id>. */
export function LocationsPage() {
  const manage = useAuth().can(Perm.CAMERAS_MANAGE)
  const schema = useHierarchySchema()
  const [params, setParams] = useSearchParams()
  const selectedId = Number(params.get("loc")) || null
  const selected = useLocation(selectedId)
  const expanded = useTreeExpanded("nvr.locations.expanded")
  const [search, setSearch] = useState("")
  const query = useDebounced(search)
  const found = useLocationSearch(query, undefined, 30)
  const [schemaOpen, setSchemaOpen] = useState(false)
  const [form, setForm] = useState<Form | null>(null)
  const [deleting, setDeleting] = useState<LocationNode | null>(null)
  const [importing, setImporting] = useState<"nodes" | "placements" | null>(null)
  const download = useCsvDownload()
  const levels = schema.data?.levels ?? []
  const levelAt = (depth: number) => levels.find((lv) => lv.depth === depth)
  const select = (n: LocationNode | null) => {
    const next = new URLSearchParams(params)
    if (n) next.set("loc", String(n.id))
    else next.delete("loc")
    setParams(next, { replace: true })
  }

  const rowActions = (n: LocationNode) => manage && (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" className="size-6" aria-label={`Actions for ${n.name}`}><MoreHorizontal className="size-3.5" /></Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {!n.is_leaf_level && levelAt(n.depth + 1) && (
          <DropdownMenuItem onClick={() => setForm({ level: levelAt(n.depth + 1)!, parent: n })}>
            <Plus className="size-4" /> Add {levelAt(n.depth + 1)!.name.toLowerCase()}
          </DropdownMenuItem>
        )}
        <DropdownMenuItem onClick={() => setForm({ level: levelAt(n.depth)!, node: n })}><Pencil className="size-4" /> Edit</DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem className="text-danger focus:text-danger" onClick={() => setDeleting(n)}><Trash2 className="size-4" /> Delete</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )

  return (
    <div>
      <PageHeader
        title="Locations"
        description={levels.length
          ? `Where cameras are: ${levels.map((lv) => lv.name).join(" › ")}`
          : "Define this site's location levels, then place cameras on them."}
        actions={manage && (
          <>
            <Button variant="outline" onClick={() => setSchemaOpen(true)}><Settings2 className="size-4" /> Levels</Button>
            {levels.length > 0 && (
              <>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild><Button variant="outline"><Upload className="size-4" /> Import</Button></DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuLabel>CSV</DropdownMenuLabel>
                    <DropdownMenuItem onClick={() => setImporting("nodes")}>Locations</DropdownMenuItem>
                    <DropdownMenuItem onClick={() => setImporting("placements")}>Camera locations</DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild><Button variant="outline"><Download className="size-4" /> Export</Button></DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuLabel>CSV</DropdownMenuLabel>
                    <DropdownMenuItem onClick={() => void download("nodes")}>Locations</DropdownMenuItem>
                    <DropdownMenuItem onClick={() => void download("placements")}>Camera locations (every camera)</DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
                <Button onClick={() => setForm({ level: levels[0] })}><Plus className="size-4" /> Add {levels[0].name.toLowerCase()}</Button>
              </>
            )}
          </>
        )}
      />
      {schema.isLoading && <Loading />}
      {schema.error && <ErrorState error={schema.error} />}
      {schema.data && levels.length === 0 && (
        <EmptyState icon={MapPinned} title="No location hierarchy yet">
          {manage ? <>Click <b>Levels</b> and pick a template (ESSI, Building, City) or upload your own.</> : "An administrator sets it up."}
        </EmptyState>
      )}
      {levels.length > 0 && (
        <div className="grid gap-4 lg:grid-cols-[minmax(280px,380px)_1fr]">
          <Card className="gap-2 p-3">
            <div className="relative">
              <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
              <Input className="pl-8" placeholder="Search name or code" value={search} onChange={(e) => setSearch(e.target.value)} />
              {search && (
                <button type="button" aria-label="Clear" className="absolute top-2.5 right-2.5 text-muted-foreground" onClick={() => setSearch("")}>
                  <X className="size-4" />
                </button>
              )}
            </div>
            <div className="text-xs text-muted-foreground">
              {schema.data!.nodes} locations · {schema.data!.placed_cameras} cameras placed
            </div>
            <div className="max-h-[65vh] overflow-y-auto">
              {query ? (
                <div className="space-y-px">
                  {found.data?.items.map((n) => (
                    <button key={n.id} type="button" onClick={() => select(n)}
                      className={cn("flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent", selectedId === n.id && "bg-accent")}>
                      <MapPin className="mt-0.5 size-4 shrink-0 text-primary/80" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate">{n.name}</span>
                        <span className="block truncate text-xs text-muted-foreground">{n.path_label}</span>
                      </span>
                      <span className="shrink-0 text-[10px] uppercase tracking-wide text-muted-foreground/70">{n.level_name}</span>
                    </button>
                  ))}
                  {found.data?.total === 0 && <div className="p-3 text-sm text-muted-foreground">No locations match.</div>}
                </div>
              ) : (
                <LocationTree expanded={expanded} selectedId={selectedId} onSelect={select} actions={rowActions}
                  emptyText={manage ? `No locations yet: add a ${levels[0].name.toLowerCase()} or import a CSV.` : "No locations yet."} />
              )}
            </div>
          </Card>
          <div className="min-w-0 space-y-4">
            {selectedId == null && (
              <Card className="p-6 text-sm text-muted-foreground">Select a location to see its details and cameras.</Card>
            )}
            {selected.error && <ErrorState error={selected.error} />}
            {selected.data && (
              <LocationPanel node={selected.data} level={levelAt(selected.data.depth)} manage={manage}
                onEdit={() => setForm({ level: levelAt(selected.data!.depth)!, node: selected.data })}
                onDelete={() => setDeleting(selected.data!)}
                onSelect={select} />
            )}
          </div>
        </div>
      )}
      {schemaOpen && <SchemaDialog open onOpenChange={setSchemaOpen} />}
      {form && (
        <LocationFormDialog open onOpenChange={(o) => !o && setForm(null)} level={form.level} parent={form.parent} node={form.node}
          onDone={(n) => {
            select(n)
            if (form.parent) expanded.open([`loc-${form.parent.id}`])
          }} />
      )}
      {deleting && (
        <DeleteLocationDialog key={deleting.id} node={deleting} onOpenChange={(o) => {
          if (!o) {
            if (deleting.id === selectedId) select(null)
            setDeleting(null)
          }
        }} />
      )}
      {importing && <ImportDialog key={importing} kind={importing} onOpenChange={(o) => !o && setImporting(null)} />}
    </div>
  )
}

function LocationPanel({ node, level, manage, onEdit, onDelete, onSelect }: {
  node: LocationNode & { breadcrumb: { id: number; name: string }[] }
  level?: HierarchyLevel
  manage: boolean
  onEdit: () => void
  onDelete: () => void
  onSelect: (n: LocationNode | null) => void
}) {
  const [onlyHere, setOnlyHere] = useState(false)
  const [adding, setAdding] = useState(false)
  const paged = usePaged({ sizeKey: "location-cameras" })
  const cams = useCameraOptionsPage({
    q: paged.query, scope: { locationNodeId: node.id, locationDirect: onlyHere }, limit: paged.limit, offset: paged.offset,
  })
  useClampPage(paged, cams.data?.total)
  const assign = useAssignLocation()
  const attrs = Object.entries(node.attrs ?? {})
  const labelOf = (k: string) => level?.fields.find((f) => f.key === k)?.label ?? k

  return (
    <>
      <Card className="gap-1 p-4">
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <div className="text-[11px] uppercase tracking-wide text-muted-foreground">{node.level_name}</div>
            <div className="truncate text-lg font-semibold">{node.name}</div>
            <div className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
              {node.breadcrumb.map((b) => (
                <span key={b.id}>
                  <button type="button" className="hover:text-primary" onClick={() => onSelect({ id: b.id } as LocationNode)}>{b.name}</button>
                  <span className="mx-1">›</span>
                </span>
              ))}
              <span>{node.name}</span>
            </div>
          </div>
          {manage && (
            <div className="flex gap-1">
              <Button variant="outline" size="sm" onClick={onEdit}><Pencil className="size-4" /> Edit</Button>
              <Button variant="outline" size="sm" className="text-danger" onClick={onDelete}><Trash2 className="size-4" /></Button>
            </div>
          )}
        </div>
        <div className="mt-2 grid gap-x-8 sm:grid-cols-2">
          {node.code && <Field label="Code">{node.code}</Field>}
          {node.lat != null && (
            <Field label="Position">
              <a className="hover:text-primary" target="_blank" rel="noreferrer"
                href={`https://www.openstreetmap.org/?mlat=${node.lat}&mlon=${node.lon}#map=18/${node.lat}/${node.lon}`}>
                {node.lat.toFixed(6)}, {node.lon!.toFixed(6)}
              </a>
            </Field>
          )}
          {attrs.map(([k, v]) => <Field key={k} label={labelOf(k)}>{String(v)}</Field>)}
          <Field label="Locations below">{node.child_nodes}</Field>
          <Field label="Cameras">{node.cameras_direct} here · {node.cameras_total} with everything below</Field>
        </div>
      </Card>
      <Card className="gap-3 p-4">
        <div className="flex flex-wrap items-center gap-3">
          <div className="font-medium">Cameras</div>
          <label className="flex items-center gap-2 text-sm text-muted-foreground">
            <Switch checked={onlyHere} onCheckedChange={(v) => { setOnlyHere(v); paged.setPage(1) }} /> Only on this {node.level_name.toLowerCase()}
          </label>
          <div className="relative ml-auto w-full sm:w-56">
            <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
            <Input className="pl-8" placeholder="Search cameras" value={paged.search} onChange={(e) => paged.setSearch(e.target.value)} />
          </div>
          {manage && <Button size="sm" onClick={() => setAdding(true)}><Plus className="size-4" /> Place cameras here</Button>}
        </div>
        {cams.error && <ErrorState error={cams.error} />}
        {cams.data && cams.data.total === 0 && <div className="py-4 text-sm text-muted-foreground">No cameras.</div>}
        {cams.data && cams.data.items.length > 0 && (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Camera</TableHead>
                <TableHead>Location</TableHead>
                {manage && <TableHead className="w-10" />}
              </TableRow>
            </TableHeader>
            <TableBody>
              {cams.data.items.map((c) => (
                <TableRow key={c.id}>
                  <TableCell>
                    <span className="flex items-center gap-2"><StatusDot status={c.status} /> <span className="truncate">{c.name}</span>
                      <span className="text-xs text-muted-foreground">#{c.id}</span></span>
                  </TableCell>
                  <TableCell className="max-w-72 truncate text-xs text-muted-foreground" title={c.location_path ?? undefined}>{c.location_path}</TableCell>
                  {manage && (
                    <TableCell>
                      <Button variant="ghost" size="icon" className="size-7" aria-label={`Take ${c.name} off its location`}
                        disabled={assign.isPending} onClick={() => assign.mutate({ cameraIds: [c.id], nodeId: null })}>
                        <X className="size-4" />
                      </Button>
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {cams.data && cams.data.total > 0 && (
          <Pager page={paged.page} pageSize={paged.pageSize} total={cams.data.total} onPage={paged.setPage} onPageSize={paged.setPageSize} />
        )}
      </Card>
      {adding && <PlaceCamerasDialog node={node} onOpenChange={setAdding} />}
    </>
  )
}

/** Pick cameras (search, all of them or only unplaced ones) and put them on `node`. */
function PlaceCamerasDialog({ node, onOpenChange }: { node: LocationNode; onOpenChange: (o: boolean) => void }) {
  const [unplacedOnly, setUnplacedOnly] = useState(true)
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const paged = usePaged({ sizeKey: "place-cameras" })
  const cams = useCameraOptionsPage({ q: paged.query, scope: { unplaced: unplacedOnly }, limit: paged.limit, offset: paged.offset })
  const assign = useAssignLocation()
  const toggle = (id: number) => {
    const next = new Set(picked)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    setPicked(next)
  }
  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Place cameras</DialogTitle>
          <DialogDescription>On {node.path_label}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="flex items-center gap-3">
            <div className="relative flex-1">
              <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
              <Input autoFocus className="pl-8" placeholder="Search cameras" value={paged.search} onChange={(e) => paged.setSearch(e.target.value)} />
            </div>
            <label className="flex items-center gap-2 text-sm text-muted-foreground">
              <Switch checked={unplacedOnly} onCheckedChange={(v) => { setUnplacedOnly(v); paged.setPage(1) }} /> Unplaced only
            </label>
          </div>
          <div className="max-h-80 space-y-px overflow-y-auto">
            {cams.isLoading && <Loading />}
            {cams.data?.items.map((c) => (
              <label key={c.id} className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-accent">
                <input type="checkbox" checked={picked.has(c.id)} onChange={() => toggle(c.id)} />
                <StatusDot status={c.status} />
                <span className="min-w-0 flex-1 truncate">{c.name}</span>
                <span className="max-w-40 truncate text-xs text-muted-foreground">{c.location_path ?? ""}</span>
              </label>
            ))}
            {cams.data?.total === 0 && <div className="p-3 text-sm text-muted-foreground">No cameras.</div>}
          </div>
          {cams.data && cams.data.total > paged.pageSize && (
            <Pager page={paged.page} pageSize={paged.pageSize} total={cams.data.total} onPage={paged.setPage} onPageSize={paged.setPageSize} />
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button disabled={!picked.size || assign.isPending}
            onClick={() => void assign.mutateAsync({ cameraIds: [...picked], nodeId: node.id }).then(() => onOpenChange(false)).catch(() => undefined)}>
            {assign.isPending && <Loader2 className="size-4 animate-spin" />} Place {picked.size || ""} camera{picked.size === 1 ? "" : "s"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
