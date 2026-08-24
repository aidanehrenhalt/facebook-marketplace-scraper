from __future__ import annotations

import json
import random
import shlex
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .browser import (
    BrowserSession,
    DEFAULT_PROFILE_DIR,
    MARKETPLACE_HOME_URL,
    has_authenticated_session,
    is_login_page,
)
from .parser import (
    extract_listing_tokens,
    find_listing_location,
    find_listing_price_text,
    find_listing_url,
    find_marketplace_listings,
    find_title_candidates,
    parse_listing_details,
)
from .search_strategy import SearchPlan
from .utils import ensure_directory, extract_item_id


DEFAULT_OBSERVATION_DIR = Path("data/agent_observations")
MAX_OBSERVATION_LISTINGS = 25
SEARCH_INPUT_SELECTORS = (
    'input[placeholder*="Search Marketplace" i]',
    'input[aria-label*="Search Marketplace" i]',
    '[role="searchbox"]',
)


class BrowserControlError(RuntimeError):
    """Raised when the agent cannot safely complete a browser action."""


class ManualInterventionRequired(BrowserControlError):
    """Raised for login, checkpoint, challenge, or CAPTCHA screens."""


class ActionBudgetExceeded(BrowserControlError):
    """Raised before the configured low-volume action budget is exceeded."""


@dataclass(frozen=True)
class PacingPolicy:
    # These waits are deliberately short: Playwright already waits for the DOM
    # navigation boundary, so the additional pause is only a small, variable
    # human-paced settle period rather than a multi-second dwell on every item.
    action_delay_seconds: tuple[float, float] = (0.25, 0.55)
    navigation_settle_seconds: tuple[float, float] = (0.8, 1.5)
    detail_navigation_settle_seconds: tuple[float, float] = (0.35, 0.75)
    typing_delay_ms: tuple[int, int] = (35, 80)
    scroll_pixels: tuple[int, int] = (450, 850)
    max_actions: int = 60

    def validate(self) -> None:
        for name, bounds in (
            ("action delay", self.action_delay_seconds),
            ("navigation settle", self.navigation_settle_seconds),
            ("detail navigation settle", self.detail_navigation_settle_seconds),
            ("typing delay", self.typing_delay_ms),
            ("scroll distance", self.scroll_pixels),
        ):
            if bounds[0] < 0 or bounds[1] < bounds[0]:
                raise ValueError(f"Invalid {name} bounds: {bounds}")
        if self.max_actions <= 0:
            raise ValueError("Action budget must be greater than zero.")


@dataclass(frozen=True)
class ListingObservation:
    item_id: str
    listing_url: str
    title_guess: str | None
    price_text: str | None
    location_text: str | None
    tile_text: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["tile_text"] = list(self.tile_text)
        return payload


@dataclass(frozen=True)
class ListingDetailObservation:
    observed_at: str
    item_id: str
    listing_url: str
    detail_page_url: str
    title_guess: str | None
    price_text: str | None
    location_text: str | None
    seller_name: str | None
    description: str | None
    condition: str | None
    listed_age_text: str | None
    availability: str
    body_evidence: tuple[str, ...]
    detail_debug: dict[str, Any] = field(default_factory=dict)
    is_own_listing: bool = False
    ownership_evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["body_evidence"] = list(self.body_evidence)
        payload["ownership_evidence"] = list(self.ownership_evidence)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ListingDetailObservation":
        """Restore a cached observation without treating it as a new page view."""
        return cls(
            observed_at=str(payload["observed_at"]),
            item_id=str(payload["item_id"]),
            listing_url=str(payload["listing_url"]),
            detail_page_url=str(payload.get("detail_page_url") or payload["listing_url"]),
            title_guess=_optional_string(payload.get("title_guess")),
            price_text=_optional_string(payload.get("price_text")),
            location_text=_optional_string(payload.get("location_text")),
            seller_name=_optional_string(payload.get("seller_name")),
            description=_optional_string(payload.get("description")),
            condition=_optional_string(payload.get("condition")),
            listed_age_text=_optional_string(payload.get("listed_age_text")),
            availability=_optional_string(payload.get("availability")) or "unknown",
            body_evidence=tuple(str(item) for item in payload.get("body_evidence", ())),
            detail_debug=dict(payload.get("detail_debug", {})),
            is_own_listing=bool(payload.get("is_own_listing", False)),
            ownership_evidence=tuple(str(item) for item in payload.get("ownership_evidence", ())),
        )


@dataclass(frozen=True)
class PageObservation:
    observed_at: str
    query: str
    page_url: str
    listings: tuple[ListingObservation, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["listings"] = [listing.to_dict() for listing in self.listings]
        return payload


@dataclass(frozen=True)
class BrowserAction:
    timestamp: str
    action: str
    detail: str


@dataclass
class AgentBrowseReport:
    plan: SearchPlan
    observations: list[PageObservation] = field(default_factory=list)
    actions: list[BrowserAction] = field(default_factory=list)
    stopped_reason: str = "completed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "plan": self.plan.to_dict(),
            "observations": [observation.to_dict() for observation in self.observations],
            "actions": [asdict(action) for action in self.actions],
            "stopped_reason": self.stopped_reason,
        }


class MarketplaceAgentBrowser:
    """Small, reviewable browser action surface for a low-volume shopping agent."""

    def __init__(
        self,
        profile_dir: Path | str = DEFAULT_PROFILE_DIR,
        *,
        headless: bool = False,
        pacing: PacingPolicy | None = None,
        random_seed: int | None = None,
    ):
        self.profile_dir = Path(profile_dir)
        self.headless = headless
        self.pacing = pacing or PacingPolicy()
        self.pacing.validate()
        self.random = random.Random(random_seed)
        self.session: BrowserSession | None = None
        self.page: Any = None
        self.actions: list[BrowserAction] = []

    def __enter__(self) -> "MarketplaceAgentBrowser":
        self.session = BrowserSession(self.profile_dir, headless=self.headless)
        self.session.__enter__()
        self.page = self.session.page()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.session is not None:
            self.session.__exit__(exc_type, exc, tb)
        self.session = None
        self.page = None

    def open_marketplace(self) -> None:
        self._act("navigate", MARKETPLACE_HOME_URL)
        self.page.goto(MARKETPLACE_HOME_URL, wait_until="domcontentloaded", timeout=30000)
        self._settle(navigation=True)
        self._require_ready()

    def search(self, query: str) -> None:
        self._require_ready()
        search_input = self._first_visible_locator(SEARCH_INPUT_SELECTORS)
        if search_input is None:
            raise BrowserControlError(
                "Marketplace search input was not found. The page layout may have changed; "
                "no direct-URL fallback was attempted."
            )
        self._act("search", query)
        self._click_search_input(search_input)
        try:
            self._settle()
            search_input.fill("")
            typing_delay = self.random.randint(*self.pacing.typing_delay_ms)
            search_input.press_sequentially(query, delay=typing_delay)
            self._settle()
            search_input.press("Enter")
        except Exception as exc:
            raise BrowserControlError(
                "Marketplace search input stopped accepting keyboard interaction; "
                "the agent stopped without attempting a direct search URL."
            ) from exc
        self._settle(navigation=True)
        self._require_ready()

    def _click_search_input(self, search_input: Any) -> None:
        """Focus search like a user, dismissing one transient modal if necessary."""
        try:
            search_input.click(timeout=5000)
            return
        except Exception:
            # Facebook can retain a dismissible dialog or menu over Marketplace
            # after restoring a browser profile. Escape is the least invasive
            # user-level way to close it; never force-click through an overlay.
            self._act("dismiss_overlay", "Escape before Marketplace search")
            try:
                self.page.keyboard.press("Escape")
                self._settle()
                self._require_ready()
                search_input.click(timeout=5000)
                return
            except (ManualInterventionRequired, ActionBudgetExceeded):
                raise
            except Exception as exc:
                raise BrowserControlError(
                    "Marketplace search remained covered after one Escape dismissal attempt. "
                    "The agent stopped instead of force-clicking through the overlay."
                ) from exc

    def scroll_results(self) -> None:
        self._require_ready()
        distance = self.random.randint(*self.pacing.scroll_pixels)
        self._act("scroll", str(distance))
        self.page.mouse.wheel(0, distance)
        self._settle()

    def observe(self, query: str, *, limit: int = 12) -> PageObservation:
        self._require_ready()
        if not 1 <= limit <= MAX_OBSERVATION_LISTINGS:
            raise ValueError(f"Observation limit must be between 1 and {MAX_OBSERVATION_LISTINGS}.")
        self._act("observe", f"query={query!r} limit={limit}")
        listings = parse_visible_listing_observations(self.page.content(), limit=limit)
        return PageObservation(
            observed_at=datetime.now(timezone.utc).isoformat(),
            query=query,
            page_url=self.page.url,
            listings=tuple(listings),
        )

    def open_listing(self, listing: ListingObservation) -> None:
        self._act("open_listing", listing.item_id)
        self.page.goto(listing.listing_url, wait_until="domcontentloaded", timeout=30000)
        self._settle(navigation=True, detail=True)
        self._require_ready()

    def inspect_listing(
        self,
        listing: ListingObservation,
        *,
        evidence_limit: int = 40,
    ) -> ListingDetailObservation:
        """Inspect one detail page and return to the current results page.

        Opening and returning are both reserved against the action budget before
        navigation starts. A login or checkpoint stops immediately and remains
        visible for manual intervention instead of being navigated away from.
        """
        if evidence_limit <= 0:
            raise ValueError("Detail evidence limit must be greater than zero.")
        self._require_ready()
        self._require_action_capacity(2, operation="inspect a listing and return to results")
        results_url = str(getattr(self.page, "url", ""))
        detail_page_ready = False
        navigation_started = False
        manual_stop = False
        try:
            navigation_started = True
            self.open_listing(listing)
            detail_page_ready = True
            return parse_listing_detail_observation(
                listing,
                self.page.content(),
                detail_page_url=str(getattr(self.page, "url", listing.listing_url)),
                evidence_limit=evidence_limit,
            )
        except ManualInterventionRequired:
            manual_stop = True
            raise
        finally:
            current_url = str(getattr(self.page, "url", ""))
            should_return = not manual_stop and (
                detail_page_ready
                or (navigation_started and bool(results_url) and current_url != results_url)
            )
            if should_return:
                self.go_back(expected_url=results_url)

    def go_back(self, *, expected_url: str | None = None) -> None:
        self._act("go_back", "")
        self.page.go_back(wait_until="domcontentloaded", timeout=30000)
        self._settle(navigation=True, detail=True)
        self._require_ready()
        returned_url = str(getattr(self.page, "url", ""))
        if expected_url and returned_url != expected_url:
            raise BrowserControlError(
                "Browser history did not return to the expected Marketplace results page; "
                "stopping before another action."
            )

    def _first_visible_locator(self, selectors: tuple[str, ...]) -> Any | None:
        for selector in selectors:
            try:
                locator = self.page.locator(selector).first
                if locator.count() and locator.is_visible():
                    return locator
            except Exception:
                continue
        return None

    def _require_ready(self) -> None:
        url = str(getattr(self.page, "url", "")).lower()
        intervention_tokens = ("login", "checkpoint", "challenge", "captcha", "two_step_verification")
        if any(token in url for token in intervention_tokens) or is_login_page(self.page):
            raise ManualInterventionRequired(
                "Facebook requires manual login or checkpoint handling in the visible browser. "
                "The agent will not bypass it."
            )
        if not has_authenticated_session(self.page):
            raise ManualInterventionRequired(
                "No authenticated Facebook session was detected. Run the login command and complete it manually."
            )

    def _act(self, action: str, detail: str) -> None:
        self._require_action_capacity(1)
        self.actions.append(
            BrowserAction(
                timestamp=datetime.now(timezone.utc).isoformat(),
                action=action,
                detail=detail,
            )
        )

    def _require_action_capacity(self, required: int, *, operation: str | None = None) -> None:
        remaining = self.pacing.max_actions - len(self.actions)
        if remaining >= required:
            return
        context = f" to {operation}" if operation else ""
        raise ActionBudgetExceeded(
            f"Stopped before using {required} browser action(s){context}; "
            f"{remaining} of {self.pacing.max_actions} action(s) remain."
        )

    def _settle(self, *, navigation: bool = False, detail: bool = False) -> None:
        if detail:
            bounds = self.pacing.detail_navigation_settle_seconds
        elif navigation:
            bounds = self.pacing.navigation_settle_seconds
        else:
            bounds = self.pacing.action_delay_seconds
        milliseconds = round(self.random.uniform(*bounds) * 1000)
        self.page.wait_for_timeout(milliseconds)


def parse_visible_listing_observations(html: str, *, limit: int = 12) -> list[ListingObservation]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    observations: list[ListingObservation] = []
    for node in find_marketplace_listings(soup):
        listing_url = find_listing_url(node)
        item_id = extract_item_id(listing_url)
        if not listing_url or not item_id:
            continue
        tokens = extract_listing_tokens(node)
        price_text = find_listing_price_text(tokens)
        title_candidates = find_title_candidates(node, tokens)
        title_guess = title_candidates[0] if title_candidates else None
        observations.append(
            ListingObservation(
                item_id=item_id,
                listing_url=listing_url,
                title_guess=title_guess,
                price_text=price_text,
                location_text=find_listing_location(tokens, title_guess, price_text),
                tile_text=tuple(tokens),
            )
        )
        if len(observations) >= limit:
            break
    return observations


def parse_listing_detail_observation(
    listing: ListingObservation,
    html: str,
    *,
    detail_page_url: str | None = None,
    evidence_limit: int = 40,
) -> ListingDetailObservation:
    """Build a structured detail observation from captured page HTML."""
    if evidence_limit <= 0:
        raise ValueError("Detail evidence limit must be greater than zero.")
    details = parse_listing_details(html)
    detail_debug = details.get("detail_debug")
    ownership_evidence = extract_ownership_evidence(html)
    return ListingDetailObservation(
        observed_at=datetime.now(timezone.utc).isoformat(),
        item_id=listing.item_id,
        listing_url=listing.listing_url,
        detail_page_url=detail_page_url or listing.listing_url,
        title_guess=listing.title_guess,
        price_text=listing.price_text,
        location_text=listing.location_text,
        seller_name=_optional_string(details.get("seller_name")),
        description=_optional_string(details.get("description")),
        condition=_optional_string(details.get("condition")),
        listed_age_text=_optional_string(details.get("listed_age_text")),
        availability=_optional_string(details.get("availability")) or "unknown",
        body_evidence=extract_detail_body_evidence(html, limit=evidence_limit),
        detail_debug=dict(detail_debug) if isinstance(detail_debug, dict) else {},
        is_own_listing=bool(ownership_evidence),
        ownership_evidence=ownership_evidence,
    )


def extract_ownership_evidence(html: str) -> tuple[str, ...]:
    """Find owner-only listing controls, not guesses based on product text.

    Marketplace exposes these controls only to the listing owner.  We require
    a specific owner-only command; a generic standalone ``Edit`` is purposely
    not enough evidence because that label can occur in unrelated UI.
    """
    from bs4 import BeautifulSoup

    markers = (
        "mark as sold",
        "mark as pending",
        "mark out of stock",
        "boost listing",
        "edit listing",
    )
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one('[role="main"]') or soup.body or soup
    values: list[str] = []
    for element in root.select("button, [role='button'], a"):
        text = " ".join(element.stripped_strings)
        for attribute in ("aria-label", "title"):
            attribute_value = element.get(attribute)
            if isinstance(attribute_value, str):
                text = f"{text} {attribute_value}".strip()
        normalized = " ".join(text.casefold().split())
        for marker in markers:
            if marker in normalized and marker not in values:
                values.append(marker)
    return tuple(values)


def extract_detail_body_evidence(html: str, *, limit: int = 40) -> tuple[str, ...]:
    """Return bounded, de-duplicated visible body strings as inspection evidence."""
    if limit <= 0:
        raise ValueError("Detail evidence limit must be greater than zero.")
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for element in soup.select("script, style, noscript"):
        element.decompose()
    body = soup.select_one('[role="main"]') or soup.body or soup
    evidence: list[str] = []
    seen: set[str] = set()
    trailing_section_markers = {
        "related searches",
        "sponsored",
        "today's picks",
        "today’s picks",
    }
    for raw_value in body.stripped_strings:
        value = " ".join(raw_value.split())
        key = value.casefold()
        if key in trailing_section_markers:
            break
        if not value or key in seen:
            continue
        evidence.append(value)
        seen.add(key)
        if len(evidence) >= limit:
            break
    return tuple(evidence)


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def browse_search_plan(
    plan: SearchPlan,
    *,
    profile_dir: Path | str = DEFAULT_PROFILE_DIR,
    headless: bool = False,
    max_steps: int = 3,
) -> AgentBrowseReport:
    """Execute a reviewed plan with bounded observation; never contacts sellers."""
    if max_steps <= 0:
        raise ValueError("Maximum browse steps must be greater than zero.")
    report = AgentBrowseReport(plan=plan)
    try:
        with MarketplaceAgentBrowser(profile_dir, headless=headless) as browser:
            browser.open_marketplace()
            for step in plan.steps[:max_steps]:
                browser.search(step.query)
                report.observations.append(browser.observe(step.query, limit=step.candidate_budget))
                browser.scroll_results()
                report.observations.append(browser.observe(step.query, limit=step.candidate_budget))
            report.actions = list(browser.actions)
    except BrowserControlError as exc:
        report.stopped_reason = str(exc)
        if "browser" in locals():
            report.actions = list(browser.actions)
    return report


def write_browse_report(
    report: AgentBrowseReport,
    output_dir: Path | str = DEFAULT_OBSERVATION_DIR,
) -> Path:
    directory = ensure_directory(Path(output_dir))
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    path = directory / f"{timestamp}_agent-observations.json"
    with path.open("w", encoding="utf-8") as handle:
        json.dump(report.to_dict(), handle, indent=2)
        handle.write("\n")
    return path


def format_browse_report(report: AgentBrowseReport) -> str:
    unique: dict[str, ListingObservation] = {}
    for observation in report.observations:
        for listing in observation.listings:
            unique.setdefault(listing.item_id, listing)
    lines = [
        "Marketplace-Shopper agent browser report",
        f"Plan intent: {report.plan.intent.raw_request}",
        f"Observed pages: {len(report.observations)} | unique listings: {len(unique)} | actions: {len(report.actions)}",
        f"Stopped: {report.stopped_reason}",
    ]
    for index, listing in enumerate(unique.values(), start=1):
        lines.extend(
            [
                "",
                f"{index}. {listing.title_guess or 'Title requires detail inspection'}",
                f"   Price: {listing.price_text or 'unknown'} | Location: {listing.location_text or 'unknown'}",
                f"   URL: {listing.listing_url}",
                f"   Observed tile text: {' | '.join(listing.tile_text)}",
            ]
        )
    if not unique:
        lines.append("No listing tiles were observed.")
    return "\n".join(lines)


def parse_control_command(value: str) -> tuple[str, list[str]]:
    try:
        parts = shlex.split(value)
    except ValueError as exc:
        raise BrowserControlError(f"Invalid browser command: {exc}") from exc
    if not parts:
        return "", []
    return parts[0].lower(), parts[1:]


def format_page_observation(observation: PageObservation) -> str:
    lines = [
        f"Observed {len(observation.listings)} visible listings for {observation.query!r}",
        f"Page: {observation.page_url}",
    ]
    for index, listing in enumerate(observation.listings, start=1):
        lines.append(
            f"  {index}. {listing.title_guess or 'title unknown'} | "
            f"{listing.price_text or 'price unknown'} | {listing.location_text or 'location unknown'}"
        )
        lines.append(f"     {listing.listing_url}")
        lines.append(f"     tile: {' | '.join(listing.tile_text)}")
    return "\n".join(lines)


def format_listing_detail_observation(observation: ListingDetailObservation) -> str:
    lines = [
        f"Listing detail for {observation.title_guess or observation.item_id}",
        f"Seller: {observation.seller_name or 'unknown'}",
        f"Price: {observation.price_text or 'unknown'} | Location: {observation.location_text or 'unknown'}",
        f"Condition: {observation.condition or 'unknown'} | Listed: {observation.listed_age_text or 'unknown'}",
        f"Availability: {observation.availability}",
        f"Description: {observation.description or 'not observed'}",
        f"Detail page: {observation.detail_page_url}",
        "Body evidence:",
    ]
    if observation.body_evidence:
        lines.extend(f"  - {value}" for value in observation.body_evidence)
    else:
        lines.append("  - no visible body evidence captured")
    return "\n".join(lines)


def run_control_loop(
    *,
    profile_dir: Path | str = DEFAULT_PROFILE_DIR,
    headless: bool = False,
    input_fn: Any = input,
    output_fn: Any = print,
) -> int:
    """Run a persistent browser command loop suitable for an agent-driven PTY."""
    help_text = (
        "Commands: search <query>, observe [limit], scroll, open <listing-number>, "
        "back, status, help, quit"
    )
    current_query = "unassigned"
    last_observation: PageObservation | None = None
    try:
        with MarketplaceAgentBrowser(profile_dir, headless=headless) as browser:
            browser.open_marketplace()
            output_fn("Visible Marketplace browser is ready.")
            output_fn(help_text)
            while True:
                command, arguments = parse_control_command(input_fn("agent-browser> "))
                if not command:
                    continue
                if command in {"quit", "exit"}:
                    output_fn(f"Closing browser after {len(browser.actions)} logged actions.")
                    return 0
                if command == "help":
                    output_fn(help_text)
                    continue
                if command == "status":
                    output_fn(
                        f"URL: {browser.page.url} | current query: {current_query!r} | "
                        f"actions: {len(browser.actions)}/{browser.pacing.max_actions}"
                    )
                    continue
                if command == "search":
                    if not arguments:
                        output_fn("Usage: search <query>")
                        continue
                    current_query = " ".join(arguments)
                    browser.search(current_query)
                    last_observation = None
                    output_fn(f"Search complete: {current_query}")
                    continue
                if command == "observe":
                    limit = 12
                    if arguments:
                        try:
                            limit = int(arguments[0])
                        except ValueError:
                            output_fn("Observation limit must be a whole number.")
                            continue
                    try:
                        last_observation = browser.observe(current_query, limit=limit)
                    except ValueError as exc:
                        output_fn(str(exc))
                        continue
                    output_fn(format_page_observation(last_observation))
                    continue
                if command == "scroll":
                    browser.scroll_results()
                    output_fn("Scrolled one bounded step.")
                    continue
                if command == "open":
                    if last_observation is None:
                        output_fn("Run observe before opening a listing.")
                        continue
                    try:
                        index = int(arguments[0]) - 1
                        listing = last_observation.listings[index]
                    except (IndexError, ValueError):
                        output_fn("Usage: open <listing-number from the last observation>")
                        continue
                    browser.open_listing(listing)
                    output_fn(f"Opened listing {index + 1}: {listing.listing_url}")
                    continue
                if command == "back":
                    browser.go_back()
                    output_fn("Returned to the previous page.")
                    continue
                output_fn(f"Unknown command: {command}. {help_text}")
    except (BrowserControlError, EOFError, KeyboardInterrupt) as exc:
        output_fn(f"Browser control stopped: {exc}")
        return 2
