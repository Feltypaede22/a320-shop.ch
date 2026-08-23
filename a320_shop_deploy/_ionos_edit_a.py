"""Change existing A @ record of a320-shop.ch to VPS IPv4; drop placeholder AAAA."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EMAIL = "schmidpatrick081@gmail.com"
PASSWORD = "Wilkommen007."
OUT = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy")
VPS_IP = "217.160.54.240"


def shot(page, name: str) -> None:
    page.screenshot(path=str(OUT / name), full_page=True)
    print("shot", name, page.url)


def login(page) -> None:
    page.goto("https://login.ionos.de/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1800)
    loc = page.locator('button:has-text("Akzeptieren")')
    if loc.count():
        loc.first.click(force=True)
    page.locator('input[type="email"]').first.fill(EMAIL)
    page.locator('button:has-text("Weiter")').first.click(force=True)
    page.wait_for_selector('input[type="password"]', timeout=25000)
    page.locator('input[type="password"]').first.fill(PASSWORD)
    page.locator('button[type="submit"]').last.click(force=True)
    page.wait_for_timeout(4000)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(locale="de-DE", viewport={"width": 1500, "height": 950})
        page = context.new_page()
        login(page)
        page.goto(
            "https://mein.ionos.de/domain-dns-settings/a320-shop.ch",
            wait_until="domcontentloaded",
            timeout=45000,
        )
        page.wait_for_timeout(3000)
        shot(page, "ionos_40_dns.png")

        # Edit A @ 217.160.0.35
        a_row = page.locator("tr", has_text="217.160.0.35")
        print("a rows", a_row.count())
        a_row.first.locator('[title*="bearbeiten" i]').first.click(force=True)
        page.wait_for_timeout(3000)
        shot(page, "ionos_42_a_edit.png")
        print("edit url", page.url)
        print(page.inner_text("body")[:1500].replace("\n", " | "))
        inputs = page.locator("input:visible")
        print("visible inputs", inputs.count())
        for i in range(min(inputs.count(), 12)):
            try:
                val = inputs.nth(i).input_value()
            except Exception:
                val = "?"
            print("in", i, val)
            if val and "217.160" in val:
                inputs.nth(i).fill(VPS_IP)
                print("filled", VPS_IP)
        save = page.get_by_text("Speichern")
        print("save", save.count())
        if save.count():
            save.first.click(force=True)
            page.wait_for_timeout(4000)
            shot(page, "ionos_43_saved.png")
            print("after save", page.url)

        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
