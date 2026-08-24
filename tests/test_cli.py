from __future__ import annotations

import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import tempfile
from pathlib import Path
from unittest.mock import patch

from marketplace_scraper.cli import (
    build_parser,
    format_terminal_scrape_results,
    main,
    parse_optional_price_dollars,
    resolve_scrape_inputs,
)
from marketplace_scraper.settings import read_settings
from marketplace_scraper.agent_approval import (
    APPROVED,
    OutreachReviewItem,
    OutreachReviewQueue,
    load_review_queue,
    save_review_queue,
)
from marketplace_scraper.agent_orchestrator import AdaptiveAgentReport
from marketplace_scraper.search_strategy import build_search_plan, write_search_plan


class CliPromptTests(unittest.TestCase):
    def test_parse_optional_price_allows_blank(self) -> None:
        self.assertIsNone(parse_optional_price_dollars(""))

    def test_parse_optional_price_normalizes_currency_text(self) -> None:
        self.assertEqual(parse_optional_price_dollars("$1,250"), 1250)

    def test_resolve_scrape_inputs_defaults_to_forty_miles_without_distance_prompts(self) -> None:
        parser = build_parser()
        args = Namespace(
            city=None,
            radius=None,
            radius_unit=None,
            query=None,
            max_price=None,
            max_results=None,
        )

        with patch(
            "builtins.input",
            side_effect=["RTX 3060", "Toronto", "", "15"],
        ) as input_mock:
            resolved = resolve_scrape_inputs(args, parser, distance_unit="mi")

        self.assertEqual(resolved["queries"], ["RTX 3060"])
        self.assertEqual(resolved["city"], "Toronto")
        self.assertEqual(resolved["radius_value"], 40)
        self.assertEqual(resolved["radius_unit"], "mi")
        self.assertEqual(resolved["radius_km"], 64)
        self.assertIsNone(resolved["max_price_dollars"])
        self.assertEqual(resolved["max_results"], 15)
        self.assertEqual(input_mock.call_count, 4)

    def test_shop_keeps_willingness_ceiling_out_of_search_filter(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "shop",
                "--query",
                "32GB DDR5",
                "--target-price",
                "200",
                "--max-price",
                "250",
                "--max-results",
                "20",
            ]
        )
        resolved = resolve_scrape_inputs(args, parser, distance_unit="mi")
        self.assertEqual(args.max_price, 250)
        self.assertIsNone(resolved["max_price_dollars"])
        self.assertEqual(resolved["radius_value"], 40)
        self.assertEqual(resolved["radius_unit"], "mi")

    def test_kilometer_setting_uses_equivalent_default_radius(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["shop", "--query", "32GB DDR5", "--max-results", "20"])
        resolved = resolve_scrape_inputs(args, parser, distance_unit="km")
        self.assertEqual(resolved["radius_value"], 64)
        self.assertEqual(resolved["radius_unit"], "km")
        self.assertEqual(resolved["radius_km"], 64)

    def test_config_command_persists_distance_unit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            settings_path = Path(tmpdir) / "settings.json"
            result = main(
                [
                    "config",
                    "distance-unit",
                    "km",
                    "--settings-file",
                    str(settings_path),
                ]
            )
            self.assertEqual(result, 0)
            self.assertEqual(read_settings(settings_path).distance_unit, "km")

    def test_raw_scrape_terminal_output_lists_results(self) -> None:
        item = Namespace(
            title="RTX 3060",
            price_text="$250",
            location_text="Atlanta, GA",
            listing_url="https://example.com/item/1",
        )
        snapshot = Namespace(queries=["RTX 3060"], city="Atlanta", items=[item])
        output = format_terminal_scrape_results(snapshot, search_radius=40, distance_unit="mi")
        self.assertIn("40 mi", output)
        self.assertIn("RTX 3060", output)
        self.assertIn("$250", output)
        self.assertIn(item.listing_url, output)

    def test_agent_and_shop_browsers_are_visible_by_default(self) -> None:
        parser = build_parser()
        agent_args = parser.parse_args(["agent", "browse", "plan.json"])
        shop_args = parser.parse_args(["shop", "--query", "32GB DDR5"])
        self.assertFalse(agent_args.headless)
        self.assertFalse(shop_args.headless)

    def test_agent_approve_requires_confirmation_and_persists_local_decision(self) -> None:
        queue = OutreachReviewQueue(
            created_at="2026-08-23T00:00:00+00:00",
            source_snapshot_generated_at="2026-08-23T00:00:00+00:00",
            items=[
                OutreachReviewItem(
                    review_id="facebook:123",
                    listing_item_id="123",
                    listing_url="https://example.com/item/123",
                    title="DDR5 kit",
                    seller_name="Jordan",
                    recommendation_status="buy",
                    suggested_offer_price=200,
                    message_draft="Hi Jordan, would you consider $200?",
                    created_at="2026-08-23T00:00:00+00:00",
                )
            ],
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "review.json"
            save_review_queue(queue, path)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(["agent", "approve", str(path), "facebook:123"])
            with redirect_stdout(StringIO()):
                result = main(
                    [
                        "agent",
                        "approve",
                        str(path),
                        "facebook:123",
                        "--confirm",
                        "--note",
                        "Reviewed price and pickup details.",
                    ]
                )
            approved = load_review_queue(path).get("facebook:123")
        self.assertEqual(result, 0)
        self.assertEqual(approved.status, APPROVED)

    def test_agent_browse_uses_adaptive_runner_visible_by_default(self) -> None:
        plan = build_search_plan("32GB DDR5", max_queries=2)
        with tempfile.TemporaryDirectory() as tmpdir:
            plan_path = write_search_plan(plan, output_dir=tmpdir)
            stopped = AdaptiveAgentReport(
                plan=plan,
                stopped_reason="ManualInterventionRequired: checkpoint",
                completed=False,
            )
            with patch(
                "marketplace_scraper.agent_orchestrator.run_adaptive_search_plan",
                return_value=stopped,
            ) as runner, redirect_stdout(StringIO()):
                result = main(
                    [
                        "agent",
                        "browse",
                        str(plan_path),
                        "--max-steps",
                        "2",
                        "--output-dir",
                        tmpdir,
                    ]
                )
        self.assertEqual(result, 2)
        self.assertFalse(runner.call_args.kwargs["headless"])
        self.assertEqual(runner.call_args.kwargs["policy"].maximum_steps, 2)


if __name__ == "__main__":
    unittest.main()
