"""Fill and save info@a320-shop.ch on IONOS create-basic-email."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EMAIL = "schmidpatrick081@gmail.com"
PASSWORD = "Wilkommen007."
OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")
MAIL_PASS = "SkyPanel-A320-2026!"


def accept_cookies(page) -> None:
    for sel in ["#onetrust-accept-btn-handler", 'button:has-text("Akzeptieren")', 'button:has-text("Alle akzeptieren")']:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            page.wait_for_timeout(800)
            break


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1500)
    accept_cookies(page)
    page.locator('input[type="email"], input[name="username"]').first.fill(EMAIL)
    for sel in ['button:has-text("Weiter")', 'button[type="submit"]']:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            break
    page.wait_for_timeout(2000)
    page.locator('input[type="password"]').first.fill(PASSWORD)
    for sel in ['button:has-text("Anmelden")', 'button[type="submit"]']:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            break
    page.wait_for_timeout(5000)


def dump_inputs(page) -> None:
    for inp in page.locator("input, select, textarea").all():
        try:
            print(
                "INP",
                "type=", inp.get_attribute("type"),
                "name=", inp.get_attribute("name"),
                "id=", inp.get_attribute("id"),
                "ph=", inp.get_attribute("placeholder"),
                "aria=", inp.get_attribute("aria-label"),
                "vis=", inp.is_visible(),
            )
        except Exception as exc:
            print("INP err", exc)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        login(page)
        page.goto(
            "https://mein.ionos.de/email/300230190/create-basic-email",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / "ionos_save_00.png"), full_page=True)
        dump_inputs(page)

        # Domain select
        selects = page.locator("select")
        print("selects", selects.count())
        for i in range(selects.count()):
            sel = selects.nth(i)
            if not sel.is_visible():
                continue
            html = sel.inner_html()
            print("SELECT", html[:400])
            try:
                sel.select_option(label="a320-shop.ch")
                print("selected domain by label")
            except Exception:
                try:
                    sel.select_option(value="a320-shop.ch")
                    print("selected domain by value")
                except Exception as exc:
                    print("select fail", exc)

        # local part
        filled_local = False
        for loc in [
            page.get_by_placeholder("Vorname.Nachname"),
            page.locator('input[placeholder*="Vorname"]'),
            page.get_by_label("E-Mail", exact=False),
            page.locator('input[type="text"]:visible'),
        ]:
            try:
                if loc.count() and loc.first.is_visible():
                    loc.first.click()
                    loc.first.fill("info")
                    print("filled local", loc)
                    filled_local = True
                    break
            except Exception as exc:
                print("local try fail", exc)
        print("filled_local", filled_local)

        pw = page.locator('input[type="password"]')
        print("pw count", pw.count())
        if pw.count():
            pw.first.fill(MAIL_PASS)
            print("filled password")

        page.screenshot(path=str(OUT / "ionos_save_01_filled.png"), full_page=True)
        print(page.inner_text("body")[:1800])

        btn = page.get_by_role("button", name="Speichern")
        print("save btn", btn.count(), "enabled", btn.first.is_enabled() if btn.count() else None)
        if btn.count():
            btn.first.click()
            page.wait_for_timeout(5000)

        page.screenshot(path=str(OUT / "ionos_save_02_after.png"), full_page=True)
        print("AFTER URL", page.url)
        print(page.inner_text("body")[:2000])

        # overview to confirm mailbox exists
        page.goto(
            "https://mein.ionos.de/email/300230190/email-overview",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / "ionos_save_03_overview.png"), full_page=True)
        print("OVERVIEW", page.inner_text("body")[:1800])

        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
