from __future__ import annotations

import unittest

from marketplace_scraper.browser import has_authenticated_cookie_names
from marketplace_scraper.matcher import evaluate_product_match, normalize_matching_text, parse_product_query
from marketplace_scraper.matching_profiles import get_profile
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
        url = build_search_url(city_slug="toronto", radius_km=50, query="vhs", max_price_dollars=None)
        self.assertNotIn("maxPrice=", url)

    def test_authenticated_cookie_names(self) -> None:
        self.assertTrue(has_authenticated_cookie_names({"c_user", "xs"}))
        self.assertFalse(has_authenticated_cookie_names({"c_user"}))

    def test_normalize_matching_text_splits_gpu_variants(self) -> None:
        self.assertEqual(normalize_matching_text("RTX3060Ti", profile=get_profile("gpu")), "rtx 3060 ti")

    def test_parse_product_query_explicit_gpu_category(self) -> None:
        query = parse_product_query("RTX 3060 Ti", category="gpu")
        self.assertEqual(query.category, "gpu")
        self.assertEqual(query.category_source, "explicit")
        self.assertEqual(query.series_tokens, ["rtx"])
        self.assertEqual(query.identifier_tokens, ["3060"])
        self.assertEqual(query.modifier_tokens, ["ti"])

    def test_parse_product_query_inferrs_gpu_category(self) -> None:
        query = parse_product_query("RTX 3060")
        self.assertEqual(query.category, "gpu")
        self.assertEqual(query.category_source, "inferred")
        self.assertEqual(query.series_tokens, ["rtx"])
        self.assertEqual(query.identifier_tokens, ["3060"])

    def test_parse_product_query_defaults_to_generic_category(self) -> None:
        query = parse_product_query("office chair")
        self.assertEqual(query.category, "generic")
        self.assertEqual(query.category_source, "inferred")
        self.assertEqual(query.identifier_tokens, [])
        self.assertEqual(query.generic_terms, ["office", "chair"])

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

    def test_product_match_generic_query_without_identifiers(self) -> None:
        query = parse_product_query("office chair")
        evaluation = evaluate_product_match(query, "Ergonomic Office Chair with Lumbar Support")
        self.assertEqual(evaluation.match_type, "strong")
        self.assertFalse(evaluation.hard_reject)

    def test_product_match_gpu_identifier_without_family_falls_back_with_gpu_context(self) -> None:
        query = parse_product_query("RTX 5060")
        evaluation = evaluate_product_match(query, "MSI 5060 8GB GPU")
        self.assertEqual(evaluation.match_type, "fallback")
        self.assertFalse(evaluation.hard_reject)

    def test_product_match_gpu_identifier_without_family_falls_back_with_modifier_context(self) -> None:
        query = parse_product_query("RTX 4070")
        evaluation = evaluate_product_match(query, "4070 Super 12GB")
        self.assertEqual(evaluation.match_type, "fallback")
        self.assertFalse(evaluation.hard_reject)

    def test_parse_product_query_infers_gpu_from_identifier_and_modifier(self) -> None:
        query = parse_product_query("2080 Ti")
        self.assertEqual(query.category, "gpu")
        self.assertEqual(query.category_source, "inferred")
        self.assertEqual(query.identifier_tokens, ["2080"])
        self.assertEqual(query.modifier_tokens, ["ti"])

    def test_parse_product_query_infers_gpu_from_fused_identifier_modifier(self) -> None:
        query = parse_product_query("2080Ti")
        self.assertEqual(query.category, "gpu")
        self.assertEqual(query.identifier_tokens, ["2080"])
        self.assertEqual(query.modifier_tokens, ["ti"])

    def test_product_match_strong_for_identifier_plus_modifier_query(self) -> None:
        query = parse_product_query("2080 Ti")
        evaluation = evaluate_product_match(query, "EVGA GeForce RTX 2080 Ti XC Ultra")
        self.assertEqual(evaluation.match_type, "strong")
        self.assertFalse(evaluation.hard_reject)

    def test_product_match_rejects_identifier_modifier_against_noise(self) -> None:
        query = parse_product_query("2080 Ti")
        evaluation = evaluate_product_match(query, "Titanium Bicycle Frame")
        self.assertEqual(evaluation.match_type, "reject")

    def test_product_match_series_typo_falls_back(self) -> None:
        query = parse_product_query("GTX 3080")
        evaluation = evaluate_product_match(query, "MSI GeForce RTX 3080 Founders Edition")
        self.assertEqual(evaluation.match_type, "fallback")
        self.assertFalse(evaluation.hard_reject)
        self.assertTrue(any(reason.startswith("series_typo:") for reason in evaluation.reasons))

    def test_ram_profile_normalizes_kit_capacity(self) -> None:
        query = parse_product_query("32GB DDR5")
        evaluation = evaluate_product_match(query, "Corsair Vengeance 2x16GB DDR5 6000MHz")
        self.assertEqual(query.category, "ram")
        self.assertEqual(evaluation.match_type, "strong")

    def test_ram_profile_rejects_wrong_generation(self) -> None:
        query = parse_product_query("32GB DDR5")
        evaluation = evaluate_product_match(query, "Corsair Vengeance 32GB DDR4")
        self.assertEqual(evaluation.match_type, "reject")
        self.assertTrue(evaluation.hard_reject)

    def test_storage_profile_rejects_wrong_capacity(self) -> None:
        query = parse_product_query("2TB NVMe SSD")
        evaluation = evaluate_product_match(query, "Samsung 990 Pro 1TB NVMe SSD")
        self.assertEqual(query.category, "storage")
        self.assertEqual(evaluation.match_type, "reject")

    def test_ram_profile_rejects_complete_system(self) -> None:
        query = parse_product_query("32GB DDR5")
        evaluation = evaluate_product_match(query, "Gaming PC with 32GB DDR5 RAM and RTX 4070")
        self.assertEqual(evaluation.match_type, "reject")
        self.assertTrue(evaluation.hard_reject)

    def test_storage_profile_rejects_complete_system(self) -> None:
        query = parse_product_query("2TB NVMe SSD")
        evaluation = evaluate_product_match(query, "Workstation computer with 2TB NVMe SSD")
        self.assertEqual(evaluation.match_type, "reject")
        self.assertTrue(evaluation.hard_reject)

    def test_console_profile_rejects_accessory(self) -> None:
        query = parse_product_query("Playstation 5")
        evaluation = evaluate_product_match(query, "PS5 DualSense Controller")
        self.assertEqual(evaluation.match_type, "reject")
        self.assertTrue(evaluation.hard_reject)


if __name__ == "__main__":
    unittest.main()
