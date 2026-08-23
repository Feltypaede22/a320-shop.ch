"""Add www A record with explicit hostname + IPv4 fields."""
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


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        page = browser.new_page()
        login(page)
        page.goto(
            "https://mein.ionos.de/add-dns-record/a320-shop.ch?record.type=A",
            wait_until="domcontentloaded",
            timeout=45000,
        )
        page.wait_for_timeout(2000)
        labels = page.locator("label")
        print("body", page.inner_text("body")[:500])
        # Typical IONOS: first text field hostname, second IPv4
        host = page.get_by_label("Hostname")
        ip = page.get_by_label("Zeigt auf")
        print("host", host.count(), "ip", ip.count())
        if host.count():
            host.first.fill("www")
        if ip.count():
            ip.first.fill(VPS_IP)
        page.screenshot(path=str(OUT / "ionos_www_fill.png"), full_page=True)
        page.get_by_text("Speichern").first.click(force=True)
        page.wait_for_timeout(4000)
        page.screenshot(path=str(OUT / "ionos_www_saved.png"), full_page=True)
        print("after", page.url)
        print(page.inner_text("body")[:800].replace("\n", " | "))
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
