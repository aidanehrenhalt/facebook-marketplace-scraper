from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from marketplace_scraper.models import Listing, Snapshot
from marketplace_scraper.stats import compute_summary
from marketplace_scraper.snapshot import write_clear_output, write_latest_comps, write_recommendations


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

    def test_write_recommendations_and_latest_comps(self) -> None:
        item = Listing(
            item_id="1",
            title="32GB DDR5 kit",
            listing_url="https://example.com/item/1",
            image_url=None,
            price_text="$200",
            price_amount=200,
            currency="$",
            location_text="Atlanta, GA",
            is_suggested=False,
            source_mode="current",
            has_just_listed_pill=False,
            item_type="recent",
            match_type="strong",
            match_score=80,
            scraped_at="2026-08-23T00:00:00+00:00",
            shopper={
                "status": "buy",
                "distance_miles": 2.0,
                "suggested_offer_price": 200,
                "suggested_flip_price": 250,
                "expected_gross_profit": 50,
                "seller_message": "Hi there, is this available?",
                "pricing_evidence": {
                    "source": "facebook_marketplace_live_listings",
                    "observed_at": "2026-08-23T00:00:00+00:00",
                    "comparable_count": 3,
                },
            },
        )
        snapshot = Snapshot(
            generated_at="2026-08-23T00:00:00+00:00",
            city="Atlanta",
            city_slug="atlanta",
            radius_km=40,
            queries=["32GB DDR5"],
            max_price_dollars=250,
            max_results=20,
            scrape_mode="current+suggested",
            session_profile="fb_profile",
            tool_version="0.2.0",
            items=[item],
            shopper_preferences={"home_zip": "30308"},
            shopper_summary={"generated_at": "2026-08-23T00:00:01+00:00"},
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            recommendations = write_recommendations(snapshot, output_dir=tmpdir)
            comps = write_latest_comps(snapshot, output_path=Path(tmpdir) / "latest-comps.json")
            with recommendations.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["Decision"], "buy")
            self.assertEqual(rows[0]["Suggested Flip Price"], "250")
            self.assertTrue(comps.exists())


if __name__ == "__main__":
    unittest.main()
