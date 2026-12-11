import { Loader2, RotateCw, ScanSearch, Square } from "lucide-react"
import { useState } from "react"
import { useExtVideoVa, useRetryExtVideoVa, useSendExtVideoVa, useStopExtVideoVa } from "@/api/queries"
import type { ExtVideoCollectionDetail, ExtVideoItem, ExtVideoVaJob } from "@/api/types"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { fmtDateTime } from "@/lib/time"
import { cn } from "@/lib/utils"

/** ENS recordings -> Video Analytics (docs/ESSI-Service-doc/57_ENS_VA_ANALYTICS_PLAN.md): one VA job per chosen file,
 *  the main recording by default (the room composite already holds every participant: more files = duplicate alerts). */

const MODES = [
  { value: "anpr", label: "Number plates (ANPR)" },
  { value: "frs", label: "Faces (FRS)" },
  { value: "crowd", label: "Crowd" },
  { value: "abandoned", label: "Abandoned object" },
]
const JOB_TONE: Record<string, string> = {
  pending: "bg-muted text-muted-foreground", sending: "bg-info/15 text-info border-info/30",
  running: "bg-info/15 text-info border-info/30", done: "bg-success/15 text-success border-success/30",
  failed: "bg-danger/15 text-danger border-danger/30", cancelled: "bg-muted text-muted-foreground",
}
const JOB_LABEL: Record<string, string> = {
  pending: "Queued", sending: "Sending", running: "Analysing", done: "Done", failed: "Failed", cancelled: "Stopped",
}
const ACTIVE = ["pending", "sending", "running"]

function vaBadgeText(j: ExtVideoVaJob): string {
  const base = `VA ${JOB_LABEL[j.status] ?? j.status}`
  return j.detections != null && (j.status === "done" || j.status === "running") ? `${base} · ${j.detections}` : base
}

export function VaJobBadge({ job }: { job: ExtVideoVaJob }) {
  return (
    <Badge variant="outline" className={JOB_TONE[job.status]} title={job.last_error ?? job.process_id ?? undefined}>
      {ACTIVE.includes(job.status) && <Loader2 className="size-3 animate-spin" />} {vaBadgeText(job)}
    </Badge>
  )
}

/** Latest VA job of each file (for the file rows). */
export function latestJobs(jobs: ExtVideoVaJob[] | undefined): Map<string, ExtVideoVaJob> {
  const out = new Map<string, ExtVideoVaJob>()
  for (const j of jobs ?? []) if (j.item_id && !out.has(j.item_id)) out.set(j.item_id, j) // newest first
  return out
}

export function VaSection({ c, manage, label }: {
  c: ExtVideoCollectionDetail; manage: boolean; label: (f: ExtVideoItem) => string
}) {
  const q = useExtVideoVa(c.id)
  const retry = useRetryExtVideoVa()
  const stop = useStopExtVideoVa()
  const [open, setOpen] = useState(false)
  const enabled = q.data?.enabled ?? false
  const ready = c.files.filter((f) => f.status === "completed")
  const jobs = q.data?.jobs ?? []
  return (
    <section>
      <div className="mb-2 flex items-center gap-2">
        <h3 className="text-sm font-semibold">Video Analytics</h3>
        {manage && (
          <Button size="sm" variant="outline" className="ml-auto" disabled={!enabled || ready.length === 0}
            title={!enabled ? "Video Analytics is off (Settings → Integrations)" : ready.length === 0 ? "No stored file yet" : undefined}
            onClick={() => setOpen(true)}>
            <ScanSearch className="size-3.5" /> Send to VA
          </Button>
        )}
      </div>
      {jobs.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {enabled ? "Not sent to Video Analytics yet." : "Video Analytics is off on this server (Settings → Integrations)."}
        </p>
      ) : (
        <ul className="divide-y rounded-lg border text-sm">
          {jobs.map((j) => (
            <li key={j.id} className="flex flex-col gap-1 p-2.5 sm:flex-row sm:items-center sm:gap-3">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <VaJobBadge job={j} />
                  <span className="truncate">{j.filename ?? j.item_id}</span>
                </div>
                <div className="truncate text-xs text-muted-foreground">
                  {j.process_id} · {j.modes.join(", ")} · {fmtDateTime(new Date(j.created_at))}{j.created_by ? ` · ${j.created_by}` : ""}
                </div>
                {j.status === "failed" && j.last_error && <div className="text-xs text-danger">{j.last_error}</div>}
              </div>
              {manage && (
                <div className="flex shrink-0 gap-1 self-end sm:self-center">
                  {(j.status === "failed" || j.status === "cancelled") && (
                    <Button size="sm" variant="outline" disabled={retry.isPending} onClick={() => retry.mutate(j.id)}><RotateCw className="size-3.5" /> Retry</Button>
                  )}
                  {ACTIVE.includes(j.status) && (
                    <Button size="sm" variant="ghost" disabled={stop.isPending} onClick={() => stop.mutate(j.id)} title="Stop following (VA has no cancel)"><Square className="size-3.5" /> Stop</Button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {open && <SendDialog c={c} files={ready} label={label} sent={latestJobs(jobs)} onClose={() => setOpen(false)} />}
    </section>
  )
}

function mainFile(files: ExtVideoItem[]): ExtVideoItem | undefined {
  const pool = files.filter((f) => f.scope === "room_composite")
  return [...(pool.length ? pool : files)].sort((a, b) => (b.duration_seconds ?? 0) - (a.duration_seconds ?? 0))[0]
}

function SendDialog({ c, files, label, sent, onClose }: {
  c: ExtVideoCollectionDetail; files: ExtVideoItem[]; label: (f: ExtVideoItem) => string
  sent: Map<string, ExtVideoVaJob>; onClose: () => void
}) {
  const send = useSendExtVideoVa()
  const alert = (c.alert ?? {}) as Record<string, unknown>
  const text = (v: unknown) => (v == null ? "" : String(v))
  const [chosen, setChosen] = useState<Set<string>>(() => new Set(mainFile(files) ? [mainFile(files)!.id] : []))
  const [modes, setModes] = useState<Set<string>>(new Set(["anpr"]))
  const [backfill, setBackfill] = useState<"match" | "blacklist">("match")
  const [district, setDistrict] = useState(text(alert.district_name ?? alert.district))
  const [landmark, setLandmark] = useState(text(alert.landmark ?? alert.location_text ?? alert.location))
  const [rerun, setRerun] = useState(false)
  const toggle = (set: Set<string>, v: string, put: (s: Set<string>) => void) => {
    const next = new Set(set)
    if (next.has(v)) next.delete(v)
    else next.add(v)
    put(next)
  }
  const anySent = [...chosen].some((id) => sent.has(id))
  const submit = () => {
    const d = district.trim()
    send.mutate({
      id: c.id,
      body: {
        item_ids: [...chosen], modes: [...modes], backfill_type: backfill, generated_by: "SATARK", rerun,
        ...(d ? (/^\d+$/.test(d) ? { district: d } : { district_name: d }) : {}),
        ...(landmark.trim() ? { landmark: landmark.trim() } : {}),
      },
    }, { onSuccess: onClose })
  }
  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="max-h-[90vh] grid-cols-[minmax(0,1fr)] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Send to Video Analytics</DialogTitle>
          <DialogDescription>
            VA downloads each chosen file once and reports its detections. The whole-meeting recording already shows every
            participant: extra files are analysed again and can give duplicate alerts.
          </DialogDescription>
        </DialogHeader>
        <div className="flex min-w-0 flex-col gap-4 text-sm">
          <fieldset className="flex min-w-0 flex-col gap-2">
            <legend className="mb-1 font-medium">Files</legend>
            {files.map((f) => (
              <label key={f.id} className="flex min-w-0 items-start gap-2">
                <input type="checkbox" className="mt-0.5 size-4 shrink-0 accent-primary" checked={chosen.has(f.id)} onChange={() => toggle(chosen, f.id, setChosen)} />
                <span className="min-w-0 flex-1">
                  <span className="flex min-w-0 items-center gap-2">
                    <span className="truncate font-medium">{label(f)}</span>
                    {sent.has(f.id) && <span className="shrink-0"><VaJobBadge job={sent.get(f.id)!} /></span>}
                  </span>
                  <span className="block truncate text-xs text-muted-foreground" title={f.original_filename}>{f.original_filename}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <fieldset className="grid min-w-0 grid-cols-1 gap-1.5 sm:grid-cols-2">
            <legend className="mb-1 font-medium">Analytics</legend>
            {MODES.map((m) => (
              <label key={m.value} className="flex items-center gap-2">
                <input type="checkbox" className="size-4 accent-primary" checked={modes.has(m.value)} onChange={() => toggle(modes, m.value, setModes)} />
                {m.label}
              </label>
            ))}
          </fieldset>
          <div className="grid min-w-0 gap-3 sm:grid-cols-2">
            <div className="flex min-w-0 flex-col gap-1.5">
              <Label>Plate alerts</Label>
              <Select value={backfill} onValueChange={(v) => setBackfill(v as "match" | "blacklist")}>
                <SelectTrigger className="w-full min-w-0"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="match">Only watchlist plates (recommended)</SelectItem>
                  <SelectItem value="blacklist">Every plate, add to watchlist</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="flex min-w-0 flex-col gap-1.5">
              <Label htmlFor="va-district">District</Label>
              <Input id="va-district" value={district} onChange={(e) => setDistrict(e.target.value)} placeholder="Name or VA district id" />
            </div>
            <div className="flex min-w-0 flex-col gap-1.5 sm:col-span-2">
              <Label htmlFor="va-landmark">Landmark</Label>
              <Input id="va-landmark" value={landmark} onChange={(e) => setLandmark(e.target.value)} placeholder="Where the video was taken" />
            </div>
          </div>
          {backfill === "blacklist" && (
            <p className="rounded-md border border-warning/40 bg-warning/10 p-2 text-xs">Every plate VA reads in these files is added to its live watchlist.</p>
          )}
          {anySent && (
            <label className="flex items-start gap-2">
              <input type="checkbox" className="mt-0.5 size-4 shrink-0 accent-primary" checked={rerun} onChange={(e) => setRerun(e.target.checked)} />
              <span>Analyse again <span className="text-muted-foreground">(a file already sent gets a new pass; otherwise its existing job is kept)</span></span>
            </label>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button disabled={chosen.size === 0 || modes.size === 0 || send.isPending} onClick={submit} className={cn(send.isPending && "opacity-80")}>
            {send.isPending ? <Loader2 className="size-4 animate-spin" /> : <ScanSearch className="size-4" />}
            Send {chosen.size} file{chosen.size === 1 ? "" : "s"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
