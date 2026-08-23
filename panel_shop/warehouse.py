"""Montage-Teilelager mit Barcode — getrennt vom Shop-Verkaufslager."""
from __future__ import annotations

import csv
import io
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

lager_bp = Blueprint("lager", __name__, url_prefix="/admin/lager")

LAGER_TABS = [
    ("led", "LED"),
    ("3d", "3D-Druck"),
    ("mip", "MIP"),
    ("pedestal", "Pedestal"),
    ("pcb", "PCB"),
    ("elektronik", "Elektronik"),
    ("schrauben", "Schrauben"),
    ("sonstiges", "Sonstiges"),
]
LAGER_TAB_IDS = {key for key, _ in LAGER_TABS}

# Shop → Lager (exakte Shop-Namen), mit Shop-Sync
SHOP_LINKED_PARTS = [
    # Pedestal (Shop: panel)
    (1, "RMP (Radio Management Panel)", "pedestal"),
    (2, "TCAS Panel", "pedestal"),
    (3, "ACP (Audio Control Panel)", "pedestal"),
    (4, "ECAM / Switching Panel", "pedestal"),
    (5, "Cockpit Door Control Panel", "pedestal"),
    (6, "Parking Brake Panel", "pedestal"),
    (7, "Flaps Control Unit", "pedestal"),
    (8, "Speedbrake Unit", "pedestal"),
    # MIP
    (16, "Landing Gear", "mip"),
    (18, "Autobrake", "mip"),
    (17, "Illu Captain", "mip"),
    (20, "Illu First Officer", "mip"),
    (15, "Chrono", "mip"),
    # 3D-Druck
    (9, "Speedbrake Hebel (3D-Druck)", "3d"),
    (10, "Flaps Hebel (3D-Druck)", "3d"),
    (11, "Landing-Gear Hebel (3D-Druck)", "3d"),
    (12, "ECAM Knöpfe (3D-Druck)", "3d"),
    (13, "Pedestal-Knöpfe (3D-Druck)", "3d"),
    (14, "RMP-Knöpfe (3D-Druck)", "3d"),
    (24, "ACP Encoder (3D-Druck)", "3d"),
    (25, "Airbus Wetterradar-Knopf", "3d"),
    (26, "Airbus A320 Beleuchtungsknopf", "3d"),
    # PCB Leiterplatten
    (21, "RMP", "pcb"),
    (22, "ACP", "pcb"),
    (23, "TCAS Lights", "pcb"),
]
# Alias für älteren Code
LASER_SHOP_PARTS = SHOP_LINKED_PARTS

SHOP_SYNC_CATEGORIES = frozenset({"3d", "mip", "pedestal", "pcb"})
SHOP_CAT_FOR_LAGER = {
    "3d": ("3d",),
    "mip": ("mip",),
    "pedestal": ("panel",),
    "pcb": ("pcb",),
}
SHOP_CAT_TO_LAGER = {
    "panel": "pedestal",
    "3d": "3d",
    "mip": "mip",
    "pcb": "pcb",
    "accessory": "sonstiges",
}

# Bambu-Drucker: gleicher Lager-/Shop-Sync, getrennte Status+Job-Historie
BAMBU_PRINTERS = {
    "p1s": "P1S Drucker",
    "p1p": "P1P Drucker",
}


def normalize_bambu_key(raw: str | None) -> str:
    key = (raw or "p1s").strip().lower()
    return key if key in BAMBU_PRINTERS else "p1s"


def bambu_label(printer_key: str) -> str:
    return BAMBU_PRINTERS.get(normalize_bambu_key(printer_key), "Drucker")


def _ensure_bambu_printers(conn: sqlite3.Connection) -> None:
    """Multi-Drucker-Tabelle + printer_jobs.printer_key (P1S + P1P)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bambu_printers (
            printer_key TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            online INTEGER NOT NULL DEFAULT 0,
            gcode_state TEXT,
            filename TEXT,
            progress INTEGER NOT NULL DEFAULT 0,
            message TEXT,
            last_seen TEXT,
            last_job_id TEXT,
            last_booked_at TEXT,
            last_booked_detail TEXT,
            updated_at TEXT
        )
        """
    )
    now = now_utc()
    for key, label in BAMBU_PRINTERS.items():
        conn.execute(
            """
            INSERT OR IGNORE INTO bambu_printers
                (printer_key, label, online, progress, updated_at)
            VALUES (?, ?, 0, 0, ?)
            """,
            (key, label, now),
        )
        conn.execute(
            "UPDATE bambu_printers SET label = ? WHERE printer_key = ?",
            (label, key),
        )

    try:
        old = conn.execute("SELECT * FROM printer_state WHERE id = 1").fetchone()
    except sqlite3.OperationalError:
        old = None
    if old:
        conn.execute(
            """
            UPDATE bambu_printers SET
                online = ?, gcode_state = ?, filename = ?, progress = ?,
                message = ?, last_seen = ?, last_job_id = ?,
                last_booked_at = ?, last_booked_detail = ?, updated_at = ?
            WHERE printer_key = 'p1s'
              AND COALESCE(last_seen, '') = ''
            """,
            (
                int(old["online"] or 0),
                old["gcode_state"],
                old["filename"],
                int(old["progress"] or 0),
                old["message"],
                old["last_seen"],
                old["last_job_id"],
                old["last_booked_at"],
                old["last_booked_detail"],
                old["updated_at"] or now,
            ),
        )

    cols = {r[1] for r in conn.execute("PRAGMA table_info(printer_jobs)").fetchall()}
    if cols and "printer_key" not in cols:
        conn.execute(
            "ALTER TABLE printer_jobs ADD COLUMN printer_key TEXT NOT NULL DEFAULT 'p1s'"
        )
    if cols:
        conn.execute(
            "UPDATE printer_jobs SET printer_key = 'p1s' "
            "WHERE printer_key IS NULL OR trim(printer_key) = ''"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_printer_jobs_key ON printer_jobs(printer_key)"
        )


def tab_label(key: str) -> str:
    for item_key, name in LAGER_TABS:
        if item_key == key:
            return name
    return "Sonstiges"


def normalize_tab(raw: str | None) -> str:
    key = (raw or "").strip().lower().replace(" ", "")
    aliases = {
        "3d-druck": "3d",
        "3ddruck": "3d",
        "leds": "led",
        "laser": "pedestal",
        "lasergravur": "pedestal",
        "panel": "pedestal",
        "pcb": "pcb",
        "leiterplatte": "pcb",
        "leiterplatten": "pcb",
        "elektronik": "elektronik",
        "schraube": "schrauben",
        "hardware": "schrauben",
        "other": "sonstiges",
        "sonstige": "sonstiges",
    }
    key = aliases.get(key, key)
    if key in LAGER_TAB_IDS:
        return key
    return "sonstiges"

# Code-128B Strichbreiten (6 Ziffern = B S B S B S), plus Stop
_CODE128_W = [
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312",
    "132212", "221213", "221312", "231212", "112232", "122132", "122231", "113222",
    "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131",
    "311222", "321122", "321221", "312212", "322112", "322211", "212123", "212321",
    "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121",
    "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224",
    "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112",
    "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113",
    "114311", "411113", "411311", "113141", "114131", "311141", "411131", "211412",
    "211214", "211232", "2331112",
]
_START_B = 104
_STOP = 106


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _scan_token() -> str:
    val = (os.environ.get("LAGER_SCAN_TOKEN") or "").strip()
    if val:
        return val
    path = Path("/etc/a320-pedestal-shop.env")
    if not path.exists():
        return ""
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line.startswith("LAGER_SCAN_TOKEN="):
                return line.split("=", 1)[1].strip().strip("'").strip('"')
    except Exception:
        return ""
    return ""


def _request_scan_token_ok() -> bool:
    expected = _scan_token()
    if not expected:
        return False
    got = (request.headers.get("X-Lager-Token") or "").strip()
    if not got:
        got = (request.form.get("scan_token") or "").strip()
    if not got and request.is_json:
        body = request.get_json(silent=True) or {}
        got = str(body.get("token") or "").strip()
    return bool(got) and got == expected


def init_warehouse(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS warehouse_parts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            barcode TEXT NOT NULL UNIQUE,
            sku TEXT,
            name TEXT NOT NULL,
            location TEXT,
            qty INTEGER NOT NULL DEFAULT 0,
            min_qty INTEGER NOT NULL DEFAULT 1,
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS warehouse_moves (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            part_id INTEGER NOT NULL,
            barcode TEXT NOT NULL,
            delta INTEGER NOT NULL,
            qty_after INTEGER NOT NULL,
            kind TEXT NOT NULL,
            note TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (part_id) REFERENCES warehouse_parts(id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_wh_barcode ON warehouse_parts(barcode)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_wh_moves_part ON warehouse_moves(part_id, id DESC)"
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(warehouse_parts)").fetchall()}
    if "category" not in cols:
        conn.execute(
            "ALTER TABLE warehouse_parts ADD COLUMN category TEXT NOT NULL DEFAULT 'sonstiges'"
        )
    if "print_key" not in cols:
        conn.execute(
            "ALTER TABLE warehouse_parts ADD COLUMN print_key TEXT NOT NULL DEFAULT ''"
        )
    if "shop_product_id" not in cols:
        conn.execute(
            "ALTER TABLE warehouse_parts ADD COLUMN shop_product_id INTEGER"
        )
    conn.execute(
        "UPDATE warehouse_parts SET category = 'sonstiges' "
        "WHERE category IS NULL OR trim(category) = ''"
    )
    # Standard-Verknüpfung 3D-Druck → Shop-Produkt
    for print_key, product_id in (
        ("acp_encorder", 24),
        ("flaps", 10),
        ("speed_brake", 9),
    ):
        conn.execute(
            """
            UPDATE warehouse_parts
            SET shop_product_id = ?
            WHERE lower(trim(print_key)) = ?
              AND (shop_product_id IS NULL OR shop_product_id = 0)
            """,
            (product_id, print_key),
        )
    conn.execute(
        "UPDATE warehouse_parts SET min_qty = 10 "
        "WHERE category = '3d' AND (min_qty IS NULL OR min_qty < 10)"
    )
    # Alte Laser-Kategorie → Pedestal
    conn.execute(
        "UPDATE warehouse_parts SET category = 'pedestal' "
        "WHERE lower(trim(category)) = 'laser'"
    )
    ensure_shop_linked_parts(conn)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS printer_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            online INTEGER NOT NULL DEFAULT 0,
            gcode_state TEXT,
            filename TEXT,
            progress INTEGER NOT NULL DEFAULT 0,
            message TEXT,
            last_seen TEXT,
            last_job_id TEXT,
            last_booked_at TEXT,
            last_booked_detail TEXT,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        "INSERT OR IGNORE INTO printer_state (id, online, updated_at) VALUES (1, 0, ?)",
        (now_utc(),),
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS printer_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL UNIQUE,
            filename TEXT NOT NULL,
            print_key TEXT,
            qty INTEGER NOT NULL,
            part_id INTEGER,
            part_name TEXT,
            status TEXT NOT NULL,
            detail TEXT,
            created_at TEXT NOT NULL,
            printer_key TEXT NOT NULL DEFAULT 'p1s'
        )
        """
    )
    _ensure_bambu_printers(conn)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_wh_print_key ON warehouse_parts(print_key)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS laser_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            online INTEGER NOT NULL DEFAULT 0,
            gcode_state TEXT,
            filename TEXT,
            progress INTEGER NOT NULL DEFAULT 0,
            message TEXT,
            last_seen TEXT,
            last_job_id TEXT,
            last_booked_at TEXT,
            last_booked_detail TEXT,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        "INSERT OR IGNORE INTO laser_state (id, online, updated_at) VALUES (1, 0, ?)",
        (now_utc(),),
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS laser_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL UNIQUE,
            filename TEXT NOT NULL,
            print_key TEXT,
            qty INTEGER NOT NULL,
            part_id INTEGER,
            part_name TEXT,
            status TEXT NOT NULL,
            detail TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    from print_queue import init_print_queue
    from label_queue import init_label_queue
    from backup_queue import init_backup_queue

    init_print_queue(conn)
    init_label_queue(conn)
    init_backup_queue(conn)


def _get_db():
    from app import get_db

    return get_db()


def _clean_barcode(raw: str) -> str:
    return re.sub(r"\s+", "", (raw or "").strip().upper())


def _next_barcode(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT MAX(id) FROM warehouse_parts"
    ).fetchone()
    nxt = int(row[0] or 0) + 1
    while True:
        code = f"SP{nxt:06d}"
        exists = conn.execute(
            "SELECT 1 FROM warehouse_parts WHERE barcode = ?", (code,)
        ).fetchone()
        if not exists:
            return code
        nxt += 1


def create_shop_warehouse_part(
    conn: sqlite3.Connection,
    shop_id: int,
    name: str,
    shop_category: str,
    qty: int,
) -> None:
    """Lager-Teil für einen neuen Shop-Artikel anlegen (Bestand + Shop-Sync)."""
    if conn.execute(
        "SELECT id FROM warehouse_parts WHERE shop_product_id = ?", (shop_id,)
    ).fetchone():
        return
    lager_cat = SHOP_CAT_TO_LAGER.get((shop_category or "").strip().lower(), "sonstiges")
    barcode = f"LS{shop_id:06d}"
    if conn.execute(
        "SELECT 1 FROM warehouse_parts WHERE barcode = ?", (barcode,)
    ).fetchone():
        barcode = _next_barcode(conn)
    print_key = normalize_print_key(name) if lager_cat == "3d" else ""
    created = now_utc()
    conn.execute(
        """
        INSERT INTO warehouse_parts (
            barcode, sku, name, location, qty, min_qty, notes,
            category, print_key, shop_product_id, created_at, updated_at
        ) VALUES (?, ?, ?, '', ?, ?, '', ?, ?, ?, ?, ?)
        """,
        (
            barcode,
            f"SHOP-{shop_id}",
            name,
            max(0, int(qty)),
            10 if lager_cat == "3d" else 0,
            lager_cat,
            print_key,
            shop_id,
            created,
            created,
        ),
    )


def ensure_shop_linked_parts(conn: sqlite3.Connection) -> None:
    """Shop-Artikel (Laser/MIP/3D/PCB) im Lager anlegen und Shop-Bestand angleichen."""
    created = now_utc()
    for shop_id, name, category in SHOP_LINKED_PARTS:
        row = conn.execute(
            "SELECT id, qty FROM warehouse_parts WHERE shop_product_id = ?",
            (shop_id,),
        ).fetchone()
        if not row:
            # Bekannte Alt-Namen → gleiche Shop-ID übernehmen (Bestand behalten)
            alt_names = {
                9: ("Speed Brake", "Speedbrake"),
                10: ("Flaps",),
                24: ("ACP ENCORDER", "ACP Encoder"),
            }.get(shop_id, ())
            for alt in alt_names:
                row = conn.execute(
                    """
                    SELECT id, qty FROM warehouse_parts
                    WHERE lower(trim(name)) = lower(trim(?))
                      AND (shop_product_id IS NULL OR shop_product_id = 0 OR shop_product_id = ?)
                    LIMIT 1
                    """,
                    (alt, shop_id),
                ).fetchone()
                if row:
                    break
        if not row:
            row = conn.execute(
                """
                SELECT id, qty FROM warehouse_parts
                WHERE category = ? AND lower(trim(name)) = lower(trim(?))
                LIMIT 1
                """,
                (category, name),
            ).fetchone()
        if row:
            conn.execute(
                """
                UPDATE warehouse_parts
                SET name = ?, category = ?, shop_product_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (name, category, shop_id, created, row["id"]),
            )
            continue
        barcode = f"LS{shop_id:06d}"
        if conn.execute(
            "SELECT 1 FROM warehouse_parts WHERE barcode = ?", (barcode,)
        ).fetchone():
            barcode = _next_barcode(conn)
        print_key = {
            9: "speed_brake",
            10: "flaps",
            11: "landing_gear",
            12: "ecam_knoepfe",
            13: "pedestal_knoepfe",
            14: "rmp_knoepfe",
            24: "acp_encorder",
            25: "airbus_wetterradar_knoepfe",
            26: "airbus_a320_beleuchtungsknopf",
        }.get(shop_id, "")
        if category == "3d" and not print_key:
            print_key = normalize_print_key(name)
        # Bei Neu-Anlage Bestand aus Shop übernehmen (nicht 0 erzwingen)
        shop_row = conn.execute(
            "SELECT stock FROM products WHERE id = ?", (shop_id,)
        ).fetchone()
        start_qty = max(0, int(shop_row["stock"] or 0)) if shop_row else 0
        conn.execute(
            """
            INSERT INTO warehouse_parts (
                barcode, sku, name, location, qty, min_qty, notes,
                category, print_key, shop_product_id, created_at, updated_at
            ) VALUES (?, ?, ?, '', ?, ?, '', ?, ?, ?, ?, ?)
            """,
            (
                barcode,
                f"SHOP-{shop_id}",
                name,
                start_qty,
                10 if category == "3d" else 0,
                category,
                print_key,
                shop_id,
                created,
                created,
            ),
        )
    conn.commit()
    sync_all_linked_shop_stock(conn)


def ensure_laser_shop_parts(conn: sqlite3.Connection) -> None:
    ensure_shop_linked_parts(conn)


def sync_all_linked_shop_stock(conn: sqlite3.Connection) -> int:
    """Schreibt Lager-qty in products.stock fuer alle verknuepften Sync-Teile."""
    n = 0
    rows = conn.execute(
        """
        SELECT id, name, category, qty, print_key, shop_product_id
        FROM warehouse_parts
        WHERE lower(trim(category)) IN ('3d', 'mip', 'pedestal', 'pcb')
          AND shop_product_id IS NOT NULL
          AND shop_product_id > 0
        """
    ).fetchall()
    for part in rows:
        note = sync_shop_stock_from_part(conn, part, int(part["qty"] or 0))
        if note:
            n += 1
    conn.commit()
    return n


def code128_bits(data: str) -> str:
    text = "".join(ch for ch in (data or "") if 32 <= ord(ch) <= 126)
    if not text:
        text = "?"
    codes = [_START_B]
    checksum = _START_B
    for i, ch in enumerate(text, start=1):
        val = ord(ch) - 32
        codes.append(val)
        checksum += val * i
    codes.append(checksum % 103)
    codes.append(_STOP)
    bits = []
    for code in codes:
        widths = _CODE128_W[code]
        bar = True
        for w in widths:
            n = int(w)
            bits.append(("1" if bar else "0") * n)
            bar = not bar
    return "".join(bits)


def normalize_print_key(raw: str) -> str:
    s = (raw or "").strip().lower()
    # Umlaute vor ASCII-Strip (sonst «Knöpfe» → knpfe statt knoepfe)
    s = (
        s.replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
    )
    s = s.replace(" ", "_").replace("-", "_")
    s = re.sub(r"[^a-z0-9_]+", "", s)
    return re.sub(r"_+", "_", s).strip("_")


def _strip_print_extensions(base: str) -> str:
    for _ in range(4):
        nxt = re.sub(
            r"\.(stl|3mf|obj|step|stp|gcode|svg|lbrn2?|ai|dxf)$",
            "",
            base,
            flags=re.I,
        )
        if nxt == base:
            break
        base = nxt
    return base


def _parse_single_print_plate(plate: str) -> tuple[str | None, int | None]:
    """Eine Platte: «ACP ENCORDER 1+.stl» → (acp_encorder, 1)."""
    name = (plate or "").replace("\\", "/").split("/")[-1].strip()
    if not name or "..." in name or name.endswith("…"):
        return None, None
    base = _strip_print_extensions(name)
    m = re.match(r"^(?P<key>.+?)(?:_|\s+)(?P<qty>\d+)\s*\+?\s*$", base, re.I)
    if not m:
        return None, None
    key = normalize_print_key(m.group("key"))
    qty = int(m.group("qty"))
    if not key or qty < 1:
        return None, None
    return key, qty


def parse_print_filename_parts(filename: str) -> list[tuple[str, int]]:
    """Bambu Multi-Plate: «A 1+.stl + A 1+.stl + B 5+.stl» → [(a,1),(a,1),(b,5)]."""
    name = (filename or "").replace("\\", "/").split("/")[-1].strip()
    if not name:
        return []
    # Mehrere Platten werden mit « + » verkettet
    plates = (
        re.split(r"\s*\+\s*", name)
        if (" + " in name or re.search(r"\s\+\s", name))
        else [name]
    )
    out: list[tuple[str, int]] = []
    for plate in plates:
        key, qty = _parse_single_print_plate(plate)
        if key and qty:
            out.append((key, qty))
            continue
        # MQTT kürzt oft den letzten Namen («ACP ENCOR…») — gleiche Platte wie zuvor annehmen
        if (
            out
            and ("..." in plate or plate.endswith("…") or "…" in plate)
            and all(k == out[0][0] and q == out[0][1] for k, q in out)
        ):
            prefix = normalize_print_key(
                _strip_print_extensions(
                    plate.replace("...", "").replace("…", "")
                ).strip()
            )
            if prefix and out[0][0].startswith(prefix):
                out.append(out[0])
    return out


def parse_print_filename(filename: str) -> tuple[str | None, int | None]:
    """Name 20+.stl / Multi-Plate → (key, qty Summe). Mehrere Keys: (None, None)."""
    parts = parse_print_filename_parts(filename)
    if not parts:
        return None, None
    totals: dict[str, int] = {}
    for key, qty in parts:
        totals[key] = totals.get(key, 0) + qty
    if len(totals) != 1:
        return None, None
    key, qty = next(iter(totals.items()))
    return key, qty


def aggregate_print_filename(filename: str) -> dict[str, int]:
    """key → Stückzahl (Multi-Plate addiert)."""
    totals: dict[str, int] = {}
    for key, qty in parse_print_filename_parts(filename):
        totals[key] = totals.get(key, 0) + qty
    return totals


def _print_key_match_set(raw: str) -> set[str]:
    """Erlaubte Keys fuer ein Lagerteil (Druck-Key, Name, gaengige Aliase)."""
    keys: set[str] = set()
    for piece in (raw,):
        k = normalize_print_key(piece or "")
        if k:
            keys.add(k)
    # Haeufige Schreibweisen / Shop-Namen
    alias_groups = (
        {"acp_encorder", "acp_encoder", "acp_encoder_3d_druck", "acp_encorder_3d_druck"},
        {"speed_brake", "speedbrake", "speedbrake_hebel_3d_druck", "speed_brake_hebel_3d_druck"},
        {"flaps", "flaps_hebel_3d_druck", "flaps_hebel"},
        {"landing_gear", "landing_gear_hebel_3d_druck", "landinggear"},
        {"ecam_knoepfe", "ecam_knopfe", "ecam_knoepfe_3d_druck"},
        {"pedestal_knoepfe", "pedestal_knopfe", "pedestal_knoepfe_3d_druck"},
        {"rmp_knoepfe", "rmp_knopfe", "rmp_knoepfe_3d_druck"},
        {
            "airbus_wetterradar_knoepfe",
            "airbus_wetterradar_knopfe",
            "airbus_wetterradar_knpfe",  # Legacy: ö wurde früher wegstrippt
            "wetterradar_knoepfe",
            "wetterradar",
        },
        {
            "airbus_a320_beleuchtungsknopf",
            "a320_beleuchtungsknopf",
            "beleuchtungsknopf",
        },
        # Laser / Pedestal Kurzname ↔ voller Lagername
        {"rmp", "rmp_radio_management_panel"},
        {"tcas", "tcas_panel"},
        {"acp", "acp_audio_control_panel"},
        {"ecam", "ecam_switching_panel", "ecam_switching"},
        {"cockpit_door", "cockpit_door_control_panel", "cockpit_door_panel"},
        {"parking_brake", "parking_brake_panel"},
        {"flaps", "flaps_control_unit", "flaps_hebel_3d_druck", "flaps_hebel"},
        {"speedbrake", "speed_brake", "speedbrake_unit", "speedbrake_hebel_3d_druck"},
    )
    for group in alias_groups:
        if keys & group:
            keys |= group
    return keys


def _part_by_print_key(conn: sqlite3.Connection, key: str):
    """Nur Kategorie 3d — Exact-Match auf Druck-Key oder Name (inkl. Aliase).

    Stimmen STL und Lagerteil nicht ueberein → keine Buchung.
    """
    key = normalize_print_key(key)
    if not key:
        return None
    for part in conn.execute(
        "SELECT * FROM warehouse_parts WHERE lower(trim(category)) = '3d'"
    ).fetchall():
        candidates = set()
        candidates |= _print_key_match_set(part["print_key"] or "")
        candidates |= _print_key_match_set(part["name"] or "")
        if key in candidates:
            return part
    return None


def book_print_finished(
    conn: sqlite3.Connection,
    *,
    filename: str,
    job_id: str,
    printer_key: str = "p1s",
) -> dict:
    _ensure_bambu_printers(conn)
    printer_key = normalize_bambu_key(printer_key)
    label = bambu_label(printer_key)
    job_id = (job_id or "").strip()[:200]
    filename = (filename or "").strip()
    if not job_id:
        return {"ok": False, "error": "job_id fehlt"}
    if not filename:
        return {"ok": False, "error": "Dateiname fehlt"}
    # Job-IDs pro Drucker eindeutig (Serial reicht meist, Prefix zur Sicherheit)
    if not job_id.startswith(f"{printer_key}:"):
        job_id = f"{printer_key}:{job_id}"

    existing = conn.execute(
        "SELECT * FROM printer_jobs WHERE job_id = ?", (job_id,)
    ).fetchone()
    if existing:
        return {
            "ok": True,
            "duplicate": True,
            "status": existing["status"],
            "message": existing["detail"] or "Bereits verarbeitet",
            "qty": existing["qty"],
            "part_name": existing["part_name"],
            "printer_key": printer_key,
        }

    totals = aggregate_print_filename(filename)
    if not totals:
        detail = (
            f"NICHT übernommen — Dateiname «{filename}» ungültig. "
            "Erwartet: Name Stückzahl+.stl z. B. ACP ENCORDER 1+.stl "
            "(Multi-Plate: A 1+.stl + A 1+.stl). Bestand unverändert."
        )
        conn.execute(
            """
            INSERT INTO printer_jobs (
                job_id, filename, print_key, qty, part_id, part_name, status, detail,
                created_at, printer_key
            ) VALUES (?, ?, ?, ?, NULL, NULL, 'ignored', ?, ?, ?)
            """,
            (job_id, filename, "", 0, detail, now_utc(), printer_key),
        )
        touch_printer_booking(conn, printer_key, job_id, detail)
        conn.commit()
        return {"ok": False, "error": detail, "ignored": True, "printer_key": printer_key}

    booked_parts: list[dict] = []
    detail_bits: list[str] = []
    primary_key = ""
    primary_qty = 0
    primary_part = None
    primary_shop = None

    for key, qty in totals.items():
        part = _part_by_print_key(conn, key)
        if part is None:
            detail = (
                f"NICHT übernommen — Datei «{filename}» passt zu keinem 3D-Lagerteil "
                f"(gesucht: «{key}»). Bestand unverändert. "
                "Name oder Druck-Key im Lager muss exakt zur STL passen "
                "(z. B. ACP ENCORDER 20+.stl)."
            )
            conn.execute(
                """
                INSERT INTO printer_jobs (
                    job_id, filename, print_key, qty, part_id, part_name, status, detail,
                    created_at, printer_key
                ) VALUES (?, ?, ?, ?, NULL, NULL, 'unmatched', ?, ?, ?)
                """,
                (job_id, filename, key, qty, detail, now_utc(), printer_key),
            )
            touch_printer_booking(conn, printer_key, job_id, detail)
            conn.commit()
            return {
                "ok": False,
                "error": detail,
                "print_key": key,
                "qty": qty,
                "printer_key": printer_key,
            }

        part, err = apply_scan(
            conn,
            part["barcode"],
            "in",
            qty,
            f"{label} fertig · {filename}",
        )
        if err:
            conn.execute(
                """
                INSERT INTO printer_jobs (
                    job_id, filename, print_key, qty, part_id, part_name, status, detail,
                    created_at, printer_key
                ) VALUES (?, ?, ?, ?, ?, ?, 'error', ?, ?, ?)
                """,
                (
                    job_id,
                    filename,
                    key,
                    qty,
                    part["id"] if part else None,
                    part["name"] if part else None,
                    err,
                    now_utc(),
                    printer_key,
                ),
            )
            conn.commit()
            return {"ok": False, "error": err, "printer_key": printer_key}

        shop_note = ""
        shop_pid = resolve_shop_product_id(conn, part)
        if shop_pid and (part["category"] or "").strip().lower() == "3d":
            row = conn.execute(
                "SELECT name, stock FROM products WHERE id = ?", (shop_pid,)
            ).fetchone()
            if row:
                shop_note = f" · Shop «{row['name']}» = {row['stock']}"

        detail_bits.append(
            f"+{qty} → {part['name']} (jetzt {part['qty']}){shop_note}"
        )
        booked_parts.append(
            {
                "print_key": key,
                "qty": qty,
                "part_id": part["id"],
                "part_name": part["name"],
                "qty_after": part["qty"],
                "shop_product_id": shop_pid,
            }
        )
        if primary_part is None:
            primary_key = key
            primary_qty = qty
            primary_part = part
            primary_shop = shop_pid

    plate_note = ""
    n_plates = len(parse_print_filename_parts(filename))
    if n_plates > 1:
        plate_note = f" · {n_plates} Platten addiert"

    detail = f"{label}: " + " · ".join(detail_bits) + plate_note
    conn.execute(
        """
        INSERT INTO printer_jobs (
            job_id, filename, print_key, qty, part_id, part_name, status, detail,
            created_at, printer_key
        ) VALUES (?, ?, ?, ?, ?, ?, 'booked', ?, ?, ?)
        """,
        (
            job_id,
            filename,
            primary_key if len(totals) == 1 else ",".join(totals.keys()),
            sum(totals.values()),
            primary_part["id"],
            primary_part["name"]
            if len(booked_parts) == 1
            else " + ".join(p["part_name"] for p in booked_parts),
            detail,
            now_utc(),
            printer_key,
        ),
    )
    touch_printer_booking(conn, printer_key, job_id, detail)
    conn.commit()
    try:
        from inventory_monthly_pdf import refresh_inventory_backup

        refresh_inventory_backup(reason="printer_finished")
    except Exception:
        pass
    return {
        "ok": True,
        "booked": True,
        "print_key": primary_key,
        "qty": sum(totals.values()),
        "part_id": primary_part["id"],
        "part_name": primary_part["name"],
        "qty_after": primary_part["qty"],
        "shop_product_id": primary_shop,
        "parts": booked_parts,
        "message": detail,
        "printer_key": printer_key,
    }


LASER_SYNC_CATEGORIES = frozenset({"mip", "pedestal"})


def _part_by_laser_key(conn: sqlite3.Connection, key: str):
    """Nur MIP / Pedestal (Laser-Frontplatten) — Exact-Match Name/Druck-Key."""
    key = normalize_print_key(key)
    if not key:
        return None
    for part in conn.execute(
        """
        SELECT * FROM warehouse_parts
        WHERE lower(trim(category)) IN ('mip', 'pedestal')
        """
    ).fetchall():
        candidates = set()
        candidates |= _print_key_match_set(part["print_key"] or "")
        candidates |= _print_key_match_set(part["name"] or "")
        if key in candidates:
            return part
    return None


def book_laser_finished(
    conn: sqlite3.Connection,
    *,
    filename: str,
    job_id: str,
) -> dict:
    """K40 / LightBurn: SVG fertig → Wareneingang MIP/Pedestal + Shop-Sync."""
    job_id = (job_id or "").strip()[:200]
    filename = (filename or "").strip()
    if not job_id:
        return {"ok": False, "error": "job_id fehlt"}
    if not filename:
        return {"ok": False, "error": "Dateiname fehlt"}

    existing = conn.execute(
        "SELECT * FROM laser_jobs WHERE job_id = ?", (job_id,)
    ).fetchone()
    if existing:
        return {
            "ok": True,
            "duplicate": True,
            "status": existing["status"],
            "message": existing["detail"] or "Bereits verarbeitet",
            "qty": existing["qty"],
            "part_name": existing["part_name"],
        }

    key, qty = parse_print_filename(filename)
    if not key or not qty:
        detail = (
            f"NICHT übernommen — Dateiname «{filename}» ungültig. "
            "Erwartet: Name Stückzahl+.svg z. B. RMP 5+.svg. "
            "Bestand unverändert."
        )
        conn.execute(
            """
            INSERT INTO laser_jobs (
                job_id, filename, print_key, qty, part_id, part_name, status, detail, created_at
            ) VALUES (?, ?, ?, ?, NULL, NULL, 'ignored', ?, ?)
            """,
            (job_id, filename, key or "", qty or 0, detail, now_utc()),
        )
        conn.execute(
            """
            UPDATE laser_state SET
                last_job_id = ?, last_booked_at = ?, last_booked_detail = ?, updated_at = ?
            WHERE id = 1
            """,
            (job_id, now_utc(), detail, now_utc()),
        )
        conn.commit()
        return {"ok": False, "error": detail, "ignored": True}

    part = _part_by_laser_key(conn, key)
    if part is None:
        detail = (
            f"NICHT übernommen — Datei «{filename}» passt zu keinem MIP-/Pedestal-Lagerteil "
            f"(gesucht: «{key}»). Bestand unverändert. "
            "Name oder Druck-Key muss exakt zur SVG passen (z. B. RMP 5+.svg)."
        )
        conn.execute(
            """
            INSERT INTO laser_jobs (
                job_id, filename, print_key, qty, part_id, part_name, status, detail, created_at
            ) VALUES (?, ?, ?, ?, NULL, NULL, 'unmatched', ?, ?)
            """,
            (job_id, filename, key, qty, detail, now_utc()),
        )
        conn.execute(
            """
            UPDATE laser_state SET
                last_job_id = ?, last_booked_at = ?, last_booked_detail = ?, updated_at = ?
            WHERE id = 1
            """,
            (job_id, now_utc(), detail, now_utc()),
        )
        conn.commit()
        return {"ok": False, "error": detail, "print_key": key, "qty": qty}

    part, err = apply_scan(
        conn,
        part["barcode"],
        "in",
        qty,
        f"K40 fertig · {filename}",
    )
    if err:
        conn.execute(
            """
            INSERT INTO laser_jobs (
                job_id, filename, print_key, qty, part_id, part_name, status, detail, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'error', ?, ?)
            """,
            (
                job_id,
                filename,
                key,
                qty,
                part["id"] if part else None,
                part["name"] if part else None,
                err,
                now_utc(),
            ),
        )
        conn.commit()
        return {"ok": False, "error": err}

    shop_note = ""
    shop_pid = resolve_shop_product_id(conn, part)
    if shop_pid:
        row = conn.execute(
            "SELECT name, stock FROM products WHERE id = ?", (shop_pid,)
        ).fetchone()
        if row:
            shop_note = f" · Shop «{row['name']}» = {row['stock']}"

    detail = (
        f"+{qty} Stück laut SVG → {part['name']} "
        f"(jetzt {part['qty']}){shop_note}"
    )
    conn.execute(
        """
        INSERT INTO laser_jobs (
            job_id, filename, print_key, qty, part_id, part_name, status, detail, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'booked', ?, ?)
        """,
        (job_id, filename, key, qty, part["id"], part["name"], detail, now_utc()),
    )
    conn.execute(
        """
        UPDATE laser_state SET
            last_job_id = ?, last_booked_at = ?, last_booked_detail = ?,
            gcode_state = 'FINISH', progress = 100, filename = ?, updated_at = ?
        WHERE id = 1
        """,
        (job_id, now_utc(), detail, filename[:240], now_utc()),
    )
    conn.commit()
    return {
        "ok": True,
        "status": "booked",
        "qty": qty,
        "part_id": part["id"],
        "part_name": part["name"],
        "new_qty": part["qty"],
        "shop_product_id": shop_pid,
        "message": detail,
    }


def upsert_laser_state(
    conn: sqlite3.Connection,
    *,
    online: bool,
    gcode_state: str = "",
    filename: str = "",
    progress: int = 0,
    message: str = "",
) -> None:
    conn.execute(
        """
        UPDATE laser_state SET
            online = ?,
            gcode_state = ?,
            filename = ?,
            progress = ?,
            message = ?,
            last_seen = ?,
            updated_at = ?
        WHERE id = 1
        """,
        (
            1 if online else 0,
            (gcode_state or "")[:80],
            (filename or "")[:240],
            max(0, min(100, int(progress or 0))),
            (message or "")[:240],
            now_utc(),
            now_utc(),
        ),
    )
    conn.commit()


def get_laser_state(conn: sqlite3.Connection):
    return conn.execute("SELECT * FROM laser_state WHERE id = 1").fetchone()


def laser_is_online(state) -> bool:
    if not state or not state["online"]:
        return False
    seen = state["last_seen"] or ""
    try:
        from datetime import datetime as _dt

        ts = _dt.strptime(seen.replace(" UTC", "").strip(), "%Y-%m-%d %H:%M:%S")
        return (_dt.utcnow() - ts).total_seconds() < 90
    except Exception:
        return True


def laser_is_busy(state) -> bool:
    st = (state["gcode_state"] or "").upper() if state else ""
    return st in ("RUNNING", "BUSY", "ENGRAVE", "GRAVUR", "PRINT")


def upsert_printer_state(
    conn: sqlite3.Connection,
    *,
    online: bool,
    gcode_state: str = "",
    filename: str = "",
    progress: int = 0,
    message: str = "",
    printer_key: str = "p1s",
) -> None:
    _ensure_bambu_printers(conn)
    key = normalize_bambu_key(printer_key)
    conn.execute(
        """
        UPDATE bambu_printers SET
            online = ?,
            gcode_state = ?,
            filename = ?,
            progress = ?,
            message = ?,
            last_seen = ?,
            updated_at = ?
        WHERE printer_key = ?
        """,
        (
            1 if online else 0,
            (gcode_state or "")[:80],
            (filename or "")[:240],
            max(0, min(100, int(progress or 0))),
            (message or "")[:240],
            now_utc(),
            now_utc(),
            key,
        ),
    )
    # P1S Spiegel in alter Tabelle (Kompatibilität)
    if key == "p1s":
        try:
            conn.execute(
                """
                UPDATE printer_state SET
                    online = ?, gcode_state = ?, filename = ?, progress = ?,
                    message = ?, last_seen = ?, updated_at = ?
                WHERE id = 1
                """,
                (
                    1 if online else 0,
                    (gcode_state or "")[:80],
                    (filename or "")[:240],
                    max(0, min(100, int(progress or 0))),
                    (message or "")[:240],
                    now_utc(),
                    now_utc(),
                ),
            )
        except sqlite3.OperationalError:
            pass
    conn.commit()


def get_printer_state(conn: sqlite3.Connection, printer_key: str = "p1s"):
    _ensure_bambu_printers(conn)
    key = normalize_bambu_key(printer_key)
    return conn.execute(
        "SELECT * FROM bambu_printers WHERE printer_key = ?", (key,)
    ).fetchone()


def touch_printer_booking(
    conn: sqlite3.Connection,
    printer_key: str,
    job_id: str,
    detail: str,
) -> None:
    key = normalize_bambu_key(printer_key)
    conn.execute(
        """
        UPDATE bambu_printers SET
            last_job_id = ?, last_booked_at = ?, last_booked_detail = ?, updated_at = ?
        WHERE printer_key = ?
        """,
        (job_id, now_utc(), detail, now_utc(), key),
    )
    if key == "p1s":
        try:
            conn.execute(
                """
                UPDATE printer_state SET
                    last_job_id = ?, last_booked_at = ?, last_booked_detail = ?, updated_at = ?
                WHERE id = 1
                """,
                (job_id, now_utc(), detail, now_utc()),
            )
        except sqlite3.OperationalError:
            pass


def printer_is_online(state, max_age_sec: int = 300) -> bool:
    if not state or not int(state["online"] or 0):
        return False
    seen = (state["last_seen"] or "").strip()
    if not seen:
        return False
    try:
        # "YYYY-MM-DD HH:MM:SS UTC"
        raw = seen.replace(" UTC", "").strip()
        dt = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - dt).total_seconds()
        return age <= max_age_sec
    except Exception:
        return False


def printer_is_busy(state) -> bool:
    if not state:
        return False
    st = (state["gcode_state"] or "").strip().upper()
    return st in {"RUNNING", "PREPARE", "SLICING", "PAUSE", "PAUSED", "HEAT", "HEATING"}


def barcode_svg(data: str, height: int = 56, module: float = 1.6) -> str:
    bits = code128_bits(data)
    width = max(1, len(bits)) * module
    quiet = 10
    total_w = width + quiet * 2
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w:.0f}" height="{height + 22}" '
        f'viewBox="0 0 {total_w:.1f} {height + 22}" preserveAspectRatio="xMidYMid meet" '
        f'style="max-width:100%;height:auto;display:block;">'
    ]
    parts.append(f'<rect width="100%" height="100%" fill="#fff"/>')
    x = quiet
    i = 0
    while i < len(bits):
        if bits[i] == "0":
            x += module
            i += 1
            continue
        run = 0
        while i < len(bits) and bits[i] == "1":
            run += 1
            i += 1
        parts.append(
            f'<rect x="{x:.2f}" y="4" width="{run * module:.2f}" height="{height}" fill="#111"/>'
        )
        x += run * module
    label = (
        data.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    parts.append(
        f'<text x="{total_w / 2:.1f}" y="{height + 18}" text-anchor="middle" '
        f'font-family="ui-monospace, Consolas, monospace" font-size="12" fill="#111">{label}</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def _part_by_barcode(conn: sqlite3.Connection, barcode: str):
    return conn.execute(
        "SELECT * FROM warehouse_parts WHERE barcode = ?", (barcode,)
    ).fetchone()


def _part_by_id(conn: sqlite3.Connection, part_id: int):
    return conn.execute(
        "SELECT * FROM warehouse_parts WHERE id = ?", (part_id,)
    ).fetchone()


def _log_move(
    conn: sqlite3.Connection,
    part_id: int,
    barcode: str,
    delta: int,
    qty_after: int,
    kind: str,
    note: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO warehouse_moves (
            part_id, barcode, delta, qty_after, kind, note, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (part_id, barcode, delta, qty_after, kind, note or "", now_utc()),
    )


def apply_scan(conn: sqlite3.Connection, barcode: str, kind: str, qty: int, note: str = ""):
    barcode = _clean_barcode(barcode)
    if not barcode:
        return None, "Kein Barcode."
    if qty < 1:
        return None, "Menge muss mindestens 1 sein."
    if kind not in ("in", "out"):
        return None, "Ungültiger Scan-Modus."
    part = _part_by_barcode(conn, barcode)
    if part is None:
        return None, "unknown"
    current = int(part["qty"] or 0)
    delta = qty if kind == "in" else -qty
    new_qty = current + delta
    if new_qty < 0:
        return part, f"Nicht genug auf Lager ({current} Stück) für «{part['name']}»."
    conn.execute(
        "UPDATE warehouse_parts SET qty = ?, updated_at = ? WHERE id = ?",
        (new_qty, now_utc(), part["id"]),
    )
    _log_move(conn, int(part["id"]), barcode, delta, new_qty, kind, note)
    if (part["category"] or "").strip().lower() in SHOP_SYNC_CATEGORIES:
        sync_shop_stock_from_part(conn, part, new_qty)
    conn.commit()
    try:
        from inventory_monthly_pdf import refresh_inventory_backup

        refresh_inventory_backup(reason="lager_scan")
    except Exception:
        pass
    part = _part_by_id(conn, int(part["id"]))
    return part, None


@lager_bp.before_request
def _lager_admin_only():
    token_ok_endpoints = (
        "lager.scan",
        "lager.create_part",
        "lager.printer_heartbeat",
        "lager.printer_finished",
        "lager.laser_heartbeat",
        "lager.laser_finished",
        "lager.doc_print_poll",
        "lager.doc_print_ack",
        "lager.doc_print_pdf",
        "lager.label_print_poll",
        "lager.label_print_ack",
        "lager.label_print_text",
        "lager.label_print_pdf",
        "lager.doc_backup_poll",
        "lager.doc_backup_ack",
        "lager.doc_backup_pdf",
        "lager.api_parts",
        "lager.api_status",
    )
    if request.endpoint in token_ok_endpoints and _request_scan_token_ok():
        return None
    if request.endpoint == "lager.scanner_token" and request.method == "POST":
        return None
    if not session.get("admin_ok"):
        return redirect(url_for("admin_login", next=request.path))
    return None


@lager_bp.app_context_processor
def _lager_template_helpers():
    return {"barcode_svg": barcode_svg, "lager_tabs": LAGER_TABS, "tab_label": tab_label}


@lager_bp.route("/")
def dashboard():
    q = (request.args.get("q") or "").strip().lower()
    raw_tab = (request.args.get("tab") or "all").strip().lower()
    tab = "all" if raw_tab in ("", "all") else normalize_tab(raw_tab)
    with _get_db() as conn:
        parts = conn.execute(
            "SELECT * FROM warehouse_parts ORDER BY name COLLATE NOCASE"
        ).fetchall()
        kinds = conn.execute(
            "SELECT COUNT(*) AS n FROM warehouse_parts"
        ).fetchone()["n"]
        pieces = conn.execute(
            "SELECT COALESCE(SUM(qty), 0) AS n FROM warehouse_parts"
        ).fetchone()["n"]
        low = conn.execute(
            """
            SELECT * FROM warehouse_parts
            WHERE qty <= 0
            ORDER BY name COLLATE NOCASE
            """
        ).fetchall()
        reprint = conn.execute(
            """
            SELECT * FROM warehouse_parts
            WHERE category = '3d'
              AND qty <= CASE WHEN min_qty > 1 THEN min_qty ELSE 10 END
            ORDER BY qty ASC, name COLLATE NOCASE
            """
        ).fetchall()
        counts = {
            row["category"]: row["n"]
            for row in conn.execute(
                "SELECT category, COUNT(*) AS n FROM warehouse_parts GROUP BY category"
            ).fetchall()
        }
        printer = get_printer_state(conn, "p1s")
        printer_online = printer_is_online(printer)
        printer_busy = printer_online and printer_is_busy(printer)
        printer_p1p = get_printer_state(conn, "p1p")
        printer_p1p_online = printer_is_online(printer_p1p)
        printer_p1p_busy = printer_p1p_online and printer_is_busy(printer_p1p)
    if tab != "all":
        parts = [p for p in parts if (p["category"] or "sonstiges") == tab]
        low = [p for p in low if (p["category"] or "sonstiges") == tab]
    if q:
        parts = [
            p
            for p in parts
            if q in (p["name"] or "").lower()
            or q in (p["barcode"] or "").lower()
        ]
    grouped: list[tuple[str, list]] = []
    if tab == "all":
        buckets: dict[str, list] = {key: [] for key, _ in LAGER_TABS}
        for part in parts:
            cat = part["category"] or "sonstiges"
            if cat not in buckets:
                cat = "sonstiges"
            buckets[cat].append(part)
        grouped = [(label, buckets[key]) for key, label in LAGER_TABS if buckets[key]]
    elif parts:
        grouped = [(tab_label(tab), parts)]
    return render_template(
        "lager.html",
        parts=parts,
        grouped_parts=grouped,
        kinds=kinds,
        pieces=pieces,
        low=low,
        search_q=request.args.get("q") or "",
        active_tab=tab,
        tab_counts=counts,
        printer=printer,
        printer_online=printer_online,
        printer_busy=printer_busy,
        printer_p1p=printer_p1p,
        printer_p1p_online=printer_p1p_online,
        printer_p1p_busy=printer_p1p_busy,
        reprint=reprint,
    )


@lager_bp.route("/waren")
def waren():
    mode = (request.args.get("mode") or "out").strip().lower()
    if mode not in ("in", "out"):
        mode = "out"
    with _get_db() as conn:
        last_moves = conn.execute(
            """
            SELECT m.*, p.name AS part_name, p.category AS part_tab
            FROM warehouse_moves m
            JOIN warehouse_parts p ON p.id = m.part_id
            ORDER BY m.id DESC
            LIMIT 20
            """
        ).fetchall()
    return render_template(
        "lager_waren.html",
        scan_mode=mode,
        unknown_barcode=(request.args.get("unknown") or "").strip().upper(),
        last_moves=last_moves,
    )


@lager_bp.route("/scan", methods=["POST"])
def scan():
    payload = request.get_json(silent=True) if request.is_json else None
    if payload:
        barcode = _clean_barcode(str(payload.get("barcode") or ""))
        kind = str(payload.get("mode") or "out").strip().lower()
        qty = payload.get("qty", 1)
    else:
        barcode = _clean_barcode(request.form.get("barcode") or "")
        kind = (request.form.get("mode") or "out").strip().lower()
        qty = request.form.get("qty", type=int) or 1
    try:
        qty = int(qty)
    except (TypeError, ValueError):
        qty = 1
    if qty < 1:
        qty = 1
    if qty > 99999:
        qty = 99999
    wants_json = bool(payload) or "application/json" in (request.headers.get("Accept") or "")
    with _get_db() as conn:
        part, err = apply_scan(conn, barcode, kind, qty, "")
    if wants_json:
        if err == "unknown":
            return {"ok": False, "error": "unknown", "barcode": barcode}, 404
        if err:
            return {"ok": False, "error": err}, 400
        return {
            "ok": True,
            "id": part["id"],
            "name": part["name"],
            "barcode": part["barcode"],
            "qty": part["qty"],
            "kind": kind,
            "delta": qty if kind == "in" else -qty,
            "booked": qty,
        }
    if err == "unknown":
        flash(
            f"Neuer Barcode {barcode}: Name und Startbestand einmal eingeben, dann speichern. "
            "Ab dann reicht scannen — jedes Scannen = 1 Stück.",
            "error",
        )
        return redirect(url_for("lager.waren", mode=kind, unknown=barcode))
    if err:
        flash(err, "error")
    else:
        verb = "Eingang" if kind == "in" else "Ausgang"
        flash(
            f"{verb} {qty}× {part['name']} → {part['qty']} Stück",
            "success",
        )
    return redirect(url_for("lager.waren", mode=kind))


@lager_bp.route("/station")
def station():
    mode = (request.args.get("mode") or "out").strip().lower()
    if mode not in ("in", "out"):
        mode = "out"
    return render_template("lager_station.html", scan_mode=mode)


@lager_bp.route("/scanner-token", methods=["GET", "POST"])
def scanner_token():
    if request.method == "POST":
        payload = request.get_json(silent=True) if request.is_json else None
        if payload:
            password = str(payload.get("password") or "")
        else:
            password = request.form.get("password") or ""
        expected = (os.environ.get("ADMIN_PASSWORD") or "skypanel").strip()
        if password != expected:
            return {"ok": False, "error": "Falsches Passwort."}, 401
    token = _scan_token()
    if not token:
        return {"ok": False, "error": "Kein Scanner-Token auf dem Server."}, 503
    return {
        "ok": True,
        "token": token,
        "scan_url": "https://a320-shop.ch/admin/lager/scan",
        "parts_url": "https://a320-shop.ch/admin/lager/api/parts",
        "status_url": "https://a320-shop.ch/admin/lager/api/status",
        "shop_url": "https://a320-shop.ch",
    }


@lager_bp.route("/api/parts")
def api_parts():
    """Lagerliste für Raspi-Station (Token)."""
    q = (request.args.get("q") or "").strip().lower()
    with _get_db() as conn:
        rows = conn.execute(
            """
            SELECT id, barcode, name, category, qty, min_qty, print_key, shop_product_id
            FROM warehouse_parts
            ORDER BY name COLLATE NOCASE
            """
        ).fetchall()
    parts = []
    for r in rows:
        d = dict(r)
        if q:
            blob = f"{d.get('name')} {d.get('barcode')} {d.get('print_key')}".lower()
            if q not in blob:
                continue
        parts.append(d)
    return {"ok": True, "parts": parts, "count": len(parts)}


@lager_bp.route("/api/status")
def api_status():
    """Drucker + kritische Lagerteile für Raspi-Dashboard (Token)."""
    with _get_db() as conn:
        _ensure_bambu_printers(conn)
        printers = []
        for key in BAMBU_PRINTERS:
            st = get_printer_state(conn, key)
            d = dict(st) if st else {}
            printers.append(
                {
                    "key": key,
                    "label": bambu_label(key),
                    "online": bool(printer_is_online(st) if st else False),
                    "busy": bool(printer_is_busy(st) if st else False),
                    "gcode_state": d.get("gcode_state") or "",
                    "filename": d.get("filename") or "",
                    "progress": int(d.get("progress") or 0),
                    "last_seen": d.get("last_seen") or "",
                    "last_booked_detail": d.get("last_booked_detail") or "",
                }
            )
        laser_info = None
        try:
            laser_row = get_laser_state(conn)
        except Exception:
            laser_row = None
        if laser_row:
            ld = dict(laser_row)
            laser_info = {
                "online": bool(ld.get("online")),
                "gcode_state": ld.get("gcode_state") or "",
                "filename": ld.get("filename") or "",
                "last_seen": ld.get("last_seen") or "",
            }
        low = conn.execute(
            """
            SELECT id, barcode, name, qty, min_qty, category
            FROM warehouse_parts
            WHERE qty <= min_qty
            ORDER BY qty ASC, name COLLATE NOCASE
            LIMIT 40
            """
        ).fetchall()
        label_counts = {}
        try:
            from label_queue import count_label_by_status

            label_counts = count_label_by_status(conn)
        except Exception:
            label_counts = {}
    return {
        "ok": True,
        "printers": printers,
        "laser": laser_info,
        "low_stock": [dict(r) for r in low],
        "labels": label_counts,
    }


@lager_bp.route("/teil", methods=["POST"])
def create_part():
    payload = request.get_json(silent=True) if request.is_json else None
    if payload:
        name = str(payload.get("name") or "").strip()
        barcode = _clean_barcode(str(payload.get("barcode") or ""))
        try:
            qty = int(payload.get("qty") or 0)
        except (TypeError, ValueError):
            qty = 0
        category = normalize_tab(str(payload.get("category") or ""))
        print_key = normalize_print_key(str(payload.get("print_key") or name))
        wants_json = True
    else:
        name = (request.form.get("name") or "").strip()
        barcode = _clean_barcode(request.form.get("barcode") or "")
        qty = request.form.get("qty", type=int)
        category = normalize_tab(request.form.get("category"))
        print_key = normalize_print_key(request.form.get("print_key") or name)
        wants_json = "application/json" in (request.headers.get("Accept") or "")
    next_page = ""
    if not payload:
        next_page = (request.form.get("next") or "").strip().lower()
    if not name:
        if wants_json:
            return {"ok": False, "error": "Bitte einen Namen eingeben."}, 400
        flash("Bitte einen Namen eingeben (nur beim ersten Mal).", "error")
        if next_page == "waren":
            return redirect(url_for("lager.waren", mode="in", unknown=barcode))
        return redirect(url_for("lager.dashboard", unknown=barcode, tab=category))
    if qty is None or qty < 0:
        qty = 0
    if not print_key:
        print_key = normalize_print_key(name)
    created = now_utc()
    with _get_db() as conn:
        if not barcode:
            barcode = _next_barcode(conn)
        if _part_by_barcode(conn, barcode):
            if wants_json:
                return {"ok": False, "error": f"Barcode {barcode} gibt es schon — Wareneingang scannen."}, 400
            flash(f"Barcode {barcode} ist schon gespeichert — einfach scannen.", "error")
            if next_page == "waren":
                return redirect(url_for("lager.waren", mode="in"))
            return redirect(url_for("lager.dashboard", tab=category))
        cur = conn.execute(
            """
            INSERT INTO warehouse_parts (
                barcode, sku, name, location, qty, min_qty, notes, category, print_key, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (barcode, "", name, "", qty, 0, "", category, print_key, created, created),
        )
        part_id = cur.lastrowid
        if qty:
            _log_move(conn, part_id, barcode, qty, qty, "create", "Angelegt")
        conn.commit()
    if wants_json or payload:
        return {
            "ok": True,
            "id": part_id,
            "barcode": barcode,
            "name": name,
            "qty": qty,
            "category": category,
            "message": f"Angelegt: {name} · {barcode} · {qty} Stück",
        }
    flash(f"Gespeichert in «{tab_label(category)}». {name} · {barcode}.", "success")
    return redirect(url_for("lager.labels", id=part_id))



def resolve_shop_product_id(conn: sqlite3.Connection, part) -> int | None:
    """Shop-Sync fuer 3D-, MIP- und Pedestal-Lagerteile."""
    if part is None:
        return None
    cat = (part["category"] or "").strip().lower()
    if cat not in SHOP_SYNC_CATEGORIES:
        return None
    try:
        pid = int(part["shop_product_id"] or 0)
        if pid:
            return pid
    except (TypeError, ValueError, KeyError):
        pass
    shop_cats = SHOP_CAT_FOR_LAGER.get(cat) or ()
    if not shop_cats:
        return None
    key = normalize_print_key((part["print_key"] or "") or (part["name"] or ""))
    if not key:
        return None
    placeholders = ",".join("?" * len(shop_cats))
    for row in conn.execute(
        f"SELECT id, name FROM products WHERE category IN ({placeholders})",
        shop_cats,
    ).fetchall():
        if normalize_print_key(row["name"] or "") == key:
            return int(row["id"])
    # Pedestal: aeltere Shop-Artikel ohne category = panel
    if cat == "pedestal":
        for row in conn.execute(
            "SELECT id, name FROM products WHERE category IS NULL OR trim(category) = '' OR category = 'panel'"
        ).fetchall():
            if normalize_print_key(row["name"] or "") == key:
                return int(row["id"])
    return None


def sync_shop_stock_delta(conn: sqlite3.Connection, part, delta: int) -> str:
    """Wareneingang/-ausgang: Shop-Bestand um delta aendern (3D/MIP/Pedestal)."""
    shop_pid = resolve_shop_product_id(conn, part)
    if not shop_pid or not delta:
        return ""
    conn.execute(
        "UPDATE products SET stock = MAX(0, stock + ?) WHERE id = ?",
        (int(delta), shop_pid),
    )
    conn.execute(
        """
        UPDATE warehouse_parts
        SET shop_product_id = ?
        WHERE id = ? AND (shop_product_id IS NULL OR shop_product_id = 0)
        """,
        (shop_pid, part["id"]),
    )
    row = conn.execute(
        "SELECT name, stock FROM products WHERE id = ?", (shop_pid,)
    ).fetchone()
    if not row:
        return ""
    try:
        from automation import maybe_alert_low_stock

        maybe_alert_low_stock(conn, [int(shop_pid)])
    except Exception:
        pass
    return f" · Shop «{row['name']}» jetzt {row['stock']}"


def sync_shop_stock_from_part(conn: sqlite3.Connection, part, new_qty: int) -> str:
    """Manuelle Korrektur: Shop-Bestand = Lagerbestand (3D/MIP/Pedestal)."""
    shop_pid = resolve_shop_product_id(conn, part)
    if not shop_pid:
        return ""
    conn.execute(
        "UPDATE products SET stock = ? WHERE id = ?",
        (max(0, int(new_qty)), shop_pid),
    )
    try:
        part_id = int(part["id"])
    except (TypeError, ValueError, KeyError):
        part_id = 0
    if part_id:
        conn.execute(
            """
            UPDATE warehouse_parts
            SET shop_product_id = ?
            WHERE id = ? AND (shop_product_id IS NULL OR shop_product_id = 0)
            """,
            (shop_pid, part_id),
        )
    row = conn.execute(
        "SELECT name, stock FROM products WHERE id = ?", (shop_pid,)
    ).fetchone()
    if not row:
        return ""
    try:
        from automation import maybe_alert_low_stock

        maybe_alert_low_stock(conn, [int(shop_pid)])
    except Exception:
        pass
    return f" · Shop «{row['name']}» = {row['stock']}"


@lager_bp.route("/teil/<int:part_id>/bestand", methods=["POST"])
def set_qty(part_id: int):
    qty = request.form.get("qty", type=int)
    tab = (request.form.get("tab") or "all").strip() or "all"
    if qty is None or qty < 0:
        flash("Bestand muss 0 oder höher sein.", "error")
        return redirect(url_for("lager.dashboard", tab=tab))
    with _get_db() as conn:
        part = _part_by_id(conn, part_id)
        if part is None:
            flash("Teil nicht gefunden.", "error")
            return redirect(url_for("lager.dashboard", tab=tab))
        old = int(part["qty"] or 0)
        shop_note = ""
        if qty != old:
            delta = qty - old
            conn.execute(
                "UPDATE warehouse_parts SET qty = ?, updated_at = ? WHERE id = ?",
                (qty, now_utc(), part_id),
            )
            _log_move(
                conn,
                part_id,
                part["barcode"],
                delta,
                qty,
                "adjust",
                "Manuell in Liste gesetzt",
            )
        # Immer Shop angleichen (auch wenn Lager schon stimmt)
        if (part["category"] or "").strip().lower() in SHOP_SYNC_CATEGORIES:
            shop_note = sync_shop_stock_from_part(conn, part, qty)
        conn.commit()
    try:
        from inventory_monthly_pdf import refresh_inventory_backup

        refresh_inventory_backup(reason="lager_set_qty")
    except Exception:
        pass
    if qty == old and not shop_note:
        return redirect(url_for("lager.dashboard", tab=tab))
    flash(f"«{part['name']}»: Bestand {old} → {qty}{shop_note}", "success")
    return redirect(url_for("lager.dashboard", tab=tab))


@lager_bp.route("/teil/<int:part_id>", methods=["GET", "POST"])
def part_detail(part_id: int):
    with _get_db() as conn:
        part = _part_by_id(conn, part_id)
        if part is None:
            flash("Teil nicht gefunden.", "error")
            return redirect(url_for("lager.dashboard"))
        if request.method == "POST":
            name = (request.form.get("name") or "").strip()
            barcode = _clean_barcode(request.form.get("barcode") or "")
            category = normalize_tab(request.form.get("category"))
            print_key = normalize_print_key(request.form.get("print_key") or name)
            adjust = request.form.get("adjust_qty", type=int)
            if not name or not barcode:
                flash("Name und Barcode-Nummer sind Pflicht.", "error")
                return redirect(url_for("lager.part_detail", part_id=part_id))
            other = _part_by_barcode(conn, barcode)
            if other and int(other["id"]) != part_id:
                flash("Diese Nummer gehört schon zu einem anderen Teil.", "error")
                return redirect(url_for("lager.part_detail", part_id=part_id))
            conn.execute(
                """
                UPDATE warehouse_parts SET
                    barcode = ?, name = ?, category = ?, print_key = ?, updated_at = ?
                WHERE id = ?
                """,
                (barcode, name, category, print_key, now_utc(), part_id),
            )
            shop_note = ""
            if adjust is not None and adjust != int(part["qty"]):
                if adjust < 0:
                    flash("Bestand darf nicht negativ sein.", "error")
                    conn.rollback()
                    return redirect(url_for("lager.part_detail", part_id=part_id))
                delta = adjust - int(part["qty"])
                conn.execute(
                    "UPDATE warehouse_parts SET qty = ?, updated_at = ? WHERE id = ?",
                    (adjust, now_utc(), part_id),
                )
                _log_move(conn, part_id, barcode, delta, adjust, "adjust", "Manuell gesetzt")
                synced = {
                    "id": part_id,
                    "name": name,
                    "category": category,
                    "print_key": print_key,
                    "shop_product_id": part["shop_product_id"]
                    if "shop_product_id" in part.keys()
                    else None,
                }
                shop_note = sync_shop_stock_from_part(conn, synced, adjust)
            conn.commit()
            flash(f"Teil gespeichert{shop_note}.", "success")
            return redirect(url_for("lager.part_detail", part_id=part_id))
        moves = conn.execute(
            """
            SELECT * FROM warehouse_moves
            WHERE part_id = ?
            ORDER BY id DESC
            LIMIT 80
            """,
            (part_id,),
        ).fetchall()
    return render_template(
        "lager_teil.html",
        part=part,
        moves=moves,
        label_svg=barcode_svg(part["barcode"]),
    )


def _delete_part_ids(conn: sqlite3.Connection, ids: list[int]) -> int:
    n = 0
    for part_id in ids:
        part = _part_by_id(conn, part_id)
        if part is None:
            continue
        conn.execute("DELETE FROM warehouse_moves WHERE part_id = ?", (part_id,))
        conn.execute("DELETE FROM warehouse_parts WHERE id = ?", (part_id,))
        n += 1
    if n:
        conn.commit()
    return n


@lager_bp.route("/teil/<int:part_id>/loeschen", methods=["POST"])
def delete_part(part_id: int):
    with _get_db() as conn:
        part = _part_by_id(conn, part_id)
        if part is None:
            flash("Teil nicht gefunden.", "error")
            return redirect(url_for("lager.dashboard"))
        _delete_part_ids(conn, [part_id])
    flash(f"«{part['name']}» aus dem Lager Bestand gelöscht.", "success")
    return redirect(url_for("lager.dashboard"))


@lager_bp.route("/loeschen", methods=["POST"])
def delete_parts():
    ids = request.form.getlist("id", type=int)
    tab = (request.form.get("tab") or "all").strip() or "all"
    if not ids:
        flash("Bitte mindestens ein Teil ankreuzen.", "error")
        return redirect(url_for("lager.dashboard", tab=tab))
    with _get_db() as conn:
        n = _delete_part_ids(conn, ids)
    flash(f"{n} Teil(e) aus dem Lager Bestand gelöscht.", "success")
    return redirect(url_for("lager.dashboard", tab=tab))


@lager_bp.route("/historie")
def history():
    q = (request.args.get("q") or "").strip()
    with _get_db() as conn:
        sql = """
            SELECT m.*, p.name AS part_name
            FROM warehouse_moves m
            JOIN warehouse_parts p ON p.id = m.part_id
        """
        params: list = []
        if q:
            sql += " WHERE p.name LIKE ? OR m.barcode LIKE ? OR p.sku LIKE ?"
            like = f"%{q}%"
            params.extend([like, like, like])
        sql += " ORDER BY m.id DESC LIMIT 400"
        moves = conn.execute(sql, params).fetchall()
    return render_template("lager_historie.html", moves=moves, search_q=q)


@lager_bp.route("/etiketten")
def labels():
    ids = request.args.getlist("id", type=int)
    tab = (request.args.get("tab") or "").strip().lower()
    with _get_db() as conn:
        if ids:
            placeholders = ",".join("?" * len(ids))
            parts = conn.execute(
                f"SELECT * FROM warehouse_parts WHERE id IN ({placeholders}) ORDER BY name COLLATE NOCASE",
                ids,
            ).fetchall()
        elif tab and tab != "all":
            tab = normalize_tab(tab)
            parts = conn.execute(
                "SELECT * FROM warehouse_parts WHERE category = ? ORDER BY name COLLATE NOCASE",
                (tab,),
            ).fetchall()
        else:
            parts = conn.execute(
                "SELECT * FROM warehouse_parts ORDER BY name COLLATE NOCASE"
            ).fetchall()
    labels = [
        {
            "part": p,
            "svg": barcode_svg(p["barcode"], height=56, module=1.15),
        }
        for p in parts
    ]
    return render_template("lager_etiketten.html", labels=labels)


@lager_bp.route("/etikett/<int:part_id>")
def label_one(part_id: int):
    return redirect(url_for("lager.labels", id=part_id))


@lager_bp.route("/export.csv")
def export_csv():
    with _get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM warehouse_parts ORDER BY name COLLATE NOCASE"
        ).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["id", "barcode", "name", "category", "qty", "updated_at"])
    for row in rows:
        writer.writerow(
            [
                row["id"],
                row["barcode"],
                row["name"],
                row["category"] or "sonstiges",
                row["qty"],
                row["updated_at"] or "",
            ]
        )
    data = buf.getvalue().encode("utf-8-sig")
    return Response(
        data,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename=montage-lager.csv",
        },
    )


def _backfill_print_keys(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        "SELECT id, name, print_key FROM warehouse_parts WHERE print_key IS NULL OR trim(print_key) = ''"
    ).fetchall()
    for row in rows:
        key = normalize_print_key(row["name"] or "")
        if key:
            conn.execute(
                "UPDATE warehouse_parts SET print_key = ? WHERE id = ?",
                (key, row["id"]),
            )
    if rows:
        conn.commit()


@lager_bp.route("/drucker")
@lager_bp.route("/drucker/<printer_key>")
def printer_page(printer_key: str = "p1s"):
    printer_key = normalize_bambu_key(printer_key)
    with _get_db() as conn:
        _backfill_print_keys(conn)
        _ensure_bambu_printers(conn)
        state = get_printer_state(conn, printer_key)
        jobs = conn.execute(
            """
            SELECT * FROM printer_jobs
            WHERE printer_key = ?
            ORDER BY id DESC
            LIMIT 30
            """,
            (printer_key,),
        ).fetchall()
    return render_template(
        "lager_drucker.html",
        printer=state,
        printer_key=printer_key,
        printer_label=bambu_label(printer_key),
        printer_online=printer_is_online(state),
        printer_busy=printer_is_online(state) and printer_is_busy(state),
        jobs=jobs,
        bambu_printers=BAMBU_PRINTERS,
    )


@lager_bp.route("/printer/heartbeat", methods=["POST"])
@lager_bp.route("/printer/<printer_key>/heartbeat", methods=["POST"])
def printer_heartbeat(printer_key: str = "p1s"):
    payload = request.get_json(silent=True) or {}
    printer_key = normalize_bambu_key(payload.get("printer_key") or printer_key)
    try:
        progress = int(payload.get("progress") or 0)
    except (TypeError, ValueError):
        progress = 0
    with _get_db() as conn:
        upsert_printer_state(
            conn,
            online=bool(payload.get("online", True)),
            gcode_state=str(payload.get("gcode_state") or ""),
            filename=str(payload.get("filename") or ""),
            progress=progress,
            message=str(payload.get("message") or ""),
            printer_key=printer_key,
        )
        state = get_printer_state(conn, printer_key)
    return {
        "ok": True,
        "printer_key": printer_key,
        "online": bool(state["online"]),
        "gcode_state": state["gcode_state"],
        "last_seen": state["last_seen"],
    }


@lager_bp.route("/printer/finished", methods=["POST"])
@lager_bp.route("/printer/<printer_key>/finished", methods=["POST"])
def printer_finished(printer_key: str = "p1s"):
    payload = request.get_json(silent=True) or {}
    printer_key = normalize_bambu_key(payload.get("printer_key") or printer_key)
    filename = str(payload.get("filename") or "").strip()
    job_id = str(payload.get("job_id") or "").strip()
    if not job_id:
        job_id = f"auto-{normalize_print_key(filename)}-{now_utc()}"
    with _get_db() as conn:
        _backfill_print_keys(conn)
        result = book_print_finished(
            conn, filename=filename, job_id=job_id, printer_key=printer_key
        )
        upsert_printer_state(
            conn,
            online=True,
            gcode_state="FINISH",
            filename=filename,
            progress=100,
            message=result.get("message") or result.get("error") or "",
            printer_key=printer_key,
        )
    code = 200 if result.get("ok") or result.get("ignored") or result.get("duplicate") else 400
    if result.get("ok") is False and not result.get("ignored"):
        code = 400
    return result, code


@lager_bp.route("/printer/test-book", methods=["POST"])
@lager_bp.route("/printer/<printer_key>/test-book", methods=["POST"])
def printer_test_book(printer_key: str = "p1s"):
    """Admin-only: simulate a finished print from a filename."""
    printer_key = normalize_bambu_key(
        request.form.get("printer_key") or printer_key
    )
    filename = (request.form.get("filename") or "").strip()
    if not filename:
        flash("Dateiname angeben, z. B. ACP ENCORDER 1+.stl", "error")
        return redirect(url_for("lager.printer_page", printer_key=printer_key))
    job_id = f"test-{normalize_print_key(filename)}-{now_utc().replace(' ', '-')}"
    with _get_db() as conn:
        _backfill_print_keys(conn)
        result = book_print_finished(
            conn, filename=filename, job_id=job_id, printer_key=printer_key
        )
    if result.get("ok"):
        flash(result.get("message") or "Gebucht.", "success")
    else:
        flash(result.get("error") or "Buchung fehlgeschlagen.", "error")
    return redirect(url_for("lager.printer_page", printer_key=printer_key))


@lager_bp.route("/laser")
def laser_page():
    with _get_db() as conn:
        _backfill_print_keys(conn)
        state = get_laser_state(conn)
        jobs = conn.execute(
            """
            SELECT * FROM laser_jobs
            ORDER BY id DESC
            LIMIT 30
            """
        ).fetchall()
    return render_template(
        "lager_laser.html",
        laser=state,
        laser_online=laser_is_online(state),
        laser_busy=laser_is_online(state) and laser_is_busy(state),
        jobs=jobs,
    )


@lager_bp.route("/laser/heartbeat", methods=["POST"])
def laser_heartbeat():
    payload = request.get_json(silent=True) or {}
    try:
        progress = int(payload.get("progress") or 0)
    except (TypeError, ValueError):
        progress = 0
    with _get_db() as conn:
        upsert_laser_state(
            conn,
            online=bool(payload.get("online", True)),
            gcode_state=str(payload.get("gcode_state") or ""),
            filename=str(payload.get("filename") or ""),
            progress=progress,
            message=str(payload.get("message") or ""),
        )
        state = get_laser_state(conn)
    return {
        "ok": True,
        "online": bool(state["online"]),
        "gcode_state": state["gcode_state"],
        "last_seen": state["last_seen"],
    }


@lager_bp.route("/laser/finished", methods=["POST"])
def laser_finished():
    payload = request.get_json(silent=True) or {}
    filename = str(payload.get("filename") or "").strip()
    job_id = str(payload.get("job_id") or "").strip()
    if not job_id:
        job_id = f"laser-{normalize_print_key(filename)}-{now_utc()}"
    with _get_db() as conn:
        _backfill_print_keys(conn)
        result = book_laser_finished(conn, filename=filename, job_id=job_id)
        upsert_laser_state(
            conn,
            online=True,
            gcode_state="FINISH",
            filename=filename,
            progress=100,
            message=result.get("message") or result.get("error") or "",
        )
    code = 200 if result.get("ok") or result.get("ignored") or result.get("duplicate") else 400
    if result.get("ok") is False and not result.get("ignored"):
        code = 400
    return result, code


@lager_bp.route("/laser/test-book", methods=["POST"])
def laser_test_book():
    filename = (request.form.get("filename") or "").strip()
    if not filename:
        flash("Dateiname angeben, z. B. RMP 5+.svg", "error")
        return redirect(url_for("lager.laser_page"))
    job_id = f"laser-test-{normalize_print_key(filename)}-{now_utc().replace(' ', '-')}"
    with _get_db() as conn:
        _backfill_print_keys(conn)
        result = book_laser_finished(conn, filename=filename, job_id=job_id)
    if result.get("ok"):
        flash(result.get("message") or "Gebucht.", "success")
    else:
        flash(result.get("error") or "Buchung fehlgeschlagen.", "error")
    return redirect(url_for("lager.laser_page"))


@lager_bp.route("/doc-print")
def doc_print_page():
    """Warteschlange Canon / Lieferschein + Rechnung."""
    from delivery_note import order_number as fmt_order_number
    from print_queue import count_by_status, list_recent_jobs

    with _get_db() as conn:
        raw = list_recent_jobs(conn, 50)
        counts = count_by_status(conn)
    jobs = []
    for r in raw:
        d = dict(r)
        d["order_number"] = fmt_order_number(int(r["order_id"]))
        jobs.append(d)
    return render_template(
        "admin_brother_print.html",
        jobs=jobs,
        counts=counts,
        pending=int(counts.get("pending") or 0)
        + int(counts.get("printing") or 0),
    )


@lager_bp.route("/doc-print/poll", methods=["GET", "POST"])
def doc_print_poll():
    from print_queue import claim_pending_jobs

    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        try:
            limit = int(payload.get("limit") or request.args.get("limit") or 4)
        except (TypeError, ValueError):
            limit = 4
    else:
        try:
            limit = int(request.args.get("limit") or 4)
        except (TypeError, ValueError):
            limit = 4
    with _get_db() as conn:
        rows = claim_pending_jobs(conn, limit=limit)
        conn.commit()
        jobs = []
        for r in rows:
            from delivery_note import order_number as fmt_order_number

            oid = int(r["order_id"])
            jobs.append(
                {
                    "id": int(r["id"]),
                    "order_id": oid,
                    "doc_type": r["doc_type"],
                    "order_number": fmt_order_number(oid),
                    "ship_name": r["ship_name"] or "",
                    "pdf_url": f"/admin/lager/doc-print/{int(r['id'])}/pdf",
                }
            )
    return {"ok": True, "jobs": jobs}


@lager_bp.route("/doc-print/ack", methods=["POST"])
def doc_print_ack():
    from print_queue import ack_job

    payload = request.get_json(silent=True) or {}
    try:
        job_id = int(payload.get("job_id") or 0)
    except (TypeError, ValueError):
        job_id = 0
    ok = bool(payload.get("ok", True))
    error = str(payload.get("error") or "")
    if not job_id:
        return {"ok": False, "error": "job_id fehlt"}, 400
    with _get_db() as conn:
        found = ack_job(conn, job_id, ok=ok, error=error)
        conn.commit()
    if not found:
        return {"ok": False, "error": "Job nicht gefunden"}, 404
    return {"ok": True, "job_id": job_id, "status": "done" if ok else "failed"}


@lager_bp.route("/doc-print/<int:job_id>/pdf")
def doc_print_pdf(job_id: int):
    from print_queue import get_job

    with _get_db() as conn:
        job = get_job(conn, job_id)
    if job is None:
        return {"ok": False, "error": "Job nicht gefunden"}, 404
    from app import LEGAL, get_order
    from delivery_note import build_delivery_note_pdf
    from invoice_pdf import build_invoice_pdf, invoice_kind

    order = get_order(int(job["order_id"]))
    if order is None:
        return {"ok": False, "error": "Bestellung fehlt"}, 404
    doc_type = job["doc_type"]
    if doc_type == "lieferschein":
        data = build_delivery_note_pdf(order, LEGAL)
        fname = f"Lieferschein_{order.get('order_number') or job_id}.pdf"
    else:
        data = build_invoice_pdf(order, LEGAL, invoice_kind(order))
        fname = f"Rechnung_{order.get('order_number') or job_id}.pdf"
    return Response(
        data,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{fname}"'},
    )


@lager_bp.route("/doc-print/<int:job_id>/retry", methods=["POST"])
def doc_print_retry(job_id: int):
    from print_queue import requeue_job

    with _get_db() as conn:
        ok = requeue_job(conn, job_id)
        conn.commit()
    if ok:
        flash(f"Job #{job_id} erneut in die Warteschlange.", "success")
    else:
        flash("Job nicht gefunden.", "error")
    return redirect(url_for("lager.doc_print_page"))


@lager_bp.route("/doc-print/enqueue/<int:order_id>", methods=["POST"])
def doc_print_enqueue(order_id: int):
    from print_queue import enqueue_order_docs

    with _get_db() as conn:
        ids = enqueue_order_docs(conn, order_id)
        conn.commit()
    flash(
        f"Druckjobs für Bestellung #{order_id}: {', '.join(str(i) for i in ids)}",
        "success",
    )
    next_url = (request.form.get("next") or "").strip()
    if next_url.startswith("/"):
        return redirect(next_url)
    return redirect(url_for("lager.doc_print_page"))


@lager_bp.route("/doc-backup/poll", methods=["GET", "POST"])
def doc_backup_poll():
    """Raspi/PC holt ausstehende Backup-PDFs (pro Client eigene Ack-Liste)."""
    from backup_queue import pending_for_client

    client_id = "default"
    limit = 20
    if request.is_json:
        body = request.get_json(silent=True) or {}
        client_id = str(body.get("client_id") or client_id)
        try:
            limit = int(body.get("limit") or 20)
        except (TypeError, ValueError):
            limit = 20
    else:
        client_id = (request.args.get("client_id") or client_id).strip() or "default"
        try:
            limit = int(request.args.get("limit") or 20)
        except (TypeError, ValueError):
            limit = 20
    with _get_db() as conn:
        rows = pending_for_client(conn, client_id, limit=limit)
        jobs = [
            {
                "id": int(r["id"]),
                "kind": r["kind"],
                "filename": r["filename"],
                "order_id": r["order_id"],
                "created_at": r["created_at"],
                "pdf_url": f"/admin/lager/doc-backup/{int(r['id'])}/pdf",
            }
            for r in rows
        ]
    return {"ok": True, "jobs": jobs, "client_id": client_id}


@lager_bp.route("/doc-backup/ack", methods=["POST"])
def doc_backup_ack():
    from backup_queue import ack_backup

    body = request.get_json(silent=True) or {}
    try:
        job_id = int(body.get("job_id") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "job_id fehlt"}, 400
    client_id = str(body.get("client_id") or "default")
    with _get_db() as conn:
        ok = ack_backup(conn, job_id, client_id)
        conn.commit()
    if not ok:
        return {"ok": False, "error": "Job nicht gefunden"}, 404
    return {"ok": True}


@lager_bp.route("/doc-backup/<int:job_id>/pdf")
def doc_backup_pdf(job_id: int):
    """PDF aus Queue-Blob (kein Dauer-Archiv auf dem Server)."""
    from backup_queue import get_backup_job, get_job_pdf_bytes
    from flask import Response

    with _get_db() as conn:
        job = get_backup_job(conn, job_id)
        if job is None:
            return "nicht gefunden", 404
        data = get_job_pdf_bytes(conn, job_id)
        filename = job["filename"] or f"backup_{job_id}.pdf"
    if not data:
        return "bereits vom Server geloescht (nur noch auf Raspi/PC)", 410
    return Response(
        data,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@lager_bp.route("/label-print")
def label_print_page():
    from label_queue import count_label_by_status, list_recent_label_jobs

    with _get_db() as conn:
        counts = count_label_by_status(conn)
        jobs = list_recent_label_jobs(conn, 40)
    pending = (
        int(counts.get("pending") or 0)
        + int(counts.get("printing") or 0)
        + int(counts.get("waiting_printer") or 0)
    )
    return render_template(
        "admin_label_print.html",
        jobs=jobs,
        counts=counts,
        pending=pending,
    )


@lager_bp.route("/label-print/poll", methods=["GET", "POST"])
def label_print_poll():
    from label_queue import claim_pending_label_jobs

    limit = 4
    if request.is_json:
        body = request.get_json(silent=True) or {}
        try:
            limit = int(body.get("limit") or 4)
        except (TypeError, ValueError):
            limit = 4
    with _get_db() as conn:
        rows = claim_pending_label_jobs(conn, limit)
        conn.commit()
        jobs = []
        for r in rows:
            jobs.append(
                {
                    "id": int(r["id"]),
                    "order_id": int(r["order_id"]),
                    "tracking_number": r["tracking_number"] or "",
                    "ship_name": r["ship_name"] or "",
                    "status": "printing",
                    "text_url": f"/admin/lager/label-print/{int(r['id'])}/text",
                    "pdf_url": f"/admin/lager/label-print/{int(r['id'])}/pdf",
                }
            )
    return {"ok": True, "jobs": jobs}


@lager_bp.route("/label-print/<int:job_id>/pdf")
def label_print_pdf(job_id: int):
    from label_queue import get_label_job
    from shipping import _order_shipping_row, _resolve_destination
    from shipping_label_pdf import build_shipping_label_pdf

    with _get_db() as conn:
        job = get_label_job(conn, job_id)
        if job is None:
            return "nicht gefunden", 404
        oid = int(job["order_id"])
        row = _order_shipping_row(conn, oid)
        if row is None:
            return "Bestellung nicht gefunden", 404
        dest = _resolve_destination(row)
        tracking = (job["tracking_number"] or row["tracking_number"] or "").strip()
    pdf = build_shipping_label_pdf(tracking, dest)
    return (
        pdf,
        200,
        {
            "Content-Type": "application/pdf",
            "Content-Disposition": (
                f'inline; filename="etikett-{oid}.pdf"'
            ),
        },
    )


@lager_bp.route("/label-print/ack", methods=["POST"])
def label_print_ack():
    from label_queue import ack_label_job

    payload = request.get_json(silent=True) or {}
    try:
        job_id = int(payload.get("job_id") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "job_id fehlt"}, 400
    ok = bool(payload.get("ok", True))
    waiting = bool(payload.get("waiting_printer"))
    error = str(payload.get("error") or "")
    with _get_db() as conn:
        found = ack_label_job(
            conn, job_id, ok=ok, error=error, waiting_printer=waiting
        )
        conn.commit()
    if not found:
        return {"ok": False, "error": "Job nicht gefunden"}, 404
    return {"ok": True}


@lager_bp.route("/label-print/<int:job_id>/text")
def label_print_text(job_id: int):
    from label_queue import get_label_job

    with _get_db() as conn:
        job = get_label_job(conn, job_id)
    if job is None:
        return "nicht gefunden", 404
    text = job["label_text"] or ""
    return (
        text,
        200,
        {
            "Content-Type": "text/plain; charset=utf-8",
            "Content-Disposition": (
                f'inline; filename="etikett-{job["order_id"]}.txt"'
            ),
        },
    )


@lager_bp.route("/label-print/<int:job_id>/retry", methods=["POST"])
def label_print_retry(job_id: int):
    from label_queue import requeue_label_job

    with _get_db() as conn:
        ok = requeue_label_job(conn, job_id)
        conn.commit()
    if ok:
        flash(f"Etikett-Job #{job_id} erneut in die Warteschlange.", "success")
    else:
        flash("Job nicht gefunden.", "error")
    return redirect(url_for("lager.label_print_page"))


@lager_bp.route("/label-print/enqueue/<int:order_id>", methods=["POST"])
def label_print_enqueue(order_id: int):
    from label_queue import enqueue_label_for_packed

    with _get_db() as conn:
        result = enqueue_label_for_packed(conn, order_id, reason="admin_manuell")
        conn.commit()
    if result.get("ok"):
        flash(
            f"Versandetikett #{order_id} → Job {result.get('job_id')} "
            f"(Tracking {result.get('tracking')})",
            "success",
        )
    else:
        flash(result.get("error") or "Fehler", "error")
    next_url = (request.form.get("next") or "").strip()
    if next_url.startswith("/"):
        return redirect(next_url)
    return redirect(url_for("lager.label_print_page"))


@lager_bp.route("/monatsberichte")
def monthly_reports():
    """Liste der monatlichen Bestands-PDFs (Shop + Lager)."""
    from inventory_monthly_pdf import list_reports, write_monthly_report

    if request.args.get("regen") == "1":
        path = write_monthly_report(also_local=False)
        flash(f"Bestandsbericht aktualisiert: {path.name}", "success")
        return redirect(url_for("lager.monthly_reports"))
    reports = list_reports()
    return render_template("admin_monatsberichte.html", reports=reports)


@lager_bp.route("/monatsberichte/<path:filename>")
def monthly_report_download(filename: str):
    """Download: wenn Datei auf Server schon weg, on-the-fly neu erzeugen."""
    from flask import Response
    from inventory_monthly_pdf import (
        REPORTS_DIR,
        build_inventory_pdf,
        ensure_reports_dir,
        report_filename,
    )

    name = Path(filename).name
    if not name.startswith("Lagerbestand_") or not name.endswith(".pdf"):
        flash("Ungültige Datei.", "error")
        return redirect(url_for("lager.monthly_reports"))
    ensure_reports_dir()
    path = REPORTS_DIR / name
    if path.is_file():
        data = path.read_bytes()
    else:
        # Server speichert keine Archive — frisch aus DB erzeugen
        data = build_inventory_pdf()
        # Kein Dauer-Schreiben; nur Backup-Queue ueber write_monthly_report wenn regen
    return Response(
        data,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
