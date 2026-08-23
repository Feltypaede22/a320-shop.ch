"""Test IONOS webmail login for info@a320-shop.ch."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

MAIL = "info@a320-shop.ch"
PASS = "SkyPanelA320Shop2026!"
OUT = Path(__file__).resolve().parent / "_ionos_shots"


def shot(page, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / name), full_page=True)
    print("SHOT", name, (page.url or "")[:160])


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        page = browser.new_page(viewport={"width": 1400, "height": 900}, locale="de-DE")

        for url in [
            "https://mail.ionos.de/",
            "https://email.ionos.de/",
            "https://id.ionos.de/authid/webmail/login",
        ]:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
                shot(page, f"webmail_{url.split('//')[1].split('/')[0]}.png")
                print("URL", url, "->", page.url)
                print("TITLE", page.title())
                print("BODY", page.inner_text("body")[:1200].replace("\n", " | "))
            except Exception as e:
                print("FAIL", url, e)

        page.goto("https://mail.ionos.de/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)
        for sel in ["#onetrust-accept-btn-handler", 'button:has-text("Akzeptieren")']:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click(force=True)
                page.wait_for_timeout(800)
                break
        for sel in [
            'input[type="email"]',
            'input[name="username"]',
            'input[name="email"]',
            'input[autocomplete="username"]',
        ]:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.fill(MAIL)
                print("filled email", sel)
                break
        page.locator('button:has-text("Weiter"), #button--with-loader').first.click(force=True)
        page.wait_for_timeout(2500)
        for sel in ['input[type="password"]', 'input[name="password"]']:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.fill(PASS)
                print("filled password", sel)
                break
        for sel in [
            'button:has-text("Anmelden")',
            'button:has-text("Login")',
            '#button--with-loader',
            'button[type="submit"]',
        ]:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click(force=True)
                print("clicked", sel)
                break
        page.wait_for_timeout(6000)
        shot(page, "webmail_after_login.png")
        print("AFTER", page.url)
        print("AFTER_BODY", page.inner_text("body")[:2500].replace("\n", " | "))

        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
