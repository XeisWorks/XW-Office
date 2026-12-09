"""Identity-preserving writable Wix Catalog V3 option/variant matrix.

The V3 update replaces entire arrays. Only documented writable fields are
carried over; calculated prices, stock and read-only media are never sent.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from xw_office.services.wix.identifiers import canonical_wix_id


def _mapping(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("Incomplete Wix object")
    return value


def _rows(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError("Incomplete Wix array")
    return value


def _pick(value: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: deepcopy(value[key]) for key in keys if key in value and value[key] is not None}


def _amount(value: object) -> dict[str, str]:
    amount = _mapping(value).get("amount")
    try:
        number = Decimal(str(amount))
    except InvalidOperation as exc:
        raise ValueError("Unconfirmed Wix amount") from exc
    if not number.is_finite() or number < 0:
        raise ValueError("Invalid Wix amount")
    return {"amount": format(number.normalize(), "f")}


def choices_by_name(row: dict[str, Any], options: list[dict[str, Any]]) -> dict[str, str]:
    choices = row.get("choices", [] if not options else None)
    if isinstance(choices, dict):  # V1 read only
        return {str(key): str(value) for key, value in choices.items()}
    resolved: dict[str, str] = {}
    for ref in _rows(choices):
        names = ref.get("optionChoiceNames")
        ids = ref.get("optionChoiceIds")
        if isinstance(ids, dict):
            options_match = [option for option in options if canonical_wix_id(option.get("id")) == canonical_wix_id(ids.get("optionId"))]
            if len(options_match) != 1 or not canonical_wix_id(ids.get("optionId")):
                raise ValueError("Unknown Wix option identity")
            option = options_match[0]
            items = _rows(_mapping(option.get("choicesSettings")).get("choices"))
            matched = [item for item in items if canonical_wix_id(item.get("choiceId")) == canonical_wix_id(ids.get("choiceId"))]
            if len(matched) != 1 or not canonical_wix_id(ids.get("choiceId")):
                raise ValueError("Unknown Wix choice identity")
            key, value = str(option["name"]), str(matched[0]["name"])
            if isinstance(names, dict) and (names.get("optionName") != key or names.get("choiceName") != value):
                raise ValueError("Wix choice names disagree with IDs")
        elif isinstance(names, dict) and names.get("optionName") and names.get("choiceName"):
            key, value = str(names["optionName"]), str(names["choiceName"])
        else:
            raise ValueError("Wix variant choice unavailable")
        if key in resolved:
            raise ValueError("Duplicate Wix option choice")
        resolved[key] = value
    return resolved


def writable_options(raw: dict[str, Any]) -> list[dict[str, Any]]:
    options = _rows(raw.get("options", []))
    result = []
    option_ids: set[str] = set()
    names: set[str] = set()
    for option in options:
        oid = canonical_wix_id(option.get("id"))
        name = option.get("name")
        if not oid or oid in option_ids or not isinstance(name, str) or not name or name.casefold() in names:
            raise ValueError("Incomplete or duplicate Wix option identity")
        option_ids.add(oid)
        names.add(name.casefold())
        items = _rows(_mapping(option.get("choicesSettings")).get("choices"))
        converted = []
        ids: set[str] = set()
        choice_names: set[str] = set()
        for item in items:
            cid = canonical_wix_id(item.get("choiceId"))
            cname = item.get("name")
            if not cid or cid in ids or not isinstance(cname, str) or not cname or cname.casefold() in choice_names:
                raise ValueError("Incomplete or duplicate Wix choice identity")
            ids.add(cid)
            choice_names.add(cname.casefold())
            if item.get("linkedMedia") and not item.get("media"):
                raise ValueError("Wix choice media lacks writable identity")
            converted.append(_pick(item, ("choiceId", "name", "choiceType", "colorCode", "media", "displayImage")))
        if not converted:
            raise ValueError("Incomplete Wix choice list")
        result.append({**_pick(option, ("id", "name", "optionRenderType")), "choicesSettings": {"choices": converted}})
    return result


def writable_variants(raw: dict[str, Any], options: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = _rows(_mapping(raw.get("variantsInfo")).get("variants"))
    if not rows:
        raise ValueError("Complete existing variant list required")
    result = []
    ids: set[str] = set()
    combinations: set[tuple[tuple[str, str], ...]] = set()
    for row in rows:
        vid = canonical_wix_id(row.get("id"))
        if not vid or vid in ids or not isinstance(row.get("visible"), bool):
            raise ValueError("Incomplete or duplicate Wix variant identity/visibility")
        ids.add(vid)
        names = choices_by_name(row, options)
        if set(names) != {str(option["name"]) for option in options}:
            raise ValueError("Wix variant option coverage incomplete")
        combo = tuple(sorted(names.items()))
        if combo in combinations:
            raise ValueError("Duplicate Wix variant option combination")
        combinations.add(combo)
        variant = _pick(row, ("id", "visible", "sku", "barcode"))
        variant["choices"] = []
        for option in options:
            name = str(option["name"])
            choices = _rows(_mapping(option["choicesSettings"])["choices"])
            matching = [c for c in choices if c["name"] == names[name]]
            if len(matching) != 1:
                raise ValueError("Wix variant choice not in option")
            variant["choices"].append({"optionChoiceIds": {"optionId": option["id"], "choiceId": matching[0]["choiceId"]}})
        price = _mapping(row.get("price"))
        variant["price"] = {"actualPrice": _amount(price.get("actualPrice"))}
        if price.get("compareAtPrice") is not None:
            variant["price"]["compareAtPrice"] = _amount(price["compareAtPrice"])
        phys = row.get("physicalProperties")
        if isinstance(phys, dict):
            variant["physicalProperties"] = _pick(phys, ("weight", "pricePerUnit", "productDimensions", "packageDimensions"))
            unit = variant["physicalProperties"].get("pricePerUnit")
            if isinstance(unit, dict):
                unit.pop("value", None)
        digital = row.get("digitalProperties")
        if isinstance(digital, dict) or raw.get("productType") == "DIGITAL":
            file = digital.get("digitalFile") if isinstance(digital, dict) else None
            if raw.get("productType") == "DIGITAL" and file and not (isinstance(file, dict) and file.get("id")):
                raise ValueError("Existing digital file requires confirmed digital file identity")
            variant["digitalProperties"] = {"digitalFile": {"id": file["id"]}} if isinstance(file, dict) and file.get("id") else {}
        revenue = row.get("revenueDetails")
        if isinstance(revenue, dict) and revenue.get("cost") is not None:
            variant["revenueDetails"] = {"cost": _amount(revenue["cost"])}
        result.append(variant)
    return result


def matrix(raw: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    options = writable_options(raw)
    return options, writable_variants(raw, options)


def weight_for_site(raw: dict[str, Any], grams: Decimal) -> float:
    unit = _mapping(_mapping(raw.get("physicalProperties")).get("weightMeasurementUnitInfo")).get("weightMeasurementUnit")
    if unit not in {"KG", "LB"} or not grams.is_finite() or grams < 0:
        raise ValueError("Wix weight unit unavailable")
    kg = grams / Decimal(1000)
    value = kg if unit == "KG" else kg * Decimal("2.20462262")
    return float(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def _canonical(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    return value


def verify_matrix(raw: dict[str, Any], expected_options: list[dict[str, Any]],
                  expected_variants: list[dict[str, Any]]) -> dict[str, str]:
    """Verify all prior IDs and writable fields plus the exact new choices."""
    actual_options, actual_variants = matrix(raw)
    if len(actual_options) != len(expected_options) or len(actual_variants) != len(expected_variants):
        raise ValueError("Wix option/variant count changed")
    for expected in expected_options:
        matches = [option for option in actual_options if option["name"] == expected["name"]]
        if len(matches) != 1:
            raise ValueError("Wix option not confirmed")
        actual = matches[0]
        for field, value in expected.items():
            if field != "choicesSettings" and _canonical(actual.get(field)) != _canonical(value):
                raise ValueError("Existing Wix option identity or field changed")
        expected_choices = expected["choicesSettings"]["choices"]
        actual_choices = actual["choicesSettings"]["choices"]
        if len(expected_choices) != len(actual_choices):
            raise ValueError("Wix option choice count changed")
        for choice in expected_choices:
            matched = [item for item in actual_choices if item["name"] == choice["name"]]
            if len(matched) != 1 or any(_canonical(matched[0].get(k)) != _canonical(v) for k, v in choice.items()):
                raise ValueError("Existing Wix option choice or media changed")
    identities: dict[str, str] = {}
    for expected in expected_variants:
        names = choices_by_name(expected, expected_options)
        matches = [row for row in actual_variants if choices_by_name(row, actual_options) == names]
        if len(matches) != 1:
            raise ValueError("Wix variant choice not confirmed")
        actual = matches[0]
        for field, value in expected.items():
            if field != "choices" and _canonical(actual.get(field)) != _canonical(value):
                raise ValueError(f"Wix variant field {field} changed or was not confirmed")
        sku = str(actual.get("sku") or "").casefold()
        if sku:
            if sku in identities:
                raise ValueError("Duplicate Wix SKU")
            identities[sku] = str(actual["id"])
    return identities


def plan_add_variant(raw: dict[str, Any], *, option_name: str, option_value: str,
                     default_choice: str, default_sku: str, sku: str, price: Decimal,
                     weight_grams: Decimal | None, digital_file_id: str | None = None) -> dict[str, Any]:
    """Prepare one complete V3 array write without changing the source object."""
    if not raw.get("revision") or not canonical_wix_id(raw.get("id")) or not isinstance(raw.get("visible"), bool):
        raise ValueError("Wix parent revision unavailable")
    if str(raw.get("currency") or "").upper() != "EUR":
        raise ValueError("Confirmed Wix EUR currency required")
    product_type = raw.get("productType")
    if product_type not in {"PHYSICAL", "DIGITAL"}:
        raise ValueError("Wix variant product type unavailable")
    if product_type == "DIGITAL" and weight_grams is not None:
        raise ValueError("Digital products have no shipping weight")
    if not all((option_name.strip(), option_value.strip(), default_choice.strip(), sku.strip(), default_sku.strip())):
        raise ValueError("Variant identity and option required")
    if len(option_name) > 50 or option_value.casefold() == default_choice.casefold():
        raise ValueError("Invalid or duplicate Wix choice")
    options, variants = matrix(raw)
    if product_type == "DIGITAL" and any(row["visible"] and not row.get("digitalProperties", {}).get("digitalFile") for row in variants):
        raise ValueError("Existing visible digital variant requires confirmed file identity")
    if len(options) > 1:
        raise ValueError("Current addition flow supports one option dimension")
    defaults = [v for v in variants if str(v.get("sku") or "").casefold() == default_sku.casefold()]
    if len(defaults) != 1:
        raise ValueError("Wix default variant SKU not confirmed")
    if any(str(v.get("sku") or "").casefold() == sku.casefold() for v in variants):
        raise ValueError("Wix variant SKU already exists")
    if options:
        option = options[0]
        if option["name"] != option_name or option.get("optionRenderType") != "TEXT_CHOICES":
            raise ValueError("Wix option does not match confirmed text option")
        if choices_by_name(defaults[0], options) != {option_name: default_choice}:
            raise ValueError("Wix default choice differs from approved choice")
        choice_rows = option["choicesSettings"]["choices"]
        if any(str(item["name"]).casefold() == option_value.casefold() for item in choice_rows):
            raise ValueError("Wix target choice already exists; do not overwrite it")
        choice_rows.append({"name": option_value, "choiceType": "CHOICE_TEXT"})
    else:
        if len(variants) != 1:
            raise ValueError("Wix implicit default variant ambiguous")
        options = [{"name": option_name, "optionRenderType": "TEXT_CHOICES", "choicesSettings": {
            "choices": [{"name": default_choice, "choiceType": "CHOICE_TEXT"},
                        {"name": option_value, "choiceType": "CHOICE_TEXT"}]}}]
        defaults[0]["choices"] = [{"optionChoiceNames": {
            "optionName": option_name, "choiceName": default_choice, "renderType": "TEXT_CHOICES"}}]
    target: dict[str, Any] = {"sku": sku, "visible": product_type == "PHYSICAL", "choices": [{"optionChoiceNames": {
        "optionName": option_name, "choiceName": option_value, "renderType": "TEXT_CHOICES"}}],
        "price": {"actualPrice": _amount({"amount": str(price)})}}
    if weight_grams is not None:
        target["physicalProperties"] = {"weight": weight_for_site(raw, weight_grams)}
    if product_type == "DIGITAL":
        if not digital_file_id:
            raise ValueError("Verified private sales PDF required before adding digital variant")
        target["digitalProperties"] = {"digitalFile": {"id": digital_file_id}}
    variants.append(target)
    return {"parent_id": canonical_wix_id(raw["id"]), "revision": str(raw["revision"]), "options": options,
            "variants": variants, "currency": "EUR", "product_type": product_type, "visible": raw["visible"],
            **({"weight_unit": raw["physicalProperties"]["weightMeasurementUnitInfo"]["weightMeasurementUnit"]} if weight_grams is not None else {})}


def verify_add_plan(raw: dict[str, Any], plan: dict[str, Any]) -> dict[str, str]:
    if (canonical_wix_id(raw.get("id")) != plan["parent_id"]
            or raw.get("currency") != plan["currency"]
            or raw.get("productType") != plan["product_type"]
            or raw.get("visible") != plan["visible"]):
        raise ValueError("Wix parent identity or contract changed")
    if "weight_unit" in plan and raw.get("physicalProperties", {}).get("weightMeasurementUnitInfo", {}).get("weightMeasurementUnit") != plan["weight_unit"]:
        raise ValueError("Wix weight unit changed")
    return verify_matrix(raw, plan["options"], plan["variants"])


def plan_edit_variant(raw: dict[str, Any], *, variant_id: str, sku: str,
                      changes: dict[str, Any]) -> dict[str, Any]:
    """Change only approved fields on one exact variant in a complete V3 matrix."""
    if not raw.get("revision") or not canonical_wix_id(raw.get("id")) or raw.get("currency") != "EUR":
        raise ValueError("Wix revision and EUR currency required")
    if raw.get("productType") not in {"PHYSICAL", "DIGITAL"} or not isinstance(raw.get("visible"), bool):
        raise ValueError("Wix parent contract unavailable")
    options, variants = matrix(raw)
    matches = [row for row in variants if canonical_wix_id(row.get("id")) == variant_id]
    if len(matches) != 1 or str(matches[0].get("sku") or "").casefold() != sku.casefold():
        raise ValueError("Wix variant identity or SKU differs")
    if sum(str(row.get("sku") or "").casefold() == sku.casefold() for row in variants) != 1:
        raise ValueError("Wix variant SKU ambiguous")
    if not changes or not set(changes) <= {"price_gross", "weight_grams", "variant_visible"}:
        raise ValueError("Invalid variant fields")
    row = matches[0]
    if "price_gross" in changes:
        row["price"]["actualPrice"] = _amount({"amount": changes["price_gross"]})
    if "weight_grams" in changes:
        if raw["productType"] != "PHYSICAL":
            raise ValueError("Digital products have no shipping weight")
        row.setdefault("physicalProperties", {})["weight"] = weight_for_site(raw, Decimal(str(changes["weight_grams"])))
    if "variant_visible" in changes:
        if not isinstance(changes["variant_visible"], bool):
            raise ValueError("Visibility must be boolean")
        if not options and changes["variant_visible"] != raw["visible"]:
            raise ValueError("Single-variant visibility is coupled to the parent; use the Wix Shop editor")
        if raw["productType"] == "DIGITAL" and changes["variant_visible"] and raw["visible"]:
            original = next((item for item in _rows(_mapping(raw.get("variantsInfo")).get("variants"))
                             if canonical_wix_id(item.get("id")) == variant_id), {})
            file = original.get("digitalProperties", {}).get("digitalFile")
            inventory = original.get("inventoryStatus")
            if not isinstance(file, dict) or not file.get("id") or not isinstance(inventory, dict) or inventory.get("inStock") is not True:
                raise ValueError("Digital visibility requires confirmed sales file and stock")
        row["visible"] = changes["variant_visible"]
    return {"parent_id": canonical_wix_id(raw["id"]), "revision": str(raw["revision"]), "options": options,
            "variants": variants, "currency": "EUR", "product_type": raw["productType"], "visible": raw["visible"],
            **({"weight_unit": raw["physicalProperties"]["weightMeasurementUnitInfo"]["weightMeasurementUnit"]} if "weight_grams" in changes else {})}


def plan_digital_file(raw: dict[str, Any], *, variant_id: str, sku: str, file_id: str) -> dict[str, Any]:
    if raw.get("productType") != "DIGITAL" or not file_id:
        raise ValueError("Digital product and verified private file required")
    plan = plan_edit_variant(raw, variant_id=variant_id, sku=sku, changes={"variant_visible": False})
    before = next(row for row in matrix(raw)[1] if canonical_wix_id(row["id"]) == variant_id)
    if raw["visible"] or before["visible"]:
        raise ValueError("Hide product and target variant before changing its sales file")
    target = next(row for row in plan["variants"] if canonical_wix_id(row["id"]) == variant_id)
    if before.get("digitalProperties", {}).get("digitalFile", {}).get("id") == file_id:
        raise ValueError("Sales file already assigned")
    target["digitalProperties"] = {"digitalFile": {"id": file_id}}
    return plan
