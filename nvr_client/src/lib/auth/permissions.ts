/** Mirror of central_manager/app/auth/permissions.py (the server enforces; the UI only hides). */
export const Perm = {
  LIVE: 1,
  PLAYBACK: 2,
  EXPORT: 3,
  BOOKMARKS_EDIT: 4,
  PTZ: 5,
  PTZ_ADMIN: 6,
  AUDIO: 7,
  EXTVIDEO_VIEW: 8,
  FIELD_VIEW: 9,
  CAMERAS_MANAGE: 20,
  ENCODER: 21,
  GROUPS_MANAGE: 22,
  NODES_MANAGE: 23,
  ASSIGNMENTS: 24,
  BACKFILL: 25,
  EXTVIDEO_MANAGE: 26,
  FIELD_MANAGE: 27,
  INTEGRATIONS_MANAGE: 28,
  ACCESS_MANAGE: 30,
  AUDIT_VIEW: 31,
  DASHBOARD: 40,
} as const

export type PermNumber = (typeof Perm)[keyof typeof Perm]

/** Anyone who works with cameras may open the camera list (same rule as the server's CAMERA_READ). */
export const CAMERA_READ: PermNumber[] = [Perm.LIVE, Perm.PLAYBACK, Perm.EXPORT, Perm.CAMERAS_MANAGE, Perm.GROUPS_MANAGE, Perm.ASSIGNMENTS]

export const PERM_LABELS: Record<number, string> = {
  1: "Live view", 2: "Playback", 3: "Export", 4: "Bookmarks edit", 5: "PTZ control", 6: "PTZ admin", 7: "Audio",
  8: "External videos view", 26: "External videos manage", 9: "Field streams view", 27: "Field streams manage",
  28: "Integrations manage",
  20: "Cameras manage", 21: "Encoder", 22: "Groups manage", 23: "Nodes manage", 24: "Assignments", 25: "Backfill",
  30: "Access manage", 31: "Audit view", 40: "Dashboard",
}

/** "All cameras", "1 group · 3 cameras", ... (Access page and the Settings account card). */
export function summaryText(s: { all_cameras?: boolean; groups?: number; cameras?: number } | undefined | null, isAdmin: boolean): string {
  if (isAdmin) return "Everything (admin)"
  if (!s) return "No cameras"
  if (s.all_cameras) return "All cameras"
  const plural = (n: number | undefined, word: string) => (n ? `${n} ${word}${n === 1 ? "" : "s"}` : "")
  return [plural(s.groups, "group"), plural(s.cameras, "camera")].filter(Boolean).join(" · ") || "No cameras"
}

/** Does a user with these permissions pass a check that needs any one of `anyOf`? Empty = any signed-in user. */
export function allows(user: { is_admin: boolean; permissions: number[] } | null, anyOf: readonly number[] = []): boolean {
  if (!user) return false
  if (user.is_admin || anyOf.length === 0) return true
  return anyOf.some((p) => user.permissions.includes(p))
}
