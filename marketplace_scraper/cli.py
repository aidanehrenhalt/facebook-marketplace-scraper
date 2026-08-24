from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from .browser import DEFAULT_PROFILE_DIR, SessionExpiredError, bootstrap_login
from .snapshot import (
    DEFAULT_CLEAR_OUTPUT_DIR,
    DEFAULT_LATEST_COMPS_PATH,
    DEFAULT_RECOMMENDATIONS_DIR,
    DEFAULT_SNAPSHOT_DIR,
    write_clear_output,
    write_latest_comps,
    write_recommendations,
    write_snapshot,
)
from .stats import summary_for_snapshot, write_summary
from .settings import DEFAULT_SETTINGS_PATH, read_settings, write_distance_unit

DEFAULT_RADIUS_MILES = 40
DEFAULT_MAX_RESULTS = 20
MILES_TO_KM = 1.60934


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Marketplace-Shopper CLI (Facebook Marketplace)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    login_parser = subparsers.add_parser("login", help="Create or refresh the saved Facebook Marketplace session")
    login_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR), help="Persistent Playwright profile directory")

    config_parser = subparsers.add_parser("config", help="Change persistent Marketplace-Shopper settings")
    config_subparsers = config_parser.add_subparsers(dest="config_command", required=True)
    distance_unit_parser = config_subparsers.add_parser(
        "distance-unit",
        help="Use miles or kilometers for future searches and displayed proximity",
    )
    distance_unit_parser.add_argument("unit", choices=("mi", "km"))
    distance_unit_parser.add_argument(
        "--settings-file",
        default=str(DEFAULT_SETTINGS_PATH),
        help=argparse.SUPPRESS,
    )

    agent_parser = subparsers.add_parser("agent", help="Plan and run reviewed shopper-agent browser sessions")
    agent_subparsers = agent_parser.add_subparsers(dest="agent_command", required=True)
    agent_plan_parser = agent_subparsers.add_parser(
        "plan",
        help="Build and print a broad discovery plan without opening a browser",
    )
    agent_plan_parser.add_argument("--query", required=True, help="Shopping intent, such as '32GB DDR5'")
    agent_plan_parser.add_argument("--target-price", type=float, help="Preferred acquisition price")
    agent_plan_parser.add_argument("--max-price", type=float, help="Absolute willingness ceiling")
    agent_plan_parser.add_argument("--max-queries", type=int, default=12, help="Maximum discovery queries in the plan")
    agent_plan_parser.add_argument("--output-dir", default="data/plans", help="Plan JSON directory")

    agent_browse_parser = agent_subparsers.add_parser(
        "browse",
        help="Execute a previously reviewed plan in controlled Chromium",
    )
    agent_browse_parser.add_argument("plan", help="Path to a reviewed agent-plan JSON file")
    agent_browse_parser.add_argument("--max-steps", type=int, default=6, help="Maximum adaptively selected queries")
    agent_browse_parser.add_argument("--scrolls-per-step", type=int, default=1, choices=range(0, 4))
    agent_browse_parser.add_argument("--max-details-per-step", type=int, default=4, choices=range(0, 11))
    agent_browse_parser.add_argument("--headless", action="store_true", help="Run without the visible Chromium window")
    agent_browse_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR))
    agent_browse_parser.add_argument("--output-dir", default="data/agent_runs")
    agent_browse_parser.add_argument("--city", default="Atlanta")
    agent_browse_parser.add_argument("--radius", type=int, help="Search radius in the configured distance unit")
    agent_browse_parser.add_argument("--home-zip", default="30308")
    agent_browse_parser.add_argument("--max-distance", type=float)
    agent_browse_parser.add_argument("--min-profit", type=float, default=25.0)
    agent_browse_parser.add_argument("--min-margin", type=float, default=10.0)
    agent_browse_parser.add_argument("--payment-method", action="append", dest="payment_methods")
    agent_browse_parser.add_argument(
        "--pickup-details",
        default="I can pick it up at a public location and time that works for you.",
    )
    agent_browse_parser.add_argument("--no-live-geocoding", action="store_true")
    agent_browse_parser.add_argument("--snapshot-dir", default=str(DEFAULT_SNAPSHOT_DIR))
    agent_browse_parser.add_argument("--clear-output-dir", default=str(DEFAULT_CLEAR_OUTPUT_DIR))
    agent_browse_parser.add_argument("--recommendation-dir", default=str(DEFAULT_RECOMMENDATIONS_DIR))
    agent_browse_parser.add_argument("--latest-comps", default=str(DEFAULT_LATEST_COMPS_PATH))
    agent_browse_parser.add_argument("--review-dir", default="data/reviews")

    agent_control_parser = agent_subparsers.add_parser(
        "control",
        help="Open a persistent Chromium command loop for an adaptive shopping agent",
    )
    agent_control_parser.add_argument("--headless", action="store_true", help="Run without the visible Chromium window")
    agent_control_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR))

    agent_review_parser = agent_subparsers.add_parser("review", help="Display an offline seller-outreach review queue")
    agent_review_parser.add_argument("queue", help="Path to an outreach-review JSON file")

    agent_approve_parser = agent_subparsers.add_parser("approve", help="Explicitly approve one local message draft")
    agent_approve_parser.add_argument("queue", help="Path to an outreach-review JSON file")
    agent_approve_parser.add_argument("review_id", help="Review id, such as facebook:123")
    agent_approve_parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required explicit confirmation that the draft was reviewed",
    )
    agent_approve_parser.add_argument("--note", help="Optional local decision note")

    agent_reject_parser = agent_subparsers.add_parser("reject", help="Reject one local message draft")
    agent_reject_parser.add_argument("queue", help="Path to an outreach-review JSON file")
    agent_reject_parser.add_argument("review_id", help="Review id, such as facebook:123")
    agent_reject_parser.add_argument("--note", help="Optional local decision note")

    scrape_parser = subparsers.add_parser("scrape", help="Run a Marketplace scrape and write a JSON snapshot")
    scrape_parser.add_argument("--city", help="Marketplace city slug or supported city name")
    scrape_parser.add_argument("--radius", type=int, help="Search radius in the persistently configured distance unit")
    scrape_parser.add_argument("--query", help="Product query. Comma-separated queries are supported.")
    scrape_parser.add_argument("--max-price", type=int, help="Maximum price in dollars. Omit for no price limit.")
    scrape_parser.add_argument("--max-results", type=int, help="Maximum parsed results per query and mode")
    scrape_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR), help="Persistent Playwright profile directory")
    scrape_parser.add_argument("--output-dir", default=str(DEFAULT_SNAPSHOT_DIR), help="Snapshot output directory")
    scrape_parser.add_argument("--clear-output-dir", default=str(DEFAULT_CLEAR_OUTPUT_DIR), help="Directory for simplified CSV output")
    scrape_parser.add_argument("--include-suggested", action="store_true", help="Also scrape suggested-sort results")
    scrape_parser.add_argument("--analysis", action="store_true", help="Write richer debug output and compare current/suggested modes")
    scrape_parser.add_argument("--visible", action="store_true", help="Run the browser visibly instead of headless")

    shop_parser = subparsers.add_parser(
        "shop",
        help="Find and rank purchase opportunities using fresh Marketplace comparables",
    )
    shop_parser.add_argument("--city", default="Atlanta", help="Facebook Marketplace city (default: Atlanta)")
    shop_parser.add_argument(
        "--radius",
        type=int,
        help="Search radius in the configured unit (default: 40 mi or its km equivalent)",
    )
    shop_parser.add_argument("--query", help="Product query. Comma-separated queries are supported.")
    shop_parser.add_argument(
        "--target-price",
        type=float,
        help="Preferred opening/acquisition price in dollars",
    )
    shop_parser.add_argument(
        "--max-price",
        type=int,
        help="Absolute willingness ceiling in dollars",
    )
    shop_parser.add_argument(
        "--search-max-price",
        type=int,
        help="Optional Facebook collection filter; omit to preserve the full live comparable range",
    )
    shop_parser.add_argument("--max-results", type=int, help="Maximum parsed results per query and mode")
    shop_parser.add_argument("--home-zip", default="30308", help="Origin ZIP for proximity (default: 30308)")
    shop_parser.add_argument(
        "--max-distance",
        type=float,
        help="Optional maximum approximate distance in the persistently configured unit",
    )
    shop_parser.add_argument("--min-profit", type=float, default=25.0, help="Minimum desired gross spread")
    shop_parser.add_argument("--min-margin", type=float, default=10.0, help="Minimum desired gross margin percent")
    shop_parser.add_argument(
        "--payment-method",
        action="append",
        dest="payment_methods",
        help="Payment method to mention; repeat for alternatives (default: cash)",
    )
    shop_parser.add_argument(
        "--pickup-details",
        default="I can pick it up at a public location and time that works for you.",
        help="Pickup availability included in the review-only message draft",
    )
    shop_parser.add_argument("--enrich-limit", type=int, default=10, help="Detail pages to inspect for seller/age fields")
    shop_parser.add_argument("--current-only", action="store_true", help="Do not include Facebook suggested-sort results")
    shop_parser.add_argument("--no-live-geocoding", action="store_true", help="Use cached/local coordinates only")
    shop_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR), help="Persistent Playwright profile directory")
    shop_parser.add_argument("--output-dir", default=str(DEFAULT_SNAPSHOT_DIR), help="Snapshot output directory")
    shop_parser.add_argument("--clear-output-dir", default=str(DEFAULT_CLEAR_OUTPUT_DIR), help="Simplified CSV directory")
    shop_parser.add_argument(
        "--recommendation-dir",
        default=str(DEFAULT_RECOMMENDATIONS_DIR),
        help="Recommendation CSV directory",
    )
    shop_parser.add_argument(
        "--latest-comps",
        default=str(DEFAULT_LATEST_COMPS_PATH),
        help="Stable JSON path for pc-resale-inventory or other consumers",
    )
    shop_parser.add_argument("--review-dir", default="data/reviews", help="Offline seller-message review queue directory")
    shop_display_group = shop_parser.add_mutually_exclusive_group()
    shop_display_group.add_argument(
        "--headless",
        action="store_true",
        help="Run without the visible Chromium window (shopping is visible by default)",
    )
    shop_display_group.add_argument("--visible", action="store_false", dest="headless", help=argparse.SUPPRESS)
    shop_parser.set_defaults(headless=False)

    stats_parser = subparsers.add_parser("stats", help="Compute price statistics from a saved snapshot")
    stats_parser.add_argument("snapshot", help="Path to a saved JSON snapshot")
    stats_parser.add_argument("--write-json", help="Optional path to write the computed summary as JSON")

    def add_draft_arguments(draft_parser: argparse.ArgumentParser) -> None:
        draft_parser.add_argument(
            "--spec",
            help="Path to a draft-spec JSON file (title/description/category/etc.)",
        )
        draft_parser.add_argument(
            "--trial",
            choices=("evga-rtx-3080-ti",),
            help="Use the conservative EVGA RTX 3080 Ti trial spec",
        )
        draft_parser.add_argument("--title", help="Listing title (required unless --spec or --trial is used)")
        draft_parser.add_argument("--description", default=None, help="Listing description")
        draft_parser.add_argument(
            "--template",
            choices=("general", "gpu", "cpu", "cpu-cooler", "motherboard", "psu", "ram", "storage"),
            help="Render the description from the shared resale listing template",
        )
        draft_parser.add_argument(
            "--template-value",
            action="append",
            default=[],
            metavar="KEY=VALUE",
            help="Template value; repeat for condition=..., specs=..., included_items=...",
        )
        draft_parser.add_argument("--price", type=float, help="Optional asking price in dollars")
        draft_parser.add_argument("--category", help="Optional Marketplace category hint")
        draft_parser.add_argument("--condition", help="Optional condition, such as New")
        draft_parser.add_argument("--location", help="Optional pickup/location text")
        draft_parser.add_argument(
            "--detail",
            action="append",
            default=[],
            metavar="KEY=VALUE",
            help="Optional item detail; repeat for Brand=EVGA, Model=...",
        )
        draft_parser.add_argument(
            "--image",
            action="append",
            default=[],
            help="Image path to leave for manual upload (never uploaded automatically)",
        )
        draft_parser.add_argument(
            "--output-dir",
            default="data/drafts",
            help="Directory for the offline JSON draft artifact",
        )
        draft_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR))
        draft_parser.add_argument("--headless", action="store_true", help="Run the draft form without a visible window")
        draft_parser.add_argument(
            "--apply",
            action="store_true",
            help="Open Facebook and fill the draft; never publishes. Omit for offline preview only.",
        )
        draft_parser.add_argument(
            "--keep-open",
            action="store_true",
            help="Keep the filled create-item form open for manual image upload/review",
        )

    draft_parser = subparsers.add_parser(
        "draft",
        help="Preview or fill a Facebook Marketplace listing draft (never publishes)",
    )
    add_draft_arguments(draft_parser)

    listing_parser = subparsers.add_parser("listing", help="Create a Facebook Marketplace listing draft")
    listing_subparsers = listing_parser.add_subparsers(dest="listing_command", required=True)
    listing_draft_parser = listing_subparsers.add_parser(
        "draft",
        help="Preview or fill a Facebook Marketplace listing draft (never publishes)",
    )
    add_draft_arguments(listing_draft_parser)
    listing_inspect_parser = listing_subparsers.add_parser(
        "inspect-draft",
        help="Open and inspect an existing Marketplace draft without changing or publishing it",
    )
    listing_inspect_parser.add_argument("--match", required=True, help="Unique title text identifying the draft")
    listing_inspect_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR))
    listing_inspect_parser.add_argument("--output-dir", default="data/drafts")
    listing_inspect_parser.add_argument("--keep-open", action="store_true")
    listing_edit_parser = listing_subparsers.add_parser(
        "edit-draft",
        help="Fill and save an existing Marketplace draft without publishing it",
    )
    listing_edit_parser.add_argument("--match", required=True, help="Unique current title text identifying the draft")
    listing_edit_parser.add_argument("--title", help="Replacement title; preserves the current title when omitted")
    listing_edit_parser.add_argument("--description", help="Replacement description")
    listing_edit_parser.add_argument(
        "--template",
        choices=("general", "gpu", "cpu", "cpu-cooler", "motherboard", "psu", "ram", "storage"),
        help="Render a replacement description from the shared resale listing template",
    )
    listing_edit_parser.add_argument(
        "--template-value",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Template value; repeat for condition=..., specs=..., included_items=...",
    )
    listing_edit_parser.add_argument("--price", type=float, help="Replacement asking price in dollars")
    listing_edit_parser.add_argument("--category", help="Marketplace category")
    listing_edit_parser.add_argument("--condition", help="Marketplace condition")
    listing_edit_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR))
    listing_edit_parser.add_argument("--output-dir", default="data/drafts")
    listing_edit_parser.add_argument(
        "--apply",
        action="store_true",
        help="Required gate to change and save the existing Facebook draft",
    )

    return parser


def parse_queries(value: str) -> list[str]:
    queries = [query.strip() for query in value.split(",") if query.strip()]
    if not queries:
        raise ValueError("At least one non-empty product query is required.")
    return queries


def parse_positive_int(value: str, field_name: str) -> int:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} is required.")
    try:
        parsed = int(cleaned)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a whole number.") from exc
    if parsed <= 0:
        raise ValueError(f"{field_name} must be greater than zero.")
    return parsed


def parse_optional_price_dollars(value: str) -> int | None:
    cleaned = value.strip().replace(",", "").replace("$", "")
    if not cleaned:
        return None
    try:
        parsed = int(cleaned)
    except ValueError as exc:
        raise ValueError("Max price must be a whole dollar amount or left blank.") from exc
    if parsed < 0:
        raise ValueError("Max price cannot be negative.")
    return parsed


def convert_radius_to_km(radius_value: int, radius_unit: str) -> int:
    if radius_unit == "km":
        return radius_value
    return max(1, round(radius_value * MILES_TO_KM))


def convert_distance_to_miles(distance_value: float | None, distance_unit: str) -> float | None:
    if distance_value is None:
        return None
    if distance_unit == "km":
        return distance_value / MILES_TO_KM
    return distance_value


def default_radius_for_unit(distance_unit: str) -> int:
    if distance_unit == "km":
        return round(DEFAULT_RADIUS_MILES * MILES_TO_KM)
    return DEFAULT_RADIUS_MILES


def prompt_text(label: str, default: str | None = None, allow_blank: bool = False) -> str:
    while True:
        suffix = f" [{default}]" if default is not None else ""
        raw_value = input(f"{label}{suffix}: ").strip()
        if raw_value:
            return raw_value
        if default is not None:
            return default
        if allow_blank:
            return ""
        print(f"{label} is required.")


def prompt_parsed_value(
    label: str,
    parser: Any,
    *,
    default: str | None = None,
    allow_blank: bool = False,
) -> Any:
    while True:
        value = prompt_text(label, default=default, allow_blank=allow_blank)
        try:
            return parser(value)
        except ValueError as exc:
            print(str(exc))


def resolve_scrape_inputs(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    *,
    distance_unit: str | None = None,
) -> dict[str, Any]:
    query_input = args.query or prompt_text("Product")
    city = args.city or prompt_text("City")

    radius_unit = distance_unit or read_settings().distance_unit

    if args.radius is not None:
        if args.radius <= 0:
            parser.error("Range must be greater than zero.")
        radius_value = args.radius
    else:
        radius_value = default_radius_for_unit(radius_unit)

    is_shop = getattr(args, "command", None) == "shop"
    supplied_max_price = args.search_max_price if is_shop else args.max_price
    if is_shop:
        if supplied_max_price is not None and supplied_max_price < 0:
            parser.error("Search max price cannot be negative.")
        max_price_dollars = supplied_max_price
    elif supplied_max_price is None:
        max_price_dollars = prompt_parsed_value(
            "Max price (blank for no limit)",
            parse_optional_price_dollars,
            allow_blank=True,
        )
    else:
        if supplied_max_price < 0:
            parser.error("Max price cannot be negative.")
        max_price_dollars = supplied_max_price

    if args.max_results is not None:
        if args.max_results <= 0:
            parser.error("Max results must be greater than zero.")
        max_results = args.max_results
    else:
        max_results = prompt_parsed_value(
            "Max results",
            lambda raw: parse_positive_int(raw, "Max results"),
            default=str(DEFAULT_MAX_RESULTS),
        )

    try:
        queries = parse_queries(query_input)
    except ValueError as exc:
        parser.error(str(exc))

    radius_km = convert_radius_to_km(radius_value, radius_unit)
    return {
        "city": city,
        "queries": queries,
        "radius_km": radius_km,
        "radius_value": radius_value,
        "radius_unit": radius_unit,
        "max_price_dollars": max_price_dollars,
        "max_results": max_results,
    }


def format_terminal_scrape_results(
    snapshot: Any,
    *,
    search_radius: int,
    distance_unit: str,
) -> str:
    lines = [
        "Marketplace-Shopper scrape results",
        f"Search: {', '.join(snapshot.queries)} | {snapshot.city} | {search_radius} {distance_unit}",
        f"Listings: {len(snapshot.items)}",
    ]
    if not snapshot.items:
        lines.append("No matching listings were captured.")
        return "\n".join(lines)
    for index, item in enumerate(snapshot.items, start=1):
        lines.extend(
            [
                "",
                f"{index}. {item.title or 'Untitled listing'}",
                f"   Price: {item.price_text or 'unknown'} | Location: {item.location_text or 'unknown'}",
                f"   URL: {item.listing_url}",
            ]
        )
    return "\n".join(lines)


def _parse_draft_details(values: list[str], parser: argparse.ArgumentParser) -> tuple[tuple[str, str], ...]:
    details: list[tuple[str, str]] = []
    for raw_value in values:
        if "=" not in raw_value:
            parser.error(f"Draft detail must use KEY=VALUE: {raw_value}")
        key, value = raw_value.split("=", 1)
        if not key.strip() or not value.strip():
            parser.error(f"Draft detail must have a non-empty key and value: {raw_value}")
        details.append((key.strip(), value.strip()))
    return tuple(details)


def _parse_template_values(values: list[str], parser: argparse.ArgumentParser) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for raw_value in values:
        if "=" not in raw_value:
            parser.error(f"Template value must use KEY=VALUE: {raw_value}")
        key, value = raw_value.split("=", 1)
        if not key.strip() or not value.strip():
            parser.error(f"Template value must have a non-empty key and value: {raw_value}")
        parsed[key.strip()] = value.strip()
    return parsed


def _description_from_args(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    *,
    title: str,
    fallback: str = "",
) -> str:
    """Return explicit copy, or render a conservative imported template."""
    if not args.template:
        return args.description if args.description is not None else fallback
    if args.description is not None:
        parser.error("Use either --description or --template, not both.")
    from .listing_copy import ListingCopyError, render_marketplace_description

    values = _parse_template_values(args.template_value, parser)
    values.setdefault("display_name", title)
    try:
        return render_marketplace_description(args.template, values)
    except ListingCopyError as exc:
        parser.error(str(exc))
    raise AssertionError("argparse.error does not return")


def _draft_spec_from_args(args: argparse.Namespace, parser: argparse.ArgumentParser) -> Any:
    from .draft_listing import DraftListingSpec, load_draft_spec, trial_evga_rtx_3080_ti_spec

    if args.spec and args.trial:
        parser.error("Use only one of --spec and --trial.")
    if args.spec:
        try:
            base = load_draft_spec(args.spec)
        except Exception as exc:
            parser.error(str(exc))
    elif args.trial == "evga-rtx-3080-ti":
        base = trial_evga_rtx_3080_ti_spec()
    else:
        if not args.title:
            parser.error("--title is required unless --spec or --trial is used.")
        base = DraftListingSpec(title=args.title)

    resolved_title = args.title if args.title is not None else base.title
    details = _parse_draft_details(args.detail, parser) if args.detail else base.details
    try:
        return DraftListingSpec(
            title=resolved_title,
            description=_description_from_args(args, parser, title=resolved_title, fallback=base.description),
            price_dollars=args.price if args.price is not None else base.price_dollars,
            category=args.category if args.category is not None else base.category,
            condition=args.condition if args.condition is not None else base.condition,
            location=args.location if args.location is not None else base.location,
            details=details,
            images=tuple(args.image) if args.image else base.images,
        )
    except ValueError as exc:
        parser.error(str(exc))


def _run_draft_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .draft_listing import MarketplaceDraftBrowser, write_draft_artifact

    if args.keep_open and not args.apply:
        parser.error("--keep-open requires --apply.")
    if args.price is not None and args.price < 0:
        parser.error("Draft price cannot be negative.")
    spec = _draft_spec_from_args(args, parser)
    preview_path = write_draft_artifact(spec, output_dir=args.output_dir, status="preview")
    print(f"Wrote offline draft preview: {preview_path}")
    if not args.apply:
        print("Preview only: no browser was opened and nothing was sent to Facebook.")
        return 0

    try:
        with MarketplaceDraftBrowser(args.profile_dir, headless=args.headless) as browser:
            browser.open_create_form()
            report = browser.fill_draft(spec)
            filled_path = write_draft_artifact(
                spec,
                output_dir=args.output_dir,
                status="filled_pending_manual_review",
                fill_report=report,
            )
            print(f"Filled draft form without publishing: {filled_path}")
            print(f"Filled fields: {', '.join(report.filled_fields) or 'none'}")
            if report.skipped_fields:
                print(f"Left for manual completion: {', '.join(report.skipped_fields)}")
            # Persist via Facebook's explicit Save draft control so the title
            # and description survive without advancing through Next/publish.
            final_url = browser.save_new_draft(spec.title)
            saved_path = write_draft_artifact(
                spec,
                output_dir=args.output_dir,
                status="saved_via_save_draft",
                fill_report=report,
            )
            print(f"Saved draft via Save draft control: {saved_path}")
            if report.visible_controls:
                print("Visible form controls:")
                for control in report.visible_controls:
                    print(f"  - {control}")
            print(
                "Draft was saved with 'Save draft'. Publish was not clicked; "
                "review it under Marketplace > Selling > Drafts before posting."
            )
            if args.keep_open:
                input("Draft form is open. Add images/review it, then press Enter to close Chromium: ")
    except Exception as exc:
        # Playwright and Facebook layout failures are reported to the caller;
        # the command never falls back to a broad selector or a publish click.
        print(f"Draft fill stopped safely: {exc}")
        return 2
    return 0


def _run_inspect_draft_command(args: argparse.Namespace) -> int:
    import json
    from datetime import datetime, timezone

    from .draft_listing import MarketplaceDraftBrowser
    from .utils import ensure_directory

    try:
        with MarketplaceDraftBrowser(args.profile_dir, headless=False) as browser:
            snapshot = browser.open_existing_draft(args.match)
            try:
                browser.page.screenshot(
                    path="/tmp/marketplace-shopper-existing-draft-loaded.png",
                    full_page=True,
                )
            except Exception:
                pass
            directory = ensure_directory(Path(args.output_dir))
            timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
            path = directory / f"{timestamp}_existing-draft-inspection.json"
            with path.open("w", encoding="utf-8") as handle:
                json.dump(snapshot.to_dict(), handle, indent=2)
                handle.write("\n")
            print(f"Opened existing draft without changing it: {path}")
            print(f"Title: {snapshot.title or 'blank'}")
            print(f"Price: {snapshot.price_text or 'blank'}")
            print(f"Category: {snapshot.category_text or 'unknown'}")
            print(f"Condition: {snapshot.condition_text or 'unknown'}")
            print(f"Description: {snapshot.description or 'blank'}")
            print(f"Visible image previews: {snapshot.image_preview_count}")
            print("Publish was not clicked and no field was changed.")
            if args.keep_open:
                input("Existing draft is open for review. Press Enter to close Chromium: ")
    except Exception as exc:
        print(f"Existing draft inspection stopped safely: {exc}")
        return 2
    return 0


def _run_edit_draft_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    import json
    from datetime import datetime, timezone

    from .draft_listing import MarketplaceDraftBrowser
    from .utils import ensure_directory

    if args.price is not None and args.price < 0:
        parser.error("Draft price cannot be negative.")
    if not args.apply:
        print("Preview only: pass --apply to change and save the existing Facebook draft.")
        return 0
    try:
        with MarketplaceDraftBrowser(args.profile_dir, headless=False) as browser:
            before = browser.open_existing_draft(args.match)
            title = args.title or before.title
            if not title:
                raise ValueError("Existing draft has no title; pass --title.")
            description = _description_from_args(args, parser, title=title)
            fill_report = browser.fill_existing_draft(
                title=args.title,
                description=description if (args.description is not None or args.template) else None,
                price_dollars=args.price,
                category=args.category,
                condition=args.condition,
            )
            after_fill = browser.read_existing_draft(args.match)
            final_url = browser.save_existing_draft(title)
            directory = ensure_directory(Path(args.output_dir))
            timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
            path = directory / f"{timestamp}_existing-draft-saved.json"
            payload = {
                "schema_version": "1.0",
                "artifact_type": "facebook_marketplace_existing_draft_edit",
                "saved_at": datetime.now(timezone.utc).isoformat(),
                "match": args.match,
                "before": before.to_dict(),
                "after_fill": after_fill.to_dict(),
                "fill_report": fill_report.to_dict(),
                "final_url": final_url,
                "safety": {"save_draft_clicked": True, "publish_clicked": False},
            }
            with path.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
                handle.write("\n")
            print(f"Saved existing Marketplace draft without publishing: {path}")
            print(f"Title: {after_fill.title or title}")
            print(f"Price: {after_fill.price_text or 'blank'}")
            print(f"Category: {after_fill.category_text or args.category or 'unknown'}")
            print(f"Condition: {after_fill.condition_text or args.condition or 'unknown'}")
            print(f"Description: {after_fill.description or 'blank'}")
            print("Save draft was clicked. Publish was not clicked.")
    except Exception as exc:
        print(f"Existing draft edit stopped safely: {exc}")
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "draft" or (args.command == "listing" and args.listing_command == "draft"):
        return _run_draft_command(args, parser)
    if args.command == "listing" and args.listing_command == "inspect-draft":
        return _run_inspect_draft_command(args)
    if args.command == "listing" and args.listing_command == "edit-draft":
        return _run_edit_draft_command(args, parser)

    if args.command == "login":
        profile_path = bootstrap_login(profile_dir=args.profile_dir)
        print(f"Saved session profile: {profile_path}")
        return 0

    if args.command == "config":
        if args.config_command == "distance-unit":
            settings_path = write_distance_unit(args.unit, path=args.settings_file)
            label = "miles" if args.unit == "mi" else "kilometers"
            print(f"Distance unit set to {label} ({args.unit}).")
            print(f"Saved setting: {settings_path}")
            return 0
        parser.error("Unknown config command")

    if args.command == "agent":
        if args.agent_command == "plan":
            from .search_strategy import MAX_PLAN_QUERIES, build_search_plan, format_search_plan, write_search_plan

            if not 1 <= args.max_queries <= MAX_PLAN_QUERIES:
                parser.error(f"Maximum plan queries must be between 1 and {MAX_PLAN_QUERIES}.")
            if args.target_price is not None and args.target_price < 0:
                parser.error("Target price cannot be negative.")
            if args.max_price is not None and args.max_price < 0:
                parser.error("Maximum price cannot be negative.")
            if args.target_price is not None and args.max_price is not None and args.target_price > args.max_price:
                parser.error("Target price cannot exceed the maximum willingness price.")
            plan = build_search_plan(
                args.query,
                target_price_dollars=args.target_price,
                maximum_price_dollars=args.max_price,
                max_queries=args.max_queries,
            )
            path = write_search_plan(plan, output_dir=args.output_dir)
            print(format_search_plan(plan))
            print()
            print(f"Wrote reviewable plan: {path}")
            print("No browser was opened and no Marketplace search was executed.")
            return 0
        if args.agent_command == "browse":
            from .agent_orchestrator import (
                format_adaptive_report,
                run_adaptive_search_plan,
                snapshot_from_adaptive_report,
                write_adaptive_report,
            )
            from .agent_reasoning import SearchPolicy
            from .search_strategy import read_search_plan

            if args.max_steps <= 0:
                parser.error("Maximum browse steps must be greater than zero.")
            if args.radius is not None and args.radius <= 0:
                parser.error("Range must be greater than zero.")
            if not args.home_zip.isdigit() or len(args.home_zip) != 5:
                parser.error("Home ZIP must contain exactly five digits.")
            if args.max_distance is not None and args.max_distance <= 0:
                parser.error("Maximum distance must be greater than zero.")
            if args.min_profit < 0 or args.min_margin < 0:
                parser.error("Minimum profit and margin cannot be negative.")
            plan = read_search_plan(args.plan)
            minimum_confirmed = 4 if plan.intent.category in {"ram", "storage"} else 3
            report = run_adaptive_search_plan(
                plan,
                profile_dir=args.profile_dir,
                headless=args.headless,
                policy=SearchPolicy(
                    minimum_confirmed_candidates=minimum_confirmed,
                    minimum_confirmed_comps=minimum_confirmed,
                    maximum_steps=args.max_steps,
                ),
                scrolls_per_step=args.scrolls_per_step,
                max_detail_inspections_per_step=args.max_details_per_step,
            )
            path = write_adaptive_report(report, output_dir=args.output_dir)
            print(format_adaptive_report(report))
            print(f"Wrote adaptive agent report: {path}")
            if report.completed:
                from .agent_approval import build_outreach_review_queue, save_review_queue
                from .shopper import (
                    ShopperPreferences,
                    enrich_snapshot_with_shopper_recommendations,
                    format_terminal_recommendations,
                )

                distance_unit = read_settings().distance_unit
                radius_value = args.radius or default_radius_for_unit(distance_unit)
                radius_km = convert_radius_to_km(radius_value, distance_unit)
                snapshot = snapshot_from_adaptive_report(
                    report,
                    city=args.city,
                    radius_km=radius_km,
                    profile_dir=args.profile_dir,
                )
                preferences = ShopperPreferences(
                    home_zip=args.home_zip,
                    target_price_dollars=plan.intent.target_price_dollars,
                    max_price_dollars=plan.intent.maximum_price_dollars,
                    payment_methods=tuple(args.payment_methods or ["cash"]),
                    pickup_details=args.pickup_details,
                    minimum_profit_dollars=args.min_profit,
                    minimum_margin_percent=args.min_margin,
                    maximum_distance_miles=convert_distance_to_miles(args.max_distance, distance_unit),
                    distance_unit=distance_unit,
                    allow_live_geocoding=not args.no_live_geocoding,
                )
                enrich_snapshot_with_shopper_recommendations(snapshot, preferences)
                snapshot_path = write_snapshot(snapshot, output_dir=args.snapshot_dir)
                clear_path = write_clear_output(snapshot, output_dir=args.clear_output_dir)
                recommendation_path = write_recommendations(snapshot, output_dir=args.recommendation_dir)
                comps_path = write_latest_comps(snapshot, output_path=args.latest_comps)
                review_queue = build_outreach_review_queue(snapshot)
                review_path = Path(args.review_dir) / f"{snapshot_path.stem}_outreach-review.json"
                save_review_queue(review_queue, review_path)
                print()
                print(
                    format_terminal_recommendations(
                        snapshot,
                        search_radius=radius_value,
                        distance_unit=distance_unit,
                    )
                )
                print(f"Wrote confirmed-candidate snapshot: {snapshot_path}")
                print(f"Wrote clear output: {clear_path}")
                print(f"Wrote recommendations: {recommendation_path}")
                print(f"Wrote latest comps: {comps_path}")
                print(f"Wrote offline message review queue: {review_path}")
            return 0 if report.completed else 2
        if args.agent_command == "control":
            from .agent_browser import run_control_loop

            return run_control_loop(profile_dir=args.profile_dir, headless=args.headless)
        if args.agent_command in {"review", "approve", "reject"}:
            from .agent_approval import format_review_queue, load_review_queue, save_review_queue

            queue = load_review_queue(args.queue)
            if args.agent_command == "approve":
                if not args.confirm:
                    parser.error("Approval requires --confirm after reviewing the draft.")
                queue.approve(args.review_id, explicit=True, note=args.note)
                save_review_queue(queue, args.queue)
                print(f"Approved locally: {args.review_id}")
                print("No message was sent.")
            elif args.agent_command == "reject":
                queue.reject(args.review_id, note=args.note)
                save_review_queue(queue, args.queue)
                print(f"Rejected locally: {args.review_id}")
                print("No message was sent.")
            print(format_review_queue(queue))
            return 0
        parser.error("Unknown agent command")

    if args.command in {"scrape", "shop"}:
        from .scraper import MarketplaceScraper

        distance_unit = read_settings().distance_unit
        scrape_inputs = resolve_scrape_inputs(args, parser, distance_unit=distance_unit)
        is_shop = args.command == "shop"
        if is_shop and args.target_price is not None and args.max_price is not None:
            if args.target_price > args.max_price:
                parser.error("Target price cannot exceed the maximum willingness price.")
        if is_shop and args.target_price is not None and args.target_price < 0:
            parser.error("Target price cannot be negative.")
        if is_shop and args.min_profit < 0:
            parser.error("Minimum profit cannot be negative.")
        if is_shop and args.min_margin < 0:
            parser.error("Minimum margin cannot be negative.")
        if is_shop and (not args.home_zip.isdigit() or len(args.home_zip) != 5):
            parser.error("Home ZIP must contain exactly five digits.")
        if is_shop and args.max_distance is not None and args.max_distance <= 0:
            parser.error("Maximum distance must be greater than zero.")
        if is_shop and args.enrich_limit < 0:
            parser.error("Enrich limit cannot be negative.")
        include_suggested = (not args.current_only) if is_shop else (args.include_suggested or args.analysis)
        headless = args.headless if is_shop else not args.visible
        scraper = MarketplaceScraper(profile_dir=args.profile_dir, headless=headless)
        try:
            snapshot = scraper.scrape(
                city=scrape_inputs["city"],
                radius_km=scrape_inputs["radius_km"],
                queries=scrape_inputs["queries"],
                max_price_dollars=scrape_inputs["max_price_dollars"],
                max_results=scrape_inputs["max_results"],
                include_suggested=include_suggested,
                enrich_details_limit=args.enrich_limit if is_shop else 0,
            )
        except SessionExpiredError as exc:
            print(str(exc))
            return 2

        if is_shop:
            from .shopper import (
                ShopperPreferences,
                enrich_snapshot_with_shopper_recommendations,
                format_terminal_recommendations,
            )

            preferences = ShopperPreferences(
                home_zip=args.home_zip,
                target_price_dollars=args.target_price,
                max_price_dollars=args.max_price,
                payment_methods=tuple(args.payment_methods or ["cash"]),
                pickup_details=args.pickup_details,
                minimum_profit_dollars=args.min_profit,
                minimum_margin_percent=args.min_margin,
                maximum_distance_miles=convert_distance_to_miles(args.max_distance, distance_unit),
                distance_unit=distance_unit,
                allow_live_geocoding=not args.no_live_geocoding,
            )
            enrich_snapshot_with_shopper_recommendations(snapshot, preferences)

        file_path = write_snapshot(snapshot, output_dir=args.output_dir)
        clear_output_path = write_clear_output(snapshot, output_dir=args.clear_output_dir)
        print(f"Wrote snapshot: {file_path}")
        print(f"Wrote clear output: {clear_output_path}")
        print(f"Captured {len(snapshot.items)} listings.")
        if is_shop:
            from .agent_approval import build_outreach_review_queue, save_review_queue

            recommendation_path = write_recommendations(snapshot, output_dir=args.recommendation_dir)
            comps_path = write_latest_comps(snapshot, output_path=args.latest_comps)
            review_queue = build_outreach_review_queue(snapshot)
            review_path = Path(args.review_dir) / f"{file_path.stem}_outreach-review.json"
            save_review_queue(review_queue, review_path)
            print(f"Wrote recommendations: {recommendation_path}")
            print(f"Wrote latest comps: {comps_path}")
            print(f"Wrote offline message review queue: {review_path}")
            print(f"Suggested purchases: {snapshot.shopper_summary['suggested_purchase_count']}")
            print()
            print(
                format_terminal_recommendations(
                    snapshot,
                    search_radius=scrape_inputs["radius_value"],
                    distance_unit=distance_unit,
                )
            )
        else:
            print()
            print(
                format_terminal_scrape_results(
                    snapshot,
                    search_radius=scrape_inputs["radius_value"],
                    distance_unit=distance_unit,
                )
            )
        if not is_shop and args.analysis:
            for run in snapshot.query_runs:
                print(
                    f"[{run.source_mode}] query={run.query!r} raw_nodes={run.raw_listing_nodes} "
                    f"parsed={run.parsed_candidates} strong={run.strong_match_count} "
                    f"fallback={run.fallback_match_count} accepted={run.accepted_count} "
                    f"rejected={run.rejected_count} extraction_rejects={run.extraction_reject_count}"
                )
        return 0

    if args.command == "stats":
        summary = summary_for_snapshot(args.snapshot)
        print(f"Snapshot: {summary['snapshot_file']}")
        print(f"City: {summary.get('city')}")
        print(f"Queries: {', '.join(summary.get('queries', []))}")
        print(f"Total listings: {summary['total_listings']}")
        print(f"Listings with price: {summary['priced_listings']}")
        if summary["priced_listings"] == 0:
            print("No numeric price data available in this snapshot.")
        else:
            print(f"Min price: {summary['min_price']}")
            print(f"Max price: {summary['max_price']}")
            print(f"Mean price: {summary['mean_price']}")
            print(f"Median price: {summary['median_price']}")

        if args.write_json:
            output_path = write_summary(summary, Path(args.write_json))
            print(f"Wrote stats summary: {output_path}")
        return 0

    parser.error("Unknown command")
    return 1
