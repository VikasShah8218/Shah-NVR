// Camera photos on the map (docs/MAP_M2_PLAN.md §1.3 / §2.3): central says which recorded chunk holds the newest
// picture; the browser loads the preview frame straight from that node (the same frames as the playback timeline).
import { useQuery } from "@tanstack/react-query"
import { useMemo } from "react"
import { unwrap } from "@/api/client"
import { useCentral, useMediaToken, useNodes } from "@/api/queries"
import { thumbnailUrl } from "@/features/playback/thumbs"
import { nodeApiUrl, selectedNodeAccess, useNodeAccessMap } from "@/lib/nodeAccess"
import { useSettings } from "@/lib/settings"
import type { components } from "@/api/central"

type MapThumbs = components["schemas"]["MapThumbs"]

export interface Photo { url: string; at: string }

/** id -> photo (or null = nothing recorded). Empty while loading. */
export function useCameraPhotos(cameraIds: number[], width = 480, enabled = true): Map<number, Photo | null> {
  const { url, api } = useCentral()
  const { settings } = useSettings()
  const ids = useMemo(() => [...new Set(cameraIds)].sort((a, b) => a - b).slice(0, 50), [cameraIds])
  const where = useQuery({
    queryKey: [url, "map", "thumbs", ids.join(",")],
    enabled: enabled && ids.length > 0,
    staleTime: 30_000,
    refetchInterval: 60_000,
    queryFn: () => unwrap<MapThumbs>(api.POST("/api/v1/map/thumbnails", { body: { camera_ids: ids } })),
  })
  // the node list (LAN / public detection) is there for admins; other users get the node addresses in the answer
  const nodes = useNodes(60_000)
  const detected = useNodeAccessMap(nodes.data ?? [])
  const token = useMediaToken(enabled && ids.length ? ids : null)
  return useMemo(() => {
    const out = new Map<number, Photo | null>()
    const nodeUrl = new Map((nodes.data ?? []).map((n) => [n.id, nodeApiUrl(n, selectedNodeAccess(n, settings.nodeAccess, detected.data))]))
    for (const [id, t] of Object.entries(where.data?.items ?? {})) {
      const api = t ? nodeUrl.get(t.node_id) ?? (settings.nodeAccess === "public" && t.node_public_url ? t.node_public_url : t.node_url) : undefined
      out.set(Number(id), t && api ? { url: thumbnailUrl(api, t.segment_id, t.at_ms, width, token), at: t.at } : null)
    }
    return out
  }, [where.data, nodes.data, detected.data, settings.nodeAccess, token, width])
}
