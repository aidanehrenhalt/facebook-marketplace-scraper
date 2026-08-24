from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .agent_browser import (
    BrowserControlError,
    ListingDetailObservation,
    ListingObservation,
    MarketplaceAgentBrowser,
    PageObservation,
)
from .agent_reasoning import (
    CandidateObservation,
    QueryYield,
    ReasoningMemory,
    SearchPolicy,
    StepSelection,
    StopDecision,
    decide_stop,
    evaluate_candidate,
    record_search_step,
    select_next_search_step,
)
from .browser import DEFAULT_PROFILE_DIR
from .models import Listing, Snapshot
from .search_strategy import SearchPlan
from .utils import ensure_directory, extract_item_id, parse_price_text, resolve_city


DEFAULT_AGENT_RUN_DIR = Path("data/agent_runs")
DEFAULT_DETAIL_CACHE_PATH = Path("data/agent_detail_cache.json")
DEFAULT_DETAIL_CACHE_MAX_AGE = timedelta(hours=24)


class DetailInspectionCache:
    """Small, expiring cache of detail observations made in prior runs.

    A cached detail is reused only while fresh.  Callers can set
    ``force_refresh`` for a deliberate recheck; corrupt or unavailable cache
    files are treated as empty instead of blocking a Marketplace run.
    """

    def __init__(
        self,
        path: Path | str = DEFAULT_DETAIL_CACHE_PATH,
        *,
        max_age: timedelta = DEFAULT_DETAIL_CACHE_MAX_AGE,
    ) -> None:
        if max_age < timedelta(0):
            raise ValueError("Detail-cache max age must not be negative.")
        self.path = Path(path)
        self.max_age = max_age
        self._entries = self._read_entries()

    def get(self, item_id: str, *, force_refresh: bool = False) -> ListingDetailObservation | None:
        if force_refresh:
            return None
        entry = self._entries.get(item_id)
        if not isinstance(entry, dict):
            return None
        cached_at = _parse_cache_timestamp(entry.get("cached_at"))
        if cached_at is None or datetime.now(timezone.utc) - cached_at > self.max_age:
            return None
        detail = entry.get("detail")
        if not isinstance(detail, dict):
            return None
        try:
            return ListingDetailObservation.from_dict(detail)
        except (KeyError, TypeError, ValueError):
            return None

    def put(self, detail: ListingDetailObservation) -> None:
        self._entries[detail.item_id] = {
            "cached_at": datetime.now(timezone.utc).isoformat(),
            "detail": detail.to_dict(),
        }
        try:
            self._write_entries()
        except OSError:
            # Cache persistence is an optimization, never a reason to discard
            # a live observation or stop a browsing run.
            pass

    def _read_entries(self) -> dict[str, dict[str, Any]]:
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return {}
        entries = payload.get("entries") if isinstance(payload, dict) else None
        if not isinstance(entries, dict):
            return {}
        return {
            str(item_id): entry
            for item_id, entry in entries.items()
            if isinstance(entry, dict)
        }

    def _write_entries(self) -> None:
        ensure_directory(self.path.parent)
        payload = {"schema_version": "1.0", "entries": self._entries}
        with self.path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")


def _parse_cache_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class AdaptiveStepRecord:
    selection: StepSelection
    page_observations: tuple[PageObservation, ...]
    detail_observations: tuple[ListingDetailObservation, ...]
    query_yield: QueryYield
    stop_decision: StopDecision
    cached_detail_ids: tuple[str, ...] = ()
    skipped_own_listing_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "selection": self.selection.to_dict(),
            "page_observations": [item.to_dict() for item in self.page_observations],
            "detail_observations": [item.to_dict() for item in self.detail_observations],
            "query_yield": self.query_yield.to_dict(),
            "stop_decision": self.stop_decision.to_dict(),
            "cached_detail_ids": list(self.cached_detail_ids),
            "skipped_own_listing_ids": list(self.skipped_own_listing_ids),
        }


@dataclass
class AdaptiveAgentReport:
    plan: SearchPlan
    memory: ReasoningMemory = field(default_factory=ReasoningMemory)
    steps: list[AdaptiveStepRecord] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    stopped_reason: str = "not_started"
    completed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "plan": self.plan.to_dict(),
            "memory": self.memory.to_dict(),
            "steps": [step.to_dict() for step in self.steps],
            "actions": self.actions,
            "stopped_reason": self.stopped_reason,
            "completed": self.completed,
        }


def run_adaptive_with_browser(
    plan: SearchPlan,
    browser: Any,
    *,
    policy: SearchPolicy | None = None,
    scrolls_per_step: int = 1,
    max_detail_inspections_per_step: int = 4,
    detail_cache: DetailInspectionCache | None = None,
    force_refresh_details: bool = False,
    owner_names: tuple[str, ...] = (),
) -> AdaptiveAgentReport:
    if scrolls_per_step < 0 or scrolls_per_step > 3:
        raise ValueError("Scrolls per step must be between zero and three.")
    if max_detail_inspections_per_step < 0 or max_detail_inspections_per_step > 10:
        raise ValueError("Detail inspections per step must be between zero and ten.")
    active_policy = policy or SearchPolicy()
    report = AdaptiveAgentReport(plan=plan)
    try:
        browser.open_marketplace()
        while True:
            stop_before = decide_stop(report.memory, plan.steps, active_policy)
            if stop_before.should_stop:
                report.stopped_reason = stop_before.reason
                report.completed = True
                break
            selection = select_next_search_step(plan.steps, report.memory)
            step = selection.step
            if step is None:
                report.stopped_reason = "plan_exhausted"
                report.completed = True
                break

            browser.search(step.query)
            pages = [browser.observe(step.query, limit=step.candidate_budget)]
            for _ in range(scrolls_per_step):
                browser.scroll_results()
                pages.append(browser.observe(step.query, limit=step.candidate_budget))

            listings = merge_listing_observations(pages)
            candidate_observations: list[CandidateObservation] = []
            details: list[ListingDetailObservation] = []
            cached_detail_ids: list[str] = []
            skipped_own_listing_ids: list[str] = []
            inspections = 0
            prior_details = {
                candidate.listing_key
                for candidate in report.memory.candidates
                if any((observation.detail_text or "").strip() for observation in candidate.observations)
            }
            for listing in listings:
                cached_detail = (
                    detail_cache.get(listing.item_id, force_refresh=force_refresh_details)
                    if detail_cache is not None
                    else None
                )
                if cached_detail is not None:
                    cached_detail = _classify_detail_ownership(cached_detail, owner_names)
                    if cached_detail.is_own_listing:
                        skipped_own_listing_ids.append(listing.item_id)
                        continue
                candidate = candidate_from_listing(step.query, listing, pages[-1].observed_at)
                evaluation = evaluate_candidate(plan.intent, candidate)
                should_inspect = (
                    evaluation.status == "needs_detail"
                    and candidate.key not in prior_details
                    and cached_detail is None
                    and inspections < max_detail_inspections_per_step
                )
                if should_inspect:
                    detail = browser.inspect_listing(listing)
                    inspections += 1
                    detail = _classify_detail_ownership(detail, owner_names)
                    if detail_cache is not None:
                        detail_cache.put(detail)
                    if detail.is_own_listing:
                        skipped_own_listing_ids.append(listing.item_id)
                        continue
                    details.append(detail)
                    candidate = candidate_from_detail(step.query, listing, detail)
                elif cached_detail is not None and evaluation.status == "needs_detail":
                    # Retain fresh prior evidence in this run's record without
                    # reopening the same listing detail page.
                    details.append(cached_detail)
                    cached_detail_ids.append(listing.item_id)
                    candidate = candidate_from_detail(step.query, listing, cached_detail)
                candidate_observations.append(candidate)

            update = record_search_step(
                report.memory,
                plan.intent,
                step,
                candidate_observations,
            )
            report.memory = update.memory
            stop_after = decide_stop(report.memory, plan.steps, active_policy)
            report.steps.append(
                AdaptiveStepRecord(
                    selection=selection,
                    page_observations=tuple(pages),
                    detail_observations=tuple(details),
                    query_yield=update.query_yield,
                    stop_decision=stop_after,
                    cached_detail_ids=tuple(cached_detail_ids),
                    skipped_own_listing_ids=tuple(skipped_own_listing_ids),
                )
            )
            if stop_after.should_stop:
                report.stopped_reason = stop_after.reason
                report.completed = True
                break
    except BrowserControlError as exc:
        report.stopped_reason = f"{type(exc).__name__}: {exc}"
        report.completed = False
    finally:
        report.actions = [
            asdict(action) if hasattr(action, "__dataclass_fields__") else dict(action)
            for action in getattr(browser, "actions", [])
        ]
    return report


def run_adaptive_search_plan(
    plan: SearchPlan,
    *,
    profile_dir: Path | str = DEFAULT_PROFILE_DIR,
    headless: bool = False,
    policy: SearchPolicy | None = None,
    scrolls_per_step: int = 1,
    max_detail_inspections_per_step: int = 4,
    detail_cache_path: Path | str | None = DEFAULT_DETAIL_CACHE_PATH,
    force_refresh_details: bool = False,
    owner_names: tuple[str, ...] = (),
) -> AdaptiveAgentReport:
    detail_cache = DetailInspectionCache(detail_cache_path) if detail_cache_path is not None else None
    with MarketplaceAgentBrowser(profile_dir, headless=headless) as browser:
        return run_adaptive_with_browser(
            plan,
            browser,
            policy=policy,
            scrolls_per_step=scrolls_per_step,
            max_detail_inspections_per_step=max_detail_inspections_per_step,
            detail_cache=detail_cache,
            force_refresh_details=force_refresh_details,
            owner_names=owner_names,
        )


def _classify_detail_ownership(
    detail: ListingDetailObservation,
    owner_names: tuple[str, ...],
) -> ListingDetailObservation:
    """Mark only evidence-backed own listings for exclusion.

    Owner-only controls are definitive.  A name match is deliberately opt-in,
    so common seller names never cause an accidental skip by default.
    """
    evidence = list(detail.ownership_evidence)
    seller_key = _normalized_owner_name(detail.seller_name)
    configured_names = {_normalized_owner_name(value) for value in owner_names}
    configured_names.discard("")
    if seller_key and seller_key in configured_names:
        evidence.append("seller name matches configured owner")
    if not evidence:
        return detail
    return replace(
        detail,
        is_own_listing=True,
        ownership_evidence=tuple(dict.fromkeys(evidence)),
    )


def _normalized_owner_name(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


def candidate_from_listing(
    query: str,
    listing: ListingObservation,
    observed_at: str | None,
) -> CandidateObservation:
    price_amount, _ = parse_price_text(listing.price_text)
    return CandidateObservation(
        query=query,
        listing_id=listing.item_id,
        listing_url=listing.listing_url,
        title=listing.title_guess,
        tile_text=listing.tile_text,
        price_amount=price_amount,
        observed_at=observed_at,
    )


def candidate_from_detail(
    query: str,
    listing: ListingObservation,
    detail: ListingDetailObservation,
) -> CandidateObservation:
    price_amount, _ = parse_price_text(detail.price_text or listing.price_text)
    detail_text = " ".join(
        value
        for value in (
            detail.description,
            detail.condition,
            detail.listed_age_text,
            *detail.body_evidence,
        )
        if value
    )
    return CandidateObservation(
        query=query,
        listing_id=listing.item_id,
        listing_url=listing.listing_url,
        title=detail.title_guess or listing.title_guess,
        tile_text=listing.tile_text,
        detail_text=detail_text or None,
        price_amount=price_amount,
        availability=detail.availability,
        observed_at=detail.observed_at,
    )


def merge_listing_observations(pages: list[PageObservation]) -> list[ListingObservation]:
    merged: dict[str, ListingObservation] = {}
    for page in pages:
        for listing in page.listings:
            existing = merged.get(listing.item_id)
            if existing is None:
                merged[listing.item_id] = listing
                continue
            tile_text = tuple(dict.fromkeys(existing.tile_text + listing.tile_text))
            merged[listing.item_id] = ListingObservation(
                item_id=listing.item_id,
                listing_url=listing.listing_url or existing.listing_url,
                title_guess=listing.title_guess or existing.title_guess,
                price_text=listing.price_text or existing.price_text,
                location_text=listing.location_text or existing.location_text,
                tile_text=tile_text,
            )
    return list(merged.values())


def write_adaptive_report(
    report: AdaptiveAgentReport,
    output_dir: Path | str = DEFAULT_AGENT_RUN_DIR,
) -> Path:
    directory = ensure_directory(Path(output_dir))
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    path = directory / f"{timestamp}_adaptive-agent-run.json"
    with path.open("w", encoding="utf-8") as handle:
        json.dump(report.to_dict(), handle, indent=2)
        handle.write("\n")
    return path


def format_adaptive_report(report: AdaptiveAgentReport) -> str:
    counts = {"confirmed": 0, "needs_detail": 0, "reject": 0}
    for candidate in report.memory.candidates:
        counts[candidate.evaluation.status] = counts.get(candidate.evaluation.status, 0) + 1
    lines = [
        "Marketplace-Shopper adaptive agent report",
        f"Intent: {report.plan.intent.raw_request}",
        (
            f"Steps: {len(report.steps)} | candidates: {len(report.memory.candidates)} | "
            f"confirmed: {counts['confirmed']} | needs detail: {counts['needs_detail']} | rejected: {counts['reject']}"
        ),
        f"Stopped: {report.stopped_reason} | completed normally: {report.completed}",
    ]
    for step in report.steps:
        query = step.selection.step.query if step.selection.step else "unknown"
        lines.append(
            f"  - {query}: {step.query_yield.marginal_unique_count} new, "
            f"{step.query_yield.marginal_promising_count} promising, "
            f"{len(step.detail_observations) - len(step.cached_detail_ids)} detail inspections"
        )
        if step.cached_detail_ids:
            lines.append(f"    Reused {len(step.cached_detail_ids)} fresh cached detail observation(s).")
        if step.skipped_own_listing_ids:
            lines.append(f"    Skipped {len(step.skipped_own_listing_ids)} own listing(s).")
    for candidate in report.memory.candidates:
        lines.extend(
            [
                "",
                f"[{candidate.evaluation.status.upper()}] {candidate.listing_key}",
                f"  Queries: {', '.join(candidate.queries)}",
                f"  Reasons: {', '.join(candidate.evaluation.reasons)}",
                f"  URL: {candidate.listing_url or 'unknown'}",
            ]
        )
    return "\n".join(lines)


def snapshot_from_adaptive_report(
    report: AdaptiveAgentReport,
    *,
    city: str,
    radius_km: int,
    profile_dir: Path | str = DEFAULT_PROFILE_DIR,
) -> Snapshot:
    """Convert only specification-confirmed agent candidates into shopper input."""
    city_name, city_slug = resolve_city(city)
    tiles: dict[str, ListingObservation] = {}
    details: dict[str, ListingDetailObservation] = {}
    for step in report.steps:
        for page in step.page_observations:
            for listing in page.listings:
                tiles[listing.item_id] = listing
        for detail in step.detail_observations:
            details[detail.item_id] = detail

    items: list[Listing] = []
    for record in report.memory.candidates:
        if record.evaluation.status != "confirmed":
            continue
        latest = next(
            (observation for observation in reversed(record.observations) if observation.detail_text),
            record.observations[-1] if record.observations else None,
        )
        if latest is None:
            continue
        item_id = (
            record.listing_id
            or extract_item_id(record.listing_url)
            or extract_item_id(latest.listing_url)
            or record.listing_key.removeprefix("id:")
        )
        tile = tiles.get(item_id)
        detail = details.get(item_id)
        price_amount = latest.price_amount
        price_text = (detail.price_text if detail else None) or (tile.price_text if tile else None)
        _, currency = parse_price_text(price_text)
        description = None
        if detail is not None:
            description = " ".join(
                value
                for value in (detail.description, *detail.body_evidence)
                if value
            ) or None
        items.append(
            Listing(
                item_id=item_id,
                title=latest.title or (tile.title_guess if tile else None),
                listing_url=record.listing_url or latest.listing_url or "",
                image_url=None,
                price_text=price_text,
                price_amount=price_amount,
                currency=currency,
                location_text=tile.location_text if tile else (detail.location_text if detail else None),
                is_suggested=False,
                source_mode="agent_adaptive",
                has_just_listed_pill=False,
                item_type="agent_confirmed",
                match_type="strong",
                match_score=100,
                scraped_at=latest.observed_at or datetime.now(timezone.utc).isoformat(),
                seller_name=detail.seller_name if detail else None,
                description=description or latest.detail_text,
                condition=detail.condition if detail else None,
                listed_age_text=detail.listed_age_text if detail else None,
                availability=latest.availability or (detail.availability if detail else "unknown"),
                matching_debug={
                    "agent_intent": report.plan.intent.raw_request,
                    "agent_category": record.evaluation.category,
                    "agent_verified_specs": dict(record.evaluation.observed_specs),
                    "agent_queries": list(record.queries),
                    "agent_evaluation": record.evaluation.to_dict(),
                },
                detail_debug=detail.detail_debug if detail else {},
            )
        )
    generated_at = datetime.now(timezone.utc).isoformat()
    return Snapshot(
        generated_at=generated_at,
        city=city_name,
        city_slug=city_slug,
        radius_km=radius_km,
        queries=list(report.memory.completed_queries) or [report.plan.intent.raw_request],
        max_price_dollars=(
            int(report.plan.intent.maximum_price_dollars)
            if report.plan.intent.maximum_price_dollars is not None
            else None
        ),
        max_results=len(items),
        scrape_mode="agent_adaptive",
        session_profile=str(profile_dir),
        tool_version=__version__,
        items=items,
        query_runs=[],
    )
