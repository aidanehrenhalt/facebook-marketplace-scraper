from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote_plus, urlsplit, urlunsplit

CITY_LOOKUP = {
    "hamilton": ("Hamilton", "hamilton"),
    "barrie": ("Barrie", "barrie"),
    "toronto": ("Toronto", "toronto"),
    "104045032964460": ("Kitchener", "104045032964460"),
    "kitchener": ("Kitchener", "104045032964460"),
}

PRICE_PATTERN = re.compile(
    r"(?P<currency>CA\$|C\$|USD|CAD|\$|€|£)\s*(?P<amount>\d[\d,]*(?:\.\d{2})?)",
    re.IGNORECASE,
)

STATUS_TOKENS = {
    "just listed",
    "just now",
    "new listing",
    "recently listed",
    "shipping available",
    "marketplace",
    "sold",
}


def resolve_city(city: str) -> tuple[str, str]:
    normalized = city.strip().lower()
    if normalized in CITY_LOOKUP:
        return CITY_LOOKUP[normalized]

    slug = normalized.replace(" ", "-")
    return city.strip(), slug


def sanitize_filename_component(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip().lower())
    return cleaned.strip("_") or "snapshot"


def build_search_url(
    city_slug: str,
    radius_km: int,
    query: str,
    max_price_dollars: int | None,
    suggested: bool = False,
) -> str:
    sort_by = "suggested" if suggested else "creation_time_descend"
    days_since_listed = 60 # 3 if suggested else 1 # Loose restrictions for now
    url = (
        f"https://www.facebook.com/marketplace/{city_slug}/search"
        f"?query={quote_plus(query)}"
        f"&radius={radius_km}"
        f"&exact=false"
        f"&daysSinceListed={days_since_listed}"
        f"&sortBy={sort_by}"
    )
    if max_price_dollars is not None:
        url = f"{url}&maxPrice={max_price_dollars}"
    return url


def normalize_listing_url(url: str | None) -> str | None:
    if not url:
        return None
    if url.startswith("/"):
        absolute_url = f"https://www.facebook.com{url}"
    elif url.startswith("http://") or url.startswith("https://"):
        absolute_url = url
    else:
        absolute_url = f"https://www.facebook.com/{url.lstrip('/')}"

    parts = urlsplit(absolute_url)
    normalized_path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme, parts.netloc, normalized_path, "", ""))


def extract_item_id(url: str | None) -> str | None:
    normalized = normalize_listing_url(url)
    if not normalized:
        return None

    for pattern in (
        r"/marketplace/item/(\d+)",
        r"marketplace.*?item.*?(\d+)",
        r"item.*?(\d+)",
    ):
        match = re.search(pattern, normalized)
        if match:
            return match.group(1)
    return normalized


def parse_price_text(value: str | None) -> tuple[float | None, str | None]:
    if not value:
        return None, None

    cleaned = " ".join(value.split())
    if cleaned.lower() == "free":
        return 0.0, "FREE"

    match = PRICE_PATTERN.search(cleaned)
    if not match:
        return None, None

    amount = float(match.group("amount").replace(",", ""))
    currency = match.group("currency").upper()
    return amount, currency


def is_price_text(value: str) -> bool:
    lowered = value.strip().lower()
    return lowered == "free" or bool(PRICE_PATTERN.search(value))


def meaningful_query_terms(query: str) -> list[str]:
    return [token for token in re.split(r"\s+", query.lower()) if len(token) > 1]


def title_matches_query(title: str | None, query: str) -> bool:
    if not title:
        return False

    title_lower = title.lower()
    terms = meaningful_query_terms(query)
    if not terms:
        return True
    return any(term in title_lower for term in terms)


def ensure_directory(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path
