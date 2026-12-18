import { BadgeAlert } from "lucide-react"
import type { ReactNode } from "react"
import { Link } from "react-router"
import { EmptyState } from "@/components/common"
import { Button } from "@/components/ui/button"
import { type FeatureKey, useFeatures } from "./features"

/** A page that needs a licensed feature. */
export function RequireFeature({ feature, children }: { feature: FeatureKey; children: ReactNode }) {
  const { has, license } = useFeatures()
  if (has(feature)) return <>{children}</>
  const label = license?.features.find((f) => f.key === feature)?.label ?? feature
  return (
    <EmptyState icon={BadgeAlert} title="Not in your license">
      <p>{label} is not included in the {license?.tier} license.</p>
      <Button asChild variant="outline" size="sm" className="mt-3">
        <Link to="/settings?tab=license">Open the license</Link>
      </Button>
    </EmptyState>
  )
}
