"""Find IONOS mailboxes for a320-shop.ch after login."""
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


def accept_cookies(page) -> None:
    for sel in ["#onetrust-accept-btn-handler", 'button:has-text("Akzeptieren")', 'button:has-text("Alle akzeptieren")']:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            page.wait_for_timeout(800)
            break


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1500)
    accept_cookies(page)
    page.locator('input[type="email"], input[name="username"]').first.fill(EMAIL)
    for sel in ['button:has-text("Weiter")', 'button[type="submit"]']:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            break
    page.wait_for_timeout(2000)
    page.locator('input[type="password"]').first.fill(PASSWORD)
    for sel in ['button:has-text("Anmelden")', 'button[type="submit"]']:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            break
    page.wait_for_timeout(5000)


def shot(page, name: str) -> None:
    page.screenshot(path=str(OUT / name), full_page=True)
    print("SHOT", name, page.url)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        login(page)
        shot(page, "ionos_mail_00_home.png")
        print("HOME", page.url)
        print(page.inner_text("body")[:1500])

        urls = [
            "https://mein.ionos.de/email",
            "https://mein.ionos.de/mail",
            "https://mein.ionos.de/mailbox",
            "https://mein.ionos.de/email-list",
            "https://mein.ionos.de/office-home",
            "https://mein.ionos.de/",
        ]
        for i, url in enumerate(urls, start=1):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2500)
                shot(page, f"ionos_mail_{i:02d}.png")
                print("---", url)
                print(page.inner_text("body")[:1800])
            except Exception as exc:
                print("fail", url, exc)

        # try clicking E-Mail in nav
        for text in ["E-Mail", "Mail", "E-Mails", "Postfächer", "Office"]:
            loc = page.locator(f"a:has-text('{text}'), button:has-text('{text}')")
            print("nav", text, loc.count())
            if loc.count():
                try:
                    loc.first.click()
                    page.wait_for_timeout(2500)
                    shot(page, f"ionos_mail_click_{text}.png")
                    print("clicked", text, page.url)
                    print(page.inner_text("body")[:1200])
                except Exception as exc:
                    print("click fail", text, exc)

        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
