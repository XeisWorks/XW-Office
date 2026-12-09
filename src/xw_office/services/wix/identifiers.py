"""Canonical handling of Wix product and variant references.

Historic Wix exports use ``product_<guid>`` while REST endpoints return bare
GUIDs.  A mapping must always refer to exactly one resource; pipe-separated
legacy values are therefore invalid rather than an alternative spelling.
"""

from __future__ import annotations

WIX_CATALOG_MISSING = "catalog_missing"


def canonical_wix_id(value: object) -> str:
    """Return a comparable bare Wix ID, or ``""`` for an invalid reference."""
    text = str(value or "").strip()
    if not text or "|" in text or any(char.isspace() for char in text):
        return ""
    lowered = text.casefold()
    for prefix in ("product_", "variant_"):
        if lowered.startswith(prefix):
            text = text[len(prefix) :]
            break
    return text.strip()


def is_valid_wix_id(value: object) -> bool:
    """Whether a value denotes one usable Wix resource reference."""
    return bool(canonical_wix_id(value))


def is_catalog_mapping_id(value: object) -> bool:
    """Conservative persisted mapping check shared with SQL catalogue scopes.

    Ordinary outer spaces are tolerated; control whitespace in stored IDs is
    deliberately not treated as evidence of a catalogue link.
    """
    text = str(value or "").strip(" ")
    return bool(canonical_wix_id(text)) and not any(char in text for char in "\t\r\n")


def matches_wix_mapping(
    entity_type: str, external_id: object, external_parent_id: object,
    *, parent_id: str, variant_id: str = "",
) -> bool:
    """Compare a product or exact parent/variant pair, never a bare variant ID."""
    if variant_id:
        return (
            entity_type == "variant"
            and canonical_wix_id(external_parent_id).casefold() == parent_id.casefold()
            and canonical_wix_id(external_id).casefold() == variant_id.casefold()
        )
    return entity_type == "product" and canonical_wix_id(external_id).casefold() == parent_id.casefold()


def ambiguous_wix_variant_mapping(
    entity_type: str, external_id: object, external_parent_id: object, *, variant_id: str,
) -> bool:
    """A legacy variant without a usable parent is not safe to claim or transfer."""
    return bool(
        variant_id and entity_type == "variant"
        and not is_catalog_mapping_id(external_parent_id)
        and canonical_wix_id(external_id).casefold() == variant_id.casefold()
    )
