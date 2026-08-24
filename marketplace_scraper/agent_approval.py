from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .models import Snapshot


REVIEW_SCHEMA_VERSION = "1.0"
PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
VALID_REVIEW_STATUSES = frozenset({PENDING, APPROVED, REJECTED})
ELIGIBLE_RECOMMENDATION_STATUSES = frozenset({"buy", "consider", "negotiate"})


class ReviewQueueError(ValueError):
    """Raised when an outreach review queue violates an approval invariant."""


class ExplicitApprovalRequired(ReviewQueueError):
    """Raised when code attempts to approve outreach without explicit confirmation."""


@dataclass
class OutreachReviewItem:
    review_id: str
    listing_item_id: str
    listing_url: str
    title: str | None
    seller_name: str | None
    recommendation_status: str
    suggested_offer_price: float | None
    message_draft: str
    created_at: str
    status: str = PENDING
    decision_at: str | None = None
    decision_note: str | None = None

    def __post_init__(self) -> None:
        self.review_id = _required_text(self.review_id, "review_id")
        self.listing_item_id = _required_text(self.listing_item_id, "listing_item_id")
        self.listing_url = _required_text(self.listing_url, "listing_url")
        self.recommendation_status = _required_text(
            self.recommendation_status, "recommendation_status"
        ).lower()
        self.message_draft = _required_text(self.message_draft, "message_draft")
        self.created_at = _timestamp(self.created_at, "created_at")
        if self.title is not None:
            self.title = _optional_text(self.title, "title")
        if self.seller_name is not None:
            self.seller_name = _optional_text(self.seller_name, "seller_name")
        self.status = _required_text(self.status, "status").lower()
        if self.status not in VALID_REVIEW_STATUSES:
            raise ReviewQueueError(f"Unknown review status: {self.status!r}.")
        if self.recommendation_status not in ELIGIBLE_RECOMMENDATION_STATUSES:
            raise ReviewQueueError(
                "Outreach review items require an eligible recommendation; "
                f"got {self.recommendation_status!r}."
            )
        if self.suggested_offer_price is not None:
            if isinstance(self.suggested_offer_price, bool) or not isinstance(
                self.suggested_offer_price, (int, float)
            ):
                raise ReviewQueueError("suggested_offer_price must be numeric or null.")
            self.suggested_offer_price = float(self.suggested_offer_price)
        if self.status == PENDING:
            if self.decision_at is not None or self.decision_note is not None:
                raise ReviewQueueError("Pending reviews cannot contain a decision timestamp or note.")
        else:
            if self.decision_at is None:
                raise ReviewQueueError("Decided reviews require a decision timestamp.")
            self.decision_at = _timestamp(self.decision_at, "decision_at")
        if self.decision_note is not None:
            self.decision_note = _optional_text(self.decision_note, "decision_note")

    @property
    def is_approvable(self) -> bool:
        return (
            self.status == PENDING
            and self.recommendation_status in ELIGIBLE_RECOMMENDATION_STATUSES
            and bool(self.message_draft.strip())
        )

    def approve(
        self,
        *,
        explicit: bool = False,
        note: str | None = None,
        approved_at: str | datetime | None = None,
    ) -> None:
        if explicit is not True:
            raise ExplicitApprovalRequired(
                "Seller outreach approval must be explicit; pass explicit=True after reviewing the draft."
            )
        self._require_pending_and_eligible()
        decision_at = _timestamp(approved_at, "approved_at")
        decision_note = _optional_text(note, "note") if note is not None else None
        self.status = APPROVED
        self.decision_at = decision_at
        self.decision_note = decision_note

    def reject(
        self,
        *,
        note: str | None = None,
        rejected_at: str | datetime | None = None,
    ) -> None:
        if self.status != PENDING:
            raise ReviewQueueError(
                f"Review {self.review_id!r} is already {self.status}; decisions are final."
            )
        decision_at = _timestamp(rejected_at, "rejected_at")
        decision_note = _optional_text(note, "note") if note is not None else None
        self.status = REJECTED
        self.decision_at = decision_at
        self.decision_note = decision_note

    def _require_pending_and_eligible(self) -> None:
        if self.status != PENDING:
            raise ReviewQueueError(
                f"Review {self.review_id!r} is already {self.status}; decisions are final."
            )
        if self.recommendation_status not in ELIGIBLE_RECOMMENDATION_STATUSES:
            raise ReviewQueueError(
                f"Cannot approve a {self.recommendation_status!r} recommendation."
            )
        if not self.message_draft.strip():
            raise ReviewQueueError("Cannot approve outreach without a message draft.")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "OutreachReviewItem":
        if not isinstance(payload, Mapping):
            raise ReviewQueueError("Each review item must be a JSON object.")
        required = {
            "review_id",
            "listing_item_id",
            "listing_url",
            "recommendation_status",
            "message_draft",
            "created_at",
        }
        missing = sorted(required - payload.keys())
        if missing:
            raise ReviewQueueError(f"Review item is missing fields: {', '.join(missing)}.")
        return cls(
            review_id=payload["review_id"],
            listing_item_id=payload["listing_item_id"],
            listing_url=payload["listing_url"],
            title=payload.get("title"),
            seller_name=payload.get("seller_name"),
            recommendation_status=payload["recommendation_status"],
            suggested_offer_price=payload.get("suggested_offer_price"),
            message_draft=payload["message_draft"],
            created_at=payload["created_at"],
            status=payload.get("status", PENDING),
            decision_at=payload.get("decision_at"),
            decision_note=payload.get("decision_note"),
        )


@dataclass
class OutreachReviewQueue:
    created_at: str
    source_snapshot_generated_at: str | None
    items: list[OutreachReviewItem] = field(default_factory=list)
    schema_version: str = REVIEW_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != REVIEW_SCHEMA_VERSION:
            raise ReviewQueueError(
                f"Unsupported review schema {self.schema_version!r}; expected {REVIEW_SCHEMA_VERSION!r}."
            )
        self.created_at = _timestamp(self.created_at, "created_at")
        if self.source_snapshot_generated_at is not None:
            self.source_snapshot_generated_at = _timestamp(
                self.source_snapshot_generated_at, "source_snapshot_generated_at"
            )
        seen: set[str] = set()
        for item in self.items:
            if not isinstance(item, OutreachReviewItem):
                raise ReviewQueueError("Queue items must be OutreachReviewItem instances.")
            if item.review_id in seen:
                raise ReviewQueueError(f"Duplicate review id: {item.review_id!r}.")
            seen.add(item.review_id)

    def approve(
        self,
        review_id: str,
        *,
        explicit: bool = False,
        note: str | None = None,
        approved_at: str | datetime | None = None,
    ) -> OutreachReviewItem:
        item = self.get(review_id)
        item.approve(explicit=explicit, note=note, approved_at=approved_at)
        return item

    def reject(
        self,
        review_id: str,
        *,
        note: str | None = None,
        rejected_at: str | datetime | None = None,
    ) -> OutreachReviewItem:
        item = self.get(review_id)
        item.reject(note=note, rejected_at=rejected_at)
        return item

    def get(self, review_id: str) -> OutreachReviewItem:
        for item in self.items:
            if item.review_id == review_id:
                return item
        raise ReviewQueueError(f"Unknown review id: {review_id!r}.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "created_at": self.created_at,
            "source_snapshot_generated_at": self.source_snapshot_generated_at,
            "items": [item.to_dict() for item in self.items],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "OutreachReviewQueue":
        if not isinstance(payload, Mapping):
            raise ReviewQueueError("Review queue JSON must be an object.")
        required = {"schema_version", "created_at", "items"}
        missing = sorted(required - payload.keys())
        if missing:
            raise ReviewQueueError(f"Review queue is missing fields: {', '.join(missing)}.")
        raw_items = payload.get("items")
        if not isinstance(raw_items, list):
            raise ReviewQueueError("Review queue items must be a JSON array.")
        return cls(
            schema_version=payload.get("schema_version", ""),
            created_at=payload.get("created_at"),
            source_snapshot_generated_at=payload.get("source_snapshot_generated_at"),
            items=[OutreachReviewItem.from_dict(item) for item in raw_items],
        )


def build_outreach_review_queue(
    snapshot: Snapshot,
    *,
    created_at: str | datetime | None = None,
) -> OutreachReviewQueue:
    """Build an offline queue containing only reviewable seller-message drafts."""

    queue_created_at = _timestamp(created_at, "created_at")
    items: list[OutreachReviewItem] = []
    for listing in snapshot.items:
        recommendation = listing.shopper
        if not isinstance(recommendation, Mapping):
            continue
        recommendation_status = str(recommendation.get("status", "")).strip().lower()
        message_draft = recommendation.get("seller_message")
        requires_review = recommendation.get("message_requires_user_review") is True
        if recommendation_status not in ELIGIBLE_RECOMMENDATION_STATUSES:
            continue
        if not requires_review or not isinstance(message_draft, str) or not message_draft.strip():
            continue
        items.append(
            OutreachReviewItem(
                review_id=f"facebook:{listing.item_id}",
                listing_item_id=listing.item_id,
                listing_url=listing.listing_url,
                title=listing.title,
                seller_name=listing.seller_name,
                recommendation_status=recommendation_status,
                suggested_offer_price=recommendation.get("suggested_offer_price"),
                message_draft=message_draft,
                created_at=queue_created_at,
            )
        )
    return OutreachReviewQueue(
        created_at=queue_created_at,
        source_snapshot_generated_at=snapshot.generated_at,
        items=items,
    )


def save_review_queue(queue: OutreachReviewQueue, path: Path | str) -> Path:
    """Atomically save a validated queue as owner-readable JSON."""

    if not isinstance(queue, OutreachReviewQueue):
        raise ReviewQueueError("queue must be an OutreachReviewQueue instance.")
    validated_payload = OutreachReviewQueue.from_dict(queue.to_dict()).to_dict()
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(validated_payload, handle, indent=2, sort_keys=True, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, output_path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
    return output_path


def load_review_queue(path: Path | str) -> OutreachReviewQueue:
    input_path = Path(path)
    try:
        with input_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ReviewQueueError(f"Could not read review queue {input_path}: {exc}") from exc
    return OutreachReviewQueue.from_dict(payload)


def format_review_queue(queue: OutreachReviewQueue) -> str:
    counts = {status: 0 for status in (PENDING, APPROVED, REJECTED)}
    for item in queue.items:
        counts[item.status] += 1
    lines = [
        "Seller Outreach Review Queue (offline; no messages are sent)",
        f"Created: {queue.created_at}",
        (
            f"Pending: {counts[PENDING]} | Approved: {counts[APPROVED]} | "
            f"Rejected: {counts[REJECTED]}"
        ),
    ]
    if not queue.items:
        lines.append("No eligible seller message drafts require review.")
        return "\n".join(lines)

    for item in queue.items:
        offer = (
            f"${item.suggested_offer_price:,.2f}"
            if item.suggested_offer_price is not None
            else "not specified"
        )
        lines.extend(
            [
                "",
                f"[{item.status.upper()}] {_terminal_safe(item.review_id)}",
                f"  Listing: {_terminal_safe(item.title or 'Untitled listing')}",
                f"  URL: {_terminal_safe(item.listing_url)}",
                (
                    f"  Recommendation: {item.recommendation_status.upper()} | "
                    f"Suggested offer: {offer}"
                ),
                "  Message draft (review only):",
            ]
        )
        for message_line in _terminal_safe(item.message_draft).splitlines() or [""]:
            lines.append(f"    {message_line}")
        if item.decision_at:
            lines.append(f"  Decision time: {item.decision_at}")
        if item.decision_note:
            lines.append(f"  Note: {_terminal_safe(item.decision_note)}")
    if counts[PENDING]:
        lines.extend(
            [
                "",
                "Approval is a local review decision only; this module has no sending behavior.",
                "Explicit approval requires approve(review_id, explicit=True).",
            ]
        )
    return "\n".join(lines)


def _required_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReviewQueueError(f"{field_name} must be a non-empty string.")
    return value.strip()


def _optional_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReviewQueueError(f"{field_name} must be a non-empty string when provided.")
    return value.strip()


def _timestamp(value: str | datetime | None, field_name: str) -> str:
    if value is None:
        parsed = datetime.now(timezone.utc)
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ReviewQueueError(f"{field_name} must be an ISO-8601 timestamp.") from exc
    else:
        raise ReviewQueueError(f"{field_name} must be an ISO-8601 timestamp.")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ReviewQueueError(f"{field_name} must include a timezone.")
    return parsed.astimezone(timezone.utc).isoformat()


def _terminal_safe(value: str) -> str:
    return "".join(
        character
        for character in value
        if character in {"\n", "\t"} or ord(character) >= 32
    )
