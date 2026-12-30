// The map page inside the desktop app (docs/DESKTOP_MAP_PLAN.md): the same MapPage as the web, with the desktop as host.
import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import "../index.css"
import { connect, installFetch, mirrorSession } from "./bridge"
import { EmbedApp } from "./EmbedApp"
import { desktopHost } from "./host"
import { setHost } from "@/lib/host"

const root = createRoot(document.getElementById("root")!)
connect()
  .then((bridge) => {
    installFetch(bridge) // before any API client is made
    mirrorSession(bridge)
    setHost(desktopHost(bridge))
    root.render(<StrictMode><EmbedApp bridge={bridge} /></StrictMode>)
  })
  .catch((e: unknown) => {
    root.render(<div style={{ padding: 24, color: "#ccc" }}>{e instanceof Error ? e.message : String(e)}</div>)
  })
