from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from marketplace_scraper.cli import build_parser, main
from marketplace_scraper.draft_listing import (
    DraftFillReport,
    DraftListingSpec,
    ExistingDraftSnapshot,
    MarketplaceDraftBrowser,
    trial_evga_rtx_3080_ti_spec,
    write_draft_artifact,
)
from marketplace_scraper.listing_copy import render_marketplace_description


class DraftListingSpecTests(unittest.TestCase):
    def test_trial_spec_omits_unasked_for_price_and_images(self) -> None:
        spec = trial_evga_rtx_3080_ti_spec()
        self.assertEqual(spec.condition, "New")
        self.assertIsNone(spec.price_dollars)
        self.assertEqual(spec.images, ())
        self.assertIn("inspect the box and model", spec.description)

    def test_spec_round_trips_json_shape(self) -> None:
        spec = DraftListingSpec(
            title="GPU",
            description="Details",
            price_dollars=500,
            details=(("Brand", "EVGA"),),
            images=("box.jpg",),
        )
        restored = DraftListingSpec.from_dict(spec.to_dict())
        self.assertEqual(restored, spec)

    def test_artifact_records_no_publish_safety_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_draft_artifact(trial_evga_rtx_3080_ti_spec(), output_dir=tmpdir)
            payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["artifact_type"], "facebook_marketplace_draft")
        self.assertFalse(payload["safety"]["publish_clicked"])
        self.assertTrue(payload["safety"]["human_review_required"])

    def test_existing_draft_snapshot_records_non_publish_state(self) -> None:
        snapshot = ExistingDraftSnapshot(
            match="GAMEMAX 850W",
            page_url="https://www.facebook.com/marketplace/edit/?listing_id=1",
            title="GAMEMAX 850W Modular PSU",
            image_preview_count=2,
        )

        payload = snapshot.to_dict()

        self.assertEqual(payload["image_preview_count"], 2)
        self.assertFalse(payload["publish_clicked"])


class FakeLocator:
    def __init__(self, *, option: bool = False) -> None:
        self.values: list[str] = []
        self.clicked = 0
        self.option = option

    def count(self) -> int:
        return 1

    def nth(self, _index: int) -> "FakeLocator":
        return self

    def is_visible(self) -> bool:
        return True

    def fill(self, value: str) -> None:
        self.values.append(value)

    def click(self) -> None:
        self.clicked += 1


class FakeDraftPage:
    url = "https://www.facebook.com/marketplace/create/item/"

    def __init__(self) -> None:
        self.locators: dict[str, FakeLocator] = {}
        self.publish_clicked = False

    def locator(self, selector: str) -> FakeLocator:
        if "Title" in selector or "title" in selector:
            return self.locators.setdefault("title", FakeLocator())
        if "Description" in selector or "description" in selector:
            return self.locators.setdefault("description", FakeLocator())
        if "Price" in selector or "price" in selector:
            return self.locators.setdefault("price", FakeLocator())
        if "category" in selector.lower() or "condition" in selector.lower():
            return self.locators.setdefault("choice", FakeLocator())
        return FakeLocator()

    def get_by_role(self, role: str, **_kwargs: object) -> FakeLocator:
        if role == "option":
            return FakeLocator(option=True)
        self.publish_clicked = True
        raise AssertionError("publish controls must never be queried")


class MarketplaceDraftBrowserTests(unittest.TestCase):
    def test_fill_draft_fills_text_and_does_not_publish(self) -> None:
        browser = MarketplaceDraftBrowser()
        browser.page = FakeDraftPage()
        spec = DraftListingSpec(title="GPU", description="A GPU", details=(("Brand", "EVGA"),))

        report = browser.fill_draft(spec)

        self.assertIn("title", report.filled_fields)
        self.assertIn("description", report.filled_fields)
        self.assertIn("price (omitted)", report.skipped_fields)
        self.assertFalse(report.publish_clicked)
        self.assertFalse(browser.page.publish_clicked)

    def test_primary_copy_update_preserves_unspecified_description(self) -> None:
        browser = MarketplaceDraftBrowser()
        browser.page = FakeDraftPage()

        report = browser.fill_primary_copy(title="Updated GPU")

        self.assertEqual(browser.page.locators["title"].values, ["Updated GPU"])
        self.assertNotIn("description", browser.page.locators)
        self.assertIn("description (preserved)", report.skipped_fields)


class ListingCopyTests(unittest.TestCase):
    def test_psu_template_omits_unverified_claims_and_keeps_pickup_footer(self) -> None:
        copy = render_marketplace_description(
            "psu",
            {
                "display_name": "GAMEMAX RGB-850 850W 80+ Gold Fully Modular RGB PSU",
                "condition": "Used - Good",
                "specs": "Wattage: 850 W\nEfficiency: 80+ Gold\nModularity: Fully modular",
                "included_items": "PSU and original retail box shown in photos.",
            },
        )

        self.assertIn("CONDITION", copy)
        self.assertIn("SPECS", copy)
        self.assertIn("LOCAL PICKUP", copy)
        self.assertNotIn("tested", copy.casefold())


class DraftCliTests(unittest.TestCase):
    def test_listing_draft_preview_is_offline(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["listing", "draft", "--trial", "evga-rtx-3080-ti"])
        self.assertEqual(args.listing_command, "draft")
        with tempfile.TemporaryDirectory() as tmpdir:
            result = main(["listing", "draft", "--trial", "evga-rtx-3080-ti", "--output-dir", tmpdir])
            self.assertEqual(result, 0)
            artifacts = list(Path(tmpdir).glob("*.json"))
        self.assertEqual(len(artifacts), 1)

    def test_apply_uses_browser_fill_and_never_publish(self) -> None:
        fake_report = DraftFillReport(
            page_url="https://www.facebook.com/marketplace/create/item/",
            filled_fields=("title",),
            skipped_fields=("price (omitted)",),
            publish_clicked=False,
        )
        fake_browser = Mock()
        fake_browser.__enter__ = Mock(return_value=fake_browser)
        fake_browser.__exit__ = Mock(return_value=None)
        fake_browser.fill_draft.return_value = fake_report
        with tempfile.TemporaryDirectory() as tmpdir, patch(
            "marketplace_scraper.draft_listing.MarketplaceDraftBrowser", return_value=fake_browser
        ) as browser_class:
            result = main(
                [
                    "draft",
                    "--trial",
                    "evga-rtx-3080-ti",
                    "--apply",
                    "--output-dir",
                    tmpdir,
                ]
            )
        self.assertEqual(result, 0)
        browser_class.assert_called_once()
        fake_browser.open_create_form.assert_called_once_with()
        fake_browser.fill_draft.assert_called_once()
        self.assertFalse(fake_report.publish_clicked)

    def test_edit_existing_draft_requires_apply_gate(self) -> None:
        result = main(["listing", "edit-draft", "--match", "GAMEMAX 850W"])

        self.assertEqual(result, 0)


if __name__ == "__main__":
    unittest.main()
