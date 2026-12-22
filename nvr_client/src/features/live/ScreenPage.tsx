import { MonitorX } from "lucide-react"
import { EmptyState } from "@/components/common"
import { popoutSlot } from "@/lib/screens"
import { LivePage } from "./LivePage"

/** A pop-out Live window (/live/screen/<slot>): the Live grid without the app menu (docs/CUSTOM_GRID_PLAN.md §11). */
export function ScreenPage() {
  const slot = popoutSlot()
  if (slot == null) {
    return (
      <div className="p-6">
        <EmptyState icon={MonitorX} title="Not a Live window">
          Open this window from Live with the Pop out button.
        </EmptyState>
      </div>
    )
  }
  return <LivePage screen={{ slot }} />
}
