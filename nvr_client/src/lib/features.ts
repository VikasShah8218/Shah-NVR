import { useLicense } from "@/api/queries"

/** Licensed features (docs/LICENSING_PLAN.md §3); the same names as central's app/license/features.py. */
export const Feature = {
  EVENTS: "EVENTS",
  PTZ: "PTZ",
  ENCODER: "ENCODER",
  EVIDENCE: "EVIDENCE",
  FAILOVER: "FAILOVER",
  BACKFILL: "BACKFILL",
  ONVIF_SERVER: "ONVIF_SERVER",
  HIERARCHY: "HIERARCHY",
  EXTERNAL_API: "EXTERNAL_API",
  ESSI: "ESSI",
  MAP: "MAP",
} as const
export type FeatureKey = (typeof Feature)[keyof typeof Feature]

/**
 * What the license allows. While it is loading, or on an older central without licensing, everything shows:
 * the server refuses unlicensed calls anyway, this only hides pages.
 */
export function useFeatures() {
  const lic = useLicense()
  const enabled = lic.data ? new Set(lic.data.features.filter((f) => f.enabled).map((f) => f.key)) : null
  return {
    license: lic.data,
    has: (feature?: string) => !feature || enabled === null || enabled.has(feature),
  }
}
