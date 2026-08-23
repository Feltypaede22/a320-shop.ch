"""Connect a320-shop.ch DNS to the existing VPS IP (same as crew-announcement)."""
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
        "#onetrust-accept-btn-handler",
        'button:has-text("Alle akzeptieren")',
        'button:has-text("Akzeptieren")',
        'button:has-text("Zustimmen")',
        ".privacy-consent--modal button",
    ]:
        loc = page.locator(sel)
        if loc.count():
            try:
                loc.first.click(timeout=3000, force=True)
                print("cookie", sel)
                page.wait_for_timeout(800)
            except Exception:
                pass
    page.locator('input[type="email"]').first.fill(EMAIL)
    page.locator('button:has-text("Weiter")').first.click(force=True)
    page.wait_for_selector('input[type="password"]', timeout=25000)
    page.locator('input[type="password"]').first.fill(PASSWORD)
    page.locator('button[type="submit"]').last.click()
    page.wait_for_timeout(4000)
    print("login", page.url)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        login(page)
        page.goto("https://mein.ionos.de/domains", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)
        shot(page, "ionos_20_domains.png")

        row = page.locator("tr", has_text="a320-shop.ch")
        print("rows", row.count())
        if row.count():
            # open actions or Domain verwenden
            btn = row.first.get_by_text("Domain verwenden")
            if btn.count():
                btn.first.click()
                page.wait_for_timeout(4000)
                shot(page, "ionos_21_use.png")
                print("after use", page.url)
                print(page.inner_text("body")[:1800].replace("\n", " | "))
            else:
                row.first.get_by_text("a320-shop.ch").first.click()
                page.wait_for_timeout(3000)
                shot(page, "ionos_21_click_name.png")
                print(page.inner_text("body")[:1800].replace("\n", " | "))

        # If a choice appears: VPS / eigener Server / DNS
        for label in [
            "DNS-Einstellungen",
            "DNS-Einstellungen anpassen",
            "Externe Seite verbinden",
            "Server & Cloud",
            "VPS",
            "IP-Adresse",
        ]:
            loc = page.get_by_text(label, exact=False)
            print("option", label, loc.count())

        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
