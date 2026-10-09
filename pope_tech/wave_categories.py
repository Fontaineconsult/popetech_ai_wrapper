"""WAVE error categories for metric snapshots, kept as data.

Pope Tech reports up to 18 raw WAVE error types. Metric snapshots group them
into the categories below. Changing the grouping means bumping
``CATEGORY_MAP_VERSION``; snapshots keep the raw types too, so old pulls can be
regrouped without re-querying the API.
"""

from __future__ import annotations

from typing import Dict, Optional, Tuple

CATEGORY_MAP_VERSION = 1

# Bucket for any WAVE error key not listed in CATEGORIES.
OTHER = "other"

# (category key, reader-facing label, WAVE error keys), in report order.
CATEGORIES: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("contrast", "Contrast", ("very_low_contrast",)),
    # Counts page links to bad PDFs, not the PDFs themselves.
    ("linked_documents", "Links to inaccessible documents",
     ("link_to_pdf_with_errors", "link_to_untagged_pdf")),
    ("images", "Images",
     ("missing_alternative_text", "linked_image_missing_alternative_text")),
    ("links_buttons", "Links and buttons",
     ("empty_link", "empty_button", "broken_skip_link")),
    ("page_structure", "Page structure",
     ("empty_heading", "empty_table_header",
      "missing_or_uninformative_page_title", "language_missing_or_invalid")),
    ("forms", "Forms",
     ("missing_form_label", "multiple_form_labels", "empty_form_label")),
    ("aria", "ARIA", ("broken_aria_reference", "broken_aria_menu")),
    ("media", "Media", ("youtube_video_missing_captions",)),
    (OTHER, "Other", ()),
)

CATEGORY_LABELS: Dict[str, str] = {key: label for key, label, _ in CATEGORIES}

ERROR_KEY_TO_CATEGORY: Dict[str, str] = {
    error_key: key for key, _, error_keys in CATEGORIES for error_key in error_keys
}

# Org slug -> short campus code used by the ATI_Analysis graph.
CAMPUS_CODES: Dict[str, str] = {
    "san-francisco-state-university": "sfsu",
    "sonoma-state-university": "ssu",
    "california-state-university-east-bay": "csueb",
}


def category_for(error_key: str) -> str:
    """Category key for a WAVE error key; unmapped keys go to ``other``."""
    return ERROR_KEY_TO_CATEGORY.get(error_key, OTHER)


def single_type(category: str) -> Optional[str]:
    """The one WAVE error key of a single-type category, else ``None``.

    Only single-type categories can report ``pages``: per-type page counts
    cannot be added, because one page can carry several types.
    """
    for key, _, error_keys in CATEGORIES:
        if key == category:
            return error_keys[0] if len(error_keys) == 1 else None
    return None
