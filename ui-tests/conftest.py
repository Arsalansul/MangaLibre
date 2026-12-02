import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, Playwright, sync_playwright


BASE_URL = os.getenv("UI_BASE_URL", "http://127.0.0.1")
ARTIFACTS_DIR = Path(os.getenv("UI_ARTIFACTS_DIR", "test-results/playwright"))
HEADLESS = os.getenv("UI_HEADLESS", "true").strip().lower() not in {"0", "false", "no"}
SLOW_MO = max(0, int(os.getenv("UI_SLOW_MO", "0")))
BROWSER_CHANNEL = os.getenv("UI_BROWSER_CHANNEL") or None


def pytest_runtest_makereport(item, call):
    if call.when == "call":
        item.rep_call = pytest.TestReport.from_item_and_call(item, call)


@pytest.fixture(scope="session")
def playwright_instance() -> Playwright:
    with sync_playwright() as playwright:
        yield playwright


@pytest.fixture(scope="session")
def browser(playwright_instance: Playwright) -> Browser:
    browser = playwright_instance.chromium.launch(
        channel=BROWSER_CHANNEL,
        headless=HEADLESS,
        slow_mo=SLOW_MO,
    )
    yield browser
    browser.close()


@pytest.fixture
def page(browser: Browser, request) -> Page:
    context = browser.new_context(
        base_url=BASE_URL,
        locale="ru-RU",
        viewport={"width": 1440, "height": 1000},
    )
    context.add_init_script("localStorage.setItem('ui_locale', 'ru')")
    context.tracing.start(screenshots=True, snapshots=True, sources=True)
    page = context.new_page()

    yield page

    failed = getattr(request.node, "rep_call", None)
    failed = bool(failed and failed.failed)
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "-", request.node.name)
    if failed:
        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=ARTIFACTS_DIR / f"{slug}.png", full_page=True)
        context.tracing.stop(path=ARTIFACTS_DIR / f"{slug}-trace.zip")
    else:
        context.tracing.stop()
    context.close()
