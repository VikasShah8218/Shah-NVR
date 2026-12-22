import { RefreshCw } from "lucide-react"
import { useVersion } from "@/api/queries"
import { needsReload, plainVersion } from "@/lib/version"

/** "A new version is installed": central was updated while this page stayed open (docs/V2_COMPAT_PLAN.md). Asks
 *  central every 5 minutes and when the tab comes back into view. */
export function UpdateBar() {
  const { data } = useVersion(5 * 60_000)
  if (!data || !needsReload(__APP_VERSION__, data.version)) return null
  return (
    <div
      role="status"
      data-testid="update-bar"
      className="flex items-center gap-2 border-b border-info/40 bg-info/10 px-3 py-2 text-sm text-info sm:px-4 lg:px-5"
    >
      <RefreshCw className="size-4 shrink-0" />
      <span className="min-w-0 flex-1">
        A new version is installed (server {data.version}, this page {plainVersion(__APP_VERSION__)}). Reload the page to use it.
      </span>
      <button type="button" onClick={() => window.location.reload()} className="shrink-0 font-medium underline underline-offset-4">
        Reload
      </button>
    </div>
  )
}
