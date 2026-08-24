# Marketplace-Shopper Usage

## 1. Install

From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

## 2. Save a Facebook session

```bash
python -m marketplace_scraper login
```

Chromium stays open until Facebook authentication cookies are present. Complete any login or checkpoint flow, then wait for the command to confirm that `fb_profile/` was saved. Rerun this command whenever the session expires.

## 3. Shop with a target and ceiling

`--target-price` is the preferred acquisition/negotiation price. `--max-price` is the hard willingness ceiling. It is deliberately applied after collection so higher current listings remain available as pricing evidence.

Distance defaults to miles and the default search range is 40 miles. Searches do not prompt for a radius or distance unit. To persistently switch all subsequent runs to kilometers:

```bash
python -m marketplace_scraper config distance-unit km
```

Switch back with `python -m marketplace_scraper config distance-unit mi`.

Build a discovery plan before browsing:

```bash
python -m marketplace_scraper agent plan \
  --query "32GB DDR5" \
  --target-price 200 \
  --max-price 250
```

Review the printed plan and its saved JSON. To allow up to six adaptively selected steps in visible Chromium:

```bash
python -m marketplace_scraper agent browse data/plans/<agent-plan>.json --max-steps 6
```

The runner observes broad results, inspects ambiguous candidate details, deduplicates listings across queries, measures marginal promising yield, and chooses the next query based on plan priority and prior yield. It stops when it has enough confirmed priced candidates, yield is exhausted, or the step budget is reached. Detail observations are reused for up to 24 hours from `data/agent_detail_cache.json` so repeat runs do not reopen the same products unnecessarily. Marketplace owner-only controls are used to exclude the authenticated user's own listings after first detection. Use `--headless` only when a visible browser is unnecessary. It never sends messages.

An adaptive agent can keep one browser session open and choose each action after reviewing the last observation:

```bash
python -m marketplace_scraper agent control
```

Available commands are `search <query>`, `observe [limit]`, `scroll`, `open <listing-number>`, `back`, `status`, `help`, and `quit`.

Seller message drafts from a `shop` run are placed in an offline review queue:

```bash
python -m marketplace_scraper agent review data/reviews/<outreach-review>.json
python -m marketplace_scraper agent approve <queue.json> facebook:<item-id> --confirm
python -m marketplace_scraper agent reject <queue.json> facebook:<item-id> --note "Not pursuing"
```

These commands only update the local queue. They do not send messages.

```bash
python -m marketplace_scraper shop \
  --query "32GB DDR5" \
  --city Atlanta \
  --target-price 200 \
  --max-price 250 \
  --home-zip 30308 \
  --max-distance 30 \
  --min-profit 25 \
  --min-margin 10 \
  --payment-method cash \
  --payment-method "Venmo at pickup" \
  --pickup-details "I can meet near Midtown this evening or Saturday morning" \
  --max-results 30
```

Important options:

- `--home-zip` defaults to `30308`.
- `--target-price` may not exceed `--max-price`.
- `--search-max-price` is an optional Facebook collection filter. Omit it for normal sourcing so the current comparable pool is not capped by your buying ceiling.
- `--radius` overrides the 40-mile default and is interpreted in the persistently configured unit.
- `--max-distance` is a post-scrape approximate distance limit in that same configured unit.
- Repeat `--payment-method` to give the seller alternatives.
- `--enrich-limit` controls how many shortlisted detail pages are inspected for seller name, condition, age, and availability. The default is 10.
- `--current-only` disables Facebook’s suggested-sort comparison pool.
- `--no-live-geocoding` uses only local/cached coordinates.
- Messages are written as drafts and require review; the tool never sends them.

## Marketplace listing-copy templates

`listing edit-draft` updates only the title and/or description you explicitly
provide, then saves once. Existing photos and all unspecified fields remain in
place. Use `--template` to render conservative copy from the imported
evidence-first templates in `templates/listings/`; use `--template-value
KEY=VALUE` for known condition, specification, verification, and included-item
facts. The renderer intentionally leaves unknown claims out.

```bash
python -m marketplace_scraper listing edit-draft --match "GAMEMAX RGB-850" \
  --template psu \
  --template-value "condition=Used - Good" \
  --template-value "included_items=PSU and original retail box shown in photos." \
  --apply
```

## 4. Read the outputs

`shop` and completed adaptive-agent runs print their ranked result set in the terminal, including decision, asking price, suggested offer, suggested flip price, approximate distance, reason, listing URL, and any seller-message draft. Together these workflows create the relevant artifacts below:

- `data/agent_runs/<timestamp>...json`: adaptive browser actions, observations, detail verification, reasoning memory, query yields, and stop decision for agent runs.
- `data/snapshots/<timestamp>...json`: authoritative snapshot and full diagnostic record.
- `data/clear_output/<timestamp>...csv`: exactly `Title`, `Listing URL`, and `Price`.
- `data/recommendations/<timestamp>...csv`: decision, approximate distance, suggested offer, suggested flip ask, gross spread, evidence, and message draft.
- `data/latest-comps.json`: stable cross-repository exchange artifact.
- `data/reviews/<timestamp>...json`: offline seller-message approval queue.

Recommendation decisions:

- `buy`: meets configured gross profit and margin using fresh evidence.
- `consider`: evidence exists, but the spread is below one of the configured thresholds.
- `needs_live_pricing`: evidence is stale, insufficient, or not specification-compatible.
- `pass`: exceeds a ceiling/distance rule, lacks a numeric price, is sold/pending, or otherwise fails eligibility.

The suggested flip value is an estimate based on current active asking prices. It is not a completed-sale comp or guaranteed resale price.

## 5. Live-price safety for RAM and storage

RAM and SSD/NVMe prices are treated as volatile:

- Evidence expires after 24 hours.
- At least three compatible current listings are required.
- RAM pools distinguish generation, total capacity, form factor, ECC status, module layout, and speed when present.
- Storage pools distinguish capacity, NVMe/SATA/HDD interface, form factor, PCIe generation, and accessory-only listings when present.
- Outliers are trimmed before the current asking-price median is calculated.
- No hard-coded or LLM-remembered market price is used.

When evidence is insufficient, the JSON records why and leaves the flip price empty.

## 6. Seller message rules

Drafts include the item, suggested offer when eligible, approved payment methods, pickup availability, and a request for the seller’s preferred public meetup arrangement.

The generator:

- uses the seller’s first name only when detail extraction finds it;
- falls back to “Hi there” instead of fabricating a name;
- never mentions resale, expected profit, fake urgency, or pressure;
- does not include a price offer for `needs_live_pricing` or `pass` decisions;
- always marks the draft for user review.

## 7. Raw scrape and diagnostics

Use `scrape` when you want collection without purchase recommendations:

```bash
python -m marketplace_scraper scrape \
  --city Atlanta \
  --radius 25 \
  --query "RTX 3060" \
  --max-price 300 \
  --max-results 20 \
  --analysis \
  --visible
```

`--analysis` compares current and suggested modes and prints raw-node, parsed, accepted, fallback, and rejection counts.

## 8. Snapshot statistics

```bash
python -m marketplace_scraper stats data/snapshots/<snapshot>.json
```

Optional JSON output:

```bash
python -m marketplace_scraper stats data/snapshots/<snapshot>.json \
  --write-json data/snapshots/<snapshot>.summary.json
```

Statistics cover current snapshot asking prices only: total/priced count, minimum, maximum, mean, and median. Sold-history analytics are not currently available.

## 9. pc-resale-inventory integration

Marketplace-Shopper and `pc-resale-inventory` remain independent. Configure the inventory repository to read:

```text
MARKETPLACE_SHOPPER_DIR=/home/aceaid/Marketplace-Shopper
MARKETPLACE_SHOPPER_COMPS_PATH=/home/aceaid/Marketplace-Shopper/data/latest-comps.json
```

The inventory system should use the artifact as current sourcing evidence while retaining its own historical sales, cost basis, and accounting. A candidate must not become inventory automatically; record/import it only after an explicit purchase decision.
