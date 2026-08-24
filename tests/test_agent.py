from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from marketplace_scraper.agent_browser import (
    AgentBrowseReport,
    BrowserControlError,
    MarketplaceAgentBrowser,
    PacingPolicy,
    format_browse_report,
    parse_control_command,
    parse_visible_listing_observations,
)
from marketplace_scraper.search_strategy import (
    SearchStep,
    build_search_plan,
    format_search_plan,
    read_search_plan,
    write_search_plan,
)


class SearchStrategyTests(unittest.TestCase):
    def test_ram_plan_separates_broad_discovery_from_requirements(self) -> None:
        plan = build_search_plan(
            "32GB DDR5",
            target_price_dollars=200,
            maximum_price_dollars=250,
        )
        queries = [step.query for step in plan.steps]
        self.assertEqual(plan.intent.category, "ram")
        self.assertEqual(plan.intent.required_specs["capacity_gb"], 32)
        self.assertEqual(plan.intent.required_specs["generation"], "ddr5")
        self.assertIn("DDR5 RAM", queries)
        self.assertIn("2x16GB DDR5", queries)
        self.assertIn("Corsair Vengeance DDR5", queries)
        self.assertIn("Kingston Fury DDR5", queries)
        self.assertIn("TeamGroup T-Force DDR5", queries)
        self.assertTrue(any("missing title specifications as unknown" in rule for rule in plan.acceptance_rules))

    def test_plan_is_reviewable_and_round_trips_as_json(self) -> None:
        plan = build_search_plan("32GB DDR5", max_queries=5)
        self.assertIn("no browser actions", format_search_plan(plan).lower())
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_search_plan(plan, output_dir=tmpdir)
            loaded = read_search_plan(path)
        self.assertEqual(loaded.intent, plan.intent)
        self.assertEqual(loaded.steps, plan.steps)

    def test_plan_honors_query_budget(self) -> None:
        plan = build_search_plan("32GB DDR5", max_queries=3)
        self.assertEqual(len(plan.steps), 3)

    def test_plan_and_candidate_budgets_are_bounded(self) -> None:
        with self.assertRaises(ValueError):
            build_search_plan("32GB DDR5", max_queries=21)
        with self.assertRaises(ValueError):
            SearchStep("DDR5 RAM", "broad", 1, candidate_budget=21)


class AgentBrowserTests(unittest.TestCase):
    def test_agent_browser_is_visible_by_default(self) -> None:
        browser = MarketplaceAgentBrowser(random_seed=1)
        self.assertFalse(browser.headless)
        self.assertEqual(browser.pacing.max_actions, 60)

    def test_pacing_policy_rejects_invalid_bounds(self) -> None:
        with self.assertRaises(ValueError):
            PacingPolicy(action_delay_seconds=(2.0, 1.0)).validate()

    def test_search_dismisses_one_transient_overlay_and_retries_click(self) -> None:
        browser = MarketplaceAgentBrowser(
            pacing=PacingPolicy(
                action_delay_seconds=(0, 0),
                navigation_settle_seconds=(0, 0),
                detail_navigation_settle_seconds=(0, 0),
                typing_delay_ms=(0, 0),
                scroll_pixels=(1, 1),
                max_actions=5,
            ),
            random_seed=1,
        )
        search_input = Mock()
        search_input.click.side_effect = [RuntimeError("overlay blocked click"), None]
        keyboard = Mock()
        browser.page = SimpleNamespace(keyboard=keyboard, wait_for_timeout=Mock())
        browser._require_ready = Mock()  # type: ignore[method-assign]
        browser._first_visible_locator = Mock(return_value=search_input)  # type: ignore[method-assign]

        browser.search("DDR5 RAM")

        self.assertEqual(search_input.click.call_count, 2)
        keyboard.press.assert_called_once_with("Escape")
        self.assertEqual(
            [action.action for action in browser.actions],
            ["search", "dismiss_overlay"],
        )
        search_input.press_sequentially.assert_called_once_with("DDR5 RAM", delay=0)

    def test_search_stops_if_overlay_remains_after_escape(self) -> None:
        browser = MarketplaceAgentBrowser(
            pacing=PacingPolicy(
                action_delay_seconds=(0, 0),
                navigation_settle_seconds=(0, 0),
                detail_navigation_settle_seconds=(0, 0),
                typing_delay_ms=(0, 0),
                scroll_pixels=(1, 1),
                max_actions=5,
            )
        )
        search_input = Mock()
        search_input.click.side_effect = RuntimeError("overlay blocked click")
        browser.page = SimpleNamespace(keyboard=Mock(), wait_for_timeout=Mock())
        browser._require_ready = Mock()  # type: ignore[method-assign]
        browser._first_visible_locator = Mock(return_value=search_input)  # type: ignore[method-assign]

        with self.assertRaisesRegex(BrowserControlError, "remained covered"):
            browser.search("DDR5 RAM")

        search_input.fill.assert_not_called()

    def test_observation_parser_keeps_broad_brand_listing(self) -> None:
        html = """
        <html><body><div role="article">
          <a href="/marketplace/item/123456789/">
            <span>$140</span><span>Corsair Vengeance RGB kit</span><span>Atlanta, GA</span>
          </a>
        </div></body></html>
        """
        listings = parse_visible_listing_observations(html, limit=10)
        self.assertEqual(len(listings), 1)
        self.assertEqual(listings[0].item_id, "123456789")
        self.assertIn("Corsair Vengeance RGB kit", listings[0].tile_text)

    def test_observation_parser_ignores_marketplace_links_in_dialog_portals(self) -> None:
        html = """
        <html><body>
          <div role="dialog"><a href="/marketplace/item/999/">
            Unread Let people know if you've sold your item: Old GPU
          </a></div>
          <div role="main"><div role="article">
            <a href="/marketplace/item/123/">
              <span>$200</span><span>32GB DDR5 RAM</span><span>Atlanta, GA</span>
            </a>
          </div></div>
        </body></html>
        """

        listings = parse_visible_listing_observations(html)

        self.assertEqual([listing.item_id for listing in listings], ["123"])

    def test_browser_report_prints_observed_tiles(self) -> None:
        plan = build_search_plan("32GB DDR5", max_queries=1)
        report = AgentBrowseReport(plan=plan, stopped_reason="completed")
        output = format_browse_report(report)
        self.assertIn("Plan intent: 32GB DDR5", output)
        self.assertIn("No listing tiles were observed", output)

    def test_control_command_preserves_quoted_query(self) -> None:
        command, arguments = parse_control_command('search "Corsair Vengeance DDR5"')
        self.assertEqual(command, "search")
        self.assertEqual(arguments, ["Corsair Vengeance DDR5"])


if __name__ == "__main__":
    unittest.main()
