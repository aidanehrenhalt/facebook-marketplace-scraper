# Shopping agent design

## Why title-query matching is insufficient

Marketplace sellers use incomplete and inconsistent titles. A request for `32GB DDR5` may appear as “Vengeance RGB kit,” “Kingston Fury Beast,” “T-Force memory,” or a module-layout notation such as `2x16`. Requiring the request text in every title loses valid inventory and overweights unrelated listings that happen to repeat the keywords.

Marketplace-Shopper therefore separates:

1. **Intent:** requirements and buying constraints, such as DDR5, 32GB total, a $200 target, and a $250 ceiling.
2. **Discovery:** broad category, vocabulary, layout, and product-family searches.
3. **Observation:** what the browser can currently see, retained without treating the query phrase as proof of relevance.
4. **Verification:** title, description, condition, availability, and seller-provided specifications from the detail page.
5. **Decision:** live comparable evidence, distance, offer, flip ask, and seller-message draft.

## Agent state machine

```text
understand intent
      |
      v
build reviewable plan ---> user edits/rejects plan
      |
      v
open visible Chromium ---> manual login/checkpoint required? ---> stop for user
      |
      v
run one bounded search step
      |
      v
observe visible tiles ---> deduplicate observations
      |
      v
inspect promising/ambiguous details
      |
      v
requirements confirmed? -- no conflict --> retain as candidate
      | conflict
      v
    reject
      |
      v
enough candidates/comps or budget exhausted? -- no --> adapt next query
      | yes
      v
rank, print, save, and draft messages for review
```

## Browser control policy

`MarketplaceAgentBrowser` is the browser boundary. It launches the existing persistent Playwright profile in visible mode by default and exposes a deliberately small action surface: open Marketplace, search through the visible search box, scroll, observe visible tiles, open a listing, and go back.

`python -m marketplace_scraper agent control` exposes that action surface through a persistent terminal protocol. An agent can observe a page, reason about the returned listings, choose one to open, return, and adapt the next query without restarting Chromium or blindly executing the rest of a static script.

Actions have short bounded pauses, typing delay, variable small scroll distances, an overall action budget, and an audit log. These controls reduce burst load and make runs understandable. They are not anti-detection measures: the project does not modify browser fingerprints, bypass CAPTCHAs, evade checkpoints, or continue when Facebook requests manual intervention.

## Query strategy for 32GB DDR5

The initial plan uses several kinds of search rather than one exact phrase:

- broad category: `DDR5 RAM`, `DDR5 memory`, `DDR5 kit`;
- seller vocabulary and layout: `desktop DDR5`, `32GB DDR5`, `2x16GB DDR5`;
- product families: Corsair Vengeance, Kingston Fury, G.Skill Trident Z5/Ripjaws S5, TeamGroup T-Force, and Crucial Pro.

A title that only says “Corsair Vengeance RGB kit” is retained for detail inspection. It is not a confirmed 32GB comparable until current listing content establishes DDR5 and 32GB total capacity.

## Evidence and safety boundaries

- Discovery results are hypotheses, not comparable sales.
- RAM and storage prices still require fresh, specification-compatible listing evidence.
- Active asking prices remain distinct from completed-sale prices.
- No LLM-memory price replaces live evidence.
- No seller message is sent automatically.
- Login, checkpoint, challenge, and CAPTCHA pages require the user.
- Query, candidate, and action budgets prevent unbounded collection.

## Implementation status

Implemented now:

- deterministic, reviewable intent-to-query plans;
- broad RAM/storage product-family expansion;
- visible-by-default persistent Chromium agent controls;
- paced typing/navigation/scrolling with a hard action budget;
- checkpoint/manual-intervention stops;
- broad visible-tile observations without exact-title filtering;
- a persistent command loop for agent-directed browser actions;
- structured detail inspection with safe return-to-results validation;
- specification-aware confirmed/needs-detail/reject reasoning;
- cross-query memory and discovery provenance;
- adaptive query selection using priority, diversity, and observed yield;
- stop decisions for enough confirmed priced candidates, exhausted yield, and bounded steps;
- an end-to-end adaptive browser/reasoning report artifact;
- offline, explicit seller-message approval/rejection queues with no send capability;
- plan and browser-observation JSON audit artifacts;
- dry plan review and bounded browse CLI commands.

Next implementation layer:

- learn new product-family aliases from repeatedly confirmed listings without weakening specification checks;
- verify and set Facebook's effective location/radius through the visible UI before searching;
- introduce a separately authorized sender only if a future workflow needs one; local approval alone must never imply send authorization.
