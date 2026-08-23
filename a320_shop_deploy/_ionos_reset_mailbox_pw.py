"""Reset info@a320-shop.ch mailbox password in IONOS panel, then verify IMAP."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PANEL_EMAIL = "schmidpatrick081@gmail.com"
PANEL_PASS = "Wilkommen007."
MAILBOX = "info@a320-shop.ch"
NEW_PASS = "SkyPanelA320Shop2026!"
OUT = Path(__file__).resolve().parent / "_ionos_shots"
EDIT = "https://mein.ionos.de/email/300230190/mailbox/18147345502/edit-password"
DETAILS = "https://mein.ionos.de/email/300230190/MAILBOX/18147345502/details"
EMAIL_HOME = "https://mein.ionos.de/email"


def shot(page, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    try:
        page.screenshot(path=str(path), full_page=True)
        print("SHOT", name, (page.url or "")[:140])
    except Exception as e:
        print("shot fail", name, e)


def accept_cookies(page) -> None:
    for sel in [
        "#onetrust-accept-btn-handler",
        'button:has-text("Alle akzeptieren")',
        'button:has-text("Akzeptieren")',
        'button:has-text("Accept all")',
    ]:
        loc = page.locator(sel)
        try:
            if loc.count() and loc.first.is_visible():
                loc.first.click(force=True, timeout=2000)
                page.wait_for_timeout(700)
                print("cookies", sel)
                return
        except Exception:
            pass


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(1500)
    accept_cookies(page)
    shot(page, "01_login.png")

    email = page.locator('input[type="email"], input[name="username"], input[autocomplete="username"]')
    if email.count():
        email.first.fill(PANEL_EMAIL)
        print("filled panel email")
    for sel in ['#button--with-loader', 'button:has-text("Weiter")', 'button[type="submit"]']:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click(force=True)
            print("clicked", sel)
            break
    page.wait_for_timeout(2500)
    shot(page, "02_after_email.png")

    pwd = page.locator('input[type="password"]')
    if pwd.count() and pwd.first.is_visible():
        pwd.first.fill(PANEL_PASS)
        print("filled panel password")
    for sel in ['#button--with-loader', 'button:has-text("Anmelden")', 'button[type="submit"]']:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click(force=True)
            print("clicked", sel)
            break
    page.wait_for_timeout(6000)
    shot(page, "03_after_login.png")
    print("AFTER_LOGIN", page.url)
    print("TITLE", page.title())
    body = page.inner_text("body")[:1800].replace("\n", " | ")
    print("BODY", body[:900])


def dump_inputs(page, label: str) -> None:
    print("=== INPUTS", label, "===")
    for inp in page.locator("input").all()[:30]:
        try:
            print(
                "INP",
                inp.get_attribute("type"),
                inp.get_attribute("name"),
                inp.get_attribute("id"),
                "vis" if inp.is_visible() else "hid",
            )
        except Exception:
            pass
    for btn in page.locator("button").all()[:40]:
        try:
            t = (btn.inner_text() or "").strip().replace("\n", " ")[:80]
            if t:
                print("BTN", t)
        except Exception:
            pass


def fill_and_save_password(page) -> bool:
    dump_inputs(page, page.url)
    pw = page.locator('input[type="password"]')
    filled = 0
    for i in range(pw.count()):
        el = pw.nth(i)
        if el.is_visible():
            el.fill(NEW_PASS)
            filled += 1
            print("filled pw field", i)
    if filled == 0:
        # some IONOS forms use text inputs
        for inp in page.locator("input").all():
            typ = (inp.get_attribute("type") or "").lower()
            name = (inp.get_attribute("name") or "").lower()
            if typ in ("hidden", "checkbox", "radio", "submit"):
                continue
            if "pass" in name or typ == "text":
                try:
                    if inp.is_visible():
                        inp.fill(NEW_PASS)
                        filled += 1
                        print("filled named", name)
                except Exception:
                    pass
    shot(page, "05_filled.png")
    if filled == 0:
        print("NO_PASSWORD_FIELDS")
        return False
    for name in ["Speichern", "Ändern", "Übernehmen", "Weiter", "Save", "Change"]:
        btn = page.get_by_role("button", name=name)
        if btn.count() and btn.first.is_visible() and btn.first.is_enabled():
            btn.first.click()
            print("clicked role", name)
            page.wait_for_timeout(4000)
            return True
        loc = page.locator(f'button:has-text("{name}")')
        if loc.count() and loc.first.is_visible():
            loc.first.click(force=True)
            print("clicked text", name)
            page.wait_for_timeout(4000)
            return True
    print("NO_SAVE_BUTTON")
    return False


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(
            locale="de-DE",
            viewport={"width": 1500, "height": 950},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()
        login(page)

        body = (page.inner_text("body") or "").lower()
        if any(x in body for x in ("zwei-faktor", "2-faktor", "bestätig", "sicherheitscode", "sms-code", "authenticator")):
            print("BLOCKED_2FA")
            shot(page, "03b_2fa.png")
            context.close()
            browser.close()
            return 2

        page.goto(EDIT, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(3000)
        shot(page, "04_editpw.png")
        print("EDIT_URL", page.url)
        print("EDIT_BODY", page.inner_text("body")[:1600].replace("\n", " | "))

        if "login" in (page.url or "").lower() and "ionos" in (page.url or "").lower():
            print("STILL_ON_LOGIN")
            context.close()
            browser.close()
            return 3

        ok = fill_and_save_password(page)
        shot(page, "06_after_save.png")
        print("SAVE_OK", ok)
        print("AFTER", page.url)
        print("AFTER_BODY", page.inner_text("body")[:1600].replace("\n", " | "))

        if not ok:
            page.goto(DETAILS, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(2500)
            shot(page, "07_details.png")
            print("DETAILS", page.url)
            print(page.inner_text("body")[:1800].replace("\n", " | "))
            for text in ["Passwort ändern", "Passwort", "Ändern"]:
                loc = page.locator(f'a:has-text("{text}"), button:has-text("{text}")')
                print("loc", text, loc.count())
                if loc.count() and loc.first.is_visible():
                    loc.first.click()
                    page.wait_for_timeout(2500)
                    shot(page, "08_clicked_change.png")
                    fill_and_save_password(page)
                    shot(page, "09_after_details_save.png")
                    break

        page.goto(EMAIL_HOME, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(2500)
        shot(page, "10_email_home.png")
        print("HOME", page.url)
        print(page.inner_text("body")[:1200].replace("\n", " | "))

        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
