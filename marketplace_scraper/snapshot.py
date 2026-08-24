from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from .models import Snapshot
from .utils import ensure_directory, sanitize_filename_component

DEFAULT_SNAPSHOT_DIR = Path("data/snapshots")
DEFAULT_CLEAR_OUTPUT_DIR = Path("data/clear_output")
DEFAULT_RECOMMENDATIONS_DIR = Path("data/recommendations")
DEFAULT_LATEST_COMPS_PATH = Path("data/latest-comps.json")


def snapshot_filename(city: str, queries: list[str]) -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    city_part = sanitize_filename_component(city)
    query_part = sanitize_filename_component("_".join(queries[:2]))
    return f"{timestamp}_{city_part}_{query_part}.json"


def clear_output_filename(city: str, queries: list[str]) -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    city_part = sanitize_filename_component(city)
    query_part = sanitize_filename_component("_".join(queries[:2]))
    return f"{timestamp}_{city_part}_{query_part}.csv"


def recommendations_filename(city: str, queries: list[str]) -> str:
    return clear_output_filename(city, queries).replace(".csv", "_recommendations.csv")


def write_snapshot(snapshot: Snapshot, output_dir: Path | str = DEFAULT_SNAPSHOT_DIR) -> Path:
    output_path = ensure_directory(Path(output_dir))
    file_path = output_path / snapshot_filename(snapshot.city, snapshot.queries)
    with file_path.open("w", encoding="utf-8") as handle:
        json.dump(snapshot.to_dict(), handle, indent=2)
    return file_path


def write_clear_output(snapshot: Snapshot, output_dir: Path | str = DEFAULT_CLEAR_OUTPUT_DIR) -> Path:
    output_path = ensure_directory(Path(output_dir))
    file_path = output_path / clear_output_filename(snapshot.city, snapshot.queries)
    with file_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Title", "Listing URL", "Price"])
        for item in snapshot.items:
            writer.writerow(
                [
                    item.title or "",
                    item.listing_url,
                    item.price_text or "",
                ]
            )
    return file_path


def write_recommendations(
    snapshot: Snapshot,
    output_dir: Path | str = DEFAULT_RECOMMENDATIONS_DIR,
) -> Path:
    output_path = ensure_directory(Path(output_dir))
    file_path = output_path / recommendations_filename(snapshot.city, snapshot.queries)
    columns = [
        "Title",
        "Listing URL",
        "Asking Price",
        "Location",
        "Distance (Approximate)",
        "Distance Unit",
        "Seller",
        "Decision",
        "Suggested Offer",
        "Suggested Flip Price",
        "Estimated Gross Profit",
        "Evidence Source",
        "Evidence As Of",
        "Comparable Count",
        "Message Draft",
    ]
    with file_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for item in snapshot.items:
            shopper = item.shopper
            evidence = shopper.get("pricing_evidence", {})
            writer.writerow(
                [
                    item.title or "",
                    item.listing_url,
                    item.price_text or "",
                    item.location_text or "",
                    shopper.get("distance", shopper.get("distance_miles", "")),
                    shopper.get("distance_unit", "mi"),
                    item.seller_name or "",
                    shopper.get("status", ""),
                    shopper.get("suggested_offer_price", ""),
                    shopper.get("suggested_flip_price", ""),
                    shopper.get("expected_gross_profit", ""),
                    evidence.get("source", ""),
                    evidence.get("observed_at", ""),
                    evidence.get("comparable_count", ""),
                    shopper.get("seller_message") or "",
                ]
            )
    return file_path


def write_latest_comps(
    snapshot: Snapshot,
    output_path: Path | str = DEFAULT_LATEST_COMPS_PATH,
) -> Path:
    path = Path(output_path)
    ensure_directory(path.parent)
    payload = {
        "schema_version": "1.0",
        "source_repository": "Marketplace-Shopper",
        "marketplace": "facebook",
        "generated_at": snapshot.shopper_summary.get("generated_at"),
        "snapshot_generated_at": snapshot.generated_at,
        "queries": snapshot.queries,
        "origin_zip": snapshot.shopper_preferences.get("home_zip"),
        "pricing_policy": snapshot.shopper_summary.get("pricing_policy"),
        "candidates": [
            {
                "item_id": item.item_id,
                "listing_url": item.listing_url,
                "title": item.title,
                "seller_name": item.seller_name,
                "location_text": item.location_text,
                "asking_price": item.price_amount,
                **item.shopper,
            }
            for item in snapshot.items
        ],
    }
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    return path


def read_snapshot(path: Path | str) -> dict:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)
