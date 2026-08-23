"""Submit IONOS mailbox password change reliably and inspect failed payment."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PANEL_EMAIL = "schmidpatrick081@gmail.com"
PANEL_PASS = "Wilkommen007."
NEW_PASS = "SkyPanelA320Shop2026!"
OUT = Path(__file__).resolve().parent / "_ionos_shots"
EDIT = "https://mein.ionos.de/email/300230190/mailbox/18147345502/edit-password"


def shot(page, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / name), full_page=True)
    print("SHOT", name, (page.url or "")[:160])


def accept_cookies(page) -> None:
    loc = page.locator("#onetrust-accept-btn-handler, button:has-text('Akzeptieren')")
    try:
        if loc.count() and loc.first.is_visible():
            loc.first.click(force=True, timeout=2000)
    except Exception:
        pass


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(1200)
    accept_cookies(page)
    page.locator('input[type="email"], input[name="username"]').first.fill(PANEL_EMAIL)
    page.locator('#button--with-loader, button:has-text("Weiter")').first.click(force=True)
    page.wait_for_timeout(2200)
    page.locator('input[type="password"]').first.fill(PANEL_PASS)
    page.locator('#button--with-loader, button:has-text("Anmelden")').first.click(force=True)
    page.wait_for_timeout(5000)
    print("LOGIN", page.url)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 980})
        page = context.new_page()
        login(page)

        # Payment banner
        try:
            loc = page.get_by_text("Zahlung nicht erfolgreich", exact=False)
            print("pay_banner", loc.count())
            if loc.count():
                loc.first.click(timeout=3000)
                page.wait_for_timeout(3500)
                shot(page, "11_payment.png")
                print("PAY_URL", page.url)
                print("PAY_BODY", page.inner_text("body")[:2500].replace("\n", " | "))
        except Exception as e:
            print("pay click fail", e)

        page.goto(EDIT, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(2500)
        pw = page.locator('#password, input[name="password"], input[type="password"]').first
        pw.click()
        pw.fill("")
        pw.type(NEW_PASS, delay=40)
        pw.press("Tab")
        page.wait_for_timeout(800)
        shot(page, "12_before_submit.png")

        btn = page.get_by_role("button", name="Passwort ändern")
        print("btn count", btn.count(), "enabled", btn.first.is_enabled() if btn.count() else None)
        if btn.count():
            btn.first.click()
        else:
            page.locator('button:has-text("Passwort ändern")').first.click()
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(4000)
        shot(page, "13_after_submit.png")
        print("AFTER_URL", page.url)
        print("AFTER_BODY", page.inner_text("body")[:2000].replace("\n", " | "))

        # Mailbox list
        page.goto("https://mein.ionos.de/email/300230190", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(2500)
        shot(page, "14_mailbox_list.png")
        print("LIST", page.url)
        print(page.inner_text("body")[:1800].replace("\n", " | "))

        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
