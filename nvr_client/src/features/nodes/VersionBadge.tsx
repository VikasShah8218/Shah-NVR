import type { MediaNode } from "@/api/types"
import { versionBadge } from "@/lib/version"
import { cn } from "@/lib/utils"

/** Yellow / red pill when a node's version does not fit central's (docs/V2_COMPAT_PLAN.md); nothing when it fits. */
export function VersionBadge({ node, className }: { node: Pick<MediaNode, "version_status" | "version_note">; className?: string }) {
  const badge = versionBadge(node.version_status)
  if (!badge) return null
  return (
    <span
      title={node.version_note || undefined}
      data-testid="node-version-badge"
      data-status={node.version_status}
      className={cn(
        "inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap",
        badge.tone === "danger" ? "border-danger/40 bg-danger/10 text-danger" : "border-warning/40 bg-warning/10 text-warning",
        className,
      )}
    >
      {badge.label}
    </span>
  )
}
