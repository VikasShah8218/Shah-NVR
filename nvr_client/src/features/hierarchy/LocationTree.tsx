import { ChevronRight, Loader2, MapPin } from "lucide-react"
import type { ReactNode } from "react"
import { useCameraOptions, useLocationChildren } from "@/api/queries"
import type { CameraOption, LocationNode } from "@/api/types"
import { ErrorState } from "@/components/common"
import { StatusDot } from "@/components/StatusBadge"
import { cn } from "@/lib/utils"
import type { TreeExpanded } from "../groups/useTreeExpanded"

/** Lazy location tree (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md). Each expanded location asks the server for its
 *  own children (and, with showCameras, the cameras placed on it), 50 at a time. The level name comes from the
 *  deployment's schema ("District", "Floor"...), never from code. */

export interface LocationTreeProps {
  expanded: TreeExpanded
  /** live sidebar: locations and their cameras; management / pickers: locations only */
  showCameras?: boolean
  selectedId?: number | null
  /** clicking a row selects it; without it a click expands / collapses */
  onSelect?: (n: LocationNode) => void
  onPickCamera?: (c: CameraOption) => void
  /** trailing buttons of a row (shown on hover) */
  actions?: (n: LocationNode) => ReactNode
  /** locations can be dragged onto the live grid ("text/location-id"), cameras too ("text/camera-id") */
  draggable?: boolean
  cameraBadge?: (c: CameraOption) => ReactNode
  emptyText?: ReactNode
}

const indent = (depth: number) => ({ paddingLeft: `${depth * 14 + 4}px` })

export function LocationTree(props: LocationTreeProps) {
  return (
    <div role="tree" className="space-y-px">
      <Level parentId={null} depth={0} props={props} />
    </div>
  )
}

function Level({ parentId, depth, props }: { parentId: number | null; depth: number; props: LocationTreeProps }) {
  const q = useLocationChildren(parentId)
  const rows = q.data?.pages.flatMap((p) => p.items) ?? []
  const total = q.data?.pages[0]?.total ?? 0
  return (
    <>
      {q.isLoading && <LoadingRow depth={depth} />}
      {q.error && <div style={indent(depth)}><ErrorState error={q.error} /></div>}
      {rows.map((n) => <Node key={n.id} node={n} depth={depth} props={props} />)}
      {parentId == null && !q.isLoading && !q.error && total === 0 && props.emptyText && (
        <div className="px-2 py-3 text-sm text-muted-foreground">{props.emptyText}</div>
      )}
      {q.hasNextPage && (
        <MoreRow depth={depth} busy={q.isFetchingNextPage} label={`More (${rows.length} of ${total})`}
          onClick={() => void q.fetchNextPage()} />
      )}
    </>
  )
}

function Node({ node: n, depth, props }: { node: LocationNode; depth: number; props: LocationTreeProps }) {
  const key = `loc-${n.id}`
  const open = props.expanded.isOpen(key)
  const hasCameras = !!props.showCameras && n.cameras_direct > 0
  const expandable = n.child_nodes > 0 || hasCameras
  const selected = props.selectedId === n.id
  const onRow = () => {
    if (props.onSelect) props.onSelect(n)
    else if (expandable) props.expanded.toggle(key)
  }
  return (
    <div role="treeitem" aria-expanded={expandable ? open : undefined} aria-selected={selected}>
      <div
        className={cn("group/row flex min-h-8 cursor-pointer items-center gap-1 rounded-md pr-1.5 text-sm hover:bg-accent",
          selected && "bg-accent font-medium")}
        style={indent(depth)}
        onClick={onRow}
        title={`${n.level_name}: ${n.path_label}`}
        draggable={!!props.draggable && n.cameras_total > 0}
        onDragStart={(e) => {
          e.dataTransfer.setData("text/location-id", String(n.id))
          e.dataTransfer.effectAllowed = "copy"
        }}
      >
        <button type="button" aria-label={open ? "Collapse" : "Expand"}
          className={cn("grid size-6 shrink-0 place-items-center rounded text-muted-foreground hover:text-foreground",
            !expandable && "invisible")}
          onClick={(e) => {
            e.stopPropagation()
            props.expanded.toggle(key)
          }}>
          <ChevronRight className={cn("size-4 transition-transform", open && "rotate-90")} />
        </button>
        <MapPin className="size-4 shrink-0 text-primary/80" />
        <span className="min-w-0 flex-1 truncate">
          {n.name}
          {n.code && n.code !== n.name && <span className="ml-1.5 text-xs text-muted-foreground">{n.code}</span>}
        </span>
        {props.actions && (
          <span className="flex shrink-0 items-center opacity-0 group-hover/row:opacity-100 focus-within:opacity-100"
            onClick={(e) => e.stopPropagation()}>
            {props.actions(n)}
          </span>
        )}
        <span className="hidden shrink-0 text-[10px] uppercase tracking-wide text-muted-foreground/70 sm:inline">{n.level_name}</span>
        {n.cameras_total > 0 && (
          <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground" title="cameras here and below">
            {n.cameras_total}
          </span>
        )}
      </div>
      {open && expandable && (
        <div role="group">
          {n.child_nodes > 0 && <Level parentId={n.id} depth={depth + 1} props={props} />}
          {hasCameras && <Cameras nodeId={n.id} depth={depth + 1} props={props} />}
        </div>
      )}
    </div>
  )
}

/** Cameras placed on this very location (not below it: those show under their own location). */
function Cameras({ nodeId, depth, props }: { nodeId: number; depth: number; props: LocationTreeProps }) {
  const q = useCameraOptions("", { scope: { locationNodeId: nodeId, locationDirect: true }, poll: true })
  const rows = q.data?.pages.flatMap((p) => p.items) ?? []
  return (
    <>
      {q.isLoading && <LoadingRow depth={depth} />}
      {rows.map((c) => (
        <button key={c.id} type="button" role="treeitem" disabled={!c.enabled}
          className="flex min-h-8 w-full items-center gap-2 rounded-md pr-2 text-left text-sm hover:bg-accent disabled:opacity-50"
          style={{ paddingLeft: `${depth * 14 + 12}px` }}
          draggable={!!props.draggable && c.enabled}
          onDragStart={(e) => e.dataTransfer.setData("text/camera-id", String(c.id))}
          onClick={() => props.onPickCamera?.(c)}>
          <StatusDot status={c.status} />
          <span className="min-w-0 flex-1 truncate">{c.name}</span>
          {props.cameraBadge?.(c)}
        </button>
      ))}
      {q.hasNextPage && (
        <MoreRow depth={depth} busy={q.isFetchingNextPage} label="More cameras" onClick={() => void q.fetchNextPage()} />
      )}
    </>
  )
}

function LoadingRow({ depth }: { depth: number }) {
  return (
    <div className="flex h-8 items-center gap-2 text-xs text-muted-foreground" style={{ paddingLeft: `${depth * 14 + 12}px` }}>
      <Loader2 className="size-3.5 animate-spin" /> Loading…
    </div>
  )
}

function MoreRow({ depth, busy, label, onClick }: { depth: number; busy: boolean; label: string; onClick: () => void }) {
  return (
    <button type="button" disabled={busy} onClick={onClick}
      className="flex h-7 w-full items-center gap-2 rounded-md text-left text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
      style={{ paddingLeft: `${depth * 14 + 12}px` }}>
      {busy ? <Loader2 className="size-3.5 animate-spin" /> : label}
    </button>
  )
}
