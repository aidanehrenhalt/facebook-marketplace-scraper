"""Conservative Marketplace listing copy built from the resale templates.

The source templates were established in ``pc-resale-inventory``.  This
module deliberately keeps their structure (overview, condition, verification,
specs, and included items), while refusing to invent test results or package
contents.  Marketplace copy is therefore useful on its first form fill and
safe to revise with real inspection notes later.
"""

from __future__ import annotations

from collections.abc import Mapping


TEMPLATE_NAMES = (
    "general",
    "gpu",
    "cpu",
    "cpu-cooler",
    "motherboard",
    "psu",
    "ram",
    "storage",
)


class ListingCopyError(ValueError):
    """Raised when a requested template cannot be rendered safely."""


def _text(values: Mapping[str, str], key: str) -> str | None:
    value = values.get(key)
    return str(value).strip() if value is not None and str(value).strip() else None


def _label(template: str) -> str:
    return {
        "gpu": "graphics card",
        "cpu": "processor",
        "cpu-cooler": "CPU cooler",
        "motherboard": "motherboard",
        "psu": "power supply",
        "ram": "memory kit",
        "storage": "storage drive",
    }.get(template, "PC component")


def render_marketplace_description(template: str, values: Mapping[str, str]) -> str:
    """Render an evidence-first Marketplace description.

    ``display_name`` (or ``title``) is required.  Every other value is
    optional, and omitted rather than guessed.  Supported common values are
    ``condition``, ``condition_notes``, ``verification``, ``included_items``,
    ``specs`` (a newline-delimited bullet list), ``location``, and
    ``payment_note``.  ``overview`` can replace the otherwise plain opening.
    """
    normalized = template.strip().casefold()
    if normalized not in TEMPLATE_NAMES:
        raise ListingCopyError(
            f"Unknown listing template {template!r}. Choose one of: {', '.join(TEMPLATE_NAMES)}."
        )
    display_name = _text(values, "display_name") or _text(values, "title")
    if not display_name:
        raise ListingCopyError("A template description needs display_name (or a listing title).")

    overview = _text(values, "overview") or f"{display_name} ({_label(normalized)})."
    lines = [overview]

    condition = _text(values, "condition")
    condition_notes = _text(values, "condition_notes")
    if condition or condition_notes:
        lines.extend(["", "CONDITION"])
        if condition:
            lines.append(f"Condition: {condition}.")
        if condition_notes:
            lines.append(condition_notes)

    verification = _text(values, "verification")
    if verification:
        lines.extend(["", "VERIFICATION", verification])

    specs = _text(values, "specs")
    if specs:
        lines.extend(["", "SPECS"])
        lines.extend(_bullet_lines(specs))

    included = _text(values, "included_items")
    if included:
        lines.extend(["", "WHAT'S INCLUDED", included])

    location = _text(values, "location") or "Atlanta"
    payment = _text(values, "payment_note") or "Cash or an agreed electronic payment is welcome at pickup."
    lines.extend(
        [
            "",
            "LOCAL PICKUP",
            f"Local pickup in {location}. {payment} Buyer is welcome to inspect the item and included accessories before purchase.",
            "Please message me with any questions or a preferred meetup time.",
        ]
    )
    return "\n".join(lines)


def _bullet_lines(value: str) -> list[str]:
    lines: list[str] = []
    for raw_line in value.splitlines():
        cleaned = raw_line.strip().lstrip("-• ").strip()
        if cleaned:
            lines.append(f"- {cleaned}")
    return lines
