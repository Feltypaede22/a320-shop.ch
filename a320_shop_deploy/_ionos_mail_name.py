"""Set display name on info@a320-shop.ch mailbox if the panel allows it."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EMAIL = "schmidpatrick081@gmail.com"
PASSWORD = "Wilkommen007."
OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")
DETAILS = "https://mein.ionos.de/email/300230190/MAILBOX/18147345502/details"


def accept_cookies(page) -> None:
    for sel in ["#onetrust-accept-btn-handler", 'button:has-text("Akzeptieren")']:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            page.wait_for_timeout(600)
            break


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1200)
    accept_cookies(page)
    page.locator('input[type="email"], input[name="username"]').first.fill(EMAIL)
    page.locator('button:has-text("Weiter"), button[type="submit"]').first.click()
    page.wait_for_timeout(1800)
    page.locator('input[type="password"]').first.fill(PASSWORD)
    page.locator('button:has-text("Anmelden"), button[type="submit"]').first.click()
    page.wait_for_timeout(4000)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        login(page)
        page.goto(DETAILS, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / "ionos_name_00.png"), full_page=True)
        print(page.url)
        print(page.inner_text("body")[:2500])
        for a in page.locator("a, button").all()[:120]:
            t = (a.inner_text() or "").strip()
            if any(k in t.lower() for k in ("name", "anzeige", "bearbeiten", "ändern", "einstell", "smtp", "server", "passwort")):
                print("CTL", t[:90], a.get_attribute("href"))

        # try smtp info page
        loc = page.locator('a:has-text("Serverinformationen")')
        print("smtp link", loc.count())
        if loc.count():
            loc.first.click()
            page.wait_for_timeout(2500)
            page.screenshot(path=str(OUT / "ionos_name_smtp.png"), full_page=True)
            print("SMTP PAGE", page.url)
            print(page.inner_text("body")[:2500])

        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
