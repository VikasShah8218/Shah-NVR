import { Copy } from "lucide-react"
import { toast } from "sonner"
import { useVersion } from "@/api/queries"
import { ApiError } from "@/api/client"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { APP_VERSION, PRODUCT_NAME } from "@/lib/branding"
import { fmtDateTime } from "@/lib/time"
import { versionLabel } from "@/lib/version"

/** Settings → About (docs/VERSIONING_PLAN.md V1): which version this page and the server run. */
export function AboutCard() {
  const { data, error } = useVersion()
  const server = data
    ? versionLabel(data.version, data.commit)
    : error instanceof ApiError && error.status === 404 ? "Older than 1.0.0" : error ? "Not available" : "…"
  const copy = () => {
    const text = `${PRODUCT_NAME}: web app ${APP_VERSION}, server ${server}`
    // the clipboard needs https or localhost; on a plain LAN address show the text instead
    if (!navigator.clipboard) return void toast.message(text)
    navigator.clipboard.writeText(text).then(() => toast.success("Version details copied"), () => toast.message(text))
  }
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-3 space-y-0">
        <CardTitle className="text-base">About</CardTitle>
        <Button variant="outline" size="sm" onClick={copy}><Copy className="size-4" /> Copy</Button>
      </CardHeader>
      <CardContent>
        <dl className="grid gap-3 text-sm sm:grid-cols-3">
          <div>
            <dt className="text-muted-foreground">Web app</dt>
            <dd className="font-medium" data-testid="version-web">{APP_VERSION}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Server</dt>
            <dd className="font-medium" data-testid="version-server">{server}</dd>
          </div>
          {data && (
            <div>
              <dt className="text-muted-foreground">Server running since</dt>
              <dd className="font-medium">{fmtDateTime(new Date(data.started_at))}</dd>
            </div>
          )}
        </dl>
      </CardContent>
    </Card>
  )
}
