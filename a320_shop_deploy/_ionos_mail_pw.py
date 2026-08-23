"""Reset mailbox password for info@a320-shop.ch in IONOS panel."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EMAIL = "schmidpatrick081@gmail.com"
PASSWORD = "Wilkommen007."
OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")
DETAILS = "https://mein.ionos.de/email/300230190/MAILBOX/18147345502/details"
NEW_PASS = "SkyPanelA320Shop2026!"


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1200)
    for sel in [
        "#onetrust-accept-btn-handler",
        'button:has-text("Akzeptieren")',
        'button:has-text("Alle akzeptieren")',
        ".privacy-consent--modal button",
    ]:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click(force=True)
            page.wait_for_timeout(800)
            break
    page.locator('input[type="email"], input[name="username"]').first.fill(EMAIL)
    page.locator('#button--with-loader, button:has-text("Weiter")').first.click(force=True)
    page.wait_for_timeout(2000)
    page.locator('input[type="password"]').first.fill(PASSWORD)
    page.locator('#button--with-loader, button:has-text("Anmelden")').first.click(force=True)
    page.wait_for_timeout(5000)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        login(page)
        page.goto(DETAILS, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / "ionos_pw_00.png"), full_page=True)
        print(page.url)
        for a in page.locator("a, button").all()[:150]:
            t = (a.inner_text() or "").strip()
            h = a.get_attribute("href") or ""
            if t or "password" in h.lower() or "passwort" in h.lower():
                if any(k in (t + h).lower() for k in ("passwort", "password", "ändern", "bearbeiten", "anzeige", "name")):
                    print("CTL", t[:80], "|", h[:140])

        for text in ["Passwort ändern", "Passwort", "Ändern"]:
            loc = page.locator(f'a:has-text("{text}"), button:has-text("{text}")')
            print("loc", text, loc.count())

        # click near password row
        loc = page.locator('a:has-text("Ändern"), button:has-text("Ändern")')
        print("aendern", loc.count())
        if loc.count():
            loc.first.click()
            page.wait_for_timeout(2000)
            page.screenshot(path=str(OUT / "ionos_pw_01.png"), full_page=True)
            print("after click", page.url)
            print(page.inner_text("body")[:1800])
            dump_inputs(page)
            pw = page.locator('input[type="password"]')
            print("pw fields", pw.count())
            for i in range(pw.count()):
                if pw.nth(i).is_visible():
                    pw.nth(i).fill(NEW_PASS)
            btn = page.get_by_role("button", name="Speichern")
            if not btn.count():
                btn = page.locator('button:has-text("Speichern"), button:has-text("Ändern")')
            print("save", btn.count(), btn.first.is_enabled() if btn.count() else None)
            if btn.count() and btn.first.is_enabled():
                btn.first.click()
                page.wait_for_timeout(3500)
            page.screenshot(path=str(OUT / "ionos_pw_02.png"), full_page=True)
            print("done", page.url)
            print(page.inner_text("body")[:1200])
        context.close()
        browser.close()
    return 0


def dump_inputs(page) -> None:
    for inp in page.locator("input").all():
        print("INP", inp.get_attribute("type"), inp.get_attribute("name"), inp.get_attribute("id"), inp.is_visible())


if __name__ == "__main__":
    raise SystemExit(main())
