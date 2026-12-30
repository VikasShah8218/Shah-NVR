import { useQuery } from "@tanstack/react-query"
import type { MediaNode } from "@/api/types"
import { host } from "@/lib/host"
import { useSettings } from "@/lib/settings"
import { hasPublicMapping, type NodeAccess } from "@/lib/nodeAccessCore"

export { hasPublicMapping, nodeApiUrl, playbackAccess, selectedNodeAccess, type NodeAccess } from "@/lib/nodeAccessCore"

/** Auto mode probes each private Node API and caches the result. Unreachable LAN nodes use public mapping. */
export function useNodeAccessMap(nodes: MediaNode[]) {
  const { settings } = useSettings()
  const signature = nodes.map((n) => `${n.id}:${n.api_url}:${n.public_enabled}:${n.public_api_url ?? ""}`).join("|")
  return useQuery({
    queryKey: ["node-access", settings.nodeAccess, signature],
    enabled: settings.nodeAccess === "auto" && nodes.length > 0,
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      const entries = await Promise.all(nodes.map(async (node): Promise<[number, NodeAccess]> => {
        if (!hasPublicMapping(node)) return [node.id, "lan"]
        const ping = `${node.api_url.replace(/\/+$/, "")}/api/v1/ping`
        const probe = host().probe
        if (probe) return [node.id, (await probe(ping).catch(() => false)) ? "lan" : "public"]
        try {
          // Open probe (docs/NODE_AUTH_PLAN.md): /status needs a node token now, and a 401 must not mean "not on the
          // LAN". Any HTTP answer proves the LAN address is reachable (an older node without /ping answers 404).
          const response = await fetch(ping, {
            signal: AbortSignal.timeout(1500),
            cache: "no-store",
          })
          return [node.id, response.status < 500 ? "lan" : "public"]
        } catch {
          return [node.id, "public"]
        }
      }))
      return Object.fromEntries(entries) as Record<number, NodeAccess>
    },
  })
}
