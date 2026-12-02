import re
from uuid import uuid4

from playwright.sync_api import Page, expect


def open_ready(page: Page, path: str) -> None:
    page.goto(path, wait_until="domcontentloaded")
    page.wait_for_load_state("networkidle")


def test_public_catalog_and_search_are_reachable(page: Page) -> None:
    open_ready(page, "/catalog")
    expect(page.get_by_role("heading", name="Каталог", exact=True)).to_be_visible()

    open_ready(page, "/search")
    expect(page.get_by_role("heading", name="Поиск", exact=True)).to_be_visible()
    expect(page.get_by_text("Введите запрос в строку поиска")).to_be_visible()


def test_guest_library_preserves_the_return_path(page: Page) -> None:
    open_ready(page, "/library")
    main = page.get_by_role("main")
    expect(main.get_by_text("Войдите, чтобы увидеть свою библиотеку")).to_be_visible()

    main.get_by_role("link", name="Войти").click()
    page.wait_for_url("**/login?next=%2Flibrary")
    expect(page.get_by_role("heading", name="С возвращением")).to_be_visible()


def test_bad_credentials_show_an_actionable_error(page: Page) -> None:
    open_ready(page, "/login")
    page.get_by_label("Имя пользователя").fill("missing-reader")
    page.get_by_label("Пароль").fill("definitely-wrong")
    page.get_by_role("button", name="Войти", exact=True).click()

    expect(page.get_by_text("Неверное имя пользователя или пароль", exact=True)).to_be_visible()
    expect(page).to_have_url(re.compile(r"/login$"))


def test_registration_session_reload_and_logout(page: Page) -> None:
    suffix = uuid4().hex[:10]
    username = f"smoke_{suffix}"

    open_ready(page, "/login?mode=register&next=%2Flibrary")
    expect(page.get_by_role("heading", name="Создать аккаунт")).to_be_visible()
    page.get_by_label("Имя пользователя").fill(username)
    page.get_by_label("Email").fill(f"{username}@example.com")
    page.locator('input[name="password"]').fill("Smoke-pass-2026")
    page.get_by_label("Повторите пароль").fill("Smoke-pass-2026")
    for checkbox in page.get_by_role("checkbox").all():
        checkbox.check()
    page.get_by_role("button", name="Создать аккаунт", exact=True).click()

    page.wait_for_url(re.compile(r"/(?:onboarding/recommendations|library)(?:\?|$)"))
    if "/onboarding/recommendations" in page.url:
        expect(page.get_by_role("heading", name="Какие истории вам близки?")).to_be_visible()
        page.get_by_role("button", name="Пропустить").click()
        page.wait_for_url("**/library")

    expect(page.get_by_role("heading", name="📚 Моя библиотека")).to_be_visible()
    expect(page.get_by_role("link", name=f"Профиль пользователя {username}")).to_be_visible()

    page.reload(wait_until="domcontentloaded")
    page.wait_for_load_state("networkidle")
    expect(page.get_by_role("link", name=f"Профиль пользователя {username}")).to_be_visible()

    page.get_by_role("button", name="Выйти").click()
    page.wait_for_url("**/")
    open_ready(page, "/library")
    expect(page.get_by_text("Войдите, чтобы увидеть свою библиотеку")).to_be_visible()
