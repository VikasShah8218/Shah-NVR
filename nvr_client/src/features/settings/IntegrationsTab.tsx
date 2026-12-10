import { AlertTriangle, CheckCircle2, KeyRound, Loader2, Lock, Plus, ShieldCheck, X, XCircle } from "lucide-react"
import { type ReactNode, useState } from "react"
import { ConfirmDialog, ErrorState, Field, Loading } from "@/components/common"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import {
  useClearRuntime, useParseCertificate, useRuntimeSettings, useSaveRuntime, useTestIntegration,
} from "@/api/queries"
import type { CertDetails, RuntimeEntry, RuntimeSettings } from "@/api/types"
import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import { cn } from "@/lib/utils"

/**
 * Settings → Integrations (docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md): server settings of the outside services,
 * added ON TOP of central's .env with no restart. .env entries are shown locked; secrets only as set / not set.
 */

const GROUPS: { id: string; title: string; description: string; test?: "gis" | "va" }[] = [
  { id: "ens", title: "ENS meeting recordings", description: "Where the media node may download meeting recordings from." },
  { id: "satark", title: "Satark mobile app", description: "The Satark relay / backend that streams phones to this NVR." },
  { id: "web", title: "Web apps (CORS)", description: "Browser apps allowed to call this API." },
  { id: "gis", title: "GIS server", description: "Mobile cameras are put on the GIS map after a broadcast.", test: "gis" },
  { id: "va", title: "Video Analytics", description: "Clips are sent for analytics (external-backfill).", test: "va" },
  { id: "field", title: "Field Streams", description: "Live video pushed from phones and outside apps." },
]

type Confirm = { title: string; description: ReactNode; label: string; destructive?: boolean; run: () => void }

export function IntegrationsTab() {
  const { can } = useAuth()
  const query = useRuntimeSettings()
  const [confirm, setConfirm] = useState<Confirm | null>(null)
  if (query.isLoading) return <Loading />
  if (query.error) return <ErrorState error={query.error} />
  const data = query.data as RuntimeSettings
  const manage = can(Perm.INTEGRATIONS_MANAGE)

  return (
    <div className="space-y-4">
      <StatusCard data={data} manage={manage} />
      {GROUPS.map((g) => {
        const entries = data.entries.filter((e) => e.group === g.id)
        if (!entries.length) return null
        const order = { switch: 0, list: 1, certs: 2, value: 3 } as Record<string, number>
        return (
          <Card key={g.id}>
            <CardHeader className="flex flex-row items-start justify-between gap-3 space-y-0">
              <div>
                <CardTitle className="text-base">{g.title}</CardTitle>
                <CardDescription>{g.description}</CardDescription>
              </div>
              {g.test && manage && <TestButton service={g.test} />}
            </CardHeader>
            <CardContent className="space-y-5">
              {[...entries].sort((a, b) => order[a.kind] - order[b.kind]).map((e) => {
                const canEdit = manage && e.editable
                if (e.kind === "switch") return <SwitchRow key={e.key} e={e} canEdit={canEdit} ask={setConfirm} />
                if (e.kind === "list") return <ListEditor key={e.key} e={e} canEdit={canEdit} ask={setConfirm} />
                if (e.kind === "certs") return <CertEditor key={e.key} e={e} canEdit={canEdit} ask={setConfirm} />
                return <ValueField key={e.key} e={e} canEdit={canEdit} />
              })}
            </CardContent>
          </Card>
        )
      })}
      <ConfirmDialog open={confirm != null} onOpenChange={(o) => !o && setConfirm(null)}
        title={confirm?.title ?? ""} description={confirm?.description} confirmLabel={confirm?.label}
        destructive={confirm?.destructive} onConfirm={() => { confirm?.run(); setConfirm(null) }} />
    </div>
  )
}

function StatusCard({ data, manage }: { data: RuntimeSettings; manage: boolean }) {
  const s = data.status
  const flag = (ok: boolean, text: string) => (
    <Badge variant="outline" className={cn(ok ? "border-success/30 text-success" : "text-muted-foreground")}>
      {ok ? <CheckCircle2 className="size-3" /> : <XCircle className="size-3" />} {text}
    </Badge>
  )
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><ShieldCheck className="size-4" /> Server integrations</CardTitle>
        <CardDescription>
          Saved on the server and used at once, no restart. Entries here are <b>added</b> to central&apos;s .env; the .env
          values (with a lock) cannot be removed here. Secrets stay in .env.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {!data.edit_enabled && (
          <p className="flex items-center gap-2 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm text-warning">
            <Lock className="size-4" /> Read-only: {data.lock_reason}
          </p>
        )}
        {data.edit_enabled && !manage && (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Lock className="size-4" /> You can view these settings. Changing them needs the permission &quot;Integrations manage&quot;.
          </p>
        )}
        <div className="flex flex-wrap gap-1.5">
          {flag(s.ens_key_set, s.ens_key_set ? `ENS key ${s.ens_key_fingerprint}` : "ENS key not set")}
          {flag(s.satark_login_set || s.satark_auth_mode === "lan", `Satark ${s.satark_auth_mode === "lan" ? "LAN mode" : s.satark_login_set ? "login set" : "login not set"}`)}
          {flag(s.gis_key_set, s.gis_key_set ? "GIS key set" : "GIS key not set")}
          {flag(s.va_account_set, s.va_account_set ? "VA account set" : "VA account not set")}
        </div>
        {s.last_change_at && (
          <p className="text-xs text-muted-foreground">
            Last change: {s.last_change_key} by {s.last_change_by} · {new Date(s.last_change_at).toLocaleString()} (full history in the Audit log)
          </p>
        )}
      </CardContent>
    </Card>
  )
}

function Head({ e, right }: { e: RuntimeEntry; right?: ReactNode }) {
  return (
    <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-start">
      <div className="min-w-0">
        <Label>{e.label}</Label>
        {e.help && <p className="text-xs text-muted-foreground">{e.help}</p>}
        {e.reason && <p className="mt-0.5 flex items-center gap-1 text-xs text-muted-foreground"><Lock className="size-3" /> {e.reason}</p>}
      </div>
      {right}
    </div>
  )
}

function Chip({ text, locked, onRemove }: { text: string; locked?: boolean; onRemove?: () => void }) {
  return (
    <Badge variant={locked ? "secondary" : "outline"} className="gap-1 font-mono text-xs" title={locked ? "From .env (cannot be removed here)" : "Added on this page"}>
      {locked && <Lock className="size-3" />} {text}
      {onRemove && (
        <button type="button" onClick={onRemove} className="ml-0.5 rounded hover:text-danger" aria-label={`Remove ${text}`}>
          <X className="size-3" />
        </button>
      )}
    </Badge>
  )
}

function ListEditor({ e, canEdit, ask }: { e: RuntimeEntry; canEdit: boolean; ask: (c: Confirm) => void }) {
  const save = useSaveRuntime()
  const [draft, setDraft] = useState("")
  const env = (e.env as string[] | null) ?? []
  const ui = (e.ui as string[] | null) ?? []
  const placeholder = e.item === "ipnet" ? "192.168.1.50 or 192.168.1.0/24" : "https://192.168.1.103:8445"
  const add = () => {
    const v = draft.trim()
    if (!v) return
    ask({
      title: `Allow ${v}?`, label: "Allow",
      description: `It is added to "${e.label}" and used at once. The change is written to the audit log.`,
      run: () => save.mutate({ key: e.key, value: [...ui, v] }, { onSuccess: () => setDraft("") }),
    })
  }
  const remove = (v: string) => ask({
    title: `Remove ${v}?`, label: "Remove", destructive: true,
    description: "It stops being allowed at once. Entries from .env are not affected.",
    run: () => save.mutate({ key: e.key, value: ui.filter((x) => x !== v) }),
  })
  return (
    <div className="space-y-2">
      <Head e={e} />
      <div className="flex flex-wrap gap-1.5">
        {env.map((v) => <Chip key={`env-${v}`} text={v} locked />)}
        {ui.map((v) => <Chip key={`ui-${v}`} text={v} onRemove={canEdit ? () => remove(v) : undefined} />)}
        {!env.length && !ui.length && <span className="text-sm text-muted-foreground">None</span>}
      </div>
      {canEdit && (
        <div className="flex gap-2">
          <Input value={draft} onChange={(ev) => setDraft(ev.target.value)} placeholder={placeholder} className="font-mono text-xs"
            onKeyDown={(ev) => ev.key === "Enter" && add()} />
          <Button variant="outline" onClick={add} disabled={!draft.trim() || save.isPending}>
            {save.isPending ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />} Add
          </Button>
        </div>
      )}
    </div>
  )
}

function CertRow({ c, onRemove }: { c: CertDetails; onRemove?: () => void }) {
  const warn = c.days_left < 30
  return (
    <div className="flex items-start justify-between gap-3 rounded-md border px-3 py-2 text-sm">
      <div className="min-w-0 space-y-0.5">
        <p className="flex items-center gap-1.5 font-medium"><KeyRound className="size-3.5" /> {c.subject}
          {c.self_signed && <Badge variant="secondary" className="text-[10px]">self-signed</Badge>}</p>
        <p className="truncate text-xs text-muted-foreground">For: {c.names.join(", ") || "no host names listed"}</p>
        <p className={cn("text-xs", warn ? "text-warning" : "text-muted-foreground")}>
          {warn && <AlertTriangle className="mr-1 inline size-3" />}
          Valid until {new Date(c.not_after).toLocaleDateString()} ({c.days_left} days) · SHA-256 {c.fingerprint.slice(0, 16)}…
        </p>
      </div>
      {onRemove && <Button variant="ghost" size="sm" onClick={onRemove}><X className="size-4" /></Button>}
    </div>
  )
}

function CertEditor({ e, canEdit, ask }: { e: RuntimeEntry; canEdit: boolean; ask: (c: Confirm) => void }) {
  const save = useSaveRuntime()
  const parse = useParseCertificate()
  const [pem, setPem] = useState("")
  const [preview, setPreview] = useState<CertDetails[] | null>(null)
  const certs = e.certs ?? []
  const stored = certs.map((c) => c.fingerprint)
  const check = () => parse.mutate(pem, { onSuccess: (r) => setPreview(r.certs) })
  const pems = e.ui_pems ?? []
  const trust = () => ask({
    title: "Trust this certificate?", label: "Trust",
    description: "Every media node trusts it for ENS downloads within about 10 seconds. Only add a certificate you got from the ENS team.",
    run: () => save.mutate({ key: e.key, value: [...pems, pem] },
      { onSuccess: () => { setPem(""); setPreview(null) } }),
  })
  const remove = (fp: string) => ask({
    title: "Stop trusting this certificate?", label: "Remove", destructive: true,
    description: "Downloads from that ENS server fail until it has a trusted certificate again.",
    run: () => save.mutate({ key: e.key, value: pems.filter((_: string, i: number) => certs[i]?.fingerprint !== fp) }),
  })
  return (
    <div className="space-y-2">
      <Head e={e} />
      <p className="text-xs text-muted-foreground">
        A media node&apos;s own file (EXTVIDEO_CA_FILE in its .env) is still used too. Certificates here are added on top.
      </p>
      <div className="space-y-1.5">
        {certs.map((c) => <CertRow key={c.fingerprint} c={c} onRemove={canEdit ? () => remove(c.fingerprint) : undefined} />)}
        {!certs.length && <p className="text-sm text-muted-foreground">No certificate added here.</p>}
      </div>
      {canEdit && (
        <div className="space-y-2">
          <Textarea value={pem} onChange={(ev) => { setPem(ev.target.value); setPreview(null) }} rows={4} className="font-mono text-xs"
            placeholder={"-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----"} />
          {preview && preview.map((c) => (
            stored.includes(c.fingerprint)
              ? <p key={c.fingerprint} className="text-xs text-muted-foreground">This certificate is already trusted.</p>
              : <CertRow key={c.fingerprint} c={c} />
          ))}
          <div className="flex gap-2">
            <Button variant="outline" onClick={check} disabled={!pem.trim() || parse.isPending}>
              {parse.isPending && <Loader2 className="size-4 animate-spin" />} Check
            </Button>
            <Button onClick={trust} disabled={!preview || preview.every((c) => stored.includes(c.fingerprint)) || save.isPending}>
              {save.isPending && <Loader2 className="size-4 animate-spin" />} Trust
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}

function SwitchRow({ e, canEdit, ask }: { e: RuntimeEntry; canEdit: boolean; ask: (c: Confirm) => void }) {
  const save = useSaveRuntime()
  const envOn = Boolean(e.env)
  const on = Boolean(e.effective)
  const state = !envOn ? "Off in .env" : on ? "On" : "Paused"
  const toggle = (next: boolean) => {
    if (next) return save.mutate({ key: e.key, value: "on" })
    ask({
      title: `Pause ${e.label}?`, label: "Pause", destructive: true, description: e.help,
      run: () => save.mutate({ key: e.key, value: "paused" }),
    })
  }
  return (
    <Head e={e} right={
      <div className="flex items-center gap-2">
        <Badge variant="outline" className={cn(on ? "border-success/30 text-success" : envOn ? "border-warning/40 text-warning" : "text-muted-foreground")}>
          {state}
        </Badge>
        <Switch checked={on} disabled={!canEdit || save.isPending} onCheckedChange={toggle} aria-label={e.label} />
      </div>
    } />
  )
}

function ValueField({ e, canEdit }: { e: RuntimeEntry; canEdit: boolean }) {
  const save = useSaveRuntime()
  const clear = useClearRuntime()
  const ui = e.ui == null ? "" : String(e.ui)
  const [draft, setDraft] = useState(ui)
  const effective = e.effective == null || e.effective === "" ? "–" : String(e.effective)
  const source = e.source === "env" ? ".env" : e.source === "ui" ? "this page" : "default"
  const range = e.lo != null && e.hi != null ? `${e.lo} – ${e.hi}` : undefined
  const submit = () => save.mutate({ key: e.key, value: e.item === "int" || e.item === "float" ? Number(draft) : draft })
  return (
    <div className="space-y-2">
      <Head e={e} right={<Field label="In use">{effective} <span className="text-xs text-muted-foreground">({source})</span></Field>} />
      {canEdit && (
        <div className="flex flex-wrap gap-2">
          {e.item === "enum" ? (
            <Select value={draft || undefined} onValueChange={setDraft}>
              <SelectTrigger className="w-48"><SelectValue placeholder="Choose" /></SelectTrigger>
              <SelectContent>{(e.choices ?? []).map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
            </Select>
          ) : (
            <Input value={draft} onChange={(ev) => setDraft(ev.target.value)} className="max-w-sm flex-1 font-mono text-xs"
              type={e.item === "int" || e.item === "float" ? "number" : "text"} min={e.lo ?? undefined} max={e.hi ?? undefined}
              placeholder={e.item === "url" ? "http://192.168.1.50:9000" : range ? `allowed ${range}` : ""} />
          )}
          <Button variant="outline" onClick={submit} disabled={draft === ui || save.isPending}>
            {save.isPending && <Loader2 className="size-4 animate-spin" />} Save
          </Button>
          {ui && <Button variant="ghost" onClick={() => clear.mutate(e.key, { onSuccess: () => setDraft("") })}>Clear</Button>}
        </div>
      )}
    </div>
  )
}

function TestButton({ service }: { service: "gis" | "va" }) {
  const test = useTestIntegration()
  return (
    <div className="flex shrink-0 flex-col items-end gap-1">
      <Button variant="outline" size="sm" onClick={() => test.mutate(service)} disabled={test.isPending}>
        {test.isPending && <Loader2 className="size-4 animate-spin" />} {service === "va" ? "Test login" : "Test connection"}
      </Button>
      {test.data && (
        <span className={cn("flex items-center gap-1 text-xs", test.data.ok ? "text-success" : "text-danger")}>
          {test.data.ok ? <CheckCircle2 className="size-3" /> : <XCircle className="size-3" />} {test.data.message}
        </span>
      )}
    </div>
  )
}
