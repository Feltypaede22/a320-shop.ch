"""After login: find a320-shop.ch and point DNS A to the VPS."""
from __future__ import annotations

import sys
import time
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
    print("shot", name, "url", page.url)


def click_text(page, text: str) -> bool:
    loc = page.locator(f"text={text}")
    if loc.count():
        loc.first.click()
        page.wait_for_timeout(2000)
        return True
    return False


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1500)
        for sel in ["#onetrust-accept-btn-handler", 'button:has-text("Akzeptieren")']:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                break
        page.locator('input[type="email"]').first.fill(EMAIL)
        page.locator('button:has-text("Weiter")').first.click()
        page.wait_for_timeout(2500)
        page.wait_for_selector('input[type="password"]', timeout=20000)
        page.locator('input[type="password"]').first.fill(PASSWORD)
        submit = page.locator('button[type="submit"]')
        if submit.count():
            submit.last.click()
        else:
            page.locator('button:has-text("Anmelden")').first.click()
        page.wait_for_timeout(5000)
        print("logged url", page.url)

        # Try domain overview
        for url in [
            "https://mein.ionos.de/domains",
            "https://my.ionos.de/domains",
            "https://mein.ionos.de/domain-list",
        ]:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            shot(page, "ionos_11_" + url.split("/")[-1] + ".png")
            body = page.inner_text("body")
            print("visit", url, "has shop", "a320-shop" in body.lower())
            print(body[:800].replace("\n", " | "))
            if "a320-shop" in body.lower():
                break

        # Search box
        search = page.locator('input[placeholder*="Domain"], input[type="search"]')
        if search.count():
            search.first.fill("a320-shop.ch")
            page.keyboard.press("Enter")
            page.wait_for_timeout(2500)
            shot(page, "ionos_12_search.png")
            print("search body", page.inner_text("body")[:1000].replace("\n", " | "))

        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
