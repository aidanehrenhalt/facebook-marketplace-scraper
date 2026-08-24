from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .matcher import parse_product_query
from .shopper import extract_product_specs
from .utils import ensure_directory, sanitize_filename_component


DEFAULT_PLAN_DIR = Path("data/plans")
MAX_PLAN_QUERIES = 20
MAX_CANDIDATES_PER_STEP = 20

RAM_PRODUCT_FAMILIES = (
    "Corsair Vengeance",
    "Kingston Fury",
    "G.Skill Trident Z5",
    "G.Skill Ripjaws S5",
    "TeamGroup T-Force",
    "Crucial Pro",
)

STORAGE_PRODUCT_FAMILIES = (
    "Samsung NVMe",
    "WD Black NVMe",
    "Crucial NVMe",
    "Solidigm NVMe",
    "SK hynix NVMe",
    "Kingston NVMe",
)


@dataclass(frozen=True)
class ShoppingIntent:
    raw_request: str
    category: str
    required_specs: dict[str, Any]
    target_price_dollars: float | None = None
    maximum_price_dollars: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SearchStep:
    query: str
    purpose: str
    priority: int
    candidate_budget: int = 8
    inspect_ambiguous_details: bool = True

    def __post_init__(self) -> None:
        if not self.query.strip():
            raise ValueError("Search-step query must not be blank.")
        if not self.purpose.strip():
            raise ValueError("Search-step purpose must not be blank.")
        if self.priority <= 0:
            raise ValueError("Search-step priority must be greater than zero.")
        if not 1 <= self.candidate_budget <= MAX_CANDIDATES_PER_STEP:
            raise ValueError(
                f"Candidate budget must be between 1 and {MAX_CANDIDATES_PER_STEP}."
            )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SearchPlan:
    schema_version: str
    generated_at: str
    intent: ShoppingIntent
    steps: tuple[SearchStep, ...]
    acceptance_rules: tuple[str, ...]
    stop_conditions: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["intent"] = self.intent.to_dict()
        payload["steps"] = [step.to_dict() for step in self.steps]
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SearchPlan":
        intent = ShoppingIntent(**payload["intent"])
        steps = tuple(SearchStep(**step) for step in payload.get("steps", []))
        return cls(
            schema_version=str(payload.get("schema_version", "1.0")),
            generated_at=str(payload["generated_at"]),
            intent=intent,
            steps=steps,
            acceptance_rules=tuple(payload.get("acceptance_rules", [])),
            stop_conditions=tuple(payload.get("stop_conditions", [])),
        )


def build_search_plan(
    request: str,
    *,
    target_price_dollars: float | None = None,
    maximum_price_dollars: float | None = None,
    max_queries: int = 12,
) -> SearchPlan:
    if not 1 <= max_queries <= MAX_PLAN_QUERIES:
        raise ValueError(f"Maximum plan queries must be between 1 and {MAX_PLAN_QUERIES}.")
    query = parse_product_query(request)
    specs = extract_product_specs(request, query.category)
    required_specs = {key: value for key, value in specs.items() if value is not None}
    intent = ShoppingIntent(
        raw_request=request,
        category=query.category,
        required_specs=required_specs,
        target_price_dollars=target_price_dollars,
        maximum_price_dollars=maximum_price_dollars,
    )

    planned_queries = _planned_queries(intent)
    steps = tuple(
        SearchStep(query=value, purpose=purpose, priority=index + 1)
        for index, (value, purpose) in enumerate(planned_queries[:max_queries])
    )
    return SearchPlan(
        schema_version="1.0",
        generated_at=datetime.now(timezone.utc).isoformat(),
        intent=intent,
        steps=steps,
        acceptance_rules=_acceptance_rules(intent),
        stop_conditions=(
            "Stop when the plan action/query budget is exhausted.",
            "Stop and request manual intervention on login, checkpoint, or challenge screens.",
            "Stop expanding once enough specification-confirmed candidates and fresh price comparables exist.",
            "Never send a seller message without explicit user review.",
        ),
    )


def _planned_queries(intent: ShoppingIntent) -> list[tuple[str, str]]:
    specs = intent.required_specs
    if intent.category == "ram":
        generation = str(specs.get("generation") or "DDR5").upper()
        capacity = specs.get("capacity_gb")
        broad = [
            (f"{generation} RAM", "broad category discovery"),
            (f"{generation} memory", "seller vocabulary variation"),
            (f"{generation} kit", "kit listings that omit capacity from the title"),
            (f"desktop {generation}", "desktop-memory variation"),
        ]
        capacity_queries: list[tuple[str, str]] = []
        if isinstance(capacity, int):
            capacity_queries.extend(
                [
                    (f"{capacity}GB {generation}", "explicit total-capacity variation"),
                    (f"2x{capacity // 2}GB {generation}", "common two-module layout"),
                ]
            )
        brands = [
            (f"{family} {generation}", "known product-family discovery")
            for family in RAM_PRODUCT_FAMILIES
        ]
        return _dedupe_queries(broad + capacity_queries + brands + [(intent.raw_request, "original request")])

    if intent.category == "storage":
        capacity = specs.get("capacity_gb")
        interface = str(specs.get("interface") or "NVMe").upper()
        capacity_label = f"{capacity // 1000}TB" if isinstance(capacity, int) and capacity >= 1000 else ""
        broad = [
            (f"{interface} SSD", "broad category discovery"),
            (f"M.2 {interface}", "form-factor vocabulary variation"),
            (f"{capacity_label} SSD".strip(), "capacity-first seller vocabulary"),
        ]
        brands = [
            (f"{capacity_label} {family}".strip(), "known product-family discovery")
            for family in STORAGE_PRODUCT_FAMILIES
        ]
        return _dedupe_queries(broad + brands + [(intent.raw_request, "original request")])

    return _dedupe_queries(
        [
            (intent.raw_request, "original request"),
            (" ".join(query for query in intent.raw_request.split()[:-1]), "broader request variation"),
        ]
    )


def _acceptance_rules(intent: ShoppingIntent) -> tuple[str, ...]:
    common = (
        "Discovery is broad; do not require the search phrase to appear verbatim in the title.",
        "Treat missing title specifications as unknown and inspect the listing detail before rejecting.",
        "Reject explicit specification conflicts, accessories, complete systems, sold items, and shipping-only listings.",
        "Confirm volatile RAM/storage specifications from current listing content before using a price as a comparable.",
    )
    if intent.category == "ram":
        return common + (
            "Accept brand/family-only DDR5 titles for detail inspection.",
            "Require the requested DDR generation and total capacity before making a purchase recommendation.",
        )
    if intent.category == "storage":
        return common + (
            "Accept model-family titles for detail inspection when capacity or interface is omitted.",
            "Require the requested capacity and storage interface before making a purchase recommendation.",
        )
    return common


def _dedupe_queries(values: list[tuple[str, str]]) -> list[tuple[str, str]]:
    deduped: list[tuple[str, str]] = []
    seen: set[str] = set()
    for query, purpose in values:
        cleaned = " ".join(query.split())
        key = cleaned.lower()
        if not cleaned or key in seen:
            continue
        seen.add(key)
        deduped.append((cleaned, purpose))
    return deduped


def format_search_plan(plan: SearchPlan) -> str:
    intent = plan.intent
    specs = ", ".join(f"{key}={value}" for key, value in intent.required_specs.items()) or "none inferred"
    lines = [
        "Marketplace-Shopper agent plan (no browser actions)",
        f"Intent: {intent.raw_request}",
        f"Category: {intent.category} | Required specs: {specs}",
        f"Target: {_money(intent.target_price_dollars)} | Ceiling: {_money(intent.maximum_price_dollars)}",
        "",
        "Discovery steps:",
    ]
    for step in plan.steps:
        lines.append(f"  {step.priority}. {step.query} — {step.purpose} (observe up to {step.candidate_budget})")
    lines.extend(["", "Acceptance rules:"])
    lines.extend(f"  - {rule}" for rule in plan.acceptance_rules)
    lines.extend(["", "Stop conditions:"])
    lines.extend(f"  - {condition}" for condition in plan.stop_conditions)
    return "\n".join(lines)


def write_search_plan(plan: SearchPlan, output_dir: Path | str = DEFAULT_PLAN_DIR) -> Path:
    directory = ensure_directory(Path(output_dir))
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    name = sanitize_filename_component(plan.intent.raw_request)
    path = directory / f"{timestamp}_{name}_agent-plan.json"
    with path.open("w", encoding="utf-8") as handle:
        json.dump(plan.to_dict(), handle, indent=2)
        handle.write("\n")
    return path


def read_search_plan(path: Path | str) -> SearchPlan:
    with Path(path).open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("Search plan must contain a JSON object.")
    return SearchPlan.from_dict(payload)


def _money(value: float | None) -> str:
    return f"${value:,.0f}" if value is not None else "not set"
