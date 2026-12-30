import type { Host } from "@/lib/host"
import { makeProbe, type MapHostObject } from "./bridge"

/** The desktop as host: copy and links through the app, video = its native player over the card. */
export function desktopHost(bridge: MapHostObject): Host {
  return {
    browserMenu: false,
    probe: makeProbe(bridge),
    origin: bridge.init.webUrl ? bridge.init.webUrl.replace(/\/+$/, "") : null,
    copy: async (text) => bridge.copy(text),
    video: {
      show: (id, profile, r) => bridge.video(id, profile, r.x, r.y, r.width, r.height),
      hide: () => bridge.videoHide(),
      expand: (id, profile) => bridge.expand(id, profile),
      onInfo: (listener) => {
        bridge.videoInfo.connect(listener)
        return () => bridge.videoInfo.disconnect(listener)
      },
    },
  }
}
