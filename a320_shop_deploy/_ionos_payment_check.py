"""Open IONOS failed-payment details."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PANEL_EMAIL = "schmidpatrick081@gmail.com"
PANEL_PASS = "Wilkommen007."
OUT = Path(__file__).resolve().parent / "_ionos_shots"


def shot(page, name: str) -> None:
    page.screenshot(path=str(OUT / name), full_page=True)
    print("SHOT", name, (page.url or "")[:160])


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(1200)
    loc = page.locator("#onetrust-accept-btn-handler")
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
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 980})
        page = context.new_page()
        login(page)
        shot(page, "15_home.png")
        link = page.locator('a:has-text("Details anzeigen")')
        print("details_links", link.count())
        if link.count():
            link.first.click()
            page.wait_for_timeout(3500)
            shot(page, "16_payment_details.png")
            print("PAY", page.url)
            print(page.inner_text("body")[:2500].replace("\n", " | "))
        for url in [
            "https://mein.ionos.de/account",
            "https://mein.ionos.de/invoices",
            "https://mein.ionos.de/account/invoices",
            "https://mein.ionos.de/customer/invoices",
        ]:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2000)
                print("---", url, page.url)
                print(page.inner_text("body")[:900].replace("\n", " | "))
            except Exception as e:
                print("fail", url, e)
        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
