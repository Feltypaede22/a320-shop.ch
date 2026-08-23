"""Restart Chrome with debugging, then add info@ via Gmail settings."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import paramiko
from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
PROFILE = Path(os.environ["LOCALAPPDATA"]) / "Google" / "Chrome" / "User Data"
MAIL_ADDR = "info@a320-shop.ch"


def get_mail_password() -> str:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        "217.160.54.240", 22, "root", "0tVBsArHqgvvafn",
        timeout=40, allow_agent=False, look_for_keys=False,
    )
    sftp = client.open_sftp()
    with sftp.open("/etc/a320-pedestal-shop-smtp.json", "r") as f:
        data = json.loads(f.read().decode("utf-8"))
    sftp.close()
    client.close()
    return data["SMTP_PASSWORD"]


def shot(page, name: str) -> None:
    page.screenshot(path=str(OUT / name), full_page=True)
    print("SHOT", name, page.url[:120])


def restart_chrome_debug() -> None:
    print("Stopping Chrome…")
    subprocess.run(["taskkill", "/F", "/IM", "chrome.exe", "/T"], capture_output=True)
    time.sleep(2)
    args = [
        str(CHROME),
        "--remote-debugging-port=9222",
        f"--user-data-dir={PROFILE}",
        "--profile-directory=Default",
        "https://mail.google.com/mail/u/0/#settings/accounts",
    ]
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("Chrome started with debug port")
    time.sleep(6)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    mail_pass = get_mail_password()
    restart_chrome_debug()

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://mail.google.com/mail/u/0/#settings/accounts", wait_until="domcontentloaded", timeout=120000)
        page.wait_for_timeout(5000)
        shot(page, "gadd_01.png")
        print("title", page.title())
        print("url", page.url)

        # Detect login wall
        if "accounts.google.com" in page.url and "signin" in page.url:
            print("NOT_LOGGED_IN — please log into Gmail in the opened Chrome, then tell me to retry.")
            shot(page, "gadd_need_login.png")
            return 2

        # Scroll settings
        page.wait_for_timeout(2000)
        body = page.inner_text("body")[:2500]
        print("BODY", body.replace("\n", " | ")[:1200])

        # Click "Add a mail account" / German
        for text in [
            "E-Mail-Konto hinzufügen",
            "Add a mail account",
            "Weiteres Konto hinzufügen",
        ]:
            loc = page.get_by_text(text, exact=False)
            if loc.count():
                print("found", text, loc.count())
                loc.first.click()
                page.wait_for_timeout(2000)
                break

        # Popup may be a new page
        page.wait_for_timeout(1500)
        pages = context.pages
        dlg = pages[-1]
        print("pages", len(pages), "dlg", dlg.url)
        shot(dlg, "gadd_02_dlg.png")

        # Email field
        filled = False
        for sel in ['input[type="email"]', 'input[name="Email"]', 'input[type="text"]']:
            loc = dlg.locator(sel)
            if loc.count():
                try:
                    loc.first.fill(MAIL_ADDR, timeout=3000)
                    filled = True
                    print("filled email", sel)
                    break
                except Exception as e:
                    print("fill fail", sel, e)
        if not filled:
            # contenteditable / name Email
            loc = dlg.locator("input").first
            if loc.count():
                loc.fill(MAIL_ADDR)
                filled = True

        for sel in [
            'input[type="submit"]',
            'input[value="Next"]',
            'input[value="Weiter"]',
            'button:has-text("Next")',
            'button:has-text("Weiter")',
        ]:
            loc = dlg.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                print("clicked", sel)
                break

        page.wait_for_timeout(3000)
        shot(dlg, "gadd_03.png")

        # Prefer POP import (Gmail classic)
        for text in [
            "E-Mails von meinem anderen Konto abrufen",
            "Import emails from my other account",
            "POP3",
        ]:
            loc = dlg.get_by_text(text, exact=False)
            if loc.count():
                try:
                    loc.first.click(timeout=2000)
                    print("chose", text)
                except Exception:
                    pass

        page.wait_for_timeout(1500)
        shot(dlg, "gadd_04.png")

        # Dump inputs
        for i in range(min(dlg.locator("input").count(), 15)):
            el = dlg.locator("input").nth(i)
            print(
                i,
                el.get_attribute("type"),
                el.get_attribute("name"),
                el.get_attribute("id"),
            )

        # Fill POP fields heuristically
        def fill_by_name_contains(substr: str, value: str) -> bool:
            for i in range(dlg.locator("input").count()):
                el = dlg.locator("input").nth(i)
                blob = " ".join(
                    [
                        el.get_attribute("name") or "",
                        el.get_attribute("id") or "",
                        el.get_attribute("aria-label") or "",
                    ]
                ).lower()
                if substr in blob:
                    try:
                        el.fill(value)
                        print("set", substr, "->", value if substr != "pass" else "***")
                        return True
                    except Exception as e:
                        print("set fail", substr, e)
            return False

        fill_by_name_contains("user", MAIL_ADDR)
        fill_by_name_contains("pass", mail_pass)
        fill_by_name_contains("pop", "pop.ionos.de")
        fill_by_name_contains("server", "pop.ionos.de")

        # Port 995
        for i in range(dlg.locator("input").count()):
            el = dlg.locator("input").nth(i)
            name = (el.get_attribute("name") or "").lower()
            if "port" in name:
                el.fill("995")
                print("port 995")

        # SSL checkbox
        for i in range(dlg.locator('input[type="checkbox"]').count()):
            el = dlg.locator('input[type="checkbox"]').nth(i)
            try:
                if not el.is_checked():
                    el.check()
            except Exception:
                pass

        # Submit
        for sel in [
            'input[type="submit"]',
            'button:has-text("Konto hinzufügen")',
            'button:has-text("Add Account")',
            'button:has-text("Add")',
            'input[value*="Add"]',
            'input[value*="Hinzu"]',
        ]:
            loc = dlg.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                print("submit", sel)
                break

        page.wait_for_timeout(4000)
        shot(dlg, "gadd_05_done.png")
        print("DLG_TEXT", dlg.inner_text("body")[:1500].replace("\n", " | "))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
