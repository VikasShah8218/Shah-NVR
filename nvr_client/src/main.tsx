import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import App from "./App"
import { initMain, initPopout } from "./lib/screens"
import "./index.css"

// Pop-out Live windows (docs/CUSTOM_GRID_PLAN.md §11.3): /live/screen/<slot>?main=<id> is a pop-out that follows the
// main tab's session; every other page is a main tab.
const popout = /^\/live\/screen\/(\d+)\/?$/.exec(window.location.pathname)
const ready = popout
  ? initPopout(Number(popout[1]), new URLSearchParams(window.location.search).get("main") ?? "")
  : Promise.resolve(initMain())

void ready.finally(() => {
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
})
