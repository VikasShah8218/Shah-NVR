import createClient from "openapi-fetch"
import { accessToken, accessTokenNow, centralInit, handleUnauthorized, usesCookie } from "@/lib/auth/session"
import type { Paged } from "@/lib/pager"
import type { paths as CentralPaths } from "./central"
import type { paths as NodePaths } from "./node"
import type { ExportCreate, ExportJob } from "./types"

export class ApiError extends Error {
  readonly status: number
  /** Machine-readable reason when the server sends {"detail": {"code", "message"}} (ONVIF calls). */
  readonly code?: string
  readonly detail?: Record<string, unknown>

  constructor(status: number, message: string, detail?: Record<string, unknown>) {
    super(message)
    this.status = status
    this.detail = detail
    this.code = typeof detail?.code === "string" ? detail.code : undefined
  }
}

/** FastAPI errors: {"detail": "text"}, {"detail": {"code", "message"}} or {"detail": [{"msg": ...}, ...]}. */
function errorMessage(error: unknown, status: number): string {
  const detail = (error as { detail?: unknown } | undefined)?.detail
  if (typeof detail === "string") return detail
  if (detail && typeof detail === "object" && !Array.isArray(detail) && "message" in detail) return String(detail.message)
  if (Array.isArray(detail)) {
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg ?? ""}`)
      .join("; ")
  }
  return status ? `Request failed (HTTP ${status})` : "Server unreachable"
}

/** Resolve an openapi-fetch call to its data, or throw ApiError with the server's message. */
export async function unwrap<T>(call: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  let result
  try {
    result = await call
  } catch {
    throw new ApiError(0, "Server unreachable")
  }
  const { data, error, response } = result
  if (error !== undefined || !response.ok) {
    const detail = (error as { detail?: unknown } | undefined)?.detail
    const obj = detail && typeof detail === "object" && !Array.isArray(detail) ? (detail as Record<string, unknown>) : undefined
    throw new ApiError(response.status, errorMessage(error, response.status), obj)
  }
  return data as T
}

const centralClients = new Map<string, ReturnType<typeof createClient<CentralPaths>>>()
const nodeClients = new Map<string, ReturnType<typeof createClient<NodePaths>>>()

export function centralClient(baseUrl: string) {
  let c = centralClients.get(baseUrl)
  if (!c) {
    // server-side web sign-in: the session cookie goes along (credentials), see centralInit
    c = createClient<CentralPaths>({ baseUrl, fetch: (request: Request) => fetch(request, { credentials: centralInit(baseUrl).credentials }) })
    // Sign-in (docs/AUTH_INTEGRATION_PLAN.md): the access token on every call; a 401 ends or renews the session.
    c.use({
      async onRequest({ request }) {
        const token = await accessToken(baseUrl)
        if (token) request.headers.set("Authorization", `Bearer ${token}`)
        for (const [name, value] of Object.entries(centralInit(baseUrl).headers)) request.headers.set(name, value)
        return request
      },
      onResponse({ response }) {
        if (response.status === 401) handleUnauthorized(response.headers.get("x-auth-error"))
        return response
      },
    })
    centralClients.set(baseUrl, c)
  }
  return c
}

/** `?access_token=` for URLs a player or the browser opens itself (they cannot send the header). */
function withToken(centralUrl: string, query: URLSearchParams): URLSearchParams {
  const token = accessTokenNow(centralUrl)
  if (token) query.set("access_token", token)
  return query
}

/** Node tokens (docs/NODE_AUTH_PLAN.md): central gives one with the node detail; node-page reads send it. */
const nodeTokens = new Map<string, string>()

export function setNodeToken(apiUrl: string, token: string | null | undefined) {
  const baseUrl = apiUrl.replace(/\/+$/, "")
  if (token) nodeTokens.set(baseUrl, token)
  else nodeTokens.delete(baseUrl)
}

function nodeHeaders(baseUrl: string): Record<string, string> {
  const token = nodeTokens.get(baseUrl)
  return token ? { "X-Node-Token": token } : {}
}

/** Direct, read-only access to a media node's own API (status, paths, chunks, logs). */
export function nodeClient(apiUrl: string) {
  const baseUrl = apiUrl.replace(/\/+$/, "")
  let c = nodeClients.get(baseUrl)
  if (!c) {
    c = createClient<NodePaths>({ baseUrl })
    c.use({
      onRequest({ request }) {
        Object.entries(nodeHeaders(baseUrl)).forEach(([k, v]) => request.headers.set(k, v))
        return request
      },
    })
    nodeClients.set(baseUrl, c)
  }
  return c
}

export async function nodeGet<T>(apiUrl: string, path: string, query?: Record<string, string | number>): Promise<T> {
  const baseUrl = apiUrl.replace(/\/+$/, "")
  const url = new URL(baseUrl + path)
  Object.entries(query ?? {}).forEach(([k, v]) => url.searchParams.set(k, String(v)))
  let res: Response
  try {
    res = await fetch(url, { headers: nodeHeaders(baseUrl) })
  } catch {
    throw new ApiError(0, `Node unreachable at ${apiUrl}`)
  }
  if (!res.ok) throw new ApiError(res.status, `Node request failed (HTTP ${res.status})`)
  return (await res.json()) as T
}

export const mediaFileUrl = (apiUrl: string, segmentId: string, mediaToken?: string | null) =>
  withMediaToken(`${apiUrl.replace(/\/+$/, "")}/api/v1/media/${segmentId}/file.mp4`, mediaToken)

/** Adds the signed media token (?t=) to a node URL the app builds itself; unchanged while MEDIA_AUTH is off (null). */
export function withMediaToken(url: string, token?: string | null): string {
  if (!token) return url
  return `${url}${url.includes("?") ? "&" : "?"}t=${encodeURIComponent(token)}`
}

/** The URL without its signed media token, so a token refresh alone does not restart a live player. */
export function withoutToken(url: string | undefined | null): string | undefined {
  if (!url) return undefined
  try {
    const u = new URL(url)
    u.searchParams.delete("t")
    return u.toString()
  } catch {
    return url
  }
}

/**
 * `videoOnly`: for the browser player. G.711 recordings hold a PCM track MSE refuses; audio comes from audio.m3u8.
 * `trick`: keyframes only (fast playback above 4x, playhead dragging); always video only.
 */
export function playbackUrl(centralUrl: string, cameraId: number, profile: string, start: Date, end: Date, access: "lan" | "public", videoOnly = false, trick = false) {
  const q = new URLSearchParams({ profile, start: start.toISOString(), end: end.toISOString(), access })
  if (videoOnly) q.set("video_only", "true")
  if (trick) q.set("trick", "true")
  return `${centralUrl}/api/v1/playback/${cameraId}/index.m3u8?${withToken(centralUrl, q)}`
}

export function playbackAudioUrl(centralUrl: string, cameraId: number, profile: string, start: Date, end: Date, access: "lan" | "public") {
  const q = new URLSearchParams({ profile, start: start.toISOString(), end: end.toISOString(), access })
  return `${centralUrl}/api/v1/playback/${cameraId}/audio.m3u8?${withToken(centralUrl, q)}`
}

async function exportFetch<T>(centralUrl: string, path: string, init?: RequestInit): Promise<T> {
  let response: Response
  const token = await accessToken(centralUrl)
  const url = centralUrl.replace(/\/+$/, "") + path
  const cookie = centralInit(url)
  try {
    response = await fetch(url, {
      ...init, credentials: cookie.credentials, headers: {
        "Content-Type": "application/json", ...cookie.headers, ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(init?.headers ?? {}),
      },
    })
  } catch {
    throw new ApiError(0, "Server unreachable")
  }
  if (response.status === 401) handleUnauthorized(response.headers.get("x-auth-error"))
  if (!response.ok) {
    let error: unknown
    try { error = await response.json() } catch { error = undefined }
    const detail = (error as { detail?: unknown } | undefined)?.detail
    throw new ApiError(response.status, errorMessage(error, response.status),
      detail && typeof detail === "object" && !Array.isArray(detail) ? detail as Record<string, unknown> : undefined)
  }
  return response.json() as Promise<T>
}

export const listExports = (centralUrl: string, cameraId: number, limit = 10, offset = 0) =>
  exportFetch<Paged<ExportJob>>(centralUrl, `/api/v1/exports?camera_id=${cameraId}&limit=${limit}&offset=${offset}`)
export const createExport = (centralUrl: string, body: ExportCreate) =>
  exportFetch<ExportJob>(centralUrl, "/api/v1/exports", { method: "POST", body: JSON.stringify(body) })
export const cancelExport = (centralUrl: string, id: string) =>
  exportFetch<ExportJob>(centralUrl, `/api/v1/exports/${id}/cancel`, { method: "POST" })
export const packageDownloadUrl = (centralUrl: string, id: string, access: "lan" | "public") =>
  `${centralUrl.replace(/\/+$/, "")}/api/v1/export-packages/${id}/download?${withToken(centralUrl, new URLSearchParams({ access }))}`
export const exportDownloadUrl = (centralUrl: string, id: string, access: "lan" | "public") =>
  `${centralUrl.replace(/\/+$/, "")}/api/v1/exports/${id}/download?${withToken(centralUrl, new URLSearchParams({ access }))}`

/** hls.js options for central playlists: in server-side web sign-in the playlist request must carry the cookie
 *  (segments come from the media node with their own ticket, so only central URLs get credentials). */
export function centralHlsConfig(): { xhrSetup: (xhr: XMLHttpRequest, url: string) => void } {
  return { xhrSetup: (xhr, url) => { if (usesCookie(url)) xhr.withCredentials = true } }
}

