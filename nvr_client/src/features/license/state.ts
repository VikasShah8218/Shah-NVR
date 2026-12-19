/** License states as people read them (docs/LICENSING_PLAN.md §4). */
export const STATE_TEXT: Record<string, string> = {
  trial: "Trial",
  active: "Active",
  expiring: "Ending soon",
  grace: "Grace period",
  restricted: "Restricted",
  tampered: "Clock problem",
}

export function stateTone(state: string): "ok" | "warn" | "bad" {
  if (state === "active") return "ok"
  if (state === "trial" || state === "expiring" || state === "grace") return "warn"
  return "bad"
}
