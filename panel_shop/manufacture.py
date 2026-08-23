"""Herstellung-Seite: Infotext + Bildergalerien (Shop + Admin)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_INTRO_DE = (
    "Bei SkyPanel entsteht jedes Teil in der Schweiz — vom Laser am Pedestal "
    "über den 3D-Druck bis zur Leiterplatte.\n\n"
    "K40-Laser: Acryl und Overlay für Pedestal-Panels.\n"
    "Bambu Lab P1S: Encoder, Hebel und Knöpfe in 3D-Druck.\n"
    "Elektronik: RMP-, ACP- und TCAS-Leiterplatten, geprüft und vorbereitet.\n\n"
    "Hier siehst du Einblicke in die Fertigung — frische Fotos aus dem Alltag."
)

DEFAULT_INTRO_EN = (
    "At SkyPanel every part is made in Switzerland — from pedestal laser work "
    "to 3D printing and PCBs.\n\n"
    "K40 laser: acrylic and overlays for pedestal panels.\n"
    "Bambu Lab P1S: encoders, levers and knobs in 3D print.\n"
    "Electronics: RMP, ACP and TCAS boards, checked and prepared.\n\n"
    "Here you get a look behind the scenes — photos from the workshop."
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def init_manufacture(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS manufacture_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            title_de TEXT NOT NULL DEFAULT 'Herstellung',
            title_en TEXT NOT NULL DEFAULT 'Manufacturing',
            intro_de TEXT NOT NULL DEFAULT '',
            intro_en TEXT NOT NULL DEFAULT '',
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS manufacture_galleries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title_de TEXT NOT NULL,
            title_en TEXT NOT NULL DEFAULT '',
            description_de TEXT NOT NULL DEFAULT '',
            description_en TEXT NOT NULL DEFAULT '',
            sort_order INTEGER NOT NULL DEFAULT 0,
            visible INTEGER NOT NULL DEFAULT 1,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS manufacture_images (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gallery_id INTEGER NOT NULL,
            filename TEXT NOT NULL,
            caption_de TEXT NOT NULL DEFAULT '',
            caption_en TEXT NOT NULL DEFAULT '',
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT,
            FOREIGN KEY (gallery_id) REFERENCES manufacture_galleries(id)
        );
        """
    )
    row = conn.execute("SELECT id FROM manufacture_settings WHERE id = 1").fetchone()
    if row is None:
        conn.execute(
            """
            INSERT INTO manufacture_settings (id, title_de, title_en, intro_de, intro_en, updated_at)
            VALUES (1, 'Herstellung', 'Manufacturing', ?, ?, ?)
            """,
            (DEFAULT_INTRO_DE, DEFAULT_INTRO_EN, utc_now()),
        )


def get_settings(conn: sqlite3.Connection) -> dict:
    init_manufacture(conn)
    row = conn.execute("SELECT * FROM manufacture_settings WHERE id = 1").fetchone()
    return dict(row) if row else {}


def save_settings(
    conn: sqlite3.Connection,
    title_de: str,
    title_en: str,
    intro_de: str,
    intro_en: str,
) -> None:
    init_manufacture(conn)
    conn.execute(
        """
        UPDATE manufacture_settings
        SET title_de=?, title_en=?, intro_de=?, intro_en=?, updated_at=?
        WHERE id=1
        """,
        (title_de.strip() or "Herstellung", title_en.strip() or "Manufacturing", intro_de, intro_en, utc_now()),
    )


def list_galleries(conn: sqlite3.Connection, visible_only: bool = False) -> list[dict]:
    init_manufacture(conn)
    sql = "SELECT * FROM manufacture_galleries"
    if visible_only:
        sql += " WHERE COALESCE(visible, 1) = 1"
    sql += " ORDER BY sort_order, id"
    galleries = [dict(r) for r in conn.execute(sql).fetchall()]
    for g in galleries:
        g["images"] = list_images(conn, int(g["id"]))
    return galleries


def list_images(conn: sqlite3.Connection, gallery_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT * FROM manufacture_images
        WHERE gallery_id = ?
        ORDER BY sort_order, id
        """,
        (gallery_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def create_gallery(
    conn: sqlite3.Connection,
    title_de: str,
    title_en: str = "",
    description_de: str = "",
    description_en: str = "",
) -> int:
    init_manufacture(conn)
    max_sort = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM manufacture_galleries"
    ).fetchone()[0]
    cur = conn.execute(
        """
        INSERT INTO manufacture_galleries
            (title_de, title_en, description_de, description_en, sort_order, visible, created_at)
        VALUES (?, ?, ?, ?, ?, 1, ?)
        """,
        (
            title_de.strip() or "Galerie",
            title_en.strip(),
            description_de.strip(),
            description_en.strip(),
            int(max_sort) + 10,
            utc_now(),
        ),
    )
    return int(cur.lastrowid)


def update_gallery(
    conn: sqlite3.Connection,
    gallery_id: int,
    title_de: str,
    title_en: str,
    description_de: str,
    description_en: str,
    visible: int,
    sort_order: int,
) -> None:
    conn.execute(
        """
        UPDATE manufacture_galleries
        SET title_de=?, title_en=?, description_de=?, description_en=?,
            visible=?, sort_order=?
        WHERE id=?
        """,
        (
            title_de.strip() or "Galerie",
            title_en.strip(),
            description_de.strip(),
            description_en.strip(),
            1 if visible else 0,
            sort_order,
            gallery_id,
        ),
    )


def delete_gallery(conn: sqlite3.Connection, gallery_id: int, upload_dir: Path) -> list[str]:
    files = [
        r["filename"]
        for r in conn.execute(
            "SELECT filename FROM manufacture_images WHERE gallery_id = ?",
            (gallery_id,),
        ).fetchall()
    ]
    conn.execute("DELETE FROM manufacture_images WHERE gallery_id = ?", (gallery_id,))
    conn.execute("DELETE FROM manufacture_galleries WHERE id = ?", (gallery_id,))
    removed = []
    for name in files:
        candidates = [
            upload_dir / name,
            upload_dir / Path(name).name,
            upload_dir / "herstellung" / Path(name).name,
        ]
        for candidate in candidates:
            if candidate.is_file():
                candidate.unlink(missing_ok=True)
                removed.append(name)
                break
    return removed


def add_image(
    conn: sqlite3.Connection,
    gallery_id: int,
    filename: str,
    caption_de: str = "",
    caption_en: str = "",
) -> int:
    max_sort = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM manufacture_images WHERE gallery_id = ?",
        (gallery_id,),
    ).fetchone()[0]
    cur = conn.execute(
        """
        INSERT INTO manufacture_images
            (gallery_id, filename, caption_de, caption_en, sort_order, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            gallery_id,
            filename,
            caption_de.strip(),
            caption_en.strip(),
            int(max_sort) + 10,
            utc_now(),
        ),
    )
    return int(cur.lastrowid)


def update_image(
    conn: sqlite3.Connection,
    image_id: int,
    caption_de: str,
    caption_en: str,
    sort_order: int,
) -> None:
    conn.execute(
        """
        UPDATE manufacture_images
        SET caption_de=?, caption_en=?, sort_order=?
        WHERE id=?
        """,
        (caption_de.strip(), caption_en.strip(), sort_order, image_id),
    )


def delete_image(conn: sqlite3.Connection, image_id: int, upload_dir: Path) -> str | None:
    row = conn.execute(
        "SELECT filename FROM manufacture_images WHERE id = ?", (image_id,)
    ).fetchone()
    if row is None:
        return None
    conn.execute("DELETE FROM manufacture_images WHERE id = ?", (image_id,))
    name = row["filename"]
    candidates = [
        upload_dir / name,
        upload_dir / Path(name).name,
        upload_dir / "herstellung" / Path(name).name,
    ]
    for path in candidates:
        if path.is_file():
            path.unlink(missing_ok=True)
            break
    return name


def localize_page(settings: dict, galleries: list[dict], lang: str) -> tuple[dict, list[dict]]:
    en = lang == "en"
    page = {
        "title": (settings.get("title_en") if en and settings.get("title_en") else settings.get("title_de"))
        or "Herstellung",
        "intro": (settings.get("intro_en") if en and settings.get("intro_en") else settings.get("intro_de"))
        or "",
    }
    out = []
    for g in galleries:
        images = []
        for img in g.get("images") or []:
            images.append(
                {
                    **img,
                    "caption": (
                        img.get("caption_en")
                        if en and img.get("caption_en")
                        else img.get("caption_de")
                    )
                    or "",
                }
            )
        out.append(
            {
                **g,
                "title": (g.get("title_en") if en and g.get("title_en") else g.get("title_de"))
                or "Galerie",
                "description": (
                    g.get("description_en")
                    if en and g.get("description_en")
                    else g.get("description_de")
                )
                or "",
                "images": images,
            }
        )
    return page, out
