# Description: This file contains code for a Facebook Marketplace Scraper API refactored from PassiveBot's original implementation. The repo was forked from wftanya/facebook-marketplace-scraper and modified heavily into a new application
# Date: 2026-04-21
# Author: Ace Ehrenhalt, Forked from Tanya Da Costa, Original PassiveBot by Harminder Nijjar)
# Version: v0.1.0

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

# Depreciated - May utilize later
# from dotenv import load_dotenv
# load_dotenv()  # Load environment variables from .env file

import uvicorn

from marketplace_scraper.browser import DEFAULT_PROFILE_DIR, SessionExpiredError
from marketplace_scraper.scraper import MarketplaceScraper

app = FastAPI(title="Facebook Marketplace Scraper API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost",
        "http://localhost:8000",
        "http://localhost:3000",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


def _legacy_item_payload(item) -> dict:
    return {
        "name": item.title,
        "title": item.title,
        "image": item.image_url,
        "link": item.listing_url,
        "has_just_listed_pill": item.has_just_listed_pill,
        "item_type": item.item_type,
        "price_text": item.price_text,
        "price_amount": item.price_amount,
        "currency": item.currency,
        "location_text": item.location_text,
        "item_id": item.item_id,
        "is_suggested": item.is_suggested,
        "scraped_at": item.scraped_at,
    }


@app.get("/")
def root() -> dict[str, str]:
    return {
        "message": (
            "Facebook Marketplace Scraper API. "
            "For the new local workflow, use `python -m marketplace_scraper`."
        )
    }


@app.get("/crawl_facebook_marketplace")
def crawl_facebook_marketplace(
    city: str,
    radius: int,
    query: str,
    max_results_per_query: int,
    max_price: int | None = None,
    include_suggested: bool = False,
) -> list[dict]:
    queries = [value.strip() for value in query.split(",") if value.strip()]
    if not queries:
        raise HTTPException(status_code=400, detail="At least one non-empty query is required.")

    scraper = MarketplaceScraper(profile_dir=DEFAULT_PROFILE_DIR, headless=True)
    try:
        snapshot = scraper.scrape(
            city=city,
            radius_km=radius,
            queries=queries,
            max_price_dollars=max_price,
            max_results=max_results_per_query,
            include_suggested=include_suggested,
        )
    except SessionExpiredError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Marketplace scrape failed: {exc}") from exc

    return [_legacy_item_payload(item) for item in snapshot.items]


if __name__ == "__main__":
    uvicorn.run("app:app", host="127.0.0.1", port=8000)
