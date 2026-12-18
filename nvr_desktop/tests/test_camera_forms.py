from app.features.cameras.forms import create_body, stream_diff, update_body, validate


def form(**overrides):
    f = {
        "name": "Gate", "description": "", "username": "admin", "password": "", "retention_days": "7",
        "enabled": True,
        "streams": [
            {"profile": "main", "source_url": "rtsp://10.0.0.5/main", "record": True, "rtsp_transport": "tcp", "existing": False},
            {"profile": "sub", "source_url": "", "record": False, "rtsp_transport": "tcp", "existing": False},
        ],
    }
    f.update(overrides)
    return f


def test_valid_form_ignores_empty_new_streams():
    assert validate(form()) == []
    body = create_body(form())
    assert [s["profile"] for s in body["streams"]] == ["main"]
    assert body["description"] is None and body["password"] is None and body["retention_days"] == 7


def test_validation_messages():
    errors = validate(form(name=" ", retention_days="0", streams=[
        {"profile": "Main", "source_url": "http:/x", "record": True, "rtsp_transport": "tcp", "existing": False},
        {"profile": "Main", "source_url": "file://x", "record": True, "rtsp_transport": "tcp", "existing": False},
    ]))
    assert "Name is required." in errors
    assert "Stream profiles must be unique." in errors
    assert any("lowercase" in e for e in errors)
    assert any("must start with rtsp://" in e for e in errors)
    assert any("Retention" in e for e in errors)
    assert validate(form(streams=[])) == ["Add at least one stream URL."]


def test_update_body_keeps_password_when_empty():
    assert "password" not in update_body(form())
    assert update_body(form(password="new"))["password"] == "new"


def test_has_ptz_defaults_false_and_passes_through():
    assert create_body(form())["has_ptz"] is False      # unset -> False
    assert update_body(form())["has_ptz"] is False
    assert create_body(form(has_ptz=True))["has_ptz"] is True
    assert update_body(form(has_ptz=True))["has_ptz"] is True


def test_stream_diff():
    original = [
        {"profile": "main", "source_url": "rtsp://10.0.0.5/main", "record": True, "rtsp_transport": "tcp"},
        {"profile": "sub", "source_url": "rtsp://10.0.0.5/sub", "record": False, "rtsp_transport": "tcp"},
        {"profile": "old", "source_url": "rtsp://10.0.0.5/old", "record": False, "rtsp_transport": "tcp"},
    ]
    edited = form(streams=[
        {"profile": "main", "source_url": "rtsp://10.0.0.5/main", "record": True, "rtsp_transport": "tcp", "existing": True},
        {"profile": "sub", "source_url": "rtsp://10.0.0.5/sub2", "record": False, "rtsp_transport": "udp", "existing": True},
        {"profile": "third", "source_url": "rtsp://10.0.0.5/3", "record": False, "rtsp_transport": "tcp", "existing": False},
    ])
    diff = stream_diff(original, edited)
    assert [s["profile"] for s in diff["add"]] == ["third"]
    assert diff["update"] == [{"profile": "sub", "body": {"source_url": "rtsp://10.0.0.5/sub2", "record": False, "rtsp_transport": "udp"}}]
    assert diff["remove"] == ["old"]


def test_keep_until_full_sends_null_and_skips_days_check():
    f = form(retention_days="", keep_until_full=True)
    assert validate(f) == []
    assert create_body(f)["retention_days"] is None
    assert update_body(f)["retention_days"] is None
    assert create_body(form(retention_days="30"))["retention_days"] == 30
    assert any("Retention" in e for e in validate(form(retention_days="", keep_until_full=False)))


def test_recording_mode_fields():
    """Recording schedules: the schedule id only goes with mode "schedule"; a schedule mode needs one."""
    assert create_body(form())["recording_mode"] == "always" and create_body(form())["recording_schedule_id"] is None
    assert "Choose a recording schedule." in validate(form(recording_mode="schedule", recording_schedule_id=0))
    sched = form(recording_mode="schedule", recording_schedule_id=4)
    assert validate(sched) == []
    assert (create_body(sched)["recording_mode"], create_body(sched)["recording_schedule_id"]) == ("schedule", 4)
    never = update_body(form(recording_mode="never", recording_schedule_id=4))
    assert (never["recording_mode"], never["recording_schedule_id"]) == ("never", None)
    assert "recording_mode" not in update_body(form())  # older form: recording left unchanged


def test_event_recording_fields():
    """Event recording: Event mode, the before / after seconds and the marks switch go with the recording fields."""
    ev = form(recording_mode="event", events={"pre": 5, "post": 45, "marking": False})
    assert validate(ev) == []
    body = create_body(ev)
    assert body["recording_mode"] == "event" and body["recording_schedule_id"] is None
    assert (body["event_pre_seconds"], body["event_post_seconds"], body["event_marking"]) == (5, 45, False)
    assert update_body(ev)["event_post_seconds"] == 45
    assert "Before: 0–60 s, after: 0–600 s." in validate(form(events={"pre": 61, "post": 30, "marking": True}))
    assert "Before: 0–60 s, after: 0–600 s." in validate(form(events={"pre": -1, "post": 30, "marking": True}))
    assert "event_pre_seconds" not in create_body(form())  # no event section: left to the server's defaults


# ---------------------------------------------------------------- F-024: password for a new stream host

def _orig(has_password=True):
    return {"has_password": has_password, "onvif_host": "192.168.1.250",
            "streams": [{"profile": "main", "source_url": "rtsp://192.168.1.241/a", "record": True, "rtsp_transport": "tcp"}]}


def _diff(url):
    return {"add": [], "update": [{"profile": "main", "body": {"source_url": url, "record": True, "rtsp_transport": "tcp"}}],
            "remove": []}


def test_password_needed_for_a_new_stream_host():
    import pytest

    from app.features.cameras import forms as f

    same = f.with_password_for_new_hosts(_orig(), _diff("rtsp://192.168.1.241:8554/b"), None)
    assert "password" not in same["update"][0]["body"]
    assert "password" not in f.with_password_for_new_hosts(_orig(), _diff("rtsp://192.168.1.250/x"), None)["update"][0]["body"]
    with pytest.raises(ValueError, match="10.9.9.9"):
        f.with_password_for_new_hosts(_orig(), _diff("rtsp://10.9.9.9/x"), None)
    out = f.with_password_for_new_hosts(_orig(), _diff("rtsp://10.9.9.9/x"), "pw")
    assert out["update"][0]["body"]["password"] == "pw"
    assert "password" not in f.with_password_for_new_hosts(_orig(), _diff("rtsp://u:p@10.9.9.9/x"), None)["update"][0]["body"]
    assert "password" not in f.with_password_for_new_hosts(_orig(False), _diff("rtsp://10.9.9.9/x"), None)["update"][0]["body"]
