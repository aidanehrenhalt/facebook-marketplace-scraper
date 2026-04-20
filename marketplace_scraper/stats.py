from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

from .snapshot import read_snapshot


def compute_summary(snapshot_payload: dict[str, Any]) -> dict[str, Any]:
    prices = [
        float(item["price_amount"])
        for item in snapshot_payload.get("items", [])
        if isinstance(item.get("price_amount"), (int, float))
    ]

    summary = {
        "snapshot_file": snapshot_payload.get("snapshot_file"),
        "generated_at": snapshot_payload.get("generated_at"),
        "city": snapshot_payload.get("city"),
        "queries": snapshot_payload.get("queries", []),
        "total_listings": len(snapshot_payload.get("items", [])),
        "priced_listings": len(prices),
        "min_price": None,
        "max_price": None,
        "mean_price": None,
        "median_price": None,
    }

    if prices:
        summary.update(
            {
                "min_price": min(prices),
                "max_price": max(prices),
                "mean_price": round(statistics.fmean(prices), 2),
                "median_price": round(statistics.median(prices), 2),
            }
        )

    return summary


def summary_for_snapshot(path: Path | str) -> dict[str, Any]:
    payload = read_snapshot(path)
    payload["snapshot_file"] = str(path)
    return compute_summary(payload)


def write_summary(summary: dict[str, Any], output_path: Path | str) -> Path:
    path = Path(output_path)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)
    return path
