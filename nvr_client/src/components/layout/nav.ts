import {
  ArrowLeftRight,
  CalendarClock,
  Camera,
  Earth,
  Flag,
  FolderTree,
  Gauge,
  History,
  KeyRound,
  Plug,
  Film,
  FileArchive,
  MapPinned,
  MonitorPlay,
  Radar,
  Smartphone,
  ScrollText,
  Server,
  Settings,
  type LucideIcon,
} from "lucide-react"
import { CAMERA_READ, Perm } from "@/lib/auth/permissions"
import { Feature, type FeatureKey } from "@/lib/features"

export interface NavItem {
  to: string
  label: string
  icon: LucideIcon
  end?: boolean
  /** any one of these permissions opens the page (empty = everyone) */
  perms: readonly number[]
  /** hidden when the license does not include it (docs/LICENSING_PLAN.md L4) */
  feature?: FeatureKey
}

/** Pages and the permission each needs (the server enforces the same rules on its API). */
export const NAV: NavItem[] = [
  { to: "/", label: "Dashboard", icon: Gauge, end: true, perms: [Perm.DASHBOARD] },
  { to: "/live", label: "Live View", icon: MonitorPlay, perms: [Perm.LIVE] },
  { to: "/playback", label: "Playback", icon: History, perms: [Perm.PLAYBACK] },
  { to: "/exports", label: "Exports", icon: FileArchive, perms: [Perm.EXPORT], feature: Feature.EVIDENCE },
  { to: "/events", label: "Events", icon: Flag, perms: [Perm.PLAYBACK], feature: Feature.EVENTS },
  { to: "/cameras", label: "Cameras", icon: Camera, perms: CAMERA_READ },
  { to: "/groups", label: "Groups", icon: FolderTree, perms: [Perm.GROUPS_MANAGE] },
  { to: "/map", label: "Map", icon: Earth, perms: CAMERA_READ, feature: Feature.MAP },
  { to: "/locations", label: "Locations", icon: MapPinned, perms: CAMERA_READ, feature: Feature.HIERARCHY },
  { to: "/schedules", label: "Schedules", icon: CalendarClock, perms: [Perm.CAMERAS_MANAGE, Perm.DASHBOARD] },
  { to: "/discover", label: "Discover", icon: Radar, perms: [Perm.CAMERAS_MANAGE] },
  { to: "/nodes", label: "Media Nodes", icon: Server, perms: [Perm.NODES_MANAGE] },
  { to: "/assignments", label: "Assignments", icon: ArrowLeftRight, perms: [Perm.ASSIGNMENTS] },
  { to: "/access", label: "Access", icon: KeyRound, perms: [Perm.ACCESS_MANAGE] },
  { to: "/api-clients", label: "API clients", icon: Plug, perms: [Perm.ACCESS_MANAGE], feature: Feature.EXTERNAL_API },
  { to: "/external-videos", label: "External videos", icon: Film, perms: [Perm.EXTVIDEO_VIEW, Perm.EXTVIDEO_MANAGE], feature: Feature.ESSI },
  { to: "/field-streams", label: "Field streams", icon: Smartphone, perms: [Perm.FIELD_VIEW, Perm.FIELD_MANAGE], feature: Feature.ESSI },
  { to: "/audit", label: "Audit log", icon: ScrollText, perms: [Perm.AUDIT_VIEW] },
  { to: "/settings", label: "Settings", icon: Settings, perms: [] },
]
