"""Exact Wix V3 gallery edit planning; no provider calls or URL ingestion."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from xw_office.services.wix.variant_matrix import matrix


def gallery(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Require complete gallery identity and preserve all writable metadata."""
    media = raw.get("media")
    info = media.get("itemsInfo") if isinstance(media, dict) else None
    items = info.get("items") if isinstance(info, dict) else None
    if not isinstance(items, list) or len(items) > 50:
        raise ValueError("Complete Wix gallery required")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid Wix media")
        identity = item.get("id")
        if not isinstance(identity, str) or not identity or identity in seen:
            raise ValueError("Missing or duplicate Wix media identity")
        seen.add(identity)
        result.append({"id": identity, **({"altText": item["altText"]} if item.get("altText") else {})})
    return result


def plan_gallery(raw: dict[str, Any], ids: list[str], choice_media: list[dict[str, Any]] | None = None,
                 uploaded: list[str] | None = None) -> dict[str, Any]:
    """Reorder or detach existing gallery items, preserving all choice references."""
    before = gallery(raw)
    index = {item["id"]: item for item in before}
    for identity in uploaded or []:
        if identity not in index:
            index[identity] = {"id": identity}
    if len(ids) != len(set(ids)) or len(ids) > 50 or not set(ids) <= index.keys():
        raise ValueError("Unknown or duplicate gallery media")
    options, variants = matrix(raw)
    for option in options:
        for choice in option["choicesSettings"]["choices"]:
            if choice.get("media") == {"items": []}:
                choice.pop("media")
    old_options = deepcopy(options)
    choice_media = choice_media or []
    seen_choices: set[tuple[str, str]] = set()
    for edit in choice_media:
        key = (str(edit.get("option_id") or ""), str(edit.get("choice_id") or ""))
        target = [choice for option in options if option["id"] == key[0]
                  for choice in option["choicesSettings"]["choices"] if choice["choiceId"] == key[1]]
        refs = edit.get("media_ids")
        if (len(target) != 1 or key in seen_choices or not isinstance(refs, list)
                or len(refs) > 15 or len(refs) != len(set(refs)) or not set(refs) <= set(ids)
                or not set(refs) <= {item["id"] for item in before}):
            raise ValueError("Invalid option choice media selection")
        seen_choices.add(key)
        if refs:
            target[0]["media"] = {"items": [{"mediaId": identity} for identity in refs]}
        else:
            target[0].pop("media", None)
    # Modifiers also support choice-specific references. Require complete
    # metadata, and refuse a detachment if any linked choice uses the item.
    removed = index.keys() - set(ids)
    modifiers = raw.get("modifiers", [])
    if not isinstance(modifiers, list) or not all(isinstance(group, dict) for group in modifiers):
        raise ValueError("Incomplete Wix modifiers")
    groups = [*options, *modifiers]
    for group in groups:
        settings = group.get("choicesSettings", {})
        if not isinstance(settings, dict) or not isinstance(settings.get("choices", []), list):
            raise ValueError("Incomplete Wix choice references")
        for choice in settings.get("choices", []):
            if not isinstance(choice, dict):
                raise ValueError("Incomplete Wix choice")
            if choice.get("linkedMedia") and not choice.get("media"):
                raise ValueError("Unresolved legacy choice media")
            media = choice.get("media", {})
            if not isinstance(media, dict) or not isinstance(media.get("items", []), list):
                raise ValueError("Incomplete Wix choice media")
            references = media.get("items", [])
            for reference in references:
                reference_id = reference.get("mediaId") if isinstance(reference, dict) else None
                if not reference_id or reference_id not in index or reference_id in removed:
                    raise ValueError("Detach choice references before removing media")
    after = [deepcopy(index[identity]) for identity in ids]
    if before == after and old_options == options:
        raise ValueError("Gallery already matches")
    return {"before": before, "after": after, "options": options, "variants": variants,
            "modifiers": deepcopy(raw.get("modifiers", [])), "choice_media": choice_media,
            "old_options": old_options, "uploaded": uploaded or []}


def verify_gallery(raw: dict[str, Any], plan: dict[str, Any]) -> bool:
    try:
        options, variants = matrix(raw)
        for option in options:
            for choice in option["choicesSettings"]["choices"]:
                if choice.get("media") == {"items": []}:
                    choice.pop("media")
        return bool(gallery(raw) == plan["after"] and options == plan["options"]
                and variants == plan["variants"] and raw.get("modifiers", []) == plan["modifiers"])
    except (ValueError, TypeError, KeyError, AttributeError):
        return False
