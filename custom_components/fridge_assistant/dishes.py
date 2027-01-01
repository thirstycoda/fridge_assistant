"""Cooked dishes of a recipe in stock (pure: no Home Assistant imports)."""

from __future__ import annotations

from typing import Any


def _norm(text: Any) -> str:
    return " ".join(str(text or "").strip().lower().split())


def _open_portions(item: dict[str, Any]) -> int:
    portions = item.get("portions")
    if not isinstance(portions, list) or not portions:
        return 1
    return sum(1 for p in portions if p.get("status") == "open")


def counted_in_pieces(item: dict[str, Any]) -> bool:
    """One box of several pieces (10 muffins): each piece is a serving."""
    portions = item.get("portions")
    if isinstance(portions, list) and len(portions) > 1:
        return False
    return item.get("amount_unit") == "each" and float(item.get("amount") or 0) > 1


def servings(item: dict[str, Any]) -> int:
    """How many meals it's good for: its open portions, or its whole pieces."""
    count = _open_portions(item)
    return int(float(item["amount"])) if count and counted_in_pieces(item) else count


def find_dishes(items: list[dict[str, Any]], recipe: str) -> list[dict[str, Any]]:
    """Food in the freezer or fridge that is this recipe, oldest first, with
    an open portion left. Whether it's filed as a dish or an ingredient
    doesn't matter. Same rule as the meal plan card: named
    like the recipe, or with notes saying "from <recipe>"."""
    name = _norm(recipe)
    if not name:
        return []
    found = [
        i for i in items
        if i.get("location") in ("freezer", "fridge")
        and not i.get("completed")
        and _open_portions(i) > 0
        and (_norm(i.get("name")) == name or f"from {name}" in _norm(i.get("notes")))
    ]
    found.sort(key=lambda i: (str(i.get("expiry_date") or "9999"), str(i.get("added_date") or "")))
    return [
        {"id": i["id"], "name": i.get("name"), "location": i.get("location"),
         "open_portions": servings(i)}
        for i in found
    ]
