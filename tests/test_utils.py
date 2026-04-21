from __future__ import annotations

import unittest

from marketplace_scraper.browser import has_authenticated_cookie_names
from marketplace_scraper.matcher import evaluate_product_match, normalize_matching_text, parse_product_query
from marketplace_scraper.utils import (
    build_search_url,
    extract_item_id,
    normalize_listing_url,
    parse_price_text,
    resolve_city,
    sanitize_filename_component,
)


class UtilsTests(unittest.TestCase):
    def test_extract_item_id_from_relative_url(self) -> None:
        item_id = extract_item_id("/marketplace/item/123456789/?ref=search")
        self.assertEqual(item_id, "123456789")

    def test_normalize_listing_url_strips_query_string(self) -> None:
        normalized = normalize_listing_url(
            "https://www.facebook.com/marketplace/item/959718359975314/"
            "?ref=search&referral_code=null&referral_story_type=post"
        )
        self.assertEqual(normalized, "https://www.facebook.com/marketplace/item/959718359975314")

    def test_normalize_listing_url_strips_query_string_from_relative_url(self) -> None:
        normalized = normalize_listing_url("/marketplace/item/959718359975314/?ref=search")
        self.assertEqual(normalized, "https://www.facebook.com/marketplace/item/959718359975314")

    def test_parse_free_price(self) -> None:
        amount, currency = parse_price_text("Free")
        self.assertEqual(amount, 0.0)
        self.assertEqual(currency, "FREE")

    def test_parse_currency_price(self) -> None:
        amount, currency = parse_price_text("C$1,250")
        self.assertEqual(amount, 1250.0)
        self.assertEqual(currency, "C$")

    def test_resolve_city_known_alias(self) -> None:
        city_name, city_slug = resolve_city("Toronto")
        self.assertEqual(city_name, "Toronto")
        self.assertEqual(city_slug, "toronto")

    def test_sanitize_filename_component(self) -> None:
        self.assertEqual(sanitize_filename_component("Film Camera / VHS"), "film_camera_vhs")

    def test_build_search_url_omits_max_price_when_unset(self) -> None:
        url = build_search_url(city_slug="toronto", radius_km=50, query="vhs", max_price_cents=None)
        self.assertNotIn("maxPrice=", url)

    def test_authenticated_cookie_names(self) -> None:
        self.assertTrue(has_authenticated_cookie_names({"c_user", "xs"}))
        self.assertFalse(has_authenticated_cookie_names({"c_user"}))

    def test_normalize_matching_text_splits_gpu_variants(self) -> None:
        self.assertEqual(normalize_matching_text("RTX3060Ti"), "rtx 3060 ti")

    def test_product_match_strong_for_same_model(self) -> None:
        query = parse_product_query("RTX 3060")
        evaluation = evaluate_product_match(query, "ASUS Dual GeForce RTX 3060 12GB")
        self.assertEqual(evaluation.match_type, "strong")

    def test_product_match_rejects_mismatched_model(self) -> None:
        query = parse_product_query("RTX 3060")
        evaluation = evaluate_product_match(query, "Gaming PC with RTX 4060 Ti")
        self.assertEqual(evaluation.match_type, "reject")
        self.assertTrue(evaluation.hard_reject)

    def test_product_match_fallback_on_suffix_difference(self) -> None:
        query = parse_product_query("RTX 3060 Ti")
        evaluation = evaluate_product_match(query, "MSI GeForce RTX 3060 12GB")
        self.assertEqual(evaluation.match_type, "fallback")


if __name__ == "__main__":
    unittest.main()
