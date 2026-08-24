from __future__ import annotations

import unittest
from datetime import datetime, timezone

from marketplace_scraper.models import Listing, Snapshot
from marketplace_scraper.parser import parse_listing_details
from marketplace_scraper.shopper import (
    ShopperPreferences,
    build_live_pricing_evidence,
    build_seller_message,
    distance_for_unit,
    extract_product_specs,
    format_terminal_recommendations,
    haversine_miles,
    recommend_listing,
    suggested_offer_price,
)


def listing(item_id: str, title: str, price: float, *, new: bool = False) -> Listing:
    return Listing(
        item_id=item_id,
        title=title,
        listing_url=f"https://www.facebook.com/marketplace/item/{item_id}",
        image_url=None,
        price_text=f"${price:.0f}",
        price_amount=price,
        currency="$",
        location_text="Atlanta, GA",
        is_suggested=False,
        source_mode="current",
        has_just_listed_pill=new,
        item_type="new" if new else "recent",
        match_type="strong",
        match_score=80,
        scraped_at=datetime.now(timezone.utc).isoformat(),
        matching_debug={"query_parts": {"raw": "32GB DDR5"}},
    )


class ShopperTests(unittest.TestCase):
    def test_target_offer_for_older_listing(self) -> None:
        self.assertEqual(
            suggested_offer_price(
                listed_price=250,
                target_price=200,
                maximum_price=250,
                is_new=False,
            ),
            200,
        )

    def test_new_listing_offer_uses_room_between_target_and_ceiling(self) -> None:
        self.assertEqual(
            suggested_offer_price(
                listed_price=250,
                target_price=200,
                maximum_price=250,
                is_new=True,
            ),
            225,
        )

    def test_seller_message_is_personal_and_pickup_ready(self) -> None:
        message = build_seller_message(
            seller_name="Jordan",
            item_title="Corsair 32GB DDR5 kit",
            listed_price=250,
            offer_price=200,
            payment_methods=("cash", "Venmo at pickup"),
            pickup_details="I can meet near Midtown this evening",
        )
        self.assertIn("Hi Jordan,", message)
        self.assertIn("$200", message)
        self.assertIn("cash or Venmo at pickup", message)
        self.assertIn("Midtown", message)
        self.assertNotIn("flip", message.lower())

    def test_volatile_pricing_requires_three_fresh_exact_comps(self) -> None:
        target = listing("1", "Corsair 2x16GB DDR5 6000MHz", 200)
        peers = [
            listing("2", "G.Skill 2x16GB DDR5 6000MHz", 260),
            listing("3", "Kingston 2x16GB DDR5 6000MHz", 250),
            listing("4", "TeamGroup 2x16GB DDR5 6000MHz", 240),
            listing("5", "Corsair 32GB DDR4 3600MHz", 80),
        ]
        evidence = build_live_pricing_evidence(
            item=target,
            query="32GB DDR5",
            peers=peers,
            observed_at=datetime.now(timezone.utc).isoformat(),
            max_age_hours=24,
        )
        self.assertTrue(evidence["fresh"])
        self.assertTrue(evidence["sufficient"])
        self.assertEqual(evidence["comparable_count"], 3)
        self.assertEqual(evidence["suggested_flip_price"], 250)
        self.assertFalse(evidence["uses_llm_memory"])

    def test_query_specs_do_not_contaminate_ambiguous_comparable(self) -> None:
        target = listing("1", "Corsair Vengeance kit", 200)
        target.description = "32GB 2x16GB DDR5 6000MHz"
        exact = listing("2", "Kingston Fury kit", 250)
        exact.description = "32GB 2x16GB DDR5 6000MHz"
        conflicting = listing("3", "TeamGroup T-Force kit", 100)
        conflicting.description = "16GB 2x8GB DDR5 6000MHz"
        evidence = build_live_pricing_evidence(
            item=target,
            query="32GB DDR5",
            peers=[exact, conflicting],
            observed_at=datetime.now(timezone.utc).isoformat(),
            max_age_hours=24,
        )
        self.assertEqual(evidence["comparable_count"], 1)
        self.assertEqual(evidence["comparable_prices"], [250.0])

    def test_agent_verified_specs_drive_comparability_for_ambiguous_titles(self) -> None:
        items = [
            listing(str(index), f"Marketplace memory kit {index}", price)
            for index, price in enumerate((180, 220, 240, 260), start=1)
        ]
        for item in items:
            item.matching_debug = {
                "agent_category": "ram",
                "agent_verified_specs": {
                    "generation": "ddr5",
                    "capacity_gb": 32,
                    "module_count": 2,
                    "module_capacity_gb": 16,
                    "speed": 6000,
                    "form_factor": "dimm",
                    "ecc": None,
                },
            }
        evidence = build_live_pricing_evidence(
            item=items[0],
            query="32GB DDR5",
            peers=items[1:],
            observed_at=datetime.now(timezone.utc).isoformat(),
            max_age_hours=24,
        )
        self.assertTrue(evidence["sufficient"])
        self.assertEqual(evidence["comparable_count"], 3)
        self.assertEqual(evidence["suggested_flip_price"], 240)

    def test_unknown_optional_speed_uses_nonconflicting_live_peers(self) -> None:
        target = listing("1", "Generic 32GB 2x16GB DDR5 kit", 150)
        peers = [
            listing("2", "Corsair 32GB 2x16GB DDR5 5600MHz", 300),
            listing("3", "Kingston 32GB 2x16GB DDR5 6000MHz", 315),
            listing("4", "TeamGroup 32GB 2x16GB DDR5 6000MHz", 375),
        ]

        evidence = build_live_pricing_evidence(
            item=target,
            query="32GB DDR5",
            peers=peers,
            observed_at=datetime.now(timezone.utc).isoformat(),
            max_age_hours=24,
        )

        self.assertTrue(evidence["sufficient"])
        self.assertEqual(evidence["comparable_prices"], [300.0, 315.0, 375.0])
        self.assertEqual(evidence["suggested_flip_price"], 315)

    def test_recommendation_marks_profitable_listing_as_buy(self) -> None:
        item = listing("1", "Corsair 2x16GB DDR5 6000MHz", 220)
        pricing = {
            "fresh": True,
            "sufficient": True,
            "suggested_flip_price": 250.0,
            "minimum_comparables": 3,
            "comparable_count": 3,
        }
        recommendation = recommend_listing(
            item,
            ShopperPreferences(
                target_price_dollars=200,
                max_price_dollars=250,
                minimum_profit_dollars=25,
                minimum_margin_percent=10,
            ),
            pricing,
            2.0,
        )
        self.assertEqual(recommendation["status"], "buy")
        self.assertEqual(recommendation["suggested_offer_price"], 200)
        self.assertEqual(recommendation["expected_gross_profit"], 50)

    def test_recommendation_passes_negative_spread_without_message(self) -> None:
        item = listing("1", "Corsair 2x16GB DDR5 6000MHz", 220)
        pricing = {
            "fresh": True,
            "sufficient": True,
            "suggested_flip_price": 200.0,
            "minimum_comparables": 3,
            "comparable_count": 3,
        }
        recommendation = recommend_listing(
            item,
            ShopperPreferences(target_price_dollars=220, max_price_dollars=250),
            pricing,
            2.0,
        )
        self.assertEqual(recommendation["status"], "pass")
        self.assertIsNone(recommendation["seller_message"])

    def test_shipping_listing_is_not_a_local_pickup_recommendation(self) -> None:
        item = listing("1", "Corsair 2x16GB DDR5 6000MHz", 150)
        item.location_text = "Ships to you"
        pricing = {
            "fresh": True,
            "sufficient": True,
            "suggested_flip_price": 250.0,
            "minimum_comparables": 3,
            "comparable_count": 3,
        }
        recommendation = recommend_listing(
            item,
            ShopperPreferences(target_price_dollars=150, max_price_dollars=250),
            pricing,
            None,
        )
        self.assertEqual(recommendation["status"], "pass")

    def test_distance_is_reasonable_for_midtown_to_atlanta_centroid(self) -> None:
        distance = haversine_miles((33.7717, -84.3877), (33.7490, -84.3880))
        self.assertGreater(distance, 1)
        self.assertLess(distance, 3)

    def test_terminal_output_includes_prices_distance_url_and_message(self) -> None:
        item = listing("1", "Corsair 2x16GB DDR5 6000MHz", 200)
        item.seller_name = "Jordan"
        item.shopper = {
            "status": "buy",
            "listed_price": 200,
            "suggested_offer_price": 190,
            "suggested_flip_price": 250,
            "distance": 3.2,
            "distance_unit": "mi",
            "reason": "Fresh live comps support the purchase.",
            "seller_message": "Hi Jordan, is this still available?",
        }
        snapshot = Snapshot(
            generated_at="2026-08-23T00:00:00+00:00",
            city="Atlanta",
            city_slug="atlanta",
            radius_km=64,
            queries=["32GB DDR5"],
            max_price_dollars=None,
            max_results=20,
            scrape_mode="current+suggested",
            session_profile="fb_profile",
            tool_version="0.2.0",
            items=[item],
            shopper_preferences={"home_zip": "30308", "distance_unit": "mi"},
            shopper_summary={"suggested_purchase_count": 1, "needs_live_pricing_count": 0},
        )
        output = format_terminal_recommendations(snapshot, search_radius=40, distance_unit="mi")
        self.assertIn("40 mi", output)
        self.assertIn("[BUY]", output)
        self.assertIn("Offer $190", output)
        self.assertIn("Flip $250", output)
        self.assertIn("Distance ~3.2 mi", output)
        self.assertIn(item.listing_url, output)
        self.assertIn("Hi Jordan", output)

    def test_distance_converts_to_kilometers_for_display(self) -> None:
        self.assertEqual(distance_for_unit(10, "km"), 16.1)

    def test_detail_parser_extracts_seller_and_status(self) -> None:
        details = parse_listing_details(
            """
            <html><head><meta property="og:description" content="A clean RAM kit"></head>
            <body><a href="/marketplace/profile/123">Jordan Smith</a>
            <span>Condition</span><span>Used - Good</span><span>Listed 3 weeks ago</span>
            <button>Message seller</button></body></html>
            """
        )
        self.assertEqual(details["seller_name"], "Jordan Smith")
        self.assertEqual(details["condition"], "Used - Good")
        self.assertEqual(details["listed_age_text"], "Listed 3 weeks ago")
        self.assertEqual(details["availability"], "available")

    def test_detail_parser_does_not_treat_notification_copy_as_sold(self) -> None:
        details = parse_listing_details(
            """
            <html><body>
              <div role="dialog">Let people know if you've sold your item: Old GPU</div>
              <div role="main"><button>Message seller</button><span>32GB DDR5 RAM</span></div>
            </body></html>
            """
        )

        self.assertEqual(details["availability"], "available")

    def test_laptop_memory_is_sodimm_evidence(self) -> None:
        specs = extract_product_specs("DDR5 laptop memory 8GB", "ram")

        self.assertEqual(specs["form_factor"], "sodimm")


if __name__ == "__main__":
    unittest.main()
