from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from .models import Snapshot
from .utils import ensure_directory, sanitize_filename_component

DEFAULT_SNAPSHOT_DIR = Path("data/snapshots")
DEFAULT_CLEAR_OUTPUT_DIR = Path("data/clear_output")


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


def read_snapshot(path: Path | str) -> dict:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)
