import math
from urllib.parse import quote
from datetime import datetime, timedelta

from app.nodes.models import MediaNode, NodeState
from app.recordings.models import RecordingSegment

# Overlapping video (e.g. two nodes recorded during a failover) is played only once.
OVERLAP_TOLERANCE = timedelta(milliseconds=500)
GAP_TOLERANCE = timedelta(seconds=1)
UNAVAILABLE_NODE_STATES = (NodeState.UNREACHABLE, NodeState.OFFLINE)
# Trick (keyframe-only) playlists: one node request per this many parts (~16 s of recording with 4 s parts),
# about one request per second per camera at 16x. The node caps it at 8 (KEYFRAME_MAX_PARTS).
TRICK_GROUP_PARTS = 4


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def build_vod_playlist(
    segments: list[RecordingSegment], nodes: dict[int, MediaNode], start: datetime, end: datetime,
    access: str = "lan", video_only: bool = False, trick: bool = False, fill_gaps: bool = False,
    token: str | None = None,
) -> str | None:
    """HLS VOD playlist pointing directly at the media nodes that hold each chunk.

    Each chunk = one EXT-X-MAP (init) + N parts. Parts start on keyframes whenever the camera
    GOP lines up with the recorder's fragments; the player can seek to any part.
    `video_only` asks the nodes for the video track alone (browsers: see media_node recordings/utils.py).
    `trick` (fast playback / scrubbing) lists keyframe-only segments instead, each covering up to
    TRICK_GROUP_PARTS parts with the same total duration; always video only.
    `fill_gaps` (the desktop's libmpv): each segment's EXTINF lasts until the next segment starts, so playlist time
    equals real time across recording gaps. FFmpeg's HLS demuxer places a seek by adding up EXTINF durations, so
    without this a seek or a start position past a gap lands later by the length of the gap (measured 2026-12-01:
    ~570 s after a 590 s gap). Playback itself still runs straight on across a gap (the media timestamps jump).
    Returns None when nothing playable is in range.
    """
    video_only = video_only or trick
    # `token`: signed media token (40_EXTERNAL_STREAM_API_PLAN.md §5), added to every node URL when given
    t = f"t={quote(token, safe='')}" if token else ""
    query = "?" + "&".join(x for x in ("video_only=true" if video_only else "", t) if x)
    query = "" if query == "?" else query
    amp_t = f"&{t}" if t else ""
    body: list[str] = []
    max_part = 1.0
    cursor = start
    prev_end: datetime | None = None
    prev_codec: str | None = None
    prev_config: str | None = None
    entries: list[tuple[int, datetime, datetime]] = []  # (body index of the EXTINF line, start, end)
    for seg in segments:
        node = nodes.get(seg.node_id)
        if node is None or node.state in UNAVAILABLE_NODE_STATES:
            continue

        chosen = []
        t = seg.start_time
        for index, dur_ms in enumerate(seg.parts):
            part_start, part_end = t, t + timedelta(milliseconds=dur_ms)
            t = part_end
            if part_end <= start or part_start >= end:
                continue
            if part_end <= cursor + OVERLAP_TOLERANCE:
                continue
            chosen.append((index, dur_ms, part_start, part_end))
        if not chosen:
            continue
        cursor = max(cursor, chosen[-1][3])

        # Nodes serve parts on one absolute timeline, so consecutive chunks join seamlessly.
        # A decoder configuration change (including resolution/SPS/PPS) needs a fresh boundary.
        api_url = node.api_url_for(access) if hasattr(node, "api_url_for") else node.api_url
        base = f"{api_url.rstrip('/')}/api/v1/media/{seg.id}"
        config = seg.config_signature
        gap = not fill_gaps and chosen[0][2] - prev_end > GAP_TOLERANCE if body else False
        if body and (seg.codec != prev_codec or config != prev_config or gap):
            body.append("#EXT-X-DISCONTINUITY")
        prev_end, prev_codec = chosen[-1][3], seg.codec
        prev_config = config
        body.append(f'#EXT-X-MAP:URI="{base}/init.mp4{query}"')
        body.append(f"#EXT-X-PROGRAM-DATE-TIME:{_iso(chosen[0][2])}")
        if trick:
            for g in range(0, len(chosen), TRICK_GROUP_PARTS):
                group = chosen[g : g + TRICK_GROUP_PARTS]
                seconds = sum(dur_ms for _, dur_ms, _, _ in group) / 1000
                max_part = max(max_part, seconds)
                entries.append((len(body), group[0][2], group[-1][3]))
                body.append(f"#EXTINF:{seconds:.3f},")
                body.append(f"{base}/keyframes/{group[0][0]}.m4s?count={len(group)}{amp_t}")
            continue
        for index, dur_ms, part_start, part_end in chosen:
            seconds = dur_ms / 1000
            max_part = max(max_part, seconds)
            entries.append((len(body), part_start, part_end))
            body.append(f"#EXTINF:{seconds:.3f},")
            body.append(f"{base}/part/{index}.m4s{query}")

    if not body:
        return None
    if fill_gaps:
        # each EXTINF ends where the next segment starts; rounded against the running total so ms don't add up
        origin, printed = entries[0][1], 0.0
        for i, (line, seg_start, seg_end) in enumerate(entries):
            until = max(entries[i + 1][1], seg_start) if i + 1 < len(entries) else seg_end
            seconds = max(0.001, round((until - origin).total_seconds() - printed, 3))
            printed += seconds
            max_part = max(max_part, seconds)
            body[line] = f"#EXTINF:{seconds:.3f},"
    header = [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        f"#EXT-X-TARGETDURATION:{math.ceil(max_part)}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        # No EXT-X-INDEPENDENT-SEGMENTS: when a camera GOP does not line up with the recorder's
        # fragments, some parts start mid-GOP (see media_node fMP4 indexer).
    ]
    return "\n".join(header + body + ["#EXT-X-ENDLIST", ""])


_AUDIO_CODECS = {"aac", "opus", "g711", "g711a", "g711u", "g722", "lpcm", "g726"}


def _audio_codec(seg: RecordingSegment) -> str | None:
    if seg.audio_codec:
        return seg.audio_codec.lower()
    # Backward compatibility: old node indexes stored "h264+g711u" in the aggregate codec column.
    return next((c for c in (seg.codec or "").lower().split("+") if c in _AUDIO_CODECS), None)


def build_audio_playlist(
    segments: list[RecordingSegment], nodes: dict[int, MediaNode], start: datetime, end: datetime,
    access: str = "lan", token: str | None = None,
) -> str | None:
    """Audio-only HLS. Nodes convert each selected slice to AAC; recorded video remains untouched."""
    body: list[str] = []
    max_duration = 1.0
    cursor = start
    previous_end: datetime | None = None
    for seg in segments:
        node = nodes.get(seg.node_id)
        if node is None or node.state in UNAVAILABLE_NODE_STATES or not _audio_codec(seg):
            continue
        clip_start = max(start, seg.start_time, cursor)
        clip_end = min(end, seg.end_time)
        if clip_end <= clip_start:
            continue
        if body and previous_end is not None and clip_start - previous_end > GAP_TOLERANCE:
            body.append("#EXT-X-DISCONTINUITY")
        offset_ms = max(0, round((clip_start - seg.start_time).total_seconds() * 1000))
        duration_ms = max(1, round((clip_end - clip_start).total_seconds() * 1000))
        seconds = duration_ms / 1000
        max_duration = max(max_duration, seconds)
        api_url = node.api_url_for(access) if hasattr(node, "api_url_for") else node.api_url
        base = f"{api_url.rstrip('/')}/api/v1/media/{seg.id}/audio.aac"
        body.extend([
            f"#EXT-X-PROGRAM-DATE-TIME:{_iso(clip_start)}",
            f"#EXTINF:{seconds:.3f},",
            f"{base}?start_ms={offset_ms}&duration_ms={duration_ms}" + (f"&t={quote(token, safe='')}" if token else ""),
        ])
        previous_end = clip_end
        cursor = clip_end
    if not body:
        return None
    return "\n".join([
        "#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{math.ceil(max_duration)}",
        "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-PLAYLIST-TYPE:VOD", *body, "#EXT-X-ENDLIST", "",
    ])
