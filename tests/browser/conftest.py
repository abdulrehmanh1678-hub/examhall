"""The real pages in a real Chrome. Needs PostgreSQL, because the browser and the test share the database."""

import os

import pytest
from playwright.sync_api import sync_playwright

# Playwright's own event loop makes Django think these tests are asynchronous.
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

# On the real clock: here the point is what browsers do while time passes.
from tests.conftest import *  # noqa: F403


class RealClock:
    def __init__(self):
        from django.utils import timezone

        self.time = timezone.now()


@pytest.fixture
def clock():
    return RealClock()


@pytest.fixture(scope="session")
def chrome():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL", "chrome"))
        yield browser
        browser.close()


@pytest.fixture
def visit(chrome, live_server):
    """visit(user, path) opens a page signed in as that user, and fails the test on any script error."""
    contexts, problems = [], []

    def open_page(user=None, path="/", context=None, **options):
        if context is None:
            context = chrome.new_context(base_url=live_server.url, locale="en-GB", **options)
            contexts.append(context)
        page = context.new_page()
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.on(
            "console",
            lambda message: problems.append(message.text) if "Content Security Policy" in message.text else None,
        )
        if user:
            page.goto("/sign-in/")
            page.get_by_label("Username").fill(user.username)
            page.get_by_label("Password").fill("a-good-password")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("**/my-exams/" if user.is_student else "**/teaching/")
        page.goto(path)
        return page

    yield open_page
    for context in contexts:
        context.close()
    assert not problems
