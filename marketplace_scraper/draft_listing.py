"""Safe, reviewable Facebook Marketplace create-item drafts.

The create-item flow deliberately stops after filling the form.  Facebook's
publish/post controls are not part of this module's selector set and are never
clicked.  This lets a person add photos, review the copy, and decide whether to
publish from the visible browser themselves.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .browser import (
    BrowserSession,
    DEFAULT_PROFILE_DIR,
    SessionExpiredError,
    has_authenticated_session,
    is_login_page,
)
from .utils import ensure_directory


CREATE_ITEM_URL = "https://www.facebook.com/marketplace/create/item/"
SELLING_DRAFTS_URL = "https://www.facebook.com/marketplace/you/selling?state=DRAFT"
DEFAULT_DRAFT_OUTPUT_DIR = Path("data/drafts")
DRAFT_SCHEMA_VERSION = "1.0"

# Marketplace's create-form category picker is a FLAT list (verified 2026-08-23):
# there is no Electronics -> Computers -> Computer Components hierarchy. Map our
# item/template types to the closest available leaf, else Miscellaneous (the
# human can correct details afterwards).
MARKETPLACE_CATEGORY_MAP: dict[str, str] = {
    "gpu": "Electronics & computers",
    "cpu": "Electronics & computers",
    "cpu-cooler": "Electronics & computers",
    "storage": "Electronics & computers",
    "ram": "Electronics & computers",
    "psu": "Electronics & computers",
    "motherboard": "Electronics & computers",
    "electronics": "Electronics & computers",
}
MARKETPLACE_CATEGORY_FALLBACK = "Miscellaneous"


class DraftListingError(RuntimeError):
    """Raised when the create-item form cannot be filled safely."""


@dataclass(frozen=True)
class DraftListingSpec:
    """The user-editable fields for a Marketplace item draft.

    ``price_dollars`` and ``images`` are intentionally optional.  Facebook can
    save a partially completed item, so a person can add those parts later.
    ``details`` contains optional item-specific fields such as Brand or Model.
    """

    title: str
    description: str = ""
    price_dollars: float | None = None
    category: str | None = None
    condition: str | None = None
    location: str | None = None
    details: tuple[tuple[str, str], ...] = ()
    images: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        title = self.title.strip()
        if not title:
            raise ValueError("Draft title is required.")
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "description", self.description.strip())
        if self.price_dollars is not None and self.price_dollars < 0:
            raise ValueError("Draft price cannot be negative.")
        if self.category is not None:
            object.__setattr__(self, "category", self.category.strip() or None)
        if self.condition is not None:
            object.__setattr__(self, "condition", self.condition.strip() or None)
        if self.location is not None:
            object.__setattr__(self, "location", self.location.strip() or None)

        normalized_details: list[tuple[str, str]] = []
        for key, value in self.details:
            key, value = str(key).strip(), str(value).strip()
            if key and value:
                normalized_details.append((key, value))
        object.__setattr__(self, "details", tuple(normalized_details))
        object.__setattr__(self, "images", tuple(str(path) for path in self.images if str(path).strip()))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "DraftListingSpec":
        if not isinstance(payload, dict):
            raise ValueError("Draft spec must be a JSON object.")
        raw_details = payload.get("details", {})
        if isinstance(raw_details, dict):
            details = tuple((str(key), str(value)) for key, value in raw_details.items())
        elif isinstance(raw_details, list):
            details = tuple((str(pair[0]), str(pair[1])) for pair in raw_details if isinstance(pair, (list, tuple)) and len(pair) == 2)
        else:
            raise ValueError("Draft details must be a JSON object or list of pairs.")
        raw_images = payload.get("images", ())
        if isinstance(raw_images, str):
            raw_images = (raw_images,)
        if not isinstance(raw_images, (list, tuple)):
            raise ValueError("Draft images must be a list of paths.")
        return cls(
            title=str(payload.get("title", "")),
            description=str(payload.get("description", "")),
            price_dollars=_optional_price(payload.get("price_dollars", payload.get("price"))),
            category=_optional_text(payload.get("category")),
            condition=_optional_text(payload.get("condition")),
            location=_optional_text(payload.get("location")),
            details=details,
            images=tuple(str(path) for path in raw_images),
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["details"] = {key: value for key, value in self.details}
        payload["images"] = list(self.images)
        return payload


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _optional_price(value: object) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        parsed = float(str(value).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Draft price must be a number or blank.") from exc
    if parsed < 0:
        raise ValueError("Draft price cannot be negative.")
    return parsed


def load_draft_spec(path: Path | str) -> DraftListingSpec:
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except OSError as exc:
        raise DraftListingError(f"Could not read draft spec {source}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise DraftListingError(f"Draft spec is not valid JSON: {source}: {exc}") from exc
    try:
        return DraftListingSpec.from_dict(payload)
    except (TypeError, ValueError) as exc:
        raise DraftListingError(f"Invalid draft spec {source}: {exc}") from exc


def write_draft_spec(spec: DraftListingSpec, path: Path | str) -> Path:
    destination = Path(path)
    ensure_directory(destination.parent)
    with destination.open("w", encoding="utf-8") as handle:
        json.dump({"schema_version": DRAFT_SCHEMA_VERSION, **spec.to_dict()}, handle, indent=2)
        handle.write("\n")
    return destination


def write_draft_artifact(
    spec: DraftListingSpec,
    *,
    output_dir: Path | str = DEFAULT_DRAFT_OUTPUT_DIR,
    status: str = "preview",
    fill_report: "DraftFillReport | None" = None,
) -> Path:
    """Write an offline audit artifact for preview or a browser fill attempt."""
    directory = ensure_directory(Path(output_dir))
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    stem = re.sub(r"[^a-z0-9]+", "-", spec.title.casefold()).strip("-")[:60] or "listing"
    suffix = "preview" if status == "preview" else "filled"
    path = directory / f"{timestamp}_{stem}_{suffix}.json"
    payload: dict[str, Any] = {
        "schema_version": DRAFT_SCHEMA_VERSION,
        "artifact_type": "facebook_marketplace_draft",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "spec": spec.to_dict(),
        "safety": {
            "publish_clicked": False,
            "images_uploaded": False,
            "human_review_required": True,
        },
    }
    if fill_report is not None:
        payload["fill_report"] = fill_report.to_dict()
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    return path


@dataclass(frozen=True)
class DraftFillReport:
    page_url: str
    filled_fields: tuple[str, ...] = ()
    skipped_fields: tuple[str, ...] = ()
    images_skipped: tuple[str, ...] = ()
    visible_controls: tuple[str, ...] = ()
    publish_clicked: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["filled_fields"] = list(self.filled_fields)
        payload["skipped_fields"] = list(self.skipped_fields)
        payload["images_skipped"] = list(self.images_skipped)
        payload["visible_controls"] = list(self.visible_controls)
        return payload


@dataclass(frozen=True)
class ExistingDraftSnapshot:
    match: str
    page_url: str
    title: str | None = None
    description: str | None = None
    price_text: str | None = None
    category_text: str | None = None
    condition_text: str | None = None
    image_preview_count: int = 0
    visible_controls: tuple[str, ...] = ()
    publish_clicked: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["visible_controls"] = list(self.visible_controls)
        return payload


# These selectors are intentionally limited to semantic labels and known
# create-item placeholders.  No broad ``button`` or text selectors are used,
# and the publish/post controls are never queried or clicked.
FIELD_SELECTORS: dict[str, tuple[str, ...]] = {
    "title": (
        'input[aria-label*="Title" i]',
        'input[placeholder*="Title" i]',
        'label:has-text("Title") input',
        'input[name*="title" i]',
    ),
    "description": (
        'textarea[aria-label*="Description" i]',
        'textarea[placeholder*="Description" i]',
        '[contenteditable="true"][aria-label*="Description" i]',
    ),
    "price": (
        'input[aria-label*="Price" i]',
        'input[placeholder*="Price" i]',
    ),
    "location": (
        'input[aria-label*="Location" i]',
        'input[placeholder*="Location" i]',
    ),
}


class MarketplaceDraftBrowser:
    """Fill a create-item form and stop before any publish action."""

    def __init__(self, profile_dir: Path | str = DEFAULT_PROFILE_DIR, *, headless: bool = False):
        self.profile_dir = Path(profile_dir)
        self.headless = headless
        self.session: BrowserSession | None = None
        self.page: Any = None

    def __enter__(self) -> "MarketplaceDraftBrowser":
        self.session = BrowserSession(self.profile_dir, headless=self.headless)
        self.session.__enter__()
        self.page = self.session.page()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.session is not None:
            self.session.__exit__(exc_type, exc, tb)
        self.session = None
        self.page = None

    def open_create_form(self) -> None:
        if self.page is None:
            raise DraftListingError("Browser session has not been started.")
        self.page.goto(CREATE_ITEM_URL, wait_until="domcontentloaded", timeout=30000)
        self.page.wait_for_timeout(2500)
        if not has_authenticated_session(self.page) or is_login_page(self.page):
            raise SessionExpiredError(
                "Facebook session is not authenticated. Run `python -m marketplace_scraper login` first."
            )
        # Marketplace's React form can appear after DOMContentLoaded. Wait for
        # its title control without clicking through any create/publish action.
        try:
            self.page.wait_for_selector(
                ", ".join(FIELD_SELECTORS["title"]),
                state="visible",
                timeout=10000,
            )
        except Exception:
            # fill_draft emits a bounded control inventory below, which is more
            # useful than treating this optional readiness wait as the failure.
            pass

    def open_existing_draft(self, match: str) -> ExistingDraftSnapshot:
        """Open one matching draft through Selling without touching publish."""
        query = " ".join(match.split())
        if not query:
            raise DraftListingError("Existing draft match text is required.")
        self.page.goto(SELLING_DRAFTS_URL, wait_until="domcontentloaded", timeout=30000)
        # Marketplace renders this list progressively; a fixed short wait races
        # the React mount and reports real drafts as missing. Poll until the
        # matched text appears or ~30s elapses.
        pattern = re.compile(re.escape(query), re.I)
        for _ in range(6):
            self.page.wait_for_timeout(5000)
            if not has_authenticated_session(self.page) or is_login_page(self.page):
                raise SessionExpiredError(
                    "Facebook session is not authenticated. Run `python -m marketplace_scraper login` first."
                )
            if self.page.get_by_text(pattern, exact=False).count():
                break
        match_locator = self.page.get_by_text(pattern, exact=False)
        chosen = None
        try:
            for index in range(match_locator.count()):
                candidate = match_locator.nth(index)
                if candidate.is_visible():
                    chosen = candidate
                    break
        except Exception as exc:
            raise DraftListingError(f"Could not inspect existing Marketplace drafts for {query!r}.") from exc
        if chosen is None:
            raise DraftListingError(f"No visible Marketplace draft matched {query!r}.")
        try:
            continue_control = self._card_continue_control(chosen)
            if continue_control is not None:
                continue_control.click(timeout=7000)
            else:
                chosen.click(timeout=7000)
            try:
                self.page.wait_for_selector(
                    ", ".join(FIELD_SELECTORS["title"]),
                    state="visible",
                    timeout=12000,
                )
            except Exception:
                self.page.wait_for_timeout(1000)
        except Exception as exc:
            raise DraftListingError(f"Could not open existing Marketplace draft {query!r}.") from exc

        if self._find_field("title") is None:
            edit_pattern = re.compile(r"\bedit(?: listing)?\b", re.I)
            edit_control = None
            for lookup in (
                lambda: self.page.get_by_role("button", name=edit_pattern),
                lambda: self.page.get_by_role("link", name=edit_pattern),
                lambda: self.page.get_by_text(edit_pattern, exact=False),
            ):
                try:
                    candidate = lookup()
                    if candidate.count() and candidate.first.is_visible():
                        edit_control = candidate.first
                        break
                except Exception:
                    continue
            if edit_control is not None:
                try:
                    edit_control.click(timeout=7000)
                    self.page.wait_for_timeout(1800)
                except Exception as exc:
                    raise DraftListingError(f"Could not enter edit mode for draft {query!r}.") from exc
        if self._find_field("title") is None:
            debug_path = Path("/tmp/marketplace-shopper-existing-draft.png")
            try:
                self.page.screenshot(path=str(debug_path), full_page=False)
                debug_note = f" Screenshot: {debug_path}."
            except Exception:
                debug_note = ""
            actions = self._relevant_action_summaries(query)
            raise DraftListingError(
                f"Draft {query!r} opened, but its safe edit form was not found. "
                f"URL: {getattr(self.page, 'url', 'unknown')}.{debug_note} "
                f"Relevant controls: {'; '.join(actions) if actions else 'none'}"
            )
        return self.read_existing_draft(query)

    def _card_continue_control(self, chosen: Any) -> Any | None:
        """Find Continue inside the nearest card containing the matched title."""
        container = chosen
        pattern = re.compile(r"^continue$", re.I)
        for _ in range(10):
            try:
                container = container.locator("xpath=..")
                controls = container.get_by_text(pattern, exact=True)
                for index in range(controls.count()):
                    control = controls.nth(index)
                    if control.is_visible():
                        return control
            except Exception:
                return None
        return None

    def _relevant_action_summaries(self, match: str, *, limit: int = 20) -> list[str]:
        tokens = {token.casefold() for token in match.split() if len(token) >= 3}
        tokens.update({"draft", "edit", "continue"})
        summaries: list[str] = []
        try:
            controls = self.page.locator("a, button, [role='button'], [role='link']")
            for index in range(controls.count()):
                control = controls.nth(index)
                if not control.is_visible():
                    continue
                text = " ".join(control.inner_text().split())
                label = control.get_attribute("aria-label") or ""
                combined = f"{text} {label}".strip()
                lowered = combined.casefold()
                if combined and any(token in lowered for token in tokens):
                    summaries.append(combined[:160])
                    if len(summaries) >= limit:
                        break
        except Exception:
            pass
        return summaries

    def read_existing_draft(self, match: str) -> ExistingDraftSnapshot:
        return ExistingDraftSnapshot(
            match=match,
            page_url=str(getattr(self.page, "url", "")),
            title=self._read_field("title"),
            description=self._read_field("description"),
            price_text=self._read_field("price"),
            category_text=self._read_choice_text("category"),
            condition_text=self._read_choice_text("condition"),
            image_preview_count=self._image_preview_count(),
            visible_controls=tuple(self._visible_control_summaries()),
            publish_clicked=False,
        )

    def save_existing_draft(self, expected_title: str) -> str:
        """Click only Facebook's explicit Save draft control and verify return."""
        pattern = re.compile(r"^save draft$", re.I)
        control = None
        for lookup in (
            lambda: self.page.get_by_role("button", name=pattern),
            lambda: self.page.get_by_role("link", name=pattern),
            lambda: self.page.get_by_text(pattern, exact=True),
        ):
            try:
                candidate = lookup()
                if candidate.count() and candidate.first.is_visible():
                    control = candidate.first
                    break
            except Exception:
                continue
        if control is None:
            raise DraftListingError("Facebook's explicit Save draft control was not found safely.")
        try:
            control.click(timeout=7000)
            self.page.wait_for_timeout(2500)
        except Exception as exc:
            raise DraftListingError("Facebook did not accept the Save draft action.") from exc
        if not has_authenticated_session(self.page) or is_login_page(self.page):
            raise SessionExpiredError("Facebook requested authentication while saving the draft.")
        title_pattern = re.compile(re.escape(expected_title), re.I)
        visible_title = False
        try:
            matches = self.page.get_by_text(title_pattern, exact=False)
            visible_title = any(matches.nth(index).is_visible() for index in range(matches.count()))
        except Exception:
            pass
        final_url = str(getattr(self.page, "url", ""))
        if not visible_title and "/marketplace/edit/" in final_url:
            raise DraftListingError(
                "Save draft was clicked, but Facebook did not show a saved-listing confirmation."
            )
        return final_url

    def save_new_draft(self, expected_title: str) -> str:
        """Save a freshly filled create-item form via Facebook's Save draft.

        Clicks only an explicit "Save draft" control — never "Next" (which
        advances toward publish) and never any post/list control. This is the
        intended completion path for `draft --apply`: fill title/description,
        then persist as a draft the person can review and publish by hand.
        """
        if self.page is None:
            raise DraftListingError("Browser session has not been started.")
        pattern = re.compile(r"^save\s+draft$", re.I)
        control = None
        for lookup in (
            lambda: self.page.get_by_role("button", name=pattern),
            lambda: self.page.get_by_role("link", name=pattern),
            lambda: self.page.get_by_text(pattern, exact=True),
        ):
            try:
                candidate = lookup()
                if candidate.count() and candidate.first.is_visible():
                    control = candidate.first
                    break
            except Exception:
                continue
        if control is None:
            raise DraftListingError(
                "Facebook's explicit 'Save draft' control was not found on the "
                "create form. Do NOT use 'Next' or any publish/post control; "
                "save this draft manually or retry once the form shows 'Save draft'."
            )
        try:
            control.click(timeout=7000)
            self.page.wait_for_timeout(2500)
        except Exception as exc:
            raise DraftListingError("Facebook did not accept the Save draft action.") from exc
        if not has_authenticated_session(self.page) or is_login_page(self.page):
            raise SessionExpiredError("Facebook requested authentication while saving the draft.")
        final_url = str(getattr(self.page, "url", ""))
        return final_url

    def _read_field(self, field_name: str) -> str | None:
        locator = self._find_field(field_name)
        if locator is None:
            return None
        for reader in (lambda: locator.input_value(), lambda: locator.inner_text()):
            try:
                value = " ".join(reader().split())
                if value:
                    return value
            except Exception:
                continue
        return None

    def _read_choice_text(self, field_name: str) -> str | None:
        pattern = re.compile(rf"\b{re.escape(field_name)}\b", re.I)
        for lookup in (
            lambda: self.page.get_by_role("combobox", name=pattern),
            lambda: self.page.get_by_text(pattern, exact=False),
        ):
            try:
                candidates = lookup()
                for index in range(candidates.count()):
                    candidate = candidates.nth(index)
                    if candidate.is_visible():
                        for reader in (lambda: candidate.input_value(), lambda: candidate.inner_text()):
                            try:
                                value = " ".join(reader().split())
                                if value:
                                    return value
                            except Exception:
                                continue
            except Exception:
                continue
        return None

    def _image_preview_count(self) -> int:
        try:
            body_text = self.page.locator("body").inner_text()
            match = re.search(r"Photos\s*[·:]?\s*(\d+)\s*/", body_text, re.I)
            if match:
                return int(match.group(1))
            main = self.page.locator('[role="main"]')
            root = main.first if main.count() else self.page
            return sum(
                1
                for index in range(root.locator("img").count())
                if root.locator("img").nth(index).is_visible()
            )
        except Exception:
            return 0

    def fill_draft(self, spec: DraftListingSpec) -> DraftFillReport:
        if self.page is None:
            raise DraftListingError("Browser session has not been started.")
        report = self.fill_primary_copy(title=spec.title, description=spec.description or None)
        filled = list(report.filled_fields)
        skipped = list(report.skipped_fields)
        if not spec.description:
            skipped.append("description (blank)")
        if spec.price_dollars is not None:
            self._fill_optional("price", _format_price(spec.price_dollars), filled, skipped)
        else:
            skipped.append("price (omitted)")
        if spec.location:
            self._fill_optional("location", spec.location, filled, skipped)
        if spec.category:
            resolved = MARKETPLACE_CATEGORY_MAP.get(
                spec.category.strip().casefold(), spec.category
            )
            self.choose_marketplace_category(resolved, filled, skipped)
        if spec.condition:
            self._choose_option("condition", spec.condition, filled, skipped)
        for key, value in spec.details:
            self._fill_detail(key, value, filled, skipped)
        # Image upload is deliberately left to the person reviewing this draft.
        images_skipped = tuple(spec.images)
        if images_skipped:
            skipped.append("images (manual upload required)")
        return DraftFillReport(
            page_url=str(getattr(self.page, "url", CREATE_ITEM_URL)),
            filled_fields=tuple(filled),
            skipped_fields=tuple(skipped),
            images_skipped=images_skipped,
            visible_controls=tuple(self._visible_control_summaries()),
            publish_clicked=False,
        )

    def fill_primary_copy(
        self,
        *,
        title: str | None = None,
        description: str | None = None,
    ) -> DraftFillReport:
        """Update title/description once, with no category/detail pass.

        Existing drafts commonly already contain photos and Marketplace fields.
        Resolving the requested text controls before typing prevents a title
        update succeeding and a missing description selector triggering a
        second browser visit. ``None`` means preserve the current field.
        """
        if self.page is None:
            raise DraftListingError("Browser session has not been started.")
        requested = (("title", title), ("description", description))
        locators: list[tuple[str, Any, str]] = []
        for field_name, value in requested:
            if value is None:
                continue
            locator = self._find_field(field_name)
            if locator is None:
                controls = "; ".join(self._visible_control_summaries()) or "none"
                raise DraftListingError(
                    f"Requested Marketplace field was not found safely: {field_name}. "
                    f"URL: {getattr(self.page, 'url', 'unknown')}. Visible controls: {controls}"
                )
            locators.append((field_name, locator, value))

        filled: list[str] = []
        skipped: list[str] = [f"{field_name} (preserved)" for field_name, value in requested if value is None]
        for field_name, locator, value in locators:
            try:
                locator.fill(value)
            except Exception as exc:
                raise DraftListingError(f"Could not fill Marketplace field: {field_name}.") from exc
            filled.append(field_name)
        return DraftFillReport(
            page_url=str(getattr(self.page, "url", CREATE_ITEM_URL)),
            filled_fields=tuple(filled),
            skipped_fields=tuple(skipped),
            visible_controls=tuple(self._visible_control_summaries()),
            publish_clicked=False,
        )

    def fill_existing_draft(
        self,
        *,
        title: str | None = None,
        description: str | None = None,
        price_dollars: float | None = None,
        category: str | None = None,
        condition: str | None = None,
    ) -> DraftFillReport:
        """Prioritize one primary-copy update; details are optional afterward."""
        report = self.fill_primary_copy(title=title, description=description)
        filled = list(report.filled_fields)
        skipped = list(report.skipped_fields)
        if price_dollars is not None:
            self._fill_optional("price", _format_price(price_dollars), filled, skipped)
        if category:
            self._choose_option("category", category, filled, skipped)
        if condition:
            self._choose_option("condition", condition, filled, skipped)
        return DraftFillReport(
            page_url=str(getattr(self.page, "url", CREATE_ITEM_URL)),
            filled_fields=tuple(filled),
            skipped_fields=tuple(skipped),
            visible_controls=tuple(self._visible_control_summaries()),
            publish_clicked=False,
        )

    def _first_visible(self, selectors: Iterable[str]) -> Any | None:
        for selector in selectors:
            try:
                locator = self.page.locator(selector)
                count = locator.count()
                for index in range(count):
                    candidate = locator.nth(index)
                    if candidate.is_visible():
                        return candidate
            except Exception:
                continue
        return None

    def _fill_required(self, field_name: str, value: str, filled: list[str], skipped: list[str]) -> None:
        locator = self._find_field(field_name)
        if locator is None:
            controls = "; ".join(self._visible_control_summaries()) or "none"
            raise DraftListingError(
                f"Required Marketplace field was not found safely: {field_name}. "
                f"URL: {getattr(self.page, 'url', 'unknown')}. Visible controls: {controls}"
            )
        try:
            locator.fill(value)
        except Exception as exc:
            raise DraftListingError(f"Could not fill required Marketplace field: {field_name}.") from exc
        filled.append(field_name)

    def _find_field(self, field_name: str) -> Any | None:
        locator = self._first_visible(FIELD_SELECTORS[field_name])
        if locator is not None:
            return locator
        pattern = re.compile(rf"\b{re.escape(field_name)}\b", re.I)
        for lookup in (
            lambda: self.page.get_by_label(pattern),
            lambda: self.page.get_by_role("textbox", name=pattern),
        ):
            try:
                candidate = lookup()
                if candidate.count() and candidate.first.is_visible():
                    return candidate.first
            except Exception:
                continue
        return None

    def _visible_control_summaries(self, *, limit: int = 30) -> list[str]:
        """Return labels/types only, never input values or page body text."""
        summaries: list[str] = []
        try:
            controls = self.page.locator(
                "input, textarea, [contenteditable='true'], [role='combobox']"
            )
            for index in range(min(controls.count(), limit)):
                control = controls.nth(index)
                if not control.is_visible():
                    continue
                parts: list[str] = []
                for attribute in ("aria-label", "placeholder", "name", "type", "role"):
                    value = control.get_attribute(attribute)
                    if isinstance(value, str) and value.strip():
                        parts.append(f"{attribute}={value.strip()!r}")
                try:
                    text = " ".join(control.inner_text().split())
                except Exception:
                    text = ""
                if text and len(text) <= 80:
                    parts.append(f"text={text!r}")
                summaries.append("{" + ", ".join(parts) + "}")
        except Exception:
            pass
        return summaries

    def _fill_optional(self, field_name: str, value: str, filled: list[str], skipped: list[str]) -> None:
        locator = self._find_field(field_name)
        if locator is None:
            skipped.append(f"{field_name} (field not present)")
            return
        try:
            locator.fill(value)
        except Exception:
            skipped.append(f"{field_name} (field rejected input)")
            return
        filled.append(field_name)

    def _choose_option(self, field_name: str, value: str, filled: list[str], skipped: list[str]) -> None:
        selectors = (
            f'[role="combobox"][aria-label*="{field_name}" i]',
            f'[aria-label*="{field_name}" i][role="button"]',
        )
        control = self._first_visible(selectors)
        if control is None:
            pattern = re.compile(rf"\b{re.escape(field_name)}\b", re.I)
            for lookup in (
                lambda: self.page.get_by_label(pattern),
                lambda: self.page.get_by_role("button", name=pattern),
                lambda: self.page.get_by_text(pattern, exact=True),
            ):
                try:
                    candidate = lookup()
                    if candidate.count() and candidate.first.is_visible():
                        control = candidate.first
                        break
                except Exception:
                    continue
        if control is None:
            skipped.append(f"{field_name} ({value}; control not present)")
            return
        try:
            control.click()
            try:
                if (control.get_attribute("role") or "").casefold() == "combobox":
                    control.fill(value)
            except Exception:
                pass
            self.page.wait_for_timeout(500)
            option = self.page.get_by_role("option", name=value, exact=True)
            if option.count() == 0:
                option = self.page.get_by_role("option", name=re.compile(re.escape(value), re.I))
            if option.count() == 0:
                option = self.page.get_by_text(value, exact=True)
            if option.count() == 0:
                try:
                    self.page.screenshot(
                        path="/tmp/marketplace-shopper-option-picker.png",
                        full_page=False,
                    )
                except Exception:
                    pass
                available: list[str] = []
                try:
                    choices = self.page.locator(
                        "[role='option'], [role='menuitem'], [role='radio']"
                    )
                    for index in range(min(choices.count(), 20)):
                        choice = choices.nth(index)
                        if choice.is_visible():
                            text = " ".join(choice.inner_text().split())
                            if text:
                                available.append(text[:80])
                except Exception:
                    pass
                note = f"; visible choices: {', '.join(available)}" if available else ""
                skipped.append(f"{field_name} ({value}; option not present{note})")
                return
            option.first.click()
        except Exception:
            skipped.append(f"{field_name} ({value}; option selection failed)")
            return
        filled.append(field_name)

    def _open_category_picker(self) -> Any | None:
        """Open the create-form category picker and return its trigger.

        The picker is a custom Facebook widget: the 'Category' label's parent
        div is the click target, and a plain Playwright click is often
        intercepted, so fall back to a bubbling JS click on that parent.
        """
        label = self.page.get_by_text(re.compile(r"^Category", re.I)).first
        try:
            label.click(timeout=5000)
            self.page.wait_for_timeout(2500)
            return label
        except Exception:
            pass
        try:
            label.evaluate(
                "el => { const ev = new MouseEvent('click', "
                "{bubbles: true, cancelable: true}); el.parentElement.dispatchEvent(ev); }"
            )
            self.page.wait_for_timeout(2500)
            return label
        except Exception as exc:
            raise DraftListingError("Could not open the Marketplace category picker.") from exc

    def _picker_row_visible(self, value: str) -> bool:
        pattern = re.compile(rf"^{re.escape(value)}", re.I)
        try:
            candidates = self.page.get_by_text(pattern)
            for index in range(candidates.count()):
                if candidates.nth(index).is_visible():
                    return True
        except Exception:
            pass
        return False

    def choose_marketplace_category(self, category: str, filled: list[str], skipped: list[str]) -> None:
        """Select a category from the create-form picker (flat list).

        Tries the requested leaf first; falls back to
        MARKETPLACE_CATEGORY_FALLBACK so a draft always gets a sensible
        category the human can correct. The picker closes on selection.
        """
        attempted = [category, MARKETPLACE_CATEGORY_FALLBACK]
        last_error = ""
        for choice in attempted:
            try:
                self._open_category_picker()
            except DraftListingError as exc:
                last_error = str(exc)
                continue
            if not self._picker_row_visible(choice):
                last_error = f"'{choice}' row was not visible in the picker"
                # close any open picker before the next attempt
                self.page.keyboard.press("Escape")
                self.page.wait_for_timeout(800)
                continue
            row = self.page.get_by_text(re.compile(rf"^{re.escape(choice)}", re.I)).first
            try:
                row.click(timeout=5000)
            except Exception:
                try:
                    row.evaluate(
                        "el => { let n = el; for (let i = 0; i < 8 && n; i++) { "
                        "n = n.parentElement; if (n && String(n.className).includes('x6s0dn4')) { "
                        "const r = n.getBoundingClientRect(); const ev = new MouseEvent('click', "
                        "{bubbles: true, cancelable: true, clientX: r.x + 20, clientY: r.y + r.height / 2}); "
                        "n.dispatchEvent(ev); return; } } }"
                    )
                except Exception as exc:
                    last_error = f"could not click '{choice}' row: {exc}"
                    self.page.keyboard.press("Escape")
                    self.page.wait_for_timeout(800)
                    continue
            self.page.wait_for_timeout(2000)
            if self._read_choice_text("category") or not self._picker_open():
                filled.append(f"category:{choice}")
                if choice != attempted[0]:
                    skipped.append(
                        f"category ('{attempted[0]}' unavailable in flat Marketplace "
                        f"picker; used fallback '{choice}' — human may correct)"
                    )
                return
            last_error = f"picker did not close after selecting '{choice}'"
        skipped.append(f"category ({last_error}; left for manual correction)")

    def _picker_open(self) -> bool:
        """The picker is open when the top-level leaf rows are visible."""
        return self._picker_row_visible("Vehicles") or self._picker_row_visible("Garage Sale")

    def _fill_detail(self, key: str, value: str, filled: list[str], skipped: list[str]) -> None:
        escaped = re.escape(key)
        selectors = (
            f'input[aria-label="{key}"]',
            f'input[aria-label*="{key}" i]',
            f'input[placeholder*="{key}" i]',
        )
        locator = self._first_visible(selectors)
        if locator is None:
            skipped.append(f"detail:{key} (field not present)")
            return
        try:
            locator.fill(value)
        except Exception:
            skipped.append(f"detail:{key} (field rejected input)")
            return
        filled.append(f"detail:{key}")


def _format_price(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}"


def trial_evga_rtx_3080_ti_spec() -> DraftListingSpec:
    """Return the conservative initial trial requested by the user."""
    return DraftListingSpec(
        title="EVGA GeForce RTX 3080 Ti FTW3 Ultra 12GB - Brand New in Box",
        description=(
            "Brand new in box EVGA GeForce RTX 3080 Ti FTW3 Ultra 12GB graphics card. "
            "Local pickup available. Cash or an agreed electronic payment at pickup. "
            "Buyer is welcome to inspect the box and model before purchase. "
            "Please share a preferred meetup time."
        ),
        category="Electronics",
        condition="New",
        details=(("Brand", "EVGA"), ("Model", "GeForce RTX 3080 Ti FTW3 Ultra"), ("Memory", "12GB")),
    )
