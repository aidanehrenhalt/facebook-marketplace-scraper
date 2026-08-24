from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from marketplace_scraper.agent_approval import (
    APPROVED,
    PENDING,
    REJECTED,
    ExplicitApprovalRequired,
    OutreachReviewItem,
    ReviewQueueError,
    build_outreach_review_queue,
    format_review_queue,
    load_review_queue,
    save_review_queue,
)
from marketplace_scraper.models import Listing, Snapshot


CREATED_AT = "2026-08-23T15:30:00+00:00"
APPROVED_AT = "2026-08-23T16:00:00+00:00"


def listing(item_id: str, status: str, message: str | None, *, requires_review: bool = True) -> Listing:
    item = Listing(
        item_id=item_id,
        title=f"Listing {item_id}",
        listing_url=f"https://www.facebook.com/marketplace/item/{item_id}",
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
        match_score=100,
        scraped_at=CREATED_AT,
        seller_name="Jordan",
    )
    item.shopper = {
        "status": status,
        "suggested_offer_price": 190,
        "seller_message": message,
        "message_requires_user_review": requires_review,
    }
    return item


def snapshot_with(items: list[Listing]) -> Snapshot:
    return Snapshot(
        generated_at=CREATED_AT,
        city="Atlanta",
        city_slug="atlanta",
        radius_km=40,
        queries=["32GB DDR5"],
        max_price_dollars=250,
        max_results=20,
        scrape_mode="current",
        session_profile="fb_profile",
        tool_version="0.2.0",
        items=items,
    )


class OutreachReviewQueueTests(unittest.TestCase):
    def test_queue_contains_only_eligible_reviewable_message_drafts(self) -> None:
        queue = build_outreach_review_queue(
            snapshot_with(
                [
                    listing("1", "buy", "Hi Jordan, would you take $190?"),
                    listing("2", "consider", "Hi Jordan, is this available?"),
                    listing("3", "pass", "This must never be approved."),
                    listing("4", "needs_live_pricing", "This is not purchase-eligible."),
                    listing("5", "buy", None),
                    listing("6", "buy", "Hidden draft", requires_review=False),
                ]
            ),
            created_at=CREATED_AT,
        )

        self.assertEqual([item.listing_item_id for item in queue.items], ["1", "2"])
        self.assertTrue(all(item.status == PENDING for item in queue.items))

    def test_approval_requires_explicit_confirmation_and_records_timestamp_and_note(self) -> None:
        queue = build_outreach_review_queue(
            snapshot_with([listing("1", "buy", "Hi Jordan, would you take $190?")]),
            created_at=CREATED_AT,
        )

        with self.assertRaises(ExplicitApprovalRequired):
            queue.approve("facebook:1")

        approved = queue.approve(
            "facebook:1",
            explicit=True,
            note="Price and pickup details reviewed.",
            approved_at=APPROVED_AT,
        )
        self.assertEqual(approved.status, APPROVED)
        self.assertEqual(approved.decision_at, APPROVED_AT)
        self.assertEqual(approved.decision_note, "Price and pickup details reviewed.")

    def test_rejection_is_final_and_timestamped(self) -> None:
        queue = build_outreach_review_queue(
            snapshot_with([listing("1", "buy", "Draft")]),
            created_at=CREATED_AT,
        )
        rejected = queue.reject("facebook:1", note="Offer is too low.", rejected_at=APPROVED_AT)
        self.assertEqual(rejected.status, REJECTED)
        self.assertEqual(rejected.decision_at, APPROVED_AT)
        with self.assertRaises(ReviewQueueError):
            queue.approve("facebook:1", explicit=True)

    def test_failed_approval_validation_does_not_change_pending_state(self) -> None:
        queue = build_outreach_review_queue(
            snapshot_with([listing("1", "buy", "Draft")]),
            created_at=CREATED_AT,
        )
        with self.assertRaisesRegex(ReviewQueueError, "note"):
            queue.approve("facebook:1", explicit=True, note="   ")
        self.assertEqual(queue.items[0].status, PENDING)
        self.assertIsNone(queue.items[0].decision_at)

    def test_approval_defensively_rejects_pass_or_missing_message(self) -> None:
        queue = build_outreach_review_queue(
            snapshot_with([listing("1", "buy", "Draft")]),
            created_at=CREATED_AT,
        )
        queue.items[0].recommendation_status = "pass"
        with self.assertRaisesRegex(ReviewQueueError, "Cannot approve"):
            queue.approve("facebook:1", explicit=True)

        queue.items[0].recommendation_status = "buy"
        queue.items[0].message_draft = ""
        with self.assertRaisesRegex(ReviewQueueError, "without a message"):
            queue.approve("facebook:1", explicit=True)

    def test_queue_round_trips_as_atomic_json(self) -> None:
        queue = build_outreach_review_queue(
            snapshot_with([listing("1", "buy", "Draft")]),
            created_at=CREATED_AT,
        )
        queue.approve("facebook:1", explicit=True, approved_at=APPROVED_AT)

        with tempfile.TemporaryDirectory() as tmpdir:
            path = save_review_queue(queue, Path(tmpdir) / "nested" / "review.json")
            loaded = load_review_queue(path)
            temporary_files = list(path.parent.glob("*.tmp"))

        self.assertEqual(loaded.to_dict(), queue.to_dict())
        self.assertEqual(temporary_files, [])

    def test_load_rejects_tampered_pass_item(self) -> None:
        item = OutreachReviewItem(
            review_id="facebook:1",
            listing_item_id="1",
            listing_url="https://www.facebook.com/marketplace/item/1",
            title="Listing 1",
            seller_name="Jordan",
            recommendation_status="buy",
            suggested_offer_price=190,
            message_draft="Draft",
            created_at=CREATED_AT,
        )
        payload = {
            "schema_version": "1.0",
            "created_at": CREATED_AT,
            "source_snapshot_generated_at": CREATED_AT,
            "items": [item.to_dict()],
        }
        payload["items"][0]["recommendation_status"] = "pass"

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "review.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(ReviewQueueError, "eligible recommendation"):
                load_review_queue(path)

    def test_save_revalidates_mutated_items(self) -> None:
        queue = build_outreach_review_queue(
            snapshot_with([listing("1", "buy", "Draft")]),
            created_at=CREATED_AT,
        )
        queue.items[0].message_draft = ""
        with tempfile.TemporaryDirectory() as tmpdir:
            with self.assertRaisesRegex(ReviewQueueError, "message_draft"):
                save_review_queue(queue, Path(tmpdir) / "review.json")

    def test_terminal_format_is_review_oriented_and_sanitizes_escape_codes(self) -> None:
        queue = build_outreach_review_queue(
            snapshot_with([listing("1", "buy", "Hi Jordan,\nWould you take $190?\x1b[31m")]),
            created_at=CREATED_AT,
        )
        output = format_review_queue(queue)
        self.assertIn("offline; no messages are sent", output)
        self.assertIn("[PENDING] facebook:1", output)
        self.assertIn("Explicit approval", output)
        self.assertNotIn("\x1b", output)


if __name__ == "__main__":
    unittest.main()
