from __future__ import annotations

import json
import math
import re
import statistics
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .models import Listing, Snapshot
from .utils import ensure_directory


# Personal default requested for local sourcing. It is a preference, not a
# Facebook credential, and can be overridden with --home-zip.
DEFAULT_HOME_ZIP = "30308"
DEFAULT_LOCATION_CACHE = Path("data/location_cache.json")
DEFAULT_PAYMENT_METHODS = ("cash",)
DEFAULT_PICKUP_DETAILS = "I can pick it up at a public location and time that works for you."
KM_PER_MILE = 1.60934

# Keeping the default ZIP center local makes Atlanta-distance calculations work
# without a second network dependency. Other places are resolved and cached.
ZIP_COORDINATES: dict[str, tuple[float, float]] = {
    "30308": (33.7717, -84.3877),
}

KNOWN_LOCATION_COORDINATES: dict[str, tuple[float, float]] = {
    "atlanta, ga": (33.7490, -84.3880),
    "decatur, ga": (33.7748, -84.2963),
    "duluth, ga": (34.0029, -84.1446),
    "jonesboro, ga": (33.5215, -84.3538),
    "lilburn, ga": (33.8901, -84.1429),
    "lithonia, ga": (33.7123, -84.1052),
    "mableton, ga": (33.8187, -84.5824),
    "marietta, ga": (33.9526, -84.5499),
    "tucker, ga": (33.8545, -84.2171),
    "union city, ga": (33.5871, -84.5424),
}

VOLATILE_PRICE_TERMS = {
    "ram": {"ram", "memory", "ddr3", "ddr4", "ddr5", "dimm", "sodimm"},
    "storage": {"nvme", "ssd", "storage", "solid state", "m 2", "m.2"},
}


@dataclass(frozen=True)
class ShopperPreferences:
    home_zip: str = DEFAULT_HOME_ZIP
    target_price_dollars: float | None = None
    max_price_dollars: float | None = None
    payment_methods: tuple[str, ...] = DEFAULT_PAYMENT_METHODS
    pickup_details: str = DEFAULT_PICKUP_DETAILS
    minimum_profit_dollars: float = 25.0
    minimum_margin_percent: float = 10.0
    maximum_distance_miles: float | None = None
    distance_unit: str = "mi"
    live_price_max_age_hours: float = 24.0
    allow_live_geocoding: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class LocationResolver:
    def __init__(
        self,
        cache_path: Path | str = DEFAULT_LOCATION_CACHE,
        *,
        allow_live: bool = True,
        max_live_lookups: int = 8,
    ):
        self.cache_path = Path(cache_path)
        self.allow_live = allow_live
        self.max_live_lookups = max_live_lookups
        self.live_lookups = 0
        self._last_lookup_at = 0.0
        self.cache = self._read_cache()

    def distance_from_zip(self, home_zip: str, location_text: str | None) -> float | None:
        if not location_text:
            return None
        origin = self.resolve(home_zip)
        destination = self.resolve(location_text)
        if origin is None or destination is None:
            return None
        return round(haversine_miles(origin, destination), 1)

    def resolve(self, value: str) -> tuple[float, float] | None:
        normalized = " ".join(value.strip().lower().split())
        if not normalized:
            return None
        if normalized in ZIP_COORDINATES:
            return ZIP_COORDINATES[normalized]
        if normalized in KNOWN_LOCATION_COORDINATES:
            return KNOWN_LOCATION_COORDINATES[normalized]
        cached = self.cache.get(normalized)
        if isinstance(cached, list) and len(cached) == 2:
            return float(cached[0]), float(cached[1])
        if not self.allow_live or self.live_lookups >= self.max_live_lookups:
            return None
        resolved = self._lookup_nominatim(value)
        if resolved is not None:
            self.cache[normalized] = [resolved[0], resolved[1]]
            self._write_cache()
        return resolved

    def _lookup_nominatim(self, value: str) -> tuple[float, float] | None:
        # Nominatim's public service asks clients to stay near one request per
        # second. Cache every success so normal repeat runs do not hit it again.
        delay = 1.0 - (time.monotonic() - self._last_lookup_at)
        if delay > 0:
            time.sleep(delay)
        params = urlencode({"q": value, "format": "jsonv2", "limit": 1, "countrycodes": "us"})
        request = Request(
            f"https://nominatim.openstreetmap.org/search?{params}",
            headers={"User-Agent": "Marketplace-Shopper/0.2 (local sourcing tool)"},
        )
        self.live_lookups += 1
        self._last_lookup_at = time.monotonic()
        try:
            with urlopen(request, timeout=8) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError):
            return None
        if not payload:
            return None
        try:
            return float(payload[0]["lat"]), float(payload[0]["lon"])
        except (KeyError, TypeError, ValueError):
            return None

    def _read_cache(self) -> dict[str, list[float]]:
        try:
            with self.cache_path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _write_cache(self) -> None:
        ensure_directory(self.cache_path.parent)
        with self.cache_path.open("w", encoding="utf-8") as handle:
            json.dump(self.cache, handle, indent=2, sort_keys=True)


def enrich_snapshot_with_shopper_recommendations(
    snapshot: Snapshot,
    preferences: ShopperPreferences,
    *,
    location_resolver: LocationResolver | None = None,
) -> Snapshot:
    resolver = location_resolver or LocationResolver(allow_live=preferences.allow_live_geocoding)
    generated_at = datetime.now(timezone.utc).isoformat()
    groups = group_items_by_query(snapshot.items, snapshot.queries)
    suggested_count = 0
    needs_live_price_count = 0

    for item in snapshot.items:
        query = listing_query(item, snapshot.queries)
        volatile_category = detect_volatile_category(f"{query} {item.title or ''}")
        peer_pool = snapshot.items if volatile_category in {"ram", "storage"} else groups.get(query, snapshot.items)
        peer_items = [peer for peer in peer_pool if peer.item_id != item.item_id]
        pricing = build_live_pricing_evidence(
            item=item,
            query=query,
            peers=peer_items,
            observed_at=snapshot.generated_at,
            max_age_hours=preferences.live_price_max_age_hours,
        )
        distance = resolver.distance_from_zip(preferences.home_zip, item.location_text)
        recommendation = recommend_listing(item, preferences, pricing, distance)
        item.shopper = recommendation
        if recommendation["is_suggested_purchase"]:
            suggested_count += 1
        if recommendation["status"] == "needs_live_pricing":
            needs_live_price_count += 1

    snapshot.items.sort(
        key=lambda item: (
            not bool(item.shopper.get("is_suggested_purchase")),
            -(item.shopper.get("expected_gross_profit") or -1),
            item.shopper.get("distance_miles") is None,
            item.shopper.get("distance_miles") or math.inf,
            -item.match_score,
        )
    )
    snapshot.shopper_preferences = preferences.to_dict()
    snapshot.shopper_summary = {
        "generated_at": generated_at,
        "suggested_purchase_count": suggested_count,
        "needs_live_pricing_count": needs_live_price_count,
        "recommendation_count": len(snapshot.items),
        "requested_city": snapshot.city,
        "exact_city_match_count": count_exact_city_matches(snapshot.city, snapshot.items),
        "pricing_policy": (
            "Recommendations use timestamped prices captured from this live Facebook Marketplace scrape. "
            "RAM and SSD/NVMe require at least three fresh comparable listings; no LLM-memory price fallback is used."
        ),
    }
    if snapshot.items and snapshot.shopper_summary["exact_city_match_count"] == 0:
        snapshot.shopper_summary["location_warning"] = (
            "No returned listing location exactly matched the requested city. "
            "Verify Facebook's effective search location before acting on recommendations."
        )
    return snapshot


def count_exact_city_matches(city: str, items: list[Listing]) -> int:
    requested = city.strip().lower()
    return sum(
        1
        for item in items
        if item.location_text
        and item.location_text.split(",", 1)[0].strip().lower() == requested
    )


def group_items_by_query(items: list[Listing], queries: list[str]) -> dict[str, list[Listing]]:
    groups: dict[str, list[Listing]] = {query: [] for query in queries}
    for item in items:
        query = listing_query(item, queries)
        groups.setdefault(query, []).append(item)
    return groups


def listing_query(item: Listing, queries: list[str]) -> str:
    agent_intent = item.matching_debug.get("agent_intent")
    if isinstance(agent_intent, str) and agent_intent:
        return agent_intent
    query_parts = item.matching_debug.get("query_parts", {})
    raw = query_parts.get("raw") if isinstance(query_parts, dict) else None
    if isinstance(raw, str) and raw:
        return raw
    return queries[0] if queries else ""


def detect_volatile_category(value: str) -> str | None:
    normalized = value.lower().replace("-", " ")
    compact = normalized.replace(" ", "")
    for category, terms in VOLATILE_PRICE_TERMS.items():
        for term in terms:
            if term in normalized or term.replace(" ", "") in compact:
                return category
    return None


def build_live_pricing_evidence(
    *,
    item: Listing,
    query: str,
    peers: list[Listing],
    observed_at: str,
    max_age_hours: float,
) -> dict[str, Any]:
    item_evidence = listing_product_evidence(item)
    category = detect_volatile_category(f"{query} {item_evidence}")
    minimum_comparables = 3 if category in {"ram", "storage"} else 2
    # The query identifies shopping intent, not a listing's actual specs. Never
    # inject query text into candidate/comparable extraction: doing so can turn
    # an ambiguous or conflicting listing into a false exact match.
    item_specs = listing_product_specs(item, category)
    comparable_peers = [
        peer
        for peer in peers
        if products_are_comparable(
            item_specs,
            listing_product_specs(peer, category),
            category,
        )
    ]
    prices = sorted(
        float(peer.price_amount)
        for peer in comparable_peers
        if isinstance(peer.price_amount, (int, float))
        and peer.price_amount > 0
        and peer.match_type in {"strong", "fallback"}
    )
    prices = trim_price_outliers(prices)
    age_hours = snapshot_age_hours(observed_at)
    fresh = age_hours is not None and age_hours <= max_age_hours
    sufficient = len(prices) >= minimum_comparables
    market_median = statistics.median(prices) if prices else None
    flip_price = round_to_nearest_five(market_median) if fresh and sufficient and market_median else None
    return {
        "source": "facebook_marketplace_live_listings",
        "query": query,
        "category": category or "general",
        "product_key": product_key(item_specs, category),
        "product_specs": item_specs,
        "observed_at": observed_at,
        "age_hours": round(age_hours, 2) if age_hours is not None else None,
        "max_age_hours": max_age_hours,
        "fresh": fresh,
        "comparable_count": len(prices),
        "minimum_comparables": minimum_comparables,
        "comparable_prices": prices,
        "market_median": round(market_median, 2) if market_median is not None else None,
        "suggested_flip_price": flip_price,
        "evidence_basis": "active_asking",
        "warning": "Active asking prices are not completed-sale prices.",
        "sufficient": sufficient,
        "uses_llm_memory": False,
    }


def listing_product_evidence(item: Listing) -> str:
    return " ".join(
        value
        for value in (item.title, item.description, item.condition)
        if isinstance(value, str) and value.strip()
    )


def listing_product_specs(item: Listing, category: str | None) -> dict[str, Any]:
    debug = item.matching_debug if isinstance(item.matching_debug, dict) else {}
    verified = debug.get("agent_verified_specs")
    verified_category = debug.get("agent_category")
    if isinstance(verified, dict) and verified_category == category:
        return dict(verified)
    return extract_product_specs(listing_product_evidence(item), category)


def extract_product_specs(value: str, category: str | None) -> dict[str, Any]:
    normalized = value.lower().replace("×", "x")
    specs: dict[str, Any] = {}
    if category == "ram":
        generation = re.search(r"\bddr\s*([345])\b", normalized)
        layout = re.search(r"\b(\d{1,2})\s*x\s*(\d{1,3})\s*gb\b", normalized)
        capacities = [int(match) for match in re.findall(r"\b(\d{1,3})\s*gb\b", normalized)]
        specs["generation"] = f"ddr{generation.group(1)}" if generation else None
        if layout:
            module_count = int(layout.group(1))
            module_capacity = int(layout.group(2))
            specs["module_count"] = module_count
            specs["module_capacity_gb"] = module_capacity
            specs["capacity_gb"] = module_count * module_capacity
        else:
            specs["capacity_gb"] = max(capacities) if capacities else None
            specs["module_count"] = None
            specs["module_capacity_gb"] = None
        speed = re.search(r"\b([4-8]\d{3})\s*(?:mhz|mt/s|mts)?\b", normalized)
        specs["speed"] = int(speed.group(1)) if speed else None
        specs["form_factor"] = (
            "sodimm"
            if "sodimm" in normalized
            or "so-dimm" in normalized
            or re.search(r"\blaptop\s+(?:ram|memory|dimm)\b", normalized)
            else "dimm"
        )
        specs["ecc"] = "non-ecc" if "non-ecc" in normalized else ("ecc" if "ecc" in normalized else None)
    elif category == "storage":
        capacity = re.search(r"\b(\d+(?:\.\d+)?)\s*(tb|gb)\b", normalized)
        if capacity:
            amount = float(capacity.group(1))
            specs["capacity_gb"] = int(amount * 1000) if capacity.group(2) == "tb" else int(amount)
        else:
            specs["capacity_gb"] = None
        if "nvme" in normalized:
            specs["interface"] = "nvme"
        elif "sata" in normalized and "ssd" in normalized:
            specs["interface"] = "sata-ssd"
        elif "ssd" in normalized:
            specs["interface"] = "ssd-unknown"
        elif "hdd" in normalized or "hard drive" in normalized:
            specs["interface"] = "hdd"
        else:
            specs["interface"] = None
        specs["form_factor"] = (
            "m2"
            if re.search(r"\bm\s*[.]?\s*2\b", normalized)
            else ("2.5-inch" if "2.5" in normalized else None)
        )
        generation = re.search(r"\b(?:gen|pcie)\s*([345])\b", normalized)
        specs["pcie_generation"] = int(generation.group(1)) if generation else None
        specs["accessory_only"] = any(term in normalized for term in ("enclosure", "heatsink only", "adapter only"))
    return specs


def products_are_comparable(left: dict[str, Any], right: dict[str, Any], category: str | None) -> bool:
    if category == "ram":
        mandatory = ("generation", "capacity_gb")
        dimensions = ("generation", "capacity_gb", "module_count", "module_capacity_gb", "speed", "form_factor", "ecc")
    elif category == "storage":
        mandatory = ("capacity_gb", "interface")
        dimensions = ("capacity_gb", "interface", "form_factor", "pcie_generation", "accessory_only")
    else:
        return True
    if any(left.get(field) is None or right.get(field) is None for field in mandatory):
        return False
    for field in dimensions:
        left_value = left.get(field)
        right_value = right.get(field)
        # Mandatory dimensions above must always be known. Optional dimensions
        # act as refinements: reject explicit disagreement, but allow a known
        # peer to inform a candidate whose optional value was not disclosed.
        if left_value is not None and right_value is not None and left_value != right_value:
            return False
    return True


def product_key(specs: dict[str, Any], category: str | None) -> str | None:
    if not category:
        return None
    parts = [category]
    for key in sorted(specs):
        value = specs[key]
        if value is not None:
            parts.append(f"{key}={value}")
    return "|".join(parts)


def recommend_listing(
    item: Listing,
    preferences: ShopperPreferences,
    pricing: dict[str, Any],
    distance_miles: float | None,
) -> dict[str, Any]:
    listed_price = float(item.price_amount) if isinstance(item.price_amount, (int, float)) else None
    target = preferences.target_price_dollars
    ceiling = preferences.max_price_dollars
    offer = suggested_offer_price(
        listed_price=listed_price,
        target_price=target,
        maximum_price=ceiling,
        is_new=item.has_just_listed_pill,
    )
    flip_price = pricing.get("suggested_flip_price")
    expected_profit = round(flip_price - offer, 2) if flip_price is not None and offer is not None else None
    margin = round((expected_profit / offer) * 100, 1) if expected_profit is not None and offer and offer > 0 else None
    displayed_distance = distance_for_unit(distance_miles, preferences.distance_unit)

    if listed_price is None:
        status = "pass"
        reason = "Listing has no numeric price."
    elif ceiling is not None and listed_price > ceiling:
        status = "pass"
        reason = f"Listing price is above the ${ceiling:,.0f} willingness ceiling."
    elif (item.location_text or "").strip().lower() == "ships to you":
        status = "pass"
        reason = "Listing is marked as shipping rather than a local pickup opportunity."
    elif distance_miles is not None and preferences.maximum_distance_miles is not None and distance_miles > preferences.maximum_distance_miles:
        status = "pass"
        displayed_limit = distance_for_unit(preferences.maximum_distance_miles, preferences.distance_unit)
        reason = (
            f"Listing is about {displayed_distance:.1f} {preferences.distance_unit} away, "
            f"beyond the configured {displayed_limit:.1f} {preferences.distance_unit} limit."
        )
    elif item.availability in {"sold", "pending"}:
        status = "pass"
        reason = f"Listing detail page reports the item as {item.availability}."
    elif not pricing["fresh"] or not pricing["sufficient"]:
        status = "needs_live_pricing"
        reason = (
            f"Need {pricing['minimum_comparables']} fresh comparable listings; "
            f"only {pricing['comparable_count']} are available."
        )
    elif expected_profit is None or margin is None:
        status = "pass"
        reason = "Profit could not be calculated from the live evidence."
    elif expected_profit <= 0:
        status = "pass"
        reason = f"The live asking-price estimate is ${abs(expected_profit):,.0f} below the suggested acquisition cost."
    elif expected_profit >= preferences.minimum_profit_dollars and margin >= preferences.minimum_margin_percent:
        status = "buy"
        reason = (
            f"Live comps support about ${expected_profit:,.0f} gross spread "
            f"({margin:.1f}%) at the suggested offer."
        )
    else:
        status = "consider"
        reason = (
            f"Estimated gross spread is ${expected_profit:,.0f} ({margin:.1f}%), below the configured target."
        )

    message = None
    if status != "pass":
        message = build_seller_message(
            seller_name=item.seller_name,
            item_title=item.title or "item",
            listed_price=listed_price,
            offer_price=offer if status in {"buy", "consider"} else None,
            payment_methods=preferences.payment_methods,
            pickup_details=preferences.pickup_details,
        )
    return {
        "status": status,
        "is_suggested_purchase": status == "buy",
        "reason": reason,
        "origin_zip": preferences.home_zip,
        "distance_miles": distance_miles,
        "distance": displayed_distance,
        "distance_unit": preferences.distance_unit,
        "distance_precision": "city_centroid" if distance_miles is not None else "unknown",
        "listed_price": listed_price,
        "target_price": target,
        "maximum_price": ceiling,
        "suggested_offer_price": offer,
        "suggested_flip_price": flip_price,
        "expected_gross_profit": expected_profit,
        "expected_margin_percent": margin,
        "pricing_evidence": pricing,
        "seller_name": item.seller_name,
        "seller_message": message,
        "message_requires_user_review": message is not None,
    }


def distance_for_unit(distance_miles: float | None, distance_unit: str) -> float | None:
    if distance_miles is None:
        return None
    if distance_unit == "km":
        return round(distance_miles * KM_PER_MILE, 1)
    return round(distance_miles, 1)


def format_terminal_recommendations(
    snapshot: Snapshot,
    *,
    search_radius: int,
    distance_unit: str,
) -> str:
    summary = snapshot.shopper_summary
    lines = [
        "Marketplace-Shopper results",
        (
            f"Search: {', '.join(snapshot.queries)} | {snapshot.city} | "
            f"{search_radius} {distance_unit} | origin ZIP {snapshot.shopper_preferences.get('home_zip', DEFAULT_HOME_ZIP)}"
        ),
        (
            f"Listings: {len(snapshot.items)} | "
            f"suggested purchases: {summary.get('suggested_purchase_count', 0)} | "
            f"needs live pricing: {summary.get('needs_live_pricing_count', 0)}"
        ),
    ]
    if summary.get("location_warning"):
        lines.append(f"Warning: {summary['location_warning']}")
    if not snapshot.items:
        lines.append("No matching listings were captured.")
        return "\n".join(lines)

    for index, item in enumerate(snapshot.items, start=1):
        shopper = item.shopper
        status = str(shopper.get("status") or "unrated").upper()
        lines.extend(
            [
                "",
                f"{index}. [{status}] {item.title or 'Untitled listing'}",
                "   " + " | ".join(
                    part
                    for part in (
                        f"Ask {_format_currency(shopper.get('listed_price'))}",
                        f"Offer {_format_currency(shopper.get('suggested_offer_price'))}",
                        f"Flip {_format_currency(shopper.get('suggested_flip_price'))}",
                        _format_terminal_distance(shopper, distance_unit),
                    )
                    if part
                ),
                f"   Location: {item.location_text or 'unknown'} | Seller: {item.seller_name or 'unknown'}",
                f"   Why: {shopper.get('reason') or 'No recommendation reason available.'}",
                f"   URL: {item.listing_url}",
            ]
        )
        if shopper.get("seller_message"):
            lines.append(f"   Message draft: {shopper['seller_message']}")
    return "\n".join(lines)


def _format_currency(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return "n/a"
    return f"${value:,.0f}"


def _format_terminal_distance(shopper: dict[str, Any], fallback_unit: str) -> str:
    unit = shopper.get("distance_unit") or fallback_unit
    distance = shopper.get("distance")
    if not isinstance(distance, (int, float)):
        miles = shopper.get("distance_miles")
        distance = distance_for_unit(miles, unit) if isinstance(miles, (int, float)) else None
    return f"Distance ~{distance:.1f} {unit}" if distance is not None else "Distance unknown"


def suggested_offer_price(
    *,
    listed_price: float | None,
    target_price: float | None,
    maximum_price: float | None,
    is_new: bool,
) -> float | None:
    if listed_price is None:
        return None
    if target_price is None:
        return min(listed_price, maximum_price) if maximum_price is not None else listed_price
    if listed_price <= target_price:
        return round(listed_price, 2)
    if maximum_price is None or not is_new:
        return round(min(target_price, listed_price), 2)
    negotiation_room = max(0.0, maximum_price - target_price)
    new_listing_offer = target_price + (negotiation_room * 0.5)
    return round(min(listed_price, maximum_price, new_listing_offer), 2)


def build_seller_message(
    *,
    seller_name: str | None,
    item_title: str,
    listed_price: float | None,
    offer_price: float | None,
    payment_methods: tuple[str, ...],
    pickup_details: str,
) -> str:
    first_name = seller_name.strip().split()[0] if seller_name and seller_name.strip() else None
    greeting = f"Hi {first_name}," if first_name else "Hi there,"
    methods = human_join([method.strip() for method in payment_methods if method.strip()]) or "cash"
    if offer_price is None:
        price_sentence = "Is it still available?"
    elif listed_price is not None and abs(offer_price - listed_price) < 0.01:
        price_sentence = f"I'm comfortable with your ${offer_price:,.0f} asking price if everything is as described."
    else:
        price_sentence = f"Would you consider ${offer_price:,.0f}?"
    pickup = pickup_details.strip().rstrip(".") + "."
    concise_title = " ".join(item_title.split())[:120].rstrip()
    return (
        f"{greeting} I'm interested in your {concise_title}. {price_sentence} "
        f"I can pay by {methods}. {pickup} Please let me know what works best for you. Thanks!"
    )


def human_join(values: list[str]) -> str:
    if not values:
        return ""
    if len(values) == 1:
        return values[0]
    if len(values) == 2:
        return f"{values[0]} or {values[1]}"
    return f"{', '.join(values[:-1])}, or {values[-1]}"


def trim_price_outliers(prices: list[float]) -> list[float]:
    if len(prices) < 4:
        return prices
    quartiles = statistics.quantiles(prices, n=4, method="inclusive")
    iqr = quartiles[2] - quartiles[0]
    lower = max(0.0, quartiles[0] - (1.5 * iqr))
    upper = quartiles[2] + (1.5 * iqr)
    return [price for price in prices if lower <= price <= upper]


def snapshot_age_hours(value: str) -> float | None:
    try:
        observed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - observed).total_seconds() / 3600)


def round_to_nearest_five(value: float) -> float:
    return float(round(value / 5.0) * 5)


def haversine_miles(origin: tuple[float, float], destination: tuple[float, float]) -> float:
    lat1, lon1 = map(math.radians, origin)
    lat2, lon2 = map(math.radians, destination)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 3958.8 * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))
