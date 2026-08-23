"""IONOS customer login to assign a320-shop.ch DNS to the VPS. Interactive 2FA if needed."""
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
DOMAIN = "a320-shop.ch"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1400, "height": 900})
        page = context.new_page()
        page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
        page.screenshot(path=str(OUT / "ionos_01_login.png"), full_page=True)
        print("title", page.title())
        print("url", page.url)

        # Cookie banner
        for sel in [
            'button:has-text("Akzeptieren")',
            'button:has-text("Alle akzeptieren")',
            'button:has-text("Accept")',
            "#onetrust-accept-btn-handler",
        ]:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                time.sleep(1)
                break

        # Email / username
        for sel in [
            'input[type="email"]',
            'input[name="username"]',
            'input[name="email"]',
            "#username",
            'input[autocomplete="username"]',
        ]:
            loc = page.locator(sel)
            if loc.count():
                loc.first.fill(EMAIL)
                print("filled email via", sel)
                break

        for sel in [
            'button:has-text("Weiter")',
            'button:has-text("Continue")',
            'button[type="submit"]',
        ]:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                break

        page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / "ionos_02_after_email.png"), full_page=True)

        for sel in [
            'input[type="password"]',
            'input[name="password"]',
            "#password",
        ]:
            loc = page.locator(sel)
            if loc.count():
                loc.first.fill(PASSWORD)
                print("filled password via", sel)
                break

        for sel in [
            'button:has-text("Anmelden")',
            'button:has-text("Login")',
            'button[type="submit"]',
        ]:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                break

        page.wait_for_timeout(5000)
        page.screenshot(path=str(OUT / "ionos_03_after_login.png"), full_page=True)
        print("after login url", page.url)
        print("body snippet", page.inner_text("body")[:1200])
        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
