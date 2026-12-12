import { AlertTriangle, Camera as CameraIcon, Check, Copy, Folder, KeyRound, Loader2, MapPin, Plus, RotateCw, Save, ShieldOff, Trash2, X } from "lucide-react"
import { useState } from "react"
import {
  useApiClients,
  useApiClientUsage,
  useCreateApiClient,
  useDeleteApiClient,
  useDuplicateCameraNames,
  useRevokeApiLinks,
  useRotateApiKey,
  useUpdateApiClient,
} from "@/api/queries"
import type { ApiClient, ApiClientScopeItem } from "@/api/types"
import { CameraPicker } from "@/components/CameraPicker"
import { ConfirmDialog, EmptyState, ErrorState, Loading, PageHeader } from "@/components/common"
import { GroupPicker } from "@/components/GroupPicker"
import { LocationPicker } from "@/components/LocationPicker"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { fmtDateTime } from "@/lib/time"
import { cn } from "@/lib/utils"

/** Outside applications (Preksha, Video Analytics...) that may use the external stream API /api/ext/v1
 *  (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §9). Each has its own key, cameras and protocols. */

const PROTOCOLS: { key: string; label: string; hint: string }[] = [
  { key: "rtsp", label: "RTSP", hint: "live, servers / VLC" },
  { key: "hls", label: "LL-HLS", hint: "live, browsers / phones" },
  { key: "webrtc", label: "WebRTC", hint: "live, lowest delay" },
  { key: "vod", label: "Recorded HLS", hint: "playback" },
  { key: "clip", label: "MP4 clips", hint: "downloads" },
]
const KIND_ICON = { group: Folder, location: MapPin, camera: CameraIcon } as const

type Draft = {
  name: string
  description: string
  enabled: boolean
  expires: string // yyyy-mm-dd or ""
  all_cameras: boolean
  scopes: ApiClientScopeItem[]
  protocols: string[]
  allowed_ips: string
  link_ttl_hours: string
  access: "lan" | "public"
  capabilities: string[] // "view" (external stream API) / "publish" (Field Streams: push video in)
  field: FieldDraft
  events: EventsDraft
}

/** Real-time events over SSE (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md §6). */
type EventsDraft = {
  max_connections: string // "" = server default
  types: string // comma list; "" = all
  links: boolean // phase 2: kept as it is
  motion_clips: boolean
}
const EVENTS_EMPTY: EventsDraft = { max_connections: "", types: "", links: false, motion_clips: false }
const EVENT_GROUPS: { key: string; label: string; hint: string; extra?: boolean }[] = [
  { key: "events", label: "Camera events", hint: "motion, tamper, video loss, inputs, analytics, operator marks" },
  { key: "status", label: "Camera status", hint: "online / offline, recording started / stopped, moved, added / removed" },
  { key: "system", label: "System", hint: "nodes, storage, failover", extra: true },
  { key: "integrations", label: "Integrations", hint: "Field Streams, ENS, VA jobs, clips ready", extra: true },
]

type FieldDraft = {
  gis: boolean
  va: boolean
  va_modes: string
  source_label: string
  generated_by: string
  retention_days: string
}

const FIELD_EMPTY: FieldDraft = { gis: false, va: false, va_modes: "anpr", source_label: "", generated_by: "", retention_days: "30" }

const EMPTY: Draft = {
  name: "", description: "", enabled: true, expires: "", all_cameras: false, scopes: [],
  protocols: PROTOCOLS.map((p) => p.key), allowed_ips: "", link_ttl_hours: "2", access: "lan",
  capabilities: ["view"], field: FIELD_EMPTY, events: EVENTS_EMPTY,
}

function toDraft(c: ApiClient): Draft {
  return {
    name: c.name, description: c.description ?? "", enabled: c.enabled, expires: c.expires_at ? c.expires_at.slice(0, 10) : "",
    all_cameras: c.all_cameras, scopes: c.scopes, protocols: c.protocols, allowed_ips: c.allowed_ips.join("\n"),
    link_ttl_hours: String(+(c.link_ttl_seconds / 3600).toFixed(2)), access: c.access === "public" ? "public" : "lan",
    capabilities: c.capabilities ?? ["view"],
    field: {
      gis: !!c.field_options?.gis, va: !!c.field_options?.va, va_modes: (c.field_options?.va_modes ?? ["anpr"]).join(", "),
      source_label: c.field_options?.source_label ?? "", generated_by: c.field_options?.generated_by ?? "",
      retention_days: String(c.field_options?.retention_days ?? 30),
    },
    events: {
      max_connections: c.event_options?.max_connections ? String(c.event_options.max_connections) : "",
      types: (c.event_options?.types ?? []).join(", "),
      links: !!c.event_options?.links, motion_clips: !!c.event_options?.motion_clips,
    },
  }
}

function toBody(d: Draft) {
  const hours = Number(d.link_ttl_hours)
  return {
    name: d.name.trim(), description: d.description.trim() || null, enabled: d.enabled,
    expires_at: d.expires ? new Date(`${d.expires}T23:59:59`).toISOString() : null,
    all_cameras: d.all_cameras, scopes: d.all_cameras ? [] : d.scopes.map(({ kind, ref_id }) => ({ kind, ref_id })),
    protocols: d.protocols, allowed_ips: d.allowed_ips.split(/[\s,]+/).map((x) => x.trim()).filter(Boolean),
    link_ttl_seconds: Math.round((Number.isFinite(hours) && hours > 0 ? hours : 2) * 3600), access: d.access,
    capabilities: d.capabilities,
    field_options: {
      gis: d.field.gis, va: d.field.va,
      va_modes: d.field.va_modes.split(/[\s,]+/).map((x) => x.trim().toLowerCase()).filter(Boolean),
      source_label: d.field.source_label.trim(), generated_by: d.field.generated_by.trim() || "SATARK",
      retention_days: Math.max(1, Math.round(Number(d.field.retention_days) || 30)),
    },
    event_options: {
      max_connections: Number(d.events.max_connections) > 0 ? Math.min(100, Math.round(Number(d.events.max_connections))) : null,
      types: d.events.types.split(/[\s,]+/).map((x) => x.trim().toLowerCase()).filter(Boolean),
      links: d.events.links, motion_clips: d.events.motion_clips,
    },
  }
}

export function ApiClientsPage() {
  const clients = useApiClients()
  const [selected, setSelected] = useState<number | "new" | null>(null)
  const [newKey, setNewKey] = useState<{ name: string; key: string } | null>(null)
  const current = typeof selected === "number" ? clients.data?.find((c) => c.id === selected) : undefined

  return (
    <div>
      <PageHeader
        title="API clients"
        description="Outside applications (Preksha, Video Analytics…) that get live and recorded video through the external API. Each one has its own key, cameras and protocols; the links it gets are signed and expire."
        actions={<Button onClick={() => setSelected("new")}><Plus className="size-4" /> New API client</Button>}
      />
      {clients.isLoading && <Loading />}
      {clients.error && <ErrorState error={clients.error} />}
      {clients.data && (
        <div className="grid gap-4 lg:grid-cols-[20rem_minmax(0,1fr)]">
          <Card className="gap-0 py-2">
            {clients.data.length === 0 && <p className="px-4 py-3 text-sm text-muted-foreground">No API clients yet.</p>}
            {clients.data.map((c) => (
              <button key={c.id} type="button" onClick={() => setSelected(c.id)}
                className={cn("mx-2 flex w-[calc(100%-1rem)] items-start gap-2.5 rounded-md px-2.5 py-2 text-left hover:bg-accent",
                  selected === c.id && "bg-accent", !c.enabled && "opacity-60")}>
                <KeyRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-2">
                    <span className="truncate text-sm font-medium">{c.name}</span>
                    {!c.enabled && <Badge variant="secondary">off</Badge>}
                  </span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {c.all_cameras ? "All cameras" : `${c.scopes.length} scope item${c.scopes.length === 1 ? "" : "s"}`} · {c.protocols.length} protocols
                    {c.capabilities?.includes("publish") ? " · pushes video" : ""}
                  </span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {c.last_used_at ? `Last used ${fmtDateTime(new Date(c.last_used_at))}${c.last_ip ? ` from ${c.last_ip}` : ""}` : "Never used"}
                  </span>
                </span>
              </button>
            ))}
          </Card>
          <div className="min-w-0 space-y-4">
            {selected === "new" && (
              <ClientForm key="new" onCreated={(name, key, id) => { setNewKey({ name, key }); setSelected(id) }} />
            )}
            {current && <ClientForm key={`${current.id}:${current.updated_at}`} client={current}
              onRotated={(key) => setNewKey({ name: current.name, key })} onDeleted={() => setSelected(null)} />}
            {current && <UsageCard clientId={current.id} />}
            {selected == null && (
              <EmptyState icon={KeyRound} title="Choose an API client, or make a new one">
                The outside team gets the base URL <code>/api/ext/v1</code> and the key. Their server sends the key as the
                <code> X-API-Key</code> header; players only ever get signed links.
              </EmptyState>
            )}
            <DuplicateNames />
          </div>
        </div>
      )}
      <KeyDialog value={newKey} onClose={() => setNewKey(null)} />
    </div>
  )
}

function ClientForm({ client, onCreated, onRotated, onDeleted }: {
  client?: ApiClient
  onCreated?: (name: string, key: string, id: number) => void
  onRotated?: (key: string) => void
  onDeleted?: () => void
}) {
  const create = useCreateApiClient()
  const update = useUpdateApiClient()
  const rotate = useRotateApiKey()
  const revoke = useRevokeApiLinks()
  const remove = useDeleteApiClient()
  const initial = client ? toDraft(client) : EMPTY
  const [d, setD] = useState<Draft>(initial)
  const [confirm, setConfirm] = useState<"rotate" | "revoke" | "delete" | null>(null)
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setD((x) => ({ ...x, [k]: v }))
  const dirty = JSON.stringify(d) !== JSON.stringify(initial)
  const busy = create.isPending || update.isPending
  const addScope = (item: ApiClientScopeItem) =>
    setD((x) => (x.scopes.some((s) => s.kind === item.kind && s.ref_id === item.ref_id) ? x : { ...x, scopes: [...x.scopes, item] }))

  const save = () => {
    const body = toBody(d)
    if (client) update.mutate({ id: client.id, body })
    else create.mutate(body, { onSuccess: (r) => onCreated?.(r.client.name, r.api_key, r.client.id) })
  }

  return (
    <Card className="gap-5 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-xs text-muted-foreground uppercase">{client ? `API client · key snx_${client.key_prefix}_…` : "New API client"}</div>
          <h2 className="truncate text-lg font-semibold">{client ? client.name : "Outside application"}</h2>
          {client && <p className="text-xs text-muted-foreground">{client.request_count.toLocaleString()} requests · created {fmtDateTime(new Date(client.created_at))}{client.created_by ? ` by ${client.created_by}` : ""}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {client && <Button variant="outline" disabled={!dirty || busy} onClick={() => setD(initial)}>Reset</Button>}
          <Button disabled={(client ? !dirty : false) || busy || !d.name.trim() || d.protocols.length === 0} onClick={save}>
            {busy ? <Loader2 className="size-4 animate-spin" /> : <Save className="size-4" />} {client ? "Save" : "Create and show key"}
          </Button>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="ac-name">Name</Label>
          <Input id="ac-name" value={d.name} maxLength={64} placeholder="Preksha" onChange={(e) => set("name", e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="ac-exp">Key expires (optional)</Label>
          <Input id="ac-exp" type="date" value={d.expires} onChange={(e) => set("expires", e.target.value)} />
        </div>
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor="ac-desc">Description</Label>
          <Input id="ac-desc" value={d.description} placeholder="Who runs it, contact, purpose" onChange={(e) => set("description", e.target.value)} />
        </div>
      </div>

      <label className="flex items-center justify-between gap-3 rounded-md border px-3 py-2.5">
        <span>
          <span className="block text-sm font-medium">Enabled</span>
          <span className="block text-xs text-muted-foreground">Off: the key stops at once and the nodes refuse every link already issued.</span>
        </span>
        <Switch checked={d.enabled} onCheckedChange={(v) => set("enabled", v)} />
      </label>

      <section className="space-y-2">
        <h3 className="text-sm font-medium">Protocols</h3>
        <div className="flex flex-wrap gap-2">
          {PROTOCOLS.map((p) => {
            const on = d.protocols.includes(p.key)
            return (
              <button key={p.key} type="button" aria-pressed={on}
                onClick={() => set("protocols", on ? d.protocols.filter((x) => x !== p.key) : [...d.protocols, p.key])}
                className={cn("flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-left text-sm", on ? "border-primary bg-primary/10" : "text-muted-foreground")}>
                {on ? <Check className="size-3.5" /> : <X className="size-3.5" />}
                <span><span className="font-medium">{p.label}</span> <span className="text-xs text-muted-foreground">{p.hint}</span></span>
              </button>
            )
          })}
        </div>
      </section>

      <FieldSection d={d} set={set} />
      <EventsSection d={d} set={set} />

      <section className="space-y-3">
        <label className="flex items-center justify-between gap-3 rounded-md border px-3 py-2.5">
          <span>
            <span className="block text-sm font-medium">All cameras</span>
            <span className="block text-xs text-muted-foreground">Every camera, including ones added later. Otherwise only the groups, locations and cameras below.</span>
          </span>
          <Switch checked={d.all_cameras} onCheckedChange={(v) => set("all_cameras", v)} />
        </label>
        <div className={cn("space-y-2", d.all_cameras && "pointer-events-none opacity-50")}>
          <div className="flex flex-wrap gap-2">
            <GroupPicker className="w-56" value={null} placeholder="Add a group…"
              onChange={(id, g) => id != null && addScope({ kind: "group", ref_id: id, label: g?.path_label ?? `Group #${id}` })} />
            <LocationPicker className="w-56" value={null} placeholder="Add a location…"
              onChange={(id, n) => id != null && addScope({ kind: "location", ref_id: id, label: n?.path_label ?? n?.name ?? `Location #${id}` })} />
            <CameraPicker className="w-56" value={null} label="Add a camera…"
              onChange={(c) => addScope({ kind: "camera", ref_id: c.id, label: c.name })} />
          </div>
          {d.scopes.length === 0 ? (
            <p className="rounded-md border border-dashed px-3 py-3 text-sm text-muted-foreground">No cameras yet: this client sees nothing.</p>
          ) : (
            <ul className="divide-y rounded-md border">
              {d.scopes.map((s) => {
                const Icon = KIND_ICON[s.kind]
                return (
                  <li key={`${s.kind}-${s.ref_id}`} className="flex items-center gap-2 px-3 py-2 text-sm">
                    <Icon className="size-4 shrink-0 text-muted-foreground" />
                    <span className="min-w-0 flex-1 truncate">{s.label ?? `${s.kind} #${s.ref_id}`}</span>
                    <span className="text-xs text-muted-foreground">{s.kind === "camera" ? "camera" : `${s.kind} + below`}</span>
                    <Button variant="ghost" size="icon-sm" aria-label="Remove"
                      onClick={() => set("scopes", d.scopes.filter((x) => !(x.kind === s.kind && x.ref_id === s.ref_id)))}><X /></Button>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      </section>

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="ac-ips">Allowed server IPs (optional)</Label>
          <Textarea id="ac-ips" rows={3} value={d.allowed_ips} placeholder={"192.168.5.180\n10.10.0.0/16"}
            onChange={(e) => set("allowed_ips", e.target.value)} />
          <p className="text-xs text-muted-foreground">Empty = any address. Only for the API calls; players may be anywhere.</p>
        </div>
        <div className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="ac-ttl">Link lifetime (hours)</Label>
            <Input id="ac-ttl" type="number" min={0.1} max={24} step={0.5} value={d.link_ttl_hours} onChange={(e) => set("link_ttl_hours", e.target.value)} />
            <p className="text-xs text-muted-foreground">How long a link can start playing. A stream that is playing keeps going.</p>
          </div>
          <div className="space-y-1.5">
            <Label>Node addresses in links</Label>
            <div className="flex gap-2">
              {(["lan", "public"] as const).map((a) => (
                <Button key={a} type="button" size="sm" variant={d.access === a ? "default" : "outline"} onClick={() => set("access", a)}>
                  {a === "lan" ? "LAN" : "Public"}
                </Button>
              ))}
            </div>
          </div>
        </div>
      </div>

      {client && (
        <div className="flex flex-wrap gap-2 border-t pt-4">
          <Button variant="outline" onClick={() => setConfirm("rotate")}><RotateCw className="size-4" /> New key</Button>
          <Button variant="outline" onClick={() => setConfirm("revoke")}><ShieldOff className="size-4" /> Revoke issued links</Button>
          <Button variant="outline" className="text-danger" onClick={() => setConfirm("delete")}><Trash2 className="size-4" /> Delete</Button>
        </div>
      )}
      {client && (
        <ConfirmDialog open={confirm != null} onOpenChange={(o) => !o && setConfirm(null)}
          title={confirm === "rotate" ? "Make a new key?" : confirm === "revoke" ? "Revoke every issued link?" : `Delete ${client.name}?`}
          description={confirm === "rotate" ? "The current key stops working at once. Links already issued keep working until they expire."
            : confirm === "revoke" ? "Links issued so far stop working for new viewers within a few seconds. The key keeps working, so the client can ask for new links."
              : "The key stops at once and every link already issued is refused."}
          confirmLabel={confirm === "rotate" ? "Make new key" : confirm === "revoke" ? "Revoke links" : "Delete"}
          destructive={confirm === "delete"}
          onConfirm={() => {
            if (confirm === "rotate") rotate.mutate(client.id, { onSuccess: (r) => onRotated?.(r.api_key) })
            if (confirm === "revoke") revoke.mutate(client.id)
            if (confirm === "delete") remove.mutate(client.id, { onSuccess: () => onDeleted?.() })
            setConfirm(null)
          }} />
      )}
    </Card>
  )
}

function KeyDialog({ value, onClose }: { value: { name: string; key: string } | null; onClose: () => void }) {
  const [copied, setCopied] = useState(false)
  return (
    <Dialog open={value != null} onOpenChange={(o) => { if (!o) { setCopied(false); onClose() } }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>API key for {value?.name}</DialogTitle>
          <DialogDescription>Copy it now and give it to the outside team. It is stored only as a hash: you will not see it again.</DialogDescription>
        </DialogHeader>
        <code className="block rounded-md border bg-muted/40 px-3 py-2 text-xs break-all select-all" data-testid="api-key">{value?.key}</code>
        <DialogFooter>
          <Button variant="outline" onClick={() => {
            if (!value) return
            navigator.clipboard?.writeText(value.key).then(() => setCopied(true), () => setCopied(false))
          }}>
            {copied ? <Check className="size-4" /> : <Copy className="size-4" />} {copied ? "Copied" : "Copy"}
          </Button>
          <Button onClick={() => { setCopied(false); onClose() }}>Done</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function UsageCard({ clientId }: { clientId: number }) {
  const usage = useApiClientUsage(clientId)
  return (
    <Card className="gap-2 p-5">
      <h3 className="text-sm font-medium">Recent requests</h3>
      {usage.isLoading && <Loading />}
      {usage.data && usage.data.length === 0 && <p className="text-sm text-muted-foreground">No live, playback or clip requests yet.</p>}
      {usage.data && usage.data.length > 0 && (
        <ul className="max-h-80 divide-y overflow-auto rounded-md border text-sm">
          {usage.data.map((u, i) => (
            <li key={i} className="flex flex-wrap items-center gap-x-3 gap-y-0.5 px-3 py-1.5">
              <span className="text-xs text-muted-foreground tabular-nums">{fmtDateTime(new Date(u.at))}</span>
              <Badge variant={u.status === "ok" ? "secondary" : "destructive"}>{u.action.replace("ext.", "")}</Badge>
              {u.camera_id != null && <span>camera #{u.camera_id}</span>}
              {u.ip && <span className="text-xs text-muted-foreground">{u.ip}</span>}
              {u.status !== "ok" && <span className="text-xs text-danger">{String((u.detail as { code?: string } | null)?.code ?? u.status)}</span>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function DuplicateNames() {
  const dups = useDuplicateCameraNames()
  if (!dups.data || dups.data.length === 0) return null
  return (
    <Card className="gap-2 border-warning/50 p-5">
      <h3 className="flex items-center gap-2 text-sm font-medium"><AlertTriangle className="size-4 text-warning" /> {dups.data.length} camera name{dups.data.length === 1 ? " is" : "s are"} used more than once</h3>
      <p className="text-xs text-muted-foreground">Outside applications find cameras by name. For these names the API answers "ambiguous" and lists the ids; rename the cameras to fix it.</p>
      <ul className="max-h-48 overflow-auto text-sm">
        {dups.data.map((d) => <li key={d.name}><code>{d.name}</code> <span className="text-xs text-muted-foreground">cameras {d.camera_ids.map((id) => `#${id}`).join(", ")}</span></li>)}
      </ul>
    </Card>
  )
}

/** Field Streams (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md): the app may push live video and clips in. */
function FieldSection({ d, set }: { d: Draft; set: <K extends keyof Draft>(k: K, v: Draft[K]) => void }) {
  const publish = d.capabilities.includes("publish")
  const view = d.capabilities.includes("view")
  const toggle = (cap: string, on: boolean) => set("capabilities", on ? [...new Set([...d.capabilities, cap])] : d.capabilities.filter((x) => x !== cap))
  const f = (k: keyof FieldDraft, v: FieldDraft[keyof FieldDraft]) => set("field", { ...d.field, [k]: v })
  return (
    <section className="space-y-3">
      <h3 className="text-sm font-medium">What the app may do</h3>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="flex items-center justify-between gap-3 rounded-md border px-3 py-2.5">
          <span>
            <span className="block text-sm font-medium">View cameras</span>
            <span className="block text-xs text-muted-foreground">Live and recorded links (/api/ext/v1).</span>
          </span>
          <Switch checked={view} onCheckedChange={(v) => toggle("view", v)} />
        </label>
        <label className="flex items-center justify-between gap-3 rounded-md border px-3 py-2.5">
          <span>
            <span className="block text-sm font-medium">Push video (Field streams)</span>
            <span className="block text-xs text-muted-foreground">Phones, drones, body cams: live broadcast + clips (/api/field/v1).</span>
          </span>
          <Switch checked={publish} onCheckedChange={(v) => toggle("publish", v)} />
        </label>
      </div>
      {publish && (
        <div className="grid gap-3 rounded-md border p-3 sm:grid-cols-2">
          <label className="flex items-center justify-between gap-3">
            <span>
              <span className="block text-sm font-medium">Register on the GIS map</span>
              <span className="block text-xs text-muted-foreground">When a report with a location arrives.</span>
            </span>
            <Switch checked={d.field.gis} onCheckedChange={(v) => f("gis", v)} />
          </label>
          <label className="flex items-center justify-between gap-3">
            <span>
              <span className="block text-sm font-medium">Video Analytics allowed</span>
              <span className="block text-xs text-muted-foreground">The app (or its report) may ask for analysis.</span>
            </span>
            <Switch checked={d.field.va} onCheckedChange={(v) => f("va", v)} />
          </label>
          <div className="space-y-1.5">
            <Label htmlFor="fo-label">Source name</Label>
            <Input id="fo-label" value={d.field.source_label} placeholder="Satark" onChange={(e) => f("source_label", e.target.value)} />
            <p className="text-xs text-muted-foreground">Shown in camera names ("Satark · Officer Rao") and groups.</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="fo-modes">Default analytics</Label>
            <Input id="fo-modes" value={d.field.va_modes} placeholder="anpr, frs" onChange={(e) => f("va_modes", e.target.value)} />
            <p className="text-xs text-muted-foreground">Used when a request names none (anpr, frs, …).</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="fo-gen">Generated by (VA)</Label>
            <Input id="fo-gen" value={d.field.generated_by} placeholder="SATARK" onChange={(e) => f("generated_by", e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="fo-days">Keep recordings / clips (days)</Label>
            <Input id="fo-days" type="number" min={1} max={3650} value={d.field.retention_days} onChange={(e) => f("retention_days", e.target.value)} />
          </div>
        </div>
      )}
    </section>
  )
}

/** Real-time events (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md): one SSE link per group the key allows. */
function EventsSection({ d, set }: { d: Draft; set: <K extends keyof Draft>(k: K, v: Draft[K]) => void }) {
  const toggle = (cap: string, on: boolean) => set("capabilities", on ? [...new Set([...d.capabilities, cap])] : d.capabilities.filter((x) => x !== cap))
  const e = (k: keyof EventsDraft, v: EventsDraft[keyof EventsDraft]) => set("events", { ...d.events, [k]: v })
  const any = EVENT_GROUPS.some((g) => d.capabilities.includes(g.key))
  return (
    <section className="space-y-3">
      <h3 className="text-sm font-medium">Real-time events (SSE)</h3>
      <div className="grid gap-2 sm:grid-cols-2">
        {EVENT_GROUPS.map((g) => (
          <label key={g.key} className="flex items-center justify-between gap-3 rounded-md border px-3 py-2.5">
            <span className="min-w-0">
              <span className="block text-sm font-medium">
                {g.label}{g.extra && <Badge variant="outline" className="ml-2 align-middle">extra</Badge>}
              </span>
              <span className="block text-xs text-muted-foreground">{g.hint}</span>
              <code className="block truncate text-[11px] text-muted-foreground">/api/ext/v1/sse/{g.key}</code>
            </span>
            <Switch checked={d.capabilities.includes(g.key)} onCheckedChange={(v) => toggle(g.key, v)} />
          </label>
        ))}
      </div>
      {any && (
        <div className="grid gap-3 rounded-md border p-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label htmlFor="ev-types">Only these event types (optional)</Label>
            <Input id="ev-types" value={d.events.types} placeholder="tamper, video_loss, camera.offline" onChange={(x) => e("types", x.target.value)} />
            <p className="text-xs text-muted-foreground">Empty = every type of the allowed groups.</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="ev-conn">Open links at once</Label>
            <Input id="ev-conn" type="number" min={1} max={100} value={d.events.max_connections} placeholder="5" onChange={(x) => e("max_connections", x.target.value)} />
            <p className="text-xs text-muted-foreground">Empty = server default. All groups in one connection: /api/ext/v1/sse/all.</p>
          </div>
          <p className="text-xs text-muted-foreground sm:col-span-2">
            Only this client's cameras are sent. A client that reconnects with Last-Event-ID gets what it missed (24 h history).
          </p>
        </div>
      )}
    </section>
  )
}
