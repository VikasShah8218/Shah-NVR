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

function pole(fill: string, stroke: string) {
  const { c, g } = canvas(18)
  g.lineWidth = 1.6
  g.strokeStyle = stroke
  g.fillStyle = fill
  // mast
  g.beginPath()
  g.moveTo(9, 6)
  g.lineTo(9, 16)
  g.stroke()
  // head
  g.beginPath()
  g.arc(9, 5, 3.4, 0, Math.PI * 2)
  g.fill()
  g.stroke()
  // foot
  g.beginPath()
  g.moveTo(5.5, 16)
  g.lineTo(12.5, 16)
  g.stroke()
  return g.getImageData(0, 0, c.width, c.height)
}

/** Add (or re-add after a style change) the icons. */
export function addIcons(map: MlMap) {
  const add = (id: string, data: ImageData) => {
    if (map.hasImage(id)) map.removeImage(id)
    map.addImage(id, data, { pixelRatio: RATIO })
  }
  add("nvr-camera", camera("#e8edf5"))
  add("nvr-pole", pole("#c7a35a", "#2a2f3a"))
}
