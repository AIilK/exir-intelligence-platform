"""Stage 20 browser scenario against an already-running isolated fixture evaluation."""

from getpass import getpass
import os
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright


def main():
    base = os.environ.get("P02_BROWSER_BASE", "http://127.0.0.1:5180").rstrip("/")
    target = urlparse(base)
    if target.scheme != "http" or target.hostname != "127.0.0.1" or target.path or target.username:
        raise RuntimeError("Verify the isolated fixture UI is running on IPv4 loopback")
    password = getpass("Fixture p02-hybrid password: ")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base + "/operations/hybrid")
        page.locator('input[autocomplete="username"]').fill("p02-hybrid")
        page.locator('input[autocomplete="current-password"]').fill(password)
        page.get_by_role("button", name="ورود", exact=True).click()
        expect(page.get_by_text("محیط ارزیابی · فقط دادهٔ ساختگی")).to_be_visible(timeout=15_000)
        expect(page.locator(".p02")).to_have_attribute("dir", "rtl")
        page.locator(".p02-tabs").get_by_role("link", name="چرخه عمر سفارش", exact=True).click()
        page.get_by_role("link", name="نمونه ۱۰۱").click()
        expect(page.get_by_text("نمونه ۸۰۱")).to_be_visible()
        expect(page.get_by_text("نمونه ۸۰۲")).to_be_visible()
        page.get_by_role("button", name="۶۰ از ۱۰۰ واحد").click()
        expect(page.get_by_text("۴۰", exact=True)).to_be_visible()
        page.get_by_label("اقدام بعدی", exact=True).fill("بررسی آزمایشی")
        page.get_by_role("button", name="ذخیرهٔ پیگیری").click()
        page.get_by_role("link", name="باز کردن پیگیری").click()
        page.get_by_role("button", name="بر عهده می‌گیرم").click()
        expect(page.get_by_text("بدون تخصیص")).to_have_count(0)
        page.get_by_text("پیش‌نویس مکاتبه", exact=True).click()
        page.get_by_role("button", name="ساخت پیش‌نویس محلی").click()
        expect(page.get_by_role("button", name="کپی نسخهٔ بازبینی‌شده")).to_have_count(0)
        page.get_by_role("button", name="نسخهٔ ذخیره‌شده را بازبینی کردم").click()
        expect(page.get_by_role("button", name="کپی نسخهٔ بازبینی‌شده")).to_be_visible()
        page.get_by_text("پیش‌نویس مکاتبه", exact=True).click()
        page.get_by_role("button", name="خروج", exact=True).click()
        expect(page.locator('input[autocomplete="username"]')).to_be_visible()
        expect(page.get_by_text("بررسی آزمایشی", exact=True)).to_have_count(0)
        browser.close()


if __name__ == "__main__":
    main()

