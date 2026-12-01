"""There is exactly one admin: the account named by ADMIN_USERNAME. Nothing in the app can create a second one."""
import uuid

import pytest

PASSWORD = "admin-pass-123"


def _name(prefix):
    return prefix + uuid.uuid4().hex[:8]


def _register(client, name, email=None):
    return client.post("/api/auth/register", json={"username": name, "email": email or f"{name}@example.com", "password": "password123"})


def _headers(client, name, password="password123"):
    r = client.post("/api/auth/login", json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def _configure(monkeypatch, name, password=PASSWORD, email=None):
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", password)
    monkeypatch.setenv("ADMIN_EMAIL", email or f"{name}@example.com")


def _set_role(m, name, role):
    db = m.SessionLocal()
    db.query(m.UserDB).filter(m.UserDB.username == name).one().role = role
    db.commit()
    db.close()


def _stored_admins(m):
    db = m.SessionLocal()
    try:
        return {u.username for u in db.query(m.UserDB).filter(m.UserDB.role == "admin").all()}
    finally:
        db.close()


def _is_admin(client, headers):
    """Both what the server allows and what the page is told must agree."""
    allowed = client.get("/api/admin/overview", headers=headers).status_code == 200
    shown = client.get("/api/auth/me", headers=headers).json()["role"] == "admin"
    assert allowed == shown
    return allowed


@pytest.fixture
def boss(client, main_module, monkeypatch):
    """(name, headers) of the configured admin."""
    name = _name("boss")
    _configure(monkeypatch, name)
    main_module.seed_admin_from_env()
    return name, _headers(client, name, PASSWORD)


# ── who is the admin ────────────────────────────────────────────────────────
def test_an_admin_role_in_the_database_is_not_enough(client, main_module, boss):
    other = _name("other")
    _register(client, other)
    _set_role(main_module, other, "admin")                          # e.g. made admin by an older version
    assert not _is_admin(client, _headers(client, other))
    assert _is_admin(client, boss[1])


def test_the_admin_name_is_not_enough_without_the_role(client, main_module, monkeypatch):
    name = _name("named")
    _register(client, name)
    monkeypatch.setenv("ADMIN_USERNAME", name)
    assert not _is_admin(client, _headers(client, name))


@pytest.mark.parametrize("value", ["", "   "])
def test_nobody_is_admin_when_the_setting_is_empty(client, main_module, boss, monkeypatch, value):
    monkeypatch.setenv("ADMIN_USERNAME", value)
    main_module.seed_admin_from_env()
    assert not _is_admin(client, boss[1])
    assert boss[0] in _stored_admins(main_module)                   # only blocked, not changed: setting it again is enough
    monkeypatch.setenv("ADMIN_USERNAME", boss[0])
    assert _is_admin(client, boss[1])


def test_the_admin_name_ignores_case_and_spaces(client, boss, monkeypatch):
    monkeypatch.setenv("ADMIN_USERNAME", f"  {boss[0].upper()} ")
    assert _is_admin(client, boss[1])


# ── startup ─────────────────────────────────────────────────────────────────
def test_startup_leaves_one_admin_and_keeps_the_other_accounts(client, main_module, boss):
    other = _name("second")
    _register(client, other)
    _set_role(main_module, other, "admin")
    main_module.seed_admin_from_env()
    assert _stored_admins(main_module) == {boss[0]}
    assert client.get("/api/auth/me", headers=_headers(client, other)).json()["role"] == "user"      # still there, still able to log in


def test_startup_enforces_one_admin_even_without_the_password_setting(client, main_module, boss, monkeypatch):
    other = _name("second")
    _register(client, other)
    _set_role(main_module, other, "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "")                        # the admin already exists, so the password is not needed
    main_module.seed_admin_from_env()
    assert _stored_admins(main_module) == {boss[0]}


def test_changing_the_setting_moves_the_admin_role(client, main_module, boss, monkeypatch):
    new = _name("next")
    _configure(monkeypatch, new, "next-admin-pass")
    main_module.seed_admin_from_env()
    assert _stored_admins(main_module) == {new}
    assert _is_admin(client, _headers(client, new, "next-admin-pass")) and not _is_admin(client, boss[1])


@pytest.mark.parametrize("password", ["", "short", "x" * 73, "not-their-password"])
def test_a_refused_new_admin_removes_nobodys_stored_role(client, main_module, boss, monkeypatch, password):
    taken = _name("taken")
    _register(client, taken)
    _configure(monkeypatch, taken, password)
    main_module.seed_admin_from_env()
    assert boss[0] in _stored_admins(main_module) and taken not in _stored_admins(main_module)
    assert not _is_admin(client, _headers(client, taken)) and not _is_admin(client, boss[1])        # nobody is admin meanwhile
    _configure(monkeypatch, boss[0])                                # correcting the setting brings the admin back
    main_module.seed_admin_from_env()
    assert _is_admin(client, boss[1])


def test_two_accounts_that_differ_only_in_case_never_both_stay_admin(client, main_module, boss):
    m = main_module
    twin = boss[0].upper()
    db = m.SessionLocal()                                           # possible only in old databases: registration refuses it
    db.add(m.UserDB(username=twin, email=f"{twin}@twin.example.com", hashed_password=m.get_password_hash("password123"), role="admin"))
    db.commit()
    db.close()
    m.seed_admin_from_env()
    assert _stored_admins(m) == {boss[0]}                           # the exact spelling wins


def test_a_taken_admin_email_is_reported_without_secrets(client, main_module, monkeypatch, caplog):
    email = f"{_name('mail')}@example.com"
    _register(client, _name("holder"), email)
    name = _name("late")
    _configure(monkeypatch, name, email=email.upper())
    main_module.seed_admin_from_env()
    assert name not in _stored_admins(main_module)
    assert "ADMIN_EMAIL" in caplog.text and "$2b$" not in caplog.text and PASSWORD not in caplog.text


# ── the admin panel and registration cannot make an admin ───────────────────
def test_the_panel_cannot_create_another_admin(client, main_module, boss):
    name = _name("made")
    r = client.post("/api/admin/users", json={"username": name, "password": "password123", "role": "admin"}, headers=boss[1])
    assert r.status_code == 400 and "ADMIN_USERNAME" in r.json()["detail"]
    assert client.post("/api/auth/login", json={"username": name, "password": "password123"}).status_code == 401    # not created at all
    assert client.post("/api/admin/users", json={"username": name, "password": "password123"}, headers=boss[1]).status_code == 201


def test_the_panel_cannot_promote_a_user(client, main_module, boss):
    name = _name("wants")
    uid = _register(client, name).json()["id"]
    r = client.patch(f"/api/admin/users/{uid}", json={"role": "admin", "email": "changed@example.com"}, headers=boss[1])
    assert r.status_code == 400 and "ADMIN_USERNAME" in r.json()["detail"]
    mine = client.get("/api/auth/me", headers=_headers(client, name)).json()
    assert mine["role"] == "user" and mine["email"] == f"{name}@example.com"                         # nothing else changed either
    assert _stored_admins(main_module) >= {boss[0]} and name not in _stored_admins(main_module)


def test_the_admin_cannot_lose_the_role_or_be_removed_in_the_panel(client, boss):
    uid = client.get("/api/auth/me", headers=boss[1]).json()["id"]
    for change in ({"role": "user"}, {"is_active": False}):
        assert client.patch(f"/api/admin/users/{uid}", json=change, headers=boss[1]).status_code == 400
    assert client.delete(f"/api/admin/users/{uid}", headers=boss[1]).status_code == 400
    assert client.patch(f"/api/admin/users/{uid}", json={"role": "admin"}, headers=boss[1]).status_code == 200      # no change
    assert _is_admin(client, boss[1])


def test_registering_with_a_role_gives_a_normal_user(client, boss):
    name = _name("sneaky")
    r = client.post("/api/auth/register", json={"username": name, "email": f"{name}@example.com", "password": "password123", "role": "admin"})
    assert r.status_code == 201 and r.json()["role"] == "user"
    assert not _is_admin(client, _headers(client, name))


def test_nobody_can_register_the_admin_name_or_email_before_the_admin_exists(client, main_module, monkeypatch):
    name = _name("future")
    _configure(monkeypatch, name, "short")                          # too short: the admin cannot be created yet
    main_module.seed_admin_from_env()
    for username, email in ((name, None), (name.upper(), None), (_name("x"), f"{name}@EXAMPLE.com")):
        r = _register(client, username, email)
        assert r.status_code == 400 and r.json()["detail"] == "Username or email already registered"      # does not reveal the admin
    _configure(monkeypatch, name)
    main_module.seed_admin_from_env()
    assert _is_admin(client, _headers(client, name, PASSWORD))
