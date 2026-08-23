"""Send bilingual PDF invoices + automation mails from live shop."""
from mailer import send_customer_mail, send_invoice_mail

TO = "schmid.patrick1993@gmail.com"
SELLER = {
    "operator": "Patrick Schmid",
    "shop": "SkyPanel Store",
    "street": "Werkstrasse 12",
    "city": "8005 Zürich",
    "country": "Schweiz",
    "email": "info@a320-shop.ch",
    "url": "https://a320-shop.ch",
}

LINE = {
    "product_id": 1,
    "name": "RMP (Radio Management Panel)",
    "quantity": 1,
    "unit_price_chf": 30.0,
}


def sample(oid: int, status: str, payment_status: str) -> dict:
    return {
        "id": oid,
        "status": status,
        "created_at": "2026-08-19",
        "ship_name": "Patrick Schmid",
        "guest_email": TO,
        "customer_name": "Patrick Schmid",
        "customer_email": TO,
        "ship_street": "Werkstrasse 12",
        "ship_city": "8005 Zürich",
        "ship_country": "Schweiz",
        "shipping_chf": 9.0,
        "price_eur": 30.0,
        "payment_method": "PayPal",
        "payment_status": payment_status,
        "tracking_number": "99.00.000000.00000000",
        "product_name": "RMP (Radio Management Panel)",
        "lines": [LINE],
    }


def main() -> None:
    results = []
    orders = {
        "confirm": sample(9001, "Bestätigt", "paid"),
        "shipped": sample(9001, "Versendet", "paid"),
        "cancelled": sample(9001, "Storniert", "refunded"),
    }
    ctx_base = {
        "names": "RMP (Radio Management Panel)",
        "names_en": "RMP (Radio Management Panel)",
        "tracking": "99.00.000000.00000000",
        "seller": SELLER,
    }
    for kind, order in orders.items():
        _path, how = send_customer_mail(9001, TO, kind, order=order, **ctx_base)
        results.append(f"{kind}={how}")
    for oid, status, pay in (
        (9001, "Bestätigt", "paid"),
        (9002, "Zahlung ausstehend", "pending"),
        (9003, "Storniert", "refunded"),
    ):
        how = send_invoice_mail(TO, sample(oid, status, pay), SELLER)
        results.append(f"pdf-{oid}={how}")
    print("OK " + " ".join(results))


if __name__ == "__main__":
    main()
