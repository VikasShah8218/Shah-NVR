import { Loader2, Search, X } from "lucide-react"
import { useState } from "react"
import { useCamerasByIds, useCreatePackage, useEstimatePackage } from "@/api/queries"
import type { ExportMode, PackageCreate, PackageEstimate } from "@/api/types"
import { CameraPicker } from "@/components/CameraPicker"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { formatBytes, formatDuration } from "@/lib/format"

/** Evidence export (docs/EVIDENCE_EXPORT_PLAN.md E1): several cameras x a long range, 1 h files, one ZIP with a
 *  manifest of SHA-256 hashes. No case management: one free-text reference. */

const MAX_CAMERAS = 16
const MAX_HOURS = 168

const localValue = (date: Date) => new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)

export function EvidenceExportDialog({ open, onOpenChange, initialCameraIds = [], initialStart, initialEnd, onCreated }: {
  open: boolean
  onOpenChange: (value: boolean) => void
  initialCameraIds?: number[]
  initialStart?: Date
  initialEnd?: Date
  onCreated?: (id: string) => void
}) {
  const estimate = useEstimatePackage()
  const create = useCreatePackage()
  const [cameraIds, setCameraIdsRaw] = useState<number[]>(initialCameraIds)
  // the parent mounts this dialog only while it is open, so these start fresh each time
  const [start, setStartRaw] = useState(() => localValue(initialStart ?? new Date(Date.now() - 3_600_000)))
  const [end, setEndRaw] = useState(() => localValue(initialEnd ?? new Date()))
  const [opened] = useState(() => Date.now())
  const [mode, setModeRaw] = useState<ExportMode>("original")
  const [quality, setQuality] = useState<"high" | "balanced" | "small">("balanced")
  const [reference, setReference] = useState("")
  const [result, setResult] = useState<PackageEstimate | null>(null)
  const cameras = useCamerasByIds(cameraIds)
  const names = new Map((cameras.data ?? []).map((c) => [c.id, c.name]))

  // any change makes the coverage check stale
  const setCameraIds = (f: (ids: number[]) => number[]) => { setCameraIdsRaw(f); setResult(null) }
  const setStart = (v: string) => { setStartRaw(v); setResult(null) }
  const setEnd = (v: string) => { setEndRaw(v); setResult(null) }
  const setMode = (v: ExportMode) => { setModeRaw(v); setResult(null) }

  const from = new Date(start), to = new Date(end)
  const hours = (to.getTime() - from.getTime()) / 3_600_000
  const problem = cameraIds.length === 0 ? "Choose at least one camera."
    : cameraIds.length > MAX_CAMERAS ? `At most ${MAX_CAMERAS} cameras.`
    : !(hours > 0) ? "The end must be after the start."
    : hours > MAX_HOURS ? `At most ${MAX_HOURS / 24} days.`
    : to.getTime() > opened + 60_000 ? "The end cannot be in the future." : null
  const body = (): PackageCreate => ({
    camera_ids: cameraIds, profile: "main", start_time: from.toISOString(), end_time: to.toISOString(), mode,
    reference: reference.trim() || null, quality, video_codec: "h264", processor: "auto", max_height: 0, max_fps: 0,
    include_audio: true, audio_bitrate_kbps: 128,
  })

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Evidence export</DialogTitle>
          <DialogDescription>
            Several cameras over hours or days, in one ZIP: one folder per camera, one file per hour, and a manifest
            with each file's SHA-256 hash and the recording gaps. Original quality keeps the recording as it is.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4">
          <div className="grid gap-1.5">
            <Label>Cameras ({cameraIds.length}/{MAX_CAMERAS})</Label>
            <div className="flex flex-wrap gap-1.5">
              {cameraIds.map((id) => (
                <span key={id} className="flex items-center gap-1 rounded-md border bg-muted/40 py-0.5 pr-1 pl-2 text-sm">
                  {names.get(id) ?? `Camera #${id}`}
                  <button type="button" aria-label="Remove" className="rounded p-0.5 hover:bg-accent"
                    onClick={() => setCameraIds((ids) => ids.filter((x) => x !== id))}><X className="size-3.5" /></button>
                </span>
              ))}
              {cameraIds.length < MAX_CAMERAS && (
                <CameraPicker className="w-56" value={null} label="Add a camera…" selected={(id) => cameraIds.includes(id)}
                  onChange={(c) => setCameraIds((ids) => (ids.includes(c.id) ? ids : [...ids, c.id]))} />
              )}
            </div>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="grid gap-1.5"><Label>From</Label><Input type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} /></div>
            <div className="grid gap-1.5"><Label>To</Label><Input type="datetime-local" value={end} onChange={(e) => setEnd(e.target.value)} /></div>
            <div className="grid gap-1.5">
              <Label>Quality</Label>
              <Select value={mode} onValueChange={(v) => setMode(v as ExportMode)}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="original">Original (as recorded, for evidence)</SelectItem>
                  <SelectItem value="compressed">Compressed H.264 (smaller)</SelectItem>
                </SelectContent>
              </Select>
            </div>
            {mode === "compressed" && (
              <div className="grid gap-1.5">
                <Label>Compression</Label>
                <Select value={quality} onValueChange={(v) => setQuality(v as typeof quality)}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="high">High quality</SelectItem>
                    <SelectItem value="balanced">Balanced</SelectItem>
                    <SelectItem value="small">Small file</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            )}
          </div>
          <div className="grid gap-1.5">
            <Label>Reference (optional)</Label>
            <Input maxLength={200} placeholder="e.g. SIA-K FIR 02/2026, letter 7240-43" value={reference}
              onChange={(e) => setReference(e.target.value)} />
            <span className="text-xs text-muted-foreground">Written into the package and the audit log.</span>
          </div>

          {result && (
            <div className="rounded-lg border">
              <div className="flex flex-wrap gap-x-4 gap-y-1 border-b px-3 py-2 text-sm">
                <span><b>{result.parts}</b> files</span>
                <span>about <b>{formatBytes(result.bytes)}</b></span>
                <span><b>{formatDuration(result.recorded_seconds * 1000)}</b> recorded</span>
              </div>
              <ul className="divide-y text-sm">
                {result.cameras.map((c) => {
                  const gap = c.gaps.reduce((n, g) => n + g.seconds, 0)
                  return (
                    <li key={c.camera_id} className="flex flex-wrap items-center gap-x-3 px-3 py-1.5">
                      <span className="min-w-0 flex-1 truncate font-medium">{c.name}</span>
                      {!c.recorded ? <span className="text-danger">profile not recorded</span> : c.parts === 0
                        ? <span className="text-danger">no recording in this period</span>
                        : <>
                          <span className="text-muted-foreground">{c.parts} files · {formatBytes(c.bytes)}</span>
                          {gap > 1 && <span className="text-warning">gaps {formatDuration(gap * 1000)}</span>}
                        </>}
                    </li>
                  )
                })}
              </ul>
            </div>
          )}
          {problem && <p className="text-xs text-danger">{problem}</p>}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button variant="outline" disabled={!!problem || estimate.isPending} onClick={() => estimate.mutate(body(), { onSuccess: setResult })}>
            {estimate.isPending ? <Loader2 className="size-4 animate-spin" /> : <Search className="size-4" />} Check coverage
          </Button>
          <Button disabled={!!problem || create.isPending}
            onClick={() => create.mutate(body(), { onSuccess: (p) => { onOpenChange(false); onCreated?.(p.id) } })}>
            {create.isPending && <Loader2 className="size-4 animate-spin" />} Queue export
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
