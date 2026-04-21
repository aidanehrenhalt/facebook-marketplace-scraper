from __future__ import annotations

import argparse
from typing import Any
from pathlib import Path

from .browser import DEFAULT_PROFILE_DIR, SessionExpiredError, bootstrap_login
from .snapshot import DEFAULT_CLEAR_OUTPUT_DIR, DEFAULT_SNAPSHOT_DIR, write_clear_output, write_snapshot
from .stats import summary_for_snapshot, write_summary

DEFAULT_RADIUS_KM = 100
DEFAULT_RADIUS_UNIT = "km"
DEFAULT_MAX_RESULTS = 20
MILES_TO_KM = 1.60934


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Facebook Marketplace scraper CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    login_parser = subparsers.add_parser("login", help="Create or refresh the saved Facebook Marketplace session")
    login_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR), help="Persistent Playwright profile directory")

    scrape_parser = subparsers.add_parser("scrape", help="Run a Marketplace scrape and write a JSON snapshot")
    scrape_parser.add_argument("--city", help="Marketplace city slug or supported city name")
    scrape_parser.add_argument("--radius", type=int, help="Search radius value")
    scrape_parser.add_argument(
        "--radius-unit",
        choices=("km", "mi"),
        help="Unit for --radius. Defaults to kilometers when passed non-interactively.",
    )
    scrape_parser.add_argument("--query", help="Product query. Comma-separated queries are supported.")
    scrape_parser.add_argument("--max-price", type=int, help="Maximum price in dollars. Omit for no price limit.")
    scrape_parser.add_argument("--max-results", type=int, help="Maximum parsed results per query and mode")
    scrape_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR), help="Persistent Playwright profile directory")
    scrape_parser.add_argument("--output-dir", default=str(DEFAULT_SNAPSHOT_DIR), help="Snapshot output directory")
    scrape_parser.add_argument("--clear-output-dir", default=str(DEFAULT_CLEAR_OUTPUT_DIR), help="Directory for simplified CSV output")
    scrape_parser.add_argument("--include-suggested", action="store_true", help="Also scrape suggested-sort results")
    scrape_parser.add_argument("--analysis", action="store_true", help="Write richer debug output and compare current/suggested modes")
    scrape_parser.add_argument("--visible", action="store_true", help="Run the browser visibly instead of headless")

    stats_parser = subparsers.add_parser("stats", help="Compute price statistics from a saved snapshot")
    stats_parser.add_argument("snapshot", help="Path to a saved JSON snapshot")
    stats_parser.add_argument("--write-json", help="Optional path to write the computed summary as JSON")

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


def prompt_choice(label: str, choices: tuple[str, ...], default: str | None = None) -> str:
    normalized_choices = {choice.lower() for choice in choices}
    while True:
        value = prompt_text(label, default=default).lower()
        if value in normalized_choices:
            return value
        print(f"{label} must be one of: {', '.join(choices)}.")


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


def resolve_scrape_inputs(args: argparse.Namespace, parser: argparse.ArgumentParser) -> dict[str, Any]:
    query_input = args.query or prompt_text("Product")
    city = args.city or prompt_text("City")

    if args.radius is not None:
        if args.radius <= 0:
            parser.error("Range must be greater than zero.")
        radius_value = args.radius
    else:
        radius_value = prompt_parsed_value("Range", lambda raw: parse_positive_int(raw, "Range"), default=str(DEFAULT_RADIUS_KM))

    radius_unit = args.radius_unit or prompt_choice("Range unit (mi/km)", ("mi", "km"), default=DEFAULT_RADIUS_UNIT)

    if args.max_price is None:
        max_price_dollars = prompt_parsed_value(
            "Max price (blank for no limit)",
            parse_optional_price_dollars,
            allow_blank=True,
        )
    else:
        if args.max_price < 0:
            parser.error("Max price cannot be negative.")
        max_price_dollars = args.max_price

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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "login":
        profile_path = bootstrap_login(profile_dir=args.profile_dir)
        print(f"Saved session profile: {profile_path}")
        return 0

    if args.command == "scrape":
        from .scraper import MarketplaceScraper

        scrape_inputs = resolve_scrape_inputs(args, parser)
        include_suggested = args.include_suggested or args.analysis
        scraper = MarketplaceScraper(profile_dir=args.profile_dir, headless=not args.visible)
        try:
            snapshot = scraper.scrape(
                city=scrape_inputs["city"],
                radius_km=scrape_inputs["radius_km"],
                queries=scrape_inputs["queries"],
                max_price_dollars=scrape_inputs["max_price_dollars"],
                max_results=scrape_inputs["max_results"],
                include_suggested=include_suggested,
            )
        except SessionExpiredError as exc:
            print(str(exc))
            return 2

        file_path = write_snapshot(snapshot, output_dir=args.output_dir)
        clear_output_path = write_clear_output(snapshot, output_dir=args.clear_output_dir)
        print(f"Wrote snapshot: {file_path}")
        print(f"Wrote clear output: {clear_output_path}")
        print(f"Captured {len(snapshot.items)} listings.")
        if args.analysis:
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
