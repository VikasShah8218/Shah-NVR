import { AlertTriangle, Brain, CircleStop, Download, MapPin, MonitorPlay, Play, Radio, RotateCw, Search, Smartphone, Square, Trash2, Upload, WifiOff } from "lucide-react"
import { useState } from "react"
import { Link } from "react-router"
import { toast } from "sonner"
import {
  fetchExtVideoLink,
  useCentral,
  useDeleteFieldBroadcast,
  useEndFieldBroadcast,
  useFieldBroadcast,
  useFieldBroadcasts,
  useFieldStatus,
  useRetryFieldJob,
  useRunFieldAnalytics,
  useStopFieldJob,
} from "@/api/queries"
import type { FieldBroadcast, FieldBroadcastDetail, FieldClip, FieldJob } from "@/api/types"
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

/** Field Streams (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md): phones, drones and body cams push a live broadcast,
 *  then the full clip; the report puts it on the GIS map and can send the clip to Video Analytics. */

const STATES = [
  { value: "open", label: "Open (live / waiting)" },
  { value: "all", label: "All" },
  { value: "live", label: "Live" },
  { value: "reconnecting", label: "Reconnecting" },
  { value: "waiting", label: "Waiting" },
  { value: "ended", label: "Ended" },
  { value: "closed", label: "Closed" },
]

/** Why the live ended (plan 55). */
const END_REASON: Record<string, string> = {
  report: "Stopped by the field user",
  released: "Field app closed the session",
  heartbeat_lost: "Field app went silent",
  operator: "Ended by an operator",
  no_video: "No video arrived",
  reconnect_timeout: "Did not reconnect in time",
}

const STATE_TONE: Record<string, string> = {
  live: "bg-success/15 text-success border-success/30",
  reconnecting: "bg-warning/15 text-warning border-warning/40",
  waiting: "bg-muted text-muted-foreground",
  ended: "bg-muted text-muted-foreground",
  closed: "bg-muted text-muted-foreground",
}
const JOB_TONE: Record<string, string> = {
  done: "bg-success/15 text-success border-success/30",
  running: "bg-info/15 text-info border-info/30",
  sending: "bg-info/15 text-info border-info/30",
  pending: "bg-muted text-muted-foreground",
  failed: "bg-danger/15 text-danger border-danger/30",
  cancelled: "bg-muted text-muted-foreground",
}
const CLIP_LABEL: Record<string, string> = { receiving: "Uploading", completed: "Ready", error: "Failed", pending: "Waiting" }

const when = (iso?: string | null) => (iso ? fmtDateTime(new Date(iso)) : "—")

function duration(value?: number | null): string {
  if (!value) return "—"
  const s = Math.round(value)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = s % 60
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`
}

function title(b: FieldBroadcast): string {
  return b.username || b.label || b.device_name || b.id
}

export function FieldStreamsPage() {
  const paged = usePaged({ sizeKey: "field", size: 25 })
  const [state, setState] = useState("open")
  const [openId, setOpenId] = useState<string | null>(null)
  const q = useFieldBroadcasts({
    state: state === "all" ? undefined : state, q: paged.query || undefined, limit: paged.limit, offset: paged.offset,
  })
  useClampPage(paged, q.data?.total)
  const rows = q.data?.items ?? []

  return (
    <div>
      <PageHeader
        title="Field streams"
        description="Live video pushed in by phones, drones and body cams (Satark and other apps), the clips they upload, and what was sent to the GIS map and Video Analytics."
        actions={
          <>
            <div className="relative w-full sm:w-56">
              <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
              <Input className="pl-8" placeholder="Officer, device, name" value={paged.search} onChange={(e) => paged.setSearch(e.target.value)} />
            </div>
            <Select value={state} onValueChange={(v) => { setState(v); paged.setPage(1) }}>
              <SelectTrigger className="w-full sm:w-52" aria-label="State"><SelectValue /></SelectTrigger>
              <SelectContent>{STATES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}</SelectContent>
            </Select>
          </>
        }
      />

      <StatusStrip />

      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : rows.length === 0 ? (
        <EmptyState icon={Smartphone} title={state === "open" ? "Nobody is broadcasting" : "No broadcasts"}>
          {state === "open" ? "When a phone starts a live broadcast it appears here and on the Live page." : "Nothing matches these filters."}
        </EmptyState>
      ) : (
        <Card className="overflow-hidden p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Broadcast</TableHead>
                <TableHead>State</TableHead>
                <TableHead className="hidden lg:table-cell">Started</TableHead>
                <TableHead className="hidden md:table-cell">Live</TableHead>
                <TableHead className="hidden sm:table-cell">Clip</TableHead>
                <TableHead className="hidden md:table-cell">GIS / VA</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((b) => (
                <TableRow key={b.id} className="cursor-pointer" onClick={() => setOpenId(b.id)}>
                  <TableCell className="max-w-0 w-full">
                    <div className="truncate font-medium">{title(b)}</div>
                    <div className="truncate text-xs text-muted-foreground">
                      {b.source}{b.device_name ? ` · ${b.device_name}` : ""}{b.camera_name ? ` · ${b.camera_name}` : ""}
                    </div>
                  </TableCell>
                  <TableCell>
                    <StateBadge state={b.state} />
                    {b.end_reason && <div className="mt-0.5 whitespace-nowrap text-[11px] text-muted-foreground">{END_REASON[b.end_reason] ?? b.end_reason}</div>}
                  </TableCell>
                  <TableCell className="hidden lg:table-cell whitespace-nowrap text-muted-foreground">{when(b.started_at)}</TableCell>
                  <TableCell className="hidden md:table-cell whitespace-nowrap tabular-nums text-muted-foreground">
                    {duration(b.live_seconds)}{b.drops ? <span className="ml-1 text-warning" title="Connection drops">· {b.drops}×</span> : null}
                  </TableCell>
                  <TableCell className="hidden sm:table-cell whitespace-nowrap text-muted-foreground">{b.clip_status ? CLIP_LABEL[b.clip_status] ?? b.clip_status : "—"}</TableCell>
                  <TableCell className="hidden md:table-cell whitespace-nowrap">
                    <JobDot label="GIS" status={b.gis_status} /> <JobDot label="VA" status={b.va_status} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      )}
      {q.data && rows.length > 0 && (
        <Pager className="mt-3" page={paged.page} pageSize={paged.pageSize} total={q.data.total} onPage={paged.setPage} onPageSize={paged.setPageSize} />
      )}
      <BroadcastSheet id={openId} onClose={() => setOpenId(null)} />
    </div>
  )
}

function StateBadge({ state }: { state: string }) {
  return (
    <Badge variant="outline" className={cn("capitalize", STATE_TONE[state], state === "reconnecting" && "animate-pulse")}>
      {state === "live" && <span className="mr-1 size-1.5 rounded-full bg-success" />}{state}
    </Badge>
  )
}

function JobDot({ label, status }: { label: string; status?: string | null }) {
  if (!status) return <span className="text-xs text-muted-foreground">{label} —</span>
  return <Badge variant="outline" className={cn("text-[11px]", JOB_TONE[status])}>{label} {status}</Badge>
}

function StatusStrip() {
  const { data } = useFieldStatus()
  if (!data) return null
  if (!data.enabled) {
    return (
      <div className="mb-4 flex items-start gap-2 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm">
        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" />
        <span>Field streams are off. Set <code>FIELD_ENABLED=true</code> in the central server's <code>.env</code> (and
          <code> EXTVIDEO_ENABLED=true</code> for the clips), then give an API client the "Push video" right.</span>
      </div>
    )
  }
  return (
    <div className="mb-4 grid gap-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
      <Card className="flex-row items-center gap-3 p-3">
        <Radio className={cn("size-5", data.live ? "text-success" : "text-muted-foreground")} />
        <div>
          <div className="font-medium">{data.live} live</div>
          <div className={cn("text-xs", data.reconnecting ? "text-warning" : "text-muted-foreground")}>{data.reconnecting} reconnecting · {data.today} today</div>
        </div>
      </Card>
      <Card className="flex-row items-center gap-3 p-3">
        <Upload className={cn("size-5", data.uploads_active ? "text-info" : "text-muted-foreground")} />
        <div>
          <div className="font-medium">{data.uploads_active} uploading</div>
          <div className="text-xs text-muted-foreground">{data.analytics_running} in analysis</div>
        </div>
      </Card>
      <Card className="flex-row items-center gap-3 p-3">
        <Brain className="size-5 text-muted-foreground" />
        <div className="min-w-0">
          <div className="font-medium">GIS {data.gis_enabled ? "on" : "off"} · VA {data.va_enabled ? (data.va_login ? "on" : "on, no login") : "off"}</div>
          <div className={cn("text-xs", data.hook_failures ? "text-danger" : "text-muted-foreground")}>{data.hook_failures} failed hand-offs</div>
        </div>
      </Card>
      <Card className="flex-row items-center gap-3 p-3">
        <div className={cn("size-2.5 rounded-full", !data.satark_enabled ? "bg-muted-foreground" : data.satark_client ? "bg-success" : "bg-warning")} />
        <div className="min-w-0">
          <div className="font-medium">Satark {data.satark_enabled ? `on (${data.satark_auth_mode})` : "off"}</div>
          <div className="truncate text-xs text-muted-foreground">
            {data.satark_enabled && !data.satark_client ? "create the API client \"satark\" with Push video" : `${data.publish_clients} app${data.publish_clients === 1 ? "" : "s"} may push video`}
          </div>
        </div>
      </Card>
    </div>
  )
}

function BroadcastSheet({ id, onClose }: { id: string | null; onClose: () => void }) {
  const { can } = useAuth()
  const { api } = useCentral()
  const q = useFieldBroadcast(id)
  const end = useEndFieldBroadcast()
  const remove = useDeleteFieldBroadcast()
  const run = useRunFieldAnalytics()
  const retry = useRetryFieldJob()
  const stop = useStopFieldJob()
  const [playing, setPlaying] = useState<{ clip: FieldClip; url: string } | null>(null)
  const [confirm, setConfirm] = useState<"end" | "delete" | null>(null)
  const manage = can(Perm.FIELD_MANAGE)
  const b = q.data

  const open = async (clip: FieldClip, download = false) => {
    try {
      const { url } = await fetchExtVideoLink(api, clip.id, download)
      if (download) window.open(url, "_blank", "noopener")
      else setPlaying({ clip, url })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <Sheet open={id != null} onOpenChange={(o) => { if (!o) { setPlaying(null); onClose() } }}>
      <SheetContent className="w-full overflow-y-auto pb-[env(safe-area-inset-bottom)] data-[side=right]:sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle className="flex items-center gap-2 pr-6">{b ? title(b) : "Broadcast"} {b && <StateBadge state={b.state} />}</SheetTitle>
          <SheetDescription>{b ? `${b.source} · ${b.id}` : "Loading…"}</SheetDescription>
        </SheetHeader>
        {q.isLoading ? <Loading /> : q.error ? <ErrorState className="mx-4" error={q.error} /> : b && (
          <div className="flex flex-col gap-4 px-4 pb-4">
            {playing && (
              <div className="overflow-hidden rounded-lg border bg-black">
                <video key={playing.url} src={playing.url} controls autoPlay playsInline className="aspect-video w-full" />
                <div className="flex items-center justify-between gap-2 bg-card px-3 py-1.5 text-xs">
                  <span className="truncate">{playing.clip.filename}</span>
                  <Button size="sm" variant="ghost" onClick={() => setPlaying(null)}>Close</Button>
                </div>
              </div>
            )}

            <div className="flex flex-wrap gap-2">
              {b.camera_id != null && (b.state === "live" || b.state === "reconnecting" || b.state === "waiting") && (
                <Button asChild size="sm" variant="outline"><Link to={`/cameras/${b.camera_id}`}><MonitorPlay className="size-4" /> Watch live</Link></Button>
              )}
              {b.camera_id != null && (
                <Button asChild size="sm" variant="outline"><Link to={`/playback?camera=${b.camera_id}&t=${new Date(b.first_live_at ?? b.started_at).toISOString()}`}><Play className="size-4" /> Recording</Link></Button>
              )}
            </div>

            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
              <dt className="text-muted-foreground">Device</dt><dd>{[b.device_name, b.device_id].filter(Boolean).join(" · ") || "—"}</dd>
              <dt className="text-muted-foreground">Started</dt><dd>{when(b.started_at)}</dd>
              <dt className="text-muted-foreground">First video</dt><dd>{when(b.first_live_at)}</dd>
              <dt className="text-muted-foreground">Ended</dt><dd>{when(b.ended_at)}</dd>
              <dt className="text-muted-foreground">Ended by</dt><dd>{b.end_reason ? END_REASON[b.end_reason] ?? b.end_reason : "—"}</dd>
              <dt className="text-muted-foreground">Live time</dt><dd>{duration(b.live_seconds)}{b.drops ? ` · ${b.drops} drop${b.drops === 1 ? "" : "s"}` : ""}</dd>
              <dt className="text-muted-foreground">Node</dt><dd>{b.node_name ?? "—"}</dd>
              {b.camera_name && <><dt className="text-muted-foreground">Name</dt><dd className="font-mono text-xs leading-5">{b.camera_name}</dd></>}
            </dl>

            <Report report={b.report} />

            <section>
              <h3 className="mb-2 text-sm font-semibold">Clips</h3>
              {b.clips.length === 0 ? <p className="text-sm text-muted-foreground">No clip uploaded yet.</p> : (
                <ul className="divide-y rounded-lg border">
                  {b.clips.map((c) => (
                    <li key={c.id} className={cn("flex flex-col gap-2 p-3 sm:flex-row sm:items-center", playing?.clip.id === c.id && "bg-accent/40")}>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate font-medium">{c.filename}</span>
                          <Badge variant="outline" className={JOB_TONE[c.status === "completed" ? "done" : c.status === "error" ? "failed" : "running"]}>
                            {CLIP_LABEL[c.status] ?? c.status}
                            {c.status === "receiving" && c.size_expected ? ` ${Math.min(100, Math.round((c.received_bytes / c.size_expected) * 100))}%` : ""}
                          </Badge>
                        </div>
                        <div className="text-xs text-muted-foreground">
                          {formatBytes(c.size_bytes || c.size_expected)} · {duration(c.duration_seconds)}{c.expires_at ? ` · kept until ${when(c.expires_at)}` : ""}
                        </div>
                        {c.last_error && <div className="text-xs text-danger">{c.last_error}</div>}
                      </div>
                      {c.status === "completed" && (
                        <div className="flex shrink-0 gap-1 self-end sm:self-center">
                          <Button size="sm" variant="outline" onClick={() => open(c)}><Play className="size-3.5" /> Play</Button>
                          <Button size="icon" variant="ghost" aria-label="Download" onClick={() => open(c, true)}><Download className="size-4" /></Button>
                          {manage && (
                            <Button size="sm" variant="outline" disabled={run.isPending}
                              onClick={() => run.mutate({ itemId: c.id, rerun: b.jobs.some((j) => j.kind === "va" && j.status === "done") })}>
                              <Brain className="size-3.5" /> Analyse
                            </Button>
                          )}
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section>
              <h3 className="mb-2 text-sm font-semibold">Hand-offs</h3>
              {b.jobs.length === 0 ? <p className="text-sm text-muted-foreground">Nothing sent to GIS or Video Analytics.</p> : (
                <ul className="divide-y rounded-lg border">
                  {b.jobs.map((j) => <JobRow key={j.id} j={j} manage={manage} onRetry={() => retry.mutate(j.id)} onStop={() => stop.mutate(j.id)} />)}
                </ul>
              )}
            </section>

            <Sessions b={b} />

            {manage && (
              <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
                {(b.state === "live" || b.state === "reconnecting" || b.state === "waiting") && (
                  <Button variant="outline" onClick={() => setConfirm("end")}><CircleStop className="size-4" /> End broadcast</Button>
                )}
                <Button variant="outline" className="text-danger" onClick={() => setConfirm("delete")}><Trash2 className="size-4" /> Delete</Button>
              </div>
            )}
          </div>
        )}
        <ConfirmDialog
          open={confirm != null}
          onOpenChange={(o) => { if (!o) setConfirm(null) }}
          title={confirm === "end" ? "End this broadcast?" : "Delete this broadcast?"}
          description={confirm === "end"
            ? "The phone's stream is cut and a reconnect starts a new broadcast. The recording and any clip are kept."
            : "The mobile camera, its recordings and the uploaded clips are removed. GIS and Video Analytics keep what they already have."}
          confirmLabel={confirm === "end" ? "End" : "Delete"}
          destructive={confirm === "delete"}
          onConfirm={() => {
            if (b && confirm === "end") end.mutate(b.id)
            if (b && confirm === "delete") { remove.mutate(b.id); onClose() }
            setConfirm(null)
          }}
        />
      </SheetContent>
    </Sheet>
  )
}

function Report({ report }: { report: FieldBroadcastDetail["report"] }) {
  if (!report) return <p className="text-sm text-muted-foreground">No report yet (the officer sends it when the broadcast ends).</p>
  const r = report as Record<string, unknown>
  const s = (k: string) => (r[k] == null || r[k] === "" ? null : String(r[k]))
  const lat = r.location_lat as number | null | undefined
  const lon = r.location_lon as number | null | undefined
  return (
    <section>
      <h3 className="mb-2 text-sm font-semibold">Report</h3>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 rounded-lg border p-3 text-sm">
        {s("username") && <><dt className="text-muted-foreground">Officer</dt><dd>{s("username")}{s("user_id") ? ` (#${s("user_id")})` : ""}</dd></>}
        {s("purpose") && <><dt className="text-muted-foreground">Purpose</dt><dd>{s("purpose")}</dd></>}
        {(lat != null && lon != null) && (
          <><dt className="text-muted-foreground">Location</dt>
            <dd className="flex items-center gap-1"><MapPin className="size-3.5 text-muted-foreground" />
              {[s("location_text"), s("landmark"), s("district_name") ?? s("district")].filter(Boolean).join(" · ") || "—"}
              <span className="text-xs text-muted-foreground tabular-nums">({lat.toFixed(5)}, {lon.toFixed(5)})</span>
            </dd></>
        )}
        <dt className="text-muted-foreground">Analytics</dt>
        <dd>{r.require_analytics ? `asked: ${((r.analytics_types as string[] | undefined) ?? []).join(", ") || "default"}` : "not asked"}</dd>
        {r.blacklisted_vehicle ? <><dt className="text-muted-foreground">Vehicle</dt><dd className="text-danger">Blacklisted {s("blacklisted_vehicle_number") ?? ""}</dd></> : null}
        {s("notes") && <><dt className="text-muted-foreground">Notes</dt><dd className="whitespace-pre-wrap">{s("notes")}</dd></>}
      </dl>
    </section>
  )
}

function JobRow({ j, manage, onRetry, onStop }: { j: FieldJob; manage: boolean; onRetry: () => void; onStop: () => void }) {
  return (
    <li className="flex flex-col gap-2 p-3 sm:flex-row sm:items-center">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{j.kind === "gis" ? "GIS map" : "Video Analytics"}</span>
          <Badge variant="outline" className={JOB_TONE[j.status]}>{j.status}</Badge>
          {j.kind === "va" && j.modes.length > 0 && <span className="text-xs text-muted-foreground">{j.modes.join(", ")}</span>}
          {j.detections != null && <span className="text-xs text-muted-foreground">{j.detections} detections</span>}
        </div>
        <div className="truncate text-xs text-muted-foreground">
          {j.process_id ?? "—"} · {j.trigger ?? "auto"}{j.created_by ? ` by ${j.created_by}` : ""} · {when(j.created_at)}
          {j.attempts > 1 ? ` · try ${j.attempts}` : ""}{j.status === "pending" && j.next_try_at ? ` · next ${when(j.next_try_at)}` : ""}
        </div>
        {j.last_error && <div className="text-xs text-danger">{j.last_error}</div>}
      </div>
      {manage && (
        <div className="flex shrink-0 gap-1 self-end sm:self-center">
          {(j.status === "failed" || j.status === "cancelled") && <Button size="sm" variant="outline" onClick={onRetry}><RotateCw className="size-3.5" /> Retry</Button>}
          {j.kind === "va" && (j.status === "running" || j.status === "pending" || j.status === "sending") && (
            <Button size="sm" variant="outline" onClick={onStop}><Square className="size-3.5" /> Stop</Button>
          )}
        </div>
      )}
    </li>
  )
}

function Sessions({ b }: { b: FieldBroadcastDetail }) {
  if (b.sessions.length === 0) return null
  return (
    <section>
      <h3 className="mb-2 text-sm font-semibold">Connections ({b.sessions.length})</h3>
      <ul className="divide-y rounded-lg border text-sm">
        {b.sessions.map((s, i) => (
          <li key={s.id} className="flex items-center gap-2 px-3 py-2">
            {s.released_at ? <WifiOff className="size-3.5 text-muted-foreground" /> : <Radio className="size-3.5 text-success" />}
            <span className="min-w-0 flex-1 truncate">#{i + 1} · {when(s.created_at)}</span>
            <span className="text-xs text-muted-foreground">{s.released_at ? (s.release_reason ?? "released").replaceAll("_", " ") : "open"}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}
