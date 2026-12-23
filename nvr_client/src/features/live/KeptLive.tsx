import { lazy, useEffect, useState } from "react"
import { useLocation } from "react-router"
import { Perm } from "@/lib/auth/permissions"
import { RequirePerm } from "@/lib/auth/RequirePerm"
import { useAuth } from "@/lib/auth/useAuth"
import { LIVE_KEEP_ALIVE_MS } from "./liveResume"

const LivePage = lazy(() => import("./LivePage").then((m) => ({ default: m.LivePage })))

/**
 * Live View kept alive between pages (docs/LIVE_PAUSE_RESUME_PLAN.md Phase B, same as the desktop): the Live page is
 * rendered here by the layout instead of by its route, so leaving it only hides it. While hidden (`away`) its tiles
 * pause (frames kept, connections closed after their keep time); coming back within LIVE_KEEP_ALIVE_MS shows the
 * same grid at once and the tiles resume behind their frames. After that the page unmounts. Another user = a new page.
 */
export function KeptLive() {
  const { pathname } = useLocation()
  const { user } = useAuth()
  const onLive = pathname === "/live" || pathname === "/live/"
  const [prevOnLive, setPrevOnLive] = useState(onLive)
  const [kept, setKept] = useState(false)
  if (prevOnLive !== onLive) { // derived during render (no effect): leaving Live starts keeping it
    setPrevOnLive(onLive)
    setKept(!onLive)
  }
  useEffect(() => {
    if (!kept) return
    const t = window.setTimeout(() => setKept(false), LIVE_KEEP_ALIVE_MS)
    return () => window.clearTimeout(t)
  }, [kept])
  if (!onLive && !kept) return null
  return (
    <div className={onLive ? "contents" : "hidden"} data-testid="kept-live" data-away={!onLive}>
      <RequirePerm any={[Perm.LIVE]}>
        <LivePage key={user.id} away={!onLive} />
      </RequirePerm>
    </div>
  )
}
