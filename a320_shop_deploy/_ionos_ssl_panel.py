"""Activate IONOS SSL / certificate UI for a320-shop.ch if a panel option exists."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EMAIL = "schmidpatrick081@gmail.com"
PASSWORD = "Wilkommen007."
OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")


def shot(page, name: str) -> None:
    page.screenshot(path=str(OUT / name), full_page=True)
    print("shot", name, page.url)


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1500)
    loc = page.locator('button:has-text("Akzeptieren")')
    if loc.count():
        loc.first.click(force=True)
    page.locator('input[type="email"]').first.fill(EMAIL)
    page.locator('button:has-text("Weiter")').first.click(force=True)
    page.wait_for_selector('input[type="password"]', timeout=25000)
    page.locator('input[type="password"]').first.fill(PASSWORD)
    page.locator('button[type="submit"]').last.click(force=True)
    page.wait_for_timeout(4000)
    print("login", page.url)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        page = browser.new_page()
        login(page)
        for url in [
            "https://mein.ionos.de/domains",
            "https://mein.ionos.de/ssl",
            "https://mein.ionos.de/certificates",
        ]:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            shot(page, "ssl_" + url.rstrip("/").split("/")[-1] + ".png")
            body = page.inner_text("body")
            print("URL", url)
            print(body[:1200].replace("\n", " | "))
            print("---")

        page.goto("https://mein.ionos.de/domains", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2500)
        row = page.locator("tr", has_text="a320-shop.ch")
        print("row", row.count(), row.inner_text()[:400] if row.count() else "")
        if page.get_by_text("SSL", exact=False).count():
            print("SSL mentions", page.get_by_text("SSL", exact=False).count())
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
