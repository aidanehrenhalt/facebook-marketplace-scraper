from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from marketplace_scraper.models import Snapshot
from marketplace_scraper.stats import compute_summary
from marketplace_scraper.snapshot import write_clear_output


class _FakeListing:
    def __init__(self, title: str, listing_url: str, price_text: str) -> None:
        self.title = title
        self.listing_url = listing_url
        self.price_text = price_text


class ComputeSummaryTests(unittest.TestCase):
    def test_compute_summary_with_prices(self) -> None:
        summary = compute_summary(
            {
                "city": "Toronto",
                "queries": ["vhs"],
                "items": [
                    {"price_amount": 10.0},
                    {"price_amount": 20.0},
                    {"price_amount": None},
                ],
            }
        )

        self.assertEqual(summary["total_listings"], 3)
        self.assertEqual(summary["priced_listings"], 2)
        self.assertEqual(summary["min_price"], 10.0)
        self.assertEqual(summary["max_price"], 20.0)
        self.assertEqual(summary["mean_price"], 15.0)
        self.assertEqual(summary["median_price"], 15.0)

    def test_compute_summary_without_prices(self) -> None:
        summary = compute_summary({"items": [{"price_amount": None}]})
        self.assertEqual(summary["priced_listings"], 0)
        self.assertIsNone(summary["mean_price"])

    def test_write_clear_output_csv(self) -> None:
        snapshot = Snapshot(
            generated_at="2026-04-20T00:00:00Z",
            city="Atlanta",
            city_slug="atlanta",
            radius_km=50,
            queries=["rtx 3060"],
            max_price_dollars=500,
            max_price_cents=50000,
            max_results=10,
            scrape_mode="current",
            session_profile="fb_profile",
            tool_version="0.1.0",
            items=[_FakeListing("RTX 3060 GPU", "https://example.com/item/1", "$250")],
            query_runs=[],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_clear_output(snapshot, output_dir=tmpdir)
            self.assertTrue(Path(path).exists())

            with Path(path).open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))

        self.assertEqual(rows[0], ["Title", "Listing URL", "Price"])
        self.assertEqual(rows[1], ["RTX 3060 GPU", "https://example.com/item/1", "$250"])


if __name__ == "__main__":
    unittest.main()
