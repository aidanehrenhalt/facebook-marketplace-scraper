from __future__ import annotations

from datetime import datetime, timezone

from bs4 import BeautifulSoup, Tag

from .matcher import evaluate_product_match, parse_product_query
from .models import Listing, QueryRunReport
from .utils import STATUS_TOKENS, extract_item_id, is_price_text, normalize_listing_url, parse_price_text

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
    marketplace_listings: list[Tag] = []

    for listing in soup.find_all("div"):
        if not isinstance(listing, Tag):
            continue
        has_image = listing.find("img") is not None
        has_link = listing.find("a") is not None
        if has_image and has_link:
            marketplace_listings.append(listing)

    if marketplace_listings:
        return marketplace_listings

    for selector in FALLBACK_SELECTORS["listings"]:
        listings = soup.select(selector)
        if listings:
            return [listing for listing in listings if isinstance(listing, Tag)]

    return []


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
    listing_parts = parse_product_query(title)
    source_mode = "suggested" if is_suggested else "current"
    matching_debug = {
        "normalized_query": query_parts.normalized,
        "normalized_title": listing_parts.normalized,
        "query_parts": query_parts.to_dict(),
        "listing_parts": listing_parts.to_dict(),
        "match_reasons": match_eval.reasons,
        "matched_terms": match_eval.matched_terms,
        "missing_terms": match_eval.missing_terms,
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
        if lowered not in seen:
            candidates.append(token)
            seen.add(lowered)

    for span in listing.find_all("span"):
        text = span.get_text(strip=True)
        lowered = text.lower()
        if not text or len(text) < 4 or is_price_text(text) or lowered in STATUS_TOKENS:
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
        elif evaluation.score == best_eval.score and len(candidate) < len(best_title or ""):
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
