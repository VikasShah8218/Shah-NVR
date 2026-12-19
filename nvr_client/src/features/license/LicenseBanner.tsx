import { AlertTriangle } from "lucide-react"
import { Link } from "react-router"
import { useLicense } from "@/api/queries"
import { cn } from "@/lib/utils"
import { stateTone } from "./state"

/** One line above every page while the license needs attention (docs/LICENSING_PLAN.md L4). */
export function LicenseBanner() {
  const { data } = useLicense()
  if (!data || data.state === "active" || data.state === "trial") return null
  const bad = stateTone(data.state) === "bad"
  return (
    <div
      role="status"
      data-testid="license-banner"
      className={cn(
        "flex items-center gap-2 border-b px-3 py-2 text-sm sm:px-4 lg:px-5",
        bad ? "border-danger/40 bg-danger/10 text-danger" : "border-warning/40 bg-warning/10 text-warning",
      )}
    >
      <AlertTriangle className="size-4 shrink-0" />
      <span className="min-w-0 flex-1">{data.message}</span>
      <Link to="/settings?tab=license" className="shrink-0 font-medium underline underline-offset-4">License</Link>
    </div>
  )
}
