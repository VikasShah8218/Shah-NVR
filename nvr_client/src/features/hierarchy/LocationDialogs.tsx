import { AlertTriangle, CheckCircle2, FileUp, Loader2 } from "lucide-react"
import { useRef, useState } from "react"
import {
  useCreateLocation,
  useDeleteLocation,
  useHierarchySchema,
  useHierarchyTemplates,
  useImportCsv,
  usePutSchema,
  useUpdateLocation,
} from "@/api/queries"
import type { HierarchyLevel, ImportResult, LocationNode, SchemaPlan } from "@/api/types"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"

/** The current levels as an editable JSON document (the server reads YAML, and JSON is YAML). */
function schemaText(levels: HierarchyLevel[]): string {
  return JSON.stringify({
    levels: levels.map((lv) => ({
      key: lv.key, name: lv.name, ...(lv.has_geo ? { has_geo: true } : {}), ...(lv.fields.length ? { fields: lv.fields } : {}),
    })),
  }, null, 2)
}

async function readFile(file: File): Promise<string> {
  return file.text()
}

// ================================================================== schema
export function SchemaDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const schema = useHierarchySchema()
  const templates = useHierarchyTemplates(open)
  const put = usePutSchema()
  // mounted only while open (the page renders it conditionally), so the editor starts from the saved schema
  const [text, setText] = useState(() => (schema.data?.levels.length ? schemaText(schema.data.levels) : ""))
  const [plan, setPlan] = useState<SchemaPlan | null>(null)
  const [error, setError] = useState<string | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const used = (schema.data?.nodes ?? 0) > 0

  const run = async (dryRun: boolean) => {
    setError(null)
    try {
      const p = await put.mutateAsync({ text, dryRun })
      setPlan(p)
      if (p.applied) onOpenChange(false)
    } catch (e) {
      setError((e as Error).message)
      setPlan(null)
    }
  }
  const edit = (t: string) => {
    setText(t)
    setPlan(null)
    setError(null)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Location hierarchy</DialogTitle>
          <DialogDescription>
            The levels of this site, top down, e.g. Region › District › Landmark › Pole or Building › Floor › Room.
            Start from a template, upload a YAML / JSON file, or edit below.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-muted-foreground">Template:</span>
            {templates.data?.map((t) => (
              <Button key={t.key} size="sm" variant="outline" title={t.description ?? undefined} onClick={() => edit(t.text)}>
                {t.name.split(" (")[0]}
              </Button>
            ))}
            <Button size="sm" variant="outline" onClick={() => file.current?.click()}>
              <FileUp className="size-4" /> Upload file
            </Button>
            <input ref={file} type="file" accept=".yaml,.yml,.json,.txt" hidden
              onChange={async (e) => {
                const f = e.target.files?.[0]
                if (f) edit(await readFile(f))
                e.target.value = ""
              }} />
          </div>
          <Textarea aria-label="Schema" rows={14} className="font-mono text-xs" value={text} spellCheck={false}
            placeholder={"levels:\n  - {key: building, name: Building}\n  - {key: floor, name: Floor}\n  - {key: room, name: Room, has_geo: true}"}
            onChange={(e) => edit(e.target.value)} />
          <p className="text-xs text-muted-foreground">
            Each level: <code>key</code> (lowercase, also the CSV column), <code>name</code>, optional <code>has_geo</code> (its
            locations carry lat / lon) and <code>fields</code> ({"{key, label, type: text | number | select, options, required}"}).
            {used && " A level that already has locations keeps its key and position; rename it, add fields or add levels below."}
          </p>
          {error && <Notice tone="bad">{error}</Notice>}
          {plan && !plan.applied && (
            <div className="space-y-1.5 rounded-md border p-3 text-sm">
              <div className="font-medium">Check: {plan.levels.map((lv) => lv.name).join(" › ")}</div>
              {plan.errors.map((e) => <Notice key={e} tone="bad">{e}</Notice>)}
              {plan.changes.map((c) => <div key={c} className="text-muted-foreground">• {c}</div>)}
              {!plan.errors.length && !plan.changes.length && <div className="text-muted-foreground">No changes.</div>}
            </div>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button variant="outline" disabled={!text.trim() || put.isPending} onClick={() => void run(true)}>Check</Button>
          <Button disabled={!text.trim() || put.isPending || !!plan?.errors.length} onClick={() => void run(false)}>
            {put.isPending && <Loader2 className="size-4 animate-spin" />} Save hierarchy
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function Notice({ tone, children }: { tone: "bad" | "good"; children: React.ReactNode }) {
  const Icon = tone === "bad" ? AlertTriangle : CheckCircle2
  return (
    <div className={`flex items-start gap-2 text-sm ${tone === "bad" ? "text-danger" : "text-emerald-600 dark:text-emerald-400"}`}>
      <Icon className="mt-0.5 size-4 shrink-0" /> <span className="min-w-0 break-words">{children}</span>
    </div>
  )
}

// ================================================================== add / edit a location
export function LocationFormDialog({
  open, onOpenChange, level, parent, node, onDone,
}: {
  open: boolean
  onOpenChange: (o: boolean) => void
  /** the level of the location being created or edited */
  level: HierarchyLevel
  parent?: LocationNode | null
  node?: LocationNode | null
  onDone?: (n: LocationNode) => void
}) {
  const create = useCreateLocation()
  const update = useUpdateLocation()
  const [name, setName] = useState(node?.name ?? "")
  const [code, setCode] = useState(node?.code ?? "")
  const [lat, setLat] = useState(node?.lat != null ? String(node.lat) : "")
  const [lon, setLon] = useState(node?.lon != null ? String(node.lon) : "")
  const [attrs, setAttrs] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(node?.attrs ?? {}).map(([k, v]) => [k, String(v)])))
  const busy = create.isPending || update.isPending
  const geoBad = (lat.trim() === "") !== (lon.trim() === "") || (lat !== "" && (Number.isNaN(Number(lat)) || Number.isNaN(Number(lon))))

  const submit = async () => {
    const body = {
      name: name.trim(), code: code.trim() || null,
      ...(level.has_geo ? { lat: lat.trim() ? Number(lat) : null, lon: lon.trim() ? Number(lon) : null } : {}),
      attrs: Object.fromEntries(Object.entries(attrs).filter(([, v]) => v.trim() !== "")),
    }
    const n = node
      ? await update.mutateAsync({ id: node.id, body })
      : await create.mutateAsync({ ...body, parent_id: parent?.id ?? null })
    onDone?.(n)
    onOpenChange(false)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{node ? `Edit ${level.name.toLowerCase()}` : `New ${level.name.toLowerCase()}`}</DialogTitle>
          <DialogDescription>{node ? node.path_label : parent ? `Inside ${parent.path_label}` : "Top level"}</DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); void submit().catch(() => undefined) }}>
          <div className="grid grid-cols-3 gap-3">
            <div className="col-span-2 space-y-1.5">
              <Label htmlFor="loc-name">Name</Label>
              <Input id="loc-name" autoFocus maxLength={128} value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="loc-code">Code <span className="text-muted-foreground">(opt.)</span></Label>
              <Input id="loc-code" maxLength={64} value={code} onChange={(e) => setCode(e.target.value)} placeholder="e.g. AN" />
            </div>
          </div>
          {level.has_geo && (
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="loc-lat">Latitude</Label>
                <Input id="loc-lat" inputMode="decimal" value={lat} onChange={(e) => setLat(e.target.value)} placeholder="34.0191716" />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="loc-lon">Longitude</Label>
                <Input id="loc-lon" inputMode="decimal" value={lon} onChange={(e) => setLon(e.target.value)} placeholder="75.3186801" />
              </div>
            </div>
          )}
          {level.fields.map((f) => (
            <div key={f.key} className="space-y-1.5">
              <Label htmlFor={`loc-f-${f.key}`}>{f.label}{f.required && <span className="text-danger"> *</span>}</Label>
              {f.type === "select" ? (
                <select id={`loc-f-${f.key}`} className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                  value={attrs[f.key] ?? ""} onChange={(e) => setAttrs({ ...attrs, [f.key]: e.target.value })}>
                  <option value="">—</option>
                  {(f.options ?? []).map((o) => <option key={o} value={o}>{o}</option>)}
                </select>
              ) : (
                <Input id={`loc-f-${f.key}`} inputMode={f.type === "number" ? "decimal" : undefined}
                  value={attrs[f.key] ?? ""} onChange={(e) => setAttrs({ ...attrs, [f.key]: e.target.value })} />
              )}
            </div>
          ))}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={busy || !name.trim() || geoBad}>
              {busy && <Loader2 className="size-4 animate-spin" />} {node ? "Save" : "Create"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

// ================================================================== delete
export function DeleteLocationDialog({ node, onOpenChange }: { node: LocationNode; onOpenChange: (o: boolean) => void }) {
  const del = useDeleteLocation()
  const [subtree, setSubtree] = useState(false)
  const below = node.child_nodes > 0
  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Delete {node.level_name.toLowerCase()} {node.name}?</DialogTitle>
          <DialogDescription>{node.path_label}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3 text-sm">
          <p>
            Cameras are never deleted. The {node.cameras_total} camera{node.cameras_total === 1 ? "" : "s"} here
            {below ? " and below" : ""} move up to {node.parent_id ? "the parent location" : "no location"}.
          </p>
          {below && (
            <label className="flex items-center gap-3">
              <Switch checked={subtree} onCheckedChange={setSubtree} />
              <span>Also delete the {node.child_nodes} location{node.child_nodes === 1 ? "" : "s"} below it (and theirs)</span>
            </label>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button variant="destructive" disabled={del.isPending || (below && !subtree)}
            onClick={() => void del.mutateAsync({ id: node.id, subtree }).then(() => onOpenChange(false)).catch(() => undefined)}>
            {del.isPending && <Loader2 className="size-4 animate-spin" />} Delete
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// ================================================================== CSV import
const IMPORT_HELP = {
  nodes: "One column per level key (the name) plus optional <key>_code, then lat, lon and the deepest level's fields. "
    + "Missing locations are created; existing ones are matched by code, else by name.",
  placements: "Columns: camera (id or exact name), then the level columns down to where the camera sits, optional "
    + "lat, lon, heading. Tip: export \"Camera locations\" first, fill it in, import it back.",
}

export function ImportDialog({ kind, onOpenChange }: { kind: "nodes" | "placements"; onOpenChange: (o: boolean) => void }) {
  const imp = useImportCsv()
  const [csv, setCsv] = useState("")
  const [fileName, setFileName] = useState("")
  const [result, setResult] = useState<ImportResult | null>(null)
  const file = useRef<HTMLInputElement>(null)

  const run = async (dryRun: boolean) => {
    const r = await imp.mutateAsync({ kind, csv, dryRun })
    setResult(r)
  }
  const title = kind === "nodes" ? "Import locations" : "Import camera locations"

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{IMPORT_HELP[kind]}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="flex items-center gap-3">
            <Button variant="outline" onClick={() => file.current?.click()}><FileUp className="size-4" /> Choose CSV</Button>
            <span className="min-w-0 truncate text-sm text-muted-foreground">{fileName || "No file"}</span>
            <input ref={file} type="file" accept=".csv,text/csv" hidden
              onChange={async (e) => {
                const f = e.target.files?.[0]
                if (f) {
                  const text = await readFile(f)
                  setCsv(text)
                  setFileName(`${f.name} · ${Math.max(0, text.split("\n").filter((l) => l.trim()).length - 1)} rows`)
                  setResult(null)
                }
                e.target.value = ""
              }} />
          </div>
          {result && (
            <div className="space-y-2 rounded-md border p-3 text-sm">
              <div className="font-medium">
                {result.dry_run ? "Check (nothing saved yet)" : "Imported"}: {result.rows} rows ·{" "}
                <span className="text-emerald-600 dark:text-emerald-400">{result.created} new</span> · {result.updated} changed ·{" "}
                {result.unchanged} unchanged{result.errors.length ? <span className="text-danger"> · {result.errors.length} errors</span> : null}
              </div>
              {result.errors.length > 0 && (
                <div className="max-h-48 space-y-0.5 overflow-y-auto font-mono text-xs">
                  {result.errors.map((e) => <div key={e.row}>row {e.row}: {e.message}</div>)}
                </div>
              )}
            </div>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>{result && !result.dry_run ? "Close" : "Cancel"}</Button>
          <Button variant="outline" disabled={!csv || imp.isPending} onClick={() => void run(true).catch(() => undefined)}>Check</Button>
          <Button disabled={!csv || imp.isPending || !result?.dry_run} onClick={() => void run(false).catch(() => undefined)}>
            {imp.isPending && <Loader2 className="size-4 animate-spin" />} Import
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
