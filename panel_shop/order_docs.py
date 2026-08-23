"""Persistierte Lieferscheine & Rechnungen mit Kundenname (Admin-Archiv)."""
from __future__ import annotations

import re
from pathlib import Path

from delivery_note import order_number

APP_DIR = Path(__file__).resolve().parent
DOCS_DIR = APP_DIR / "order_docs"


def ensure_docs_dir() -> Path:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    return DOCS_DIR


def slug_customer_name(name: str | None) -> str:
    raw = (name or "").strip() or "Kunde"
    cleaned = re.sub(r"[^\w\-äöüÄÖÜéèàêôûçÇ ]+", "", raw, flags=re.UNICODE)
    cleaned = re.sub(r"\s+", "_", cleaned.strip())
    cleaned = cleaned.strip("._-") or "Kunde"
    return cleaned[:60]


def customer_display_name(order: dict) -> str:
    return (
        (order.get("ship_name") or "").strip()
        or (order.get("customer_name") or "").strip()
        or "Kunde"
    )


def order_ref(order: dict) -> str:
    oid = int(order.get("id") or 0)
    return (order.get("order_number") or "").strip() or order_number(oid)


def invoice_doc_label(kind: str | None) -> str:
    return {
        "credit": "Stornorechnung",
        "proforma": "Proforma",
        "invoice": "Rechnung",
    }.get(kind or "invoice", "Rechnung")


def named_pdf_filename(doc_label: str, order: dict) -> str:
    """z. B. Rechnung_Max_Mustermann_K000042_A000123.pdf"""
    from delivery_note import customer_number

    name = slug_customer_name(customer_display_name(order))
    label = re.sub(r"[^\w\-]+", "_", (doc_label or "Dokument").strip()) or "Dokument"
    knr = customer_number(order.get("customer_id"))
    return f"{label}_{name}_{knr}_{order_ref(order)}.pdf"


def docs_for_customer(customer_id: int, seller: dict, get_order_fn) -> list[dict]:
    """Virtuelle Dokumentliste aus Bestellungen — keine Server-PDF-Dateien noetig."""
    from delivery_note import customer_number
    from invoice_pdf import invoice_kind

    cid = int(customer_id)
    knr = customer_number(cid)
    rows: list[dict] = []
    # get_order_fn unused; orders kommen ueber refresh_customer_documents
    return rows


def virtual_docs_from_orders(orders: list, seller: dict) -> list[dict]:
    """Lieferschein + Rechnung pro Auftrag (on-the-fly, ohne Server-Archiv)."""
    from invoice_pdf import invoice_kind
    import time

    rows: list[dict] = []
    for order in orders:
        o = dict(order)
        oid = int(o.get("id") or 0)
        if not oid:
            continue
        created = o.get("created_at") or ""
        try:
            # grobe mtime aus created_at
            mtime = time.time()
        except Exception:
            mtime = time.time()
        ls_name = named_pdf_filename("Lieferschein", o)
        rows.append(
            {
                "filename": ls_name,
                "kind": "lieferschein",
                "size": 0,
                "mtime": mtime,
                "path": None,
                "order_id": oid,
            }
        )
        re_label = invoice_doc_label(invoice_kind(o))
        re_name = named_pdf_filename(re_label, o)
        rows.append(
            {
                "filename": re_name,
                "kind": "rechnung",
                "size": 0,
                "mtime": mtime,
                "path": None,
                "order_id": oid,
            }
        )
    return rows


def refresh_customer_documents(customer_id: int, orders: list, seller: dict) -> list[dict]:
    """Dokumente auflisten + Backup-Queue fuettern (Server speichert nicht dauerhaft)."""
    for order in orders:
        try:
            save_order_documents(dict(order), seller)
        except Exception:
            continue
    return virtual_docs_from_orders(orders, seller)


def build_pdf_bytes_for_filename(filename: str, seller: dict, get_order_fn) -> bytes | None:
    """PDF on-the-fly aus Dateiname (…_A000123.pdf) erzeugen."""
    from delivery_note import build_delivery_note_pdf
    from invoice_pdf import build_invoice_pdf, invoice_kind

    name = Path(filename or "").name
    m = re.search(r"_A(\d{6})\.pdf$", name, flags=re.IGNORECASE)
    if not m:
        return None
    oid = int(m.group(1))
    order = get_order_fn(oid) if get_order_fn else None
    if not order:
        return None
    order = dict(order)
    lower = name.lower()
    if lower.startswith("lieferschein_"):
        return build_delivery_note_pdf(order, seller)
    if lower.startswith(("rechnung_", "proforma_", "stornorechnung_")):
        return build_invoice_pdf(order, seller, invoice_kind(order))
    return None


def save_order_documents(order: dict, seller: dict) -> dict[str, Path]:
    """Erzeugt und speichert Lieferschein + Rechnung mit Kundennamen."""
    from delivery_note import build_delivery_note_pdf
    from invoice_pdf import build_invoice_pdf, invoice_kind

    ensure_docs_dir()
    saved: dict[str, Path] = {}
    oid = int(order.get("id") or 0)
    if not oid:
        return saved

    ls_name = named_pdf_filename("Lieferschein", order)
    ls_path = DOCS_DIR / ls_name
    ls_bytes = build_delivery_note_pdf(order, seller)
    try:
        ls_path.write_bytes(ls_bytes)
        saved["lieferschein"] = ls_path
    except OSError:
        # Fallback wenn order_docs nicht beschreibbar (Rechte)
        import tempfile

        tmp = Path(tempfile.gettempdir()) / ls_name
        tmp.write_bytes(ls_bytes)
        saved["lieferschein"] = tmp

    kind = invoice_kind(order)
    re_label = invoice_doc_label(kind)
    re_name = named_pdf_filename(re_label, order)
    re_path = DOCS_DIR / re_name
    re_bytes = build_invoice_pdf(order, seller, kind)
    try:
        re_path.write_bytes(re_bytes)
        saved["rechnung"] = re_path
    except OSError:
        import tempfile

        tmp = Path(tempfile.gettempdir()) / re_name
        tmp.write_bytes(re_bytes)
        saved["rechnung"] = tmp

    ref = order_ref(order)
    knr = ""
    try:
        from delivery_note import customer_number

        knr = customer_number(order.get("customer_id"))
    except Exception:
        knr = ""
    pattern = f"*_{knr}_{ref}.pdf" if knr else f"*_{ref}.pdf"
    for path in DOCS_DIR.glob(pattern if knr else f"*_{ref}.pdf"):
        if path in saved.values():
            continue
        fname = path.name
        if fname.startswith("Lieferschein_") or fname.startswith(
            ("Rechnung_", "Proforma_", "Stornorechnung_")
        ):
            try:
                path.unlink()
            except OSError:
                pass
    # Alte Dateien ohne Kundennummer (Legacy) für dieselbe Auftragsnr. entfernen
    for path in DOCS_DIR.glob(f"*_{ref}.pdf"):
        if path in saved.values():
            continue
        if f"_{knr}_" in path.name:
            continue
        if path.name.startswith(("Lieferschein_", "Rechnung_", "Proforma_", "Stornorechnung_")):
            try:
                path.unlink()
            except OSError:
                pass
    _enqueue_docs_backup(oid, saved)
    return saved


def _enqueue_docs_backup(order_id: int, saved: dict[str, Path]) -> None:
    """Sofort in Backup-Queue (Raspi + PC holen die PDFs ab)."""
    if not saved or not order_id:
        return
    try:
        import sqlite3

        from backup_queue import enqueue_order_backup, init_backup_queue

        db = APP_DIR / "shop.db"
        if not db.exists():
            return
        conn = sqlite3.connect(str(db), timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            init_backup_queue(conn)
            enqueue_order_backup(conn, order_id, saved)
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def list_order_documents() -> list[dict]:
    ensure_docs_dir()
    rows: list[dict] = []
    for path in sorted(DOCS_DIR.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True):
        kind = "sonstiges"
        lower = path.name.lower()
        if lower.startswith("lieferschein_"):
            kind = "lieferschein"
        elif lower.startswith("rechnung_") or lower.startswith("proforma_") or lower.startswith(
            "stornorechnung_"
        ):
            kind = "rechnung"
        rows.append(
            {
                "filename": path.name,
                "kind": kind,
                "size": path.stat().st_size,
                "mtime": path.stat().st_mtime,
                "path": path,
            }
        )
    return rows


def resolve_doc(filename: str) -> Path | None:
    name = Path(filename or "").name
    if not name or name != Path(name).name or ".." in name:
        return None
    if not name.lower().endswith(".pdf"):
        return None
    path = (DOCS_DIR / name).resolve()
    try:
        path.relative_to(DOCS_DIR.resolve())
    except ValueError:
        return None
    return path if path.is_file() else None


# Namen die app.py erwartet
list_order_documents = list_order_documents
refresh_customer_documents = refresh_customer_documents
