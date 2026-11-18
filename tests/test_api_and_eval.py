from conftest import QUESTION
from fastapi.testclient import TestClient

from patentflow.api import main as api_main
from patentflow.evaluation.metrics import main as eval_main


def client(service):
    api_main.app.dependency_overrides[api_main.svc] = lambda: service
    return TestClient(api_main.app)


def test_api_full_flow(service):
    c = client(service)
    assert c.get("/health").json()["status"] == "ok"
    provs = c.get("/providers").json()
    assert provs["offline"]["available"] and not provs["patentsview"]["available"]
    r = c.post("/runs?sync=true", json={"question": QUESTION})
    assert r.status_code == 201 and r.json()["status"] == "awaiting_review"
    rid = r.json()["run_id"]
    run = c.get(f"/runs/{rid}").json()
    assert run["facts"] and c.get(f"/runs/{rid}/events").json()
    fid = run["facts"][0]["fact_id"]
    rv = c.post(f"/runs/{rid}/facts/{fid}/review", json={"decision": "excluded"}).json()
    assert rv["in_report"] is False
    assert (
        c.post(f"/runs/{rid}/facts/F_nope/review", json={"decision": "accepted"}).status_code == 409
    )
    assert "DRAFT" in c.get(f"/runs/{rid}/export/md").text
    assert c.get(f"/runs/{rid}/export/pdf").status_code == 400
    assert c.post(f"/runs/{rid}/approve", json={}).json()["status"] == "approved"
    assert c.post(f"/runs/{rid}/approve", json={}).status_code == 409
    exp = c.get(f"/runs/{rid}/export/html")
    assert exp.headers["content-type"].startswith("text/html")
    assert c.get("/runs/run_missing").status_code == 404
    assert c.post("/runs", json={"question": "short"}).status_code == 422
    api_main.app.dependency_overrides.clear()


def test_eval_meets_floor(capsys):
    assert eval_main(["--min-precision", "0.85"]) == 0
    out = capsys.readouterr().out
    assert "citation precision" in out and "22/22" in out or "rate 1.000" in out
