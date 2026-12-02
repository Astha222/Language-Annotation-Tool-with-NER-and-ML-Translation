"""Step 2: user details, usage and activity, opening saved text, account control, and groups that give no permission."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import access_policy
from test_access_policies import _analyze, _change, _headers, _log, _ner, _save, admin, give, new_account, rented  # noqa: F401  (shared fixtures)
from test_api import wait_for


def _admin_call(client, admin, method, path, expected=200, **kwargs):
    r = client.request(method, "/api/admin" + path, headers=admin.headers, **kwargs)
    assert r.status_code == expected, f"{method} {path}: {r.status_code} {r.text}"
    return r.json()


def _add_log(m, user_id, username, action, created_at, ok=True, actor=None, chars=None):
    db = m.SessionLocal()
    db.add(m.ActivityLogDB(user_id=user_id, username=username, actor=actor or username, action=action, ok=ok, chars=chars,
                           created_at=created_at.astimezone(timezone.utc).isoformat(timespec="microseconds")))
    db.commit()
    db.close()


# ── details ─────────────────────────────────────────────────────────────────
def test_details_show_the_last_login_and_groups_but_no_secrets(client, admin, new_account):
    account = new_account()
    out = _admin_call(client, admin, "GET", f"/users/{account.id}")
    assert out["username"] == account.name and out["annotation_count"] == 0 and out["groups"] == []
    assert datetime.now(timezone.utc) - datetime.fromisoformat(out["last_login_at"]) < timedelta(minutes=2)
    assert not {"hashed_password", "session_version", "password"} & set(out)
    _admin_call(client, admin, "GET", "/users/99999999", expected=404)


def test_the_last_login_survives_the_log_cleanup_and_is_found_for_older_logins(client, main_module, admin, new_account):
    m, account = main_module, new_account()
    seen = _admin_call(client, admin, "GET", f"/users/{account.id}")["last_login_at"]
    db = m.SessionLocal()
    db.query(m.ActivityLogDB).filter(m.ActivityLogDB.user_id == account.id).delete()
    db.commit()
    db.close()
    assert _admin_call(client, admin, "GET", f"/users/{account.id}")["last_login_at"] == seen
    _change(m, account.name, last_login_at=None)                                        # a login from before this column existed
    _add_log(m, account.id, account.name, "login", datetime(2026, 12, 1, 10, tzinfo=timezone.utc))
    assert _admin_call(client, admin, "GET", f"/users/{account.id}")["last_login_at"].startswith("2026-12-01T10:00")


# ── usage and activity ──────────────────────────────────────────────────────
def test_usage_counts_each_feature_and_failures_separately(client, main_module, monkeypatch, providers, admin, new_account, give):
    account = give(new_account(), "annotator", ["documents.upload", "export.use"])
    h, text = account.headers, "Alice met Bob."
    _ner(client, h, text)
    client.post("/api/translate", json={"text": text, "source_lang": "en", "target_lang": "fr"}, headers=h)
    _save(client, h)
    client.get("/api/export", headers=h)
    job = wait_for(client, h, _analyze(client, h, "both").json()["job_id"])
    size = job["result"]["original_chars"]

    def broken(*args, **kwargs):
        raise RuntimeError("model problem")
    with monkeypatch.context() as mp:
        mp.setattr(main_module, "run_ner", broken)
        assert _ner(client, h, text).status_code == 500
    u = _admin_call(client, admin, "GET", f"/users/{account.id}/usage")
    assert u["ner"] == u["translation"] == {"count": 2, "chars": len(text) + size}
    assert u["uploads"] == {"count": 1, "chars": size}
    assert (u["saves"], u["exports"], u["logins"], u["failed"]) == (2, 1, 1, 1)


def test_days_are_indian_days(client, main_module, admin, new_account):
    """18:30 UTC is midnight in India."""
    m, account = main_module, new_account()
    for hour, minute in ((18, 29), (18, 30)):
        _add_log(m, account.id, account.name, "ner", datetime(2026, 3, 10, hour, minute, 59 if minute == 29 else 0, tzinfo=timezone.utc), chars=hour * 100 + minute)
    for day, chars in (("2026-03-10", 1829), ("2026-03-11", 1830)):
        u = _admin_call(client, admin, "GET", f"/users/{account.id}/usage?start={day}&end={day}")
        assert u["ner"] == {"count": 1, "chars": chars} and (u["start"], u["end"]) == (day, day)
        a = _admin_call(client, admin, "GET", f"/users/{account.id}/activity?start={day}&end={day}")
        assert [i["chars"] for i in a["items"]] == [chars]
    assert _admin_call(client, admin, "GET", f"/users/{account.id}/usage?start=2026-03-10&end=2026-03-11")["ner"]["count"] == 2


@pytest.mark.parametrize("query", ["start=yesterday", "end=2026-13-01", "start=2026-03-11&end=2026-03-10", "start=2025-01-01&end=2026-12-01",
                                   "end=9999-12-31", "start=0001-01-01&end=0001-01-02", "end=0001-01-01"])
def test_bad_dates_get_a_clear_answer(client, admin, new_account, query):
    account = new_account()
    for page in ("usage", "activity"):
        _admin_call(client, admin, "GET", f"/users/{account.id}/{page}?{query}", expected=400)


def test_activity_can_be_filtered_and_paged(client, main_module, admin, new_account):
    m, account, other = main_module, new_account(), new_account()
    base = datetime(2026, 4, 1, 6, tzinfo=timezone.utc)
    for n in range(7):
        _add_log(m, account.id, account.name, "ner" if n % 2 else "translate", base + timedelta(minutes=n), ok=n != 3, chars=n)
    _add_log(m, other.id, other.name, "ner", base, chars=99)
    url = f"/users/{account.id}/activity?start=2026-04-01&end=2026-04-01"
    pages = [_admin_call(client, admin, "GET", f"{url}&limit=3&page={p}") for p in (1, 2, 3, 4)]
    assert [i["chars"] for p in pages for i in p["items"]] == [6, 5, 4, 3, 2, 1, 0]      # newest first, nothing twice, nobody else's rows
    assert (pages[0]["total"], pages[0]["pages"], pages[0]["actions"]) == (7, 3, ["ner", "translate"])
    assert [i["chars"] for i in _admin_call(client, admin, "GET", f"{url}&action=ner")["items"]] == [5, 3, 1]
    assert [i["chars"] for i in _admin_call(client, admin, "GET", f"{url}&result=failed")["items"]] == [3]
    assert _admin_call(client, admin, "GET", f"{url}&action=ner&result=ok")["total"] == 2
    assert _admin_call(client, admin, "GET", f"{url}&page=0&limit=0")["page"] == 1
    _admin_call(client, admin, "GET", f"{url}&result=maybe", expected=400)


def test_the_admins_page_also_shows_what_the_admin_did(client, admin, new_account, give):
    account = give(new_account(), "ner")
    uid = admin.me["id"]
    items = _admin_call(client, admin, "GET", f"/users/{uid}/activity?action=admin.access")["items"]
    assert any(i["username"] == account.name and i["actor"] == admin.name for i in items)
    assert _admin_call(client, admin, "GET", f"/users/{uid}/usage")["ner"]["count"] == 0         # other people's usage is not the admin's


# ── old log rows ────────────────────────────────────────────────────────────
def test_old_rows_are_deleted_after_180_days_and_admin_actions_after_a_year(main_module, new_account):
    m, account, now = main_module, new_account(), datetime.now(timezone.utc)
    rows = {"ner": (179, 181), "admin.access": (181, 364, 366)}
    for action, ages in rows.items():
        for days in ages:
            _add_log(m, account.id, account.name, action, now - timedelta(days=days), chars=days)
    assert m.purge_activity_log() >= 2
    kept = sorted((r["action"], r["chars"]) for r in _log(m, username=account.name) if r["chars"])
    assert kept == [("admin.access", 181), ("admin.access", 364), ("ner", 179)]
    assert m.purge_activity_log() == 0


def test_a_cleanup_problem_does_not_stop_the_server_or_leak_details(main_module, monkeypatch, caplog):
    class Broken:
        def __getattr__(self, name):
            if name in ("rollback", "close"):
                return lambda: None
            raise RuntimeError("secret database text")
    monkeypatch.setattr(main_module, "SessionLocal", Broken)
    assert main_module.purge_activity_log() == 0
    assert "secret database text" not in caplog.text


# ── opening saved text ──────────────────────────────────────────────────────
def _saved(client, account, text):
    r = client.post("/api/annotations", json={"original_text": text, "translated_text": text[::-1], "ner_tags": '[{"word": "Alice"}]'}, headers=account.headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_opening_the_full_text_is_logged_without_the_text(client, main_module, admin, new_account, give):
    account = give(new_account(), "ner")
    text = "Zanzibarsecret " * 400
    ref = _saved(client, account, text)
    out = _admin_call(client, admin, "GET", f"/annotations/{ref}")
    assert out["original_text"] == text and out["translated_text"] == text[::-1] and "Alice" in out["ner_tags"] and out["username"] == account.name
    rows = [r for r in _log(main_module, username=account.name) if r["action"] == "admin.view_annotation"]
    assert [(r["actor"], r["user_id"], r["ref_id"]) for r in rows] == [(admin.name, account.id, str(ref))]
    assert "Zanzibarsecret" not in repr(_log(main_module, username=account.name))
    _admin_call(client, admin, "GET", "/annotations/99999999", expected=404)
    assert client.get(f"/api/admin/annotations/{ref}", headers=account.headers).status_code == 403


def test_the_text_stays_closed_when_the_log_cannot_be_saved(client, main_module, monkeypatch, admin, new_account, give):
    ref = _saved(client, give(new_account(), "ner"), "Zanzibarsecret text")

    def broken(**kwargs):
        raise RuntimeError("log problem")
    monkeypatch.setattr(main_module, "ActivityLogDB", broken)
    r = client.get(f"/api/admin/annotations/{ref}", headers=admin.headers)
    assert r.status_code == 503 and "Zanzibarsecret" not in r.text


def test_the_admin_can_read_but_not_change_other_peoples_work(client, admin, new_account, give):
    ref = _saved(client, give(new_account(), "ner"), "Alice met Bob.")
    for method, body in (("PUT", {"translated_text": "x"}), ("PATCH", {"translated_text": "x"}), ("DELETE", None)):
        assert client.request(method, f"/api/annotations/{ref}", json=body, headers=admin.headers).status_code == 404
        assert client.request(method, f"/api/admin/annotations/{ref}", json=body, headers=admin.headers).status_code == 405
    assert _admin_call(client, admin, "GET", f"/annotations/{ref}")["translated_text"] == "Alice met Bob."[::-1]


def test_saved_work_is_paged_per_user(client, admin, new_account, give):
    account = give(new_account(), "ner")
    refs = [_saved(client, account, f"Text {n}") for n in range(5)]
    pages = [_admin_call(client, admin, "GET", f"/annotations?user_id={account.id}&limit=2&page={p}") for p in (1, 2, 3)]
    assert [i["id"] for p in pages for i in p["items"]] == refs[::-1] and (pages[0]["total"], pages[0]["pages"]) == (5, 3)


# ── log out everywhere, disable, delete ─────────────────────────────────────
def test_force_logout_ends_every_login_of_that_account_only(client, main_module, admin, new_account):
    account, other = new_account(), new_account()
    second = _headers(client, account.name)
    _admin_call(client, admin, "POST", f"/users/{account.id}/logout")
    assert [client.get("/api/auth/me", headers=h).status_code for h in (account.headers, second, other.headers, admin.headers)] == [401, 401, 200, 200]
    fresh = _headers(client, account.name)                                              # the user may log in again
    assert client.get("/api/auth/me", headers=fresh).status_code == 200
    _admin_call(client, admin, "POST", f"/users/{account.id}/logout")
    assert client.get("/api/auth/me", headers=fresh).status_code == 401
    assert [r["actor"] for r in _log(main_module, username=account.name) if r["action"] == "admin.force_logout"] == [admin.name] * 2
    _admin_call(client, admin, "POST", "/users/99999999/logout", expected=404)


def test_logins_from_before_this_feature_keep_working_until_a_force_logout(client, main_module, admin, new_account):
    m, account = main_module, new_account()
    _change(m, account.name, session_version=None)                                      # an account from before the column existed
    db = m.SessionLocal()
    acc = m._account_fingerprint(db.get(m.UserDB, account.id).hashed_password)
    db.close()
    old = {"Authorization": "Bearer " + m.create_access_token({"sub": account.name, "acc": acc})}
    assert client.get("/api/auth/me", headers=old).status_code == 200
    _admin_call(client, admin, "POST", f"/users/{account.id}/logout")
    assert client.get("/api/auth/me", headers=old).status_code == 401
    for ver in (None, "1", 2, -1, [1]):
        bad = {"Authorization": "Bearer " + m.create_access_token({"sub": account.name, "acc": acc, "ver": ver})}
        assert client.get("/api/auth/me", headers=bad).status_code == 401, ver


def test_the_admin_can_log_out_everywhere_too(client, admin):
    _admin_call(client, admin, "POST", f"/users/{admin.me['id']}/logout")
    assert client.get("/api/admin/overview", headers=admin.headers).status_code == 401


def test_the_reason_for_disabling_is_only_for_the_admin_and_goes_away_when_enabled(client, main_module, admin, new_account):
    account = new_account()
    url, reason = f"/users/{account.id}", "Zanzibar reason"
    _admin_call(client, admin, "PATCH", url, json={"disabled_reason": reason})          # ignored: the account is not disabled
    assert _admin_call(client, admin, "GET", url)["disabled_reason"] is None
    _admin_call(client, admin, "PATCH", url, json={"is_active": False, "disabled_reason": f"  {reason}  "})
    assert _admin_call(client, admin, "GET", url)["disabled_reason"] == reason
    r = client.post("/api/auth/login", json={"username": account.name, "password": "password123"})
    assert r.status_code == 403 and reason not in r.text and reason not in repr(_log(main_module, username=account.name))
    _admin_call(client, admin, "PATCH", url, json={"email": f"{account.name}@new.example"})                  # other changes keep it
    assert _admin_call(client, admin, "GET", url)["disabled_reason"] == reason
    _admin_call(client, admin, "PATCH", url, json={"is_active": True})
    assert _admin_call(client, admin, "GET", url)["disabled_reason"] is None
    assert reason not in client.get("/api/auth/me", headers=account.headers).text


def test_a_new_rental_also_clears_the_reason(client, admin, new_account):
    account = new_account()
    url = f"/users/{account.id}"
    _admin_call(client, admin, "PATCH", url, json={"is_active": False, "disabled_reason": "old"})
    _admin_call(client, admin, "POST", url + "/rent", json={"duration_days": 5, "access_policy": "viewer"})
    out = _admin_call(client, admin, "GET", url)
    assert out["is_active"] and out["disabled_reason"] is None


def test_deleting_needs_the_exact_username(client, main_module, admin, new_account, give):
    account = give(new_account(), "ner")
    ref = _saved(client, account, "Alice met Bob.")
    url = f"/users/{account.id}"
    for typed in (None, "", account.name.upper(), account.name + " ", admin.name):
        r = _admin_call(client, admin, "DELETE", url, expected=400, params={} if typed is None else {"confirm_username": typed})
        assert "Nothing was deleted" in r["detail"]
    assert client.get(f"/api/annotations/{ref}", headers=account.headers).status_code == 200
    group = _admin_call(client, admin, "POST", "/groups", expected=201, json={"name": f"G {account.name}"})["id"]
    _admin_call(client, admin, "POST", f"/groups/{group}/members", json={"user_ids": [account.id]})
    _admin_call(client, admin, "DELETE", url, params={"confirm_username": account.name})
    assert _admin_call(client, admin, "GET", f"/groups/{group}")["members"] == []
    _admin_call(client, admin, "GET", url, expected=404)


# ── groups ──────────────────────────────────────────────────────────────────
@pytest.fixture
def new_group(client, admin, request):
    made = []

    def make(name=None):
        name = name or f"Team {len(made)} {admin.name}"
        made.append(_admin_call(client, admin, "POST", "/groups", expected=201, json={"name": name})["id"])
        return made[-1]
    return make


def test_groups_can_be_created_renamed_and_listed(client, main_module, admin):
    a = _admin_call(client, admin, "POST", "/groups", expected=201, json={"name": f"  Team   {admin.name} ", "description": " Hindi "})
    assert a["name"] == f"Team {admin.name}" and a["description"] == "Hindi" and a["member_count"] == 0
    for name in ("", "   ", "x" * 61):
        _admin_call(client, admin, "POST", "/groups", expected=400, json={"name": name})
    r = _admin_call(client, admin, "POST", "/groups", expected=400, json={"name": f"TEAM {admin.name.upper()}"})
    assert "already exists" in r["detail"]
    b = _admin_call(client, admin, "POST", "/groups", expected=201, json={"name": f"Other {admin.name}"})
    _admin_call(client, admin, "PATCH", f"/groups/{b['id']}", expected=400, json={"name": a["name"].lower()})
    assert _admin_call(client, admin, "GET", f"/groups/{b['id']}")["name"] == b["name"]
    assert _admin_call(client, admin, "PATCH", f"/groups/{a['id']}", json={"name": a["name"].upper()})["name"] == a["name"].upper()     # its own name in capitals
    assert {a["id"], b["id"]} <= {g["id"] for g in _admin_call(client, admin, "GET", "/groups")["groups"]}
    logged = [r["action"] for r in _log(main_module, username=admin.name) if "group" in r["action"]]
    assert logged == ["admin.group_create", "admin.group_create", "admin.group_update"]
    _admin_call(client, admin, "GET", "/groups/99999999", expected=404)


def test_a_user_can_be_in_several_groups_and_only_once_in_each(client, main_module, admin, new_account, new_group):
    account, first, second = new_account(), new_group(), new_group()
    for group in (first, second):
        assert _admin_call(client, admin, "POST", f"/groups/{group}/members", json={"user_ids": [account.id, account.id]}) == {"added": 1, "member_count": 1}
    assert _admin_call(client, admin, "POST", f"/groups/{first}/members", json={"user_ids": [account.id]})["added"] == 0
    assert {g["id"] for g in _admin_call(client, admin, "GET", f"/users/{account.id}")["groups"]} == {first, second}
    assert _admin_call(client, admin, "DELETE", f"/groups/{first}/members/{account.id}")["member_count"] == 0
    _admin_call(client, admin, "DELETE", f"/groups/{first}/members/{account.id}", expected=404)
    assert [g["id"] for g in _admin_call(client, admin, "GET", f"/users/{account.id}")["groups"]] == [second]
    logged = [(r["action"], r["actor"]) for r in _log(main_module, username=account.name) if "group" in r["action"]]
    assert logged == [("admin.group_add", admin.name)] * 2 + [("admin.group_remove", admin.name)]


def test_if_one_user_cannot_be_added_nobody_is(client, admin, new_account, new_group):
    account, group = new_account(), new_group()
    for ids in ([], [account.id, 99999999], [account.id, admin.me["id"]], list(range(1, 503))):
        _admin_call(client, admin, "POST", f"/groups/{group}/members", expected=400, json={"user_ids": ids})
    assert _admin_call(client, admin, "GET", f"/groups/{group}")["members"] == []


def test_deleting_a_group_keeps_its_members_and_their_work(client, admin, new_account, give, new_group):
    account, group = give(new_account(), "ner"), new_group()
    ref = _saved(client, account, "Alice met Bob.")
    _admin_call(client, admin, "POST", f"/groups/{group}/members", json={"user_ids": [account.id]})
    _admin_call(client, admin, "DELETE", f"/groups/{group}")
    assert client.get(f"/api/annotations/{ref}", headers=account.headers).status_code == 200
    assert _admin_call(client, admin, "GET", f"/users/{account.id}")["groups"] == []


def test_groups_give_no_permission_and_users_cannot_see_them(client, admin, new_account, new_group):
    account, group = new_account(), new_group("Annotator " + admin.name)
    before = account.me
    _admin_call(client, admin, "POST", f"/groups/{group}/members", json={"user_ids": [account.id]})
    after = account.me
    assert after == before and after["permissions"] == [] and "group" not in repr(after).lower()
    assert _ner(client, account.headers).status_code == 403
    for method, path in (("GET", ""), ("GET", f"/{group}"), ("POST", ""), ("DELETE", f"/{group}")):
        assert client.request(method, f"/api/admin/groups{path}", json={"name": "x"}, headers=account.headers).status_code == 403
    assert not any("group" in p for p in {**access_policy.PERMISSIONS, **access_policy.PLANNED})


def test_a_member_who_becomes_the_admin_leaves_all_groups(client, main_module, monkeypatch, admin, new_account, new_group):
    account, group = new_account(), new_group()
    _admin_call(client, admin, "POST", f"/groups/{group}/members", json={"user_ids": [account.id]})
    monkeypatch.setenv("ADMIN_USERNAME", account.name)
    monkeypatch.setenv("ADMIN_PASSWORD", "password123")
    main_module.seed_admin_from_env()
    r = client.get(f"/api/admin/groups/{group}", headers=_headers(client, account.name))
    assert r.status_code == 200 and r.json()["members"] == []


# ── databases from step 1 ───────────────────────────────────────────────────
def test_the_new_columns_are_added_to_a_step_1_database(main_module, monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    m, path = main_module, tmp_path / "step1.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR, access_policy VARCHAR(30))")
    con.execute("INSERT INTO users (username, access_policy) VALUES ('old', 'viewer')")
    con.commit()
    con.close()
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    monkeypatch.setattr(m, "engine", engine)
    for _ in range(2):
        m._migrate_table("users", m._USER_COLUMN_MIGRATIONS)
        m._add_access_policy_column()
    engine.dispose()
    con = sqlite3.connect(path)
    assert con.execute("SELECT access_policy, session_version, last_login_at, disabled_reason FROM users").fetchall() == [("viewer", 0, None, None)]
    con.close()
