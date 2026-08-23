"""Set password on IONOS edit-password page."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EMAIL = "schmidpatrick081@gmail.com"
PASSWORD = "Wilkommen007."
OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")
EDIT = "https://mein.ionos.de/email/300230190/mailbox/18147345502/edit-password"
NEW_PASS = "SkyPanelA320Shop2026!"


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1200)
    for sel in [
        "#onetrust-accept-btn-handler",
        'button:has-text("Akzeptieren")',
        'button:has-text("Alle akzeptieren")',
        ".privacy-consent--modal button",
    ]:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click(force=True)
            page.wait_for_timeout(800)
            break
    page.locator('input[type="email"], input[name="username"]').first.fill(EMAIL)
    page.locator('#button--with-loader, button:has-text("Weiter")').first.click(force=True)
    page.wait_for_timeout(2000)
    page.locator('input[type="password"]').first.fill(PASSWORD)
    page.locator('#button--with-loader, button:has-text("Anmelden")').first.click(force=True)
    page.wait_for_timeout(5000)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        login(page)
        page.goto(EDIT, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / "ionos_editpw_00.png"), full_page=True)
        print(page.url)
        print(page.inner_text("body")[:2000])
        for inp in page.locator("input").all():
            print("INP", inp.get_attribute("type"), inp.get_attribute("name"), inp.get_attribute("id"), inp.is_visible())
        pw = page.locator('input[type="password"]')
        print("pw", pw.count())
        for i in range(pw.count()):
            if pw.nth(i).is_visible():
                pw.nth(i).fill(NEW_PASS)
                print("filled", i)
        page.screenshot(path=str(OUT / "ionos_editpw_01.png"), full_page=True)
        for name in ["Speichern", "Ändern", "Übernehmen", "Weiter"]:
            btn = page.get_by_role("button", name=name)
            print(name, btn.count(), btn.first.is_enabled() if btn.count() else None)
            if btn.count() and btn.first.is_visible() and btn.first.is_enabled():
                btn.first.click()
                print("clicked", name)
                page.wait_for_timeout(4000)
                break
        page.screenshot(path=str(OUT / "ionos_editpw_02.png"), full_page=True)
        print("AFTER", page.url)
        print(page.inner_text("body")[:1800])
        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
