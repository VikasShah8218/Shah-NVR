import { CornerUpLeft, Monitor, X } from "lucide-react"
import { useState, type RefObject } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { canPlaceOnScreens, screenDetails } from "@/lib/screens"

interface Monitor {
  label: string
  isPrimary: boolean
  availLeft: number
  availTop: number
  availWidth: number
  availHeight: number
}

/**
 * Toolbar of a pop-out Live window (docs/CUSTOM_GRID_PLAN.md §11.1): "Show on" a monitor, back to the main window, close.
 * "Show on" needs the Window Management API (Chrome / Edge; the browser asks once). Elsewhere the menu is hidden and
 * the window is dragged.
 */
export function ScreenControls({ gridRef, onBack }: { gridRef: RefObject<HTMLDivElement | null>; onBack: () => void }) {
  const [monitors, setMonitors] = useState<Monitor[] | null>(null)

  const load = async () => {
    const details = await screenDetails()
    if (!details) {
      toast.error("This browser did not allow window placement", { description: "Drag the window to the other monitor instead." })
      return
    }
    setMonitors(details.screens.map((s) => ({ label: s.label, isPrimary: s.isPrimary, availLeft: s.availLeft, availTop: s.availTop,
      availWidth: s.availWidth, availHeight: s.availHeight })))
  }

  const moveTo = (m: Monitor) => {
    window.moveTo(m.availLeft, m.availTop)
    window.resizeTo(m.availWidth, m.availHeight)
  }

  const fullScreenOn = async (m: Monitor) => {
    const details = await screenDetails()
    const target = details?.screens.find((s) => s.label === m.label && s.availLeft === m.availLeft)
    try {
      await gridRef.current?.requestFullscreen({ screen: target } as FullscreenOptions)
    } catch {
      toast.error("Full screen was refused", { description: "Click inside the window, then try again." })
    }
  }

  const name = (m: Monitor, i: number) => `${m.label || `Monitor ${i + 1}`}${m.isPrimary ? " (main)" : ""}`

  return (
    <>
      {canPlaceOnScreens() && (
        <DropdownMenu onOpenChange={(o) => o && monitors == null && void load()}>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="sm" data-testid="screen-show-on" title="Move this window to a monitor">
              <Monitor className="size-4" /> <span className="hidden sm:inline">Show on</span>
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-64">
            <DropdownMenuLabel className="text-xs">Move this window to</DropdownMenuLabel>
            {monitors == null && <div className="px-2 pb-1.5 text-xs text-muted-foreground">Looking for monitors…</div>}
            {monitors?.map((m, i) => (
              <DropdownMenuItem key={`m-${i}`} onClick={() => moveTo(m)}>{name(m, i)}</DropdownMenuItem>
            ))}
            {monitors && monitors.length > 0 && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuLabel className="text-xs">Full screen on</DropdownMenuLabel>
                {monitors.map((m, i) => (
                  <DropdownMenuItem key={`f-${i}`} onClick={() => void fullScreenOn(m)}>{name(m, i)}</DropdownMenuItem>
                ))}
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      <Button variant="outline" size="sm" data-testid="screen-back" title="Move this grid back into the main window (its grid must be empty)"
        onClick={onBack}>
        <CornerUpLeft className="size-4" /> <span className="hidden sm:inline">Back to main</span>
      </Button>
      <Button variant="outline" size="sm" data-testid="screen-close" title="Close this window" onClick={() => window.close()}>
        <X className="size-4" />
      </Button>
    </>
  )
}
