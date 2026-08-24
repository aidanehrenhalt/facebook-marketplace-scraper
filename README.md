# Marketplace-Shopper

Marketplace-Shopper is a local, Facebook Marketplace-only shopping agent for PC resale work. It builds a broad, reviewable discovery strategy, controls a persistent Chromium session, observes and inspects candidate listings, ranks purchase opportunities, estimates an evidence-backed flip asking price, calculates approximate proximity, and drafts a polite message for the seller.

> Use this software at your own risk. Automated browsing may trigger Facebook security controls or account restrictions. Message drafts are review-only and are never sent automatically.

## Current scope

- Facebook Marketplace is the only supported discovery source.
- ZIP `30308` is the default sourcing origin and can be overridden.
- Search range defaults to 40 miles. Distance units are persistent and default to miles.
- The desired target price and absolute willingness ceiling are separate.
- RAM and SSD/NVMe recommendations require at least three fresh, specification-compatible Marketplace comparables.
- Dollar values are taken from timestamped live listing evidence. The recommendation engine never substitutes remembered LLM prices.
- Suggested flip prices are competitive **asking-price estimates**, not claims about completed sales or guaranteed profit.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
python -m marketplace_scraper login
```

Plan before browsing:

```bash
python -m marketplace_scraper agent plan \
  --query "32GB DDR5" \
  --target-price 200 \
  --max-price 250
```

This prints and saves a strategy containing broad category, seller-vocabulary, module-layout, and known product-family searches. It does not open Facebook. After reviewing the saved plan, run it in visible Chromium with a deliberately small adaptive query budget:

```bash
python -m marketplace_scraper agent browse data/plans/<agent-plan>.json --max-steps 6
```

The runner chooses one untried query at a time, observes and deduplicates visible listings, inspects candidates whose details are still needed, records marginal yield, and stops once it has enough specification-confirmed priced candidates, the yield dries up, or the step budget is reached. RAM/storage candidates must be verified on a listing detail page before they count as confirmed evidence.

The agent browser is visible by default. Add `--headless` only when needed. Browser actions are paced, bounded, logged, and halted when Facebook requests login or checkpoint intervention. The implementation does not spoof browser fingerprints or bypass challenges.

For an adaptive agent session instead of automatically walking a fixed number of plan steps, open the persistent control loop:

```bash
python -m marketplace_scraper agent control
```

It accepts `search`, `observe`, `scroll`, `open`, `back`, `status`, and `quit`. This keeps one visible Chromium session alive while the controlling agent reasons between observations.

## Seller-message approval gate

Every `shop` run writes an offline queue under `data/reviews/`. Review and decide drafts locally with:

```bash
python -m marketplace_scraper agent review data/reviews/<outreach-review>.json
python -m marketplace_scraper agent approve <queue.json> facebook:<item-id> --confirm
python -m marketplace_scraper agent reject <queue.json> facebook:<item-id> --note "Not pursuing"
```

Approval is timestamped and final, but it does not send anything. There is no message-sending implementation.

Example sourcing run:

```bash
python -m marketplace_scraper shop \
  --query "32GB DDR5" \
  --city Atlanta \
  --target-price 200 \
  --max-price 250 \
  --payment-method cash \
  --payment-method "Venmo at pickup" \
  --pickup-details "I can meet near Midtown this evening or Saturday morning" \
  --max-results 30
```

## Marketplace listing drafts

Listing drafts are previewable offline and can optionally be filled into
Facebook's create-item form. The command stops after filling fields: it never
clicks Publish/Post, uploads images, or sends anything. Add photos and review
the copy yourself in the visible browser before deciding whether to publish.

For the initial EVGA trial:

```bash
python -m marketplace_scraper listing draft \
  --trial evga-rtx-3080-ti \
  --output-dir data/drafts

# After reviewing the generated JSON, explicitly opt into filling Facebook:
python -m marketplace_scraper listing draft \
  --trial evga-rtx-3080-ti \
  --apply --keep-open \
  --output-dir data/drafts
```

The same command is available as `python -m marketplace_scraper draft`. A
custom JSON spec can contain `title`, `description`, optional
`price_dollars`, `category`, `condition`, `location`, `details`, and `images`.
Missing price and images are intentionally left for manual completion. Each
run writes a timestamped JSON artifact recording the proposed fields and the
no-publish safety state.

Existing drafts prioritize the title and description in one form visit. They
preserve every primary field you do not explicitly supply; condition/category
are optional best-effort updates rather than a reason to repeat the draft
edit. The shared evidence-first templates from `pc-resale-inventory` are
available locally under `templates/listings/`.

```bash
python -m marketplace_scraper listing edit-draft \
  --match "GAMEMAX RGB-850" \
  --title "GAMEMAX RGB-850 850W 80+ Gold Fully Modular RGB PSU" \
  --template psu \
  --template-value "condition=Used - Good" \
  --template-value "condition_notes=Please review photos for cosmetic condition and exact package contents." \
  --template-value $'specs=Wattage: 850 W\\nEfficiency: 80+ Gold\\nModularity: Fully modular' \
  --template-value "included_items=PSU and original retail box shown in photos." \
  --apply
```

Use `--description` for already-reviewed custom copy, or `--template` with
repeatable `--template-value KEY=VALUE` entries to render structured copy.
They are intentionally mutually exclusive. The renderer omits unknown tests,
defects, and accessories rather than inventing them.

No radius or unit prompt is shown. To use kilometers for future runs, set it once:

```bash
python -m marketplace_scraper config distance-unit km
```

Switch back with `python -m marketplace_scraper config distance-unit mi`. An explicitly supplied `--radius` or `--max-distance` uses the persistently configured unit.

The command prints the ranked listings, prices, proximity, decision reason, URL, and seller-message draft directly in the terminal. It also writes:

- `data/agent_runs/`: adaptive search decisions, observations, verified details, memory, yields, stop reason, and browser action log.
- `data/snapshots/`: authoritative JSON with listing, matching, detail, evidence, and recommendation fields.
- `data/clear_output/`: the original three-column Title/URL/Price CSV.
- `data/recommendations/`: ranked purchase, offer, flip-price, distance, and message CSV.
- `data/latest-comps.json`: stable versioned exchange file for `pc-resale-inventory` or other consumers.
- `data/reviews/`: offline seller-message review queues.

See [USAGE.md](USAGE.md) for the full workflow.

## Recommendation behavior

- Asking price at or under target: suggest the asking price; never offer more.
- Older/non-new listing between target and ceiling: suggest the target price.
- Just-listed item between target and ceiling: suggest the midpoint between target and ceiling, capped by asking price.
- Asking price above the ceiling or beyond the distance limit: pass.
- Missing or stale comparable evidence: mark `needs_live_pricing`; do not invent a flip price or make a price offer in the message.
- `--max-price` is applied after collection as the buying ceiling. Use optional `--search-max-price` only when you intentionally want to truncate the live comparable range.
- Seller names are used only when confidently extracted from the listing detail page. Otherwise the message says “Hi there” rather than guessing.

## Agent discovery model

- Shopping requirements are separate from Marketplace search phrases.
- Broad searches can retain a listing whose title omits capacity or uses a product-family name.
- Missing specifications mean “inspect the detail,” not “reject.” Explicit conflicts such as DDR4, a complete PC, or an accessory remain hard rejects.
- Query plans include product families such as Corsair Vengeance, Kingston Fury, G.Skill, TeamGroup T-Force, and Crucial Pro for DDR5 shopping.
- The browser observes a limited number of visible listings per step and keeps an action log. It does not perform an unbounded page harvest. Detail opens and returns use a short, variable 0.35–0.75 second settle pause after the browser's normal navigation wait, rather than a multi-second dwell.
- Cross-query memory records which searches discovered each listing and measures unique/promising yield. Fresh detail observations are cached for 24 hours in `data/agent_detail_cache.json`, so a later run can reuse evidence without reopening the same listing. API callers can pass `force_refresh_details=True` for a deliberate recheck, or `detail_cache_path=None` to disable persistence.
- Listings are excluded only after evidence that they belong to the authenticated seller: Marketplace owner-only controls such as **Mark as sold**, **Mark as pending**, **Mark out of stock**, **Boost listing**, or **Edit listing**. An optional API-only `owner_names=(...)` fallback can be supplied when the seller name is known; no listing IDs are hardcoded.
- Search order adapts after each observation rather than blindly executing the plan top to bottom.

See [docs/shopping-agent-design.md](docs/shopping-agent-design.md) for the state machine and implementation roadmap.

For creating/updating Marketplace listing drafts (Save draft flow, template
usage, live-listing edits, and known pitfalls), see
[docs/listing-draft-process.md](docs/listing-draft-process.md).

For the agent-assisted listing pipeline (Knowledge Graph decision flow for
small models: intake → classification → template selection → draft/edit),
see [knowledge_graph/README.md](knowledge_graph/README.md) (human guide) and
[knowledge_graph/graph.json](knowledge_graph/graph.json) (agent-executable graph).

## Project boundary

Marketplace-Shopper owns live Facebook discovery, product matching, proximity, live comps, acquisition targets, suggested offers, and buyer-to-seller message drafts. `pc-resale-inventory` remains the source of truth for owned stock, cost basis, realized sales, accounting, and historical performance. The repositories exchange versioned JSON rather than importing each other’s Python internals.

## Known limitations

- Facebook’s DOM and authentication behavior can change without notice.
- Marketplace city/radius effectiveness still needs verification from the returned listing locations.
- Distance is an approximate straight-line calculation from ZIP or city centroids, not driving distance.
- Active asking prices are not sold-history evidence.
- Detail enrichment is best-effort; seller name, age, condition, or availability may remain unknown.
- No message is sent automatically.
