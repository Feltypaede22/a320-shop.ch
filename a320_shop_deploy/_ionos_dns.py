"""Set A-record for a320-shop.ch to VPS 217.160.54.240 via IONOS DNS UI."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EMAIL = "schmidpatrick081@gmail.com"
PASSWORD = "Wilkommen007."
OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")
VPS_IP = "217.160.54.240"


def shot(page, name: str) -> None:
    page.screenshot(path=str(OUT / name), full_page=True)
    print("shot", name, page.url)


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2000)
    for sel in [
        'button:has-text("Akzeptieren")',
        'button:has-text("Alle akzeptieren")',
        "#onetrust-accept-btn-handler",
    ]:
        loc = page.locator(sel)
        if loc.count():
            try:
                loc.first.click(timeout=2500, force=True)
                break
            except Exception:
                pass
    page.locator('input[type="email"]').first.fill(EMAIL)
    page.locator('button:has-text("Weiter")').first.click(force=True)
    page.wait_for_selector('input[type="password"]', timeout=25000)
    page.locator('input[type="password"]').first.fill(PASSWORD)
    page.locator('button[type="submit"]').last.click(force=True)
    page.wait_for_timeout(4000)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        login(page)
        page.goto(
            "https://mein.ionos.de/connect-domain/a320-shop.ch",
            wait_until="domcontentloaded",
            timeout=45000,
        )
        page.wait_for_timeout(2500)
        shot(page, "ionos_30_connect.png")

        # Click DNS card
        dns = page.locator("text=Personalisierte DNS-Records")
        if dns.count():
            dns.first.click()
        else:
            page.get_by_role("link", name="DNS").first.click()
        page.wait_for_timeout(4000)
        shot(page, "ionos_31_dns.png")
        print("dns url", page.url)
        print(page.inner_text("body")[:2000].replace("\n", " | "))

        # Try add A record
        for label in ["Record hinzufügen", "DNS-Record hinzufügen", "Hinzufügen"]:
            loc = page.get_by_text(label, exact=False)
            print("btn", label, loc.count())
            if loc.count():
                loc.first.click()
                page.wait_for_timeout(2000)
                shot(page, "ionos_32_add.png")
                break

        print("final", page.url)
        print(page.inner_text("body")[:1500].replace("\n", " | "))
        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
