import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { useCallback, useEffect, useMemo } from "react"
import { createMemoryRouter, RouterProvider, useBlocker, useNavigate } from "react-router"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import { MapPage } from "@/features/map/MapPage"
import { allows } from "@/lib/auth/permissions"
import type { AuthUser } from "@/lib/auth/session"
import { AuthContext } from "@/lib/auth/useAuth"
import { SettingsProvider } from "@/lib/settings"
import { CENTRAL, type MapHostObject } from "./bridge"

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 2000, refetchOnWindowFocus: false } } })

/** Only /map shows here. Any other page the map links to (camera page, playback, live, locations) is a desktop page:
 *  the move is stopped (the map stays as it is) and handed to the app. */
function Shell({ bridge }: { bridge: MapHostObject }) {
  const navigate = useNavigate()
  const blocker = useBlocker(({ nextLocation }) => nextLocation.pathname !== "/map")
  useEffect(() => {
    if (blocker.state !== "blocked") return
    bridge.navigate(blocker.location.pathname + blocker.location.search)
    blocker.reset()
  }, [blocker, bridge])
  const go = useCallback((path: string) => navigate(path, { replace: true }), [navigate])
  useEffect(() => {
    bridge.go.connect(go)
    return () => bridge.go.disconnect(go)
  }, [bridge, go])
  return (
    <div className="h-dvh p-0 [&>div]:rounded-none [&>div]:border-0">
      <MapPage />
    </div>
  )
}

export function EmbedApp({ bridge }: { bridge: MapHostObject }) {
  const init = bridge.init
  const router = useMemo(() => createMemoryRouter([{ path: "*", element: <Shell bridge={bridge} /> }],
    { initialEntries: [init.path || "/map"] }), [bridge, init.path])
  const auth = useMemo(() => {
    const user = { ...init.user, roles: init.user.roles ?? [], local: !init.authEnabled, scope: { all_cameras: true, groups: 0, cameras: 0 } } as unknown as AuthUser
    return {
      enabled: init.authEnabled, mode: "legacy" as const, user,
      can: (...perms: number[]) => allows(user, perms), logout: async () => undefined,
    }
  }, [init])
  return (
    <SettingsProvider fixed={{ centralUrl: CENTRAL, nodeAccess: init.nodeAccess }}>
      <QueryClientProvider client={queryClient}>
        <TooltipProvider delayDuration={300}>
          <AuthContext.Provider value={auth}>
            <RouterProvider router={router} />
          </AuthContext.Provider>
        </TooltipProvider>
      </QueryClientProvider>
      <Toaster position="bottom-center" richColors />
    </SettingsProvider>
  )
}
