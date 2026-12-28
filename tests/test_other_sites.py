"""A page of another website, open in the same browser, must not be able to use EvalBench."""
import pytest

from backend.models import EvalRun

@pytest.fixture()
def db(own_db):
    return own_db


HERE = ["http://localhost:5173", "http://127.0.0.1:5173", "http://[::1]:5173"]
ELSEWHERE = ["https://example.com", "http://localhost.example.com", "http://192.0.2.7:5173", "null", "nonsense"]


@pytest.mark.parametrize("origin", ELSEWHERE)
def test_another_site_cannot_delete_the_results(client, db, origin):
    db.add(EvalRun(status="completed", config_json={}))
    db.commit()
    assert client.post("/api/settings/wipe-data", headers={"Origin": origin}).status_code == 403
    assert db.query(EvalRun).count() == 1


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/eval-runs/1/judge"), ("POST", "/api/eval-runs/1/retry"), ("POST", "/api/models/discover"),
    ("PUT", "/api/settings/judge_model"), ("DELETE", "/api/datasets/1")])
def test_another_site_cannot_change_or_start_anything(client, method, path):
    assert client.request(method, path, headers={"Origin": "https://example.com"}).status_code == 403


@pytest.mark.parametrize("origin", HERE)
def test_our_own_pages_can(client, origin):
    assert client.post("/api/settings/wipe-data", headers={"Origin": origin}).status_code == 200


def test_a_request_from_no_page_can(client):
    assert client.post("/api/settings/wipe-data").status_code == 200


@pytest.mark.parametrize("host,status", [
    ("localhost:8001", 200), ("127.0.0.1:8001", 200), ("[::1]:8001", 200), ("example.com:8001", 403)])
def test_a_name_that_only_points_at_this_computer_is_refused(client, host, status):
    """Otherwise a site could give its own name the address 127.0.0.1, and read everything."""
    assert client.get("/api/alive", headers={"Host": host}).status_code == status
