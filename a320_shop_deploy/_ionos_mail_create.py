"""Create info@a320-shop.ch mailbox in IONOS Mail Basic."""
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

MAIL_LOCAL = "info"
MAIL_DISPLAY = "SkyPanel Shop"
MAIL_PASS = "SkyPanel-A320-2026!"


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


def dump(page, label: str) -> None:
    print("===", label, page.url)
    print(page.inner_text("body")[:2500])


def try_fill(page) -> bool:
    filled = False
    # local part / username
    for sel in [
        'input[name*="local"]',
        'input[name*="Local"]',
        'input[id*="local"]',
        'input[placeholder*="info"]',
        'input[aria-label*="Adresse"]',
        'input[name*="email"]',
        'input[id*="email"]',
        'input[name*="mailbox"]',
        'input[name*="account"]',
    ]:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.fill(MAIL_LOCAL)
            print("filled local via", sel)
            filled = True
            break

    # display name
    for sel in [
        'input[name*="display"]',
        'input[name*="Display"]',
        'input[name*="name"]',
        'input[id*="display"]',
        'input[placeholder*="Name"]',
        'input[aria-label*="Name"]',
        'input[name*="fullname"]',
        'input[name*="fullName"]',
    ]:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.fill(MAIL_DISPLAY)
            print("filled display via", sel)
            break

    pwds = page.locator('input[type="password"]')
    n = pwds.count()
    print("password fields", n)
    for i in range(min(n, 3)):
        if pwds.nth(i).is_visible():
            pwds.nth(i).fill(MAIL_PASS)
            print("filled password", i)
            filled = True
    return filled


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        login(page)
        page.goto("https://mein.ionos.de/email/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        shot(page, "ionos_create_00.png")
        dump(page, "overview")

        # Click Mail Basic / a320-shop.ch
        clicked = False
        for sel in [
            'a:has-text("Mail Basic")',
            'a:has-text("a320-shop.ch")',
            'td a:has-text("Mail Basic")',
        ]:
            loc = page.locator(sel)
            print("count", sel, loc.count())
            if loc.count():
                loc.first.click()
                clicked = True
                print("clicked", sel)
                break
        if not clicked:
            # first row action arrow
            loc = page.locator('a[href*="300230190"], a[href*="email"]')
            print("hrefs", loc.count())
            for i in range(min(loc.count(), 15)):
                href = loc.nth(i).get_attribute("href") or ""
                print(" href", href)
            # try contract specific
            if page.locator('a:has-text("300230190")').count():
                page.locator('a:has-text("300230190")').first.click()
                clicked = True

        page.wait_for_timeout(3000)
        shot(page, "ionos_create_01.png")
        dump(page, "package")

        # links on this page
        for a in page.locator("a").all()[:80]:
            try:
                t = (a.inner_text() or "").strip()
                h = a.get_attribute("href") or ""
                if t or "mail" in h.lower() or "email" in h.lower():
                    if t:
                        print("A", t[:80], "|", h[:120])
            except Exception:
                pass

        for text in [
            "E-Mail-Adresse anlegen",
            "Adresse anlegen",
            "Postfach anlegen",
            "E-Mail anlegen",
            "Neue E-Mail",
            "Hinzufügen",
            "Anlegen",
        ]:
            loc = page.locator(f'a:has-text("{text}"), button:has-text("{text}")')
            print("btn", text, loc.count())
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                print("clicked btn", text)
                page.wait_for_timeout(2500)
                break

        shot(page, "ionos_create_02.png")
        dump(page, "create-form")

        # dump inputs
        for inp in page.locator("input, select, textarea").all():
            try:
                print(
                    "INP",
                    inp.get_attribute("type"),
                    inp.get_attribute("name"),
                    inp.get_attribute("id"),
                    inp.get_attribute("placeholder"),
                    inp.get_attribute("aria-label"),
                )
            except Exception:
                pass

        try_fill(page)
        shot(page, "ionos_create_03_filled.png")

        for text in ["Speichern", "Anlegen", "Erstellen", "Weiter", "Fertig", "Absenden", "Bestätigen"]:
            loc = page.locator(f'button:has-text("{text}"), input[type="submit"][value*="{text}"]')
            print("submit", text, loc.count(), "visible" if loc.count() and loc.first.is_visible() else "")
            if loc.count() and loc.first.is_visible() and text in ("Anlegen", "Erstellen", "Speichern", "Weiter"):
                loc.first.click()
                print("clicked submit", text)
                page.wait_for_timeout(4000)
                break

        shot(page, "ionos_create_04_after.png")
        dump(page, "after")

        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
