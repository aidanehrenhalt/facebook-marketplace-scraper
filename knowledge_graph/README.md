# Marketplace Listing Pipeline — Knowledge Graph (Human Guide)

This is the readable companion to `knowledge_graph/graph.json` — the
machine-readable decision graph agents follow. Both describe the same
pipeline; if they ever disagree, fix both in the same edit.

## Why a graph?

Listing an item used to require judgment at every step: which browser page to
open, which template fits, what to do when evidence is missing. This pipeline
moves all of that into a fixed graph so a small model can execute it by simply:

1. Starting at the **entry node** and following `next` pointers.
2. Doing exactly what **PROCEDURE** nodes say (commands, clicks, fills).
3. At **DECISION** nodes, applying the node's `resolve_rule`. If the rule gives
   no clear answer and the situation matches `halt_if`, the agent stops and asks
   you the node's `question` with the available options.

You only get pinged at genuine decision points. Everything else — opening
Chromium, navigating to Drafts vs. Create New Listing, choosing "Save draft"
vs. "Next → Update" — is mechanical and encoded in the graph.

## The flow at a glance

```
intake ──> classify_scope ──(individual)──> lookup_template ──> apply_evidence_rules
                │                                                  │
                └──(bundle)──> bundle_compose ─────────────────────┘
                                                                   │
                                                                   v
                                                          render_description
                                                                   │
                                                           route_target
                        ┌──────────────────┬──────────────────────┘
                        v                  v                      v
                 flow_new_draft     flow_existing_draft      flow_live_edit
                        └──────────────────┴──────────────────────┘
                                           v
                                    verify_result ──> done
```

## What each stage does

| Stage | Type | What happens | When you're asked |
|---|---|---|---|
| intake | procedure | Collect item facts from you or the inventory DB. Nothing is invented. | rarely |
| classify_scope | decision | Single item vs. bundle. | ambiguous grouping ("GPU and maybe the cooler too?") |
| bundle_compose | procedure | Renders per-component SPECS, one combined CONDITION. | never |
| lookup_template | decision | Picks gpu/cpu/psu/storage/ram/motherboard/cpu-cooler/general template. | item type genuinely unclear |
| apply_evidence_rules | decision | VERIFICATION section only if recorded bench evidence exists. Sealed items skip it. | you claim testing but no readings are on file |
| render_description | procedure | Renders copy via `listing_copy.py`, sanity-checks title length, serials, payment info. | missing price |
| route_target | decision | New draft vs. existing draft vs. live listing — determined by checking Selling page status. | two listings match |
| flow_* | procedure | Execute the correct Marketplace flow (Save draft / Save draft / Next→Update). | session expired |
| verify_result | procedure | Re-open and confirm sections, price, images unchanged. Reports to you. | always (report) |

## Hard rules baked into every path

- Never publish. Publishing stays your manual action.
- Descriptions come only from the pc-resale-inventory templates.
- No serial numbers, no off-platform payment info in public copy.
- Facebook login problems stop the run — you handle credentials, always.

## Extending

To add a new category or decision, add/modify the node in `graph.json`
(keep `type`, `question`/`agent_instructions`, `next` pointers intact), then
update the table above. Small agents need: unambiguous `resolve_rule` text,
concrete `halt_if` conditions, and commands that work verbatim.

## LangGraph runtime

`langgraph` (v1.2.x) is installed in the project venv as the execution layer:
`graph.json` stays the source of truth, and the planned runner
(`pipeline` CLI) compiles it into a LangGraph state machine — DECISION nodes'
unresolved branches become `interrupt()` halts (the run pauses, asks you,
resumes on your answer), and checkpointer state makes runs resumable. The
smoke-tested pattern lives in git history of this section if needed; nothing
else in the repo depends on LangGraph yet.
