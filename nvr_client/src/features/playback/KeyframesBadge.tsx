/** Shown while fast playback (above 4x) or playhead dragging plays the keyframes-only playlist. Information only. */
export function KeyframesBadge() {
  return (
    <span data-testid="keyframes-badge" title="Fast playback shows keyframes only, to save decoding and network"
      className="rounded-full border border-primary/35 bg-primary/15 px-2 py-0.5 text-xs font-medium text-primary">
      Keyframes
    </span>
  )
}
