"""Failed-login limit, changing one's own password, resetting the owner's password from the settings, and co-admins.

The owner is the one admin (ADMIN_USERNAME). A co-admin is an account the owner gave the admin portal; it manages normal accounts but can
neither open nor change the owner or any co-admin (its own account included), and only the owner gives or takes the portal."""
import uuid

import pytest
from fastapi.testclient import TestClient

OWNER_PASSWORD = "owner-pass-123"


def _name(prefix):
    return prefix + uuid.uuid4().hex[:8]


def _login(client, name, password="password123"):
    return client.post("/api/auth/login", json={"username": name, "password": password})


def _headers(client, name, password="password123"):
    r = _login(client, name, password)
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def _register(client):
    name = _name("u")
    r = client.post("/api/auth/register", json={"username": name, "email": f"{name}@example.com", "password": "password123"})
    assert r.status_code == 201, r.text
    return r.json()["id"], name


@pytest.fixture
def owner(client, main_module, monkeypatch):
    name = _name("owner")
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", OWNER_PASSWORD)
    monkeypatch.setenv("ADMIN_EMAIL", f"{name}@example.com")
    main_module.seed_admin_from_env()
    headers = _headers(client, name, OWNER_PASSWORD)
    return {"name": name, "headers": headers, "id": client.get("/api/auth/me", headers=headers).json()["id"]}


@pytest.fixture
def coadmin(client, owner):
    """A registered account that the owner made a co-admin: (id, name, headers)."""
    uid, name = _register(client)
    r = client.patch(f"/api/admin/users/{uid}/portal", json={"portal_admin": True}, headers=owner["headers"])
    assert r.status_code == 200, r.text
    return uid, name, _headers(client, name)


def _expire_failures(m):
    """As if the window had passed."""
    for key, times in m._LOGIN_FAILS.items():
        m._LOGIN_FAILS[key] = [t - m.LOGIN_WINDOW_SECONDS - 1 for t in times]


# ── failed logins ───────────────────────────────────────────────────────────
def test_five_wrong_passwords_block_that_account_from_that_address_even_with_the_right_one(client, main_module):
    _, name = _register(client)
    for _ in range(main_module.LOGIN_MAX_FAILURES):
        assert _login(client, name, "wrong-password").status_code == 401
    r = _login(client, name)
    assert r.status_code == 429 and "Try again in" in r.json()["detail"] and int(r.headers["Retry-After"]) > 0
    _, other = _register(client)
    assert _login(client, other).status_code == 200                     # other accounts from the same address still work
    _expire_failures(main_module)
    assert _login(client, name).status_code == 200


def test_a_successful_login_resets_the_count(client, main_module):
    _, name = _register(client)
    for _ in range(main_module.LOGIN_MAX_FAILURES - 1):
        _login(client, name, "wrong-password")
    assert _login(client, name).status_code == 200
    for _ in range(main_module.LOGIN_MAX_FAILURES - 1):
        assert _login(client, name, "wrong-password").status_code == 401
    assert _login(client, name).status_code == 200


def test_guessing_from_one_address_does_not_lock_the_owner_out_elsewhere(main_module, owner):
    attacker = TestClient(main_module.app, client=("203.0.113.7", 40000))
    for _ in range(main_module.LOGIN_MAX_FAILURES + 2):
        attacker.post("/api/auth/login", json={"username": owner["name"], "password": "guess"})
    assert attacker.post("/api/auth/login", json={"username": owner["name"], "password": OWNER_PASSWORD}).status_code == 429
    home = TestClient(main_module.app, client=("198.51.100.9", 40000))
    assert home.post("/api/auth/login", json={"username": owner["name"], "password": OWNER_PASSWORD}).status_code == 200


def test_many_wrong_logins_from_one_address_block_that_address(client, main_module, monkeypatch):
    monkeypatch.setattr(main_module, "LOGIN_MAX_FAILURES_PER_IP", 6)
    for _ in range(6):
        assert _login(client, _name("nobody"), "x" * 10).status_code == 401    # a different (unknown) name every time
    _, name = _register(client)
    assert _login(client, name).status_code == 429
    other_place = TestClient(main_module.app, client=("192.0.2.44", 40000))
    assert other_place.post("/api/auth/login", json={"username": name, "password": "password123"}).status_code == 200


# ── changing one's own password ─────────────────────────────────────────────
def test_change_own_password_ends_other_logins_and_keeps_this_one(client):
    _, name = _register(client)
    first, second = _headers(client, name), _headers(client, name)
    r = client.post("/api/auth/change-password", json={"current_password": "password123", "new_password": "new-password-456"}, headers=first)
    assert r.status_code == 200, r.text
    fresh = {"Authorization": "Bearer " + r.json()["access_token"]}
    assert client.get("/api/auth/me", headers=fresh).status_code == 200
    assert client.get("/api/auth/me", headers=first).status_code == 401
    assert client.get("/api/auth/me", headers=second).status_code == 401
    assert _login(client, name).status_code == 401
    assert _login(client, name, "new-password-456").status_code == 200


@pytest.mark.parametrize("current,new,expected", [("wrong-one", "new-password-456", "not correct"),
                                                  ("password123", "short", "8-72 bytes"),
                                                  ("password123", "password123", "different")])
def test_change_password_refuses(client, current, new, expected):
    _, name = _register(client)
    headers = _headers(client, name)
    r = client.post("/api/auth/change-password", json={"current_password": current, "new_password": new}, headers=headers)
    assert r.status_code == 400 and expected in r.json()["detail"]
    assert client.get("/api/auth/me", headers=headers).status_code == 200      # nothing changed


def test_wrong_current_passwords_are_limited(client, main_module):
    _, name = _register(client)
    headers = _headers(client, name)
    body = {"current_password": "wrong-one", "new_password": "new-password-456"}
    for _ in range(main_module.LOGIN_MAX_FAILURES):
        assert client.post("/api/auth/change-password", json=body, headers=headers).status_code == 400
    body["current_password"] = "password123"
    assert client.post("/api/auth/change-password", json=body, headers=headers).status_code == 429


def test_the_owner_can_change_the_password_and_startup_keeps_it(client, main_module, owner):
    r = client.post("/api/auth/change-password", json={"current_password": OWNER_PASSWORD, "new_password": "owner-new-789"},
                    headers=owner["headers"])
    assert r.status_code == 200
    main_module.seed_admin_from_env()                                    # a restart does not put ADMIN_PASSWORD back
    assert _login(client, owner["name"], OWNER_PASSWORD).status_code == 401
    assert _login(client, owner["name"], "owner-new-789").status_code == 200


# ── reset from the settings ─────────────────────────────────────────────────
def test_reset_script_puts_admin_password_back_and_ends_logins(client, main_module, owner):
    import reset_admin_password
    client.post("/api/auth/change-password", json={"current_password": OWNER_PASSWORD, "new_password": "forgotten-111"}, headers=owner["headers"])
    old = _headers(client, owner["name"], "forgotten-111")
    code, message = reset_admin_password.reset()
    assert code == 0 and owner["name"] in message
    assert client.get("/api/auth/me", headers=old).status_code == 401
    assert _login(client, owner["name"], "forgotten-111").status_code == 401
    assert _login(client, owner["name"], OWNER_PASSWORD).status_code == 200


def test_reset_script_never_changes_a_normal_account(client, main_module, monkeypatch):
    import reset_admin_password
    _, name = _register(client)                                          # somebody registered the name before the admin existed
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", "not-their-password")
    monkeypatch.setenv("ADMIN_EMAIL", f"other-{name}@example.com")
    code, message = reset_admin_password.reset()
    assert code == 1 and "NOT changed" in message
    assert _login(client, name).status_code == 200


def test_reset_script_needs_a_valid_password(monkeypatch, owner):
    import reset_admin_password
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    assert reset_admin_password.reset()[0] == 2


# ── co-admins ───────────────────────────────────────────────────────────────
def test_only_the_owner_gives_the_portal_and_it_works_at_once(client, owner):
    uid, name = _register(client)
    headers = _headers(client, name)
    assert client.get("/api/admin/overview", headers=headers).status_code == 403
    assert client.patch(f"/api/admin/users/{uid}/portal", json={"portal_admin": True}, headers=headers).status_code == 403
    assert client.patch(f"/api/admin/users/{uid}/portal", json={"portal_admin": True}, headers=owner["headers"]).status_code == 200
    assert client.get("/api/admin/overview", headers=headers).status_code == 200          # the same login, next request
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["portal_admin"] is True and me["is_owner"] is False and me["role"] == "user"
    owner_me = client.get("/api/auth/me", headers=owner["headers"]).json()
    assert owner_me["is_owner"] is True and owner_me["role"] == "admin"
    assert client.patch(f"/api/admin/users/{uid}/portal", json={"portal_admin": False}, headers=owner["headers"]).status_code == 200
    assert client.get("/api/admin/overview", headers=headers).status_code == 403


def test_a_coadmin_cannot_give_the_portal_to_anyone(client, owner, coadmin):
    other, _ = _register(client)
    r = client.patch(f"/api/admin/users/{other}/portal", json={"portal_admin": True}, headers=coadmin[2])
    assert r.status_code == 403
    assert client.patch(f"/api/admin/users/{owner['id']}/portal", json={"portal_admin": False}, headers=owner["headers"]).status_code == 400


def test_a_coadmin_manages_normal_accounts(client, coadmin):
    uid, _ = _register(client)
    h = coadmin[2]
    assert client.patch(f"/api/admin/users/{uid}/access", json={"access_policy": "ner", "access_extras": []}, headers=h).status_code == 200
    assert client.get(f"/api/admin/users/{uid}", headers=h).status_code == 200
    assert client.post(f"/api/admin/users/{uid}/logout", headers=h).status_code == 200


def _account_routes(m):
    for route in m.app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/admin/users/{user_id}") and hasattr(route, "dependant"):
            for method in route.methods - {"HEAD", "OPTIONS"}:
                yield method, path


@pytest.mark.parametrize("who", ["owner", "other_coadmin", "itself"])
def test_a_coadmin_cannot_open_or_change_the_owner_another_coadmin_or_itself(client, main_module, owner, coadmin, who):
    if who == "owner":
        target = owner["id"]
    elif who == "itself":
        target = coadmin[0]
    else:
        target, _ = _register(client)
        client.patch(f"/api/admin/users/{target}/portal", json={"portal_admin": True}, headers=owner["headers"])
    checked = 0
    for method, path in _account_routes(main_module):
        url = path.replace("{user_id}", str(target))
        r = client.request(method, url, json={}, headers=coadmin[2])
        assert r.status_code == 403, f"{method} {path} answered {r.status_code}"
        checked += 1
    assert checked >= 10
    assert client.get(f"/api/admin/users/{target}", headers=owner["headers"]).status_code == 200      # the owner may


def test_a_coadmin_does_not_see_the_owners_saved_texts(client, owner, coadmin):
    saved = client.post("/api/annotations", headers=owner["headers"], json={
        "original_text": "Owner's private text", "translated_text": None, "ner_tags": "[]", "source_lang": "en", "target_lang": "fr"})
    assert saved.status_code in (200, 201), saved.text
    aid = saved.json()["id"]
    assert client.get(f"/api/admin/annotations/{aid}", headers=coadmin[2]).status_code == 403
    listed = client.get("/api/admin/annotations", headers=coadmin[2]).json()["items"]
    assert all(item["id"] != aid for item in listed)
    assert client.get(f"/api/admin/annotations/{aid}", headers=owner["headers"]).status_code == 200
    r = client.post("/api/admin/shared-annotations", json={"annotation_id": aid, "title": "x"}, headers=coadmin[2])
    assert r.status_code == 403


def test_nobody_reviews_their_own_task_work(main_module, coadmin):
    db = main_module.SessionLocal()
    try:
        me = db.get(main_module.UserDB, coadmin[0])
        with pytest.raises(main_module.HTTPException) as e:
            main_module._guard_target(me, me)
        assert e.value.status_code == 403
    finally:
        db.close()


def test_a_disabled_coadmin_has_no_portal_and_startup_keeps_coadmins(client, main_module, owner, coadmin):
    uid, name, headers = coadmin
    main_module.seed_admin_from_env()                                    # a restart does not demote a co-admin (its role is "user")
    assert client.get("/api/admin/overview", headers=headers).status_code == 200
    r = client.patch(f"/api/admin/users/{uid}", json={"is_active": False}, headers=owner["headers"])
    assert r.status_code == 200
    assert client.get("/api/admin/overview", headers=headers).status_code == 403
    assert client.patch(f"/api/admin/users/{uid}/portal", json={"portal_admin": True}, headers=owner["headers"]).status_code == 400


def test_giving_the_portal_is_logged_with_the_owner_as_actor(client, main_module, owner, coadmin):
    db = main_module.SessionLocal()
    try:
        row = (db.query(main_module.ActivityLogDB).filter(main_module.ActivityLogDB.action == "admin.portal_access",
                                                          main_module.ActivityLogDB.user_id == coadmin[0]).first())
        assert row is not None and row.actor == owner["name"] and row.details == "given"
    finally:
        db.close()
