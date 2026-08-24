from __future__ import annotations

import re
from dataclasses import dataclass

from .matching_profiles import CategoryProfile, get_profile, infer_profile_from_tokens


@dataclass
class ProductQuery:
    raw: str
    normalized: str
    tokens: list[str]
    category: str
    category_source: str
    series_tokens: list[str]
    identifier_tokens: list[str]
    modifier_tokens: list[str]
    generic_terms: list[str]

    def to_dict(self) -> dict[str, list[str] | str]:
        return {
            "raw": self.raw,
            "normalized": self.normalized,
            "tokens": self.tokens,
            "category": self.category,
            "category_source": self.category_source,
            "series_tokens": self.series_tokens,
            "identifier_tokens": self.identifier_tokens,
            "modifier_tokens": self.modifier_tokens,
            "generic_terms": self.generic_terms,
        }


@dataclass
class MatchEvaluation:
    match_type: str
    score: int
    reasons: list[str]
    missing_terms: list[str]
    matched_terms: list[str]
    hard_reject: bool
    score_breakdown: dict[str, int]

    def to_dict(self) -> dict[str, object]:
        return {
            "match_type": self.match_type,
            "score": self.score,
            "reasons": self.reasons,
            "missing_terms": self.missing_terms,
            "matched_terms": self.matched_terms,
            "hard_reject": self.hard_reject,
            "score_breakdown": self.score_breakdown,
        }


def normalize_matching_text(value: str, profile: CategoryProfile | None = None) -> str:
    active_profile = profile or get_profile("generic")
    normalized = value.lower()
    normalized = normalized.replace("&", " and ")
    # Normalize common kit notation (2x16GB -> 32GB) so a total-capacity
    # intent can match Marketplace titles that only state module layout.
    normalized = re.sub(
        r"(?i)\b(\d{1,2})\s*[x×]\s*(\d{1,4})\s*(gb|tb)\b",
        lambda match: f"{int(match.group(1)) * int(match.group(2))} {match.group(3).lower()}",
        normalized,
    )

    for pattern, replacement in active_profile.normalization_patterns:
        normalized = pattern.sub(replacement, normalized)

    # Split letter/number boundaries so fused product codes can still be inferred.
    normalized = re.sub(r"(?<=[a-z])(?=\d)", " ", normalized)
    normalized = re.sub(r"(?<=\d)(?=[a-z])", " ", normalized)
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def tokenize_matching_text(value: str, profile: CategoryProfile | None = None) -> list[str]:
    normalized = normalize_matching_text(value, profile=profile)
    if not normalized:
        return []
    return normalized.split()


def parse_product_query(value: str, category: str | None = None) -> ProductQuery:
    if category is not None:
        profile = get_profile(category)
        category_source = "explicit"
        tokens = tokenize_matching_text(value, profile=profile)
    else:
        generic_profile = get_profile("generic")
        generic_tokens = tokenize_matching_text(value, profile=generic_profile)
        profile = infer_profile_from_tokens(generic_tokens)
        category_source = "inferred"
        tokens = generic_tokens if profile.name == "generic" else tokenize_matching_text(value, profile=profile)

    normalized = normalize_matching_text(value, profile=profile)
    identifier_tokens = find_identifier_tokens(tokens, profile)
    series_tokens = [token for token in tokens if token in profile.series_tokens]
    modifier_tokens = [token for token in tokens if token in profile.modifier_tokens]
    generic_terms = [
        token
        for token in tokens
        if token not in profile.series_tokens
        and token not in profile.modifier_tokens
        and token not in identifier_tokens
        and token not in profile.stop_words
    ]
    return ProductQuery(
        raw=value,
        normalized=normalized,
        tokens=tokens,
        category=profile.name,
        category_source=category_source,
        series_tokens=series_tokens,
        identifier_tokens=identifier_tokens,
        modifier_tokens=modifier_tokens,
        generic_terms=generic_terms,
    )


def evaluate_product_match(query: ProductQuery, candidate_title: str) -> MatchEvaluation:
    profile = get_profile(query.category)
    title_parts = parse_product_query(candidate_title, category=profile.name)
    title_token_set = set(title_parts.tokens)
    title_alias_tokens = [token for token in title_parts.tokens if token in profile.aliases]
    reasons: list[str] = []
    missing_terms: list[str] = []
    matched_terms: list[str] = []
    score = 0
    hard_reject = False
    score_breakdown: dict[str, int] = {}

    if profile.name == "console":
        accessory_tokens = {"controller", "headset", "stand", "heatsink", "ssd", "skin", "cover", "case"}
        console_tokens = {"console", "digital", "disc", "slim", "pro"}
        if title_token_set & accessory_tokens and not title_token_set & console_tokens:
            reasons.append("console_accessory_without_console")
            return MatchEvaluation(
                "reject",
                0,
                reasons,
                [],
                [],
                True,
                score_breakdown,
            )
    if profile.name in {"ram", "storage"}:
        system_tokens = {"motherboard", "laptop", "desktop", "computer", "workstation"}
        # A component query must not price a whole system or motherboard just
        # because its title mentions installed DDR5/NVMe capacity.
        if title_token_set & system_tokens or ("gaming" in title_token_set and "pc" in title_token_set):
            reasons.append(f"{profile.name}_component_inside_system")
            return MatchEvaluation(
                "reject",
                0,
                reasons,
                [],
                [],
                True,
                score_breakdown,
            )

    def add_score(label: str, amount: int) -> None:
        nonlocal score
        score += amount
        score_breakdown[label] = score_breakdown.get(label, 0) + amount

    if query.normalized and query.normalized in title_parts.normalized:
        reasons.append("exact_normalized_phrase")
        add_score("exact_phrase", profile.scoring_weights["exact_phrase"])

    shared_series = [token for token in query.series_tokens if token in title_token_set]
    if shared_series:
        matched_terms.extend(shared_series)
        reasons.append("series_match")
        add_score("series_match", profile.scoring_weights["series_match"])
    elif query.series_tokens:
        missing_terms.extend(query.series_tokens)
        reasons.append("series_missing")

    shared_identifiers = [token for token in query.identifier_tokens if token in title_token_set]
    if shared_identifiers:
        matched_terms.extend(shared_identifiers)
        reasons.append("identifier_match")
        add_score("identifier_match", profile.scoring_weights["identifier_match"])
    elif query.identifier_tokens:
        missing_terms.extend(query.identifier_tokens)
        reasons.append("identifier_missing")
        title_identifiers = [token for token in title_parts.identifier_tokens if token not in query.identifier_tokens]
        if profile.name == "gpu" and title_identifiers:
            reasons.append(f"identifier_mismatch:{','.join(title_identifiers)}")
            hard_reject = True

    shared_modifiers = [token for token in query.modifier_tokens if token in title_token_set]
    if query.modifier_tokens:
        if shared_modifiers:
            matched_terms.extend(shared_modifiers)
            reasons.append("modifier_match")
            add_score("modifier_match", profile.scoring_weights["modifier_match"] * len(shared_modifiers))
        else:
            missing_terms.extend(query.modifier_tokens)
            reasons.append("modifier_missing")
            add_score("modifier_missing_penalty", profile.scoring_weights["modifier_missing_penalty"])

    shared_generic = [token for token in query.generic_terms if token in title_token_set]
    if shared_generic:
        matched_terms.extend(shared_generic)
        reasons.append("generic_term_match")
        add_score("generic_term_match", profile.scoring_weights["generic_term_match"] * len(shared_generic))

    missing_generic = [token for token in query.generic_terms if token not in title_token_set]
    missing_terms.extend(missing_generic)
    if missing_generic:
        reasons.append("generic_term_missing")

    if hard_reject:
        return MatchEvaluation(
            "reject",
            min(score, 0),
            reasons,
            unique_preserve_order(missing_terms),
            unique_preserve_order(matched_terms),
            True,
            score_breakdown,
        )

    if query.identifier_tokens:
        if profile.name in {"ram", "storage", "console"}:
            missing_identifiers = [token for token in query.identifier_tokens if token not in title_token_set]
            if missing_identifiers:
                reasons.append("required_identifier_missing")
                missing_terms.extend(missing_identifiers)
                return MatchEvaluation(
                    "reject",
                    score,
                    reasons,
                    unique_preserve_order(missing_terms),
                    unique_preserve_order(matched_terms),
                    True,
                    score_breakdown,
                )
        all_modifiers_present = all(modifier in title_token_set for modifier in query.modifier_tokens)
        if shared_identifiers and (not query.series_tokens or shared_series) and not missing_generic and all_modifiers_present:
            return MatchEvaluation(
                "strong",
                score,
                reasons,
                unique_preserve_order(missing_terms),
                unique_preserve_order(matched_terms),
                False,
                score_breakdown,
            )
        if profile.name == "gpu" and shared_identifiers and not shared_series:
            has_gpu_context = bool(
                title_alias_tokens
                or title_parts.modifier_tokens
                or title_parts.series_tokens
            )
            if has_gpu_context:
                if query.series_tokens and title_parts.series_tokens:
                    reasons.append(
                        f"series_typo:{','.join(query.series_tokens)}->{','.join(title_parts.series_tokens)}"
                    )
                reasons.append("fallback_identifier_context_match")
                return MatchEvaluation(
                    "fallback",
                    score,
                    reasons,
                    unique_preserve_order(missing_terms),
                    unique_preserve_order(matched_terms),
                    False,
                    score_breakdown,
                )
        if shared_identifiers and (shared_series or not query.series_tokens):
            reasons.append("fallback_identifier_match")
            return MatchEvaluation(
                "fallback",
                score,
                reasons,
                unique_preserve_order(missing_terms),
                unique_preserve_order(matched_terms),
                False,
                score_breakdown,
            )
        return MatchEvaluation(
            "reject",
            score,
            reasons,
            unique_preserve_order(missing_terms),
            unique_preserve_order(matched_terms),
            False,
            score_breakdown,
        )

    query_terms = [token for token in query.tokens if token not in profile.stop_words]
    shared_terms = [token for token in query_terms if token in title_token_set]
    if query_terms and len(shared_terms) == len(query_terms):
        reasons.append("all_terms_match")
        add_score("all_terms_bonus", profile.scoring_weights["all_terms_bonus"])
        return MatchEvaluation(
            "strong",
            score,
            reasons,
            unique_preserve_order(missing_terms),
            unique_preserve_order(matched_terms),
            False,
            score_breakdown,
        )
    if len(shared_terms) >= max(1, len(query_terms) // 2):
        reasons.append("partial_terms_match")
        return MatchEvaluation(
            "fallback",
            score,
            reasons,
            unique_preserve_order(missing_terms),
            unique_preserve_order(matched_terms),
            False,
            score_breakdown,
        )
    return MatchEvaluation(
        "reject",
        score,
        reasons,
        unique_preserve_order(missing_terms),
        unique_preserve_order(matched_terms),
        False,
        score_breakdown,
    )


def find_identifier_tokens(tokens: list[str], profile: CategoryProfile) -> list[str]:
    identifier_tokens: list[str] = []
    for token in tokens:
        if any(pattern.match(token) for pattern in profile.identifier_patterns):
            identifier_tokens.append(token)
    return identifier_tokens


def unique_preserve_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            result.append(value)
            seen.add(value)
    return result
