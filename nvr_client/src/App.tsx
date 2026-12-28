import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { lazy, Suspense } from "react"
import { BrowserRouter, Route, Routes } from "react-router"
import { Loading } from "@/components/common"
import { AppLayout } from "@/components/layout/AppLayout"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import { AuthProvider } from "@/lib/auth/AuthProvider"
import { Perm, CAMERA_READ } from "@/lib/auth/permissions"
import { HomeRoute, RequirePerm } from "@/lib/auth/RequirePerm"
import { Feature } from "@/lib/features"
import { RequireFeature } from "@/lib/license"
import { SettingsProvider } from "@/lib/settings"

// Each page is its own chunk, loaded on first visit.
const GroupsPage = lazy(() => import("@/features/groups/GroupsPage").then((m) => ({ default: m.GroupsPage })))
const MapPage = lazy(() => import("@/features/map/MapPage").then((m) => ({ default: m.MapPage })))
const LocationsPage = lazy(() => import("@/features/hierarchy/LocationsPage").then((m) => ({ default: m.LocationsPage })))
const AssignmentsPage = lazy(() => import("@/features/assignments/AssignmentsPage").then((m) => ({ default: m.AssignmentsPage })))
const CameraDetailPage = lazy(() => import("@/features/cameras/CameraDetailPage").then((m) => ({ default: m.CameraDetailPage })))
const CamerasPage = lazy(() => import("@/features/cameras/CamerasPage").then((m) => ({ default: m.CamerasPage })))
const DiscoverPage = lazy(() => import("@/features/onvif/DiscoverPage").then((m) => ({ default: m.DiscoverPage })))
const DashboardPage = lazy(() => import("@/features/dashboard/DashboardPage").then((m) => ({ default: m.DashboardPage })))
const NodeDetailPage = lazy(() => import("@/features/nodes/NodeDetailPage").then((m) => ({ default: m.NodeDetailPage })))
const NodesPage = lazy(() => import("@/features/nodes/NodesPage").then((m) => ({ default: m.NodesPage })))
const ExportsPage = lazy(() => import("@/features/exports/ExportsPage").then((m) => ({ default: m.ExportsPage })))
const PlaybackPage = lazy(() => import("@/features/playback/PlaybackPage").then((m) => ({ default: m.PlaybackPage })))
const AccessPage = lazy(() => import("@/features/access/AccessPage").then((m) => ({ default: m.AccessPage })))
const ApiClientsPage = lazy(() => import("@/features/apiclients/ApiClientsPage").then((m) => ({ default: m.ApiClientsPage })))
const ExternalVideosPage = lazy(() => import("@/features/extvideo/ExternalVideosPage").then((m) => ({ default: m.ExternalVideosPage })))
const FieldStreamsPage = lazy(() => import("@/features/field/FieldStreamsPage").then((m) => ({ default: m.FieldStreamsPage })))
const AuditPage = lazy(() => import("@/features/audit/AuditPage").then((m) => ({ default: m.AuditPage })))
const EventsPage = lazy(() => import("@/features/events/EventsPage").then((m) => ({ default: m.EventsPage })))
const SchedulesPage = lazy(() => import("@/features/schedules/SchedulesPage").then((m) => ({ default: m.SchedulesPage })))
const ScreenPage = lazy(() => import("@/features/live/ScreenPage").then((m) => ({ default: m.ScreenPage })))
const SettingsPage = lazy(() => import("@/features/settings/SettingsPage").then((m) => ({ default: m.SettingsPage })))

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 2000, refetchOnWindowFocus: false } },
})

export default function App() {
  return (
    <SettingsProvider>
      <QueryClientProvider client={queryClient}>
        <TooltipProvider delayDuration={300}>
          <BrowserRouter>
            {/* sign-in gate: when central requires it, nothing below renders before sign-in */}
            <AuthProvider>
              <Routes>
                {/* pop-out Live window: no menu (docs/CUSTOM_GRID_PLAN.md §11.3) */}
                <Route path="live/screen/:slot" element={<RequirePerm any={[Perm.LIVE]}><Suspense fallback={<div className="grid h-dvh place-items-center"><Loading /></div>}><ScreenPage /></Suspense></RequirePerm>} />
                <Route element={<AppLayout />}>
                  <Route index element={<HomeRoute perms={[Perm.DASHBOARD]}><DashboardPage /></HomeRoute>} />
                  {/* rendered by AppLayout (KeptLive): kept alive 120 s after leaving (docs/LIVE_PAUSE_RESUME_PLAN.md) */}
                  <Route path="live" element={null} />
                  <Route path="map" element={<RequirePerm any={CAMERA_READ}><RequireFeature feature={Feature.MAP}><MapPage /></RequireFeature></RequirePerm>} />
                  <Route path="playback" element={<RequirePerm any={[Perm.PLAYBACK]}><PlaybackPage /></RequirePerm>} />
                  <Route path="exports" element={<RequirePerm any={[Perm.EXPORT]}><RequireFeature feature={Feature.EVIDENCE}><ExportsPage /></RequireFeature></RequirePerm>} />
                  <Route path="events" element={<RequirePerm any={[Perm.PLAYBACK]}><RequireFeature feature={Feature.EVENTS}><EventsPage /></RequireFeature></RequirePerm>} />
                  <Route path="cameras" element={<RequirePerm any={CAMERA_READ}><CamerasPage /></RequirePerm>} />
                  <Route path="cameras/:id" element={<RequirePerm any={CAMERA_READ}><CameraDetailPage /></RequirePerm>} />
                  <Route path="discover" element={<RequirePerm any={[Perm.CAMERAS_MANAGE]}><DiscoverPage /></RequirePerm>} />
                  <Route path="schedules" element={<RequirePerm any={[Perm.CAMERAS_MANAGE, Perm.DASHBOARD]}><SchedulesPage /></RequirePerm>} />
                  <Route path="nodes" element={<RequirePerm any={[Perm.NODES_MANAGE]}><NodesPage /></RequirePerm>} />
                  <Route path="nodes/:id" element={<RequirePerm any={[Perm.NODES_MANAGE]}><NodeDetailPage /></RequirePerm>} />
                  <Route path="groups" element={<RequirePerm any={[Perm.GROUPS_MANAGE]}><GroupsPage /></RequirePerm>} />
                  <Route path="locations" element={<RequirePerm any={CAMERA_READ}><RequireFeature feature={Feature.HIERARCHY}><LocationsPage /></RequireFeature></RequirePerm>} />
                  <Route path="assignments" element={<RequirePerm any={[Perm.ASSIGNMENTS]}><AssignmentsPage /></RequirePerm>} />
                  <Route path="access" element={<RequirePerm any={[Perm.ACCESS_MANAGE]}><AccessPage /></RequirePerm>} />
                  <Route path="api-clients" element={<RequirePerm any={[Perm.ACCESS_MANAGE]}><RequireFeature feature={Feature.EXTERNAL_API}><ApiClientsPage /></RequireFeature></RequirePerm>} />
                  <Route path="external-videos" element={<RequirePerm any={[Perm.EXTVIDEO_VIEW, Perm.EXTVIDEO_MANAGE]}><RequireFeature feature={Feature.ESSI}><ExternalVideosPage /></RequireFeature></RequirePerm>} />
                  <Route path="field-streams" element={<RequirePerm any={[Perm.FIELD_VIEW, Perm.FIELD_MANAGE]}><RequireFeature feature={Feature.ESSI}><FieldStreamsPage /></RequireFeature></RequirePerm>} />
                  <Route path="audit" element={<RequirePerm any={[Perm.AUDIT_VIEW]}><AuditPage /></RequirePerm>} />
                  <Route path="settings" element={<SettingsPage />} />
                </Route>
              </Routes>
            </AuthProvider>
          </BrowserRouter>
          <Toaster position="bottom-right" richColors />
        </TooltipProvider>
      </QueryClientProvider>
    </SettingsProvider>
  )
}
