/** `1.0.0 (61c3017)`: how a version is shown to people. */
export const versionLabel = (version: string, commit?: string | null): string => (commit ? `${version} (${commit})` : version)

/** Media nodes report `1.0.0+61c3017`. */
export function nodeVersionLabel(full: string | null | undefined, missing = "—"): string {
  if (!full) return missing
  const [version, commit] = full.split("+")
  return versionLabel(version, commit)
}

/** The `1.2.3` in `1.2.3 (61c3017)` or `1.2.3+61c3017`; null when there is none. */
export function plainVersion(text: string | null | undefined): string | null {
  return /^\s*v?(\d+\.\d+\.\d+)/.exec(text ?? "")?.[1] ?? null
}

export type VersionStatus = "ok" | "recommended" | "needed" | "unknown"

/** Badge for a node whose version does not fit central's (docs/V2_COMPAT_PLAN.md); null = fits, show nothing. */
export function versionBadge(status: string | null | undefined): { label: string; tone: "warning" | "danger" } | null {
  switch (status) {
    case "needed":
      return { label: "Update needed", tone: "danger" }
    case "recommended":
      return { label: "Update recommended", tone: "warning" }
    case "unknown":
      return { label: "Old version", tone: "warning" }
    default:
      return null
  }
}

/** This page was built for `web`; central now runs `central`: a reload loads the matching page. Unknown = no. */
export function needsReload(web: string | null | undefined, central: string | null | undefined): boolean {
  const a = plainVersion(web), b = plainVersion(central)
  return !!a && !!b && a !== "0.0.0" && b !== "0.0.0" && a !== b
}
