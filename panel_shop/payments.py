"""PayPal + Stripe (Visa). Kartendaten bleiben beim Anbieter, nicht im Shop."""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from pathlib import Path


def _load_shop_env() -> None:
    path = Path("/etc/a320-pedestal-shop.env")
    if not path.exists():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ[key.strip()] = value.strip().strip("'").strip('"')
    except Exception:
        return


def _env(name: str, default: str = "") -> str:
    _load_shop_env()
    return (os.environ.get(name) or default).strip()


PUBLIC_URL = _env("SHOP_PUBLIC_URL", "https://a320-shop.ch").rstrip("/")


def stripe_ready() -> bool:
    return bool(_env("STRIPE_SECRET_KEY"))


def paypal_ready() -> bool:
    return bool(_env("PAYPAL_CLIENT_ID") and _env("PAYPAL_SECRET"))


def paypal_base() -> str:
    if _env("PAYPAL_MODE", "live").lower() == "sandbox":
        return "https://api-m.sandbox.paypal.com"
    return "https://api-m.paypal.com"


def amount_cents(chf: float) -> int:
    return int(round(float(chf) * 100))


def amount_str(chf: float) -> str:
    return f"{float(chf):.2f}"


def _http_json(method: str, url: str, headers: dict, body: dict | None = None, timeout: int = 30) -> dict:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {exc.code}: {err[:500]}") from exc


def create_stripe_session(order_id: int, total_chf: float, email: str, description: str) -> tuple[str, str, str]:
    import stripe

    stripe.api_key = _env("STRIPE_SECRET_KEY")
    session = stripe.checkout.Session.create(
        mode="payment",
        customer_email=email or None,
        payment_method_types=["card"],
        line_items=[
            {
                "price_data": {
                    "currency": "chf",
                    "product_data": {"name": description[:120] or f"Bestellung #{order_id}"},
                    "unit_amount": amount_cents(total_chf),
                },
                "quantity": 1,
            }
        ],
        metadata={"order_id": str(order_id)},
        success_url=f"{PUBLIC_URL}/checkout/fertig?provider=stripe&session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{PUBLIC_URL}/checkout/abbruch?order={order_id}",
        expires_at=int(time.time()) + 30 * 60,
    )
    pi = session.payment_intent
    if pi is not None and not isinstance(pi, str):
        pi = pi.id
    return session.url or "", session.id, str(pi or "")


def stripe_session_paid(session_id: str) -> dict:
    import stripe

    stripe.api_key = _env("STRIPE_SECRET_KEY")
    session = stripe.checkout.Session.retrieve(session_id)
    paid = session.payment_status == "paid"
    pi = session.payment_intent
    if hasattr(pi, "id"):
        pi = pi.id
    return {
        "paid": paid,
        "order_id": int((session.metadata or {}).get("order_id") or 0),
        "payment_intent": pi or "",
        "session_id": session.id,
    }


def stripe_refund(payment_intent: str, amount_chf: float | None = None) -> str:
    import stripe

    stripe.api_key = _env("STRIPE_SECRET_KEY")
    kwargs: dict = {"payment_intent": payment_intent}
    if amount_chf is not None and amount_chf > 0:
        kwargs["amount"] = amount_cents(amount_chf)
    ref = stripe.Refund.create(**kwargs)
    return ref.id


def parse_stripe_webhook(payload: bytes, sig: str) -> dict | None:
    secret = _env("STRIPE_WEBHOOK_SECRET")
    if not secret:
        return None
    import stripe

    event = stripe.Webhook.construct_event(payload, sig, secret)
    if event["type"] != "checkout.session.completed":
        return None
    session = event["data"]["object"]
    if session.get("payment_status") != "paid":
        return None
    return {
        "order_id": int((session.get("metadata") or {}).get("order_id") or 0),
        "payment_intent": session.get("payment_intent") or "",
        "session_id": session.get("id") or "",
    }


def _paypal_token() -> str:
    raw = f"{_env('PAYPAL_CLIENT_ID')}:{_env('PAYPAL_SECRET')}".encode("utf-8")
    basic = base64.b64encode(raw).decode("ascii")
    data = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode("utf-8")
    req = urllib.request.Request(
        f"{paypal_base()}/v1/oauth2/token",
        data=data,
        method="POST",
        headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))["access_token"]


def create_paypal_order(order_id: int, total_chf: float, description: str) -> tuple[str, str]:
    token = _paypal_token()
    body = {
        "intent": "CAPTURE",
        "purchase_units": [
            {
                "reference_id": str(order_id),
                "description": (description or f"Order {order_id}")[:120],
                "amount": {"currency_code": "CHF", "value": amount_str(total_chf)},
            }
        ],
        "application_context": {
            "brand_name": "SkyPanel Shop",
            "user_action": "PAY_NOW",
            "return_url": f"{PUBLIC_URL}/checkout/fertig?provider=paypal&order={order_id}",
            "cancel_url": f"{PUBLIC_URL}/checkout/abbruch?order={order_id}",
        },
    }
    data = _http_json(
        "POST",
        f"{paypal_base()}/v2/checkout/orders",
        {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        body,
    )
    approve = ""
    for link in data.get("links") or []:
        if link.get("rel") == "approve":
            approve = link.get("href") or ""
            break
    if not approve:
        raise RuntimeError("PayPal ohne Freigabe-Link")
    return approve, data["id"]


def capture_paypal_order(paypal_order_id: str) -> dict:
    token = _paypal_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    try:
        data = _http_json(
            "POST",
            f"{paypal_base()}/v2/checkout/orders/{paypal_order_id}/capture",
            headers,
            {},
        )
    except RuntimeError as exc:
        if "ORDER_ALREADY_CAPTURED" not in str(exc) and "already captured" not in str(exc).lower():
            raise
        data = _http_json(
            "GET",
            f"{paypal_base()}/v2/checkout/orders/{paypal_order_id}",
            {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
    capture_id = ""
    status = data.get("status")
    for unit in data.get("purchase_units") or []:
        for cap in (unit.get("payments") or {}).get("captures") or []:
            if cap.get("id"):
                capture_id = cap["id"]
                status = cap.get("status") or status
    ref = (data.get("purchase_units") or [{}])[0].get("reference_id")
    order_id = int(ref) if ref and str(ref).isdigit() else 0
    paid = status in ("COMPLETED", "CAPTURED")
    return {"paid": paid, "order_id": order_id, "capture_id": capture_id, "paypal_order_id": paypal_order_id}


def paypal_refund(capture_id: str, amount_chf: float | None = None) -> dict:
    token = _paypal_token()
    body: dict = {}
    if amount_chf is not None and amount_chf > 0:
        body = {
            "amount": {"value": amount_str(amount_chf), "currency_code": "CHF"},
        }
    data = _http_json(
        "POST",
        f"{paypal_base()}/v2/payments/captures/{capture_id}/refund",
        {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        body,
    )
    return {
        "id": data.get("id") or "",
        "status": data.get("status") or "",
        "amount_chf": amount_chf,
    }
