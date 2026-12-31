"""What a stretch of the Mealie meal plan still needs buying (pure: no Home
Assistant imports).

The shopping list card works this out in the browser (panel/lib/plan.js and
panel/meal-plan-card.js); this is the same reading for automations. Keep the
two in step: a rule changed there belongs here too.
"""

from __future__ import annotations

from datetime import date, datetime
import json
import math
import re
from typing import Any

_FRACTIONS = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3, "⅛": 0.125}
_AMOUNT_UNITS = (
    "kg", "g", "grams?", "ml", "l", "litres?", "tsp", "teaspoons?", "tbsp", "tablespoons?", "cups?",
    "tins?", "cans?", "jars?", "packs?", "handfuls?", "slices?", "pots?", "blocks?", "pieces?", "cloves?",
    "bunch(?:es)?",
)
_AMOUNT_RE = re.compile(
    r"^\s*(half(?:\s+an?)?(?=\s)|an?(?=\s)|[0-9]+\s*/\s*[0-9]+|[0-9]+(?:[.,][0-9]+)?(?:\s*[½¼¾⅓⅔⅛])?|[½¼¾⅓⅔⅛])\s*"
    rf"(?:({'|'.join(_AMOUNT_UNITS)})\b\.?\s*)?(?:of\s+)?(.+)$",
    re.IGNORECASE,
)
_BULLET_RE = re.compile(r"^\s*(?:[-*•·]|[0-9]+[.)])\s+")
_DISHY_RE = re.compile(r"[,·&+]|\b(?:with|and|on|in)\b", re.IGNORECASE)
_TYPE_ORDER = {"breakfast": 0, "lunch": 1, "dinner": 2}


def parse_amount(text: str) -> dict[str, Any]:
    """"30 g oats" -> quantity, unit, food; ``explicit`` when it had an amount."""
    raw = str(text or "").strip()
    m = _AMOUNT_RE.match(raw)
    if not m:
        return {"quantity": 1, "unit": "", "food": raw, "explicit": False}
    q = m[1].lower().replace(",", ".")
    if q.startswith("half"):
        quantity = 0.5
    elif q in ("a", "an"):
        quantity = 1.0
    elif "/" in q:
        top, bottom = (float(x) for x in q.split("/"))
        quantity = top / bottom if bottom else 1.0
    else:
        frac = next((f for f in _FRACTIONS if f in q), "")
        whole = q.replace(frac, "").strip() if frac else q
        quantity = float(whole or 0) + _FRACTIONS.get(frac, 0)
    return {"quantity": quantity or 1, "unit": (m[2] or "").lower(), "food": m[3].strip(), "explicit": True}


def note_items(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The ingredients in a plan note's text (never its title). Lines that
    can't be read as one ingredient are left out; the card flags those."""
    if entry.get("recipe"):
        return []
    items = []
    for raw in str(entry.get("description") or "").strip().splitlines():
        line = _BULLET_RE.sub("", raw).strip()
        if not line:
            continue
        item = parse_amount(line)
        dishy = _DISHY_RE.search(item["food"]) or len(item["food"].split()) > (5 if item["explicit"] else 2)
        if item["food"] and (item["explicit"] or not dishy):
            items.append(item)
    return items


def plan_records(todo_items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The planned meals to-do list's records, by mealplan id."""
    out: dict[str, dict[str, Any]] = {}
    for item in todo_items or []:
        try:
            info = json.loads(item.get("description") or "{}")
        except ValueError:
            continue
        if not isinstance(info, dict) or info.get("mealplan_id") is None:
            continue
        key = str(info["mealplan_id"])
        # A line with a "done" record wins over a stray duplicate.
        if key not in out or (info.get("done") and not out[key].get("done")):
            out[key] = info
    return out


def _norm(text: Any) -> str:
    return " ".join(str(text or "").strip().lower().split())


def _open_portions(item: dict[str, Any]) -> int:
    portions = item.get("portions")
    if not isinstance(portions, list) or not portions:
        return 1
    return sum(1 for p in portions if p.get("status") == "open")


def frozen_meals(entries: list[dict[str, Any]], records: dict[str, dict[str, Any]],
                 items: list[dict[str, Any]], today: str) -> set[str]:
    """Ids of planned recipes that come from a cooked dish, not cooked fresh.

    Meals picked "from the freezer" get first go at the portions, then the
    undecided ones, in date order each time. Meals before ``today`` don't
    hold on to a portion."""
    dishes = sorted(
        (i for i in items if i.get("kind") == "dish" and i.get("location") in ("freezer", "fridge")),
        key=lambda i: (str(i.get("expiry_date") or "9999"), str(i.get("added_date") or "")),
    )
    left = [_open_portions(d) for d in dishes]
    meals = sorted(
        (e for e in entries if e.get("recipe")),
        key=lambda e: (str(e.get("mealplan_date")), _TYPE_ORDER.get(e.get("entry_type"), 3)),
    )
    frozen: set[str] = set()
    for picked in (True, False):
        for entry in meals:
            key = str(entry.get("mealplan_id"))
            info = records.get(key) or {}
            choice = info.get("source")
            if info.get("done") or choice == "fresh" or (choice == "freezer") != picked:
                continue
            name = _norm(entry["recipe"].get("name"))
            at = next((n for n, d in enumerate(dishes) if left[n] and name
                       and (_norm(d.get("name")) == name or f"from {name}" in _norm(d.get("notes")))), None)
            if at is None and not picked:
                continue
            frozen.add(key)
            if at is not None and str(entry.get("mealplan_date")) >= today:
                left[at] -= 1
    return frozen


def plan_lines(entries: list[dict[str, Any]], recipes: dict[str, dict[str, Any]],
               records: dict[str, dict[str, Any]], frozen: set[str], start: str,
               ignore: set[str]) -> list[dict[str, Any]]:
    """Ingredient lines for ``FridgeStore.stock_check``. Meals before
    ``start`` are ``reserved``: they get first claim on what's in stock."""
    lines: list[dict[str, Any]] = []
    for entry in entries:
        key = str(entry.get("mealplan_id"))
        if key in frozen or (records.get(key) or {}).get("done"):
            continue
        day = str(entry.get("mealplan_date"))
        if entry.get("recipe"):
            recipe = recipes[entry["recipe"]["slug"]]
            source = recipe.get("name")
            found = [
                {"food": str(i["food"].get("name") or ""), "quantity": i.get("quantity") or 0,
                 "unit": (i.get("unit") or {}).get("name") or ""}
                for i in recipe.get("ingredients") or [] if i.get("food")
            ]
        else:
            source = entry.get("title") or "Note"
            found = note_items(entry)
        for item in found:
            food = item["food"].lower()
            if food in ignore:
                continue
            line = {"food": food, "quantity": item["quantity"], "unit": item["unit"], "source": source, "date": day}
            if day < start:
                line["reserved"] = True
                line["slot"] = f"{date.fromisoformat(day):%A} {str(entry.get('entry_type') or 'meal').capitalize()}"
            lines.append(line)
    return lines


def amount_text(quantity: float | None, unit: str | None) -> str:
    """"320 g", "1.25 kg", "3 cloves"."""
    if not quantity:
        return ""
    n, unit = float(quantity), str(unit or "")
    if unit in ("g", "ml") and n >= 1000:
        return f"{round(n / 1000, 2):g} {'kg' if unit == 'g' else 'l'}"
    v = f"{math.floor(n + 0.5)}" if n >= 10 or n.is_integer() else f"{round(n, 1):g}"
    if unit in ("", "each"):
        return v
    if unit in ("g", "ml", "kg", "l"):
        return f"{v} {unit}"
    return f"{v} {unit.removesuffix('s')}{'' if n == 1 else 's'}"


def missing_text(group: dict[str, Any]) -> str:
    """How much of a stock_check group is still to get; "" when covered."""
    other = [t for t in (amount_text(q, u) for u, q in (group.get("other") or {}).items()) if t]
    stock = group.get("stock") or 0
    if not group["tracked"]:
        return "" if group["in_stock"] else (" + ".join(other) or "to taste")
    if not group["unit"] or not (group["need"] > 0 or other):
        return "" if group["in_stock"] or stock > 0 else (" + ".join(other) or "some")
    parts = [amount_text(group["short"], group["unit"])] if group["short"] > 0 else []
    # Amounts that don't convert count as had when there's some in stock.
    if not stock > 0:
        parts += other
    return " + ".join(parts)


def last_unpacked(todo_items: list[dict[str, Any]]) -> datetime | None:
    """When the latest delivery line was ticked off."""
    times = [_when(i.get("completed")) for i in todo_items or []]
    return max((t for t in times if t), default=None)


def _when(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.astimezone()


def split_need(groups: list[dict[str, Any]], marks: dict[str, dict[str, Any]],
               delivered: datetime | None) -> dict[str, list[dict[str, Any]]]:
    """Stock-checked groups as the card's Need and Added sections. An "added"
    mark from before the last delivery was put away has lapsed."""
    out: dict[str, list[dict[str, Any]]] = {"need": [], "added": []}
    for group in groups:
        text = missing_text(group)
        if not text:
            continue
        mark = marks.get(group["key"]) or {}
        at = _when(mark.get("at"))
        added = mark.get("state") == "added" and not (delivered and at and at < delivered)
        out["added" if added else "need"].append({
            "name": group["name"], "amount": text,
            "meals": list(dict.fromkeys(s["source"] for s in group["sources"] if s.get("source"))),
        })
    return out
