from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .utils import ensure_directory


DEFAULT_SETTINGS_PATH = Path("data/settings.json")
DEFAULT_DISTANCE_UNIT = "mi"
VALID_DISTANCE_UNITS = ("mi", "km")


@dataclass(frozen=True)
class ShopperSettings:
    distance_unit: str = DEFAULT_DISTANCE_UNIT

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def read_settings(path: Path | str = DEFAULT_SETTINGS_PATH) -> ShopperSettings:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return ShopperSettings()

    unit = payload.get("distance_unit") if isinstance(payload, dict) else None
    if unit not in VALID_DISTANCE_UNITS:
        unit = DEFAULT_DISTANCE_UNIT
    return ShopperSettings(distance_unit=unit)


def write_distance_unit(unit: str, path: Path | str = DEFAULT_SETTINGS_PATH) -> Path:
    if unit not in VALID_DISTANCE_UNITS:
        raise ValueError(f"Distance unit must be one of: {', '.join(VALID_DISTANCE_UNITS)}.")
    file_path = Path(path)
    ensure_directory(file_path.parent)
    with file_path.open("w", encoding="utf-8") as handle:
        json.dump(ShopperSettings(distance_unit=unit).to_dict(), handle, indent=2)
        handle.write("\n")
    return file_path
