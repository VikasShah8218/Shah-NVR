"""ENS recordings -> Video Analytics (docs/ESSI-Service-doc/57_ENS_VA_ANALYTICS_PLAN.md): main recording by default,
meeting_<alert>_<hex8> process ids, ENS metadata, match by default, idempotent repeat, rerun, retention, poll."""

import json
from datetime import timedelta

import httpx
import respx

from tests.test_extvideo import ORIGIN, ROOM, c, manifest, node, post  # noqa: F401 (fixture)

VA = "https://va.test"


def va_on(monkeypatch, on=True):
    from settings.settings import settings
    for k, v in {"VA_ENABLED": on, "VA_BASE_URL": VA, "VA_AUTH_URL": "", "MEDIA_AUTH": False,
                 "FIELD_ENABLED": False}.items():
        monkeypatch.setattr(settings, k, v)


def meeting(c, files=("composite.mp4", "p1.mp4", "p2.mp4"), alert=None) -> tuple[int, list[str]]:
    body = json.loads(manifest(files))
    if alert is not None:
        body["alert"] = alert
    body["alert"]["latitude"], body["alert"]["longitude"], body["alert"]["district_name"] = 32.73, 74.86, "Jammu"
    ids = post(c, json.dumps(body, separators=(",", ":")).encode()).json()["video_ids"]
    nid = node(c)
    for _ in ids:
        job = c.post("/internal/v1/extvideo/claim", json={"node_id": nid, "free_bytes": 10 ** 9}).json()
        c.post(f"/internal/v1/extvideo/{job['id']}/complete", json={
            "node_id": nid, "relpath": f"2026-12-01/{job['id']}/{job['filename']}", "size_bytes": 1000,
            "duration_seconds": 60})
    col = c.get("/api/v1/extvideo/collections").json()["items"][0]["id"]
    return col, ids


def test_meeting_sends_only_the_main_recording_with_ens_metadata(c, monkeypatch):
    va_on(monkeypatch)
    col, ids = meeting(c, alert={"message": "ANPR", "anpr_alert_id": 45857})
    r = c.post(f"/api/v1/extvideo/collections/{col}/analytics", json={})
    assert r.status_code == 200, r.text
    jobs = r.json()
    assert len(jobs) == 1 and jobs[0]["item_id"] == ids[0] and jobs[0]["filename"] == "composite.mp4"
    assert jobs[0]["process_id"] == f"meeting_45857_{ids[0].removeprefix('ev_')[:8]}"
    assert jobs[0]["status"] == "pending" and jobs[0]["modes"] == ["anpr"]
    # the same request again: the same job, no second analysis
    again = c.post(f"/api/v1/extvideo/collections/{col}/analytics", json={}).json()
    assert again[0]["id"] == jobs[0]["id"]

    async def payload():
        from app.extvideo.models import ExtVideoItem
        from app.field.models import FieldHookJob
        job = await FieldHookJob.get(id=jobs[0]["id"])
        item = await ExtVideoItem.get(id=ids[0])
        return job.payload, item.expires_at, item.completed_at
    p, expires, done = c.portal.call(payload)
    assert p["backfill_type"] == "match" and p["generated_by"] == "SATARK"  # never blacklist by default
    assert (p["latitude"], p["longitude"], p["district_name"]) == (32.73, 74.86, "Jammu")
    assert "ENS room " + ROOM in p["details"] and "alert 45857" in p["details"]
    assert p["start_time"] > 1.7e9 and "rtsp_url" not in p
    assert expires is not None and expires - done >= timedelta(days=29)  # evidence kept


def test_chosen_files_one_job_each_and_room_slug_without_alert(c, monkeypatch):
    va_on(monkeypatch)
    col, ids = meeting(c)
    r = c.post(f"/api/v1/extvideo/collections/{col}/analytics",
               json={"item_ids": ids[1:], "modes": ["anpr", "face"], "backfill_type": "blacklist",
                     "landmark": "Airport Rd"})
    assert r.status_code == 200, r.text
    jobs = r.json()
    assert [j["item_id"] for j in jobs] == ids[1:] and len({j["process_id"] for j in jobs}) == 2
    assert all(j["process_id"].startswith(f"meeting_{ROOM}_") and j["modes"] == ["anpr", "frs"] for j in jobs)
    rerun = c.post(f"/api/v1/extvideo/items/{ids[1]}/analytics", json={"rerun": True}).json()
    assert rerun["process_id"] == jobs[0]["process_id"] + "-r2"
    assert c.post(f"/api/v1/extvideo/collections/{col}/analytics", json={"item_ids": ["ev_nope"]}).status_code == 404
    assert c.post(f"/api/v1/extvideo/items/{ids[0]}/analytics", json={"modes": ["fly"]}).status_code == 422
    listed = c.get(f"/api/v1/extvideo/collections/{col}/analytics").json()
    assert listed["enabled"] and len(listed["jobs"]) == 3


def test_va_off_refused(c, monkeypatch):
    va_on(monkeypatch, on=False)
    col, _ = meeting(c, files=("composite.mp4",))
    r = c.post(f"/api/v1/extvideo/collections/{col}/analytics", json={})
    assert r.status_code == 409 and "not enabled" in r.json()["detail"]
    assert c.get(f"/api/v1/extvideo/collections/{col}/analytics").json()["enabled"] is False


def test_worker_sends_mp4_link_and_polls_without_field_streams(c, monkeypatch):
    va_on(monkeypatch)
    col, ids = meeting(c, files=("composite.mp4",))
    job = c.post(f"/api/v1/extvideo/collections/{col}/analytics", json={}).json()[0]
    from app.field.hooks import hook_tick
    with respx.mock() as m:
        submit = m.post(f"{VA}/api/anpr/external-backfill").mock(return_value=httpx.Response(200, json={"job_id": 812}))
        c.portal.call(hook_tick)
        sent = json.loads(submit.calls[0].request.content)
        assert sent["process_id"] == job["process_id"]
        assert sent["rtsp_url"].startswith(f"http://10.0.0.5:7100/api/v1/extvideo/{ids[0]}/file")  # an MP4, not RTSP

        async def due():
            from app.field.models import FieldHookJob
            await FieldHookJob.filter(id=job["id"]).update(next_try_at=None)
        c.portal.call(due)
        m.get(f"{VA}/api/anpr/external-backfill/{job['process_id']}").mock(
            return_value=httpx.Response(200, json={"status": "done", "detections": 14}))
        c.portal.call(hook_tick)
    out = c.get(f"/api/v1/extvideo/collections/{col}/analytics").json()["jobs"][0]
    assert (out["status"], out["detections"], out["remote_status"]) == ("done", 14, "done")
    assert c.post(f"/api/v1/extvideo/analytics/{job['id']}/retry").status_code == 409  # only failed / stopped
