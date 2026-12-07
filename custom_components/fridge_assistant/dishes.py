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


def find_dishes(items: list[dict[str, Any]], recipe: str) -> list[dict[str, Any]]:
    """Cooked dishes in the freezer or fridge that are this recipe, oldest
    first, with an open portion left. Same rule as the meal plan card: named
    like the recipe, or with notes saying "from <recipe>"."""
    name = _norm(recipe)
    if not name:
        return []
    found = [
        i for i in items
        if i.get("kind") == "dish"
        and i.get("location") in ("freezer", "fridge")
        and not i.get("completed")
        and _open_portions(i) > 0
        and (_norm(i.get("name")) == name or f"from {name}" in _norm(i.get("notes")))
    ]
    found.sort(key=lambda i: (str(i.get("expiry_date") or "9999"), str(i.get("added_date") or "")))
    return [
        {"id": i["id"], "name": i.get("name"), "location": i.get("location"),
         "open_portions": _open_portions(i)}
        for i in found
    ]
