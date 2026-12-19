/** `1.0.0 (61c3017)`: how a version is shown to people. */
export const versionLabel = (version: string, commit?: string | null): string => (commit ? `${version} (${commit})` : version)

/** Media nodes report `1.0.0+61c3017`. */
export function nodeVersionLabel(full: string | null | undefined, missing = "—"): string {
  if (!full) return missing
  const [version, commit] = full.split("+")
  return versionLabel(version, commit)
}
