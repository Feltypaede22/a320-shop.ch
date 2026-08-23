"""Check IONOS mailbox status and server info in panel."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PANEL_EMAIL = "schmidpatrick081@gmail.com"
PANEL_PASS = "Wilkommen007."
OUT = Path(__file__).resolve().parent / "_ionos_shots"
DETAILS = "https://mein.ionos.de/email/300230190/MAILBOX/18147345502/details"


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(1200)
    loc = page.locator("#onetrust-accept-btn-handler, button:has-text('Akzeptieren')")
    if loc.count() and loc.first.is_visible():
        loc.first.click(force=True)
    page.locator('input[type="email"], input[name="username"]').first.fill(PANEL_EMAIL)
    page.locator('#button--with-loader, button:has-text("Weiter")').first.click(force=True)
    page.wait_for_timeout(2200)
    page.locator('input[type="password"]').first.fill(PANEL_PASS)
    page.locator('#button--with-loader, button:has-text("Anmelden")').first.click(force=True)
    page.wait_for_timeout(5000)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        page = browser.new_page(locale="de-DE", viewport={"width": 1500, "height": 980})
        login(page)
        page.goto(DETAILS, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(3000)
        page.screenshot(path=str(OUT / "mailbox_status.png"), full_page=True)
        print("URL", page.url)
        body = page.inner_text("body")
        print("BODY", body[:3500].replace("\n", " | "))

        for text in [
            "Serverinformationen",
            "IMAP",
            "POP3",
            "SMTP",
            "Postfach",
            "gesperrt",
            "deaktiviert",
            "Zahlung",
        ]:
            if text.lower() in body.lower():
                print("FOUND", text)

        # click server info link if present
        loc = page.get_by_text("Serverinformationen", exact=False)
        if loc.count():
            try:
                loc.first.click(timeout=3000)
                page.wait_for_timeout(2500)
                page.screenshot(path=str(OUT / "server_info.png"), full_page=True)
                print("SERVER_INFO", page.inner_text("body")[:2000].replace("\n", " | "))
            except Exception as e:
                print("click fail", e)

        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
