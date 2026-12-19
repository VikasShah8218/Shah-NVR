"""F-045 / F-063 on the node (docs/TEST_REPORT_FIX_PLAN.md A): a lone surrogate or NUL in a request is refused (422)
before any route runs. The guard file is the same as central's."""

from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from utilities.text_guard import refuse_bad_text


class Body(BaseModel):
    label: str


def _app():
    app = FastAPI(dependencies=[Depends(refuse_bad_text)])
    seen = []

    @app.post("/things")
    async def create(body: Body):
        seen.append(body.label)
        return {"ok": True}

    @app.get("/things/{name}")
    async def read(name: str, q: str = ""):
        return {"name": name, "q": q}

    return TestClient(app), seen


def test_bad_text_refused_before_the_route():
    c, seen = _app()
    r = c.post("/things", content=b'{"label": "x\\ud800"}', headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "label"]
    r = c.post("/things", content=b'{"label": "x\\u0000"}', headers={"content-type": "application/json"})
    assert r.status_code == 422
    assert c.get("/things/a", params={"q": "\x00"}).status_code == 422
    assert c.get("/things/a%00b").status_code == 422
    assert seen == []
    assert c.post("/things", json={"label": "Gate नमस्ते 😀"}).status_code == 200 and seen == ["Gate नमस्ते 😀"]
    assert c.post("/things", content=b"not json", headers={"content-type": "application/json"}).status_code == 422


def test_node_app_uses_the_guard_and_the_file_matches_central():
    import main

    assert any(d.dependency is refuse_bad_text for d in main.app.router.dependencies)
    root = Path(__file__).resolve().parents[2]
    a = (root / "central_manager/utilities/text_guard.py").read_text(encoding="utf-8")
    b = (root / "media_node/utilities/text_guard.py").read_text(encoding="utf-8")
    assert a == b
