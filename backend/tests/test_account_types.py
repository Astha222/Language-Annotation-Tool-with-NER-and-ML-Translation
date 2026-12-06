"""Normal accounts and rented IDs.

* A normal account (the default on the register page) works at once with OPEN_REGISTRATION_POLICY / _EXTRAS (default: Annotator with
  upload and export) and has a daily limit (NORMAL_DAILY_MAX_ANALYSES / _CHARS, India-time day). The admin can still give it tasks, see
  its activity, change its access or disable it.
* A rented ID waits: registering sends a rental request that the admin approves with days, limits and a policy.
* OPEN_REGISTRATION_POLICY=none brings back approval for every new account (the rest of the suite runs that way, see conftest.py)."""
import uuid
from datetime import date, timedelta

import pytest

OWNER_PASSWORD = "owner-pass-123"
TEXT = "Satya Nadella visited Paris."


def _name(prefix):
    return prefix + uuid.uuid4().hex[:8]


def _headers(client, name, password="password123"):
    r = client.post("/api/auth/login", json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def _register(client, **extra):
    name = _name("u")
    r = client.post("/api/auth/register", json={"username": name, "email": f"{name}@example.com", "password": "password123", **extra})
    return r, name


def _ner(client, headers, text=TEXT):
    return client.post("/api/ner", json={"text": text, "lang": "en"}, headers=headers)


@pytest.fixture
def open_signup(monkeypatch):
    monkeypatch.setenv("OPEN_REGISTRATION_POLICY", "annotator")
    monkeypatch.setenv("OPEN_REGISTRATION_EXTRAS", "documents.upload,export.use")


@pytest.fixture
def owner(client, main_module, monkeypatch):
    name = _name("owner")
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", OWNER_PASSWORD)
    monkeypatch.setenv("ADMIN_EMAIL", f"{name}@example.com")
    main_module.seed_admin_from_env()
    return _headers(client, name, OWNER_PASSWORD)


# ── normal accounts ─────────────────────────────────────────────────────────
def test_a_normal_account_works_at_once_with_upload_and_export(client, open_signup):
    r, name = _register(client)
    assert r.status_code == 201, r.text
    me = r.json()
    assert me["access_state"] == "active" and me["access_policy"] == "annotator" and me["signup_type"] == "normal"
    assert {"ner.run", "translate.run", "tasks.work", "documents.upload", "export.use"} <= set(me["permissions"])
    assert "shared.view" not in me["permissions"]
    assert _ner(client, _headers(client, name)).status_code == 200


def test_the_admin_still_sees_and_controls_a_normal_account(client, open_signup, owner):
    r, name = _register(client)
    uid = r.json()["id"]
    activity = client.get(f"/api/admin/users/{uid}/activity", headers=owner).json()
    assert any(row["action"] == "register" for row in activity["items"]), activity
    assert client.patch(f"/api/admin/users/{uid}/access", json={"access_policy": "none", "access_extras": []}, headers=owner).status_code == 200
    assert _ner(client, _headers(client, name)).status_code == 403


def test_open_registration_off_means_every_account_waits(client, monkeypatch):
    monkeypatch.setenv("OPEN_REGISTRATION_POLICY", "none")
    r, _ = _register(client)
    assert r.status_code == 201 and r.json()["access_state"] == "pending"


def test_a_wrong_open_registration_setting_gives_no_access(client, monkeypatch):
    monkeypatch.setenv("OPEN_REGISTRATION_POLICY", "annotator")
    monkeypatch.setenv("OPEN_REGISTRATION_EXTRAS", "everything")
    r, _ = _register(client)
    assert r.status_code == 201 and r.json()["access_state"] == "pending"


# ── rented IDs ──────────────────────────────────────────────────────────────
def test_a_rented_id_waits_and_its_request_reaches_the_admin(client, open_signup, owner):
    r, name = _register(client, account_type="rented", rental_days=10, rental_note="for the course project")
    assert r.status_code == 201, r.text
    me = r.json()
    assert me["access_state"] == "pending" and me["signup_type"] == "rented"
    headers = _headers(client, name)
    assert _ner(client, headers).status_code == 403
    pending = client.get("/api/admin/rental-requests?status=pending", headers=owner).json()["requests"]
    req = next(q for q in pending if q["user_id"] == me["id"])
    assert req["requested_days"] == 10 and req["note"] == "for the course project"
    r = client.post(f"/api/admin/rental-requests/{req['id']}/decide", headers=owner, json={
        "decision": "approved", "access_policy": "annotator", "access_extras": [], "rent_max_analyses": 5})
    assert r.status_code == 200, r.text
    assert _ner(client, headers).status_code == 200
    after = client.get("/api/auth/me", headers=headers).json()
    assert after["is_rented"] and after["rent_used_analyses"] == 1 and after["daily_usage"]["applies"] is False


@pytest.mark.parametrize("extra", [{"account_type": "vip"}, {"account_type": "rented", "rental_days": 0},
                                   {"account_type": "rented", "rental_note": "x" * 501}])
def test_wrong_registration_choices_create_nothing(client, open_signup, extra):
    r, name = _register(client, **extra)
    assert r.status_code == 400
    assert client.post("/api/auth/login", json={"username": name, "password": "password123"}).status_code == 401


# ── daily limit ─────────────────────────────────────────────────────────────
def test_the_daily_analysis_limit_and_the_next_day(client, main_module, open_signup, monkeypatch):
    monkeypatch.setenv("NORMAL_DAILY_MAX_ANALYSES", "2")
    monkeypatch.setenv("NORMAL_DAILY_MAX_CHARS", "0")
    r, name = _register(client)
    headers = _headers(client, name)
    assert _ner(client, headers).status_code == 200
    assert _ner(client, headers).status_code == 200
    third = _ner(client, headers)
    assert third.status_code == 429 and "Daily limit reached" in third.json()["detail"]
    usage = client.get("/api/auth/me", headers=headers).json()["daily_usage"]
    assert usage == {"applies": True, "max_analyses": 2, "max_chars": 0, "used_analyses": 2, "used_chars": 2 * len(TEXT)}
    db = main_module.SessionLocal()                                      # as if the day had changed
    db.query(main_module.UserDB).filter(main_module.UserDB.username == name).update(
        {main_module.UserDB.day_date: (date.fromisoformat(main_module._india_today()) - timedelta(days=1)).isoformat()})
    db.commit()
    db.close()
    assert client.get("/api/auth/me", headers=headers).json()["daily_usage"]["used_analyses"] == 0
    assert _ner(client, headers).status_code == 200


def test_the_daily_character_limit_takes_nothing_when_refused(client, open_signup, monkeypatch):
    monkeypatch.setenv("NORMAL_DAILY_MAX_ANALYSES", "0")
    monkeypatch.setenv("NORMAL_DAILY_MAX_CHARS", str(len(TEXT) + 5))
    r, name = _register(client)
    headers = _headers(client, name)
    assert _ner(client, headers).status_code == 200
    assert _ner(client, headers).status_code == 429
    assert client.get("/api/auth/me", headers=headers).json()["daily_usage"]["used_chars"] == len(TEXT)


def test_failed_work_gives_the_daily_usage_back(client, main_module, open_signup, monkeypatch):
    monkeypatch.setenv("NORMAL_DAILY_MAX_ANALYSES", "3")
    r, name = _register(client)
    db = main_module.SessionLocal()
    user = db.query(main_module.UserDB).filter(main_module.UserDB.username == name).one()
    db.close()
    assert main_module._reserve_usage(user, 2, 100) is True
    main_module._refund_usage(user.id, 2, 100)
    me = client.get("/api/auth/me", headers=_headers(client, name)).json()
    assert me["daily_usage"]["used_analyses"] == 0 and me["daily_usage"]["used_chars"] == 0


def test_the_owner_has_no_daily_limit(client, owner, monkeypatch):
    monkeypatch.setenv("NORMAL_DAILY_MAX_ANALYSES", "1")
    for _ in range(3):
        assert _ner(client, owner).status_code == 200


# ── accounts that waited under the old rule ─────────────────────────────────
def test_waiting_accounts_become_normal_once_except_deliberate_choices(client, main_module, owner, monkeypatch):
    m = main_module
    monkeypatch.setenv("OPEN_REGISTRATION_POLICY", "none")              # registered while every account needed approval
    plain = _register(client)[0].json()["id"]
    asked = _register(client)[0].json()["id"]
    chosen = _register(client)[0].json()["id"]
    disabled = _register(client)[0].json()["id"]
    client.post("/api/rental/request", json={"requested_days": 7}, headers=_headers(client, _username(m, asked)))
    # the admin gave access and took it away again (a change, so it is logged); setting No access on an account that already has
    # none changes nothing and is not logged, so such an account counts as waiting
    client.patch(f"/api/admin/users/{chosen}/access", json={"access_policy": "ner", "access_extras": []}, headers=owner)
    client.patch(f"/api/admin/users/{chosen}/access", json={"access_policy": "none", "access_extras": []}, headers=owner)
    client.patch(f"/api/admin/users/{disabled}", json={"is_active": False}, headers=owner)
    monkeypatch.setenv("OPEN_REGISTRATION_POLICY", "annotator")
    monkeypatch.setenv("OPEN_REGISTRATION_EXTRAS", "documents.upload,export.use")
    db = m.SessionLocal()
    try:
        assert m._open_waiting_accounts(db) >= 1
        db.commit()
        policies = {u.id: u.access_policy for u in db.query(m.UserDB).filter(m.UserDB.id.in_([plain, asked, chosen, disabled]))}
    finally:
        db.close()
    assert policies[plain] == "annotator"
    assert policies[asked] == "none" and policies[chosen] == "none" and policies[disabled] == "none"


def _username(m, uid):
    db = m.SessionLocal()
    try:
        return db.get(m.UserDB, uid).username
    finally:
        db.close()
