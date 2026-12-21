import { ArrowLeft, Download } from "lucide-react"
import { useState } from "react"
import { Link, useParams } from "react-router"
import { mediaFileUrl, setNodeToken } from "@/api/client"
import { useMediaToken, useNode, useNodeAssignments, useNodePaths, useNodeSegments, useNodeStatus } from "@/api/queries"
import { type MediaNode, type NodeAuth, nodeMetrics } from "@/api/types"
import { EmptyState, ErrorState, Field, Loading, PageHeader } from "@/components/common"
import { StatusBadge } from "@/components/StatusBadge"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { UsageMeter } from "@/components/UsageBar"
import { formatBytes, formatDuration, formatMbps, formatPercent, timeAgo } from "@/lib/format"
import { fmtDateTime } from "@/lib/time"
import { nodeApiUrl, selectedNodeAccess, type NodeAccess, useNodeAccessMap } from "@/lib/nodeAccess"
import { useSettings } from "@/lib/settings"
import { nodeVersionLabel } from "@/lib/version"
import { VersionBadge } from "./VersionBadge"
import { LogViewer } from "./LogViewer"
import { NodeActions } from "./NodeActions"
import { nodeResources } from "./nodeUtils"
import { ResourceCharts, useNodeHistory } from "./ResourceCharts"
import { StorageTab } from "./StorageTab"
import { OnvifServerTab } from "./OnvifServerTab"
import { ConnectivityTab } from "./ConnectivityTab"
import { Pager } from "@/components/Pager"

export function NodeDetailPage() {
  const nodeId = Number(useParams().id)
  const node = useNode(nodeId, 3000)
  const { settings } = useSettings()
  const detected = useNodeAccessMap(node.data ? [node.data] : [])
  const points = useNodeHistory(node.data, node.dataUpdatedAt)

  if (node.isLoading) return <Loading />
  if (node.error || !node.data) return <ErrorState error={node.error ?? "Node not found"} />
  const n = node.data
  const access = selectedNodeAccess(n, settings.nodeAccess, detected.data)
  const apiUrl = nodeApiUrl(n, access)
  setNodeToken(apiUrl, n.node_token) // node-page reads (status, logs, chunks) carry it; refreshed with every poll

  return (
    <div className="space-y-4">
      <Link to="/nodes" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Media Nodes
      </Link>
      <PageHeader
        title={n.name}
        description={`${apiUrl} · heartbeat ${timeAgo(n.last_heartbeat_at)}`}
        actions={
          <>
            <StatusBadge status={n.state} />
            <NodeActions node={n} variant="button" />
          </>
        }
      />
      <ClientAddress node={n} access={access} />
      <NodeAuthLine auth={n.auth as NodeAuth | null | undefined} />
      <ResourceSummary node={n} apiUrl={apiUrl} />
      <ResourceCharts points={points} />
      <Tabs defaultValue="cameras">
        <TabsList>
          <TabsTrigger value="cameras">Cameras</TabsTrigger>
          <TabsTrigger value="storage">Storage</TabsTrigger>
          <TabsTrigger value="paths">MediaMTX paths</TabsTrigger>
          <TabsTrigger value="chunks">Recorded chunks</TabsTrigger>
          <TabsTrigger value="logs">Logs</TabsTrigger>
          <TabsTrigger value="connectivity">Connectivity</TabsTrigger>
          <TabsTrigger value="onvif">ONVIF server</TabsTrigger>
        </TabsList>
        <TabsContent value="cameras">
          <NodeCameras apiUrl={apiUrl} />
        </TabsContent>
        <TabsContent value="storage">
          <StorageTab node={n} />
        </TabsContent>
        <TabsContent value="paths">
          <NodePaths apiUrl={apiUrl} />
        </TabsContent>
        <TabsContent value="chunks">
          <NodeChunks apiUrl={apiUrl} />
        </TabsContent>
        <TabsContent value="logs">
          <Card>
            <CardContent>
              <LogViewer apiUrl={apiUrl} />
            </CardContent>
          </Card>
        </TabsContent>
        <TabsContent value="connectivity">
          <ConnectivityTab node={n} />
        </TabsContent>
        <TabsContent value="onvif">
          <OnvifServerTab node={n} />
        </TabsContent>
      </Tabs>
    </div>
  )
}

function ResourceSummary({ node, apiUrl }: { node: MediaNode; apiUrl: string }) {
  const r = nodeResources(node)
  const status = useNodeStatus(apiUrl)
  const s = status.data
  const gpu = r.gpus[0]
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card className="gap-3">
        <CardHeader className="pb-0">
          <CardTitle className="text-sm font-medium">Compute</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <UsageMeter label="CPU" value={`${formatPercent(r.cpuPercent)}${r.cpuCount ? ` · ${r.cpuCount} cores` : ""}`} percent={r.cpuPercent} />
          <UsageMeter label="RAM" value={`${formatBytes(r.memUsed)} / ${formatBytes(r.memTotal)}`} percent={r.memPercent} />
          {r.gpus.length ? (
            r.gpus.map((g, i) => (
              <UsageMeter
                key={i}
                label={`GPU · ${g.name}`}
                value={`${formatPercent(g.utilization_percent)} · ${formatBytes(g.memory_used_bytes)} / ${formatBytes(g.memory_total_bytes)}`}
                percent={g.utilization_percent}
              />
            ))
          ) : (
            <Field label="GPU">
              <span className="text-muted-foreground">{gpu ? gpu.name : "No GPU data"}</span>
            </Field>
          )}
          <Field label="Network">
            ↓ {formatMbps(r.netRx)} · ↑ {formatMbps(r.netTx)}
          </Field>
        </CardContent>
      </Card>
      <Card className="gap-3">
        <CardHeader className="pb-0">
          <CardTitle className="text-sm font-medium">Storage</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <UsageMeter
            label={r.volumes.length > 1 ? `Recordings vs caps · ${r.volumes.length} storages` : "Recordings vs cap"}
            value={r.quota != null ? `${formatBytes(r.recordings)} / ${formatBytes(r.quota)}` : `${formatBytes(r.recordings)} · no cap`}
            percent={r.storagePercent}
            warnAt={80}
            dangerAt={95}
          />
          <UsageMeter
            label="Disk of the node's own folder"
            value={`${formatBytes(r.diskFree)} free of ${formatBytes(r.diskTotal)}`}
            percent={r.diskPercent}
            warnAt={85}
            dangerAt={95}
          />
          <Field label="Usable for recordings">{formatBytes(r.usable)}</Field>
          <Field label="Room left">{formatBytes(r.remaining)}</Field>
          <Field label="Recording to">
            <span className="break-all text-xs">{r.writingVolume?.path ?? s?.recordings_dir ?? "—"}</span>
          </Field>
        </CardContent>
      </Card>
      <Card className="gap-3">
        <CardHeader className="pb-0">
          <CardTitle className="text-sm font-medium">Node agent</CardTitle>
        </CardHeader>
        <CardContent>
          {status.error ? (
            <ErrorState error={status.error} />
          ) : (
            <>
              <Field label="Central connection">
                <OnOff ok={s?.central_online} />
              </Field>
              <Field label="MediaMTX">
                <OnOff ok={s?.mediamtx_running} /> {s?.mediamtx_version}
              </Field>
              <Field label="Cameras assigned">
                {node.assigned_cameras} / {node.capacity_cameras}
              </Field>
              <Field label="Streams ready">{s ? s.ready_paths.length : "—"}</Field>
              <Field label="Chunks stored">{s?.local_segments ?? "—"}</Field>
              <Field label="Pending uploads">
                <span className={s && s.pending_uploads > 20 ? "text-warning" : ""}>{s?.pending_uploads ?? "—"}</span>
              </Field>
              <Field label="Agent version">
                <span className="inline-flex flex-wrap items-center gap-2">
                  {nodeVersionLabel(node.version)}
                  <VersionBadge node={node} />
                </span>
                {node.version_note && <div className="mt-1 text-xs text-muted-foreground">{node.version_note}</div>}
              </Field>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  )
}

function OnOff({ ok }: { ok: boolean | undefined }) {
  if (ok == null) return <span className="text-muted-foreground">—</span>
  return <span className={ok ? "text-success" : "text-danger"}>{ok ? "Online" : "Offline"}</span>
}

function NodeCameras({ apiUrl }: { apiUrl: string }) {
  const q = useNodeAssignments(apiUrl)
  if (q.error) return <ErrorState error={q.error} />
  if (!q.data) return <Loading />
  if (!q.data.length) return <EmptyState title="No cameras on this node" />
  return (
    <Card className="py-0">
      <div className="space-y-2 p-3 md:hidden">{q.data.map((c) => <div key={c.camera_id} className="rounded-lg border p-3"><div className="flex items-center justify-between gap-2"><Link className="font-medium hover:text-primary" to={`/cameras/${c.camera_id}`}>{c.camera_name}</Link><span className="text-xs text-muted-foreground">Generation {c.generation}</span></div><div className="mt-2 flex flex-wrap gap-1">{c.streams.map((s) => <Badge key={s.profile} variant="secondary">{s.profile} {s.record ? "· rec" : "· live"}</Badge>)}</div></div>)}</div>
      <div className="hidden md:block"><Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Camera</TableHead>
            <TableHead>Generation</TableHead>
            <TableHead>Streams</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {q.data.map((c) => (
            <TableRow key={c.camera_id}>
              <TableCell>
                <Link className="font-medium hover:text-primary" to={`/cameras/${c.camera_id}`}>
                  {c.camera_name}
                </Link>
              </TableCell>
              <TableCell className="tabular-nums">{c.generation}</TableCell>
              <TableCell className="space-x-1">
                {c.streams.map((s) => (
                  <Badge key={s.profile} variant="secondary">
                    {s.profile} {s.record ? "· rec" : "· live"}
                  </Badge>
                ))}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table></div>
    </Card>
  )
}

function NodePaths({ apiUrl }: { apiUrl: string }) {
  const q = useNodePaths(apiUrl)
  if (q.error) return <ErrorState error={q.error} />
  if (!q.data) return <Loading />
  if (!q.data.length) return <EmptyState title="No active MediaMTX paths" />
  return (
    <Card className="py-0">
      <div className="space-y-2 p-3 md:hidden">{q.data.map((p) => <div key={p.name} className="space-y-2 rounded-lg border p-3"><div className="flex items-center justify-between gap-2"><span className="break-all font-mono text-xs">{p.name}</span><StatusBadge status={p.ready ? "STREAMING" : "CONNECTING"} /></div><div className="text-xs text-muted-foreground">{(p.tracks ?? []).map((t) => typeof t === "string" ? t : t.codec).join(", ") || "No tracks"}</div><div className="grid grid-cols-2 gap-2 text-xs"><span>{p.readers?.length ?? 0} viewers</span><span className="text-right">Online {p.readyTime ? timeAgo(p.readyTime) : "—"}</span><span>↓ {formatBytes(p.bytesReceived)}</span><span className="text-right">↑ {formatBytes(p.bytesSent)}</span></div></div>)}</div>
      <div className="hidden md:block"><Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Path</TableHead>
            <TableHead>State</TableHead>
            <TableHead>Tracks</TableHead>
            <TableHead>Viewers</TableHead>
            <TableHead>Received</TableHead>
            <TableHead>Sent</TableHead>
            <TableHead>Online since</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {q.data.map((p) => (
            <TableRow key={p.name}>
              <TableCell className="font-mono text-xs">{p.name}</TableCell>
              <TableCell>
                <StatusBadge status={p.ready ? "STREAMING" : "CONNECTING"} />
              </TableCell>
              <TableCell>{(p.tracks ?? []).map((t) => (typeof t === "string" ? t : t.codec)).join(", ") || "—"}</TableCell>
              <TableCell className="tabular-nums">{p.readers?.length ?? 0}</TableCell>
              <TableCell className="tabular-nums">{formatBytes(p.bytesReceived)}</TableCell>
              <TableCell className="tabular-nums">{formatBytes(p.bytesSent)}</TableCell>
              <TableCell className="text-xs text-muted-foreground">{p.readyTime ? timeAgo(p.readyTime) : "—"}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table></div>
    </Card>
  )
}

const CHUNKS_PER_PAGE = 50

function NodeChunks({ apiUrl }: { apiUrl: string }) {
  const [page, setPage] = useState(1)
  const q = useNodeSegments(apiUrl, CHUNKS_PER_PAGE, (page - 1) * CHUNKS_PER_PAGE)
  const mediaToken = useMediaToken(q.data ? [...new Set(q.data.items.map((s) => s.camera_id))] : null)
  if (q.error) return <ErrorState error={q.error} />
  if (!q.data) return <Loading />
  if (!q.data.total) return <EmptyState title="No recorded chunks yet" />
  return (
    <Card className="py-0">
      <div className="space-y-2 p-3 md:hidden">{q.data.items.map((s) => <div key={s.id} className="flex items-center gap-3 rounded-lg border p-3"><div className="min-w-0 flex-1"><div className="text-sm tabular-nums">{fmtDateTime(new Date(s.start_time))}</div><Link to={`/cameras/${s.camera_id}`} className="text-xs text-primary">cam-{s.camera_id}/{s.profile}</Link><div className="mt-1 flex flex-wrap gap-x-3 text-xs text-muted-foreground"><span>{formatDuration(s.duration_ms)}</span><span>{formatBytes(s.size_bytes)}</span><span>{s.codec ?? "—"}</span><span>{s.uploaded ? "In catalog" : "Pending"}</span></div></div><Button variant="ghost" size="icon" className="size-11 shrink-0" asChild><a href={mediaFileUrl(apiUrl, s.id, mediaToken)} download title="Download MP4"><Download className="size-4" /></a></Button></div>)}</div>
      <div className="hidden md:block"><Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Start</TableHead>
            <TableHead>Camera</TableHead>
            <TableHead>Length</TableHead>
            <TableHead>Size</TableHead>
            <TableHead>Codec</TableHead>
            <TableHead>Parts</TableHead>
            <TableHead>Uploaded</TableHead>
            <TableHead />
          </TableRow>
        </TableHeader>
        <TableBody>
          {q.data.items.map((s) => (
            <TableRow key={s.id}>
              <TableCell className="tabular-nums">{fmtDateTime(new Date(s.start_time))}</TableCell>
              <TableCell>
                <Link to={`/cameras/${s.camera_id}`} className="hover:text-primary">
                  cam-{s.camera_id}/{s.profile}
                </Link>
              </TableCell>
              <TableCell className="tabular-nums">{formatDuration(s.duration_ms)}</TableCell>
              <TableCell className="tabular-nums">{formatBytes(s.size_bytes)}</TableCell>
              <TableCell>{s.codec ?? "—"}</TableCell>
              <TableCell className="tabular-nums">{s.part_count}</TableCell>
              <TableCell>
                {s.uploaded ? (
                  <span className="text-xs text-success">In catalog</span>
                ) : (
                  <span className="text-xs text-warning">Pending</span>
                )}
              </TableCell>
              <TableCell>
                <Button variant="ghost" size="icon" className="size-8" asChild>
                  <a href={mediaFileUrl(apiUrl, s.id, mediaToken)} download title="Download MP4">
                    <Download className="size-4" />
                  </a>
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table></div>
      <Pager className="px-4 py-2" page={page} pageSize={CHUNKS_PER_PAGE} total={q.data.total} onPage={setPage} />
    </Card>
  )
}

/** Which address clients get in every live/playback link, and the node's other LAN addresses. */
function ClientAddress({ node, access }: { node: MediaNode; access: NodeAccess }) {
  const others = (nodeMetrics(node).addresses ?? []).filter((a) => a.usable && a.ip !== node.media_host)
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border bg-card px-4 py-2.5 text-sm">
      <span>
        This browser uses <b className="font-mono">{access === "public" ? node.public_media_host : node.media_host}</b>
        <span className="text-muted-foreground"> (live, playback, downloads and VLC links)</span>
        <span className="ml-2 text-success">{access === "public" ? "Public" : "LAN"}</span>
      </span>
      {others.length > 0 && (
        <span className="text-xs text-muted-foreground">
          Other LAN addresses of this PC: {others.map((a) => `${a.ip} (${a.interface})`).join(", ")}
        </span>
      )}
    </div>
  )
}

/** Node authentication state (docs/NODE_AUTH_PLAN.md); hidden while NODE_AUTH is off. */
function NodeAuthLine({ auth }: { auth: NodeAuth | null | undefined }) {
  if (!auth || auth.mode === "off") return null
  const since = (t: number | null) => (t ? timeAgo(new Date(t * 1000).toISOString()) : "never")
  let tone: "success" | "warning" | "danger" = "success"
  let text = `Signed calls · key v${auth.key_version} · last ${since(auth.last_signed_at)}`
  if (auth.key_revoked) {
    tone = "danger"
    text = "Key revoked: central refuses this node until you activate it"
  } else if (!auth.approved) {
    tone = "warning"
    text = "New node waiting for approval: use Actions → Approve and activate"
  } else if (auth.refused_calls > 0 && (auth.last_refused_at ?? 0) > (auth.last_signed_at ?? 0)) {
    tone = auth.mode === "enforce" ? "danger" : "warning"
    text = `${auth.mode === "enforce" ? "Refused" : "Unsigned / bad"} calls: ${auth.refused_calls} (last ${since(auth.last_refused_at)}, ${auth.last_error ?? "?"})`
  }
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-sm">
      <Badge variant="secondary">Node auth: {auth.mode}</Badge>
      <span className={tone === "success" ? "text-success" : tone === "warning" ? "text-warning" : "text-danger"}>{text}</span>
      {auth.refused_calls > 0 && tone === "success" && (
        <span className="text-xs text-muted-foreground">({auth.refused_calls} refused earlier)</span>
      )}
    </div>
  )
}
