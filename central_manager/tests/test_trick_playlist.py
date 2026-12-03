"""Keyframe-only ("trick") playlists for fast playback and scrubbing (app/playback/utils.py, trick=True)."""

import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.nodes.models import NodeState
from app.playback.utils import TRICK_GROUP_PARTS, build_vod_playlist

START = datetime(2026, 12, 1, tzinfo=timezone.utc)
NODE = SimpleNamespace(api_url="http://node", state=NodeState.ACTIVE)


def segment(n, parts, node_id=1, codec="h264", offset_s=None):
    start = START + timedelta(seconds=60 * n if offset_s is None else offset_s)
    return SimpleNamespace(id=f"s{n}", node_id=node_id, codec=codec, config_signature=None, start_time=start,
                           end_time=start + timedelta(milliseconds=sum(parts)), parts=parts)


def entries(playlist):
    """[(seconds, url)] of the media segments."""
    lines = playlist.splitlines()
    return [(float(re.match(r"#EXTINF:([\d.]+),", line).group(1)), lines[i + 1])
            for i, line in enumerate(lines) if line.startswith("#EXTINF")]


def test_groups_parts_into_keyframe_segments_of_the_same_total_duration():
    seg = segment(0, [4000] * 10 + [2500])
    pl = build_vod_playlist([seg], {1: NODE}, START, START + timedelta(minutes=5), trick=True)
    got = entries(pl)
    assert TRICK_GROUP_PARTS == 4
    assert got == [
        (16.0, "http://node/api/v1/media/s0/keyframes/0.m4s?count=4"),
        (16.0, "http://node/api/v1/media/s0/keyframes/4.m4s?count=4"),
        (10.5, "http://node/api/v1/media/s0/keyframes/8.m4s?count=3"),
    ]
    assert sum(s for s, _ in got) == sum(seg.parts) / 1000
    assert '#EXT-X-MAP:URI="http://node/api/v1/media/s0/init.mp4?video_only=true"' in pl
    assert "#EXT-X-TARGETDURATION:16" in pl
    assert "/part/" not in pl


def test_range_inside_a_chunk_starts_at_the_first_part_it_touches():
    seg = segment(0, [4000] * 10)
    pl = build_vod_playlist([seg], {1: NODE}, START + timedelta(seconds=9), START + timedelta(seconds=30), trick=True)
    assert entries(pl) == [(16.0, "http://node/api/v1/media/s0/keyframes/2.m4s?count=4"),
                           (8.0, "http://node/api/v1/media/s0/keyframes/6.m4s?count=2")]
    assert "#EXT-X-PROGRAM-DATE-TIME:2026-12-01T00:00:08.000Z" in pl


def test_groups_never_cross_chunks_and_keep_discontinuities():
    segs = [segment(0, [4000] * 3), segment(1, [4000] * 3, codec="h265", offset_s=12)]
    pl = build_vod_playlist(segs, {1: NODE}, START, START + timedelta(minutes=1), trick=True)
    assert [u.rsplit("/api/v1/media/", 1)[1] for _, u in entries(pl)] == [
        "s0/keyframes/0.m4s?count=3", "s1/keyframes/0.m4s?count=3"]
    assert pl.count("#EXT-X-MAP") == 2 and pl.count("#EXT-X-DISCONTINUITY") == 1


def test_failover_overlap_is_played_once_and_unavailable_nodes_are_skipped():
    down = SimpleNamespace(api_url="http://down", state=NodeState.UNREACHABLE)
    other = SimpleNamespace(api_url="http://other", state=NodeState.ACTIVE)
    segs = [segment(0, [4000] * 4), segment(1, [4000] * 4, node_id=2, offset_s=0),
            segment(2, [4000] * 4, node_id=3, offset_s=8)]
    pl = build_vod_playlist(segs, {1: NODE, 2: down, 3: other}, START, START + timedelta(minutes=1), trick=True)
    assert [u for _, u in entries(pl)] == [
        "http://node/api/v1/media/s0/keyframes/0.m4s?count=4",
        "http://other/api/v1/media/s2/keyframes/2.m4s?count=2",
    ]


def test_normal_playlist_is_unchanged():
    seg = segment(0, [4000] * 2)
    pl = build_vod_playlist([seg], {1: NODE}, START, START + timedelta(minutes=1))
    assert [u for _, u in entries(pl)] == ["http://node/api/v1/media/s0/part/0.m4s", "http://node/api/v1/media/s0/part/1.m4s"]
    assert "video_only" not in pl and "keyframes" not in pl


def test_fill_gaps_makes_playlist_time_equal_real_time():
    # chunk 0: 10:00:00-10:00:08, a 592 s gap, chunk 1 from 10:10:00; tiny 3 ms gap before chunk 2
    segs = [segment(0, [4000, 4000], offset_s=0), segment(1, [4000, 4000], offset_s=600),
            segment(2, [4000], offset_s=608.003)]
    end = START + timedelta(minutes=20)
    plain = build_vod_playlist(segs, {1: NODE}, START, end)
    assert "#EXT-X-DISCONTINUITY" in plain and sum(s for s, _ in entries(plain)) == 20.0
    filled = build_vod_playlist(segs, {1: NODE}, START, end, fill_gaps=True)
    got = entries(filled)
    assert [s for s, _ in got] == [4.0, 596.0, 4.0, 4.003, 4.0]
    assert sum(s for s, _ in got) == pytest.approx(612.003)  # = last end - first start
    assert "#EXT-X-DISCONTINUITY" not in filled              # same codec: playback runs straight on
    assert "#EXT-X-TARGETDURATION:596" in filled
    trick = build_vod_playlist(segs, {1: NODE}, START, end, trick=True, fill_gaps=True)
    assert [s for s, _ in entries(trick)] == [600.0, 8.003, 4.0]


def test_fill_gaps_keeps_codec_discontinuities():
    segs = [segment(0, [4000], offset_s=0), segment(1, [4000], codec="h265", offset_s=30)]
    filled = build_vod_playlist(segs, {1: NODE}, START, START + timedelta(minutes=1), fill_gaps=True)
    assert filled.count("#EXT-X-DISCONTINUITY") == 1
    assert [s for s, _ in entries(filled)] == [30.0, 4.0]
