from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .browser import BrowserSession, DEFAULT_PROFILE_DIR, SessionExpiredError, require_marketplace_session
from .models import Listing, QueryRunReport, Snapshot
from .parser import parse_listings
from .utils import build_search_url, resolve_city


class MarketplaceScraper:
    def __init__(self, profile_dir: Path | str = DEFAULT_PROFILE_DIR, headless: bool = True):
        self.profile_dir = Path(profile_dir)
        self.headless = headless

    def scrape(
        self,
        city: str,
        radius_km: int,
        queries: list[str],
        max_price_dollars: int | None,
        max_results: int,
        include_suggested: bool = False,
    ) -> Snapshot:
        city_name, city_slug = resolve_city(city)
        max_price_cents = max_price_dollars * 100 if max_price_dollars is not None else None
        scrape_mode = "current+suggested" if include_suggested else "current"
        all_items: dict[str, Listing] = {}
        query_runs: list[QueryRunReport] = []

        with BrowserSession(self.profile_dir, headless=self.headless) as session:
            page = session.page()
            require_marketplace_session(page)

            for query in queries:
                current_run = self._scrape_query(
                    page=page,
                    city_slug=city_slug,
                    radius_km=radius_km,
                    query=query,
                    max_price_cents=max_price_cents,
                    max_results=max_results,
                    suggested=False,
                )
                query_runs.append(current_run)
                self._merge_items(all_items, current_run.items)

                if include_suggested:
                    suggested_run = self._scrape_query(
                        page=page,
                        city_slug=city_slug,
                        radius_km=radius_km,
                        query=query,
                        max_price_cents=max_price_cents,
                        max_results=max_results,
                        suggested=True,
                    )
                    query_runs.append(suggested_run)
                    self._merge_items(all_items, suggested_run.items)

        items = sorted(
            all_items.values(),
            key=lambda item: (not item.has_just_listed_pill, -item.match_score, item.title or "", item.listing_url),
        )
        return Snapshot(
            generated_at=datetime.now(timezone.utc).isoformat(),
            city=city_name,
            city_slug=city_slug,
            radius_km=radius_km,
            queries=queries,
            max_price_dollars=max_price_dollars,
            max_price_cents=max_price_cents,
            max_results=max_results,
            scrape_mode=scrape_mode,
            session_profile=str(self.profile_dir),
            tool_version=__version__,
            items=items,
            query_runs=query_runs,
        )

    def _scrape_query(
        self,
        page,
        city_slug: str,
        radius_km: int,
        query: str,
        max_price_cents: int | None,
        max_results: int,
        suggested: bool,
    ) -> QueryRunReport:
        search_url = build_search_url(
            city_slug=city_slug,
            radius_km=radius_km,
            query=query,
            max_price_cents=max_price_cents,
            suggested=suggested,
        )
        page.goto(search_url, wait_until="domcontentloaded")
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        try:
            page.wait_for_selector('a[href*="/marketplace/item/"]', timeout=15000)
        except PlaywrightTimeoutError:
            page.wait_for_timeout(3000)

        if "login" in page.url.lower():
            raise SessionExpiredError(
                "Facebook redirected the scraper back to login. "
                "Run `python -m marketplace_scraper login` to refresh the saved session."
            )

        html = page.content()
        return parse_listings(
            html=html,
            query=query,
            max_results=max_results,
            is_suggested=suggested,
        )

    @staticmethod
    def _merge_items(destination: dict[str, Listing], items: list[Listing]) -> None:
        for item in items:
            existing = destination.get(item.item_id)
            if existing is None:
                destination[item.item_id] = item
                continue

            if existing.item_type != "hot" and item.item_type == "hot":
                destination[item.item_id] = item
            elif existing.image_url is None and item.image_url is not None:
                destination[item.item_id] = item
