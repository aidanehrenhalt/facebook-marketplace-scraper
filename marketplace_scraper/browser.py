from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .utils import ensure_directory

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page
else:
    BrowserContext = Any
    Page = Any

DEFAULT_PROFILE_DIR = Path("fb_profile")
MARKETPLACE_HOME_URL = "https://www.facebook.com/marketplace/"
FACEBOOK_URL = "https://www.facebook.com/"


class SessionExpiredError(RuntimeError):
    """Raised when the saved Facebook session is no longer valid."""


class BrowserSession:
    def __init__(self, profile_dir: Path | str = DEFAULT_PROFILE_DIR, headless: bool = True):
        self.profile_dir = Path(profile_dir)
        self.headless = headless
        self._playwright = None
        self.context: BrowserContext | None = None

    def __enter__(self) -> "BrowserSession":
        from playwright.sync_api import sync_playwright

        ensure_directory(self.profile_dir)
        self._playwright = sync_playwright().start()
        self.context = self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            headless=self.headless,
            args=[
                "--no-first-run",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.context is not None:
            self.context.close()
            self.context = None
        if self._playwright is not None:
            self._playwright.stop()
            self._playwright = None

    def page(self) -> Page:
        if self.context is None:
            raise RuntimeError("Browser session has not been started.")
        if self.context.pages:
            return self.context.pages[0]
        return self.context.new_page()


def is_login_page(page: Page) -> bool:
    current_url = page.url.lower()
    if "login" in current_url or "checkpoint" in current_url:
        return True

    for selector in ('input[name="email"]', 'input[data-testid="royal_email"]', 'button[name="login"]'):
        try:
            if page.locator(selector).count() > 0:
                return True
        except Exception:
            continue
    return False


def has_authenticated_cookie_names(cookie_names: set[str]) -> bool:
    return "c_user" in cookie_names and "xs" in cookie_names


def has_authenticated_session(page: Page) -> bool:
    try:
        cookies = page.context.cookies([FACEBOOK_URL, MARKETPLACE_HOME_URL])
    except Exception:
        cookies = []

    cookie_names = {cookie.get("name") for cookie in cookies}
    return has_authenticated_cookie_names(cookie_names)


def wait_for_marketplace_ready(page: Page, timeout_seconds: int = 600) -> None:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            if not has_authenticated_session(page):
                page.wait_for_timeout(2000)
                continue

            if "marketplace" not in page.url.lower():
                page.goto(MARKETPLACE_HOME_URL, wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
        except Exception:
            page.wait_for_timeout(1500)
            continue

        if has_authenticated_session(page) and not is_login_page(page):
            return

        time.sleep(2)

    raise SessionExpiredError(
        "Facebook login was not completed within the allowed time. "
        "Run the login command again and complete the browser login."
    )


def bootstrap_login(profile_dir: Path | str = DEFAULT_PROFILE_DIR) -> Path:
    profile_path = Path(profile_dir)
    with BrowserSession(profile_path, headless=False) as session:
        page = session.page()
        page.goto(MARKETPLACE_HOME_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)

        if has_authenticated_session(page):
            print("Existing Facebook Marketplace session detected.")
        elif is_login_page(page):
            print("Manual Facebook login required. Complete login in the opened Chromium window.")
        else:
            print(
                "Browser opened, but no authenticated Facebook session was detected yet. "
                "Log in manually in the Chromium window."
            )

        wait_for_marketplace_ready(page)
        print(f"Facebook Marketplace session saved in {profile_path}.")

    return profile_path


def require_marketplace_session(page: Page) -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    try:
        page.goto(MARKETPLACE_HOME_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
    except PlaywrightTimeoutError:
        page.wait_for_timeout(1500)

    if not has_authenticated_session(page) or is_login_page(page):
        raise SessionExpiredError(
            "Facebook session is not authenticated. "
            "Run `python -m marketplace_scraper login` to refresh the saved session."
        )
