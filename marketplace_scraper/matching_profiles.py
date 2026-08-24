from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class CategoryProfile:
    name: str
    aliases: frozenset[str]
    stop_words: frozenset[str]
    series_tokens: frozenset[str]
    modifier_tokens: frozenset[str]
    identifier_patterns: tuple[re.Pattern[str], ...]
    normalization_patterns: tuple[tuple[re.Pattern[str], str], ...]
    scoring_weights: Mapping[str, int]


GENERIC_STOP_WORDS = frozenset(
    {
        "with",
        "for",
        "and",
        "the",
        "edition",
    }
)


MATCHING_PROFILES: dict[str, CategoryProfile] = {
    "generic": CategoryProfile(
        name="generic",
        aliases=frozenset(),
        stop_words=GENERIC_STOP_WORDS,
        series_tokens=frozenset(),
        modifier_tokens=frozenset(),
        identifier_patterns=(),
        normalization_patterns=(),
        scoring_weights={
            "exact_phrase": 25,
            "series_match": 20,
            "identifier_match": 60,
            "modifier_match": 10,
            "modifier_missing_penalty": -10,
            "generic_term_match": 8,
            "all_terms_bonus": 10,
        },
    ),
    "gpu": CategoryProfile(
        name="gpu",
        aliases=frozenset(
            {
                "gpu",
                "graphics",
                "graphic",
                "card",
                "geforce",
                "radeon",
                "nvidia",
                "amd",
                "intel",
            }
        ),
        stop_words=GENERIC_STOP_WORDS
        | frozenset(
            {
                "geforce",
                "graphics",
                "graphic",
                "card",
                "gpu",
                "desktop",
                "computer",
                "pc",
            }
        ),
        series_tokens=frozenset({"rtx", "gtx", "rx", "arc"}),
        modifier_tokens=frozenset({"ti", "super", "xt"}),
        identifier_patterns=(re.compile(r"^\d{3,5}$"),),
        normalization_patterns=(
            (
                re.compile(r"(?i)\b(rtx|gtx|rx|arc)\s*[-_/]?\s*(\d{3,5})(ti|super|xt)?\b"),
                r"\1 \2 \3",
            ),
            (
                re.compile(r"(?i)\b(\d{3,5})(ti|super|xt)\b"),
                r"\1 \2",
            ),
        ),
        scoring_weights={
            "exact_phrase": 25,
            "series_match": 20,
            "identifier_match": 60,
            "modifier_match": 10,
            "modifier_missing_penalty": -10,
            "generic_term_match": 8,
            "all_terms_bonus": 10,
        },
    ),
    "ram": CategoryProfile(
        name="ram",
        aliases=frozenset({"ram", "memory", "dimm", "sodimm", "gb", "mhz"}),
        stop_words=GENERIC_STOP_WORDS
        | frozenset({"ram", "memory", "kit", "desktop", "laptop", "mhz", "gb"}),
        series_tokens=frozenset({"ddr"}),
        modifier_tokens=frozenset({"ecc", "sodimm", "rgb"}),
        identifier_patterns=(re.compile(r"^\d{1,5}$"),),
        normalization_patterns=(),
        scoring_weights={
            "exact_phrase": 25,
            "series_match": 20,
            "identifier_match": 30,
            "modifier_match": 10,
            "modifier_missing_penalty": -10,
            "generic_term_match": 8,
            "all_terms_bonus": 10,
        },
    ),
    "storage": CategoryProfile(
        name="storage",
        aliases=frozenset({"nvme", "ssd", "storage", "drive", "tb", "gb", "m2"}),
        stop_words=GENERIC_STOP_WORDS
        | frozenset({"storage", "drive", "solid", "state", "gb", "tb"}),
        series_tokens=frozenset({"nvme", "ssd", "sata", "hdd", "pcie", "gen"}),
        modifier_tokens=frozenset({"m2", "heatsink"}),
        identifier_patterns=(re.compile(r"^\d{1,5}$"),),
        normalization_patterns=(
            (re.compile(r"(?i)\bm\s*[.]?\s*2\b"), "m2"),
            (re.compile(r"(?i)\bpcie\s*[-_/]?\s*(\d)\b"), r"pcie \1"),
            (re.compile(r"(?i)\bgen\s*[-_/]?\s*(\d)\b"), r"gen \1"),
        ),
        scoring_weights={
            "exact_phrase": 25,
            "series_match": 20,
            "identifier_match": 30,
            "modifier_match": 10,
            "modifier_missing_penalty": -10,
            "generic_term_match": 8,
            "all_terms_bonus": 10,
        },
    ),
    "console": CategoryProfile(
        name="console",
        aliases=frozenset({"playstation", "ps", "xbox", "console", "sony", "microsoft"}),
        stop_words=GENERIC_STOP_WORDS | frozenset({"sony", "microsoft", "console"}),
        series_tokens=frozenset({"ps", "xbox"}),
        modifier_tokens=frozenset({"digital", "disc", "slim", "pro"}),
        identifier_patterns=(re.compile(r"^\d{1,4}$"),),
        normalization_patterns=(
            (re.compile(r"(?i)\bplaystation\b"), "ps"),
            (re.compile(r"(?i)\bps\s*[-_/]?\s*(\d)\b"), r"ps \1"),
        ),
        scoring_weights={
            "exact_phrase": 25,
            "series_match": 20,
            "identifier_match": 40,
            "modifier_match": 10,
            "modifier_missing_penalty": -10,
            "generic_term_match": 8,
            "all_terms_bonus": 10,
        },
    ),
}


def get_profile(name: str | None) -> CategoryProfile:
    if not name:
        return MATCHING_PROFILES["generic"]
    profile = MATCHING_PROFILES.get(name.lower())
    if profile is None:
        raise ValueError(f"Unknown matching profile: {name}")
    return profile


def infer_profile_from_tokens(tokens: list[str]) -> CategoryProfile:
    token_set = set(tokens)
    best_profile = MATCHING_PROFILES["generic"]
    best_score = 0

    for name, profile in MATCHING_PROFILES.items():
        if name == "generic":
            continue
        series_matches = len(token_set & profile.series_tokens)
        alias_matches = len(token_set & profile.aliases)
        modifier_matches = len(token_set & profile.modifier_tokens)
        identifier_matches = sum(
            1
            for token in tokens
            if any(pattern.match(token) for pattern in profile.identifier_patterns)
        )
        score = (series_matches * 3) + (alias_matches * 2) + (modifier_matches * 2) + identifier_matches
        has_strong_signal = (
            series_matches > 0
            or alias_matches > 0
            or (identifier_matches > 0 and modifier_matches > 0)
        )
        if has_strong_signal and score > best_score:
            best_profile = profile
            best_score = score

    return best_profile
