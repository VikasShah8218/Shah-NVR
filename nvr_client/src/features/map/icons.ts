// Map icons drawn on a canvas (no image files): a camera glyph for camera points, a pole glyph for geo locations.
import type { Map as MlMap } from "maplibre-gl"

const RATIO = 2

function canvas(size: number) {
  const c = document.createElement("canvas")
  c.width = c.height = size * RATIO
  const g = c.getContext("2d")!
  g.scale(RATIO, RATIO)
  return { c, g }
}

function camera(color: string) {
  const { c, g } = canvas(20)
  g.fillStyle = color
  // body
  g.beginPath()
  g.roundRect(2, 6, 11, 8, 2)
  g.fill()
  // lens cone
  g.beginPath()
  g.moveTo(13, 9)
  g.lineTo(18, 6.5)
  g.lineTo(18, 13.5)
  g.lineTo(13, 11)
  g.closePath()
  g.fill()
  return g.getImageData(0, 0, c.width, c.height)
}

// Pole: a map pin (teardrop) whose tip is the exact point (icon-anchor bottom), MAP_M2C_PLAN.md §3. Gold with a dark
// edge and a shadow so it reads on green, brown and snow imagery; a small pole-with-camera glyph inside.
export const PIN = { w: 32, h: 42 }
function pole(fill: string, edge: string) {
  const c = document.createElement("canvas")
  c.width = PIN.w * RATIO
  c.height = PIN.h * RATIO
  const g = c.getContext("2d")!
  g.scale(RATIO, RATIO)
  const cx = 16, cy = 15, r = 12, tip = 39
  const pin = () => {
    g.beginPath()
    g.moveTo(cx, tip)
    g.bezierCurveTo(cx - 3, tip - 8, cx - r, cy + 8, cx - r, cy)
    g.arc(cx, cy, r, Math.PI, 0)
    g.bezierCurveTo(cx + r, cy + 8, cx + 3, tip - 8, cx, tip)
    g.closePath()
  }
  // shadow + body
  g.save()
  g.shadowColor = "rgba(0,0,0,0.55)"
  g.shadowBlur = 4
  g.shadowOffsetY = 1.5
  const grad = g.createLinearGradient(0, cy - r, 0, tip)
  grad.addColorStop(0, "#f3d68c")
  grad.addColorStop(0.55, fill)
  grad.addColorStop(1, "#8a6a2c")
  g.fillStyle = grad
  pin()
  g.fill()
  g.restore()
  g.lineWidth = 1.6
  g.strokeStyle = edge
  pin()
  g.stroke()
  // inner disc
  g.beginPath()
  g.arc(cx, cy, 8.2, 0, Math.PI * 2)
  g.fillStyle = "#1d2330"
  g.fill()
  // glyph: a mast with a camera on top
  g.strokeStyle = "#f3d68c"
  g.fillStyle = "#f3d68c"
  g.lineWidth = 1.5
  g.lineCap = "round"
  g.beginPath()
  g.moveTo(cx - 1.5, cy - 2)
  g.lineTo(cx - 1.5, cy + 5.5)
  g.moveTo(cx - 4, cy + 5.5)
  g.lineTo(cx + 1, cy + 5.5)
  g.stroke()
  g.beginPath()
  g.roundRect(cx - 4.5, cy - 5.5, 7, 4, 1)
  g.fill()
  g.beginPath()
  g.moveTo(cx + 2.5, cy - 4.5)
  g.lineTo(cx + 5.5, cy - 6)
  g.lineTo(cx + 5.5, cy - 1)
  g.lineTo(cx + 2.5, cy - 2.5)
  g.closePath()
  g.fill()
  return g.getImageData(0, 0, c.width, c.height)
}

/** Add (or re-add after a style change) the icons. */
export function addIcons(map: MlMap) {
  const add = (id: string, data: ImageData) => {
    if (map.hasImage(id)) map.removeImage(id)
    map.addImage(id, data, { pixelRatio: RATIO })
  }
  add("nvr-camera", camera("#e8edf5"))
  add("nvr-pole", pole("#d4a94e", "#1a1f29"))
}
