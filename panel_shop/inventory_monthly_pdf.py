"""Bestands-PDF: Shop + Lager, sortiert nach Kategorien.

- Bei Produkt-/Bestands-Aenderung sofort neu erzeugen (Server).
- Zusaetzlich 1x pro Monat um 18:00 (Cron), falls nichts geaendert wurde.
- Sync auf Desktop\\a320-shop.ch\\PDF BACKUP via _sync_monthly_inventory_pdf.py
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from fpdf import FPDF

APP_DIR = Path(__file__).resolve().parent
REPORTS_DIR = APP_DIR / "monatsberichte"
LOCAL_MIRROR = APP_DIR.parent / "PDF BACKUP"
DB_CANDIDATES = (
    APP_DIR / "shop.db",
    Path("/var/www/a320-pedestal-shop/shop.db"),
)

# Reihenfolge wie im Admin / Shop
SHOP_SECTIONS = (
    ("panel", "Laser / Pedestal-Panels"),
    ("mip", "MIP-Panels"),
    ("3d", "3D-Druck (Shop)"),
    ("pcb", "Leiterplatten (Shop)"),
    ("accessory", "Zubehoer"),
)
LAGER_SECTIONS = (
    ("3d", "3D-Druck (Lager)"),
    ("mip", "MIP (Lager)"),
    ("pedestal", "Pedestal / Laser-Fronten (Lager)"),
    ("pcb", "PCB / Leiterplatten (Lager)"),
    ("led", "LED"),
    ("elektronik", "Elektronik"),
    ("schrauben", "Schrauben"),
    ("sonstiges", "Sonstiges"),
)

_refresh_lock = threading.Lock()


def _db_path() -> Path:
    for p in DB_CANDIDATES:
        if p.exists():
            return p
    return DB_CANDIDATES[0]


def _month_stamp(when: datetime | None = None) -> str:
    when = when or datetime.now(timezone.utc)
    return when.strftime("%Y-%m")


def _month_label_de(when: datetime | None = None) -> str:
    when = when or datetime.now(timezone.utc)
    months = (
        "Januar", "Februar", "Maerz", "April", "Mai", "Juni",
        "Juli", "August", "September", "Oktober", "November", "Dezember",
    )
    return f"{months[when.month - 1]} {when.year}"


def report_filename(when: datetime | None = None) -> str:
    return f"Lagerbestand_{_month_stamp(when)}.pdf"


def ensure_reports_dir() -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    return REPORTS_DIR


class InventoryPDF(FPDF):
    def header(self) -> None:
        self.set_font("Helvetica", "B", 14)
        self.cell(0, 8, "SkyPanel / a320-shop.ch - Bestandsbericht", ln=1)
        self.set_font("Helvetica", "", 9)
        self.set_text_color(90, 90, 90)
        self.cell(0, 5, getattr(self, "_subtitle", ""), ln=1)
        self.set_text_color(0, 0, 0)
        self.ln(2)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, f"Seite {self.page_no()}/{{nb}}", align="C")


def _safe(text: str, max_len: int = 60) -> str:
    raw = (text or "").replace("\n", " ").strip()
    for a, b in (
        ("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "Ae"),
        ("Ö", "Oe"), ("Ü", "Ue"), ("ß", "ss"), ("–", "-"), ("—", "-"),
        ("€", "EUR"), ("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'),
        ("…", "..."),
    ):
        raw = raw.replace(a, b)
    if len(raw) > max_len:
        return raw[: max_len - 1] + "..."
    return raw


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _norm_cat(raw: str | None, fallback: str = "sonstiges") -> str:
    return (raw or "").strip().lower() or fallback


def _fetch_rows(conn: sqlite3.Connection) -> tuple[list[dict], list[dict], dict]:
    conn.row_factory = sqlite3.Row
    pcols = _cols(conn, "products")
    if "code" in pcols:
        code_expr = "code"
    elif "sku" in pcols:
        code_expr = "sku"
    else:
        code_expr = "CAST(id AS TEXT)"
    if "price_eur" in pcols:
        price_expr = "COALESCE(price_eur, 0)"
    elif "price_chf" in pcols:
        price_expr = "COALESCE(price_chf, 0)"
    else:
        price_expr = "0"
    vis_expr = "COALESCE(visible, 1)" if "visible" in pcols else "1"

    shop = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT id, {code_expr} AS code, name,
                   COALESCE(category, 'panel') AS category,
                   COALESCE(stock, 0) AS stock,
                   {price_expr} AS price_eur,
                   {vis_expr} AS visible
            FROM products
            ORDER BY name COLLATE NOCASE
            """
        ).fetchall()
    ]

    wcols = _cols(conn, "warehouse_parts")
    link_expr = "shop_product_id" if "shop_product_id" in wcols else "NULL"
    sku_expr = "COALESCE(sku, '')" if "sku" in wcols else "''"
    lager = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT id, barcode, {sku_expr} AS sku, name,
                   COALESCE(category, 'sonstiges') AS category,
                   COALESCE(location, '') AS location,
                   COALESCE(qty, 0) AS qty,
                   COALESCE(min_qty, 0) AS min_qty,
                   {link_expr} AS shop_product_id
            FROM warehouse_parts
            ORDER BY name COLLATE NOCASE
            """
        ).fetchall()
    ]
    stats = {
        "shop_kinds": len(shop),
        "shop_pieces": sum(int(r.get("stock") or 0) for r in shop),
        "lager_kinds": len(lager),
        "lager_pieces": sum(int(r.get("qty") or 0) for r in lager),
        "lager_low": sum(
            1 for r in lager if int(r.get("qty") or 0) <= int(r.get("min_qty") or 0)
        ),
        "shop_out": sum(1 for r in shop if int(r.get("stock") or 0) <= 0),
    }
    return shop, lager, stats


def _group_by_cat(rows: list[dict], sections: tuple[tuple[str, str], ...], fallback: str) -> list[tuple[str, list[dict]]]:
    buckets: dict[str, list[dict]] = {key: [] for key, _ in sections}
    known = set(buckets)
    extras: dict[str, list[dict]] = {}
    for row in rows:
        cat = _norm_cat(row.get("category"), fallback)
        if cat in known:
            buckets[cat].append(row)
        else:
            extras.setdefault(cat, []).append(row)
    out: list[tuple[str, list[dict]]] = []
    for key, label in sections:
        if buckets[key]:
            out.append((label, buckets[key]))
    for cat, items in sorted(extras.items()):
        out.append((f"Weitere: {cat}", items))
    return out


def _table_header(pdf: InventoryPDF, cols: list[tuple[str, float]]) -> None:
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_fill_color(30, 41, 59)
    pdf.set_text_color(255, 255, 255)
    for title, width in cols:
        pdf.cell(width, 7, title, border=0, fill=True)
    pdf.ln()
    pdf.set_text_color(0, 0, 0)
    pdf.set_font("Helvetica", "", 8)


def _section_title(pdf: InventoryPDF, title: str) -> None:
    if pdf.get_y() > 250:
        pdf.add_page()
    pdf.ln(2)
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_fill_color(226, 232, 240)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(0, 7, f"  {_safe(title, 90)}", ln=1, fill=True)
    pdf.set_text_color(0, 0, 0)
    pdf.ln(1)


def build_inventory_pdf(when: datetime | None = None) -> bytes:
    when = when or datetime.now(timezone.utc)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    conn = sqlite3.connect(str(_db_path()))
    try:
        shop, lager, stats = _fetch_rows(conn)
    finally:
        conn.close()

    shop_groups = _group_by_cat(shop, SHOP_SECTIONS, "panel")
    lager_groups = _group_by_cat(lager, LAGER_SECTIONS, "sonstiges")

    pdf = InventoryPDF(format="A4", unit="mm")
    pdf._subtitle = (
        f"Monat {_month_label_de(when)}  |  Stand {generated}  |  "
        f"Shop {stats['shop_kinds']} Artikel / {stats['shop_pieces']} Stk  |  "
        f"Lager {stats['lager_kinds']} Teile / {stats['lager_pieces']} Stk"
    )
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, "Uebersicht", ln=1)
    pdf.set_font("Helvetica", "", 9)
    for line in (
        f"Shop: {stats['shop_kinds']} Artikel, {stats['shop_pieces']} Stueck (ausverkauft: {stats['shop_out']})",
        f"Lager: {stats['lager_kinds']} Teile, {stats['lager_pieces']} Stueck (unter Min: {stats['lager_low']})",
        "Sortierung: Shop und Lager nach Kategorie (3D-Druck, MIP, Pedestal, PCB, ...).",
        "Aktualisierung: sofort bei Produkt-/Bestandsaenderung, sonst 1x monatlich um 18:00.",
    ):
        pdf.cell(0, 5, _safe(line, 115), ln=1)

    # —— Shop ——
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "TEIL A - Shop-Verkaufsbestand", ln=1)
    shop_cols = [
        ("ID", 12), ("Code", 26), ("Name", 80), ("Stk", 14), ("CHF", 18), ("Sicht", 16),
    ]
    for label, rows in shop_groups:
        _section_title(pdf, label)
        _table_header(pdf, shop_cols)
        fill = False
        for row in rows:
            if pdf.get_y() > 270:
                pdf.add_page()
                _table_header(pdf, shop_cols)
            pdf.set_fill_color(*( (241, 245, 249) if fill else (255, 255, 255) ))
            stock = int(row.get("stock") or 0)
            if stock <= 0:
                pdf.set_text_color(185, 28, 28)
            values = [
                str(row.get("id") or ""),
                _safe(str(row.get("code") or ""), 12),
                _safe(str(row.get("name") or ""), 44),
                str(stock),
                f"{float(row.get('price_eur') or 0):.2f}",
                "ja" if int(row.get("visible") or 0) == 1 else "nein",
            ]
            for (_, width), val in zip(shop_cols, values):
                pdf.cell(width, 6, val, border=0, fill=True)
            pdf.ln()
            pdf.set_text_color(0, 0, 0)
            fill = not fill
        pdf.set_font("Helvetica", "I", 8)
        pdf.set_text_color(100, 100, 100)
        pdf.cell(0, 5, f"  Summe Kategorie: {sum(int(r.get('stock') or 0) for r in rows)} Stueck / {len(rows)} Artikel", ln=1)
        pdf.set_text_color(0, 0, 0)

    # —— Lager ——
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "TEIL B - Lagerbestand (Produktion / Montage)", ln=1)
    lager_cols = [
        ("Barcode", 28), ("Name", 72), ("Ort", 30), ("Stk", 14), ("Min", 12), ("Shop#", 14),
    ]
    for label, rows in lager_groups:
        _section_title(pdf, label)
        _table_header(pdf, lager_cols)
        fill = False
        for row in rows:
            if pdf.get_y() > 270:
                pdf.add_page()
                _table_header(pdf, lager_cols)
            qty = int(row.get("qty") or 0)
            min_q = int(row.get("min_qty") or 0)
            if qty <= 0:
                pdf.set_text_color(185, 28, 28)
            elif qty <= min_q:
                pdf.set_text_color(180, 83, 9)
            pdf.set_fill_color(*( (241, 245, 249) if fill else (255, 255, 255) ))
            values = [
                _safe(str(row.get("barcode") or ""), 14),
                _safe(str(row.get("name") or ""), 40),
                _safe(str(row.get("location") or ""), 15),
                str(qty),
                str(min_q),
                str(row.get("shop_product_id") or "-"),
            ]
            for (_, width), val in zip(lager_cols, values):
                pdf.cell(width, 6, val, border=0, fill=True)
            pdf.ln()
            pdf.set_text_color(0, 0, 0)
            fill = not fill
        pdf.set_font("Helvetica", "I", 8)
        pdf.set_text_color(100, 100, 100)
        pdf.cell(0, 5, f"  Summe Kategorie: {sum(int(r.get('qty') or 0) for r in rows)} Stueck / {len(rows)} Teile", ln=1)
        pdf.set_text_color(0, 0, 0)

    return bytes(pdf.output())


def write_monthly_report(when: datetime | None = None, also_local: bool = True) -> Path:
    when = when or datetime.now(timezone.utc)
    data = build_inventory_pdf(when)
    path = ensure_reports_dir() / report_filename(when)
    path.write_bytes(data)
    if also_local:
        try:
            LOCAL_MIRROR.mkdir(parents=True, exist_ok=True)
            (LOCAL_MIRROR / path.name).write_bytes(data)
        except OSError:
            pass
    try:
        import sqlite3

        from backup_queue import enqueue_inventory_backup, init_backup_queue

        db = APP_DIR / "shop.db"
        if db.exists():
            conn = sqlite3.connect(str(db), timeout=30)
            conn.row_factory = sqlite3.Row
            try:
                init_backup_queue(conn)
                enqueue_inventory_backup(conn, path)
                conn.commit()
            finally:
                conn.close()
    except Exception:
        pass
    return path


def refresh_inventory_backup(*, reason: str = "") -> Path | None:
    """Sofort aktuelle Monats-PDF neu schreiben (nach Produkt-/Bestandsaenderung)."""
    if not _refresh_lock.acquire(blocking=False):
        return None
    try:
        also_local = not Path("/var/www/a320-pedestal-shop").exists()
        path = write_monthly_report(also_local=also_local)
        return path
    except Exception:
        return None
    finally:
        _refresh_lock.release()


def list_reports() -> list[dict]:
    ensure_reports_dir()
    files = sorted(REPORTS_DIR.glob("Lagerbestand_*.pdf"), reverse=True)
    out = []
    for f in files:
        st = f.stat()
        out.append(
            {
                "name": f.name,
                "path": f,
                "size_kb": round(st.st_size / 1024, 1),
                "mtime": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime(
                    "%Y-%m-%d %H:%M UTC"
                ),
            }
        )
    return out


if __name__ == "__main__":
    also_local = not Path("/var/www/a320-pedestal-shop").exists()
    target = write_monthly_report(also_local=also_local)
    print("written", target)
    if also_local:
        print("mirror", LOCAL_MIRROR / target.name)
