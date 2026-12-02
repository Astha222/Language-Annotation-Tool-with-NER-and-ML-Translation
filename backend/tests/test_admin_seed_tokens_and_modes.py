"""Admin account setup, login tokens tied to one account, language fallback, saved job mode, rental length limit, model memory defaults."""
import sqlite3
import time
import uuid

import pytest

from test_api import upload, wait_for


def _register(client, name, password="password123"):
    r = client.post("/api/auth/register", json={"username": name, "email": f"{name}@example.com", "password": password})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _login(client, name, password="password123"):
    return client.post("/api/auth/login", json={"username": name, "password": password})


def _headers(response):
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def _name(prefix):
    return prefix + uuid.uuid4().hex[:8]


@pytest.fixture
def admin(client, main_module, monkeypatch):
    """Headers of an admin created the way a real server creates one."""
    name = _name("root")
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pass-123")
    monkeypatch.setenv("ADMIN_EMAIL", f"{name}@example.com")
    main_module.seed_admin_from_env()
    return _headers(_login(client, name, "admin-pass-123"))


# ── admin account ───────────────────────────────────────────────────────────
def test_a_new_admin_account_is_created(client, admin):
    assert client.get("/api/admin/users", headers=admin).status_code == 200


def test_whoever_registered_the_admin_name_first_does_not_become_admin(client, main_module, monkeypatch, caplog):
    name = _name("Boss")
    _register(client, name, "someone-elses-pass")
    monkeypatch.setenv("ADMIN_USERNAME", name.lower())             # a different case is the same account
    monkeypatch.setenv("ADMIN_PASSWORD", "real-owner-pass")
    main_module.seed_admin_from_env()
    theirs = _headers(_login(client, name, "someone-elses-pass"))
    assert client.get("/api/admin/users", headers=theirs).status_code == 403
    assert client.get("/api/auth/me", headers=theirs).json()["role"] == "user"
    assert "NOT made admin" in caplog.text and "real-owner-pass" not in caplog.text


def test_your_own_account_is_promoted_when_the_password_matches(client, main_module, monkeypatch):
    name = _name("owner")
    _register(client, name, "my-own-password")
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", "my-own-password")
    main_module.seed_admin_from_env()
    mine = _headers(_login(client, name, "my-own-password"))
    assert client.get("/api/admin/users", headers=mine).status_code == 200


def test_an_admin_who_changed_their_password_stays_admin_after_a_restart(client, main_module, monkeypatch):
    name = _name("chief")
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", "first-password")
    main_module.seed_admin_from_env()
    first = _login(client, name, "first-password")
    uid = client.get("/api/auth/me", headers=_headers(first)).json()["id"]
    r = client.patch(f"/api/admin/users/{uid}", json={"new_password": "second-password"}, headers=_headers(first))
    assert r.status_code == 200
    main_module.seed_admin_from_env()                              # what a restart does
    assert _login(client, name, "first-password").status_code == 401
    assert client.get("/api/admin/users", headers=_headers(_login(client, name, "second-password"))).status_code == 200


@pytest.mark.parametrize("with_login", [True, False])
def test_every_admin_route_is_closed_to_everybody_else(client, main_module, auth, with_login):
    headers, expected = (auth, 403) if with_login else ({}, 401)
    checked = 0
    for route in main_module.app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/admin"):
            continue
        url = path.replace("{user_id}", "1").replace("{req_id}", "1")
        for method in route.methods - {"HEAD", "OPTIONS"}:
            body = {"username": "somebody", "decision": "rejected"} if method in ("POST", "PATCH") else None
            assert client.request(method, url, json=body, headers=headers).status_code == expected, f"{method} {path}"
            checked += 1
    assert checked >= 11


# ── login tokens ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("new_password", ["another-password", "password123"])
def test_a_deleted_users_token_does_not_open_a_new_account_with_the_same_name(client, admin, new_password):
    name = _name("gone")
    uid = _register(client, name)
    old = _headers(_login(client, name))
    assert client.get("/api/auth/me", headers=old).status_code == 200
    assert client.delete(f"/api/admin/users/{uid}", params={"confirm_username": name}, headers=admin).status_code == 200
    assert client.get("/api/auth/me", headers=old).status_code == 401
    _register(client, name, new_password)                          # SQLite may reuse the numeric id too; even the same password must not help
    assert client.get("/api/auth/me", headers=old).status_code == 401
    assert client.get("/api/auth/me", headers=_headers(_login(client, name, new_password))).status_code == 200


def test_a_password_change_by_an_admin_ends_older_logins(client, admin):
    name = _name("reset")
    uid = _register(client, name)
    old = _headers(_login(client, name))
    assert client.patch(f"/api/admin/users/{uid}", json={"new_password": "brand-new-pass"}, headers=admin).status_code == 200
    assert client.get("/api/auth/me", headers=old).status_code == 401
    assert client.get("/api/auth/me", headers=_headers(_login(client, name, "brand-new-pass"))).status_code == 200


@pytest.mark.parametrize("extra", [{}, {"acc": ""}, {"acc": "0" * 32}, {"acc": "é"}, {"acc": 5}])
def test_a_token_without_the_right_account_mark_is_refused(client, main_module, extra):
    name = _name("old")
    _register(client, name)
    token = main_module.create_access_token({"sub": name, **extra})
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


# ── language detection ──────────────────────────────────────────────────────
@pytest.mark.parametrize("text, detected, expected", [
    ("Thanks a lot", "nl", "en"),                                                                   # short a-z text: langdetect is unreliable
    ("One two three four five six seven", "nl", "en"),                                              # 7 words
    ("One two three four five six seven eight", "nl", "nl"),                                        # 8 words
    ("Il presidente ha incontrato ieri a Roma i rappresentanti delle aziende", "it", "it"),         # long enough to trust
    ("São Paulo", "pt", "pt"),                                                                      # letters English does not use
    ("서울 삼성전자", "ko", "ko"),                                                                    # another script
    ("Bonjour tout le monde", "fr", "fr"),                                                          # a supported language is always kept
])
def test_only_short_plain_text_falls_back_to_english(main_module, monkeypatch, text, detected, expected):
    import langdetect
    monkeypatch.setattr(main_module.hinglish, "is_romanized_hindi", lambda t: False)
    monkeypatch.setattr(langdetect, "detect", lambda t: detected)
    assert main_module.detect_language(text) == expected


def test_other_languages_use_the_multilingual_ner_model(main_module):
    text = "Il presidente della Repubblica ha incontrato ieri a Roma i rappresentanti delle principali aziende italiane."
    lang = main_module.detect_language(text)
    assert lang == "it" and main_module.ner_model_name(lang) == main_module.NER_MODEL_MULTI


# ── document job mode ───────────────────────────────────────────────────────
def test_a_restarted_ner_only_job_does_not_translate(client, auth, providers, main_module):
    m = main_module
    doc = upload(client, auth).json()
    job_id = client.post(f"/api/documents/{doc['doc_id']}/analyze",
                         json={"source_lang": "en", "target_lang": "hi", "mode": "ner"}, headers=auth).json()["job_id"]
    assert wait_for(client, auth, job_id)["status"] == "done"
    db = m.SessionLocal()
    row = db.get(m.JobDB, job_id)
    row.status, row.result = "running", None                       # pretend the server stopped while the job was running
    db.commit()
    db.close()
    m.JOBS.clear()
    assert m.recover_jobs() == {"restarted": 1, "failed": 0}
    job = wait_for(client, auth, job_id)
    assert job["status"] == "done" and job["result"]["mode"] == "ner" and job["result"]["translated_chars"] == 0
    assert not any(providers.values())                             # no translation provider received the text


def test_jobs_saved_before_the_mode_column_existed_run_both_steps(main_module):
    row = main_module.JobDB(id="a" * 32, user_id=1, doc_id="b" * 32, filename="old.txt", status="queued", mode=None, created=time.time())
    assert main_module._job_from_row(row)["mode"] == "both"


def test_the_mode_column_is_added_to_an_older_jobs_table(main_module, monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE jobs (id VARCHAR(32) PRIMARY KEY, status VARCHAR(16))")
    con.execute("INSERT INTO jobs VALUES ('x', 'queued')")
    con.commit()
    con.close()
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    monkeypatch.setattr(main_module, "engine", engine)
    for _ in range(2):                                             # running it again changes nothing
        main_module._migrate_table("jobs", main_module._JOB_COLUMN_MIGRATIONS)
    engine.dispose()
    con = sqlite3.connect(path)
    assert con.execute("SELECT id, status, mode FROM jobs").fetchall() == [("x", "queued", "both")]
    con.close()


# ── limits ──────────────────────────────────────────────────────────────────
def test_approving_a_request_for_too_many_days_is_refused_and_changes_nothing(client, admin, auth):
    req_id = client.post("/api/rental/request", json={"requested_days": 30}, headers=auth).json()["id"]
    url = f"/api/admin/rental-requests/{req_id}/decide"
    r = client.post(url, json={"decision": "approved", "duration_days": 99_999_999}, headers=admin)
    assert r.status_code == 400 and "3650" in r.json()["detail"]
    assert client.get("/api/auth/me", headers=auth).json()["is_rented"] is False
    assert client.post(url, json={"decision": "approved", "duration_days": 3650, "rent_max_analyses": 5}, headers=admin).status_code == 200


def test_two_ner_models_stay_loaded_by_default(main_module, monkeypatch):
    monkeypatch.delenv("NER_MAX_MODELS", raising=False)
    assert main_module._ner_max_models() == 2


def test_two_offline_translation_models_stay_loaded_by_default(main_module, monkeypatch):
    from collections import OrderedDict
    lt = main_module.local_translator
    monkeypatch.delenv("LOCAL_MT_MAX_LOADED", raising=False)
    monkeypatch.setattr(lt, "_engines", OrderedDict())
    monkeypatch.setattr(lt, "_Engine", lambda kind, src, tgt: object())
    for target in ("fr", "de", "es"):
        lt._engine("en", target)
    assert len(lt._engines) == 2
