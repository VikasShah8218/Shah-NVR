import { CheckCircle2, Loader2, LogOut, RotateCcw, XCircle } from "lucide-react"
import { useState } from "react"
import { useSearchParams } from "react-router"
import { useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { ConfirmDialog, PageHeader } from "@/components/common"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Perm, PERM_LABELS, summaryText } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import { type LiveProtocol, type NodeAccessPreference, useSettings } from "@/lib/settings"
import { closeScreen, screensOverCap, useScreens } from "@/lib/screens"
import { LicenseTab } from "@/features/license/LicenseTab"
import { AboutCard } from "./AboutCard"
import { IntegrationsTab } from "./IntegrationsTab"

/** Who is signed in, their roles, camera scope and permissions (same as the desktop Settings → Account). */
function AccountCard() {
  const { enabled, mode, user, logout } = useAuth()
  const { settings } = useSettings()
  if (!enabled) return null
  const perms = user.is_admin ? Object.values(Perm) : [...user.permissions].sort((a, b) => a - b)
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-3 space-y-0">
        <CardTitle className="text-base">Account</CardTitle>
        <Button variant="outline" size="sm" onClick={() => void logout()}>
          <LogOut className="size-4" /> {mode === "oidc" ? "Sign out" : "Sign out (all devices)"}
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
          <div className="min-w-0">
            <p className="font-medium">{user.display_name || user.username}</p>
            <p className="truncate text-xs text-muted-foreground">
              {user.roles.join(", ") || "No role"} · signed in to {settings.centralUrl}
            </p>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {user.roles.map((role) => (
              <Badge key={role} variant="outline">
                <span className="size-1.5 rounded-full bg-primary" /> {role}
              </Badge>
            ))}
          </div>
        </div>
        <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
          <div>
            <Label>Cameras</Label>
            <p className="text-xs text-muted-foreground">Set on the Access page by an administrator.</p>
          </div>
          <p className="text-sm">{user.scope || user.is_admin ? summaryText(user.scope, user.is_admin) : "…"}</p>
        </div>
        <div className="space-y-2">
          <Label>Permissions</Label>
          {perms.length === 0 ? (
            <p className="text-sm text-muted-foreground">None</p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {perms.map((p) => (
                <Badge key={p} variant="secondary">{PERM_LABELS[p] ?? `#${p}`}</Badge>
              ))}
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  )
}

/** Pop-out Live windows for more monitors (docs/CUSTOM_GRID_PLAN.md §11): off by default, per browser. */
function ExtraWindowsCard() {
  const { settings, update } = useSettings()
  const screens = useScreens()
  const [lowering, setLowering] = useState<{ to: number; close: number[] } | null>(null)
  const choose = (to: number) => {
    const close = screensOverCap(to)
    if (close.length > 0) setLowering({ to, close })
    else update({ liveExtraWindows: to })
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Live on more screens</CardTitle>
        <CardDescription>Pop a Live grid out into its own window and move it to another monitor.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-col items-stretch justify-between gap-3 sm:flex-row sm:items-center">
          <div>
            <Label>Extra Live windows</Label>
            <p className="text-xs text-muted-foreground">
              {settings.liveExtraWindows > 0 ? `Live shows a Pop out button. ${screens.open} open now.` : "Off: Live has no Pop out button."}
            </p>
          </div>
          <Select value={String(settings.liveExtraWindows)} onValueChange={(v) => choose(Number(v))}>
            <SelectTrigger className="w-full sm:w-32" data-testid="setting-extra-windows">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="0">Off</SelectItem>
              {[1, 2, 3, 4].map((n) => <SelectItem key={n} value={String(n)}>{n}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <p className="rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-muted-foreground">
          Each extra window can play up to 16 more cameras. How smooth the video stays depends on this PC&apos;s processor,
          graphics card and network. On a weak PC, video may stutter or freeze. Small tiles use the low-resolution stream.
        </p>
      </CardContent>
      <ConfirmDialog
        open={lowering != null}
        onOpenChange={(o) => !o && setLowering(null)}
        title={`Close ${lowering?.close.length ?? 0} Live window${lowering?.close.length === 1 ? "" : "s"}?`}
        description="More windows are open than the new setting allows. The newest ones close."
        confirmLabel="Close them"
        onConfirm={() => {
          if (!lowering) return
          lowering.close.forEach(closeScreen)
          update({ liveExtraWindows: lowering.to })
          setLowering(null)
        }}
      />
    </Card>
  )
}

type TestState = { kind: "idle" } | { kind: "testing" } | { kind: "ok"; text: string } | { kind: "fail"; text: string }

/** Settings: this browser's options, plus the server's integration settings for admins (60_RUNTIME_SETTINGS_PLAN.md). */
export function SettingsPage() {
  const { can } = useAuth()
  const integrations = can(Perm.INTEGRATIONS_MANAGE) || can(Perm.NODES_MANAGE) || can(Perm.EXTVIDEO_MANAGE) || can(Perm.FIELD_MANAGE)
  const [params, setParams] = useSearchParams()
  const wanted = params.get("tab") ?? "browser"
  const tab = wanted === "license" || (wanted === "integrations" && integrations) ? wanted : "browser"
  return (
    <div className="max-w-3xl space-y-4">
      <PageHeader title="Settings" description={integrations ? "This browser's options, and the server's integration settings." : "Stored in this browser only."} />
      <Tabs value={tab} onValueChange={(t) => setParams(t === "browser" ? {} : { tab: t }, { replace: true })}>
        <TabsList>
          <TabsTrigger value="browser">This browser</TabsTrigger>
          <TabsTrigger value="license">License</TabsTrigger>
          {integrations && <TabsTrigger value="integrations">Integrations</TabsTrigger>}
        </TabsList>
        <TabsContent value="browser" className="mt-4"><BrowserSettings /></TabsContent>
        <TabsContent value="license" className="mt-4"><LicenseTab /></TabsContent>
        {integrations && <TabsContent value="integrations" className="mt-4"><IntegrationsTab /></TabsContent>}
      </Tabs>
    </div>
  )
}

function BrowserSettings() {
  const { settings, update, reset } = useSettings()
  const qc = useQueryClient()
  const [url, setUrl] = useState(settings.centralUrl)
  const [test, setTest] = useState<TestState>({ kind: "idle" })

  const testConnection = async () => {
    setTest({ kind: "testing" })
    try {
      const res = await fetch(`${url.replace(/\/+$/, "")}/`, { signal: AbortSignal.timeout(5000) })
      const body = await res.json()
      setTest({ kind: "ok", text: `${body.service ?? "Connected"} (HTTP ${res.status})` })
    } catch (err) {
      setTest({ kind: "fail", text: `Cannot reach ${url}: ${(err as Error).message}` })
    }
  }

  const saveUrl = () => {
    update({ centralUrl: url })
    qc.clear()
    toast.success("Central manager URL saved")
  }

  return (
    <div className="space-y-4">
      <AccountCard />

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Central manager</CardTitle>
          <CardDescription>All data and actions go through this API. Media nodes are reached via the addresses they register.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid gap-1.5">
            <Label htmlFor="url">API URL</Label>
            <div className="grid gap-2 sm:grid-cols-[1fr_auto_auto]">
              <Input id="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="http://192.168.1.3:8000" />
              <Button variant="outline" onClick={testConnection} disabled={test.kind === "testing"}>
                {test.kind === "testing" && <Loader2 className="size-4 animate-spin" />} Test
              </Button>
              <Button onClick={saveUrl} disabled={url.replace(/\/+$/, "") === settings.centralUrl}>
                Save
              </Button>
            </div>
          </div>
          {test.kind === "ok" && (
            <p className="flex items-center gap-2 text-sm text-success">
              <CheckCircle2 className="size-4" /> {test.text}
            </p>
          )}
          {test.kind === "fail" && (
            <p className="flex items-center gap-2 text-sm text-danger">
              <XCircle className="size-4" /> {test.text}
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Display</CardTitle>
        </CardHeader>
        <CardContent className="space-y-5">
          <div className="flex flex-col items-stretch justify-between gap-3 sm:flex-row sm:items-center">
            <div>
              <Label>Refresh interval</Label>
              <p className="text-xs text-muted-foreground">How often lists and statuses are refreshed.</p>
            </div>
            <Select value={String(settings.pollSeconds)} onValueChange={(v) => update({ pollSeconds: Number(v) })}>
              <SelectTrigger className="w-full sm:w-32">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {[2, 5, 10, 30].map((s) => (
                  <SelectItem key={s} value={String(s)}>
                    {s} seconds
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="flex flex-col items-stretch justify-between gap-3 sm:flex-row sm:items-center">
            <div>
              <Label>Media node connection</Label>
              <p className="text-xs text-muted-foreground">Auto uses LAN when reachable and otherwise uses each node&apos;s public mapping.</p>
            </div>
            <Select value={settings.nodeAccess} onValueChange={(v) => { update({ nodeAccess: v as NodeAccessPreference }); qc.removeQueries({ queryKey: ["node-access"] }) }}>
              <SelectTrigger className="w-full sm:w-48">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="auto">Auto (LAN → public)</SelectItem>
                <SelectItem value="lan">LAN only</SelectItem>
                <SelectItem value="public">Public only</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="flex flex-col items-stretch justify-between gap-3 sm:flex-row sm:items-center">
            <div>
              <Label>Live video protocol</Label>
              <p className="text-xs text-muted-foreground">WebRTC has the lowest delay; LL-HLS works through more networks.</p>
            </div>
            <Select value={settings.liveProtocol} onValueChange={(v) => update({ liveProtocol: v as LiveProtocol })}>
              <SelectTrigger className="w-full sm:w-48">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="auto">Auto (WebRTC → HLS)</SelectItem>
                <SelectItem value="webrtc">WebRTC only</SelectItem>
                <SelectItem value="hls">LL-HLS only</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="flex flex-col items-stretch justify-between gap-3 sm:flex-row sm:items-center">
            <div>
              <Label>HLS stability buffer</Label>
              <p className="text-xs text-muted-foreground">More buffering absorbs network jitter but increases HLS live delay.</p>
            </div>
            <Select value={String(settings.hlsBufferSeconds)} onValueChange={(v) => update({ hlsBufferSeconds: Number(v) })}>
              <SelectTrigger className="w-full sm:w-48">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {[2, 3, 5, 8, 10].map((seconds) => (
                  <SelectItem key={seconds} value={String(seconds)}>{seconds} seconds{seconds === 5 ? " (recommended)" : ""}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </CardContent>
      </Card>

      <ExtraWindowsCard />

      <AboutCard />

      <Button variant="outline" onClick={() => { reset(); setUrl(import.meta.env.VITE_CENTRAL_URL ?? "http://localhost:8000"); qc.clear() }}>
        <RotateCcw className="size-4" /> Reset to defaults
      </Button>
    </div>
  )
}
