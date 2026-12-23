"""Take the README's pictures from the demo school. Run by the Screenshots workflow:

python manage.py seed_demo && python manage.py runserver &
python tests/browser/screenshots.py
"""

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE_URL", "http://localhost:8000")
OUT = Path(__file__).resolve().parents[2] / "docs"


def sign_in(browser, username, **options):
    context = browser.new_context(base_url=BASE, locale="en-GB", device_scale_factor=2, **options)
    page = context.new_page()
    page.goto("/sign-in/")
    page.get_by_label("Username").fill(username)
    page.get_by_label("Password").fill("examhall-demo")
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_load_state()
    return page


def save(page, name, **options):
    page.evaluate("document.fonts.ready")
    page.wait_for_timeout(400)
    page.screenshot(path=OUT / f"{name}.png", **options)


def main():
    OUT.mkdir(exist_ok=True)
    desk = {"viewport": {"width": 1180, "height": 780}}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")

        student = sign_in(browser, "aiman", **desk)
        student.get_by_role("link", name="Get ready").click()
        student.wait_for_load_state()
        save(student, "ready")
        student.get_by_role("button", name="Start the exam").click()
        student.wait_for_selector("html[data-ready]")
        student.locator(".option").nth(1).click()
        for box in student.locator("input.answer-box").all()[:2]:
            box.fill("3")
        student.get_by_label("Check this again later").nth(2).check()
        student.wait_for_timeout(1500)
        student.evaluate("window.scrollTo(0, 0)")
        save(student, "exam")
        student.context.set_offline(True)
        student.locator(".option").nth(0).click()
        student.get_by_text("No connection").wait_for()
        save(student, "offline")
        student.context.set_offline(False)

        phone = sign_in(browser, "farhan", viewport={"width": 390, "height": 780}, is_mobile=True, has_touch=True)
        phone.get_by_role("link", name="Go back to it").click()
        phone.wait_for_selector("html[data-ready]")
        save(phone, "phone")
        phone.goto("/my-exams/")
        phone.get_by_role("link", name="Motion and forces").click()
        save(phone, "result")

        teacher = sign_in(browser, "omar", **desk)
        save(teacher, "today")
        teacher.get_by_role("link", name="Forces: practice paper").first.click()
        teacher.wait_for_load_state()
        save(teacher, "monitor")
        teacher.goto("/teaching/")
        teacher.get_by_role("link", name="How it went").click()
        teacher.wait_for_load_state()
        save(teacher, "statistics")
        teacher.get_by_text("Students who did well overall did worse here").scroll_into_view_if_needed()
        teacher.evaluate("window.scrollBy(0, 260)")
        save(teacher, "wrong-key")
        teacher.get_by_role("link", name="Correct the key").first.click()
        teacher.wait_for_load_state()
        save(teacher, "correct-key")
        teacher.goto("/banks/")
        teacher.get_by_role("link", name="Motion and forces").click()
        teacher.wait_for_load_state()
        save(teacher, "bank")

        biology = sign_in(browser, "hina", **desk)
        biology.get_by_role("link", name="Mark ").first.click()
        biology.get_by_role("link", name="Question 2").click()
        biology.wait_for_load_state()
        save(biology, "marking")
        biology.goto("/exams/")
        biology.get_by_role("link", name="weekly test").click()
        biology.wait_for_load_state()
        save(biology, "paper")
        browser.close()


if __name__ == "__main__":
    sys.exit(main())
