"""Connect to open Chrome CDP and add info@ to Gmail."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import paramiko
from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")
MAIL_ADDR = "info@a320-shop.ch"


def mail_pass() -> str:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
    sftp = c.open_sftp()
    with sftp.open("/etc/a320-pedestal-shop-smtp.json", "r") as f:
        data = json.loads(f.read().decode())
    sftp.close()
    c.close()
    return data["SMTP_PASSWORD"]


def shot(page, name: str) -> None:
    try:
        page.screenshot(path=str(OUT / name), full_page=True)
        print("SHOT", name, (page.url or "")[:100])
    except Exception as e:
        print("shot fail", e)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    pw = mail_pass()
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
        context = browser.contexts[0]
        page = None
        for pg in context.pages:
            u = pg.url or ""
            if "mail.google.com" in u or "accounts.google" in u:
                page = pg
                break
        if page is None:
            page = context.new_page()
        page.bring_to_front()
        page.goto("https://mail.google.com/mail/u/0/#settings/accounts", wait_until="domcontentloaded", timeout=120000)
        page.wait_for_timeout(6000)
        shot(page, "gadd_live_01.png")
        print("URL", page.url)
        print("TITLE", page.title())
        txt = page.inner_text("body")[:2000]
        print("BODY", txt.replace("\n", " | ")[:1000])

        if "accounts.google.com" in page.url and ("signin" in page.url or "ServiceLogin" in page.url):
            print("NEED_LOGIN")
            return 2

        # Find add mail link - often in iframe or settings table
        clicked = False
        for frame in page.frames:
            for text in ["E-Mail-Konto hinzufügen", "Add a mail account"]:
                loc = frame.get_by_text(text, exact=False)
                if loc.count():
                    try:
                        loc.first.click(timeout=4000)
                        clicked = True
                        print("clicked in frame", text)
                        break
                    except Exception as e:
                        print("click err", e)
            if clicked:
                break
        if not clicked:
            for text in ["E-Mail-Konto hinzufügen", "Add a mail account"]:
                loc = page.get_by_text(text, exact=False)
                if loc.count():
                    loc.first.click()
                    clicked = True
                    print("clicked page", text)
                    break

        page.wait_for_timeout(2500)
        # dialog is often popup window
        dlg = context.pages[-1]
        print("pages", len(context.pages), "dlg", dlg.url)
        shot(dlg, "gadd_live_02.png")

        # Step 1: email
        for sel in ['input[name="Email"]', 'input[type="email"]', 'input[type="text"]']:
            loc = dlg.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.fill(MAIL_ADDR)
                print("email filled", sel)
                break
        for sel in ['input[type="submit"]', 'input[name="Next"]', 'input[value="Next"]', 'input[value="Weiter"]']:
            loc = dlg.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                print("next1", sel)
                break
        dlg.wait_for_timeout(2500)
        shot(dlg, "gadd_live_03.png")

        # Choose POP retrieve
        for text in [
            "E-Mails von meinem anderen Konto abrufen",
            "Import emails from my other account (POP3)",
            "POP3",
        ]:
            loc = dlg.get_by_text(text, exact=False)
            if loc.count():
                try:
                    loc.first.click(timeout=2000)
                    print("option", text)
                except Exception:
                    pass
        # sometimes radio
        radios = dlg.locator('input[type="radio"]')
        if radios.count() >= 1:
            try:
                radios.first.check()
            except Exception:
                radios.first.click()
        for sel in ['input[type="submit"]', 'input[value="Next"]', 'input[value="Weiter"]']:
            loc = dlg.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                print("next2", sel)
                break
        dlg.wait_for_timeout(2500)
        shot(dlg, "gadd_live_04.png")

        # Fill POP form
        def set_input(name_part: str, value: str) -> None:
            for i in range(dlg.locator("input").count()):
                el = dlg.locator("input").nth(i)
                blob = f"{el.get_attribute('name') or ''} {el.get_attribute('id') or ''} {el.get_attribute('aria-label') or ''}".lower()
                if name_part in blob:
                    typ = (el.get_attribute("type") or "").lower()
                    if typ in ("hidden", "checkbox", "radio", "submit"):
                        continue
                    el.fill(value)
                    print("set", name_part)
                    return

        set_input("user", MAIL_ADDR)
        set_input("pass", pw)
        set_input("pop", "pop.ionos.de")
        # if server field separate
        for i in range(dlg.locator("input").count()):
            el = dlg.locator("input").nth(i)
            name = (el.get_attribute("name") or "").lower()
            typ = (el.get_attribute("type") or "").lower()
            print("IN", i, typ, name, el.get_attribute("id"))
            if "port" in name:
                el.fill("995")
            if name in ("popserver", "server", "pop_server"):
                el.fill("pop.ionos.de")

        # SSL
        for i in range(dlg.locator('input[type="checkbox"]').count()):
            el = dlg.locator('input[type="checkbox"]').nth(i)
            try:
                el.check()
            except Exception:
                pass

        for sel in [
            'input[type="submit"]',
            'input[value*="Add"]',
            'input[value*="Hinzu"]',
            'input[value*="Konto"]',
        ]:
            loc = dlg.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                print("submit", sel)
                break

        dlg.wait_for_timeout(5000)
        shot(dlg, "gadd_live_05.png")
        print("RESULT", dlg.inner_text("body")[:2000].replace("\n", " | "))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
