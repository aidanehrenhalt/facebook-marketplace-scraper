# Facebook Marketplace Listing Draft Process

Reference for any agent creating or updating Marketplace listings using copy
from `pc-resale-inventory/docs/listing-templates/`. Read this before touching
the browser — it encodes the failure modes we already hit so you don't rediscover
them by trial and error.

## Golden rules

1. **Never publish.** The only acceptable completion controls are
   **"Save draft"** (new create form) and **"Update"** (edit form of a live
   listing). Never click "Next", "Post", "List", or anything that publishes.
2. **Descriptions come from the shared templates** in
   `pc-resale-inventory/docs/listing-templates/` (`general.md` is the base,
   `psu.md` / `gpu.md` / etc. are category fills). Use the renderer in
   `marketplace_scraper/listing_copy.py` via `--template <name>` — do not
   invent test results, rail voltages, or package contents. If there is no
   bench evidence, omit the VERIFICATION section entirely.
3. **Never include serial numbers / asset tags** in public copy.
4. **No off-platform payment or contact info** in the body (policy violation).

## Which flow am I in?

Check `https://www.facebook.com/marketplace/you/selling` first and see what
status the item has. This determines everything else:

| Item state | Where its edit form lives | Save control | Command |
|---|---|---|---|
| **Draft** (not yet published) | Selling > Drafts, or `/marketplace/edit/?listing_id=<id>` | **"Save draft"** | `listing inspect-draft` / `listing edit-draft --apply` |
| **Active/live listing** | Same edit URL by id | Form shows **"Next" → then "Update"** on step 2 | No dedicated CLI yet — see "Live-listing edits" below |
| **Brand-new item** | `/marketplace/create/item/` | **"Save draft"** (bottom of form) | `draft --apply` |

Key trap: an existing draft that got **published** no longer appears under the
DRAFT filter, so `edit-draft --match "<title>"` reports "no visible draft
matched". That is the signal you're dealing with a live listing, not a missing
session.

## Creating a new draft (title + description only)

```bash
cd ~/Marketplace-Shopper
.venv/bin/python -m marketplace_scraper draft \
  --title "<listing title>" \
  --template psu \
  --template-value 'overview=...' \
  --template-value 'condition=Used - Good' \
  --template-value $'specs=Brand: X\nModel: Y' \
  --output-dir data/drafts --apply
```

- Preview first by omitting `--apply`; nothing touches Facebook until it's passed.
- `--apply` now fills the form and clicks **Save draft** directly
  (`MarketplaceDraftBrowser.save_new_draft()`). It does not advance through
  "Next", which is the path toward publishing.
- Price/category/details are optional; photos are always added manually later.
- Artifact JSONs land in `data/drafts/` (`*_preview.json`, `*_filled.json`,
  `*_saved.json`) — check these to confirm what was sent.

## Editing an existing DRAFT

```bash
.venv/bin/python -m marketplace_scraper listing inspect-draft --match "<unique title text>"
.venv/bin/python -m marketplace_scraper listing edit-draft --match "<unique title text>" \
  --template psu --template-value ... --apply
```

- `--match` must be unique visible text of the draft card.
- `edit-draft` uses `save_existing_draft()`, which clicks only "Save draft".
- The drafts list loads progressively; `open_existing_draft()` now polls up to
  ~30s for the match to appear. If it still says "no visible draft matched",
  verify on the Selling page whether the item is actually still a draft.

## Live-listing edits (no dedicated CLI)

For an Active listing, use the edit URL by listing id and follow the two-step
form — this is the one flow without a wrapped CLI command, so drive it through
a short Playwright script using `MarketplaceDraftBrowser`:

1. `goto("https://www.facebook.com/marketplace/edit/?listing_id=<id>")`, wait
   ~8s, confirm `_find_field("title")` finds the form.
2. Fill via `browser.fill_primary_copy(title=..., description=...)`.
3. Click **"Next"** (this is required here — the live-edit form has no Save
   button on step 1), wait ~5s.
4. On the delivery step click **"Update"**, wait ~6s. Success looks like:
   URL returns to `/marketplace/you/selling` and body text mentions "updated".

Never click Update on a form whose fields you didn't fill yourself.

## Environment notes

- Always run through the project venv: `.venv/bin/python -m marketplace_scraper`
  (system python3 lacks playwright).
- Session lives in `fb_profile/`. If you hit `SessionExpiredError`, stop and
  ask the human to run `.venv/bin/python -m marketplace_scraper login` — never
  attempt credential entry.
- Debug screenshots: `/tmp/marketplace-shopper-existing-draft.png` and
  `/tmp/marketplace-shopper-option-picker.png`.

## Category selection

The create-form category picker is a **flat list** — Facebook does not offer
Electronics → Computers, Laptops & Tablets → Computer Components on the
Marketplace create form (verified 2026-08-23; the closest computer leaf is
"Electronics & computers", with no subcategories). `MARKETPLACE_CATEGORY_MAP`
in `draft_listing.py` therefore maps every PC-hardware template type to
"Electronics & computers". Anything unrecognized falls back to
"Miscellaneous" and is reported as "human may correct" in the skipped fields.

The picker widget needs a JS-dispatched click on the Category label's parent
when a normal Playwright click is intercepted — handled inside
`choose_marketplace_category()`; don't reimplement it per-script.

## Known pitfalls (hit in practice 2026-08-23)

- A fixed 2.5s wait after loading the drafts list raced Facebook's React mount
  and reported real drafts as missing. Fixed by polling; don't reintroduce
  fixed sleeps under ~5s on Facebook pages.
- "Save draft" only exists on the create form and draft-edit form. The
  live-listing editor routes through Next → Update instead. Choosing based on
  which buttons are actually present (inspect `get_by_role("button")` labels)
  beats guessing.
- Publishing happens silently if you click through the full Next chain of the
  create form. That's why `save_new_draft()` refuses anything but "Save draft".
