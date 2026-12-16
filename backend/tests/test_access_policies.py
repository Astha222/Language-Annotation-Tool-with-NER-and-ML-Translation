"""Least privilege: new accounts can do nothing, policies open only what they list, rental limits hold, and the log holds no content."""
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import access_policy
from test_api import upload, wait_for

TEXT = "Alice met Bob in Paris."
ADMIN_PASSWORD = "admin-pass-123"


def _name(prefix):
    return prefix + uuid.uuid4().hex[:8]


def _headers(client, name, password="password123"):
    r = client.post("/api/auth/login", json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def _me(client, headers):
    r = client.get("/api/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _change(m, name, **values):
    db = m.SessionLocal()
    user = db.query(m.UserDB).filter(m.UserDB.username == name).one()
    for key, value in values.items():
        setattr(user, key, value)
    db.commit()
    db.close()


def _ner(client, headers, text=TEXT):
    return client.post("/api/ner", json={"text": text, "lang": "en"}, headers=headers)


def _translate(client, headers, target="fr"):
    return client.post("/api/translate", json={"text": TEXT, "source_lang": "en", "target_lang": target}, headers=headers)


def _save(client, headers):
    return client.post("/api/annotations", json={"original_text": TEXT, "ner_tags": "[]"}, headers=headers)


def _analyze(client, headers, mode="both", target="fr"):
    doc = upload(client, headers).json()["doc_id"]
    return client.post(f"/api/documents/{doc}/analyze", json={"source_lang": "en", "target_lang": target, "mode": mode}, headers=headers)


class Account:
    def __init__(self, client, uid, name, headers):
        self.client, self.id, self.name, self.headers = client, uid, name, headers

    @property
    def me(self):
        return _me(self.client, self.headers)


@pytest.fixture
def new_account(client):
    def make():
        name = _name("acc")
        r = client.post("/api/auth/register", json={"username": name, "email": f"{name}@example.com", "password": "password123"})
        assert r.status_code == 201, r.text
        return Account(client, r.json()["id"], name, _headers(client, name))
    return make


@pytest.fixture
def admin(client, main_module, monkeypatch):
    name = _name("boss")
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setenv("ADMIN_EMAIL", f"{name}@example.com")
    main_module.seed_admin_from_env()
    return Account(client, None, name, _headers(client, name, ADMIN_PASSWORD))


@pytest.fixture
def give(client, admin):
    def set_policy(account, policy, extras=()):
        r = client.patch(f"/api/admin/users/{account.id}/access", json={"access_policy": policy, "access_extras": list(extras)}, headers=admin.headers)
        assert r.status_code == 200, r.text
        return account
    return set_policy


@pytest.fixture
def rented(client, admin, new_account):
    """An active rented ID; everything is open unless the test says otherwise."""
    def make(analyses=10, chars=0, policy="annotator", extras=("documents.upload",), days=5):
        account = new_account()
        r = client.post(f"/api/admin/users/{account.id}/rent", headers=admin.headers, json={
            "duration_days": days, "rent_max_analyses": analyses, "rent_max_chars": chars,
            "access_policy": policy, "access_extras": list(extras)})
        assert r.status_code == 200, r.text
        return account
    return make


# ── the policy table itself ─────────────────────────────────────────────────
def test_no_policy_opens_upload_export_or_unknown_permissions():
    known = set(access_policy.PERMISSIONS) | set(access_policy.PLANNED)
    for key, (_, allowed) in access_policy.POLICIES.items():
        assert set(allowed) <= known, key
        assert not set(allowed) & {"documents.upload", "export.use", "files.download"}, key
    assert access_policy.permissions_for("viewer") == {"shared.view"}


@pytest.mark.parametrize("policy", [None, "", "none", "admin", "ANNOTATOR", "full"])
def test_missing_or_unknown_policies_give_nothing_even_with_extras(policy):
    assert access_policy.permissions_for(policy, access_policy.EXTRAS) == frozenset()


@pytest.mark.parametrize("stored", [None, "", "not json", "{}", '"export.use"', "5", '["ner.run", "admin", 7, null]'])
def test_unreadable_or_unknown_extras_give_nothing(stored):
    assert access_policy.parse_extras(stored) == ()


@pytest.mark.parametrize("policy, extras", [("owner", []), ("annotator", ["ner.run"]), ("annotator", ["files.download"]),
                                            ("viewer", ["export.use"]), ("none", ["documents.upload"])])
def test_the_admin_cannot_choose_invalid_access(client, admin, new_account, policy, extras):
    account = new_account()
    r = client.patch(f"/api/admin/users/{account.id}/access", json={"access_policy": policy, "access_extras": extras}, headers=admin.headers)
    assert r.status_code == 400 and account.me["access_state"] == "pending"


# ── every route ─────────────────────────────────────────────────────────────
PUBLIC = {("GET", "/"), ("GET", "/api/languages"), ("GET", "/health/models"), ("GET", "/api/health"),
          ("POST", "/api/auth/register"), ("POST", "/api/auth/login"),
          ("POST", "/api/payments/razorpay/webhook")}            # no login: Razorpay's signature is the proof (test_rent_payments.py)
# An ID that waits for its payment must still see and pay its own installments

OWN_STATUS = {("GET", "/api/auth/me"), ("GET", "/api/rental/status"), ("POST", "/api/rental/request"), ("POST", "/api/jobs/{job_id}/cancel"),
              ("POST", "/api/auth/change-password"), ("GET", "/api/rental/payments"),
              ("POST", "/api/rental/installments/{inst_id}/pay"), ("POST", "/api/rental/payments/verify")}


def _routes(m):
    for route in m.app.routes:
        path = getattr(route, "path", "")
        if hasattr(route, "dependant"):                                # the API routes, not the documentation pages
            for method in route.methods - {"HEAD", "OPTIONS"}:
                yield method, path


def test_a_waiting_account_is_refused_by_every_route_except_its_own_status(client, main_module, new_account):
    """A new route that forgets its permission fails here."""
    account, checked = new_account(), 0
    for method, path in _routes(main_module):
        if (method, path) in PUBLIC | OWN_STATUS:
            continue
        url = path.replace("{doc_id}", "0" * 32).replace("{job_id}", "0" * 32).replace("{file_id}", "1").replace("{share_id}", "1")
        for part in ("{annotation_id}", "{user_id}", "{req_id}", "{group_id}", "{task_id}", "{assignment_id}", "{item_id}", "{inst_id}"):
            url = url.replace(part, "1")
        assert "{" not in url, f"unknown path parameter in {path}"
        assert client.request(method, url).status_code == 401, f"{method} {path} without a login"
        r = client.request(method, url, json={}, headers=account.headers)
        assert r.status_code == 403, f"{method} {path} answered {r.status_code}"
        checked += 1
    assert checked >= 30
    assert PUBLIC | OWN_STATUS <= set(_routes(main_module))             # the two lists stay up to date


# ── new accounts and policies ───────────────────────────────────────────────
def test_a_new_account_waits_and_works_as_soon_as_it_is_approved(client, new_account, give):
    account = new_account()
    me = account.me
    assert me["access_state"] == "pending" and me["permissions"] == [] and "approval" in me["access_message"]
    r = _ner(client, account.headers)
    assert r.status_code == 403 and "approval" in r.json()["detail"]
    give(account, "ner")
    assert account.me["access_state"] == "active" and _ner(client, account.headers).status_code == 200      # the same login keeps working
    give(account, "none")
    assert _ner(client, account.headers).status_code == 403


def test_nobody_can_choose_their_own_access_when_registering(client):
    name = _name("sly")
    r = client.post("/api/auth/register", json={"username": name, "email": f"{name}@example.com", "password": "password123",
                                                "access_policy": "annotator", "access_extras": ["export.use"], "is_rented": True})
    assert r.status_code == 201 and r.json()["access_policy"] == "none" and r.json()["permissions"] == [] and not r.json()["is_rented"]


@pytest.mark.parametrize("policy, ner, translate, save, edit", [
    ("viewer", 403, 403, 403, 403), ("ner", 200, 403, 201, 403), ("translate", 403, 200, 201, 403), ("annotator", 200, 200, 201, 200)])
def test_each_policy_opens_exactly_its_own_features(client, providers, new_account, give, policy, ner, translate, save, edit):
    account = give(new_account(), policy)
    h = account.headers
    assert _ner(client, h).status_code == ner
    assert _translate(client, h).status_code == translate
    saved = _save(client, h)
    assert saved.status_code == save
    ref = saved.json()["id"] if save == 201 else 1
    assert client.get("/api/annotations", headers=h).status_code == (200 if save == 201 else 403)
    for method, url, body in (("PUT", f"/api/annotations/{ref}", {"source_lang": "en"}), ("PATCH", f"/api/annotations/{ref}", {"translated_text": "x"}),
                              ("PATCH", f"/api/annotations/{ref}/review", {"review_status": "approved"}), ("GET", "/api/review", None),
                              ("DELETE", f"/api/annotations/{ref}", None)):
        assert client.request(method, url, json=body, headers=h).status_code == edit, (method, url)
    assert client.get("/api/export", headers=h).status_code == 403
    assert upload(client, h).status_code == 403


def test_extras_are_opened_one_at_a_time(client, new_account, give):
    account = give(new_account(), "annotator", ["export.use"])
    assert client.get("/api/export", headers=account.headers).status_code == 200 and upload(client, account.headers).status_code == 403
    give(account, "annotator", ["documents.upload"])
    assert client.get("/api/export", headers=account.headers).status_code == 403 and upload(client, account.headers).status_code == 200


@pytest.mark.parametrize("policy, allowed", [("ner", {"ner"}), ("translate", {"translate"}), ("annotator", {"ner", "translate", "both"})])
def test_a_document_job_needs_the_permission_for_its_mode(client, providers, new_account, give, policy, allowed):
    account = give(new_account(), policy, ["documents.upload"])
    for mode in ("ner", "translate", "both"):
        r = _analyze(client, account.headers, mode)
        assert r.status_code == (202 if mode in allowed else 403), mode
        if r.status_code == 202:
            assert wait_for(client, account.headers, r.json()["job_id"])["status"] == "done"


def test_the_admin_has_everything_and_cannot_be_limited(client, main_module, admin, providers):
    uid = admin.me["id"]
    assert set(admin.me["permissions"]) >= set(access_policy.PERMISSIONS)
    assert client.patch(f"/api/admin/users/{uid}/access", json={"access_policy": "none"}, headers=admin.headers).status_code == 400
    _change(main_module, admin.name, access_policy=None, is_rented=True, rent_status="revoked", rent_max_analyses=1, rent_used_analyses=1)
    assert _ner(client, admin.headers).status_code == 200 and _translate(client, admin.headers).status_code == 200


def test_the_admin_sees_who_is_waiting(client, admin, new_account, give):
    waiting, approved = new_account(), give(new_account(), "viewer")
    names = {u["username"] for u in client.get("/api/admin/users?filter=pending", headers=admin.headers).json()["users"]}
    assert waiting.name in names and approved.name not in names and admin.name not in names
    assert client.get("/api/admin/overview", headers=admin.headers).json()["accounts_waiting"] >= 1
    assert {p["key"] for p in client.get("/api/admin/access-policies", headers=admin.headers).json()["policies"]} == set(access_policy.POLICIES)


def test_accounts_the_admin_creates_start_without_access_unless_chosen(client, admin):
    def create(**extra):
        return client.post("/api/admin/users", json={"username": _name("made"), "password": "password123", **extra}, headers=admin.headers)
    assert create().json()["user"]["access_state"] == "pending"
    assert create(access_policy="ner").json()["user"]["permissions"] == ["annotations.save", "annotations.view", "ner.run"]
    assert create(access_policy="root").status_code == 400
    assert create(is_rented=True, rent_max_analyses=5).status_code == 400                                  # a rented ID needs a policy
    assert create(is_rented=True, access_policy="ner").status_code == 400                                  # ... and a limit
    assert create(is_rented=True, access_policy="ner", rent_max_analyses=5).status_code == 201
    assert create(is_rented=True, access_policy="viewer").status_code == 201                               # nothing to limit


# ── rental usage ────────────────────────────────────────────────────────────
def test_every_ner_and_translation_counts_even_when_nothing_is_saved(client, providers, rented):
    account = rented(analyses=2)
    assert _ner(client, account.headers).status_code == 200 and _translate(client, account.headers).status_code == 200
    assert account.me["rent_used_analyses"] == 2 and account.me["rent_used_chars"] == 2 * len(TEXT)
    for call in (_ner, _translate):
        r = call(client, account.headers)
        assert r.status_code == 403 and "2/2" in r.json()["detail"]
    assert account.me["rent_used_analyses"] == 2


def test_the_character_limit_is_checked_before_the_work(client, rented):
    account = rented(chars=len(TEXT) + 5)
    assert _ner(client, account.headers).status_code == 200
    r = _ner(client, account.headers)
    assert r.status_code == 403 and "character limit" in r.json()["detail"]
    assert _ner(client, account.headers, "Bob.").status_code == 200 and account.me["rent_used_analyses"] == 2


def test_each_analysis_can_be_saved_once_also_at_the_limit(client, rented):
    account = rented(analyses=2)
    assert _save(client, account.headers).status_code == 403                                               # nothing analysed yet
    for _ in range(2):
        assert _ner(client, account.headers).status_code == 200
    assert [_save(client, account.headers).status_code for _ in range(3)] == [201, 201, 403]
    assert account.me["rent_used_analyses"] == 2                                                           # saving is not an analysis


def test_a_save_that_fails_can_be_tried_again(client, main_module, monkeypatch, rented):
    from pymongo.errors import PyMongoError
    account = rented()
    _ner(client, account.headers)
    collection = main_module.ner_collection
    real = collection.insert_one

    def broken(doc):
        raise PyMongoError("down")
    monkeypatch.setattr(collection, "insert_one", broken)
    assert _save(client, account.headers).status_code == 503
    monkeypatch.setattr(collection, "insert_one", real)
    assert _save(client, account.headers).status_code == 201


def test_failed_work_is_not_counted(client, main_module, monkeypatch, rented):
    account = rented(analyses=1)

    def broken(*args, **kwargs):
        raise RuntimeError("model problem")
    with monkeypatch.context() as mp:
        mp.setattr(main_module, "run_ner", broken)
        mp.setattr(main_module, "perform_translation", broken)
        assert _ner(client, account.headers).status_code == 500 and _translate(client, account.headers).status_code == 500
    assert account.me["rent_used_analyses"] == 0 and account.me["rent_used_chars"] == 0
    assert _ner(client, account.headers).status_code == 200


def test_translating_into_the_same_language_is_not_counted(client, providers, rented):
    account = rented(analyses=1)
    assert _translate(client, account.headers, target="en").status_code == 200
    assert account.me["rent_used_analyses"] == 0 and not any(providers.values())


def test_requests_at_the_same_moment_cannot_pass_the_limit(main_module, rented):
    m, account = main_module, rented(analyses=3, chars=1000)
    db = m.SessionLocal()
    user = db.get(m.UserDB, account.id)
    db.refresh(user)
    db.expunge(user)
    db.close()
    start, results = threading.Barrier(12), []

    def take():
        start.wait()
        try:
            results.append(m._reserve_usage(user, 1, 10))
        except m.HTTPException as e:
            results.append(e.status_code)
    threads = [threading.Thread(target=take) for _ in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count(True) == 3 and results.count(403) == 9
    assert account.me["rent_used_analyses"] == 3 and account.me["rent_used_chars"] == 30


def test_giving_usage_back_never_goes_below_zero(client, main_module, rented):
    account = rented()
    _ner(client, account.headers)
    main_module._refund_usage(account.id, 5, 99999)
    assert account.me["rent_used_analyses"] == 0 and account.me["rent_used_chars"] == 0


def test_accounts_without_a_rental_have_no_usage_limit(client, new_account, give):
    account = give(new_account(), "ner")
    assert [_ner(client, account.headers).status_code for _ in range(3)] == [200] * 3
    assert [_save(client, account.headers).status_code for _ in range(4)] == [201] * 4
    assert account.me["rent_used_analyses"] == 0


# ── rental usage of document jobs ───────────────────────────────────────────
@pytest.mark.parametrize("mode, target, expected", [("ner", "fr", 1), ("translate", "fr", 1), ("both", "fr", 2), ("both", "en", 1)])
def test_a_document_counts_one_analysis_for_each_part_that_succeeds(client, providers, rented, mode, target, expected):
    account = rented()
    r = _analyze(client, account.headers, mode, target)
    job = wait_for(client, account.headers, r.json()["job_id"])
    assert job["status"] == "done"
    me = account.me
    assert me["rent_used_analyses"] == expected and me["rent_used_chars"] == expected * job["result"]["original_chars"]


def test_a_document_that_needs_more_than_is_left_does_not_start_or_block_the_next(client, providers, rented):
    account = rented(analyses=1)
    r = _analyze(client, account.headers, "both")
    assert r.status_code == 403 and account.me["rent_used_analyses"] == 0
    r = _analyze(client, account.headers, "ner")
    assert r.status_code == 202 and wait_for(client, account.headers, r.json()["job_id"])["status"] == "done"


def test_a_failed_translation_inside_a_document_is_given_back(client, main_module, monkeypatch, providers, rented):
    monkeypatch.setattr(main_module, "_translate_piece", lambda *a, **k: (None, None))
    account = rented()
    job = wait_for(client, account.headers, _analyze(client, account.headers, "both").json()["job_id"])
    assert job["status"] == "done" and job["result"]["translated_chars"] == 0 and account.me["rent_used_analyses"] == 1
    logged = [(r["action"], r["ok"], r["target_lang"]) for r in _log(main_module, username=account.name) if r["action"] in ("document.ner", "document.both")]
    assert logged == [("document.ner", True, None)]                     # the log does not claim a translation


def test_a_failed_document_is_given_back(client, main_module, monkeypatch, providers, rented):
    def broken(*args, **kwargs):
        raise RuntimeError("model problem")
    monkeypatch.setattr(main_module, "run_ner", broken)
    account = rented()
    job = wait_for(client, account.headers, _analyze(client, account.headers, "ner").json()["job_id"])
    assert job["status"] == "error" and account.me["rent_used_analyses"] == 0 and account.me["rent_used_chars"] == 0


def _interrupt(m, job_id, **values):
    """Pretend the server stopped while this job was running."""
    db = m.SessionLocal()
    row = db.get(m.JobDB, job_id)
    row.status, row.result = "running", None
    for key, value in values.items():
        setattr(row, key, value)
    db.commit()
    db.close()
    m.JOBS.clear()


def test_a_restarted_job_is_counted_once_and_a_lost_one_is_given_back_once(client, main_module, providers, rented):
    m, account = main_module, rented()
    job_id = _analyze(client, account.headers, "both").json()["job_id"]
    wait_for(client, account.headers, job_id)
    _interrupt(m, job_id)
    assert m.recover_jobs() == {"restarted": 1, "failed": 0}
    assert wait_for(client, account.headers, job_id)["status"] == "done" and account.me["rent_used_analyses"] == 2
    _interrupt(m, job_id, attempts=m.MAX_JOB_ATTEMPTS)
    for expected in ({"restarted": 0, "failed": 1}, {"restarted": 0, "failed": 0}):
        assert m.recover_jobs() == expected and account.me["rent_used_analyses"] == 0


def test_a_job_whose_owner_lost_access_does_not_restart(client, main_module, providers, rented, give):
    m, account = main_module, rented()
    job_id = _analyze(client, account.headers, "both").json()["job_id"]
    wait_for(client, account.headers, job_id)
    _interrupt(m, job_id)
    calls = {k: len(v) for k, v in providers.items()}
    _change(m, account.name, access_policy="viewer")
    m.recover_jobs()
    deadline = time.time() + 10
    while m.JOBS[job_id]["status"] in m.ACTIVE_JOB_STATES and time.time() < deadline:
        time.sleep(0.05)
    assert m.JOBS[job_id]["status"] == "error" and "permission" in m.JOBS[job_id]["error"]
    assert {k: len(v) for k, v in providers.items()} == calls and account.me["rent_used_analyses"] == 0


@pytest.mark.parametrize("how", ["policy", "revoke", "suspend", "disable", "delete"])
def test_a_running_job_stops_when_the_admin_takes_access_away(client, main_module, monkeypatch, providers, admin, rented, how):
    m, account = main_module, rented()
    started, release = threading.Event(), threading.Event()

    def slow(text, lang, progress=None, cancelled=None, **kwargs):
        started.set()
        release.wait(10)
        if cancelled and cancelled():
            raise m.JobCancelled()
        return []
    monkeypatch.setattr(m, "run_ner", slow)
    job_id = _analyze(client, account.headers, "ner").json()["job_id"]
    assert started.wait(10)
    url = f"/api/admin/users/{account.id}"
    r = {"policy": lambda: client.patch(url + "/access", json={"access_policy": "translate"}, headers=admin.headers),
         "revoke": lambda: client.patch(url + "/rent", json={"action": "revoke"}, headers=admin.headers),
         "suspend": lambda: client.patch(url + "/rent", json={"rent_status": "suspended"}, headers=admin.headers),
         "disable": lambda: client.patch(url, json={"is_active": False}, headers=admin.headers),
         "delete": lambda: client.delete(url, params={"confirm_username": account.name}, headers=admin.headers)}[how]()
    assert r.status_code == 200, r.text
    release.set()
    deadline = time.time() + 10
    while m.JOBS[job_id]["status"] in m.ACTIVE_JOB_STATES and time.time() < deadline:
        time.sleep(0.05)
    assert m.JOBS[job_id]["status"] == "cancelled"
    db = m.SessionLocal()
    assert db.query(m.AnnotationDB).filter(m.AnnotationDB.user_id == account.id).count() == 0
    db.close()


# ── expired, suspended and revoked rentals ──────────────────────────────────
def _past():
    return (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()


def _assert_only_status(client, account, state, may_request):
    headers = _headers(client, account.name)                                                               # logging in still works
    me = _me(client, headers)
    assert me["access_state"] == state and me["permissions"] == [] and me["access_message"]
    assert client.get("/api/rental/status", headers=headers).status_code == 200
    for r in (_ner(client, headers), _save(client, headers), client.get("/api/annotations", headers=headers), upload(client, headers)):
        assert r.status_code == 403
    assert me["can_request_rental"] is may_request
    assert client.post("/api/rental/request", json={"requested_days": 30}, headers=headers).status_code == (201 if may_request else 403)


def test_an_expired_rental_sees_its_status_and_can_ask_for_renewal(client, main_module, rented):
    account = rented()
    _change(main_module, account.name, rent_expires_at=_past())
    _assert_only_status(client, account, "expired", may_request=True)


@pytest.mark.parametrize("end", [None, "", "not a date"])
def test_an_active_rental_without_a_readable_end_date_is_closed(client, main_module, rented, end):
    account = rented()
    _change(main_module, account.name, rent_expires_at=end)
    _assert_only_status(client, account, "expired", may_request=True)


def test_a_revoked_rental_sees_only_its_status_and_gets_no_unlimited_access(client, admin, rented):
    account = rented()
    url = f"/api/admin/users/{account.id}/rent"
    assert client.patch(url, json={"action": "revoke"}, headers=admin.headers).json()["is_rented"] is True
    _assert_only_status(client, account, "revoked", may_request=False)
    for change in ({"rent_status": "active"}, {"rent_status": "none"}, {"rent_status": "revoked"}, {"action": "open"}):
        assert client.patch(url, json=change, headers=admin.headers).status_code == 400, change
    _assert_only_status(client, account, "revoked", may_request=False)
    r = client.post(url, json={"duration_days": 5, "rent_max_analyses": 3}, headers=admin.headers)         # only a new rental opens it again
    assert r.status_code == 200 and _ner(client, account.headers).status_code == 200


def test_a_suspended_rental_can_be_resumed_but_not_after_its_end_date(client, main_module, admin, rented):
    account = rented()
    url = f"/api/admin/users/{account.id}/rent"
    assert client.patch(url, json={"rent_status": "suspended"}, headers=admin.headers).status_code == 200
    _assert_only_status(client, account, "suspended", may_request=False)
    assert client.patch(url, json={"rent_status": "active"}, headers=admin.headers).status_code == 200
    assert _ner(client, account.headers).status_code == 200
    _change(main_module, account.name, rent_status="suspended", rent_expires_at=_past())
    assert client.patch(url, json={"rent_status": "active"}, headers=admin.headers).status_code == 400


def test_rental_changes_need_a_rented_id_and_keep_its_limit(client, admin, rented, new_account):
    normal, account = new_account(), rented()
    for change in ({"action": "revoke"}, {"rent_status": "suspended"}):
        assert client.patch(f"/api/admin/users/{normal.id}/rent", json=change, headers=admin.headers).status_code == 400
    assert client.patch(f"/api/admin/users/{account.id}/rent", json={"rent_max_analyses": 0}, headers=admin.headers).status_code == 400
    assert account.me["rent_max_analyses"] == 10


def test_approving_a_request_needs_a_policy_and_a_limit(client, admin, new_account):
    account = new_account()                                                                                # an account that is waiting may ask
    req = client.post("/api/rental/request", json={"requested_days": 30}, headers=account.headers).json()["id"]
    url = f"/api/admin/rental-requests/{req}/decide"
    for body in ({}, {"access_policy": "ner"}, {"rent_max_analyses": 5}, {"access_policy": "boss", "rent_max_analyses": 5}):
        assert client.post(url, json={"decision": "approved", **body}, headers=admin.headers).status_code == 400, body
        assert account.me["access_state"] == "pending" and not account.me["is_rented"]
    assert client.post(url, json={"decision": "approved", "access_policy": "ner", "rent_max_analyses": 5}, headers=admin.headers).status_code == 200
    assert account.me["access_state"] == "active" and _ner(client, account.headers).status_code == 200


def test_renewing_keeps_the_policy_and_a_new_policy_drops_old_extras(client, admin, rented):
    account = rented(extras=("documents.upload", "export.use"))
    url = f"/api/admin/users/{account.id}/rent"
    kept = client.post(url, json={"duration_days": 5, "mode": "extend"}, headers=admin.headers).json()
    assert kept["access_policy"] == "annotator" and kept["access_extras"] == ["documents.upload", "export.use"]
    changed = client.post(url, json={"duration_days": 5, "access_policy": "ner"}, headers=admin.headers).json()
    assert changed["access_policy"] == "ner" and changed["access_extras"] == []


# ── databases from before access policies ───────────────────────────────────
def test_existing_accounts_keep_their_access_and_later_ones_do_not(main_module, monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    m, path = main_module, tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR, access_extras TEXT)")
    con.execute("INSERT INTO users (username) VALUES ('old')")
    con.commit()
    con.close()
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    monkeypatch.setattr(m, "engine", engine)
    m._add_access_policy_column()
    con = sqlite3.connect(path)
    con.execute("INSERT INTO users (username) VALUES ('new')")
    con.commit()
    con.close()
    m._add_access_policy_column()                                       # a later start must not approve anybody
    engine.dispose()
    con = sqlite3.connect(path)
    rows = dict((name, (policy, extras)) for name, policy, extras in con.execute("SELECT username, access_policy, access_extras FROM users"))
    con.close()
    kept = access_policy.permissions_for(rows["old"][0], access_policy.parse_extras(rows["old"][1]))
    assert kept == set(access_policy.PERMISSIONS) - {"shared.view", "files.download"} | {"tasks.work"}      # the step 3 permissions are not given
    assert rows["new"][0] is None and access_policy.permissions_for(rows["new"][0]) == frozenset()


# ── activity log ────────────────────────────────────────────────────────────
def _log(m, **where):
    db = m.SessionLocal()
    rows = db.query(m.ActivityLogDB).filter_by(**where).order_by(m.ActivityLogDB.id).all()
    out = [{c.name: getattr(r, c.name) for c in m.ActivityLogDB.__table__.columns} for r in rows]
    db.close()
    return out


def test_the_log_records_actions_but_never_text_results_or_file_names(client, main_module, providers, new_account, give):
    account = give(new_account(), "annotator", ["documents.upload", "export.use"])
    h, secret = account.headers, "Zanzibarsecret"
    text = f"{secret} met Bob."
    client.post("/api/ner", json={"text": text, "lang": "en"}, headers=h)
    client.post("/api/translate", json={"text": text, "source_lang": "en", "target_lang": "fr"}, headers=h)
    ref = client.post("/api/annotations", json={"original_text": text, "translated_text": text, "ner_tags": "[]", "source_name": secret}, headers=h).json()["id"]
    client.put(f"/api/annotations/{ref}", json={"translated_text": text}, headers=h)
    client.patch(f"/api/annotations/{ref}/review", json={"review_status": "approved", "review_notes": secret}, headers=h)
    client.get("/api/export", headers=h)
    doc = client.post("/api/documents", files={"file": (f"{secret}.txt", text.encode(), "text/plain")}, headers=h).json()["doc_id"]
    job = client.post(f"/api/documents/{doc}/analyze", json={"source_lang": "en", "target_lang": "fr", "mode": "both"}, headers=h).json()["job_id"]
    assert wait_for(client, h, job)["status"] == "done"
    client.delete(f"/api/annotations/{ref}", headers=h)

    rows = _log(main_module, username=account.name)
    assert {r["action"] for r in rows} >= {"register", "login", "admin.access", "ner", "translate", "annotation.save", "annotation.edit",
                                           "annotation.review", "annotation.delete", "export", "document.upload", "document.both"}
    assert secret not in repr(rows) and "password123" not in repr(rows)
    ner = next(r for r in rows if r["action"] == "ner")
    assert (ner["ok"], ner["source_lang"], ner["chars"], ner["actor"], ner["user_id"]) == (True, "en", len(text), account.name, account.id)
    times = [r["created_at"] for r in rows]
    assert all(len(t) == 32 and t.endswith("+00:00") for t in times) and times == sorted(times)            # can be filtered by date


def test_admin_changes_name_the_admin_but_not_the_new_values(client, main_module, admin, new_account, give):
    account = give(new_account(), "ner")
    give(account, "ner")                                                # no change: no new row
    client.patch(f"/api/admin/users/{account.id}", json={"email": account.me["email"], "is_active": True}, headers=admin.headers)
    client.patch(f"/api/admin/users/{account.id}", json={"email": f"{account.name}@new.example", "new_password": "brand-new-pass"}, headers=admin.headers)
    rows = [r for r in _log(main_module, username=account.name) if r["action"].startswith("admin.")]
    assert [(r["action"], r["actor"], r["details"]) for r in rows] == [
        ("admin.access", admin.name, "No access (waiting for approval) -> NER only"), ("admin.update_user", admin.name, "email, password")]


def test_a_deleted_accounts_log_stays_but_never_belongs_to_a_later_account(client, main_module, admin, new_account):
    account = new_account()
    assert client.delete(f"/api/admin/users/{account.id}", params={"confirm_username": account.name}, headers=admin.headers).status_code == 200
    assert _log(main_module, user_id=account.id) == []
    assert [r["action"] for r in _log(main_module, username=account.name)] == ["register", "login", "admin.delete_user"]


def test_refused_requests_do_not_fill_the_log(client, main_module, new_account, rented):
    waiting, account = new_account(), rented(analyses=1)
    for _ in range(3):
        _ner(client, waiting.headers)
        _ner(client, account.headers)
    assert [r["action"] for r in _log(main_module, username=waiting.name)] == ["register", "login"]
    assert [r["action"] for r in _log(main_module, username=account.name)].count("ner") == 1


def test_a_log_problem_never_breaks_a_request_or_leaks_its_details(client, main_module, monkeypatch, caplog, new_account, give):
    account = give(new_account(), "ner")

    def broken(**kwargs):
        raise RuntimeError("secret database text")
    monkeypatch.setattr(main_module, "ActivityLogDB", broken)
    assert _ner(client, account.headers).status_code == 200
    assert "activity log" in caplog.text and "secret database text" not in caplog.text


def test_the_admin_list_shows_only_a_short_preview(client, admin, new_account, give):
    account = give(new_account(), "ner")
    client.post("/api/annotations", json={"original_text": "A" * 5000, "translated_text": "B" * 5000, "ner_tags": '[{"word": "x"}]'}, headers=account.headers)
    item = next(a for a in client.get("/api/admin/annotations", headers=admin.headers).json()["items"] if a["username"] == account.name)
    assert len(item["original_text"]) == 200 and len(item["translated_text"]) == 200 and "ner_tags" not in item
