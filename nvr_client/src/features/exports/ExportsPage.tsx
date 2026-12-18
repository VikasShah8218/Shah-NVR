import { Ban, Check, Download, FileArchive, Plus, RotateCw, ShieldCheck } from "lucide-react"
import { useState } from "react"
import { useSearchParams } from "react-router"
import { packageDownloadUrl } from "@/api/client"
import { useEvidenceKey, useExportPackage, useExportPackages, useNodes, usePackageAction } from "@/api/queries"
import { ConfirmDialog, EmptyState, ErrorState, Loading, PageHeader } from "@/components/common"
import { Pager } from "@/components/Pager"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Progress } from "@/components/ui/progress"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { formatBytes, formatDuration } from "@/lib/format"
import { playbackAccess, useNodeAccessMap } from "@/lib/nodeAccess"
import { useSettings } from "@/lib/settings"
import { fmtDateTime } from "@/lib/time"
import { useClampPage, usePaged } from "@/lib/usePaged"
import { cn } from "@/lib/utils"
import { EvidenceExportDialog } from "./EvidenceExportDialog"

/** Evidence exports (docs/EVIDENCE_EXPORT_PLAN.md E1): packages of several cameras x hours / days, one ZIP each. */

const STATE: Record<string, { label: string; tone: string }> = {
  QUEUED: { label: "Queued", tone: "bg-muted text-muted-foreground" },
  RUNNING: { label: "Exporting", tone: "bg-info/15 text-info border-info/30" },
  ASSEMBLING: { label: "Building ZIP", tone: "bg-info/15 text-info border-info/30" },
  READY: { label: "Ready", tone: "bg-success/15 text-success border-success/30" },
  PARTIAL: { label: "Some parts failed", tone: "bg-warning/15 text-warning border-warning/40" },
  FAILED: { label: "Failed", tone: "bg-danger/15 text-danger border-danger/30" },
  CANCELLED: { label: "Cancelled", tone: "bg-muted text-muted-foreground" },
  EXPIRED: { label: "Expired", tone: "bg-muted text-muted-foreground" },
}
const ACTIVE = new Set(["QUEUED", "RUNNING", "ASSEMBLING"])
const when = (iso?: string | null) => (iso ? fmtDateTime(new Date(iso)) : "—")

function StateBadge({ state }: { state: string }) {
  const s = STATE[state] ?? { label: state, tone: "" }
  return <Badge variant="outline" className={cn("whitespace-nowrap", s.tone)}>{s.label}</Badge>
}

function useDownloadAccess(nodeId: number | null) {
  const { settings } = useSettings()
  const nodes = useNodes()
  const detected = useNodeAccessMap(nodes.data ?? [])
  return playbackAccess(nodes.data ?? [], nodeId == null ? [] : [nodeId], settings.nodeAccess, detected.data)
}

export function ExportsPage() {
  const [params, setParams] = useSearchParams()
  const paged = usePaged({ sizeKey: "exports", size: 25 })
  const q = useExportPackages({ limit: paged.limit, offset: paged.offset })
  useClampPage(paged, q.data?.total)
  const [openId, setOpenId] = useState<string | null>(null)
  const preset = params.get("camera")
  const [creating, setCreating] = useState(params.get("new") === "1")
  const rows = q.data?.items ?? []
  const key = useEvidenceKey()

  return (
    <div>
      <PageHeader
        title="Exports"
        description="Several cameras over hours or days in one signed ZIP (manifest with SHA-256 hashes, signature, verify tool). Quick clips of one camera are on the Playback page."
        actions={<Button onClick={() => setCreating(true)}><Plus className="size-4" /> Evidence export</Button>}
      />
      {key.data && (
        <p className="mb-3 flex items-start gap-2 text-xs text-muted-foreground" data-testid="key-fingerprint">
          <ShieldCheck className="mt-0.5 size-3.5 shrink-0" />
          <span>
            Packages are signed by this NVR. Signing key fingerprint:{" "}
            <span className="font-mono text-foreground">{key.data.fingerprint}</span>. Give it to receivers: they check a
            package with <span className="font-mono">python verify_export.py &lt;zip&gt; --fingerprint "…"</span> (the
            tool is inside every ZIP).
          </span>
        </p>
      )}
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : rows.length === 0 ? (
        <EmptyState icon={FileArchive} title="No evidence exports yet">
          Choose cameras and a period; each camera gets a folder with one file per hour.
        </EmptyState>
      ) : (
        <Card className="overflow-hidden p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Reference</TableHead>
                <TableHead>State</TableHead>
                <TableHead className="hidden md:table-cell">Period</TableHead>
                <TableHead className="hidden sm:table-cell">Cameras</TableHead>
                <TableHead className="hidden lg:table-cell">Size</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((p) => (
                <TableRow key={p.id} className="cursor-pointer" onClick={() => setOpenId(p.id)} data-testid="package-row">
                  <TableCell className="max-w-0 w-full">
                    <div className="truncate font-medium">{p.reference || "No reference"}</div>
                    <div className="truncate text-xs text-muted-foreground">{p.created_by} · {when(p.created_at)}</div>
                  </TableCell>
                  <TableCell>
                    <StateBadge state={p.state} />
                    {ACTIVE.has(p.state) && <Progress value={p.percent} className="mt-1 h-1.5 w-24" />}
                  </TableCell>
                  <TableCell className="hidden md:table-cell whitespace-nowrap text-muted-foreground">
                    {when(p.start_time)}<br />{when(p.end_time)}
                  </TableCell>
                  <TableCell className="hidden sm:table-cell text-muted-foreground">{p.camera_ids.length}</TableCell>
                  <TableCell className="hidden lg:table-cell whitespace-nowrap text-muted-foreground">
                    {p.state === "READY" ? formatBytes(p.zip_size_bytes) : `~${formatBytes(p.estimated_bytes)}`}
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
      <PackageSheet id={openId} onClose={() => setOpenId(null)} />
      {creating && <EvidenceExportDialog
        open={creating}
        onOpenChange={(o) => { setCreating(o); if (!o && (params.has("new") || params.has("camera"))) setParams({}, { replace: true }) }}
        initialCameraIds={preset ? [Number(preset)] : []}
        onCreated={setOpenId}
      />}
    </div>
  )
}

function PackageSheet({ id, onClose }: { id: string | null; onClose: () => void }) {
  const q = useExportPackage(id)
  const action = usePackageAction()
  const { settings } = useSettings()
  const [confirm, setConfirm] = useState(false)
  const p = q.data
  const access = useDownloadAccess(p?.assembler_node_id ?? null)
  return (
    <Sheet open={id != null} onOpenChange={(o) => { if (!o) onClose() }}>
      <SheetContent className="w-full overflow-y-auto data-[side=right]:sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle className="flex items-center gap-2 pr-6">{p?.reference || "Evidence export"} {p && <StateBadge state={p.state} />}</SheetTitle>
          <SheetDescription>{p ? `${when(p.start_time)} → ${when(p.end_time)} · ${p.mode === "original" ? "original quality" : "compressed"}` : "Loading…"}</SheetDescription>
        </SheetHeader>
        {q.isLoading ? <Loading /> : q.error ? <ErrorState className="mx-4" error={q.error} /> : p && (
          <div className="flex flex-col gap-4 px-4 pb-4">
            {ACTIVE.has(p.state) && (
              <div>
                <div className="mb-1 flex justify-between text-xs text-muted-foreground">
                  <span>{p.state === "ASSEMBLING" ? "Building the ZIP" : `${p.parts_done} of ${p.parts_total} files exported`}</span>
                  <span>{Math.round(p.percent)}%</span>
                </div>
                <Progress value={p.percent} />
              </div>
            )}
            {p.state === "PARTIAL" && (
              <p className="rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm">
                {p.parts_failed} file{p.parts_failed === 1 ? "" : "s"} could not be exported. Try them again, or build the
                ZIP from the rest (the missing files are listed in its manifest).
              </p>
            )}
            {p.error_message && <p className="text-sm text-danger">{p.error_message}</p>}

            <div className="flex flex-wrap gap-2">
              {p.state === "READY" && (
                <Button asChild><a href={packageDownloadUrl(settings.centralUrl, p.id, access)}><Download className="size-4" /> Download ZIP ({formatBytes(p.zip_size_bytes)})</a></Button>
              )}
              {(p.state === "PARTIAL" || p.state === "FAILED") && (
                <Button variant="outline" disabled={action.isPending} onClick={() => action.mutate({ id: p.id, action: "retry" })}><RotateCw className="size-4" /> Retry failed</Button>
              )}
              {p.state === "PARTIAL" && (
                <Button variant="outline" disabled={action.isPending} onClick={() => action.mutate({ id: p.id, action: "accept" })}><Check className="size-4" /> Build ZIP without them</Button>
              )}
              {ACTIVE.has(p.state) && (
                <Button variant="outline" onClick={() => setConfirm(true)}><Ban className="size-4" /> Cancel</Button>
              )}
            </div>

            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
              <dt className="text-muted-foreground">Created</dt><dd>{p.created_by} · {when(p.created_at)}</dd>
              <dt className="text-muted-foreground">Files</dt><dd>{p.parts_done} / {p.parts_total}{p.parts_failed ? ` · ${p.parts_failed} failed` : ""}</dd>
              {p.zip_sha256 && <><dt className="text-muted-foreground">ZIP SHA-256</dt><dd className="break-all font-mono text-xs leading-5">{p.zip_sha256}</dd></>}
              {p.expires_at && <><dt className="text-muted-foreground">Kept until</dt><dd>{when(p.expires_at)}</dd></>}
            </dl>

            <section>
              <h3 className="mb-2 text-sm font-semibold">Cameras</h3>
              <ul className="divide-y rounded-lg border text-sm">
                {p.cameras.map((c) => (
                  <li key={c.camera_id} className="flex flex-wrap items-center gap-x-3 gap-y-0.5 px-3 py-2">
                    <span className="min-w-0 flex-1 truncate font-medium">{c.name}</span>
                    <span className="text-muted-foreground">{c.parts_done}/{c.parts_total} files · {formatBytes(c.bytes)}</span>
                    {c.parts_failed > 0 && <span className="text-danger">{c.parts_failed} failed</span>}
                    {c.gap_seconds > 1 && <span className="text-warning">gaps {formatDuration(c.gap_seconds * 1000)}</span>}
                  </li>
                ))}
              </ul>
            </section>

            {p.failed_parts.length > 0 && (
              <section>
                <h3 className="mb-2 text-sm font-semibold">Failed files</h3>
                <ul className="divide-y rounded-lg border text-xs">
                  {p.failed_parts.map((f) => (
                    <li key={f.id} className="px-3 py-1.5">
                      <div className="font-mono">{f.path}</div>
                      {f.error_message && <div className="text-danger">{f.error_message}</div>}
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
        )}
        <ConfirmDialog
          open={confirm}
          onOpenChange={setConfirm}
          title="Cancel this export?"
          description="Files not yet exported are dropped. The recordings themselves are not touched."
          confirmLabel="Cancel export"
          destructive
          onConfirm={() => { if (p) action.mutate({ id: p.id, action: "cancel" }); setConfirm(false) }}
        />
      </SheetContent>
    </Sheet>
  )
}

