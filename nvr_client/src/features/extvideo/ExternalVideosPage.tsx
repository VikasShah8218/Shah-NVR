import { AlertTriangle, Download, Film, HardDrive, Loader2, MonitorUp, Play, RotateCw, Search, Trash2, User, Users, Video } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import {
  fetchExtVideoLink,
  useCentral,
  useDeleteExtVideo,
  useDeleteExtVideoCollection,
  useExtVideoCollection,
  useExtVideoCollections,
  useExtVideoStatus,
  useExtVideoVa,
  useRetryExtVideo,
} from "@/api/queries"
import type { ExtVideoCollection, ExtVideoItem, ExtVideoVaJob } from "@/api/types"
import { ConfirmDialog, EmptyState, ErrorState, Loading, PageHeader } from "@/components/common"
import { Pager } from "@/components/Pager"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import { formatBytes } from "@/lib/format"
import { fmtDateTime } from "@/lib/time"
import { useClampPage, usePaged } from "@/lib/usePaged"
import { cn } from "@/lib/utils"
import { latestJobs, VaJobBadge, VaSection } from "./VaPanel"

/** External Video Store (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md §7): files from other systems.
 *  First source: ENS meeting recordings (the whole meeting, each participant, screen shares). */

const SOURCES = [
  { value: "all", label: "All sources" },
  { value: "satark", label: "Satark" },
  { value: "trinetra", label: "Trinetra / Preksha" },
  { value: "ens", label: "ENS dashboard" },
]
const STATES = [
  { value: "all", label: "Any state" },
  { value: "ready", label: "Has ready files" },
  { value: "active", label: "Downloading" },
  { value: "failed", label: "Has failed files" },
]
const SOURCE_LABEL: Record<string, string> = { satark: "Satark", trinetra: "Trinetra", ens: "ENS" }
const SCOPE: Record<string, { label: string; icon: typeof Video }> = {
  room_composite: { label: "Whole meeting", icon: Users },
  participant: { label: "Participant", icon: User },
  screen_share: { label: "Screen share", icon: MonitorUp },
}
const STATUS_TONE: Record<string, string> = {
  completed: "bg-success/15 text-success border-success/30",
  pending: "bg-muted text-muted-foreground",
  downloading: "bg-info/15 text-info border-info/30",
  receiving: "bg-info/15 text-info border-info/30",
  error: "bg-danger/15 text-danger border-danger/30",
  deleting: "bg-muted text-muted-foreground",
}
const STATUS_LABEL: Record<string, string> = {
  completed: "Ready", pending: "Waiting", downloading: "Downloading", receiving: "Uploading", error: "Failed", deleting: "Deleting",
}

const when = (iso?: string | null) => (iso ? fmtDateTime(new Date(iso)) : "—")

function seconds(value?: number | null): string {
  if (!value) return "—"
  const s = Math.round(value)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = s % 60
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`
}

export function ExternalVideosPage() {
  const paged = usePaged({ sizeKey: "extvideo", size: 25 })
  const [source, setSource] = useState("all")
  const [state, setState] = useState("all")
  const [openId, setOpenId] = useState<number | null>(null)
  const status = useExtVideoStatus()
  const q = useExtVideoCollections({
    q: paged.query || undefined, source_system: source === "all" ? undefined : source,
    state: state === "all" ? undefined : (state as "ready" | "failed" | "active"), limit: paged.limit, offset: paged.offset,
  })
  useClampPage(paged, q.data?.total)
  const rows = q.data?.items ?? []

  return (
    <div>
      <PageHeader
        title="External videos"
        description="Video files from other systems, kept apart from camera recordings. ENS sends its meeting recordings here."
        actions={
          <>
            <div className="relative w-full sm:w-56">
              <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
              <Input className="pl-8" placeholder="Title or room" value={paged.search} onChange={(e) => paged.setSearch(e.target.value)} />
            </div>
            <Select value={source} onValueChange={(v) => { setSource(v); paged.setPage(1) }}>
              <SelectTrigger className="w-full sm:w-44" aria-label="Source"><SelectValue /></SelectTrigger>
              <SelectContent>{SOURCES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}</SelectContent>
            </Select>
            <Select value={state} onValueChange={(v) => { setState(v); paged.setPage(1) }}>
              <SelectTrigger className="w-full sm:w-44" aria-label="State"><SelectValue /></SelectTrigger>
              <SelectContent>{STATES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}</SelectContent>
            </Select>
          </>
        }
      />

      <StatusStrip />

      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : rows.length === 0 ? (
        <EmptyState icon={Film} title="No meetings yet">
          {status.data?.enabled
            ? "When an ENS meeting ends, its recordings appear here within a minute."
            : "The External Video Store is off on the central server."}
        </EmptyState>
      ) : (
        <Card className="overflow-hidden p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Meeting</TableHead>
                <TableHead className="hidden md:table-cell">Source</TableHead>
                <TableHead className="hidden lg:table-cell">Started</TableHead>
                <TableHead>Files</TableHead>
                <TableHead className="hidden sm:table-cell text-right">Size</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((c) => <CollectionRow key={c.id} c={c} onOpen={() => setOpenId(c.id)} />)}
            </TableBody>
          </Table>
        </Card>
      )}
      {q.data && rows.length > 0 && (
        <Pager className="mt-3" page={paged.page} pageSize={paged.pageSize} total={q.data.total} onPage={paged.setPage} onPageSize={paged.setPageSize} />
      )}
      <CollectionSheet id={openId} onClose={() => setOpenId(null)} />
    </div>
  )
}

function StatusStrip() {
  const { data } = useExtVideoStatus()
  if (!data) return null
  if (!data.enabled) {
    return (
      <div className="mb-4 flex items-start gap-2 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm">
        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" />
        <span>The External Video Store is off. Set <code>EXTVIDEO_ENABLED=true</code> (and the ENS key and origins) in the
          central server's <code>.env</code>, and <code>EXTVIDEO_ENABLED=true</code> on the storing media node.</span>
      </div>
    )
  }
  const nodes = data.nodes.filter((n) => n.enabled && n.chosen)
  const failed = data.counts.error ?? 0
  const active = (data.counts.pending ?? 0) + (data.counts.downloading ?? 0)
  return (
    <div className="mb-4 grid gap-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
      <Card className="flex-row items-center gap-3 p-3">
        <HardDrive className="size-5 text-muted-foreground" />
        <div className="min-w-0">
          <div className="font-medium">{formatBytes(data.stored_bytes)} stored</div>
          <div className="truncate text-xs text-muted-foreground">
            {nodes.length === 0 ? "No storing node reports in" : nodes.map((n) => `${n.name}: ${formatBytes(n.free_bytes)} free${n.online ? "" : " (offline)"}`).join(" · ")}
          </div>
        </div>
      </Card>
      <Card className="flex-row items-center gap-3 p-3">
        <Film className="size-5 text-muted-foreground" />
        <div>
          <div className="font-medium">{data.counts.completed ?? 0} files ready</div>
          <div className="text-xs text-muted-foreground">kept {data.ttl_days ? `${data.ttl_days} days` : "until deleted"}</div>
        </div>
      </Card>
      <Card className="flex-row items-center gap-3 p-3">
        {active ? <Loader2 className="size-5 animate-spin text-info" /> : <Download className="size-5 text-muted-foreground" />}
        <div>
          <div className="font-medium">{active} downloading</div>
          <div className={cn("text-xs", failed ? "text-danger" : "text-muted-foreground")}>{failed} failed</div>
        </div>
      </Card>
      <Card className="flex-row items-center gap-3 p-3">
        <div className={cn("size-2.5 rounded-full", data.ens_key_set && data.ens_origins.length ? "bg-success" : "bg-warning")} />
        <div className="min-w-0">
          <div className="font-medium">ENS {data.ens_key_set ? `key ${data.ens_key_fingerprint}` : "key not set"}</div>
          <div className="truncate text-xs text-muted-foreground">{data.ens_origins.join(", ") || "no download origin set"}</div>
        </div>
      </Card>
    </div>
  )
}

function CollectionRow({ c, onOpen }: { c: ExtVideoCollection; onOpen: () => void }) {
  return (
    <TableRow className="cursor-pointer" onClick={onOpen}>
      <TableCell className="max-w-0 w-full">
        <div className="truncate font-medium">{c.title || c.external_ref}</div>
        <div className="truncate text-xs text-muted-foreground">
          {c.external_ref} · {c.participant_count} participant{c.participant_count === 1 ? "" : "s"}
          <span className="lg:hidden"> · {when(c.started_at ?? c.created_at)}</span>
        </div>
      </TableCell>
      <TableCell className="hidden md:table-cell">
        <Badge variant="outline">{SOURCE_LABEL[c.source_system ?? ""] ?? c.source_system ?? c.source}</Badge>
      </TableCell>
      <TableCell className="hidden lg:table-cell whitespace-nowrap text-muted-foreground">{when(c.started_at ?? c.created_at)}</TableCell>
      <TableCell className="whitespace-nowrap">
        <span className="tabular-nums">{c.items_ready}/{c.items_total}</span>
        {c.items_active > 0 && <Loader2 className="ml-1.5 inline size-3.5 animate-spin text-info" />}
        {c.items_failed > 0 && <Badge className="ml-1.5 border-danger/30 bg-danger/15 text-danger" variant="outline">{c.items_failed} failed</Badge>}
      </TableCell>
      <TableCell className="hidden sm:table-cell text-right tabular-nums text-muted-foreground">{formatBytes(c.total_bytes)}</TableCell>
    </TableRow>
  )
}

function CollectionSheet({ id, onClose }: { id: number | null; onClose: () => void }) {
  const { can } = useAuth()
  const { api } = useCentral()
  const q = useExtVideoCollection(id)
  const retry = useRetryExtVideo()
  const remove = useDeleteExtVideo()
  const removeAll = useDeleteExtVideoCollection()
  const [playing, setPlaying] = useState<{ item: ExtVideoItem; url: string } | null>(null)
  const [confirm, setConfirm] = useState<{ kind: "item"; item: ExtVideoItem } | { kind: "all" } | null>(null)
  const manage = can(Perm.EXTVIDEO_MANAGE)
  const c = q.data
  const ens = c?.source === "ens"
  const va = useExtVideoVa(ens && c ? c.id : null)
  const vaByFile = latestJobs(va.data?.jobs)

  const play = async (item: ExtVideoItem) => {
    try {
      setPlaying({ item, url: (await fetchExtVideoLink(api, item.id)).url })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err))
    }
  }
  const download = async (item: ExtVideoItem) => {
    try {
      window.open((await fetchExtVideoLink(api, item.id, true)).url, "_blank", "noopener")
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <Sheet open={id != null} onOpenChange={(open) => { if (!open) { setPlaying(null); onClose() } }}>
      <SheetContent className="w-full overflow-y-auto pb-[env(safe-area-inset-bottom)] data-[side=right]:sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle className="pr-6">{c?.title || c?.external_ref || "Meeting"}</SheetTitle>
          <SheetDescription>
            {c ? `${c.external_ref} · ${SOURCE_LABEL[c.source_system ?? ""] ?? c.source_system ?? c.source}` : "Loading…"}
          </SheetDescription>
        </SheetHeader>
        {q.isLoading ? <Loading /> : q.error ? <ErrorState className="mx-4" error={q.error} /> : c && (
          <div className="flex flex-col gap-4 px-4 pb-4">
            {playing && (
              <div className="overflow-hidden rounded-lg border bg-black">
                <video key={playing.url} src={playing.url} controls autoPlay playsInline className="aspect-video w-full" />
                <div className="flex items-center justify-between gap-2 bg-card px-3 py-1.5 text-xs">
                  <span className="truncate">{fileLabel(playing.item)}</span>
                  <Button size="sm" variant="ghost" onClick={() => setPlaying(null)}>Close</Button>
                </div>
              </div>
            )}

            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
              <dt className="text-muted-foreground">Started</dt><dd>{when(c.started_at)}</dd>
              <dt className="text-muted-foreground">Ended</dt><dd>{when(c.ended_at)}</dd>
              <dt className="text-muted-foreground">Received</dt><dd>{when(c.created_at)}</dd>
              {c.created_by?.display_name || c.created_by?.username ? (
                <><dt className="text-muted-foreground">Created by</dt><dd>{String(c.created_by.display_name ?? c.created_by.username)}</dd></>
              ) : null}
              {c.alert?.message ? (
                <><dt className="text-muted-foreground">Alert</dt><dd>{String(c.alert.message)}{c.alert.event_type ? ` (${String(c.alert.event_type)})` : ""}</dd></>
              ) : null}
              {c.reason && <><dt className="text-muted-foreground">Ended by</dt><dd>{c.reason.replaceAll("_", " ")}</dd></>}
              {c.description && <><dt className="text-muted-foreground">Description</dt><dd className="whitespace-pre-wrap">{c.description}</dd></>}
            </dl>

            <section>
              <h3 className="mb-2 text-sm font-semibold">Files</h3>
              {c.files.length === 0 ? <p className="text-sm text-muted-foreground">No files.</p> : (
                <ul className="divide-y rounded-lg border">
                  {c.files.map((f) => (
                    <FileRow key={f.id} f={f} manage={manage} active={playing?.item.id === f.id} vaJob={vaByFile.get(f.id)}
                      onPlay={() => play(f)} onDownload={() => download(f)}
                      onRetry={() => retry.mutate(f.id)} onDelete={() => setConfirm({ kind: "item", item: f })} />
                  ))}
                </ul>
              )}
            </section>

            {ens && <VaSection c={c} manage={manage} label={fileLabel} />}

            {c.participants.length > 0 && (
              <section>
                <h3 className="mb-2 text-sm font-semibold">Participants ({c.participants.length})</h3>
                <Table>
                  <TableHeader>
                    <TableRow><TableHead>Name</TableHead><TableHead className="hidden sm:table-cell">Role</TableHead><TableHead>Joined</TableHead><TableHead className="hidden sm:table-cell">Left</TableHead></TableRow>
                  </TableHeader>
                  <TableBody>
                    {c.participants.map((p, i) => (
                      <TableRow key={`${String(p.identity ?? i)}`}>
                        <TableCell>{String(p.display_name ?? p.identity ?? "—")}</TableCell>
                        <TableCell className="hidden sm:table-cell text-muted-foreground">{String(p.role ?? "—")}</TableCell>
                        <TableCell className="whitespace-nowrap text-muted-foreground">{when(p.joined_at as string | undefined)}</TableCell>
                        <TableCell className="hidden sm:table-cell whitespace-nowrap text-muted-foreground">{when(p.left_at as string | undefined)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </section>
            )}

            {manage && (
              <div className="flex justify-end">
                <Button variant="outline" className="text-danger" onClick={() => setConfirm({ kind: "all" })}>
                  <Trash2 className="size-4" /> Delete meeting
                </Button>
              </div>
            )}
          </div>
        )}
        <ConfirmDialog
          open={confirm != null}
          onOpenChange={(open) => { if (!open) setConfirm(null) }}
          title={confirm?.kind === "all" ? "Delete this meeting?" : "Delete this file?"}
          description={confirm?.kind === "all"
            ? "Every file of this meeting is removed from the storing node. ENS keeps no copy once it has handed them over."
            : "The file is removed from the storing node."}
          confirmLabel="Delete"
          destructive
          onConfirm={() => {
            if (confirm?.kind === "all" && c) {
              removeAll.mutate(c.id)
              setPlaying(null)
            } else if (confirm?.kind === "item") {
              remove.mutate(confirm.item.id)
              if (playing?.item.id === confirm.item.id) setPlaying(null)
            }
            setConfirm(null)
          }}
        />
      </SheetContent>
    </Sheet>
  )
}

function fileLabel(f: ExtVideoItem): string {
  const scope = SCOPE[f.scope ?? ""]?.label ?? "File"
  return f.participant_name ? `${scope}: ${f.participant_name}` : scope
}

function FileRow({ f, manage, active, vaJob, onPlay, onDownload, onRetry, onDelete }: {
  f: ExtVideoItem; manage: boolean; active: boolean; vaJob?: ExtVideoVaJob
  onPlay: () => void; onDownload: () => void; onRetry: () => void; onDelete: () => void
}) {
  const Icon = SCOPE[f.scope ?? ""]?.icon ?? Video
  const ready = f.status === "completed"
  const progress = (f.status === "downloading" || f.status === "receiving") && f.size_expected ? Math.min(100, Math.round((f.received_bytes / f.size_expected) * 100)) : null
  return (
    <li className={cn("flex flex-col gap-2 p-3 sm:flex-row sm:items-center", active && "bg-accent/40")}>
      <div className="flex min-w-0 flex-1 items-start gap-3">
        <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{fileLabel(f)}</span>
            <Badge variant="outline" className={STATUS_TONE[f.status]}>
              {STATUS_LABEL[f.status] ?? f.status}{progress != null ? ` ${progress}%` : ""}
            </Badge>
            {vaJob && <VaJobBadge job={vaJob} />}
          </div>
          <div className="truncate text-xs text-muted-foreground" title={f.original_filename}>{f.original_filename}</div>
          <div className="text-xs text-muted-foreground">
            {formatBytes(f.size_bytes || f.size_expected)} · {seconds(f.duration_seconds)}
            {f.node_name ? ` · on ${f.node_name}` : ""}
            {f.status !== "completed" && f.attempts ? ` · try ${f.attempts}` : ""}
          </div>
          {f.status === "error" && f.last_error && <div className="mt-0.5 text-xs text-danger">{f.last_error}</div>}
        </div>
      </div>
      <div className="flex shrink-0 gap-1 self-end sm:self-center">
        {ready && <Button size="sm" variant={active ? "secondary" : "outline"} onClick={onPlay}><Play className="size-3.5" /> Play</Button>}
        {ready && <Button size="icon" variant="ghost" aria-label="Download" onClick={onDownload}><Download className="size-4" /></Button>}
        {manage && f.status === "error" && <Button size="sm" variant="outline" onClick={onRetry}><RotateCw className="size-3.5" /> Retry</Button>}
        {manage && <Button size="icon" variant="ghost" aria-label="Delete file" className="text-danger" onClick={onDelete}><Trash2 className="size-4" /></Button>}
      </div>
    </li>
  )
}
