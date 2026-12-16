"""Rented IDs are paid online (Razorpay), in one payment or in installments.

* The admin approves a rental with N installments: installment 1 is due at once, and the ID works only after it is paid.
* Later installments are due across the rental. The user sees a notice before the due date and during the grace days; after the
  grace days the ID is paused until that installment is paid.
* A payment counts only with Razorpay's signature (from the browser) or a signed webhook, and is recorded once.
* The admin can mark an installment paid (cash, free) and undo only their own mark.

Razorpay itself is never called: create_order is replaced, and signatures are made here with test secrets."""
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import payments

OWNER_PASSWORD = "owner-pass-123"
KEY_SECRET = "test-secret-not-real"
HOOK_SECRET = "hook-secret-not-real"


def _name(prefix):
    return prefix + uuid.uuid4().hex[:8]


def _headers(client, name, password="password123"):
    r = client.post("/api/auth/login", json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def _sign(secret, message):
    return hmac.new(secret.encode(), message if isinstance(message, bytes) else message.encode(), hashlib.sha256).hexdigest()


@pytest.fixture
def razorpay(monkeypatch):
    """Test keys, and a stand-in for Razorpay's order API that records the orders it made."""
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_abc")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", KEY_SECRET)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", HOOK_SECRET)
    made = []

    def fake_order(amount_paise, receipt, notes):
        made.append((amount_paise, receipt, notes))
        return {"id": f"order_{len(made)}_{uuid.uuid4().hex[:6]}", "amount": amount_paise}

    monkeypatch.setattr(payments, "create_order", fake_order)
    return made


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
    name = _name("r")
    r = client.post("/api/auth/register", json={"username": name, "email": f"{name}@example.com", "password": "password123",
                                                "account_type": "rented", "rental_days": 30})
    assert r.status_code == 201, r.text
    return r.json()["id"], _headers(client, name)


def _grant(client, owner, uid, **body):
    r = client.post(f"/api/admin/users/{uid}/rent", headers=owner, json={
        "mode": "set", "duration_days": 30, "access_policy": "annotator", "access_extras": [], "rent_max_analyses": 50, **body})
    assert r.status_code == 200, r.text
    return r.json()


def _mine(client, h):
    return client.get("/api/rental/payments", headers=h).json()


def _me(client, h):
    return client.get("/api/auth/me", headers=h).json()


def _ner(client, h):
    return client.post("/api/ner", json={"text": "Barack Obama visited Paris.", "lang": "en"}, headers=h)


def _pay(client, h, inst_id):
    r = client.post(f"/api/rental/installments/{inst_id}/pay", headers=h)
    assert r.status_code == 200, r.text
    order = r.json()
    pid = "pay_" + uuid.uuid4().hex[:10]
    v = client.post("/api/rental/payments/verify", headers=h, json={
        "razorpay_order_id": order["order_id"], "razorpay_payment_id": pid,
        "razorpay_signature": _sign(KEY_SECRET, f"{order['order_id']}|{pid}")})
    assert v.status_code == 200, v.text
    return v.json()


def _set_due(main_module, inst_id, due):
    """Move an installment's due date (to test notices and grace days) and copy it onto the account, as the server does."""
    m = main_module
    db = m.SessionLocal()
    inst = db.get(m.RentInstallmentDB, inst_id)
    inst.due_at = due.replace(microsecond=0).isoformat()
    m._refresh_dues(db, db.get(m.UserDB, inst.user_id))
    db.commit()
    db.close()


# ── arithmetic ────────────────────────────────────────────────────────────────

def test_split_keeps_every_paisa():
    assert payments.split(50000, 3) == [16668, 16666, 16666]
    assert sum(payments.split(99999, 7)) == 99999
    assert payments.plan_amounts(0, 3) == []                                    # free: nothing to pay
    assert payments.plan_amounts(0, 2, [100, 250.5]) == [10000, 25050]          # the admin's own amounts
    with pytest.raises(ValueError):
        payments.plan_amounts(2, 3)                                             # under ₹1 each
    with pytest.raises(ValueError):
        payments.plan_amounts(500, 13)
    with pytest.raises(ValueError):
        payments.plan_amounts(500, 2, [500])


def test_due_dates_spread_over_the_rental():
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert payments.due_dates(start, 30, 3) == [start, start + timedelta(days=10), start + timedelta(days=20)]
    with pytest.raises(ValueError):
        payments.due_dates(start, 2, 3)


# ── the ID starts after the first payment ─────────────────────────────────────

def test_approved_rental_waits_for_the_first_installment(client, owner, renter, razorpay):
    uid, h = renter
    out = _grant(client, owner, uid, rent_amount=500, installments=3)
    assert [i["amount"] for i in out["installments"]] == [166.68, 166.66, 166.66]
    listed = next(u for u in client.get("/api/admin/users", headers=owner).json()["users"] if u["id"] == uid)
    assert [i["seq"] for i in listed["installments"]] == [1, 2, 3] and listed["rent_next_payment"]["seq"] == 1
    me = _me(client, h)
    assert me["access_state"] == "unpaid" and me["rent_status"] == "unpaid"
    assert "Installment 1 of 3 (₹166.68) must be paid" in me["access_message"]
    assert _ner(client, h).status_code == 403
    mine = _mine(client, h)
    assert mine["payments"] == {"enabled": True, "key_id": "rzp_test_abc", "test_mode": True, "currency": "INR"}
    assert mine["next_payment"]["seq"] == 1 and mine["next_payment"]["blocking"] is True
    assert mine["next_payment"]["overdue"] is False and mine["installments"][0]["overdue"] is False    # "due now", not late
    assert client.get("/api/admin/payments?status=overdue", headers=owner).json()["totals"]["overdue"]["count"] == 0

    paid = _pay(client, h, mine["installments"][0]["id"])
    assert paid["installment"]["status"] == "paid" and paid["installment"]["paid_via"] == "razorpay"
    assert paid["account"]["access_state"] == "active"
    assert _ner(client, h).status_code == 200
    me = _me(client, h)
    assert me["rent_warning"] is None                                           # installment 2 is 10 days away
    assert me["rent_next_payment"]["seq"] == 2 and me["rent_paid"] is False
    log = client.get(f"/api/admin/rental-logs?user_id={uid}", headers=owner).json()["logs"][0]
    assert log["action"] == "payment_received" and "Installment 1 of 3" in log["details"]


def test_one_payment_rental_and_free_rental(client, owner, renter, razorpay):
    uid, h = renter
    _grant(client, owner, uid, rent_amount=0)
    assert _me(client, h)["access_state"] == "active" and _mine(client, h)["installments"] == []
    _grant(client, owner, uid, rent_amount=499)
    me = _me(client, h)
    assert me["access_state"] == "unpaid" and me["access_message"].startswith("The rent (₹499) must be paid")


def test_paid_already_needs_no_online_payment(client, owner, renter):
    uid, h = renter
    out = _grant(client, owner, uid, rent_amount=600, installments=2, rent_paid=True)
    assert [i["status"] for i in out["installments"]] == ["paid", "paid"] and out["rent_paid"] is True
    assert _me(client, h)["access_state"] == "active"


# ── checking the payment ──────────────────────────────────────────────────────

def test_one_order_per_installment(client, owner, renter, razorpay):
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300)
    inst = _mine(client, h)["installments"][0]["id"]
    first = client.post(f"/api/rental/installments/{inst}/pay", headers=h).json()
    again = client.post(f"/api/rental/installments/{inst}/pay", headers=h).json()
    assert first["order_id"] == again["order_id"] and len(razorpay) == 1
    assert first["amount"] == 30000 and razorpay[0][0] == 30000                 # the server's amount, in paise


def test_a_wrong_signature_changes_nothing(client, owner, renter, razorpay):
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300)
    inst = _mine(client, h)["installments"][0]["id"]
    order = client.post(f"/api/rental/installments/{inst}/pay", headers=h).json()["order_id"]
    r = client.post("/api/rental/payments/verify", headers=h, json={
        "razorpay_order_id": order, "razorpay_payment_id": "pay_x", "razorpay_signature": _sign("guessed", f"{order}|pay_x")})
    assert r.status_code == 400
    assert _me(client, h)["access_state"] == "unpaid"


def test_nobody_pays_or_verifies_someone_elses_installment(client, owner, renter, auth, razorpay):
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300)
    inst = _mine(client, h)["installments"][0]["id"]
    assert client.post(f"/api/rental/installments/{inst}/pay", headers=auth).status_code == 404
    order = client.post(f"/api/rental/installments/{inst}/pay", headers=h).json()["order_id"]
    r = client.post("/api/rental/payments/verify", headers=auth, json={
        "razorpay_order_id": order, "razorpay_payment_id": "pay_y", "razorpay_signature": _sign(KEY_SECRET, f"{order}|pay_y")})
    assert r.status_code == 404


def test_without_razorpay_keys_the_admin_marks_it_paid(client, owner, renter, monkeypatch):
    monkeypatch.delenv("RAZORPAY_KEY_ID", raising=False)
    monkeypatch.delenv("RAZORPAY_KEY_SECRET", raising=False)
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300)
    mine = _mine(client, h)
    assert mine["payments"]["enabled"] is False
    inst = mine["installments"][0]["id"]
    assert client.post(f"/api/rental/installments/{inst}/pay", headers=h).status_code == 503
    r = client.post(f"/api/admin/installments/{inst}/mark-paid", headers=owner, json={"note": "cash"})
    assert r.status_code == 200 and r.json()["paid_via"] == "admin" and r.json()["note"] == "cash"
    assert _me(client, h)["access_state"] == "active"
    assert client.post(f"/api/admin/installments/{inst}/mark-unpaid", headers=owner).status_code == 200
    assert _me(client, h)["access_state"] == "unpaid"


def test_an_online_payment_cannot_be_unmarked(client, owner, renter, razorpay):
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300)
    inst = _mine(client, h)["installments"][0]["id"]
    _pay(client, h, inst)
    assert client.post(f"/api/admin/installments/{inst}/mark-unpaid", headers=owner).status_code == 409
    r = client.patch(f"/api/admin/users/{uid}/rent", headers=owner, json={"rent_paid": False})
    assert r.status_code == 400


# ── webhook ───────────────────────────────────────────────────────────────────

def _hook(client, order_id, payment_id, amount, secret=HOOK_SECRET, event="payment.captured"):
    body = json.dumps({"event": event, "payload": {"payment": {"entity": {"id": payment_id, "order_id": order_id, "amount": amount}}}}).encode()
    return client.post("/api/payments/razorpay/webhook", content=body,
                       headers={"X-Razorpay-Signature": _sign(secret, body), "Content-Type": "application/json"})


def test_webhook_records_a_payment_once(client, owner, renter, razorpay):
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300)
    inst = _mine(client, h)["installments"][0]["id"]
    order = client.post(f"/api/rental/installments/{inst}/pay", headers=h).json()["order_id"]
    assert _hook(client, order, "pay_1", 30000, secret="wrong").status_code == 400
    assert _hook(client, order, "pay_1", 29900).json()["status"] == "amount mismatch"
    assert _hook(client, order, "pay_1", 30000).json()["status"] == "recorded"
    assert _hook(client, order, "pay_1", 30000, event="order.paid").json()["status"] == "already recorded"
    assert _me(client, h)["access_state"] == "active"
    logs = client.get(f"/api/admin/rental-logs?user_id={uid}", headers=owner).json()["logs"]
    assert sum(1 for l in logs if l["action"] == "payment_received") == 1


def test_webhook_needs_its_secret(client, monkeypatch):
    monkeypatch.delenv("RAZORPAY_WEBHOOK_SECRET", raising=False)
    assert client.post("/api/payments/razorpay/webhook", content=b"{}").status_code == 503


# ── notices and grace days ────────────────────────────────────────────────────

def test_notice_before_due_then_grace_then_pause(client, owner, renter, razorpay, main_module, monkeypatch):
    monkeypatch.setenv("RENT_GRACE_DAYS", "3")
    monkeypatch.setenv("RENT_NOTICE_DAYS", "3")
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300, installments=3)
    rows = _mine(client, h)["installments"]
    _pay(client, h, rows[0]["id"])
    now = datetime.now(timezone.utc)

    _set_due(main_module, rows[1]["id"], now + timedelta(days=2))
    me = _me(client, h)
    assert me["access_state"] == "active" and "Installment 2 of 3 (₹100) is due on" in me["rent_warning"]

    _set_due(main_module, rows[1]["id"], now - timedelta(days=1))
    me = _me(client, h)
    assert me["access_state"] == "active" and "was due on" in me["rent_warning"] and "will be paused" in me["rent_warning"]
    assert me["rent_next_payment"]["overdue"] is True and me["rent_next_payment"]["blocking"] is False
    assert _ner(client, h).status_code == 200

    _set_due(main_module, rows[1]["id"], now - timedelta(days=4))
    me = _me(client, h)
    assert me["access_state"] == "unpaid" and "is paused" in me["access_message"]
    assert _ner(client, h).status_code == 403
    listed = client.get("/api/admin/payments?status=overdue", headers=owner).json()
    assert [i["id"] for i in listed["installments"] if i["user_id"] == uid] == [rows[1]["id"]]

    _pay(client, h, rows[1]["id"])
    assert _me(client, h)["access_state"] == "active"


# ── renewals, revoking, the admin's list ──────────────────────────────────────

def test_extension_is_paid_from_the_old_end_date(client, owner, renter, razorpay):
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300)
    _pay(client, h, _mine(client, h)["installments"][0]["id"])
    old_end = datetime.fromisoformat(_me(client, h)["rent_expires_at"])
    _grant(client, owner, uid, mode="extend", rent_amount=200, installments=2)
    me = _me(client, h)
    assert me["access_state"] == "active"                                      # the paid period still runs
    new = [i for i in _mine(client, h)["installments"] if i["status"] == "due"]
    assert len(new) == 2 and abs((datetime.fromisoformat(new[0]["due_at"]) - old_end).total_seconds()) < 2


def test_a_fresh_rental_or_revoke_cancels_what_is_unpaid(client, owner, renter, razorpay):
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300, installments=3)
    _grant(client, owner, uid, rent_amount=100)
    statuses = [i["status"] for i in _mine(client, h)["installments"]]
    assert statuses.count("cancelled") == 3 and statuses.count("due") == 1
    assert client.patch(f"/api/admin/users/{uid}/rent", headers=owner, json={"action": "revoke"}).status_code == 200
    assert all(i["status"] == "cancelled" for i in _mine(client, h)["installments"])
    assert _me(client, h)["rent_next_payment"] is None


def test_admin_list_totals_and_mark_all_paid(client, owner, renter, razorpay):
    uid, h = renter
    _grant(client, owner, uid, rent_amount=300, installments=3)
    _pay(client, h, _mine(client, h)["installments"][0]["id"])
    listed = client.get(f"/api/admin/payments?user_id={uid}", headers=owner).json()
    assert listed["totals"]["paid"] == {"amount": 100.0, "count": 1} and listed["totals"]["due"] == {"amount": 200.0, "count": 2}
    r = client.patch(f"/api/admin/users/{uid}/rent", headers=owner, json={"rent_paid": True})
    assert r.status_code == 200 and r.json()["rent_paid"] is True
    assert [i["paid_via"] for i in r.json()["installments"]] == ["razorpay", "admin", "admin"]
    overview = client.get("/api/admin/overview", headers=owner).json()
    assert overview["revenue_paid"] >= 300 and "rented_unpaid" in overview


def test_wrong_plans_are_refused(client, owner, renter):
    uid, _ = renter
    base = {"mode": "set", "access_policy": "annotator", "access_extras": [], "rent_max_analyses": 50}
    for body in ({"duration_days": 2, "rent_amount": 300, "installments": 3},
                 {"duration_days": 30, "rent_amount": 2, "installments": 3},
                 {"duration_days": 30, "rent_amount": 300, "installments": 2, "installment_amounts": [300]}):
        assert client.post(f"/api/admin/users/{uid}/rent", headers=owner, json={**base, **body}).status_code == 400


def test_approving_a_request_makes_the_plan(client, owner, renter, razorpay):
    uid, h = renter
    req = client.get("/api/admin/rental-requests?status=pending", headers=owner).json()["requests"]
    req_id = next(r["id"] for r in req if r["user_id"] == uid)
    r = client.post(f"/api/admin/rental-requests/{req_id}/decide", headers=owner, json={
        "decision": "approved", "duration_days": 30, "rent_amount": 400, "installments": 2, "installment_amounts": [250, 150],
        "access_policy": "annotator", "access_extras": [], "rent_max_analyses": 20})
    assert r.status_code == 200, r.text
    assert [i["amount"] for i in _mine(client, h)["installments"]] == [250.0, 150.0]
    assert _me(client, h)["access_state"] == "unpaid" and _me(client, h)["rent_amount"] == 400.0
