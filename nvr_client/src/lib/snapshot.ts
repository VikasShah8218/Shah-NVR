/** Save the picture a <video> shows as a PNG (Live and Playback). */

const pad = (n: number, width = 2) => String(n).padStart(width, "0")

/** `Main Gate_2026-12-19_14-32-05-120.png`: local time; `at` null = the time is not known. */
export function snapshotName(camera: string, at: Date | null): string {
  // characters Windows refuses in file names, and control characters
  // eslint-disable-next-line no-control-regex
  const name = camera.replace(/[\\/:*?"<>|\u0000-\u001f]/g, "-").trim() || "camera"
  if (!at) return `${name}_snapshot.png`
  const day = `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}`
  const time = `${pad(at.getHours())}-${pad(at.getMinutes())}-${pad(at.getSeconds())}-${pad(at.getMilliseconds(), 3)}`
  return `${name}_${day}_${time}.png`
}

/** Wait until a running seek shows its picture; false = it took too long (the old picture is still there). */
export function frameReady(video: HTMLVideoElement, timeoutMs = 1500): Promise<boolean> {
  if (!video.seeking) return Promise.resolve(video.readyState >= 2)
  return new Promise((resolve) => {
    const finish = (ok: boolean) => {
      video.removeEventListener("seeked", seeked)
      window.clearTimeout(timer)
      resolve(ok)
    }
    const seeked = () => finish(video.readyState >= 2)
    const timer = window.setTimeout(() => finish(false), timeoutMs)
    video.addEventListener("seeked", seeked)
  })
}

/** Download the current frame in its full size. False = no frame, or the browser doesn't let the page read it. */
export function saveFrame(video: HTMLVideoElement | null, fileName: string): boolean {
  if (!video || !video.videoWidth) return false
  const canvas = document.createElement("canvas")
  canvas.width = video.videoWidth
  canvas.height = video.videoHeight
  try {
    canvas.getContext("2d")!.drawImage(video, 0, 0)
    canvas.toBlob((blob) => {
      if (!blob) return
      const a = document.createElement("a")
      a.href = URL.createObjectURL(blob)
      a.download = fileName
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 1000)
    })
  } catch { // Safari's own HLS player: a picture from another address can't be read
    return false
  }
  return true
}

export type SnapshotResult = { ok: true; at: Date | null } | { ok: false; reason: string }

/** Playback: the frame on screen, named by its recorded time (`wallNow` is read when the frame is there). */
export async function saveRecordedFrame(video: HTMLVideoElement | null, camera: string, wallNow: () => number | null): Promise<SnapshotResult> {
  if (!video || !video.videoWidth || !(await frameReady(video))) return { ok: false, reason: "No picture yet, try again" }
  const wall = wallNow()
  const at = wall == null ? null : new Date(wall)
  return saveFrame(video, snapshotName(camera, at)) ? { ok: true, at } : { ok: false, reason: "This browser can't save the picture" }
}
