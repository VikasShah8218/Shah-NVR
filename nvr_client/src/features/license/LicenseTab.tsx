import { CheckCircle2, Copy, KeyRound, Loader2, XCircle } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { useLicense, useLicenseChange } from "@/api/queries"
import type { LicenseInfo } from "@/api/types"
import { ConfirmDialog, ErrorState, Loading } from "@/components/common"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Label } from "@/components/ui/label"
import { Progress } from "@/components/ui/progress"
import { Textarea } from "@/components/ui/textarea"
import { useAuth } from "@/lib/auth/useAuth"
import { fmtDay } from "@/lib/time"
import { cn } from "@/lib/utils"
import { STATE_TEXT, stateTone } from "./state"

const TONE_CLASS = {
  ok: "border-success/40 bg-success/10 text-success",
  warn: "border-warning/40 bg-warning/10 text-warning",
  bad: "border-danger/40 bg-danger/10 text-danger",
}

/** Settings → License (docs/LICENSING_PLAN.md L4): tier, days left, usage, features, install a key. */
export function LicenseTab() {
  const lic = useLicense()
  if (lic.isLoading) return <Loading />
  if (lic.error) return <ErrorState error={lic.error} />
  if (!lic.data) return null
  return (
    <div className="space-y-4">
      <Summary lic={lic.data} />
      <Features lic={lic.data} />
      <InstallKey lic={lic.data} />
    </div>
  )
}

function Usage({ label, used, max }: { label: string; used: number; max: number | null | undefined }) {
  const pct = max ? Math.min(100, Math.round((used / max) * 100)) : 0
  return (
    <div className="space-y-1.5">
      <div className="flex justify-between text-sm">
        <span>{label}</span>
        <span className="tabular-nums text-muted-foreground" data-testid={`usage-${label.toLowerCase()}`}>
          {used} / {max ?? "unlimited"}
        </span>
      </div>
      <Progress value={max ? pct : 0} className={cn("h-1.5", pct >= 100 && "[&>div]:bg-danger", pct >= 90 && pct < 100 && "[&>div]:bg-warning")} />
    </div>
  )
}

function Summary({ lic }: { lic: LicenseInfo }) {
  const tone = stateTone(lic.state)
  const copy = () => {
    void navigator.clipboard?.writeText(lic.machine_code)
    toast.success("Machine code copied")
  }
  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-3 space-y-0">
        <div>
          <CardTitle className="text-base">License</CardTitle>
          <CardDescription>{lic.message || "Everything in your license is available."}</CardDescription>
        </div>
        <Badge variant="outline" className={TONE_CLASS[tone]} data-testid="license-state">
          {STATE_TEXT[lic.state] ?? lic.state}
        </Badge>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          <div>
            <dt className="text-muted-foreground">Edition</dt>
            <dd className="font-medium" data-testid="license-tier">{lic.tier}{lic.source === "legacy" ? " (existing install)" : ""}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Valid until</dt>
            <dd className="font-medium">
              {lic.expires_at ? fmtDay(new Date(lic.expires_at)) : "Never expires"}
              {lic.days_left != null && <span className="text-muted-foreground"> · {lic.days_left} days left</span>}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">This server's machine code</dt>
            <dd className="flex items-center gap-1.5 font-mono">
              {lic.machine_code}
              <Button variant="ghost" size="icon" className="size-7" onClick={copy} aria-label="Copy machine code">
                <Copy className="size-3.5" />
              </Button>
            </dd>
          </div>
          {lic.serial != null && (
            <div>
              <dt className="text-muted-foreground">Key</dt>
              <dd className="font-mono">
                #{lic.serial} · {lic.key_hint}
                {lic.machine_bound && <span className="font-sans text-muted-foreground"> · for this machine only</span>}
              </dd>
            </div>
          )}
        </dl>
        <div className="grid gap-4 sm:grid-cols-2">
          <Usage label="Cameras" used={lic.cameras_used} max={lic.cameras_max} />
          <Usage label="Nodes" used={lic.nodes_used} max={lic.nodes_max} />
        </div>
        <p className="text-xs text-muted-foreground">Recording and live view never stop because of the license.</p>
      </CardContent>
    </Card>
  )
}

function Features({ lic }: { lic: LicenseInfo }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Features</CardTitle>
        <CardDescription>Live view, recording, playback, clip export, cameras, users and schedules are always included.</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="grid gap-2 sm:grid-cols-2">
          {lic.features.map((f) => (
            <li key={f.key} className="flex items-center gap-2 text-sm" data-testid={`feature-${f.key}`}>
              {f.enabled ? <CheckCircle2 className="size-4 shrink-0 text-success" /> : <XCircle className="size-4 shrink-0 text-muted-foreground" />}
              <span className={cn(!f.enabled && "text-muted-foreground")}>{f.label}</span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}

function InstallKey({ lic }: { lic: LicenseInfo }) {
  const { user } = useAuth()
  const change = useLicenseChange()
  const [key, setKey] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [confirmRemove, setConfirmRemove] = useState(false)
  if (!user.is_admin) {
    return <p className="text-sm text-muted-foreground">Only an administrator can install a license key.</p>
  }
  const activate = () => {
    setError(null)
    change.mutate(key, {
      onSuccess: () => setKey(""),
      onError: (err) => setError(err.message),
    })
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Install a license key</CardTitle>
        <CardDescription>
          Paste the key you received. Upper or lower case, with or without dashes. It applies at once, no restart.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid gap-1.5">
          <Label htmlFor="license-key">License key</Label>
          <Textarea
            id="license-key"
            data-testid="license-key"
            rows={4}
            spellCheck={false}
            className="font-mono text-xs"
            placeholder="XXXXX-XXXXX-XXXXX-…"
            value={key}
            onChange={(e) => {
              setKey(e.target.value)
              setError(null)
            }}
          />
          {error && <p className="text-sm text-danger" data-testid="license-error">{error}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button onClick={activate} disabled={!key.trim() || change.isPending} data-testid="license-activate">
            {change.isPending ? <Loader2 className="size-4 animate-spin" /> : <KeyRound className="size-4" />} Activate
          </Button>
          {lic.serial != null && (
            <Button variant="outline" onClick={() => setConfirmRemove(true)} disabled={change.isPending}>
              Remove key
            </Button>
          )}
        </div>
      </CardContent>
      <ConfirmDialog
        open={confirmRemove}
        onOpenChange={setConfirmRemove}
        title="Remove the license key?"
        description="The server goes back to the trial, or to restricted mode if the trial has ended. Recording and live view keep running."
        confirmLabel="Remove"
        destructive
        onConfirm={() => change.mutate(null, { onError: (err) => toast.error(err.message) })}
      />
    </Card>
  )
}
