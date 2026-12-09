"""Reviewable product metadata plans for Wix Catalog V1/V3.

V3 info section references may be shared. Replacing a section creates a
product-scoped copy instead of mutating a shared entity. No category
membership changes or global entity deletions are performed here.
"""
from __future__ import annotations

import hashlib
import html
import json
import uuid
from html.parser import HTMLParser
from typing import Any

from xw_office.services.wix.identifiers import canonical_wix_id


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"p", "div", "li"}:
            self.parts.append("\n")


def _plain(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    parser = _Text()
    parser.feed(value)
    parser.close()
    return "".join(parser.parts).replace("\r\n", "\n").strip()


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _section_text(row: dict[str, Any], version: str) -> str | None:
    return _plain(row.get("plainDescription") if version == "v3" else row.get("description"))


def metadata_values(raw: dict[str, Any], version: str) -> dict[str, Any]:
    brand = raw.get("brand")
    if version == "v3":
        if brand is None or brand == {}:
            brand_value: dict[str, str] | None = None
        elif isinstance(brand, dict) and canonical_wix_id(brand.get("id")) and isinstance(brand.get("name"), str):
            brand_value = {"id": canonical_wix_id(brand["id"]), "name": brand["name"]}
        else:
            raise ValueError("Wix brand identity unavailable")
    else:
        brand_value = {"id": "", "name": brand} if isinstance(brand, str) and brand else None
    direct = raw.get("directCategoriesInfo")
    category_ids: list[str] | None = None
    if version == "v3" and isinstance(direct, dict) and isinstance(direct.get("categories"), list):
        category_ids = [canonical_wix_id(item.get("id")) for item in direct["categories"] if isinstance(item, dict)]
        if len(category_ids) != len(direct["categories"]) or not all(category_ids) or len(set(category_ids)) != len(category_ids):
            raise ValueError("Wix direct category identity unavailable")
        category_ids.sort()
    raw_sections = raw.get("infoSections" if version == "v3" else "additionalInfoSections", [])
    sections: list[dict[str, Any]] | None = []
    if not isinstance(raw_sections, list):
        sections = None
    else:
        seen: set[str] = set()
        for index, row in enumerate(raw_sections):
            if not isinstance(row, dict) or not isinstance(row.get("title"), str):
                sections = None
                break
            identity = canonical_wix_id(row.get("id")) if version == "v3" else f"v1-{index}-{_digest(row)[:16]}"
            text = _section_text(row, version)
            if not identity or identity in seen or text is None:
                sections = None
                break
            seen.add(identity)
            assert sections is not None
            sections.append({"id": identity, "title": row["title"], "text": text, "fingerprint": _digest(row),
                             **({"unique_name": row.get("uniqueName", "")} if version == "v3" else {})})
    return {"brand": brand_value, "main_category_id": canonical_wix_id(raw.get("mainCategoryId")) if version == "v3" else "",
            "direct_category_ids": category_ids, "info_sections": sections}


def metadata_token(raw: dict[str, Any], version: str) -> str:
    return _digest({"id": canonical_wix_id(raw.get("id")), "version": version, "revision": raw.get("revision"),
        "brand": raw.get("brand"), "mainCategoryId": raw.get("mainCategoryId"),
        "directCategoriesInfo": raw.get("directCategoriesInfo"), "infoSections": raw.get("infoSections"),
        "additionalInfoSections": raw.get("additionalInfoSections")})


def _new_text(row: dict[str, Any]) -> tuple[str, str]:
    if set(row) != {"title", "text"} or not isinstance(row["title"], str) or not isinstance(row["text"], str):
        raise ValueError("Info section must be retained by ID or supplied as title and text")
    title = row["title"].strip()
    text = row["text"].replace("\r\n", "\n").strip()
    if not title or len(title) > 50 or not text or len(text) > 12000:
        raise ValueError("Invalid info section title or text")
    return title, text


def plan_metadata(raw: dict[str, Any], version: str, changes: dict[str, Any], *,
                  brands: list[dict[str, Any]] | None, categories: list[dict[str, Any]] | None) -> dict[str, Any]:
    current = metadata_values(raw, version)
    if not changes or not set(changes) <= {"brand_id", "brand_name", "main_category_id", "info_sections"}:
        raise ValueError("Invalid metadata fields")
    fields: dict[str, Any] = {}
    expected: dict[str, Any] = {}
    if "brand_id" in changes:
        if version != "v3" or not isinstance(changes["brand_id"], str) or "brand_name" in changes:
            raise ValueError("Wix V3 brand ID required")
        matches = [row for row in brands or [] if row["id"] == changes["brand_id"]]
        if len(matches) != 1:
            raise ValueError("Wix brand identity unavailable; choose an existing brand")
        selected = {"id": matches[0]["id"], "name": matches[0]["name"]}
        if selected != current["brand"]:
            fields["brand"] = {"id": selected["id"]}
            expected["brand"] = selected
    if "brand_name" in changes:
        name = changes["brand_name"]
        if version != "v1" or not isinstance(name, str) or not name.strip() or len(name.strip()) > 50:
            raise ValueError("Valid Wix V1 brand name required")
        if current["brand"] != {"id": "", "name": name.strip()}:
            fields["brand"] = name.strip()
            expected["brand"] = {"id": "", "name": name.strip()}
    if "main_category_id" in changes:
        cid = changes["main_category_id"]
        if version != "v3" or not isinstance(cid, str) or cid not in (current["direct_category_ids"] or []):
            raise ValueError("Primary category must be an existing direct Wix category")
        matches = [row for row in categories or [] if row["id"] == cid]
        if len(matches) != 1:
            raise ValueError("Wix category identity unavailable")
        if cid != current["main_category_id"]:
            fields["mainCategoryId"] = cid
            expected["main_category_id"] = cid
            expected["direct_category_ids"] = current["direct_category_ids"]
            expected["category_name"] = matches[0]["name"]
    if "info_sections" in changes:
        target = changes["info_sections"]
        if not isinstance(target, list) or len(target) > 20 or current["info_sections"] is None:
            raise ValueError("Complete Wix info section data required (maximum 20)")
        existing = {row["id"]: row for row in current["info_sections"]}
        raw_sections = raw.get("infoSections" if version == "v3" else "additionalInfoSections", [])
        old_rows = dict(zip(existing, raw_sections, strict=True))
        new_rows: list[dict[str, Any]] = []
        expected_rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for index, row in enumerate(target):
            if not isinstance(row, dict):
                raise ValueError("Invalid info section")
            if set(row) == {"id"}:
                identity = row["id"]
                if not isinstance(identity, str) or identity not in existing or identity in seen:
                    raise ValueError("Unknown or duplicate attached info section")
                seen.add(identity)
                new_rows.append({"id": identity} if version == "v3" else {
                    "title": old_rows[identity]["title"], "description": old_rows[identity]["description"]})
                expected_rows.append({"retained": existing[identity]})
            else:
                title, text = _new_text(row)
                escaped = "".join(f"<p>{html.escape(line)}</p>" for line in text.split("\n"))
                if len(escaped) > 16000:
                    raise ValueError("Escaped info section exceeds Wix length")
                if version == "v3":
                    unique_name = "xw-" + _digest([raw["id"], index, title, text])[:48]
                    rich = {"nodes": [{"type": "PARAGRAPH",
                        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{unique_name}:{i}")),
                        "nodes": [{"type": "TEXT", "textData": {"text": line}}],
                        "paragraphData": {"textStyle": {"textAlignment": "AUTO"}}}
                        for i, line in enumerate(text.split("\n"))]}
                    new_rows.append({"uniqueName": unique_name, "title": title, "description": rich})
                    expected_rows.append({"title": title, "text": text, "unique_name": unique_name})
                else:
                    new_rows.append({"title": title, "description": escaped})
                    expected_rows.append({"title": title, "text": text})
        if target != [{"id": row["id"]} for row in current["info_sections"]]:
            fields["infoSections" if version == "v3" else "additionalInfoSections"] = new_rows
            expected["info_sections"] = expected_rows
    if not fields:
        raise ValueError("No metadata change")
    untouched = {key: value for key, value in current.items() if key not in expected}
    return {"fields": fields, "expected": expected, "untouched": untouched, "version": version,
            "external_id": canonical_wix_id(raw.get("id")), "revision": str(raw.get("revision") or "")}


def verify_metadata(raw: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    if canonical_wix_id(raw.get("id")) != plan["external_id"]:
        raise ValueError("Wix product identity changed")
    actual = metadata_values(raw, plan["version"])
    expected = plan["expected"]
    if any(actual.get(key) != value for key, value in plan["untouched"].items()):
        raise ValueError("Unchanged Wix metadata differs")
    for key in ("brand", "main_category_id", "direct_category_ids"):
        if key in expected and expected[key] != actual[key]:
            raise ValueError(f"Wix {key} not confirmed")
    if "info_sections" in expected:
        rows = actual["info_sections"]
        if rows is None or len(rows) != len(expected["info_sections"]):
            raise ValueError("Wix info section coverage differs")
        for row, wanted in zip(rows, expected["info_sections"], strict=True):
            if "retained" in wanted:
                retained = wanted["retained"]
                keys = ("id", "fingerprint") if plan["version"] == "v3" else ("fingerprint",)
                if any(row[key] != retained[key] for key in keys):
                    raise ValueError("Existing Wix info section changed")
            elif any(row.get(key) != value for key, value in wanted.items()):
                raise ValueError("New Wix info section not confirmed")
    return actual

def cached_metadata(raw: dict[str, Any], version: str) -> dict[str, Any] | None:
    """Omitted legacy metadata is not evidence to erase a previously cached value."""
    if not any(key in raw for key in ("brand", "mainCategoryId", "directCategoriesInfo", "infoSections", "additionalInfoSections")):
        return None
    try:
        return metadata_values(raw, version)
    except ValueError:
        return None


def digital_variant_evidence(row: dict[str, Any]) -> dict[str, bool]:
    digital = row.get("digitalProperties")
    file = digital.get("digitalFile") if isinstance(digital, dict) else None
    inventory = row.get("inventoryStatus")
    # Do not retain a download URL or file capability token in product attributes.
    return {"wix_digital_file_confirmed": bool(isinstance(file, dict) and file.get("id")),
            "wix_digital_stock_confirmed": bool(isinstance(inventory, dict) and inventory.get("inStock") is True)}
