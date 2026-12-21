import { ImageDown } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import type { SnapshotResult } from "@/lib/snapshot"
import { fmtDateTime } from "@/lib/time"

/** Control bar button: save the picture on screen as a PNG (docs/PLAYBACK_SNAPSHOT_PLAN.md). */
export function SnapshotButton({ camera, take, disabled }: {
  camera: string | undefined
  take: () => Promise<SnapshotResult>
  disabled?: boolean
}) {
  const onClick = async () => {
    const result = await take()
    if (result.ok) toast.success(`Snapshot saved: ${camera ?? "camera"}${result.at ? `, ${fmtDateTime(result.at)}` : ""}`)
    else toast.error(result.reason)
  }
  return (
    <Button variant="ghost" size="icon" className="size-10 sm:size-8" onClick={() => void onClick()} disabled={disabled}
      title={camera ? `Snapshot of ${camera}` : "Snapshot"} aria-label="Snapshot" data-testid="playback-snapshot">
      <ImageDown className="size-4" />
    </Button>
  )
}
