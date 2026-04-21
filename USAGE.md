# Facebook Marketplace Scraper Usage

## 1. Set up the Python environment

From the repo root:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

## 2. Create your local environment file

If you want email testing later:

```bash
cp .env.example .env
```

Fill in the Gmail values only if you plan to use `test_email.py`.

## 3. Log in to Facebook Marketplace once

This creates or refreshes the saved Playwright browser profile in `fb_profile/`.

```bash
python -m marketplace_scraper login
```

What to do:
- A Chromium window opens.
- Log in to Facebook manually if prompted.
- Wait until the command confirms that the Marketplace session was saved.

If Facebook logs you out later, rerun this command.

## 4. Run a test scrape

Example:

```bash
python -m marketplace_scraper scrape
```

You will be prompted one field at a time:
- `Product:`
- `City:`
- `Range:`
- `Range unit (mi/km):`
- `Max price (blank for no limit):`
- `Max results:`

Notes:
- `Product` accepts one query or a comma-separated list.
- `Range unit` can be `mi` or `km`. Internally the scraper converts everything to kilometers.
- `Max price` is in dollars when provided.
- You can still pass `--city`, `--query`, `--radius`, `--radius-unit`, `--max-price`, and `--max-results` explicitly. Missing fields will still be prompted.
- Add `--include-suggested` if you want to also pull suggested-sort results.
- Add `--analysis` to compare `current` and `suggested` runs and include match diagnostics for each listing.
- Add `--visible` if you want to watch the browser while scraping.

## 5. Find the JSON output

By default, snapshots are written to:

```text
data/snapshots/
```

The simplified clear-output files are written to:

```text
data/clear_output/
```

Each run creates one timestamped JSON file. The file includes:
- scrape metadata
- the query list
- normalized listing fields
- numeric price fields when parsing succeeds
- per-listing matching debug output, including normalized title/query parts, match type, score, and match reasons
- per-query run summaries for `current` and `suggested` source modes when those modes are used

Each run also creates one timestamped CSV file in `data/clear_output/` with just:
- `Title`
- `Listing URL`
- `Price`

Example analysis run:

```bash
python -m marketplace_scraper scrape \
  --city Atlanta \
  --radius 50 \
  --radius-unit mi \
  --query "RTX 3060" \
  --max-results 15 \
  --analysis \
  --visible
```

Use this when a query returns too few results or obviously wrong results. The terminal output will show raw node counts, accepted strong/fallback matches, and rejected counts for each source mode.

## 6. Compute price statistics from a snapshot

Example:

```bash
python -m marketplace_scraper stats data/snapshots/<snapshot-file>.json
```

Optional JSON summary output:

```bash
python -m marketplace_scraper stats data/snapshots/<snapshot-file>.json \
  --write-json data/snapshots/<snapshot-file>.summary.json
```

The stats command currently reports:
- total listings
- listings with numeric prices
- min price
- max price
- mean price
- median price

## 7. Optional legacy API workflow

The old HTTP endpoint still exists:

```bash
python app.py
```

Then call:

```text
GET /crawl_facebook_marketplace
```

The CLI is the primary workflow for this refactor. Use the API only if you still need the old integration path.

## 8. What to do when a scrape fails

If the scraper says the Facebook session expired:

```bash
python -m marketplace_scraper login
```

Then rerun your scrape command.

If a scrape returns poor results:
- rerun with `--visible` to inspect the Marketplace page
- try a narrower query
- lower `--max-price`
- compare current-only results vs `--include-suggested`

## 9. Known limitations

- The scraper depends on Facebook Marketplace page structure and may need parser updates if the DOM changes.
- Sold/comparable listing history is not implemented yet.
- The Streamlit GUI is still legacy code and is not the recommended operating path.
