from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from marketplace_scraper.agent_browser import (
    ActionBudgetExceeded,
    BrowserControlError,
    ListingObservation,
    ManualInterventionRequired,
    MarketplaceAgentBrowser,
    PacingPolicy,
    format_listing_detail_observation,
    parse_listing_detail_observation,
)


DETAIL_HTML = """
<html>
  <head>
    <meta property="og:description" content="A clean DDR5 RAM kit">
    <script>ignore this script evidence</script>
  </head>
  <body>
    <a href="/marketplace/profile/123">Jordan Smith</a>
    <span>Condition</span><span>Used - Good</span>
    <span>Listed 3 weeks ago</span>
    <button>Message seller</button>
  </body>
</html>
"""


def sample_listing() -> ListingObservation:
    return ListingObservation(
        item_id="123456789",
        listing_url="https://www.facebook.com/marketplace/item/123456789",
        title_guess="Corsair Vengeance 32GB DDR5",
        price_text="$180",
        location_text="Atlanta, GA",
        tile_text=("$180", "Corsair Vengeance 32GB DDR5", "Atlanta, GA"),
    )


class FakePage:
    def __init__(self, html: str = DETAIL_HTML) -> None:
        self.url = "https://www.facebook.com/marketplace/atlanta/search?query=ddr5"
        self.results_url = self.url
        self.html = html
        self.goto_calls: list[str] = []
        self.go_back_calls = 0
        self.wait_calls: list[int] = []

    def goto(self, url: str, **_kwargs: object) -> None:
        self.goto_calls.append(url)
        self.url = url

    def go_back(self, **_kwargs: object) -> None:
        self.go_back_calls += 1
        self.url = self.results_url

    def wait_for_timeout(self, milliseconds: int) -> None:
        self.wait_calls.append(milliseconds)

    def content(self) -> str:
        return self.html


class ListingDetailObservationTests(unittest.TestCase):
    def test_detail_observation_parses_serializes_and_formats_evidence(self) -> None:
        observation = parse_listing_detail_observation(
            sample_listing(),
            DETAIL_HTML,
            detail_page_url="https://www.facebook.com/marketplace/item/123456789?ref=search",
        )

        self.assertEqual(observation.seller_name, "Jordan Smith")
        self.assertEqual(observation.description, "A clean DDR5 RAM kit")
        self.assertEqual(observation.condition, "Used - Good")
        self.assertEqual(observation.listed_age_text, "Listed 3 weeks ago")
        self.assertEqual(observation.availability, "available")
        self.assertIn("Message seller", observation.body_evidence)
        self.assertNotIn("ignore this script evidence", observation.body_evidence)

        payload = observation.to_dict()
        self.assertIsInstance(payload["body_evidence"], list)
        self.assertEqual(payload["title_guess"], "Corsair Vengeance 32GB DDR5")

        formatted = format_listing_detail_observation(observation)
        self.assertIn("Seller: Jordan Smith", formatted)
        self.assertIn("Availability: available", formatted)
        self.assertIn("Body evidence:", formatted)

    def test_detail_evidence_limit_is_validated(self) -> None:
        with self.assertRaises(ValueError):
            parse_listing_detail_observation(sample_listing(), DETAIL_HTML, evidence_limit=0)

    def test_detail_evidence_uses_main_region_instead_of_notification_dialog(self) -> None:
        html = """
        <html><body>
          <div role="dialog">Notifications Let people know if you've sold your item</div>
          <div role="main"><button>Message seller</button><p>32GB DDR5 6000MHz</p></div>
        </body></html>
        """

        observation = parse_listing_detail_observation(sample_listing(), html)

        self.assertEqual(observation.availability, "available")
        self.assertIn("32GB DDR5 6000MHz", observation.body_evidence)
        self.assertFalse(any("Notifications" in value for value in observation.body_evidence))

    def test_detail_evidence_stops_before_recommendation_contamination(self) -> None:
        html = """
        <html><body><div role="main">
          <p>Memory Capacity</p><p>8gb</p><p>Memory Type</p><p>Laptop</p>
          <h2>Related searches</h2><p>ddr4 32gb</p><p>gaming desktop</p>
        </div></body></html>
        """

        observation = parse_listing_detail_observation(sample_listing(), html)

        self.assertIn("8gb", observation.body_evidence)
        self.assertNotIn("ddr4 32gb", observation.body_evidence)
        self.assertNotIn("gaming desktop", observation.body_evidence)

    def test_detail_detects_owner_only_listing_controls(self) -> None:
        html = """
        <html><body><div role="main">
          <button aria-label="Mark as sold">Mark as sold</button>
          <button>Boost listing</button><button>Edit listing</button>
        </div></body></html>
        """

        observation = parse_listing_detail_observation(sample_listing(), html)

        self.assertTrue(observation.is_own_listing)
        self.assertEqual(
            observation.ownership_evidence,
            ("mark as sold", "boost listing", "edit listing"),
        )

    def test_generic_edit_is_not_treated_as_ownership_evidence(self) -> None:
        html = "<html><body><div role='main'><button>Edit</button></div></body></html>"

        observation = parse_listing_detail_observation(sample_listing(), html)

        self.assertFalse(observation.is_own_listing)


class ListingInspectionTests(unittest.TestCase):
    def make_browser(self, *, max_actions: int = 2) -> tuple[MarketplaceAgentBrowser, FakePage]:
        browser = MarketplaceAgentBrowser(
            pacing=PacingPolicy(
                action_delay_seconds=(0, 0),
                navigation_settle_seconds=(0, 0),
                detail_navigation_settle_seconds=(0, 0),
                typing_delay_ms=(0, 0),
                scroll_pixels=(1, 1),
                max_actions=max_actions,
            ),
            random_seed=1,
        )
        page = FakePage()
        browser.page = page
        browser._require_ready = Mock()  # type: ignore[method-assign]
        return browser, page

    def test_inspect_listing_returns_details_and_safely_returns_to_results(self) -> None:
        browser, page = self.make_browser()

        observation = browser.inspect_listing(sample_listing())

        self.assertEqual(observation.seller_name, "Jordan Smith")
        self.assertEqual(page.url, page.results_url)
        self.assertEqual(page.go_back_calls, 1)
        self.assertEqual([action.action for action in browser.actions], ["open_listing", "go_back"])
        self.assertEqual(page.wait_calls, [0, 0])

    def test_inspect_listing_reserves_return_action_before_navigation(self) -> None:
        browser, page = self.make_browser(max_actions=1)

        with self.assertRaises(ActionBudgetExceeded):
            browser.inspect_listing(sample_listing())

        self.assertEqual(page.goto_calls, [])
        self.assertEqual(page.go_back_calls, 0)
        self.assertEqual(browser.actions, [])

    def test_manual_checkpoint_stops_without_navigating_away(self) -> None:
        browser, page = self.make_browser()
        browser._require_ready = Mock(  # type: ignore[method-assign]
            side_effect=[None, ManualInterventionRequired("checkpoint requires manual review")]
        )

        with self.assertRaises(ManualInterventionRequired):
            browser.inspect_listing(sample_listing())

        self.assertEqual(page.url, sample_listing().listing_url)
        self.assertEqual(page.go_back_calls, 0)
        self.assertEqual([action.action for action in browser.actions], ["open_listing"])

    def test_parse_failure_still_returns_to_results(self) -> None:
        browser, page = self.make_browser()

        with patch(
            "marketplace_scraper.agent_browser.parse_listing_detail_observation",
            side_effect=ValueError("malformed detail page"),
        ):
            with self.assertRaisesRegex(ValueError, "malformed detail page"):
                browser.inspect_listing(sample_listing())

        self.assertEqual(page.url, page.results_url)
        self.assertEqual(page.go_back_calls, 1)
        self.assertEqual([action.action for action in browser.actions], ["open_listing", "go_back"])

    def test_inspection_stops_when_history_returns_to_wrong_page(self) -> None:
        browser, page = self.make_browser()

        def wrong_back(**_kwargs: object) -> None:
            page.go_back_calls += 1
            page.url = "https://www.facebook.com/marketplace/"

        page.go_back = wrong_back  # type: ignore[method-assign]
        with self.assertRaisesRegex(BrowserControlError, "expected Marketplace results page"):
            browser.inspect_listing(sample_listing())


if __name__ == "__main__":
    unittest.main()
