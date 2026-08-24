"""Pure adaptive-search reasoning for Marketplace observation batches.

This module deliberately contains no browser, network, file, or clock access.
The browser layer supplies observations; this layer evaluates and remembers
them, measures marginal yield, chooses the next reviewed search-plan step, and
decides when further searching is no longer useful.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, replace
from typing import Any, Iterable
from urllib.parse import urlsplit, urlunsplit

from .search_strategy import SearchStep, ShoppingIntent
from .shopper import extract_product_specs


EVALUATION_CONFIRMED = "confirmed"
EVALUATION_NEEDS_DETAIL = "needs_detail"
EVALUATION_REJECT = "reject"

_MANDATORY_SPECS = {
    "ram": ("generation", "capacity_gb"),
    "storage": ("capacity_gb", "interface"),
}

_SYSTEM_PATTERNS = (
    re.compile(r"\bgaming\s+(?:pc|computer|desktop)\b", re.I),
    re.compile(r"\b(?:complete|full|custom|prebuilt)\s+(?:pc|computer|system)\b", re.I),
    re.compile(r"\bdesktop\s+computer\b", re.I),
    re.compile(r"\bworkstation\b", re.I),
    re.compile(r"\bmotherboard\b", re.I),
    re.compile(r"\blaptop\b", re.I),
)

_ACCESSORY_PATTERNS = {
    "ram": (
        re.compile(r"\b(?:dummy|demo)\s+(?:ram|memory|dimm)\b", re.I),
        re.compile(r"\b(?:light|rgb)\s+enhancement\s+kit\b", re.I),
        re.compile(r"\b(?:ram|memory)\s+(?:cooler|fan|heat\s*spreader)\b", re.I),
    ),
    "storage": (
        re.compile(r"\b(?:ssd|nvme|m\.?2)?\s*enclosure\b", re.I),
        re.compile(r"\bheatsink\s+only\b", re.I),
        re.compile(r"\badapter\s+only\b", re.I),
        re.compile(r"\bm\.?2\s+(?:to\s+\w+\s+)?adapter\b", re.I),
        re.compile(r"\b(?:drive|ssd)\s+caddy\b", re.I),
        re.compile(r"\bcase\s+only\b", re.I),
    ),
}


@dataclass(frozen=True)
class CandidateObservation:
    """One listing as observed under one query, at tile or detail depth."""

    query: str
    listing_id: str | None = None
    listing_url: str | None = None
    title: str | None = None
    tile_text: tuple[str, ...] = ()
    detail_text: str | None = None
    price_amount: float | None = None
    availability: str | None = None
    observed_at: str | None = None

    def __post_init__(self) -> None:
        if not ((self.listing_id or "").strip() or (self.listing_url or "").strip()):
            raise ValueError("Candidate observation needs a listing_id or listing_url.")
        if not self.query.strip():
            raise ValueError("Candidate observation query must not be blank.")

    @property
    def key(self) -> str:
        identity = (self.listing_id or "").strip() or _item_id_from_url(self.listing_url or "")
        if identity:
            return f"id:{identity}"
        return f"url:{_normalize_listing_url(self.listing_url or '')}"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["tile_text"] = list(self.tile_text)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CandidateObservation":
        return cls(
            query=str(payload["query"]),
            listing_id=payload.get("listing_id"),
            listing_url=payload.get("listing_url"),
            title=payload.get("title"),
            tile_text=tuple(payload.get("tile_text", ())),
            detail_text=payload.get("detail_text"),
            price_amount=payload.get("price_amount"),
            availability=payload.get("availability"),
            observed_at=payload.get("observed_at"),
        )


@dataclass(frozen=True)
class CandidateEvaluation:
    listing_key: str
    category: str
    status: str
    observed_specs: dict[str, Any]
    missing_specs: tuple[str, ...] = ()
    conflicting_specs: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()

    @property
    def promising(self) -> bool:
        return self.status in {EVALUATION_CONFIRMED, EVALUATION_NEEDS_DETAIL}

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["promising"] = self.promising
        payload["missing_specs"] = list(self.missing_specs)
        payload["conflicting_specs"] = list(self.conflicting_specs)
        payload["reasons"] = list(self.reasons)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CandidateEvaluation":
        return cls(
            listing_key=str(payload["listing_key"]),
            category=str(payload["category"]),
            status=str(payload["status"]),
            observed_specs=dict(payload.get("observed_specs", {})),
            missing_specs=tuple(payload.get("missing_specs", ())),
            conflicting_specs=tuple(payload.get("conflicting_specs", ())),
            reasons=tuple(payload.get("reasons", ())),
        )


@dataclass(frozen=True)
class CandidateRecord:
    listing_key: str
    listing_id: str | None
    listing_url: str | None
    queries: tuple[str, ...]
    observations: tuple[CandidateObservation, ...]
    evaluation: CandidateEvaluation

    def to_dict(self) -> dict[str, Any]:
        return {
            "listing_key": self.listing_key,
            "listing_id": self.listing_id,
            "listing_url": self.listing_url,
            "queries": list(self.queries),
            "observations": [item.to_dict() for item in self.observations],
            "evaluation": self.evaluation.to_dict(),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CandidateRecord":
        return cls(
            listing_key=str(payload["listing_key"]),
            listing_id=payload.get("listing_id"),
            listing_url=payload.get("listing_url"),
            queries=tuple(payload.get("queries", ())),
            observations=tuple(
                CandidateObservation.from_dict(item)
                for item in payload.get("observations", ())
            ),
            evaluation=CandidateEvaluation.from_dict(payload["evaluation"]),
        )


@dataclass(frozen=True)
class QueryYield:
    query: str
    purpose: str | None
    priority: int | None
    total_observations: int
    marginal_unique_count: int
    duplicate_count: int
    marginal_promising_count: int
    confirmed_count: int
    needs_detail_count: int
    rejected_count: int

    @property
    def marginal_unique_yield(self) -> float:
        return _ratio(self.marginal_unique_count, self.total_observations)

    @property
    def marginal_promising_yield(self) -> float:
        return _ratio(self.marginal_promising_count, self.total_observations)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["marginal_unique_yield"] = self.marginal_unique_yield
        payload["marginal_promising_yield"] = self.marginal_promising_yield
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "QueryYield":
        fields = {
            key: payload.get(key)
            for key in (
                "query",
                "purpose",
                "priority",
                "total_observations",
                "marginal_unique_count",
                "duplicate_count",
                "marginal_promising_count",
                "confirmed_count",
                "needs_detail_count",
                "rejected_count",
            )
        }
        return cls(**fields)


@dataclass(frozen=True)
class ReasoningMemory:
    """Cross-query, de-duplicated observation state."""

    schema_version: str = "1.0"
    candidates: tuple[CandidateRecord, ...] = ()
    query_yields: tuple[QueryYield, ...] = ()
    completed_queries: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "query_yields": [item.to_dict() for item in self.query_yields],
            "completed_queries": list(self.completed_queries),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ReasoningMemory":
        return cls(
            schema_version=str(payload.get("schema_version", "1.0")),
            candidates=tuple(
                CandidateRecord.from_dict(item)
                for item in payload.get("candidates", ())
            ),
            query_yields=tuple(
                QueryYield.from_dict(item)
                for item in payload.get("query_yields", ())
            ),
            completed_queries=tuple(payload.get("completed_queries", ())),
        )


@dataclass(frozen=True)
class MemoryUpdate:
    memory: ReasoningMemory
    query_yield: QueryYield
    touched_listing_keys: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "memory": self.memory.to_dict(),
            "query_yield": self.query_yield.to_dict(),
            "touched_listing_keys": list(self.touched_listing_keys),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "MemoryUpdate":
        return cls(
            memory=ReasoningMemory.from_dict(payload["memory"]),
            query_yield=QueryYield.from_dict(payload["query_yield"]),
            touched_listing_keys=tuple(payload.get("touched_listing_keys", ())),
        )


@dataclass(frozen=True)
class SearchPolicy:
    minimum_confirmed_candidates: int = 3
    minimum_confirmed_comps: int = 3
    minimum_steps_before_yield_stop: int = 3
    exhausted_yield_window: int = 2
    minimum_promising_yield: float = 0.01
    maximum_steps: int | None = None

    def __post_init__(self) -> None:
        numeric = (
            self.minimum_confirmed_candidates,
            self.minimum_confirmed_comps,
            self.minimum_steps_before_yield_stop,
            self.exhausted_yield_window,
        )
        if any(value < 0 for value in numeric):
            raise ValueError("Search-policy counts must not be negative.")
        if self.exhausted_yield_window <= 0:
            raise ValueError("Yield exhaustion window must be greater than zero.")
        if not 0 <= self.minimum_promising_yield <= 1:
            raise ValueError("Minimum promising yield must be between zero and one.")
        if self.maximum_steps is not None and self.maximum_steps <= 0:
            raise ValueError("Maximum steps must be greater than zero when set.")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SearchPolicy":
        return cls(**payload)


@dataclass(frozen=True)
class StopDecision:
    should_stop: bool
    reason: str
    confirmed_candidates: int
    confirmed_comps: int
    completed_steps: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "StopDecision":
        return cls(**payload)


@dataclass(frozen=True)
class StepSelection:
    step: SearchStep | None
    score: float | None
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step.to_dict() if self.step is not None else None,
            "score": self.score,
            "reasons": list(self.reasons),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "StepSelection":
        step_payload = payload.get("step")
        step = SearchStep(**step_payload) if isinstance(step_payload, dict) else None
        return cls(
            step=step,
            score=payload.get("score"),
            reasons=tuple(payload.get("reasons", ())),
        )


def evaluate_candidate(
    intent: ShoppingIntent,
    observation: CandidateObservation,
) -> CandidateEvaluation:
    """Evaluate one candidate without using the search query as evidence."""

    return _evaluate_observations(intent, (observation,))


def record_search_step(
    memory: ReasoningMemory,
    intent: ShoppingIntent,
    step: SearchStep,
    observations: Iterable[CandidateObservation],
) -> MemoryUpdate:
    """Return new de-duplicated memory plus this step's marginal yield."""

    if _query_key(step.query) in {_query_key(query) for query in memory.completed_queries}:
        raise ValueError(f"Search step {step.query!r} has already been recorded.")

    batch = tuple(observations)
    for observation in batch:
        if _query_key(observation.query) != _query_key(step.query):
            raise ValueError(
                f"Observation query {observation.query!r} does not match step {step.query!r}."
            )

    records = {candidate.listing_key: candidate for candidate in memory.candidates}
    globally_new: set[str] = set()
    touched: list[str] = []
    for observation in batch:
        key = observation.key
        if key not in touched:
            touched.append(key)
        existing = records.get(key)
        if existing is None:
            globally_new.add(key)
            combined = (observation,)
            records[key] = CandidateRecord(
                listing_key=key,
                listing_id=observation.listing_id,
                listing_url=observation.listing_url,
                queries=(step.query,),
                observations=combined,
                evaluation=_evaluate_observations(intent, combined),
            )
            continue

        combined = existing.observations + (observation,)
        queries = _append_unique(existing.queries, step.query, key=_query_key)
        records[key] = replace(
            existing,
            listing_id=existing.listing_id or observation.listing_id,
            listing_url=existing.listing_url or observation.listing_url,
            queries=queries,
            observations=combined,
            evaluation=_evaluate_observations(intent, combined),
        )

    touched_records = [records[key] for key in touched]
    marginal_promising = sum(
        1 for record in touched_records
        if record.listing_key in globally_new and record.evaluation.promising
    )
    query_yield = QueryYield(
        query=step.query,
        purpose=step.purpose,
        priority=step.priority,
        total_observations=len(batch),
        marginal_unique_count=len(globally_new),
        duplicate_count=len(batch) - len(globally_new),
        marginal_promising_count=marginal_promising,
        confirmed_count=sum(
            record.evaluation.status == EVALUATION_CONFIRMED
            for record in touched_records
        ),
        needs_detail_count=sum(
            record.evaluation.status == EVALUATION_NEEDS_DETAIL
            for record in touched_records
        ),
        rejected_count=sum(
            record.evaluation.status == EVALUATION_REJECT
            for record in touched_records
        ),
    )
    new_memory = ReasoningMemory(
        schema_version=memory.schema_version,
        candidates=tuple(sorted(records.values(), key=lambda item: item.listing_key)),
        query_yields=memory.query_yields + (query_yield,),
        completed_queries=memory.completed_queries + (step.query,),
    )
    return MemoryUpdate(new_memory, query_yield, tuple(touched))


def select_next_search_step(
    steps: Iterable[SearchStep],
    memory: ReasoningMemory,
) -> StepSelection:
    """Choose an unattempted step using plan priority and search diversity."""

    completed = {_query_key(query) for query in memory.completed_queries}
    candidates = [step for step in steps if _query_key(step.query) not in completed]
    if not candidates:
        return StepSelection(None, None, ("plan_exhausted",))

    attempted_queries = tuple(memory.completed_queries)
    attempted_purposes = {
        item.purpose for item in memory.query_yields if item.purpose is not None
    }
    latest_purpose = memory.query_yields[-1].purpose if memory.query_yields else None
    purpose_yields: dict[str, list[float]] = {}
    for item in memory.query_yields:
        if item.purpose:
            purpose_yields.setdefault(item.purpose, []).append(item.marginal_promising_yield)

    ranked: list[tuple[float, int, str, SearchStep, tuple[str, ...]]] = []
    for step in candidates:
        score = 40.0 - min(step.priority, 40)
        reasons = [f"plan_priority={step.priority}"]
        if step.purpose not in attempted_purposes:
            score += 7.0
            reasons.append("new_purpose")
        elif step.purpose == latest_purpose:
            score -= 4.0
            reasons.append("repeat_purpose_penalty")

        novelty = _query_novelty(step.query, attempted_queries)
        score += novelty * 6.0
        reasons.append(f"query_novelty={novelty:.2f}")

        prior = purpose_yields.get(step.purpose, ())
        if prior:
            mean_yield = sum(prior) / len(prior)
            if mean_yield == 0:
                score -= 5.0
                reasons.append("unproductive_purpose_penalty")
            else:
                score += mean_yield * 5.0
                reasons.append(f"productive_purpose={mean_yield:.2f}")
        ranked.append((score, -step.priority, step.query.lower(), step, tuple(reasons)))

    score, _, _, step, reasons = max(ranked, key=lambda item: item[:3])
    return StepSelection(step, round(score, 3), reasons)


def decide_stop(
    memory: ReasoningMemory,
    steps: Iterable[SearchStep],
    policy: SearchPolicy | None = None,
) -> StopDecision:
    """Stop on sufficient confirmed evidence, exhausted yield, or plan limits."""

    active_policy = policy or SearchPolicy()
    confirmed = [
        item for item in memory.candidates
        if item.evaluation.status == EVALUATION_CONFIRMED
    ]
    confirmed_comps = sum(_record_has_price(item) for item in confirmed)
    completed = len(memory.query_yields)

    if (
        len(confirmed) >= active_policy.minimum_confirmed_candidates
        and confirmed_comps >= active_policy.minimum_confirmed_comps
    ):
        reason = "enough_confirmed_candidates_and_comps"
        stop = True
    elif active_policy.maximum_steps is not None and completed >= active_policy.maximum_steps:
        reason = "maximum_steps_reached"
        stop = True
    elif _yield_is_exhausted(memory.query_yields, active_policy):
        reason = "marginal_promising_yield_exhausted"
        stop = True
    else:
        remaining = select_next_search_step(steps, memory).step
        stop = remaining is None
        reason = "plan_exhausted" if stop else "continue"

    return StopDecision(
        should_stop=stop,
        reason=reason,
        confirmed_candidates=len(confirmed),
        confirmed_comps=confirmed_comps,
        completed_steps=completed,
    )


def _evaluate_observations(
    intent: ShoppingIntent,
    observations: tuple[CandidateObservation, ...],
) -> CandidateEvaluation:
    if not observations:
        raise ValueError("At least one observation is required for evaluation.")
    category = intent.category.lower()
    evidence = "\n".join(_observation_text(item) for item in observations)
    key = observations[0].key

    unavailable = {
        (item.availability or "").strip().lower()
        for item in observations
        if (item.availability or "").strip().lower() in {"sold", "pending", "unavailable"}
    }
    if unavailable:
        return CandidateEvaluation(
            key,
            category,
            EVALUATION_REJECT,
            {},
            reasons=(f"listing_{sorted(unavailable)[0]}",),
        )

    # System classification is a title-level decision. Descriptions of RAM and
    # storage components commonly say they are "for a gaming PC"; treating that
    # usage copy as the advertised product rejects valid component listings.
    title_evidence = "\n".join(
        (item.title or "").strip() for item in observations if (item.title or "").strip()
    )
    if _is_explicit_system(title_evidence, category):
        return CandidateEvaluation(
            key, category, EVALUATION_REJECT, {}, reasons=("explicit_complete_system",)
        )
    if _is_explicit_accessory(evidence, category):
        return CandidateEvaluation(
            key, category, EVALUATION_REJECT, {}, reasons=("explicit_accessory",)
        )

    specs = extract_product_specs(evidence, category)
    per_observation_specs = [
        extract_product_specs(_observation_text(item), category)
        for item in observations
    ]
    conflicts: list[str] = []
    missing: list[str] = []
    for field, expected in intent.required_specs.items():
        explicit_values = {
            item.get(field)
            for item in per_observation_specs
            if not _unknown_spec(field, item.get(field), expected)
        }
        if not explicit_values:
            missing.append(field)
        elif any(actual != expected for actual in explicit_values):
            conflicts.append(field)

    if category in _MANDATORY_SPECS:
        for field in _MANDATORY_SPECS[category]:
            if _unknown_spec(field, specs.get(field), intent.required_specs.get(field)):
                missing.append(field)

    missing_tuple = tuple(sorted(set(missing)))
    conflict_tuple = tuple(sorted(set(conflicts)))
    if conflict_tuple:
        return CandidateEvaluation(
            key,
            category,
            EVALUATION_REJECT,
            specs,
            missing_specs=missing_tuple,
            conflicting_specs=conflict_tuple,
            reasons=("explicit_spec_conflict",),
        )
    if category in _MANDATORY_SPECS and not any(
        (observation.detail_text or "").strip() for observation in observations
    ):
        return CandidateEvaluation(
            key,
            category,
            EVALUATION_NEEDS_DETAIL,
            specs,
            missing_specs=missing_tuple,
            reasons=("listing_detail_verification_required", "inspect_listing_detail"),
        )
    if missing_tuple:
        return CandidateEvaluation(
            key,
            category,
            EVALUATION_NEEDS_DETAIL,
            specs,
            missing_specs=missing_tuple,
            reasons=("required_specs_missing", "inspect_listing_detail"),
        )
    return CandidateEvaluation(
        key,
        category,
        EVALUATION_CONFIRMED,
        specs,
        reasons=("required_specs_confirmed",),
    )


def _observation_text(observation: CandidateObservation) -> str:
    return " ".join(
        value
        for value in (
            observation.title or "",
            " ".join(observation.tile_text),
            observation.detail_text or "",
        )
        if value
    )


def _is_explicit_system(text: str, category: str) -> bool:
    lowered = text.lower()
    for pattern in _SYSTEM_PATTERNS:
        hit = pattern.search(text)
        if not hit:
            continue
        token = hit.group(0).lower()
        # "Laptop RAM/memory/SODIMM" names a component, not a laptop system.
        if token == "laptop" and category == "ram" and re.search(
            r"\b(?:ram|memory|dimm|sodimm|so-dimm|kit)\b", lowered
        ):
            continue
        return True
    return False


def _is_explicit_accessory(text: str, category: str) -> bool:
    if category == "storage":
        specs = extract_product_specs(text, category)
        if specs.get("accessory_only"):
            return True
    return any(pattern.search(text) for pattern in _ACCESSORY_PATTERNS.get(category, ()))


def _unknown_spec(field: str, actual: Any, expected: Any) -> bool:
    if actual is None:
        return True
    if field == "interface" and actual == "ssd-unknown" and expected not in (None, "ssd-unknown"):
        return True
    return False


def _yield_is_exhausted(yields: tuple[QueryYield, ...], policy: SearchPolicy) -> bool:
    if len(yields) < max(
        policy.minimum_steps_before_yield_stop,
        policy.exhausted_yield_window,
    ):
        return False
    window = yields[-policy.exhausted_yield_window :]
    return all(
        item.marginal_promising_yield < policy.minimum_promising_yield
        for item in window
    )


def _record_has_price(record: CandidateRecord) -> bool:
    return any(
        isinstance(item.price_amount, (int, float)) and item.price_amount > 0
        for item in record.observations
    )


def _normalize_listing_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), "", ""))


def _item_id_from_url(value: str) -> str | None:
    match = re.search(r"/marketplace/item/([^/?#]+)", value)
    return match.group(1) if match else None


def _query_key(value: str) -> str:
    return " ".join(value.lower().split())


def _query_novelty(query: str, prior_queries: tuple[str, ...]) -> float:
    if not prior_queries:
        return 1.0
    tokens = set(_query_key(query).split())
    if not tokens:
        return 0.0
    similarities = []
    for prior in prior_queries:
        prior_tokens = set(_query_key(prior).split())
        union = tokens | prior_tokens
        similarities.append(len(tokens & prior_tokens) / len(union) if union else 1.0)
    return 1.0 - max(similarities)


def _append_unique(values: tuple[str, ...], value: str, *, key) -> tuple[str, ...]:
    existing = {key(item) for item in values}
    return values if key(value) in existing else values + (value,)


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0
