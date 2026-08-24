from __future__ import annotations

import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup, Tag

from .matcher import evaluate_product_match, parse_product_query
from .models import Listing, QueryRunReport
from .utils import STATUS_TOKENS, extract_item_id, is_price_text, normalize_listing_url, parse_price_text

LOCATION_PATTERN = re.compile(r"^[A-Za-z .'\-]{2,},\s*[A-Z]{2}$")
LISTED_AGE_PATTERN = re.compile(
    r"\b(?:listed|posted)\s+(?:about\s+)?(?:\d+|a|an|one)\s+"
    r"(?:minute|hour|day|week|month|year)s?\s+ago\b",
    re.IGNORECASE,
)


def looks_like_location(text: str) -> bool:
    return bool(LOCATION_PATTERN.match(text.strip()))

FALLBACK_SELECTORS = {
    "listings": [
        'div[role="article"]',
        'div[data-testid*="marketplace"]',
        'a[href*="/marketplace/item/"]',
    ],
    "images": [
        'img[src*="fbcdn"]',
        'img[src*="facebook"]',
        "img[alt]",
    ],
    "links": [
        'a[href*="/marketplace/item/"]',
        'a[href*="marketplace"]',
        'a[role="link"]',
    ],
}


def parse_listings(html: str, query: str, max_results: int, is_suggested: bool) -> QueryRunReport:
    soup = BeautifulSoup(html, "html.parser")
    scraped_at = datetime.now(timezone.utc).isoformat()
    source_mode = "suggested" if is_suggested else "current"
    query_parts = parse_product_query(query)
    listing_nodes = find_marketplace_listings(soup)
    deduped: dict[str, Listing] = {}
    extraction_reject_count = 0
    rejected_examples: list[dict[str, object]] = []

    for listing in listing_nodes:
        parsed = parse_listing_node(
            listing,
            query=query,
            query_parts=query_parts,
            is_suggested=is_suggested,
            scraped_at=scraped_at,
        )
        if parsed is None:
            extraction_reject_count += 1
            continue

        existing = deduped.get(parsed.item_id)
        if existing is None or parsed.match_score > existing.match_score or (existing.image_url is None and parsed.image_url is not None):
            deduped[parsed.item_id] = parsed

    candidates = list(deduped.values())
    strong_matches = [item for item in candidates if item.match_type == "strong"]
    fallback_matches = [item for item in candidates if item.match_type == "fallback"]
    rejected_matches = [item for item in candidates if item.match_type == "reject"]

    strong_matches = sorted(
        strong_matches,
        key=lambda item: (not item.has_just_listed_pill, -item.match_score, item.title or ""),
    )
    fallback_matches = sorted(
        fallback_matches,
        key=lambda item: (not item.has_just_listed_pill, -item.match_score, item.title or ""),
    )

    accepted_items = list(strong_matches)
    if len(accepted_items) < max_results:
        accepted_items.extend(fallback_matches[: max_results - len(accepted_items)])
    accepted_items = accepted_items[:max_results]

    for item in rejected_matches[:5]:
        rejected_examples.append(
            {
                "item_id": item.item_id,
                "title": item.title,
                "match_score": item.match_score,
                "match_reasons": item.matching_debug.get("match_reasons", []),
                "source_mode": source_mode,
            }
        )

    return QueryRunReport(
        query=query,
        source_mode=source_mode,
        raw_listing_nodes=len(listing_nodes),
        parsed_candidates=len(candidates),
        extraction_reject_count=extraction_reject_count,
        rejected_count=len(rejected_matches),
        strong_match_count=len(strong_matches),
        fallback_match_count=len(fallback_matches),
        accepted_count=len(accepted_items),
        items=accepted_items,
        rejected_examples=rejected_examples,
    )


def find_marketplace_listings(soup: BeautifulSoup) -> list[Tag]:
    seen_item_ids: set[str] = set()
    listings: list[Tag] = []
    # Facebook renders transient notification/dialog portals alongside the
    # Marketplace document. Restrict extraction to the page's main region when
    # it exists so item links in notifications are not mistaken for results.
    root = soup.select_one('[role="main"]') or soup

    for anchor in root.select('a[href*="/marketplace/item/"]'):
        if not isinstance(anchor, Tag):
            continue
        item_id = extract_item_id(anchor.get("href"))
        if not item_id or item_id in seen_item_ids:
            continue
        container = _expand_to_tile_container(anchor, item_id)
        if container is None:
            continue
        seen_item_ids.add(item_id)
        listings.append(container)

    if listings:
        return listings

    for selector in FALLBACK_SELECTORS["listings"]:
        results = root.select(selector)
        if results:
            return [node for node in results if isinstance(node, Tag)]

    return []


def _expand_to_tile_container(anchor: Tag, item_id: str) -> Tag:
    container: Tag = anchor
    parent = anchor.parent
    while isinstance(parent, Tag) and parent.name not in {"body", "html"}:
        other_item_ids = {
            extract_item_id(sibling.get("href"))
            for sibling in parent.select('a[href*="/marketplace/item/"]')
        }
        other_item_ids.discard(None)
        other_item_ids.discard(item_id)
        if other_item_ids:
            break
        container = parent
        parent = parent.parent
    return container


def parse_listing_node(
    listing: Tag,
    query: str,
    query_parts,
    is_suggested: bool,
    scraped_at: str,
) -> Listing | None:
    listing_url = find_listing_url(listing)
    item_id = extract_item_id(listing_url)
    if not listing_url or not item_id:
        return None

    tokens = extract_listing_tokens(listing)
    title_candidates = find_title_candidates(listing, tokens)
    if not title_candidates:
        return None

    title, match_eval = select_title_candidate(title_candidates, query_parts)
    if not title:
        return None

    price_text = find_listing_price_text(tokens)
    price_amount, currency = parse_price_text(price_text)
    has_just_listed_pill = find_just_listed_pill(listing, tokens)
    listing_parts = parse_product_query(title, category=query_parts.category)
    source_mode = "suggested" if is_suggested else "current"
    matching_debug = {
        "category": query_parts.category,
        "category_source": query_parts.category_source,
        "normalized_query": query_parts.normalized,
        "normalized_title": listing_parts.normalized,
        "query_parts": query_parts.to_dict(),
        "listing_parts": listing_parts.to_dict(),
        "match_reasons": match_eval.reasons,
        "score_breakdown": match_eval.score_breakdown,
        "matched_terms": match_eval.matched_terms,
        "missing_terms": match_eval.missing_terms,
        "query_series_tokens": query_parts.series_tokens,
        "query_identifier_tokens": query_parts.identifier_tokens,
        "query_modifier_tokens": query_parts.modifier_tokens,
        "title_series_tokens": listing_parts.series_tokens,
        "title_identifier_tokens": listing_parts.identifier_tokens,
        "title_modifier_tokens": listing_parts.modifier_tokens,
        "title_candidates": title_candidates[:5],
        "selected_title_candidate": title,
    }

    return Listing(
        item_id=item_id,
        title=title,
        listing_url=listing_url,
        image_url=find_listing_image(listing),
        price_text=price_text,
        price_amount=price_amount,
        currency=currency,
        location_text=find_listing_location(tokens, title, price_text),
        is_suggested=is_suggested,
        source_mode=source_mode,
        has_just_listed_pill=has_just_listed_pill,
        item_type=classify_listing(has_just_listed_pill, is_suggested),
        match_type=match_eval.match_type,
        match_score=match_eval.score,
        matching_debug=matching_debug,
        scraped_at=scraped_at,
    )


def extract_listing_tokens(listing: Tag) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in listing.stripped_strings:
        cleaned = " ".join(raw.split())
        lowered = cleaned.lower()
        if not cleaned or lowered in seen:
            continue
        tokens.append(cleaned)
        seen.add(lowered)
    return tokens


def find_listing_image(listing: Tag) -> str | None:
    for img in listing.find_all("img"):
        src = img.get("src")
        if src and ("facebook" in src or "fbcdn" in src or src.startswith("https://")):
            return src

    for selector in FALLBACK_SELECTORS["images"]:
        img = listing.select_one(selector)
        if img and img.get("src"):
            return img.get("src")

    return None


def find_listing_url(listing: Tag) -> str | None:
    for link in listing.find_all("a"):
        href = link.get("href")
        normalized = normalize_listing_url(href)
        if normalized and "/marketplace/item/" in normalized:
            return normalized

    for selector in FALLBACK_SELECTORS["links"]:
        element = listing.select_one(selector)
        normalized = normalize_listing_url(element.get("href") if element else None)
        if normalized:
            return normalized

    return None


def find_title_candidates(listing: Tag, tokens: list[str]) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()

    for token in tokens:
        lowered = token.lower()
        if is_price_text(token):
            continue
        if lowered in STATUS_TOKENS:
            continue
        if len(token) < 4 or len(token) > 180:
            continue
        if "marketplace" in lowered:
            continue
        if looks_like_location(token):
            continue
        if lowered not in seen:
            candidates.append(token)
            seen.add(lowered)

    for span in listing.find_all("span"):
        text = span.get_text(strip=True)
        lowered = text.lower()
        if not text or len(text) < 4 or is_price_text(text) or lowered in STATUS_TOKENS:
            continue
        if looks_like_location(text):
            continue
        if lowered not in seen:
            candidates.append(text)
            seen.add(lowered)

    return candidates


def select_title_candidate(title_candidates: list[str], query_parts) -> tuple[str | None, object]:
    best_title: str | None = None
    best_eval = None
    for candidate in title_candidates:
        evaluation = evaluate_product_match(query_parts, candidate)
        if best_eval is None:
            best_title = candidate
            best_eval = evaluation
            continue

        if evaluation.score > best_eval.score:
            best_title = candidate
            best_eval = evaluation
        elif evaluation.score == best_eval.score and evaluation.match_type == "strong" and best_eval.match_type != "strong":
            best_title = candidate
            best_eval = evaluation

    return best_title, best_eval


def find_listing_price_text(tokens: list[str]) -> str | None:
    for token in tokens:
        if is_price_text(token):
            return token
    return None


def find_listing_location(tokens: list[str], title: str | None, price_text: str | None) -> str | None:
    excluded = {value.lower() for value in (title, price_text) if value}
    for token in tokens:
        lowered = token.lower()
        if lowered in excluded or lowered in STATUS_TOKENS:
            continue
        if is_price_text(token):
            continue
        if lowered.startswith("seller"):
            continue
        if len(token) > 80:
            continue
        return token
    return None


def find_just_listed_pill(listing: Tag, tokens: list[str]) -> bool:
    if any(token.lower() in STATUS_TOKENS for token in tokens):
        return True

    pill_elements = listing.find_all(
        attrs={
            "class": lambda value: value
            and any(keyword in " ".join(value).lower() for keyword in ("pill", "badge", "tag", "label"))
        }
    )
    for element in pill_elements:
        text = element.get_text(strip=True).lower()
        if any(keyword in text for keyword in ("just", "listed", "new", "recent")):
            return True
    return False


def classify_listing(has_just_listed_pill: bool, is_suggested: bool) -> str:
    if is_suggested and has_just_listed_pill:
        return "hot"
    if has_just_listed_pill:
        return "new"
    if is_suggested:
        return "suggested"
    return "recent"


def parse_listing_details(html: str) -> dict[str, object]:
    """Extract optional detail-page fields without inventing missing values."""
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one('[role="main"]') or soup
    text_tokens = [" ".join(value.split()) for value in root.stripped_strings if value.strip()]
    seller_name = find_detail_seller_name(root)
    description = find_meta_content(soup, "og:description")
    listed_age_text = next(
        (match.group(0) for token in text_tokens if (match := LISTED_AGE_PATTERN.search(token))),
        None,
    )
    condition = find_labeled_detail(text_tokens, "condition")
    lowered_tokens = [token.casefold() for token in text_tokens]
    if any(
        "no longer available" in token
        or re.match(r"^(?:this (?:item|listing) is )?sold(?:\b|$)", token)
        for token in lowered_tokens
    ):
        availability = "sold"
    elif any(re.match(r"^(?:sale )?pending(?:\b|$)", token) for token in lowered_tokens):
        availability = "pending"
    elif any(
        re.search(r"\b(?:send seller a message|message seller)\b", token)
        or re.match(r"^(?:still )?available(?:\b|$)", token)
        for token in lowered_tokens
    ):
        availability = "available"
    else:
        availability = "unknown"
    return {
        "seller_name": seller_name,
        "description": description,
        "condition": condition,
        "listed_age_text": listed_age_text,
        "availability": availability,
        "detail_debug": {
            "seller_name_found": seller_name is not None,
            "description_found": description is not None,
            "listed_age_found": listed_age_text is not None,
        },
    }


def find_detail_seller_name(soup: BeautifulSoup) -> str | None:
    selectors = (
        'a[href*="/marketplace/profile/"]',
        'a[href*="/profile.php"]',
        'a[href*="facebook.com/profile"]',
    )
    ignored = {"seller details", "facebook", "marketplace", "see profile", "view profile"}
    for selector in selectors:
        for anchor in soup.select(selector):
            candidate = " ".join(anchor.get_text(" ", strip=True).split())
            lowered = candidate.lower()
            if 1 < len(candidate) <= 80 and lowered not in ignored and not is_price_text(candidate):
                return candidate
    return None


def find_meta_content(soup: BeautifulSoup, property_name: str) -> str | None:
    element = soup.find("meta", attrs={"property": property_name})
    content = element.get("content") if isinstance(element, Tag) else None
    if isinstance(content, str) and content.strip():
        return " ".join(content.split())
    return None


def find_labeled_detail(tokens: list[str], label: str) -> str | None:
    lowered_label = label.lower()
    for index, token in enumerate(tokens):
        lowered = token.lower().strip(":")
        if lowered == lowered_label and index + 1 < len(tokens):
            value = tokens[index + 1]
            if 0 < len(value) <= 100:
                return value
        if lowered.startswith(f"{lowered_label}:"):
            value = token.split(":", 1)[1].strip()
            return value or None
    return None
