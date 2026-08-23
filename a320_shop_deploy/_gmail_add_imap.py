"""Add info@a320-shop.ch to Gmail via IMAP (Accounts settings)."""
from __future__ import annotations

import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")
GMAIL_USER = "schmidpatrick081@gmail.com"
GMAIL_PASS = "Wilkommen007."
MAIL_ADDR = "info@a320-shop.ch"
MAIL_PASS = "SkyPanelA320Shop2026!"


def shot(page, name: str) -> None:
    path = OUT / name
    page.screenshot(path=str(path), full_page=True)
    print("SHOT", name, page.url)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(
            locale="de-DE",
            viewport={"width": 1400, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()

        page.goto("https://accounts.google.com/ServiceLogin?service=mail", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(2000)
        shot(page, "gmail_01_login.png")

        # email
        email = page.locator('input[type="email"]')
        if email.count():
            email.first.fill(GMAIL_USER)
            page.locator('#identifierNext, button:has-text("Weiter"), button:has-text("Next")').first.click()
            page.wait_for_timeout(3000)
        shot(page, "gmail_02_after_email.png")

        # password
        pwd = page.locator('input[type="password"]')
        if pwd.count() and pwd.first.is_visible():
            pwd.first.fill(GMAIL_PASS)
            page.locator('#passwordNext, button:has-text("Weiter"), button:has-text("Next")').first.click()
            page.wait_for_timeout(5000)
        shot(page, "gmail_03_after_pw.png")

        # maybe challenge
        body = page.inner_text("body")[:1500]
        print("AFTER_LOGIN_SNIP", body.replace("\n", " ")[:600])
        if any(x in body.lower() for x in ("bestätig", "verify", "2-step", "zwei-faktor", "unusual", "ungewöhnlich", "captcha")):
            print("BLOCKED_OR_2FA")
            shot(page, "gmail_blocked.png")
            browser.close()
            return 2

        page.goto("https://mail.google.com/mail/u/0/#settings/accounts", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(5000)
        shot(page, "gmail_04_accounts.png")
        print("URL", page.url)
        print("BODY", page.inner_text("body")[:2000].replace("\n", " | "))

        # Try click add mail account
        clicked = False
        for text in [
            "E-Mail-Konto hinzufügen",
            "Add a mail account",
            "Weiteres Konto hinzufügen",
            "Add another email address",
            "E-Mail-Adresse hinzufügen",
        ]:
            loc = page.locator(f"text={text}")
            if loc.count():
                try:
                    loc.first.click(timeout=3000)
                    clicked = True
                    print("clicked", text)
                    break
                except Exception as e:
                    print("click fail", text, e)

        page.wait_for_timeout(2500)
        shot(page, "gmail_05_add.png")

        # popup / new page?
        pages = context.pages
        dlg = pages[-1] if len(pages) > 1 else page
        print("pages", len(pages), "dlg url", dlg.url)

        # fill email address in add dialog
        for sel in ['input[type="email"]', 'input[name="Email"]', 'input[type="text"]']:
            loc = dlg.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.fill(MAIL_ADDR)
                print("filled addr via", sel)
                break

        for sel in ['input[type="submit"]', 'button:has-text("Weiter")', 'button:has-text("Next")', 'input[value="Next"]']:
            loc = dlg.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                print("next via", sel)
                break

        page.wait_for_timeout(3000)
        shot(page, "gmail_06_step2.png")
        shot(dlg, "gmail_06_dlg.png")

        # Choose IMAP / import options — Gmail often offers POP only in classic flow
        for text in ["POP3", "IMAP", "E-Mails von meinem anderen Konto", "Import emails"]:
            loc = dlg.locator(f"text={text}")
            if loc.count():
                print("option visible", text)

        # Fill username/password/server if present
        for label, value in [
            ("Username", MAIL_ADDR),
            ("Benutzername", MAIL_ADDR),
            ("Password", MAIL_PASS),
            ("Passwort", MAIL_PASS),
            ("POP Server", "imap.ionos.de"),
            ("Server", "imap.ionos.de"),
        ]:
            pass

        inputs = dlg.locator("input")
        print("input count", inputs.count())
        for i in range(min(inputs.count(), 12)):
            el = inputs.nth(i)
            try:
                name = el.get_attribute("name") or ""
                typ = el.get_attribute("type") or ""
                ph = el.get_attribute("placeholder") or ""
                print(f"  input[{i}] type={typ} name={name} ph={ph}")
            except Exception:
                pass

        browser.close()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
