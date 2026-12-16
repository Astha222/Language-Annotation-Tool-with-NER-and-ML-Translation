"""Online payment of rented IDs through Razorpay, and the installment arithmetic.

Nothing here touches the database: main.py keeps the installments and calls these helpers.

Settings (backend/.env, never in code or git):
    RAZORPAY_KEY_ID          rzp_test_... (test mode) or rzp_live_... (real money)
    RAZORPAY_KEY_SECRET      the secret of that key: creates orders and checks the signature the browser sends back
    RAZORPAY_WEBHOOK_SECRET  optional: the secret typed in Razorpay Dashboard > Webhooks; lets Razorpay tell the server about a payment
                             even when the user's browser closed before the app heard about it
    RENT_GRACE_DAYS          days a later installment may stay unpaid after its due date before the ID is paused (default 3)
    RENT_NOTICE_DAYS         how many days before the due date the user sees a notice (default 3)

Amounts are kept in paise (1 rupee = 100 paise), as Razorpay expects, so splitting never loses or invents a paisa."""
import hashlib
import hmac
import os
from datetime import datetime, timedelta
from typing import List, Optional

import requests

RAZORPAY_API = "https://api.razorpay.com/v1"
CURRENCY = "INR"
MAX_INSTALLMENTS = 12
MIN_INSTALLMENT_PAISE = 100          # Razorpay does not take less than 1 rupee


class PaymentError(Exception):
    """Razorpay could not be reached or refused the request. The message is safe to show: it never holds a key."""


def keys() -> tuple:
    """(key id, key secret), or (None, None) while online payment is not set up."""
    key_id = (os.getenv("RAZORPAY_KEY_ID") or "").strip()
    secret = (os.getenv("RAZORPAY_KEY_SECRET") or "").strip()
    return (key_id, secret) if key_id and secret else (None, None)


def enabled() -> bool:
    return keys()[0] is not None


def test_mode() -> bool:
    """Test keys take pretend payments only. The app says so on the screen, so nobody takes a test payment for real money."""
    key_id = keys()[0]
    return bool(key_id) and key_id.startswith("rzp_test_")


def public_config() -> dict:
    """What the browser may know. The key id is public by design (Razorpay Checkout needs it); the secrets never leave the server."""
    key_id = keys()[0]
    return {"enabled": key_id is not None, "key_id": key_id, "test_mode": test_mode(), "currency": CURRENCY}


def _days(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int((os.getenv(name) or str(default)).strip())
    except ValueError:
        value = default
    return max(low, min(high, value))


def grace_days() -> int:
    return _days("RENT_GRACE_DAYS", 3, 0, 60)


def notice_days() -> int:
    return _days("RENT_NOTICE_DAYS", 3, 0, 60)


def to_paise(rupees: float) -> int:
    return int(round(float(rupees) * 100))


def rupees(paise: int) -> float:
    return round((paise or 0) / 100.0, 2)


def split(total_paise: int, count: int) -> List[int]:
    """Equal parts; the paise that do not divide go to the first installment. split(50000, 3) == [16668, 16666, 16666]."""
    base, rest = divmod(total_paise, count)
    return [base + rest] + [base] * (count - 1)


def plan_amounts(total_rupees: float, count: int, amounts: Optional[List[float]] = None) -> List[int]:
    """The amount of each installment in paise. Raises ValueError with a message for the admin.

    No amounts given: the total is split equally. Amounts given: they are used as they are (the total becomes their sum)."""
    if not isinstance(count, int) or count < 1 or count > MAX_INSTALLMENTS:
        raise ValueError(f"Installments must be between 1 and {MAX_INSTALLMENTS}.")
    if amounts:
        if len(amounts) != count:
            raise ValueError(f"Give one amount for each of the {count} installments.")
        parts = [to_paise(a) for a in amounts]
    else:
        total = to_paise(total_rupees or 0)
        if total < 0:
            raise ValueError("Amount cannot be negative.")
        if total == 0:
            return []                                    # a free rental: nothing to pay
        parts = split(total, count)
    if any(p < MIN_INSTALLMENT_PAISE for p in parts):
        raise ValueError("Each installment must be at least ₹1. Use fewer installments or a larger amount.")
    return parts


def due_dates(start: datetime, duration_days: int, count: int) -> List[datetime]:
    """Installment k is due at the start of its share of the rental: k = 1 at the start, then evenly spread over the days."""
    if count > duration_days:
        raise ValueError(f"A {duration_days}-day rental cannot have more than {duration_days} installments.")
    step = timedelta(days=duration_days) / count
    return [(start + step * k).replace(microsecond=0) for k in range(count)]


def block_time(seq: int, due_at: datetime) -> datetime:
    """When an unpaid installment pauses the ID: the first one at once (the ID starts only after it is paid), a later one after the grace days."""
    return due_at if seq == 1 else due_at + timedelta(days=grace_days())


def create_order(amount_paise: int, receipt: str, notes: dict) -> dict:
    """A Razorpay order for this amount. The amount comes from the server's installment, never from the browser."""
    key_id, secret = keys()
    if not key_id:
        raise PaymentError("Online payment is not set up on this server.")
    try:
        r = requests.post(f"{RAZORPAY_API}/orders", auth=(key_id, secret), timeout=20,
                          json={"amount": int(amount_paise), "currency": CURRENCY, "receipt": receipt[:40], "notes": notes})
    except requests.RequestException as e:
        raise PaymentError(f"Could not reach Razorpay ({type(e).__name__}). Please try again.") from None
    if r.status_code >= 400:
        try:
            reason = r.json().get("error", {}).get("description") or ""
        except ValueError:
            reason = ""
        raise PaymentError(f"Razorpay refused the order ({r.status_code}{': ' + reason if reason else ''}).")
    data = r.json()
    if not data.get("id"):
        raise PaymentError("Razorpay did not return an order.")
    return data


def _signed(secret: str, message: bytes, signature: str) -> bool:
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def checkout_signature_ok(order_id: str, payment_id: str, signature: str) -> bool:
    """Razorpay Checkout signs "order_id|payment_id" with the key secret: proof that this payment really paid this order."""
    return _signed(keys()[1] or "", f"{order_id}|{payment_id}".encode("utf-8"), signature)


def webhook_secret() -> Optional[str]:
    return (os.getenv("RAZORPAY_WEBHOOK_SECRET") or "").strip() or None


def webhook_signature_ok(body: bytes, signature: str) -> bool:
    """Webhooks are signed over the raw request body with the webhook secret (not the key secret)."""
    return _signed(webhook_secret() or "", body, signature or "")
