from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from marketplace_scraper.agent_browser import (
    ListingDetailObservation,
    ListingObservation,
    ManualInterventionRequired,
    PageObservation,
)
from marketplace_scraper.agent_orchestrator import (
    DetailInspectionCache,
    candidate_from_detail,
    candidate_from_listing,
    merge_listing_observations,
    run_adaptive_with_browser,
    snapshot_from_adaptive_report,
)
from marketplace_scraper.agent_reasoning import SearchPolicy
from marketplace_scraper.search_strategy import build_search_plan


def tile(item_id: str, title: str, price: str = "$180") -> ListingObservation:
    return ListingObservation(
        item_id=item_id,
        listing_url=f"https://www.facebook.com/marketplace/item/{item_id}",
        title_guess=title,
        price_text=price,
        location_text="Atlanta, GA",
        tile_text=(price, title, "Atlanta, GA"),
    )


def page(query: str, *listings: ListingObservation) -> PageObservation:
    return PageObservation(
        observed_at="2026-08-23T12:00:00+00:00",
        query=query,
        page_url="https://www.facebook.com/marketplace/atlanta/search",
        listings=tuple(listings),
    )


def detail(listing: ListingObservation, text: str, availability: str = "available") -> ListingDetailObservation:
    return ListingDetailObservation(
        observed_at="2026-08-23T12:01:00+00:00",
        item_id=listing.item_id,
        listing_url=listing.listing_url,
        detail_page_url=listing.listing_url,
        title_guess=listing.title_guess,
        price_text=listing.price_text,
        location_text=listing.location_text,
        seller_name="Jordan",
        description=text,
        condition="Used - Good",
        listed_age_text="Listed 2 weeks ago",
        availability=availability,
        body_evidence=(text,),
        detail_debug={},
    )


class FakeBrowser:
    def __init__(self, pages: dict[str, PageObservation], details: dict[str, ListingDetailObservation | Exception]):
        self.pages = pages
        self.details = details
        self.current_query = ""
        self.searches: list[str] = []
        self.inspections: list[str] = []
        self.actions: list[dict[str, str]] = []

    def open_marketplace(self) -> None:
        self.actions.append({"action": "navigate", "detail": "marketplace"})

    def search(self, query: str) -> None:
        self.current_query = query
        self.searches.append(query)
        self.actions.append({"action": "search", "detail": query})

    def observe(self, query: str, *, limit: int) -> PageObservation:
        observed = self.pages[query]
        return PageObservation(
            observed_at=observed.observed_at,
            query=query,
            page_url=observed.page_url,
            listings=observed.listings[:limit],
        )

    def scroll_results(self) -> None:
        self.actions.append({"action": "scroll", "detail": "bounded"})

    def inspect_listing(self, listing: ListingObservation) -> ListingDetailObservation:
        self.inspections.append(listing.item_id)
        result = self.details[listing.item_id]
        if isinstance(result, Exception):
            raise result
        return result


class AgentOrchestratorTests(unittest.TestCase):
    def test_runner_inspects_only_ambiguous_candidate_and_stops_on_confirmed_comp(self) -> None:
        plan = build_search_plan(
            "32GB DDR5",
            target_price_dollars=200,
            maximum_price_dollars=250,
            max_queries=2,
        )
        first = plan.steps[0]
        ambiguous = tile("1", "Corsair Vengeance RGB kit")
        conflict = tile("2", "16GB DDR4 memory kit")
        system = tile("3", "Gaming PC with 32GB DDR5 and RTX 4070")
        browser = FakeBrowser(
            {first.query: page(first.query, ambiguous, conflict, system)},
            {"1": detail(ambiguous, "Corsair Vengeance 32GB (2x16GB) DDR5 6000MHz")},
        )
        report = run_adaptive_with_browser(
            plan,
            browser,
            policy=SearchPolicy(minimum_confirmed_candidates=1, minimum_confirmed_comps=1),
            scrolls_per_step=0,
        )
        statuses = {record.listing_id: record.evaluation.status for record in report.memory.candidates}
        self.assertEqual(browser.searches, [first.query])
        self.assertEqual(browser.inspections, ["1"])
        self.assertEqual(statuses, {"1": "confirmed", "2": "reject", "3": "reject"})
        self.assertEqual(report.stopped_reason, "enough_confirmed_candidates_and_comps")
        self.assertTrue(report.completed)
        snapshot = snapshot_from_adaptive_report(report, city="Atlanta", radius_km=64)
        self.assertEqual(len(snapshot.items), 1)
        self.assertEqual(snapshot.items[0].item_id, "1")
        self.assertEqual(snapshot.items[0].seller_name, "Jordan")
        self.assertIn("32GB", snapshot.items[0].description or "")
        self.assertEqual(snapshot.scrape_mode, "agent_adaptive")
        self.assertEqual(snapshot.max_price_dollars, 250)
        self.assertEqual(snapshot.queries, [first.query])
        self.assertEqual(snapshot.items[0].matching_debug["agent_category"], "ram")
        self.assertEqual(
            snapshot.items[0].matching_debug["agent_verified_specs"]["capacity_gb"],
            32,
        )

    def test_manual_intervention_stops_before_another_query(self) -> None:
        plan = build_search_plan("32GB DDR5", max_queries=2)
        first = plan.steps[0]
        ambiguous = tile("1", "Kingston Fury Beast kit")
        browser = FakeBrowser(
            {first.query: page(first.query, ambiguous)},
            {"1": ManualInterventionRequired("checkpoint requires the user")},
        )
        report = run_adaptive_with_browser(plan, browser, scrolls_per_step=0)
        self.assertEqual(browser.searches, [first.query])
        self.assertFalse(report.completed)
        self.assertIn("ManualInterventionRequired", report.stopped_reason)

    def test_zero_promising_yield_stops_before_plan_exhaustion(self) -> None:
        plan = build_search_plan("32GB DDR5", max_queries=4)
        pages = {
            step.query: page(step.query, tile(str(index), "Gaming PC with 32GB DDR5 and RTX 4070"))
            for index, step in enumerate(plan.steps, start=1)
        }
        browser = FakeBrowser(pages, {})
        report = run_adaptive_with_browser(
            plan,
            browser,
            policy=SearchPolicy(
                minimum_confirmed_candidates=99,
                minimum_confirmed_comps=99,
                minimum_steps_before_yield_stop=2,
                exhausted_yield_window=2,
            ),
            scrolls_per_step=0,
            max_detail_inspections_per_step=0,
        )
        self.assertEqual(len(browser.searches), 2)
        self.assertEqual(report.stopped_reason, "marginal_promising_yield_exhausted")

    def test_bridge_parses_price_and_detail_availability(self) -> None:
        listing = tile("1", "Corsair Vengeance kit", "$1,250")
        base = candidate_from_listing("DDR5 RAM", listing, "2026-08-23T12:00:00+00:00")
        enriched = candidate_from_detail(
            "DDR5 RAM",
            listing,
            detail(listing, "32GB DDR5", availability="sold"),
        )
        self.assertEqual(base.price_amount, 1250)
        self.assertEqual(enriched.availability, "sold")
        self.assertIn("32GB DDR5", enriched.detail_text or "")

    def test_duplicate_pages_merge_to_one_candidate(self) -> None:
        listing = tile("1", "Corsair Vengeance kit")
        merged = merge_listing_observations([page("DDR5 RAM", listing), page("DDR5 RAM", listing)])
        self.assertEqual(len(merged), 1)

    def test_fresh_detail_cache_avoids_reopening_listing_across_runs(self) -> None:
        plan = build_search_plan("32GB DDR5", max_queries=1)
        first = plan.steps[0]
        ambiguous = tile("1", "Corsair Vengeance RGB kit")
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "details.json"
            first_browser = FakeBrowser(
                {first.query: page(first.query, ambiguous)},
                {"1": detail(ambiguous, "Corsair Vengeance 32GB DDR5")},
            )
            run_adaptive_with_browser(
                plan,
                first_browser,
                policy=SearchPolicy(minimum_confirmed_candidates=1, minimum_confirmed_comps=1),
                scrolls_per_step=0,
                detail_cache=DetailInspectionCache(cache_path),
            )
            second_browser = FakeBrowser({first.query: page(first.query, ambiguous)}, {})
            report = run_adaptive_with_browser(
                plan,
                second_browser,
                policy=SearchPolicy(minimum_confirmed_candidates=1, minimum_confirmed_comps=1),
                scrolls_per_step=0,
                detail_cache=DetailInspectionCache(cache_path),
            )

        self.assertEqual(first_browser.inspections, ["1"])
        self.assertEqual(second_browser.inspections, [])
        self.assertEqual(report.steps[0].cached_detail_ids, ("1",))

    def test_owner_controls_skip_listing_after_one_evidence_backed_inspection(self) -> None:
        plan = build_search_plan("32GB DDR5", max_queries=1)
        first = plan.steps[0]
        ambiguous = tile("1", "Corsair Vengeance RGB kit")
        own_detail = detail(ambiguous, "Corsair Vengeance 32GB DDR5")
        own_detail = ListingDetailObservation(
            **{**own_detail.__dict__, "is_own_listing": True, "ownership_evidence": ("mark as sold",)}
        )
        browser = FakeBrowser({first.query: page(first.query, ambiguous)}, {"1": own_detail})

        report = run_adaptive_with_browser(plan, browser, scrolls_per_step=0)

        self.assertEqual(browser.inspections, ["1"])
        self.assertEqual(report.memory.candidates, ())
        self.assertEqual(report.steps[0].skipped_own_listing_ids, ("1",))

    def test_configured_owner_name_fallback_skips_detail(self) -> None:
        plan = build_search_plan("32GB DDR5", max_queries=1)
        first = plan.steps[0]
        ambiguous = tile("1", "Corsair Vengeance RGB kit")
        browser = FakeBrowser(
            {first.query: page(first.query, ambiguous)},
            {"1": detail(ambiguous, "Corsair Vengeance 32GB DDR5")},
        )

        report = run_adaptive_with_browser(
            plan,
            browser,
            scrolls_per_step=0,
            owner_names=("Jordan",),
        )

        self.assertEqual(report.memory.candidates, ())
        self.assertEqual(report.steps[0].skipped_own_listing_ids, ("1",))


if __name__ == "__main__":
    unittest.main()
