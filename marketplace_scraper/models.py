from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Listing:
    item_id: str
    title: str | None
    listing_url: str
    image_url: str | None
    price_text: str | None
    price_amount: float | None
    currency: str | None
    location_text: str | None
    is_suggested: bool
    source_mode: str
    has_just_listed_pill: bool
    item_type: str
    match_type: str
    match_score: int
    scraped_at: str
    seller_name: str | None = None
    description: str | None = None
    condition: str | None = None
    listed_age_text: str | None = None
    availability: str = "unknown"
    matching_debug: dict[str, Any] = field(default_factory=dict)
    detail_debug: dict[str, Any] = field(default_factory=dict)
    shopper: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class QueryRunReport:
    query: str
    source_mode: str
    raw_listing_nodes: int
    parsed_candidates: int
    extraction_reject_count: int
    rejected_count: int
    strong_match_count: int
    fallback_match_count: int
    accepted_count: int
    items: list[Listing]
    rejected_examples: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Snapshot:
    generated_at: str
    city: str
    city_slug: str
    radius_km: int
    queries: list[str]
    max_price_dollars: int | None
    max_results: int
    scrape_mode: str
    session_profile: str
    tool_version: str
    items: list[Listing]
    schema_version: str = "2.0"
    query_runs: list[QueryRunReport] = field(default_factory=list)
    shopper_preferences: dict[str, Any] = field(default_factory=dict)
    shopper_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["items"] = [item.to_dict() for item in self.items]
        payload["query_runs"] = [run.to_dict() for run in self.query_runs]
        return payload
