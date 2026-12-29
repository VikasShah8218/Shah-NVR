import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import { Camera as CameraIcon, Earth, History, MonitorPlay, MoreHorizontal, Pencil, Plus, Radar, Search, Trash2 } from "lucide-react"
import { useState } from "react"
import { Link, useNavigate } from "react-router"
import { type CameraQuery, useDeleteCamera, useHierarchySchema, usePagedCameras, useUpdateCamera } from "@/api/queries"
import type { Camera } from "@/api/types"
import { ConfirmDialog, EmptyState, ErrorState, Loading, PageHeader } from "@/components/common"
import { Pager } from "@/components/Pager"
import { StatusBadge } from "@/components/StatusBadge"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { GroupPicker } from "@/components/GroupPicker"
import { LocationPicker } from "@/components/LocationPicker"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Feature, useFeatures } from "@/lib/features"
import { retentionLabel, timeAgo } from "@/lib/format"
import { useClampPage, usePaged } from "@/lib/usePaged"
import { CameraFormSheet } from "./CameraFormSheet"

/** Server-side filters of the camera list (one select). */
const FILTERS: Record<string, { label: string; query: Partial<CameraQuery> }> = {
  all: { label: "All cameras", query: {} },
  enabled: { label: "Enabled", query: { enabled: true } },
  disabled: { label: "Disabled", query: { enabled: false } },
  not_recording: { label: "Not recording", query: { enabled: true, status: "NOT_RECORDING" } },
  connecting: { label: "Connecting", query: { enabled: true, status: "CONNECTING" } },
  ungrouped: { label: "Ungrouped", query: { ungrouped: true } },
  unplaced: { label: "No location", query: { unplaced: true } },
}

export function CamerasPage() {
  const manage = useAuth().can(Perm.CAMERAS_MANAGE)
  const paged = usePaged({ sizeKey: "cameras" })
  const [filter, setFilter] = useState("all")
  // camera group filter: the group and all its sub-groups
  const [groupId, setGroupId] = useState<number | null>(null)
  const [editing, setEditing] = useState<Camera | "new" | null>(null)
  const groupScope = groupId != null && filter !== "ungrouped" ? { groupId, recursive: true } : {}
  // location filter: the location and everything below it (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md)
  const hasLocations = (useHierarchySchema().data?.levels.length ?? 0) > 0
  const [locationId, setLocationId] = useState<number | null>(null)
  const locationScope = locationId != null && filter !== "unplaced" ? { locationNodeId: locationId } : {}
  const cameras = usePagedCameras({
    q: paged.query, ...FILTERS[filter].query, ...groupScope, ...locationScope, limit: paged.limit, offset: paged.offset,
  })
  useClampPage(paged, cameras.data?.total)
  const list = cameras.data?.items ?? []
  const filtered = paged.query !== "" || filter !== "all" || groupId != null || locationId != null

  return (
    <div>
      <PageHeader
        title="Cameras"
        description="Register cameras, their streams and how long recordings are kept."
        actions={
          <>
            <div className="relative w-full sm:w-60">
              <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
              <Input className="pl-8" placeholder="Search name or #id" value={paged.search} onChange={(e) => paged.setSearch(e.target.value)} />
            </div>
            <Select value={filter} onValueChange={(v) => { setFilter(v); paged.setPage(1) }}>
              <SelectTrigger className="w-full sm:w-40" aria-label="Filter cameras"><SelectValue /></SelectTrigger>
              <SelectContent>
                {Object.entries(FILTERS).filter(([k]) => k !== "unplaced" || hasLocations)
                  .map(([k, f]) => <SelectItem key={k} value={k}>{f.label}</SelectItem>)}
              </SelectContent>
            </Select>
            <GroupPicker className="w-full sm:w-48" value={filter === "ungrouped" ? null : groupId} noneLabel="Any group"
              onChange={(id) => { setGroupId(id); if (id != null && filter === "ungrouped") setFilter("all"); paged.setPage(1) }} />
            {hasLocations && (
              <LocationPicker className="w-full sm:w-48" value={filter === "unplaced" ? null : locationId} noneLabel="Any location"
                onChange={(id) => { setLocationId(id); if (id != null && filter === "unplaced") setFilter("all"); paged.setPage(1) }} />
            )}
            {manage && (
              <>
                <Button variant="outline" asChild>
                  <Link to="/discover">
                    <Radar className="size-4" /> Discover
                  </Link>
                </Button>
                <Button onClick={() => setEditing("new")}>
                  <Plus className="size-4" /> Add camera
                </Button>
              </>
            )}
          </>
        }
      />
      {cameras.isLoading && <Loading />}
      {cameras.error && <ErrorState error={cameras.error} />}
      {cameras.data && cameras.data.total === 0 && filtered && (
        <EmptyState icon={Search} title="No cameras match">Change the search or the filter.</EmptyState>
      )}
      {cameras.data && cameras.data.total === 0 && !filtered && (
        <EmptyState icon={CameraIcon} title="No cameras yet">
          Use <b>Discover</b> to find ONVIF cameras on the network, or click <b>Add camera</b> and enter an RTSP URL.
        </EmptyState>
      )}
      {list.length > 0 && (
        <>
        <div className="space-y-2 md:hidden">
          {list.map((c) => <MobileCameraCard key={c.id} camera={c} onEdit={() => setEditing(c)} />)}
        </div>
        <Card className="hidden overflow-hidden py-0 md:block">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="w-12 pl-4">#</TableHead>
                <TableHead>Name</TableHead>
                <TableHead>Group</TableHead>
                {hasLocations && <TableHead>Location</TableHead>}
                <TableHead>Streams</TableHead>
                <TableHead>Media node</TableHead>
                <TableHead>Retention</TableHead>
                <TableHead>Last recording</TableHead>
                <TableHead>Enabled</TableHead>
                <TableHead className="w-10" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {list.map((c) => (
                <CameraRow key={c.id} camera={c} showLocation={hasLocations} onEdit={() => setEditing(c)} />
              ))}
            </TableBody>
          </Table>
        </Card>
        </>
      )}
      {cameras.data && (
        <Pager className="mt-3" page={paged.page} pageSize={paged.pageSize} total={cameras.data.total}
          onPage={paged.setPage} onPageSize={paged.setPageSize} />
      )}
      {editing && (
        <CameraFormSheet camera={editing === "new" ? undefined : editing} open onOpenChange={(o) => !o && setEditing(null)} />
      )}
    </div>
  )
}

function MobileCameraCard({ camera: c, onEdit }: { camera: Camera; onEdit: () => void }) {
  const manage = useAuth().can(Perm.CAMERAS_MANAGE)
  const navigate = useNavigate()
  const hasMap = useFeatures().has(Feature.MAP)
  const update = useUpdateCamera()
  const del = useDeleteCamera()
  const [confirmDelete, setConfirmDelete] = useState(false)
  const lastSegment = c.streams.map((s) => s.last_segment_at).filter(Boolean).sort().pop()
  return <Card className="gap-3 p-4" onClick={() => navigate(`/cameras/${c.id}`)}>
    <div className="flex items-start gap-3">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2"><span className="truncate font-medium">{c.name}</span><span className="text-xs text-muted-foreground">#{c.id}</span></div>
        {c.description && <div className="mt-0.5 truncate text-xs text-muted-foreground">{c.description}</div>}
      </div>
      <div onClick={(e) => e.stopPropagation()}><Switch checked={c.enabled} disabled={update.isPending || !manage} onCheckedChange={(v) => update.mutate({ id: c.id, body: { enabled: v } })} /></div>
      <div onClick={(e) => e.stopPropagation()}><DropdownMenu><DropdownMenuTrigger asChild><Button variant="ghost" size="icon" className="size-10"><MoreHorizontal className="size-4" /></Button></DropdownMenuTrigger><DropdownMenuContent align="end">
        {manage && <DropdownMenuItem onClick={onEdit}><Pencil className="size-4" /> Edit</DropdownMenuItem>}
        <DropdownMenuItem onClick={() => navigate(`/cameras/${c.id}`)}><MonitorPlay className="size-4" /> Details & live</DropdownMenuItem>
        <DropdownMenuItem onClick={() => navigate(`/playback?camera=${c.id}`)}><History className="size-4" /> Recordings</DropdownMenuItem>
        {hasMap && <DropdownMenuItem onClick={() => navigate(`/map?camera=${c.id}`)}><Earth className="size-4" /> Show on map</DropdownMenuItem>}
        {manage && <><DropdownMenuSeparator /><DropdownMenuItem className="text-danger focus:text-danger" onClick={() => setConfirmDelete(true)}><Trash2 className="size-4" /> Delete</DropdownMenuItem></>}
      </DropdownMenuContent></DropdownMenu></div>
    </div>
    <div className="flex flex-wrap gap-1.5">{c.streams.map((s) => <span key={s.profile} className="flex items-center gap-1 text-xs"><span className="text-muted-foreground">{s.profile}</span><StatusBadge status={s.status} /></span>)}</div>
    <div className="grid grid-cols-2 gap-2 border-t pt-3 text-xs">
      <div><div className="text-muted-foreground">Media node</div><div className="truncate">{c.assignment?.node_name ?? "Unassigned"}</div></div>
      <div><div className="text-muted-foreground">Retention</div><div>{retentionLabel(c.retention_days)}</div></div>
      {c.group_path && <div className="col-span-2 truncate"><span className="text-muted-foreground">Group: </span>{c.group_path}</div>}
      {c.location?.path_label && <div className="col-span-2 truncate"><span className="text-muted-foreground">Location: </span>{c.location.path_label}</div>}
      <div className="col-span-2"><span className="text-muted-foreground">Last recording: </span>{lastSegment ? timeAgo(lastSegment) : "—"}</div>
    </div>
    <ConfirmDialog open={confirmDelete} onOpenChange={setConfirmDelete} title={`Delete ${c.name}?`} description="Only cameras without recordings can be deleted. Disable cameras with recordings to preserve their history." confirmLabel="Delete camera" destructive onConfirm={() => del.mutate(c.id)} />
  </Card>
}

function CameraRow({ camera: c, onEdit, showLocation }: { camera: Camera; onEdit: () => void; showLocation?: boolean }) {
  const manage = useAuth().can(Perm.CAMERAS_MANAGE)
  const navigate = useNavigate()
  const hasMap = useFeatures().has(Feature.MAP)
  const update = useUpdateCamera()
  const del = useDeleteCamera()
  const [confirmDelete, setConfirmDelete] = useState(false)
  const lastSegment = c.streams
    .map((s) => s.last_segment_at)
    .filter(Boolean)
    .sort()
    .pop()

  return (
    <TableRow className="cursor-pointer" onClick={() => navigate(`/cameras/${c.id}`)}>
      <TableCell className="pl-4 text-muted-foreground tabular-nums">{c.id}</TableCell>
      <TableCell>
        <div className="font-medium">{c.name}</div>
        {c.description && <div className="max-w-xs truncate text-xs text-muted-foreground">{c.description}</div>}
      </TableCell>
      <TableCell onClick={(e) => e.stopPropagation()}>
        {c.group_id != null ? (
          <Link to={`/groups?group=${c.group_id}`} className="block max-w-48 truncate text-xs hover:text-primary" title={c.group_path ?? undefined}>
            {c.group_path}
          </Link>
        ) : (
          <span className="text-xs text-muted-foreground">—</span>
        )}
      </TableCell>
      {showLocation && (
        <TableCell onClick={(e) => e.stopPropagation()}>
          {c.location?.node_id != null ? (
            <Link to={`/locations?loc=${c.location.node_id}`} className="block max-w-48 truncate text-xs hover:text-primary"
              title={c.location.path_label ?? undefined}>
              {c.location.path_label}
            </Link>
          ) : (
            <span className="text-xs text-muted-foreground">—</span>
          )}
        </TableCell>
      )}
      <TableCell>
        <div className="flex flex-wrap gap-1.5">
          {c.streams.map((s) => (
            <span key={s.profile} className="flex items-center gap-1 text-xs">
              <span className="text-muted-foreground">{s.profile}</span>
              <StatusBadge status={s.status} title={s.status_detail ?? undefined} />
            </span>
          ))}
        </div>
      </TableCell>
      <TableCell onClick={(e) => e.stopPropagation()}>
        {c.assignment?.node_id ? (
          <Link to={`/nodes/${c.assignment.node_id}`} className="hover:text-primary">
            {c.assignment.node_name}
          </Link>
        ) : (
          <span className="text-muted-foreground">—</span>
        )}
      </TableCell>
      <TableCell className="tabular-nums">{retentionLabel(c.retention_days)}</TableCell>
      <TableCell className="text-xs text-muted-foreground">{lastSegment ? timeAgo(lastSegment) : "—"}</TableCell>
      <TableCell onClick={(e) => e.stopPropagation()}>
        <Switch checked={c.enabled} disabled={update.isPending || !manage} onCheckedChange={(v) => update.mutate({ id: c.id, body: { enabled: v } })} />
      </TableCell>
      <TableCell onClick={(e) => e.stopPropagation()}>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" className="size-8">
              <MoreHorizontal className="size-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {manage && (
              <DropdownMenuItem onClick={onEdit}>
                <Pencil className="size-4" /> Edit
              </DropdownMenuItem>
            )}
            <DropdownMenuItem onClick={() => navigate(`/cameras/${c.id}`)}>
              <MonitorPlay className="size-4" /> Live preview
            </DropdownMenuItem>
            <DropdownMenuItem onClick={() => navigate(`/playback?camera=${c.id}`)}>
              <History className="size-4" /> Recordings
            </DropdownMenuItem>
            {hasMap && (
              <DropdownMenuItem onClick={() => navigate(`/map?camera=${c.id}`)}>
                <Earth className="size-4" /> Show on map
              </DropdownMenuItem>
            )}
            {manage && <DropdownMenuSeparator />}
            {manage && (
              <DropdownMenuItem className="text-danger focus:text-danger" onClick={() => setConfirmDelete(true)}>
                <Trash2 className="size-4" /> Delete
              </DropdownMenuItem>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
        <ConfirmDialog
          open={confirmDelete}
          onOpenChange={setConfirmDelete}
          title={`Delete ${c.name}?`}
          description="Only cameras without recordings can be deleted. If it has recordings, disable it instead; they stay until their retention or storage space removes them."
          confirmLabel="Delete camera"
          destructive
          onConfirm={() => del.mutate(c.id)}
        />
      </TableCell>
    </TableRow>
  )
}
