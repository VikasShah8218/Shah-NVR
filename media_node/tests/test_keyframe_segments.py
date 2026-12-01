"""Keyframe-only ("trick") segments for fast playback and scrubbing (app/recordings/utils.py keyframe_segment).

Synthetic MediaMTX-like chunk: video (track 1, timescale 90000, 30 fps) + audio (track 2) per ~1 s fragment,
keyframes wherever the test puts them (also mid-fragment)."""

import struct
from datetime import datetime, timezone

import pytest

from app.recordings.utils import (
    SAMPLE_IS_NON_SYNC,
    TIMELINE_EPOCH,
    Mp4IndexError,
    _children,
    _find,
    index_fmp4,
    keyframe_segment,
)

VIDEO, AUDIO = 1, 2
TS = 90000
FRAME = 3000  # 30 fps
START = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


def box(typ, *parts):
    body = b"".join(parts)
    return struct.pack(">I4s", len(body) + 8, typ) + body


def full(typ, version_flags, *parts):
    return box(typ, struct.pack(">I", version_flags), *parts)


def trak(track_id, handler, timescale):
    tkhd = full(b"tkhd", 0, bytes(8), struct.pack(">I", track_id), bytes(68))
    mdia = box(b"mdia", full(b"mdhd", 0, bytes(8), struct.pack(">I", timescale), bytes(8)),
               full(b"hdlr", 0, bytes(4), handler, bytes(12)))
    return box(b"trak", tkhd, mdia)


def init_segment():
    trex = [full(b"trex", 0, struct.pack(">IIIII", i, 1, 0, 0, 0)) for i in (VIDEO, AUDIO)]
    moov = box(b"moov", box(b"mvhd", bytes(100)), trak(VIDEO, b"vide", TS), trak(AUDIO, b"soun", 48000),
               box(b"mvex", *trex))
    return box(b"ftyp", b"iso5") + moov


def frame_bytes(n, key):
    return (b"K" if key else b"p") + n.to_bytes(4, "big") + bytes(20 if key else 5)


def traf(track_id, base_time, samples, data_offset):
    """samples = [(duration, size, flags, cts)]"""
    rows = b"".join(struct.pack(">IIIi", *s) for s in samples)
    trun = full(b"trun", 0x01000F01, struct.pack(">Ii", len(samples), data_offset), rows)
    return box(b"traf", full(b"tfhd", 0x020000, struct.pack(">I", track_id)),
               full(b"tfdt", 0x01000000, struct.pack(">Q", base_time)), trun)


def build_chunk(keys, frames=150, per_fragment=30, cts=0, t0=0):
    """A chunk of `frames` video frames, keyframes at the given frame numbers, one fragment per `per_fragment`."""
    out = bytearray(init_segment())
    for first in range(0, frames, per_fragment):
        nums = range(first, min(first + per_fragment, frames))
        payloads = [frame_bytes(n, n in keys) for n in nums]
        vs = [(FRAME, len(p), 0 if n in keys else SAMPLE_IS_NON_SYNC, cts) for n, p in zip(nums, payloads)]
        audio = b"A" * 7
        as_ = [(1024, len(audio), 0, 0)]
        mfhd = full(b"mfhd", 0, struct.pack(">I", first + 1))
        probe = box(b"moof", mfhd, traf(VIDEO, t0 + first * FRAME, vs, 0), traf(AUDIO, first * 1600, as_, 0))
        v_off = len(probe) + 8
        a_off = v_off + sum(len(p) for p in payloads)
        moof = box(b"moof", mfhd, traf(VIDEO, t0 + first * FRAME, vs, v_off), traf(AUDIO, first * 1600, as_, a_off))
        out += moof + box(b"mdat", *payloads, audio)
    return bytes(out)


def parse(seg):
    """(tfdt, [(duration, flags, cts, payload)]) of a keyframe segment."""
    (moof_s, moof_e), (mdat_s, _) = _find(seg, 0, len(seg), b"moof"), _find(seg, 0, len(seg), b"mdat")
    trafs = [(s, e) for t, s, e in _children(seg, moof_s, moof_e) if t == b"traf"]
    assert len(trafs) == 1  # video only
    s, e = trafs[0]
    tfhd, tfdt, trun = (_find(seg, s, e, t) for t in (b"tfhd", b"tfdt", b"trun"))
    assert struct.unpack_from(">I", seg, tfhd[0] + 4)[0] == VIDEO
    base = struct.unpack_from(">Q", seg, tfdt[0] + 4)[0]
    count, offset = struct.unpack_from(">Ii", seg, trun[0] + 4)
    assert moof_s - 8 + offset == mdat_s
    rows, pos = [], moof_s - 8 + offset
    for i in range(count):
        dur, size, flags, cts = struct.unpack_from(">IIIi", seg, trun[0] + 12 + i * 16)
        rows.append((dur, flags, cts, seg[pos:pos + size]))
        pos += size
    return base, rows


def absolute(dts):
    return dts + round((START - TIMELINE_EPOCH).total_seconds() * TS)


def make(tmp_path, data, part_seconds=2.0):
    path = tmp_path / "chunk.mp4"
    path.write_bytes(data)
    return path, index_fmp4(path, part_seconds)


def segment(path, idx, first, last):
    a, b = idx.parts[first], idx.parts[last]
    return keyframe_segment(path, idx.init_size, a["o"], b["o"] + b["s"], idx.tracks, START, first + 1)


def test_only_keyframes_each_lasting_until_the_next(tmp_path):
    path, idx = make(tmp_path, build_chunk(keys={0, 45, 90, 135}))
    seg = segment(path, idx, 0, len(idx.parts) - 1)
    base, rows = parse(seg)
    assert base == absolute(0)
    assert [r[3] for r in rows] == [frame_bytes(n, True) for n in (0, 45, 90, 135)]  # exact sample bytes
    assert [r[0] for r in rows] == [45 * FRAME, 45 * FRAME, 45 * FRAME, 15 * FRAME]
    assert all(not r[1] & SAMPLE_IS_NON_SYNC for r in rows)


def test_duration_equals_the_parts_it_replaces(tmp_path):
    path, idx = make(tmp_path, build_chunk(keys={0, 45, 90, 135}))
    for i in range(len(idx.parts)):
        _, rows = parse(segment(path, idx, i, i))
        assert sum(r[0] for r in rows) * 1000 // TS == idx.parts[i]["d"]


def test_consecutive_segments_join_without_gaps(tmp_path):
    path, idx = make(tmp_path, build_chunk(keys={0, 45, 90, 135}))
    t = None
    for i in range(len(idx.parts)):
        base, rows = parse(segment(path, idx, i, i))
        if t is not None:
            assert base == t
        t = base + sum(r[0] for r in rows)
    assert t == absolute(150 * FRAME)


def test_range_starting_mid_gop_starts_with_the_previous_keyframe(tmp_path):
    # GOP 5 s (one keyframe at the chunk start), 1 s target: the indexer cuts at 1.5x -> parts of 2 s, 2 s, 1 s
    path, idx = make(tmp_path, build_chunk(keys={0}), part_seconds=1.0)
    assert [p["d"] for p in idx.parts] == [2000, 2000, 1000] and not idx.parts[1]["k"]
    base, rows = parse(segment(path, idx, 1, 1))
    assert base == absolute(60 * FRAME)
    assert len(rows) == 1 and rows[0][3] == frame_bytes(0, True) and rows[0][0] == 60 * FRAME


def test_keyframe_mid_range_after_a_leading_gap(tmp_path):
    # part 1 (frames 60..119) starts mid-GOP, its keyframe is frame 75: the previous keyframe fills 60..74
    path, idx = make(tmp_path, build_chunk(keys={0, 75}), part_seconds=1.0)
    assert idx.parts[1]["o"] > idx.parts[0]["o"] and not idx.parts[1]["k"]
    base, rows = parse(segment(path, idx, 1, 1))
    assert base == absolute(60 * FRAME)
    assert [r[3] for r in rows] == [frame_bytes(0, True), frame_bytes(75, True)]
    assert [r[0] for r in rows] == [15 * FRAME, 45 * FRAME]


def test_composition_offset_is_kept(tmp_path):
    path, idx = make(tmp_path, build_chunk(keys={0, 90}, cts=2 * FRAME))
    _, rows = parse(segment(path, idx, 0, len(idx.parts) - 1))
    assert {r[2] for r in rows} == {2 * FRAME}


def test_timestamps_are_rebased_from_the_files_first_decode_time(tmp_path):
    path, idx = make(tmp_path, build_chunk(keys={0, 90}, t0=123_000))
    base, _ = parse(segment(path, idx, 0, 0))
    assert base == absolute(0)


def test_legacy_index_without_tracks_keeps_file_timestamps(tmp_path):
    path, idx = make(tmp_path, build_chunk(keys={0, 90}, t0=123_000))
    a = idx.parts[0]
    base, _ = parse(keyframe_segment(path, idx.init_size, a["o"], a["o"] + a["s"], {}, START))
    assert base == 123_000


def test_no_video_samples_raises(tmp_path):
    path, idx = make(tmp_path, build_chunk(keys={0}))
    with pytest.raises(Mp4IndexError):
        keyframe_segment(path, idx.init_size, idx.init_size, idx.init_size, idx.tracks, START)


def test_route_serves_keyframes(tmp_path, monkeypatch):
    import asyncio

    from fastapi import HTTPException

    from app.recordings import router as r

    path, idx = make(tmp_path, build_chunk(keys={0, 45, 90, 135}))

    class Seg:
        parts, init_size, tracks, rel_path = idx.parts, idx.init_size, idx.tracks, path.name
        start_time = START

    async def fake_segment(_id):
        return Seg, tmp_path

    monkeypatch.setattr(r, "_segment", fake_segment)
    resp = asyncio.run(r.media_keyframes("x", 0, count=8))  # count past the end is clamped
    _, rows = parse(resp.body)
    assert len(rows) == 4 and resp.headers["cache-control"].startswith("public")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(r.media_keyframes("x", len(idx.parts), count=1))
    assert exc.value.status_code == 404
