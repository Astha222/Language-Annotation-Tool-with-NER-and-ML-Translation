"""The admin's Rent / Renew form shows the user's pending ID rent request and answers it.

* GET /api/admin/users gives each user's pending request (days, note, limits), so the form can start from it.
* Saving the form with request_id approves that request: the admin may keep the days or change them, the request stops
  waiting, the user sees the admin's message on it, and the rental log says what was asked.
* A request that was already answered cannot be approved again from an old form (409)."""
import uuid

import pytest

OWNER_PASSWORD = "owner-pass-123"


def _name(prefix):
    return prefix + uuid.uuid4().hex[:8]


def _headers(client, name, password="password123"):
    r = client.post("/api/auth/login", json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


@pytest.fixture
def owner(client, main_module, monkeypatch):
    name = _name("owner")
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", OWNER_PASSWORD)
    monkeypatch.setenv("ADMIN_EMAIL", f"{name}@example.com")
    main_module.seed_admin_from_env()
    return _headers(client, name, OWNER_PASSWORD)


@pytest.fixture
def renter(client):
    """A user who registered for a rented ID and asked for 10 days."""
    name = _name("r")
    r = client.post("/api/auth/register", json={"username": name, "email": f"{name}@example.com", "password": "password123",
                                                "account_type": "rented", "rental_days": 10, "rental_note": "thesis work"})
    assert r.status_code == 201, r.text
    return r.json()["id"], name


def _listed(client, owner, uid):
    users = client.get("/api/admin/users", headers=owner).json()["users"]
    return next(u for u in users if u["id"] == uid)


def _grant(client, owner, uid, **body):
    return client.post(f"/api/admin/users/{uid}/rent", headers=owner, json={
        "mode": "set", "access_policy": "annotator", "access_extras": [], "rent_max_analyses": 50, **body})


def test_the_user_list_shows_the_pending_request(client, owner, renter):
    uid, _ = renter
    req = _listed(client, owner, uid)["pending_request"]
    assert req["requested_days"] == 10 and req["note"] == "thesis work" and req["status"] == "pending"


def test_approving_as_asked_closes_the_request(client, owner, renter):
    uid, name = renter
    req = _listed(client, owner, uid)["pending_request"]
    r = _grant(client, owner, uid, duration_days=10, request_id=req["id"], admin_note="Welcome")
    assert r.status_code == 200, r.text
    assert r.json()["pending_request"] is None and 9 < r.json()["rent_days_left"] <= 10
    mine = client.get("/api/rental/status", headers=_headers(client, name)).json()["requests"]
    assert mine[0]["status"] == "approved" and mine[0]["admin_note"] == "Welcome"
    log = client.get(f"/api/admin/rental-logs?user_id={uid}", headers=owner).json()["logs"][0]
    assert log["action"] == "approved_request" and "as asked" in log["details"]


def test_the_admin_can_change_the_days(client, owner, renter):
    uid, _ = renter
    req = _listed(client, owner, uid)["pending_request"]
    r = _grant(client, owner, uid, duration_days=30, request_id=req["id"])
    assert r.status_code == 200, r.text
    assert 29 < r.json()["rent_days_left"] <= 30
    log = client.get(f"/api/admin/rental-logs?user_id={uid}", headers=owner).json()["logs"][0]
    assert log["duration_days"] == 30 and "asked 10 days" in log["details"]


def test_a_rental_without_request_id_still_answers_the_waiting_request(client, owner, renter):
    uid, _ = renter
    assert _grant(client, owner, uid, duration_days=15).status_code == 200
    assert _listed(client, owner, uid)["pending_request"] is None
    pending = client.get("/api/admin/rental-requests?status=pending", headers=owner).json()["requests"]
    assert all(q["user_id"] != uid for q in pending)


def test_an_answered_request_cannot_be_approved_again(client, owner, renter):
    uid, _ = renter
    req = _listed(client, owner, uid)["pending_request"]
    assert client.post(f"/api/admin/rental-requests/{req['id']}/decide", headers=owner,
                       json={"decision": "rejected"}).status_code == 200
    assert _grant(client, owner, uid, duration_days=10, request_id=req["id"]).status_code == 409


def test_a_renewal_without_a_request_is_logged_as_before(client, owner, renter):
    uid, _ = renter
    _grant(client, owner, uid, duration_days=10)
    r = _grant(client, owner, uid, duration_days=5, mode="extend")
    assert r.status_code == 200 and r.json()["pending_request"] is None
    log = client.get(f"/api/admin/rental-logs?user_id={uid}", headers=owner).json()["logs"][0]
    assert log["action"] == "renewed"
