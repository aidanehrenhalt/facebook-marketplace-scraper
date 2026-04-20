from __future__ import annotations

import argparse
from pathlib import Path

from .browser import DEFAULT_PROFILE_DIR, SessionExpiredError, bootstrap_login
from .snapshot import DEFAULT_CLEAR_OUTPUT_DIR, DEFAULT_SNAPSHOT_DIR, write_clear_output, write_snapshot
from .stats import summary_for_snapshot, write_summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Facebook Marketplace scraper CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    login_parser = subparsers.add_parser("login", help="Create or refresh the saved Facebook Marketplace session")
    login_parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE_DIR), help="Persistent Playwright profile directory")

    scrape_parser = subparsers.add_parser("scrape", help="Run a Marketplace scrape and write a JSON snapshot")
    scrape_parser.add_argument("--city", required=True, help="Marketplace city slug or supported city name")
    scrape_parser.add_argument("--radius", type=int, default=100, help="Search radius in kilometers")
    scrape_parser.add_argument("--query", required=True, help="Single query or comma-separated queries")
    scrape_parser.add_argument("--max-price", type=int, required=True, help="Maximum price in dollars")
    scrape_parser.add_argument("--max-results", type=int, default=20, help="Maximum parsed results per query and mode")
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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "login":
        profile_path = bootstrap_login(profile_dir=args.profile_dir)
        print(f"Saved session profile: {profile_path}")
        return 0

    if args.command == "scrape":
        from .scraper import MarketplaceScraper

        queries = [query.strip() for query in args.query.split(",") if query.strip()]
        include_suggested = args.include_suggested or args.analysis
        scraper = MarketplaceScraper(profile_dir=args.profile_dir, headless=not args.visible)
        try:
            snapshot = scraper.scrape(
                city=args.city,
                radius_km=args.radius,
                queries=queries,
                max_price_dollars=args.max_price,
                max_results=args.max_results,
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
