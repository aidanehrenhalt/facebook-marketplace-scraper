from __future__ import annotations

import unittest
from argparse import Namespace
from unittest.mock import patch

from marketplace_scraper.cli import build_parser, parse_optional_price_dollars, resolve_scrape_inputs


class CliPromptTests(unittest.TestCase):
    def test_parse_optional_price_allows_blank(self) -> None:
        self.assertIsNone(parse_optional_price_dollars(""))

    def test_parse_optional_price_normalizes_currency_text(self) -> None:
        self.assertEqual(parse_optional_price_dollars("$1,250"), 1250)

    def test_resolve_scrape_inputs_prompts_in_sequence_and_converts_miles(self) -> None:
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
            side_effect=["RTX 3060", "Toronto", "50", "mi", "", "15"],
        ):
            resolved = resolve_scrape_inputs(args, parser)

        self.assertEqual(resolved["queries"], ["RTX 3060"])
        self.assertEqual(resolved["city"], "Toronto")
        self.assertEqual(resolved["radius_value"], 50)
        self.assertEqual(resolved["radius_unit"], "mi")
        self.assertEqual(resolved["radius_km"], 80)
        self.assertIsNone(resolved["max_price_dollars"])
        self.assertEqual(resolved["max_results"], 15)


if __name__ == "__main__":
    unittest.main()
