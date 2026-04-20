from __future__ import annotations

import re
from dataclasses import dataclass

FAMILY_TOKENS = {"rtx", "gtx", "rx", "arc"}
SUFFIX_TOKENS = {"ti", "super", "xt"}
STOP_WORDS = {
    "geforce",
    "graphics",
    "graphic",
    "card",
    "gpu",
    "desktop",
    "computer",
    "pc",
    "with",
    "for",
    "and",
    "the",
    "edition",
}

MODEL_TOKEN_RE = re.compile(r"^\d{3,5}$")


@dataclass
class ProductQuery:
    raw: str
    normalized: str
    tokens: list[str]
    families: list[str]
    model_numbers: list[str]
    suffixes: list[str]
    generic_terms: list[str]

    def to_dict(self) -> dict[str, list[str] | str]:
        return {
            "raw": self.raw,
            "normalized": self.normalized,
            "tokens": self.tokens,
            "families": self.families,
            "model_numbers": self.model_numbers,
            "suffixes": self.suffixes,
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

    def to_dict(self) -> dict[str, object]:
        return {
            "match_type": self.match_type,
            "score": self.score,
            "reasons": self.reasons,
            "missing_terms": self.missing_terms,
            "matched_terms": self.matched_terms,
            "hard_reject": self.hard_reject,
        }


def normalize_matching_text(value: str) -> str:
    normalized = value.lower()
    normalized = normalized.replace("&", " and ")
    normalized = re.sub(r"(?i)\b(rtx|gtx|rx|arc)\s*[-_/]?\s*(\d{3,5})(ti|super|xt)?\b", r"\1 \2 \3", normalized)
    normalized = re.sub(r"(?i)\b(\d{3,5})(ti|super|xt)\b", r"\1 \2", normalized)
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def tokenize_matching_text(value: str) -> list[str]:
    normalized = normalize_matching_text(value)
    if not normalized:
        return []
    return normalized.split()


def parse_product_query(value: str) -> ProductQuery:
    tokens = tokenize_matching_text(value)
    families = [token for token in tokens if token in FAMILY_TOKENS]
    model_numbers = [token for token in tokens if MODEL_TOKEN_RE.match(token)]
    suffixes = [token for token in tokens if token in SUFFIX_TOKENS]
    generic_terms = [
        token
        for token in tokens
        if token not in FAMILY_TOKENS and token not in SUFFIX_TOKENS and not MODEL_TOKEN_RE.match(token) and token not in STOP_WORDS
    ]
    return ProductQuery(
        raw=value,
        normalized=normalize_matching_text(value),
        tokens=tokens,
        families=families,
        model_numbers=model_numbers,
        suffixes=suffixes,
        generic_terms=generic_terms,
    )


def evaluate_product_match(query: ProductQuery, candidate_title: str) -> MatchEvaluation:
    title_parts = parse_product_query(candidate_title)
    title_token_set = set(title_parts.tokens)
    reasons: list[str] = []
    missing_terms: list[str] = []
    matched_terms: list[str] = []
    score = 0
    hard_reject = False

    if query.normalized and query.normalized in title_parts.normalized:
        reasons.append("exact_normalized_phrase")
        score += 25

    shared_families = [token for token in query.families if token in title_token_set]
    if shared_families:
        matched_terms.extend(shared_families)
        reasons.append("family_match")
        score += 20
    elif query.families:
        missing_terms.extend(query.families)
        reasons.append("family_missing")

    shared_models = [token for token in query.model_numbers if token in title_token_set]
    if shared_models:
        matched_terms.extend(shared_models)
        reasons.append("model_match")
        score += 60
    elif query.model_numbers:
        missing_terms.extend(query.model_numbers)
        reasons.append("model_missing")
        title_models = [token for token in title_parts.model_numbers if token not in query.model_numbers]
        if title_models:
            reasons.append(f"model_mismatch:{','.join(title_models)}")
            hard_reject = True

    shared_suffixes = [token for token in query.suffixes if token in title_token_set]
    if query.suffixes:
        if shared_suffixes:
            matched_terms.extend(shared_suffixes)
            reasons.append("suffix_match")
            score += 10 * len(shared_suffixes)
        else:
            missing_terms.extend(query.suffixes)
            reasons.append("suffix_missing")
            score -= 10

    shared_generic = [token for token in query.generic_terms if token in title_token_set]
    if shared_generic:
        matched_terms.extend(shared_generic)
        reasons.append("generic_term_match")
        score += 8 * len(shared_generic)

    missing_generic = [token for token in query.generic_terms if token not in title_token_set]
    missing_terms.extend(missing_generic)
    if missing_generic:
        reasons.append("generic_term_missing")

    if hard_reject:
        return MatchEvaluation("reject", min(score, 0), reasons, unique_preserve_order(missing_terms), unique_preserve_order(matched_terms), True)

    if query.model_numbers:
        if shared_models and (not query.families or shared_families) and not missing_generic and all(suffix in title_token_set for suffix in query.suffixes):
            return MatchEvaluation("strong", score, reasons, unique_preserve_order(missing_terms), unique_preserve_order(matched_terms), False)
        if shared_models and (shared_families or not query.families):
            reasons.append("fallback_model_match")
            return MatchEvaluation("fallback", score, reasons, unique_preserve_order(missing_terms), unique_preserve_order(matched_terms), False)
        return MatchEvaluation("reject", score, reasons, unique_preserve_order(missing_terms), unique_preserve_order(matched_terms), False)

    query_terms = [token for token in query.tokens if token not in STOP_WORDS]
    shared_terms = [token for token in query_terms if token in title_token_set]
    if query_terms and len(shared_terms) == len(query_terms):
        reasons.append("all_terms_match")
        return MatchEvaluation("strong", score + 10, reasons, unique_preserve_order(missing_terms), unique_preserve_order(matched_terms), False)
    if len(shared_terms) >= max(1, len(query_terms) // 2):
        reasons.append("partial_terms_match")
        return MatchEvaluation("fallback", score, reasons, unique_preserve_order(missing_terms), unique_preserve_order(matched_terms), False)
    return MatchEvaluation("reject", score, reasons, unique_preserve_order(missing_terms), unique_preserve_order(matched_terms), False)


def unique_preserve_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            result.append(value)
            seen.add(value)
    return result
