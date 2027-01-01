"""Data layer for Fridge Assistant: items + templates, persisted via HA Store."""

from __future__ import annotations

import json
import logging
import unicodedata
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .amounts import (
    EMPTY_SHARE,
    NEGLIGIBLE_UNITS,
    convert,
    guess_density,
    initial_amount,
    normalize_unit,
    parse_quantity,
)
from .codes import generate_code
from .const import (
    ACTION_EATEN,
    ACTION_PORTION_EATEN,
    ACTION_PORTION_TOSSED,
    ACTION_TOSSED,
    CATEGORIES,
    CATEGORY_KIND,
    DEFAULT_CATEGORY,
    DEFAULT_CODE_FORMAT,
    DEFAULT_EMOJI,
    DEFAULT_ICON,
    DEFAULT_KIND,
    DEFAULT_LOCATION,
    HISTORY_ACTIONS,
    KIND_DISH,
    KIND_INGREDIENT,
    LOCATION_AUTO,
    LOCATION_CUPBOARD,
    LOCATION_FREEZER,
    LOCATION_FRIDGE,
    LOCATION_PANTRY,
    LOCATIONS,
    MAX_HISTORY,
    MAX_PORTIONS,
    PORTION_ACTIONS,
    SOURCE_MANUAL,
    SOURCE_NONE,
    SOURCE_TEMPLATE,
    STORAGE_KEY,
    STORAGE_VERSION,
    UNKNOWN_ITEM_NAME,
    canonical_category,
    canonical_kind,
    canonical_location,
    resolve_language,
    shelf_life_key,
)

_LOGGER = logging.getLogger(__name__)

SEED_PATH = Path(__file__).parent / "data" / "seed_templates.json"

# Where recipe ingredients are taken from first (after opened packs).
_DRAW_ORDER = {LOCATION_FRIDGE: 0, LOCATION_CUPBOARD: 1, LOCATION_PANTRY: 2, LOCATION_FREEZER: 3}


def _normalize(text: str) -> str:
    """Lowercase, strip accents and punctuation for matching."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().strip()
    out = []
    for ch in text:
        out.append(ch if ch.isalnum() or ch.isspace() else " ")
    return " ".join("".join(out).split())


# Filler/modifier words that carry no matching signal on their own.
_STOP = {
    "met", "en", "de", "het", "een", "van", "in", "op", "gekookt", "rauw", "vers",
    "zonder", "geen", "restje", "restjes", "beetje", "oud", "oude", "half", "halve",
    "stukje", "stukjes", "verse", "gebakken", "gekookte",
}
# Words that flip meaning: what follows is explicitly excluded.
_NEG_WORDS = {"zonder", "geen"}


def _tokens(text: str) -> set[str]:
    return {t for t in _normalize(text).split() if t and t not in _STOP}


# Spellings of the same food (US / UK, soy / soya), after plurals are folded:
# recipes say "soy yogurt" and "chili", stock says "soya yoghurt" and "chilli".
_SPELLINGS = {
    "yogurt": "yoghurt", "yoghourt": "yoghurt",
    "soy": "soya",
    "chili": "chilli", "chile": "chilli", "chily": "chilli", "chilly": "chilli",
}


def _stem(word: str) -> str:
    """Fold simple English plurals so 'onions' meets 'onion' and 'berries' meets
    'berry', and spellings of the same food ('yogurt' meets 'yoghurt')."""
    return _SPELLINGS.get(_plural(word), _plural(word))


def _plural(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("oes"):
        return word[:-2]
    if len(word) > 5 and word.endswith("sses"):
        # "molasses" (and "glasses") meet "molass" / "glass": Mealie singularises
        # "pomegranate molasses" to "pomegranate molass".
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _stems(tokens: set[str]) -> set[str]:
    return {_stem(t) for t in tokens}


def _negated_tokens(text: str) -> set[str]:
    """Words the user explicitly excluded, e.g. 'macaroni zonder vlees' -> {vlees}."""
    words = _normalize(text).split()
    neg: set[str] = set()
    for i, word in enumerate(words):
        if word in _NEG_WORDS:
            neg.update(words[i + 1 : i + 3])
    return {t for t in neg if t and t not in ("met", "en", "de", "het", "een", "van")}


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def item_days_left(item: dict[str, Any], today: date) -> int | None:
    """Days until expiry (negative = already expired), or None if no expiry."""
    exp = parse_date(item.get("expiry_date"))
    if exp is None:
        return None
    return (exp - today).days


def item_age_days(item: dict[str, Any], today: date) -> int | None:
    added = parse_date(item.get("added_date"))
    if added is None:
        return None
    return (today - added).days


def template_kind(tpl: dict[str, Any]) -> str:
    """Big group a template belongs to: 'ingredient' or 'dish'."""
    return tpl.get("kind") or CATEGORY_KIND.get(tpl.get("category"), DEFAULT_KIND)


def _migrate_record_v1(record: dict[str, Any]) -> None:
    """Rewrite one v1 item/template dict to the English identifiers."""
    for field, canon in (
        ("location", canonical_location),
        ("category", canonical_category),
        ("kind", canonical_kind),
    ):
        if field in record:
            record[field] = canon(record[field])
    sl = record.get("shelf_life")
    if isinstance(sl, dict):
        record["shelf_life"] = {canonical_location(k): v for k, v in sl.items()}
    if "opened_koelkast" in record:
        record.setdefault("opened_fridge", record.pop("opened_koelkast"))


def _migrate_category_v4(record: dict[str, Any]) -> None:
    """Remap a v3-and-earlier ``category`` onto the current key (e.g. the
    old catch-all "prepared_dish" onto "dinner")."""
    if "category" in record:
        record["category"] = canonical_category(record["category"])


def default_portions(count: int = 1) -> list[dict[str, Any]]:
    """A fresh portions list: ``count`` open portions numbered from 1."""
    count = max(1, min(int(count or 1), MAX_PORTIONS))
    return [{"n": i + 1, "status": "open"} for i in range(count)]


class FridgeDataStore(Store):
    """Versioned store.

    v1 -> v2: Dutch identifiers to English. v2 -> v3: every item and history
    snapshot gets a ``portions`` list (default one open portion). v3 -> v4:
    the "prepared_dish" category is remapped onto "dinner" (see
    LEGACY_CATEGORIES / CATEGORIES in const.py).
    """

    async def _async_migrate_func(
        self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]
    ) -> dict[str, Any]:
        if old_major_version == 1:
            _LOGGER.info(
                "Migrating Fridge Assistant storage v1 -> v2 "
                "(Dutch to English identifiers)"
            )
            for item in old_data.get("items", []):
                _migrate_record_v1(item)
            for tpl in old_data.get("user_templates", []):
                _migrate_record_v1(tpl)
            for event in old_data.get("history", []):
                snap = event.get("item")
                if isinstance(snap, dict):
                    _migrate_record_v1(snap)
        if old_major_version < 3:
            _LOGGER.info("Migrating Fridge Assistant storage -> v3 (portions)")
            for item in old_data.get("items", []):
                item.setdefault("portions", default_portions())
            for event in old_data.get("history", []):
                snap = event.get("item")
                if isinstance(snap, dict):
                    snap.setdefault("portions", default_portions())
        if old_major_version < 4:
            _LOGGER.info(
                "Migrating Fridge Assistant storage -> v4 "
                "(prepared_dish category split into meal-time categories)"
            )
            for item in old_data.get("items", []):
                _migrate_category_v4(item)
            for tpl in old_data.get("user_templates", []):
                _migrate_category_v4(tpl)
            for event in old_data.get("history", []):
                snap = event.get("item")
                if isinstance(snap, dict):
                    _migrate_category_v4(snap)
        return old_data


def loose_amount(amount: Any, quantity: str | None, kind: str | None) -> tuple[float, str] | None:
    """An item's starting total when its food has no unit to count in: an
    explicit number or a typed count/measure as given (a bare count is
    pieces), else one piece for an ingredient. A dish with nothing given is
    counted by its portions instead (None)."""
    if amount not in (None, ""):
        try:
            return round(float(amount), 2), "each"
        except (TypeError, ValueError):
            pass
    parsed = parse_quantity(quantity) if quantity else None
    if parsed:
        return round(parsed[0], 2), parsed[1]
    if kind == KIND_DISH:
        return None
    return 1.0, "each"


class FridgeStore:
    """Holds inventory items and templates and persists them."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        # atomic_writes: tmp-file + rename, so a power cut mid-save can never
        # leave a truncated file behind (Store silently treats a corrupt file
        # as "no data", which would reset the whole inventory).
        self._store: Store = FridgeDataStore(
            hass, STORAGE_VERSION, STORAGE_KEY, atomic_writes=True
        )
        self.items: dict[str, dict[str, Any]] = {}
        self.user_templates: dict[str, dict[str, Any]] = {}
        self.hidden: set[str] = set()
        self.history: list[dict[str, Any]] = []  # newest first, capped
        # Shopping list marks shared by everyone: key -> {state, at, sticky}.
        self.shopping_marks: dict[str, dict[str, Any]] = {}
        # What goes in the container when a meal's leftovers are labelled
        # ("Carbonara sauce"), per recipe: key -> name.
        self.meal_labels: dict[str, str] = {}
        self._seed: dict[str, dict[str, Any]] = {}

    # ---- loading / saving -------------------------------------------------

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if data:
            self.items = {i["id"]: i for i in data.get("items", []) if i.get("id")}
            self.user_templates = {
                t["id"]: t for t in data.get("user_templates", []) if t.get("id")
            }
            self.hidden = set(data.get("hidden", []))
            self.history = list(data.get("history", []))[:MAX_HISTORY]
            self.shopping_marks = dict(data.get("shopping_marks", {}))
            self.meal_labels = dict(data.get("meal_labels", {}))
        self._seed = await self.hass.async_add_executor_job(self._read_seed)
        if self.backfill_amounts():
            await self.async_save()
        _LOGGER.debug(
            "Fridge Assistant loaded: %s items, %s user templates, %s seed templates",
            len(self.items),
            len(self.user_templates),
            len(self._seed),
        )

    def _read_seed(self) -> dict[str, dict[str, Any]]:
        try:
            with SEED_PATH.open(encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError) as err:  # pragma: no cover - defensive
            _LOGGER.warning("Could not read seed templates: %s", err)
            return {}
        result: dict[str, dict[str, Any]] = {}
        for tpl in raw.get("templates", []):
            tpl = dict(tpl)
            tpl["source"] = "builtin"
            result[tpl["id"]] = tpl
        return result

    def _data(self) -> dict[str, Any]:
        return {
            "items": list(self.items.values()),
            "user_templates": list(self.user_templates.values()),
            "hidden": list(self.hidden),
            "history": self.history,
            "shopping_marks": self.shopping_marks,
            "meal_labels": self.meal_labels,
        }

    async def async_save(self) -> None:
        await self._store.async_save(self._data())

    def schedule_save(self, delay: float = 2.0) -> None:
        """Save shortly, in the background (several quick changes, one
        write); for small changes a reply shouldn't wait on, like a
        shopping list tick."""
        self._store.async_delay_save(self._data, delay)

    # ---- templates --------------------------------------------------------

    def all_templates(self) -> list[dict[str, Any]]:
        """Merged templates; user templates override builtins with the same id."""
        merged: dict[str, dict[str, Any]] = dict(self._seed)
        merged.update(self.user_templates)
        for hid in self.hidden:
            merged.pop(hid, None)
        return sorted(merged.values(), key=lambda t: t.get("name", "").lower())

    def hidden_templates(self) -> list[dict[str, Any]]:
        """Builtin templates the user has hidden (for the restore view)."""
        out: list[dict[str, Any]] = []
        for hid in self.hidden:
            tpl = self._seed.get(hid)
            if tpl:
                item = dict(tpl)
                item["builtin"] = True
                item["custom"] = False
                item["hidden"] = True
                item["kind"] = template_kind(tpl)
                out.append(item)
        return sorted(out, key=lambda t: t.get("name", "").lower())

    def hide_template(self, template_id: str) -> bool:
        """Hide a builtin from the working set (also drops any override)."""
        self.user_templates.pop(template_id, None)
        if template_id in self._seed:
            self.hidden.add(template_id)
            return True
        return False

    def unhide_template(self, template_id: str) -> bool:
        if template_id in self.hidden:
            self.hidden.discard(template_id)
            return True
        return False

    def templates_for_ui(self) -> list[dict[str, Any]]:
        """all_templates() annotated with builtin/custom flags for the editor."""
        seed_ids = set(self._seed)
        user_ids = set(self.user_templates)
        out: list[dict[str, Any]] = []
        for tpl in self.all_templates():
            item = dict(tpl)
            item["builtin"] = tpl["id"] in seed_ids
            item["custom"] = tpl["id"] in user_ids
            item["kind"] = template_kind(tpl)
            out.append(item)
        return out

    def get_template(self, template_id: str | None) -> dict[str, Any] | None:
        if not template_id:
            return None
        return self.user_templates.get(template_id) or self._seed.get(template_id)

    def match_template(self, query: str) -> dict[str, Any] | None:
        """Conservative match of free text to a template, or None.

        Only returns a template when the typed words line up closely with a
        template name/alias. Loose single-word overlaps are rejected so we
        don't guess wildly (e.g. 'pizza' must not become 'kaas'), and negations
        ('macaroni zonder vlees', 'geen ui') drop any template that contains
        the excluded word.
        """
        if not query or not query.strip():
            return None
        norm = _normalize(query)
        if not norm:
            return None
        negated = _negated_tokens(query)
        qtokens = _tokens(query) - negated
        qstems = _stems(qtokens)
        best: tuple[float, dict[str, Any]] | None = None

        for tpl in self.all_templates():
            names = [tpl.get("name", "")] + list(tpl.get("aliases", []))
            norm_names = [_normalize(n) for n in names if n]
            ctokens: set[str] = set()
            for nn in norm_names:
                ctokens |= set(nn.split())

            # Never suggest something the user explicitly excluded.
            if negated and (negated & ctokens):
                continue

            score = 0.0
            if norm in norm_names:
                score = 100.0
            elif qtokens and ctokens:
                overlap = qtokens & ctokens
                if overlap:
                    if qtokens == ctokens:
                        score = 85.0
                    elif qtokens <= ctokens:  # typed words are a subset of the template
                        score = 72.0 - 3.0 * (len(ctokens) - len(qtokens))
                    elif ctokens <= qtokens:  # template fully inside what was typed
                        score = 60.0
                    else:  # only partial overlap — usually a wrong guess
                        score = 20.0 + 6.0 * len(overlap)

            # A single name or alias found whole inside a longer product title,
            # e.g. "red onion" in "M&S Organic Red Onions" or "firm tofu" in
            # "Dragonfly Super Firm Fresh Tofu". Brand and marketing words are
            # ignored, plurals are folded, and the most specific (longest) name
            # wins, so "silken tofu" beats "tofu".
            if score < 85.0 and qstems:
                for nn in norm_names:
                    nstems = _stems(_tokens(nn))
                    if nstems and nstems <= qstems:
                        score = max(score, 59.0 + min(len(nstems), 5))

            if score and (best is None or score > best[0]):
                best = (score, tpl)

        # 58 = accept exact / subset / superset matches; reject loose overlap.
        if best and best[0] >= 58.0:
            return best[1]
        return None

    def match_ingredient(self, food: str) -> dict[str, Any] | None:
        """Strict match for a recipe ingredient: an ingredient template whose
        name or an alias is the same words, plurals folded.

        Recipe foods are already clean names, so unlike product titles there
        is no containment: "coriander seeds" must not become fresh coriander,
        nor "water" coconut water. Meals never match.
        """
        want = _stems(_tokens(food))
        if not want:
            return None
        for tpl in self.all_templates():
            if template_kind(tpl) != KIND_INGREDIENT:
                continue
            for name in [tpl.get("name", ""), *tpl.get("aliases", [])]:
                if name and _stems(_tokens(name)) == want:
                    return tpl
        return None

    def upsert_user_template(self, data: dict[str, Any]) -> dict[str, Any]:
        # An explicit id means "edit this one" (override a builtin / update an
        # own template). Without an id it's a brand-new template, so we pick an
        # id that can't collide with a builtin or existing user template —
        # otherwise a new "Ui" would silently overwrite the builtin onion.
        explicit_id = data.get("id")
        tpl_id = explicit_id or self._unique_template_id(data.get("name", "template"))
        existing = self.user_templates.get(tpl_id, {})
        tpl = {
            "id": tpl_id,
            "name": data.get("name", existing.get("name", tpl_id)),
            "aliases": data.get("aliases", existing.get("aliases", [])),
            "category": canonical_category(
                data.get("category", existing.get("category", DEFAULT_CATEGORY))
            ),
            "emoji": data.get("emoji", existing.get("emoji", DEFAULT_EMOJI)),
            "icon": data.get("icon", existing.get("icon", DEFAULT_ICON)),
            "shelf_life": data.get("shelf_life", existing.get("shelf_life", {})),
            "notes": data.get("notes", existing.get("notes", "")),
            "source": data.get("source", "user"),
        }
        tpl["kind"] = canonical_kind(
            data.get("kind")
            or existing.get("kind")
            or CATEGORY_KIND.get(tpl["category"], DEFAULT_KIND)
        )
        # Inventory amounts: the unit stock is counted in, a pack's size in it,
        # and how recipe units convert ({"tbsp": 18, "can": 400}).
        for key in ("amount_unit", "pack_amount", "per", "density", "everyday"):
            if key in data or key in existing:
                tpl[key] = data.get(key, existing.get(key))
        if "opened_fridge" in data or "opened_fridge" in existing:
            tpl["opened_fridge"] = data.get(
                "opened_fridge", existing.get("opened_fridge")
            )
        self.user_templates[tpl_id] = tpl
        if tpl.get("amount_unit"):
            self.backfill_amounts(tpl_id)
        return tpl

    def remove_user_template(self, template_id: str) -> bool:
        return self.user_templates.pop(template_id, None) is not None

    @staticmethod
    def _slug(name: str) -> str:
        norm = _normalize(name).replace(" ", "-")
        return norm or uuid.uuid4().hex[:8]

    def _unique_template_id(self, name: str) -> str:
        """Fresh template id that collides with neither a builtin nor an
        existing user template."""
        base = self._slug(name)
        if base not in self._seed and base not in self.user_templates:
            return base
        for _ in range(1000):
            candidate = f"{base}-{uuid.uuid4().hex[:4]}"
            if candidate not in self._seed and candidate not in self.user_templates:
                return candidate
        return uuid.uuid4().hex

    @staticmethod
    def shelf_life_days(template: dict[str, Any] | None, location: str) -> int | None:
        if not template:
            return None
        sl = template.get("shelf_life") or {}
        val = sl.get(shelf_life_key(location))
        return int(val) if isinstance(val, (int, float)) else None

    # ---- items ------------------------------------------------------------

    def _decorate_from_template(
        self, item: dict[str, Any], template: dict[str, Any] | None
    ) -> None:
        """Fill emoji/icon/category from a template, else category defaults."""
        if template:
            if not item.get("emoji"):
                item["emoji"] = template.get("emoji") or DEFAULT_EMOJI
            if not item.get("icon"):
                item["icon"] = template.get("icon") or DEFAULT_ICON
            if not item.get("category"):
                item["category"] = template.get("category") or DEFAULT_CATEGORY
        cat = item.get("category")
        if not item.get("emoji"):
            item["emoji"] = CATEGORIES.get(cat, {}).get("emoji", DEFAULT_EMOJI)
        if not item.get("icon"):
            item["icon"] = CATEGORIES.get(cat, {}).get("icon", DEFAULT_ICON)

    @staticmethod
    def natural_location(template: dict[str, Any] | None) -> str:
        """Where a template's food keeps best: the cupboard when it lasts at least
        as long at room temperature as in the fridge, else the fridge, else the
        freezer. (The pantry is overflow stock, so it's never picked automatically.)"""
        life = (template or {}).get("shelf_life") or {}
        fridge, freezer, pantry = (
            life.get(LOCATION_FRIDGE), life.get(LOCATION_FREEZER), life.get(LOCATION_PANTRY)
        )
        if pantry and (fridge is None or pantry >= fridge):
            return LOCATION_CUPBOARD
        if fridge:
            return LOCATION_FRIDGE
        if freezer:
            return LOCATION_FREEZER
        return DEFAULT_LOCATION

    def build_item(
        self, data: dict[str, Any], code_format: str = DEFAULT_CODE_FORMAT
    ) -> dict[str, Any]:
        """Create a new item dict (not yet stored)."""
        now = dt_util.now()
        today = now.date()
        # Accept legacy Dutch values from old automations / service calls.
        loc = canonical_location(data.get("location"))

        template = self.get_template(data.get("template_id"))
        if template is None and data.get("contents"):
            template = self.match_template(data["contents"])
        if template is None and data.get("name"):
            template = self.match_template(data["name"])

        if loc == LOCATION_AUTO:
            location = self.natural_location(template)
        else:
            location = loc if loc in LOCATIONS else DEFAULT_LOCATION

        added_date = data.get("added_date") or today.isoformat()

        expiry_date = data.get("expiry_date")
        expiry_source = data.get("expiry_source") or SOURCE_MANUAL
        if not expiry_date:
            days = self.shelf_life_days(template, location)
            if days is not None:
                base = parse_date(added_date) or today
                expiry_date = (base + _days(days)).isoformat()
                expiry_source = SOURCE_TEMPLATE
            else:
                expiry_source = SOURCE_NONE

        # A code stays reserved while its history event can still be restored:
        # otherwise a new item could reuse the code and a restore would put
        # two live items behind one printed sticker.
        taken_codes = [i.get("code") for i in self.items.values()]
        taken_codes += [
            (ev.get("item") or {}).get("code") for ev in self.history
        ]
        item = {
            "id": uuid.uuid4().hex,
            "code": generate_code((c for c in taken_codes if c), code_format),
            # Without an explicit name, a matched template names the item
            # ("Butter beans") rather than the raw text it was matched from
            # (a shop's product title), which stays in contents.
            "name": (
                data.get("name")
                or (template or {}).get("name")
                or data.get("contents")
                or UNKNOWN_ITEM_NAME[resolve_language(self.hass)]
            ).strip(),
            "contents": (data.get("contents") or "").strip(),
            "location": location,
            "category": canonical_category(data.get("category"))
            or (template or {}).get("category"),
            "emoji": data.get("emoji"),
            "icon": data.get("icon"),
            "photo": data.get("photo"),
            "template_id": (template or {}).get("id") if template else data.get("template_id"),
            # Every item has portions; a normal single item is one open portion.
            # Only multi-portion items get sub-codes (AB12-1 …) on stickers.
            "portions": default_portions(data.get("portions")),
            "added_date": added_date,
            "expiry_date": expiry_date,
            "expiry_source": expiry_source,
            "notes": data.get("notes"),
            # Retail barcode (EAN/UPC) if the item was added by scanning one;
            # lets us recognise the same product next time.
            "barcode": data.get("barcode"),
            # Who put it in the fridge (resolved from the HA user by the caller).
            "added_by": data.get("added_by"),
            "added_by_name": data.get("added_by_name"),
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }
        self._decorate_from_template(item, template)
        # An explicit kind from the user wins; otherwise derive it.
        kind = canonical_kind(data.get("kind"))
        if kind not in (KIND_INGREDIENT, KIND_DISH):
            kind = (
                template_kind(template)
                if template
                else CATEGORY_KIND.get(item.get("category"), DEFAULT_KIND)
            )
        item["kind"] = kind
        # How much is in it, when the template knows its pack size/unit: a
        # count ("2") is that many packs, a measure ("1.5 kg") converts. An
        # explicit amount may come in another unit ("4" each potatoes, kept in
        # grams) and is converted; one that can't be falls back to the guess.
        if template and template.get("amount_unit"):
            amount = data.get("amount")
            explicit = amount is not None
            given_unit = data.get("amount_unit")
            if amount is not None and given_unit:
                try:
                    amount = convert(float(amount), given_unit, template)
                except (TypeError, ValueError):
                    amount = None
            if amount is None:
                explicit = False
                amount = initial_amount(template, data.get("quantity"))
            if amount is not None:
                item["amount"] = round(float(amount), 2)
                item["amount_initial"] = item["amount"]
                item["amount_unit"] = normalize_unit(template["amount_unit"])
                # Someone said how much (rather than the usual pack size).
                if explicit:
                    item["amount_checked_at"] = now.isoformat()
        elif data.get("amount") is not None and data.get("amount_unit"):
            # No food to count it against (yet): keep what was said anyway.
            try:
                item["amount"] = item["amount_initial"] = round(float(data["amount"]), 2)
                item["amount_unit"] = normalize_unit(data["amount_unit"])
                item["amount_checked_at"] = now.isoformat()
            except (TypeError, ValueError):
                pass
        if item.get("amount") is None and not (template and template.get("amount_unit")):
            # Every item keeps one running total. Without a unit to count in,
            # an ingredient counts in pieces (one, unless a count was given);
            # a dish without one is counted by its portions.
            start = loose_amount(data.get("amount"), data.get("quantity"), item["kind"])
            if start is not None:
                item["amount"] = item["amount_initial"] = start[0]
                item["amount_unit"] = start[1]
        return item

    def start_tracking(self, data: dict[str, Any]) -> dict[str, Any] | None:
        """Before adding an item with an amount (``amount`` + ``amount_unit``):
        when its food is known but isn't counted yet, start counting it in
        that unit (``each`` stays ``each``; ``kg``/``l`` become ``g``/``ml``),
        with this pack's size as the usual one. Returns the template changed."""
        if (data.get("amount") is None or not data.get("amount_unit")) and data.get("quantity"):
            parsed = parse_quantity(data["quantity"])
            if parsed and parsed[1] != "each":
                data = {**data, "amount": parsed[0], "amount_unit": parsed[1]}
        if data.get("amount") is None or not data.get("amount_unit"):
            return None
        template = self.get_template(data.get("template_id"))
        if template is None and data.get("contents"):
            template = self.match_template(data["contents"])
        if template is None and data.get("name"):
            template = self.match_template(data["name"])
        if template is None or template.get("amount_unit") or template_kind(template) != KIND_INGREDIENT:
            return None
        unit = normalize_unit(data["amount_unit"]) or "each"
        base, factor = {"kg": ("g", 1000.0), "l": ("ml", 1000.0), "cl": ("ml", 10.0)}.get(unit, (unit, 1.0))
        try:
            amount = float(data["amount"]) * factor
        except (TypeError, ValueError):
            return None
        return self.upsert_user_template({
            **template, "id": template["id"], "amount_unit": base, "pack_amount": round(amount, 2),
        })

    def add_item(self, item: dict[str, Any]) -> dict[str, Any]:
        self.items[item["id"]] = item
        return item

    def update_item(self, item_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        item = self.items.get(item_id)
        if not item:
            return None
        changes = dict(changes)
        legacy_qty = changes.pop("quantity", None)
        if legacy_qty and "amount" not in changes:
            template = self.get_template(changes.get("template_id", item.get("template_id")))
            start = (initial_amount(template, str(legacy_qty)) if template and template.get("amount_unit")
                     else loose_amount(None, str(legacy_qty), item.get("kind")))
            if isinstance(start, tuple):
                changes["amount"], changes["amount_unit"] = start
            elif start is not None:
                changes["amount"] = start
        # An amount typed in another unit than its food counts in converts
        # ("0.5 kg" of a food kept in grams), so the total stays in one unit.
        if changes.get("amount") not in (None, "") and changes.get("amount_unit"):
            template = self.get_template(changes.get("template_id", item.get("template_id")))
            target = normalize_unit((template or {}).get("amount_unit"))
            unit = normalize_unit(changes["amount_unit"])
            if target and unit != target:
                try:
                    conv = convert(float(changes["amount"]), unit, template)
                except (TypeError, ValueError):
                    conv = None
                if conv is not None:
                    changes["amount"], changes["amount_unit"] = conv, target
        unit_before = normalize_unit(item.get("amount_unit")) if item.get("amount_unit") else None
        allowed = {
            "name",
            "contents",
            "location",
            "category",
            "kind",
            "emoji",
            "icon",
            "photo",
            "template_id",
            "added_date",
            "expiry_date",
            "expiry_source",
            "notes",
            "barcode",
            "amount",
            "amount_unit",
        }
        for key, value in changes.items():
            if key not in allowed:
                continue
            # Accept legacy Dutch enum values, then guard the enum-ish fields
            # the UI and counts rely on, so a bad value can't slip in and
            # break filtering/labels.
            if key == "location":
                value = canonical_location(value)
                if value not in LOCATIONS:
                    continue
            if key == "kind":
                value = canonical_kind(value)
                if value not in (KIND_INGREDIENT, KIND_DISH):
                    continue
            if key == "category":
                value = canonical_category(value)
            if key == "amount":
                try:
                    value = None if value in (None, "") else round(float(value), 2)
                except (TypeError, ValueError):
                    continue
                # A manual top-up past the original resets the "full" mark.
                if value is not None and value > (item.get("amount_initial") or 0):
                    item["amount_initial"] = value
                item["amount_checked_at"] = dt_util.now().isoformat()
            item[key] = value
        # Counted in a new unit (slices -> pieces): the old full mark means
        # nothing any more, so the amount given is the new one.
        if (changes.get("amount_unit") and item.get("amount") is not None
                and normalize_unit(changes["amount_unit"]) != unit_before):
            item["amount_initial"] = item["amount"]
        item.pop("quantity", None)
        # Linking an item to a template that knows its pack size starts tracking it.
        if "template_id" in changes and item.get("amount") is None:
            template = self.get_template(item.get("template_id"))
            if template and template.get("amount_unit"):
                self._ensure_amount(item, template)
        item["updated_at"] = dt_util.now().isoformat()
        return item

    def remove_item(self, item_id: str) -> dict[str, Any] | None:
        return self.items.pop(item_id, None)

    def complete_item(
        self,
        item_id: str,
        action: str,
        by: str | None = None,
        by_name: str | None = None,
        portion: int | None = None,
    ) -> dict[str, Any] | None:
        """Mark an item done (eaten/tossed): remove it and log a history event.

        Stores a compact snapshot of the item so history stays readable even
        after the live item is gone. The list is capped at ``MAX_HISTORY``.
        ``portion`` records which portion triggered an automatic completion,
        so undoing it can reopen exactly that portion.
        """
        item = self.items.pop(item_id, None)
        if item is None:
            return None
        if action not in HISTORY_ACTIONS:
            action = ACTION_EATEN
        event = {
            "id": uuid.uuid4().hex,
            "ts": dt_util.now().isoformat(),
            "action": action,
            "by": by,
            "by_name": by_name,
            # Full snapshot so a completion can be undone losslessly, keeping
            # the original id + code (so the physical label still matches).
            # Portions are copied per-dict so later edits to a restored item
            # can never rewrite this snapshot.
            "item": {**item, "portions": [dict(p) for p in item.get("portions") or []]},
        }
        if portion is not None:
            event["portion"] = portion
        self.history.insert(0, event)
        if len(self.history) > MAX_HISTORY:
            del self.history[MAX_HISTORY:]
        return event

    # ---- portions ---------------------------------------------------------

    @staticmethod
    def _portions(item: dict[str, Any]) -> list[dict[str, Any]]:
        """The item's portions list, creating the default for pre-v3 dicts."""
        portions = item.get("portions")
        if not isinstance(portions, list) or not portions:
            portions = default_portions()
            item["portions"] = portions
        return portions

    def set_portions(
        self,
        item_id: str,
        total: int,
        by: str | None = None,
        by_name: str | None = None,
    ) -> dict[str, Any] | None:
        """Resize how many portions a batch is split into.

        Consumed portions are untouched and portion numbers stay stable (a
        printed sticker keeps matching). Growing appends fresh open portions;
        shrinking drops the highest-numbered *open* ones. The total can never
        drop below the number of consumed portions — and if shrinking removes
        the last open portion, the item completes just like eating it would
        (``by``/``by_name`` attribute that completion to the acting user).

        Returns ``{"item", "completed", "completion_event"}`` or None.
        """
        item = self.items.get(item_id)
        if item is None:
            return None
        portions = self._portions(item)
        consumed = [p for p in portions if p.get("status") != "open"]
        total = max(len(consumed), min(int(total or 1), MAX_PORTIONS))
        if total == 0:
            total = 1
        current = len(portions)
        if total > current:
            next_n = max(p.get("n", 0) for p in portions) + 1
            for i in range(total - current):
                portions.append({"n": next_n + i, "status": "open"})
        elif total < current:
            removable = current - total
            for p in sorted(
                (p for p in portions if p.get("status") == "open"),
                key=lambda p: p.get("n", 0),
                reverse=True,
            )[:removable]:
                portions.remove(p)
        item["updated_at"] = dt_util.now().isoformat()

        completion_event = None
        if consumed and not any(p.get("status") == "open" for p in portions):
            # Shrinking removed the last open portion: the batch is finished.
            action = (
                ACTION_TOSSED
                if all(p.get("status") == "tossed" for p in consumed)
                else ACTION_EATEN
            )
            completion_event = self.complete_item(item_id, action, by, by_name)
        return {
            "item": None if completion_event else item,
            "completed": completion_event is not None,
            "completion_event": completion_event,
        }

    def consume_portion(
        self,
        item_id: str,
        portion: int | None = None,
        action: str = ACTION_EATEN,
        by: str | None = None,
        by_name: str | None = None,
    ) -> dict[str, Any] | str:
        """Mark one portion eaten/tossed; auto-complete on the last one.

        ``portion`` picks a specific portion number (from a scanned sub-code);
        None consumes the lowest-numbered open portion. Returns a result dict,
        or an error key ('item_not_found' / 'portion_not_found' /
        'portion_consumed' / 'no_open_portions') for the caller to localise.

        The last open portion logs ONE event: the item completion (stamped
        with the portion number) — not an extra portion event — so a scan
        never produces two history rows. The completion action is 'tossed'
        only when every portion was tossed; otherwise 'eaten'.
        """
        item = self.items.get(item_id)
        if item is None:
            return "item_not_found"
        if action not in HISTORY_ACTIONS:
            action = ACTION_EATEN
        portions = self._portions(item)
        if portion is not None:
            target = next((p for p in portions if p.get("n") == portion), None)
            if target is None:
                return "portion_not_found"
            if target.get("status") != "open":
                return "portion_consumed"
        else:
            target = next(
                (p for p in sorted(portions, key=lambda p: p.get("n", 0))
                 if p.get("status") == "open"),
                None,
            )
            if target is None:
                return "no_open_portions"

        target["status"] = "eaten" if action == ACTION_EATEN else "tossed"
        target["ts"] = dt_util.now().isoformat()
        target["by"] = by
        target["by_name"] = by_name
        item["updated_at"] = dt_util.now().isoformat()
        remaining = sum(1 for p in portions if p.get("status") == "open")

        if remaining == 0:
            final_action = (
                ACTION_TOSSED
                if all(p.get("status") == "tossed" for p in portions)
                else ACTION_EATEN
            )
            event = self.complete_item(
                item_id, final_action, by, by_name, portion=target.get("n")
            )
            return {
                "event": event,
                "portion": target.get("n"),
                "remaining": 0,
                "completed": True,
                "item": None,
            }

        event = {
            "id": uuid.uuid4().hex,
            "ts": dt_util.now().isoformat(),
            "action": ACTION_PORTION_EATEN
            if action == ACTION_EATEN
            else ACTION_PORTION_TOSSED,
            "by": by,
            "by_name": by_name,
            "portion": target.get("n"),
            "portions_total": len(portions),
            # The item stays live; item_id lets restore find it again and the
            # snapshot keeps the history readable if it later disappears.
            "item_id": item["id"],
            "item": {**item, "portions": [dict(p) for p in portions]},
        }
        # Stamped on the live portion (after the snapshot) so the panel can
        # offer per-portion undo straight from state, without a history query.
        target["event_id"] = event["id"]
        self.history.insert(0, event)
        if len(self.history) > MAX_HISTORY:
            del self.history[MAX_HISTORY:]
        return {
            "event": event,
            "portion": target.get("n"),
            "remaining": remaining,
            "completed": False,
            "item": item,
        }

    @staticmethod
    def _reopen_portion(item: dict[str, Any], portion: int | None) -> None:
        if portion is None:
            return
        for p in item.get("portions") or []:
            if p.get("n") == portion:
                p["status"] = "open"
                p.pop("ts", None)
                p.pop("by", None)
                p.pop("by_name", None)
                p.pop("event_id", None)
                return

    # ---- recipe ingredients ---------------------------------------------------


    def _ensure_amount(self, item: dict[str, Any], template: dict[str, Any]) -> float | None:
        """The item's amount, starting untracked items as full packs."""
        if item.get("amount") is not None:
            return float(item["amount"])
        start = initial_amount(template, None)
        if start is None:
            return None
        item["amount"] = item["amount_initial"] = round(start, 2)
        item["amount_unit"] = normalize_unit(template["amount_unit"])
        return start

    def backfill_amounts(self, template_id: str | None = None) -> int:
        """Give items added before amounts existed a starting (full-pack) amount.

        Only items whose template knows its pack size are filled in; returns
        how many items changed.
        """
        changed = 0
        for item in self.items.values():
            if template_id and item.get("template_id") != template_id:
                continue
            before = (item.get("amount"), item.get("amount_unit"), "quantity" in item)
            if item.get("amount") is None:
                self._settle_amount(item)
            else:
                self._recount_in_food_unit(item)
            # The typed quantity only ever set the starting amount.
            item.pop("quantity", None)
            if (item.get("amount"), item.get("amount_unit"), False) != before:
                changed += 1
        return changed

    def _recount_in_food_unit(self, item: dict[str, Any]) -> None:
        """An item counted in another unit than its food (it started in
        pieces before the food had a unit): convert it, or failing that keep
        the share that's left of a usual pack."""
        template = self.get_template(item.get("template_id"))
        target = normalize_unit((template or {}).get("amount_unit"))
        unit = normalize_unit(item.get("amount_unit"))
        if not target or not unit or unit == target:
            return
        amount = float(item.get("amount") or 0)
        new = convert(amount, unit, template)
        new_initial = convert(float(item.get("amount_initial") or amount), unit, template)
        if new is None:
            pack = initial_amount(template, None)
            if pack is None:
                return
            initial = float(item.get("amount_initial") or 0)
            new = pack * (amount / initial if initial else 1.0)
            new_initial = pack
        item["amount"] = round(new, 2)
        item["amount_initial"] = round(max(new_initial or new, new), 2)
        item["amount_unit"] = target

    def _settle_amount(self, item: dict[str, Any]) -> bool:
        """Give an item without a total one, from its old typed quantity:
        in its food's unit when the food has one, otherwise as given (or in
        pieces for an ingredient). Returns whether it now has an amount."""
        template = self.get_template(item.get("template_id"))
        qty = item.get("quantity")
        if template and template.get("amount_unit"):
            start = initial_amount(template, str(qty) if qty else None)
            if start is None:
                return False
            item["amount"] = item["amount_initial"] = round(float(start), 2)
            item["amount_unit"] = normalize_unit(template["amount_unit"])
            return True
        loose = loose_amount(None, str(qty) if qty else None, item.get("kind"))
        if loose is None:
            return False
        item["amount"] = item["amount_initial"] = loose[0]
        item["amount_unit"] = loose[1]
        return True

    def consume_ingredients(
        self,
        lines: list[dict[str, Any]],
        factor: float = 1.0,
        dry_run: bool = False,
        by: str | None = None,
        by_name: str | None = None,
    ) -> dict[str, Any]:
        """Take recipe ingredients out of stock.

        Each line is ``{"food", "quantity", "unit"}`` (``name`` works for
        ``food``). Lines are matched to a template, converted to its unit and
        taken from its items: opened packs first, then fridge, cupboard,
        pantry, freezer, soonest expiry first. Items that run out are
        completed as eaten. ``dry_run`` reports without changing anything.
        """
        results: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        left: dict[str, float] = {}  # working amounts, so a dry run never writes
        for line in lines:
            food = str(line.get("food") or line.get("name") or "").strip()
            qty = line.get("quantity")
            unit = line.get("unit") or ""
            res: dict[str, Any] = {"food": food, "quantity": qty, "unit": unit, "taken": []}
            results.append(res)
            template = self.get_template(line.get("template_id")) if line.get("template_id") else None
            if template is None and food:
                template = self.match_ingredient(food)
            if template is None:
                res["status"] = "untracked"
                continue
            res["template"] = template["name"]
            items = [i for i in self.items.values() if i.get("template_id") == template["id"]]
            if not items:
                res["status"] = "not_in_stock"
                continue
            try:
                qty = float(qty or 0) * float(factor)
            except (TypeError, ValueError):
                qty = 0.0
            if qty <= 0:
                res["status"] = "no_quantity"
                continue
            if normalize_unit(unit) in NEGLIGIBLE_UNITS:
                res["status"] = "negligible"
                continue
            need = convert(qty, unit, template)
            if need is None:
                res["status"] = "no_conversion"
                continue
            res["need"] = round(need, 2)
            res["amount_unit"] = normalize_unit(template["amount_unit"])

            def order(item: dict[str, Any]) -> tuple:
                opened = (item.get("amount") is not None
                          and item.get("amount", 0) < (item.get("amount_initial") or 0))
                return (0 if opened else 1, _DRAW_ORDER.get(item.get("location"), 9),
                        item.get("expiry_date") or "9999-12-31")

            remaining = need
            for item in sorted(items, key=order):
                if remaining <= 0:
                    break
                if item["id"] not in left:
                    have = (self._ensure_amount(dict(item), template) if dry_run
                            else self._ensure_amount(item, template))
                    if have is None:
                        continue
                    left[item["id"]] = have
                have = left[item["id"]]
                if have <= 0:
                    continue
                take = min(have, remaining)
                left[item["id"]] = have - take
                remaining -= take
                start = item.get("amount_initial") or initial_amount(template, None) or have
                used_up = left[item["id"]] <= max(EMPTY_SHARE * float(start), 1e-6)
                res["taken"].append({
                    "id": item["id"], "code": item.get("code"), "name": item.get("name"),
                    "location": item.get("location"), "taken": round(take, 2),
                    "left": 0 if used_up else round(left[item["id"]], 2), "used_up": used_up,
                })
            if not res["taken"]:
                res["status"] = "no_amount_tracked"
                continue
            res["short"] = round(max(remaining, 0.0), 2)
            res["status"] = "short" if remaining > 1e-6 else "taken"

        if not dry_run:
            now = dt_util.now().isoformat()
            for res in results:
                for t in res["taken"]:
                    item = self.items.get(t["id"])
                    if item is None:
                        continue
                    if t["used_up"]:
                        event = self.complete_item(item["id"], ACTION_EATEN, by=by, by_name=by_name)
                        if event:
                            events.append(event)
                    else:
                        item["amount"] = t["left"]
                        item["updated_at"] = now
        counts: dict[str, int] = {}
        for res in results:
            counts[res["status"]] = counts.get(res["status"], 0) + 1
        return {"dry_run": dry_run, "factor": factor, "lines": results, "counts": counts, "completed": events}

    # ---- shopping list -----------------------------------------------------

    def stock_check(self, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """What a set of recipe lines needs, against what's in stock.

        Lines (``{"food", "quantity", "unit", "source"}``, optional
        ``template_id``) are grouped per ingredient template, or per food name
        when nothing matches, and summed in the template's unit. Each group
        reports ``need`` (converted total), ``stock``, ``have`` (the part of
        the need covered by stock) and ``short``; amounts that don't convert
        stay in ``other`` (``{unit: quantity}``), and lines without an amount
        ("to taste") set ``to_taste``. ``sources`` lists every line with its
        ``source`` (e.g. the meal it's for). Nothing is changed.

        Lines marked ``reserved`` (meals still to come before the ones being
        shopped for) aren't shown: they claim stock first, in ``reserved``,
        so only what's left over counts towards ``have``, with
        ``reserved_for`` saying which meals (a line's ``slot``, e.g. "Friday
        Dinner") hold how much. A group that only reserved lines touch is
        left out.
        """
        groups: dict[str, dict[str, Any]] = {}
        templates: dict[str, dict[str, Any]] = {}
        for line in lines:
            food = str(line.get("food") or line.get("name") or "").strip()
            if not food:
                continue
            template = self.get_template(line.get("template_id")) if line.get("template_id") else None
            if template is None:
                template = self.match_ingredient(food)
            unit = line.get("unit") or ""
            try:
                qty = float(line.get("quantity") or 0)
            except (TypeError, ValueError):
                qty = 0.0
            if template is not None:
                key = f"t:{template['id']}"
                templates[key] = template
                name = template.get("name") or food
                amount_unit = normalize_unit(template["amount_unit"]) if template.get("amount_unit") else None
            else:
                key = "f:" + (" ".join(sorted(_stems(_tokens(food)))) or food.lower())
                name = food[:1].upper() + food[1:]
                amount_unit = None
            group = groups.setdefault(key, {
                "key": key, "name": name, "template_id": (template or {}).get("id"),
                "tracked": template is not None, "unit": amount_unit,
                "need": 0.0, "other": {}, "to_taste": False, "sources": [], "until": None,
                "label": None, "reserved": 0.0, "reserved_for": {}, "shown": False,
            })
            if line.get("reserved"):
                if amount_unit and qty > 0:
                    amount = convert(qty, unit, template)
                    if amount is not None:
                        group["reserved"] += amount
                        slot = line.get("slot") or line.get("source") or ""
                        group["reserved_for"][slot] = group["reserved_for"].get(slot, 0.0) + amount
                continue
            group["shown"] = True
            if not group["label"] and line.get("label"):
                group["label"] = line["label"]
            group["sources"].append({
                "source": line.get("source"), "food": food,
                "quantity": qty or None, "unit": unit, "date": line.get("date"),
            })
            if line.get("date") and (group["until"] is None or line["date"] > group["until"]):
                group["until"] = line["date"]
            if qty <= 0 or normalize_unit(unit) in NEGLIGIBLE_UNITS:
                group["to_taste"] = True
                continue
            if amount_unit:
                amount = convert(qty, unit, template)
                if amount is not None:
                    group["need"] += amount
                    continue
            u = normalize_unit(unit)
            group["other"][u] = group["other"].get(u, 0.0) + qty

        out: list[dict[str, Any]] = []
        for key, group in groups.items():
            if not group.pop("shown"):
                continue
            template = templates.get(key)
            items = ([i for i in self.items.values() if i.get("template_id") == template["id"]]
                     if template else [])
            loose: list[dict[str, Any]] = []
            if template is None:
                # A food Fridge Assistant has no template for can still be in
                # stock under a product name ("brown rice" in "Biona Organic
                # Short Grain Italian Brown Rice"): every word of the food in
                # the item's name or contents.
                want = {_stem(t) for t in _tokens(group["sources"][0]["food"] if group["sources"] else group["name"])}
                if want:
                    for item in self.items.values():
                        have = _stems(_tokens(f"{item.get('name') or ''} {item.get('contents') or ''}"))
                        if want <= have:
                            loose.append(item)
            group["in_stock"] = bool(items or loose)
            group["found"] = [i.get("name") for i in loose][:3]
            stock = None
            if template is not None and group["unit"]:
                stock = 0.0
                for item in items:
                    amount = self._ensure_amount(dict(item), template)
                    if amount:
                        stock += amount
            group["stock"] = round(stock, 2) if stock is not None else None
            need = group["need"]
            spare = max(stock - group["reserved"], 0.0) if stock is not None else None
            have = min(need, spare) if spare is not None else 0.0
            group["reserved"] = round(group["reserved"], 2)
            group["reserved_for"] = [
                {"slot": slot, "amount": round(amount, 2)}
                for slot, amount in group["reserved_for"].items() if amount > 0
            ]
            group["need"] = round(need, 2)
            group["have"] = round(have, 2)
            group["short"] = round(max(need - have, 0.0), 2)
            group["other"] = {u: round(q, 2) for u, q in group["other"].items()}
            # For adding what we have: where it keeps, a pack's size, and
            # whether recipes measure it in spoons (a seasoning).
            group["spoons"] = any(normalize_unit(src["unit"]) in ("tsp", "tbsp", "pinch", "dash")
                                  for src in group["sources"])
            group["location"] = (self.natural_location(template) if template and template.get("shelf_life")
                                 else (LOCATION_CUPBOARD if group["spoons"] else None))
            group["pack_amount"] = (template or {}).get("pack_amount")
            group["per"] = sorted(((template or {}).get("per") or {}).keys())
            group["check"] = (self._check_reasons(template, items, group) if template and items
                              else ["untracked"] if loose else [])
            # For showing it: the template's category and emoji, and a photo
            # of the product we last had (an item in stock, else history).
            group["category"] = (template or {}).get("category")
            group["emoji"] = (template or {}).get("emoji")
            group["photo"] = self._template_photo(template["id"], items) if template else None
            out.append(group)
        return sorted(out, key=lambda g: g["name"].lower())

    def _template_photo(self, template_id: str, items: list[dict[str, Any]]) -> str | None:
        """A product photo for a template: from stock, else the latest one gone."""
        for item in sorted(items, key=lambda i: i.get("created_at") or "", reverse=True):
            if item.get("photo"):
                return item["photo"]
        for event in self.history:
            snap = event.get("item") or {}
            if snap.get("template_id") == template_id and snap.get("photo"):
                return snap["photo"]
        return None

    # How long a look at the cupboard counts, and when stock is "old news".
    CHECK_FRESH_DAYS = 7
    CHECK_STALE_DAYS = 30

    def _check_reasons(self, template: dict[str, Any], items: list[dict[str, Any]],
                       group: dict[str, Any]) -> list[str]:
        """Why stock that covers a shopping need is worth a look before
        trusting it (empty when it can be trusted).

        Once every item was checked in the last week there's nothing to look
        at. Otherwise: ``expires`` (an item goes off before the last meal that
        needs it), ``untracked`` (no amounts kept), ``guessed`` (amount is the
        usual pack size, never confirmed), ``opened``, ``everyday`` (used
        outside recipes too), ``tight`` (only just enough) and ``stale`` (not
        looked at for a month).
        """
        reasons: list[str] = []
        now = dt_util.now()

        def checked(item: dict[str, Any]) -> datetime | None:
            for key in ("amount_checked_at", "created_at"):
                try:
                    return datetime.fromisoformat(item.get(key) or "")
                except ValueError:
                    continue
            return None

        fresh = all((item.get("amount_checked_at") and checked(item)
                     and now - checked(item) <= _days(self.CHECK_FRESH_DAYS)) for item in items)
        if fresh:
            # Someone looked and said it's there: that settles it, use-by included.
            return reasons
        until = group.get("until")
        if until and any(i.get("expiry_date") and i["expiry_date"] < until for i in items):
            reasons.append("expires")
        if not template.get("amount_unit"):
            return [*reasons, "untracked"]
        if any(not i.get("amount_checked_at") for i in items):
            reasons.append("guessed")
        if any(i.get("amount") is not None and i.get("amount_initial")
               and i["amount"] < i["amount_initial"] * (1 - EMPTY_SHARE) for i in items):
            reasons.append("opened")
        if template.get("everyday"):
            reasons.append("everyday")
        stock, need = group.get("stock") or 0, group.get("need") or 0
        stock -= group.get("reserved") or 0
        if need and stock < need * 1.25:
            reasons.append("tight")
        last = [checked(i) for i in items]
        if all(c is not None and now - c > _days(self.CHECK_STALE_DAYS) for c in last):
            reasons.append("stale")
        return reasons

    def confirm_stock(self, template_id: str, amount: float | None = None,
                      unit: str | None = None, by: str | None = None,
                      by_name: str | None = None) -> dict[str, Any]:
        """Someone looked: what's in stock of a template is right, or is
        ``amount`` (``unit``, default the template's). Less than recorded is
        taken out (opened packs first, finished ones completed as eaten);
        more is added to the fullest pack. Every remaining item counts as
        checked now. Returns ``{"stock", "completed"}``.
        """
        template = self.get_template(template_id)
        if template is None:
            raise ValueError(f"unknown template {template_id}")
        items = [i for i in self.items.values() if i.get("template_id") == template_id]
        events: list[dict[str, Any]] = []
        if amount is not None and template.get("amount_unit"):
            target = convert(float(amount), unit or template["amount_unit"], template)
            if target is None:
                raise ValueError(f"can't convert {unit} for {template.get('name')}")
            total = sum(self._ensure_amount(i, template) or 0 for i in items)
            diff = target - total
            if diff < 0:
                res = self.consume_ingredients(
                    [{"food": template["name"], "template_id": template_id,
                      "quantity": -diff, "unit": template["amount_unit"]}], by=by, by_name=by_name)
                events = res["completed"]
            elif diff > 0 and items:
                fullest = max(items, key=lambda i: i.get("amount") or 0)
                fullest["amount"] = round((fullest.get("amount") or 0) + diff, 2)
                fullest["amount_initial"] = max(fullest.get("amount_initial") or 0, fullest["amount"])
        now = dt_util.now().isoformat()
        stock = 0.0
        for item in self.items.values():
            if item.get("template_id") == template_id:
                item["amount_checked_at"] = now
                item["updated_at"] = now
                stock += item.get("amount") or 0
        return {"stock": round(stock, 2), "completed": events}

    def stock_have(
        self,
        food: str,
        amount: float,
        unit: str | None,
        location: str | None = None,
        template_id: str | None = None,
        spoons: bool = False,
    ) -> dict[str, Any]:
        """Record that we have ``amount`` ``unit`` of a food (from the shopping
        list), so stock matches the kitchen.

        The food's ingredient template is used, or created when there's none
        (a spice bought for the first time). ``spoons`` says recipes measure it
        in spoons, so a new one is a seasoning whose teaspoons convert to
        grams. A template without amounts starts tracking in ``unit``.
        Returns ``{"item": <add_item data>, "template"}``; the item still has
        to be added (``build_item`` / ``async_add_item``).
        """
        u = normalize_unit(unit) or "each"
        base = {"kg": "g", "l": "ml", "cl": "ml"}.get(u, u)
        template = self.get_template(template_id) if template_id else None
        if template is None:
            template = self.match_ingredient(food)
        if template is None:
            name = food.strip()
            data: dict[str, Any] = {
                "name": name[:1].upper() + name[1:],
                "category": "sauces_spices" if spoons else "other",
                "kind": KIND_INGREDIENT,
                "amount_unit": base,
                "shelf_life": ({"pantry": 730, "fridge": None, "freezer": None} if spoons
                               else {"pantry": 180, "fridge": None, "freezer": None}),
            }
            if spoons and base == "g":
                data["density"] = guess_density(name)
            template = self.upsert_user_template(data)
        elif not template.get("amount_unit"):
            template = self.upsert_user_template({**template, "id": template["id"], "amount_unit": base})
        tpl_unit = normalize_unit(template["amount_unit"])
        given = convert(float(amount), u, template) if amount else None
        if given and not template.get("pack_amount"):
            template = self.upsert_user_template({**template, "id": template["id"], "pack_amount": round(given, 2)})
        where = location if location in LOCATIONS else self.natural_location(template)
        item = {
            "name": template["name"], "contents": template["name"], "template_id": template["id"],
            "location": where, "amount": amount, "amount_unit": unit or tpl_unit,
        }
        return {"item": item, "template": template}

    def shopping_marks_now(self, max_age_days: int = 7) -> dict[str, dict[str, Any]]:
        """Current marks; ones that aren't sticky lapse after ``max_age_days``."""
        cutoff = dt_util.now() - _days(max_age_days)
        keep = {}
        for key, mark in self.shopping_marks.items():
            try:
                at = datetime.fromisoformat(mark.get("at") or "")
            except ValueError:
                at = None
            if mark.get("sticky") or (at is not None and at >= cutoff):
                keep[key] = mark
        self.shopping_marks = keep
        return dict(keep)

    def set_shopping_mark(self, key: str, state: str | None, sticky: bool = False) -> dict[str, Any] | None:
        """Mark a shopping list entry as ``added``, ``have`` or ``skip`` (not
        buying it this time); ``None`` clears it."""
        if not state:
            self.shopping_marks.pop(key, None)
            return None
        mark = {"state": state, "at": dt_util.now().isoformat(), "sticky": bool(sticky)}
        self.shopping_marks[key] = mark
        return mark

    def restore_item(self, event_id: str) -> dict[str, Any] | None:
        """Undo a completion or portion event, dropping it from history."""
        for i, ev in enumerate(self.history):
            if ev.get("id") != event_id:
                continue
            if ev.get("action") in PORTION_ACTIONS:
                # Portion undo: the item must still be live.
                item = self.items.get(ev.get("item_id"))
                if item is None:
                    return None
                self._reopen_portion(item, ev.get("portion"))
                item["updated_at"] = dt_util.now().isoformat()
                del self.history[i]
                return item
            snap = ev.get("item") or {}
            if not snap.get("id"):
                return None
            item = dict(snap)
            if item.get("amount") is None:
                self._settle_amount(item)
            item.pop("quantity", None)
            # An auto-completion consumed its final portion in the snapshot;
            # undoing it puts the item back with that portion open again.
            self._reopen_portion(item, ev.get("portion"))
            item["updated_at"] = dt_util.now().isoformat()
            self.items[item["id"]] = item
            del self.history[i]
            return item
        return None

    def delete_history_event(self, event_id: str) -> bool:
        """Permanently drop one event from the log (no restore, no trace)."""
        for i, ev in enumerate(self.history):
            if ev.get("id") == event_id:
                del self.history[i]
                return True
        return False

    def history_page(self, limit: int = 25, offset: int = 0) -> dict[str, Any]:
        """A slice of the history (newest first) plus the total count."""
        limit = max(1, min(int(limit or 25), 200))
        offset = max(0, int(offset or 0))
        return {
            "events": self.history[offset : offset + limit],
            "total": len(self.history),
            "offset": offset,
            "limit": limit,
        }

    def recent_history(self, n: int = 6) -> list[dict[str, Any]]:
        return self.history[: max(0, n)]

    def expired_items(self, today: date | None = None) -> list[dict[str, Any]]:
        today = today or dt_util.now().date()
        out = []
        for item in self.items.values():
            dl = item_days_left(item, today)
            if dl is not None and dl < 0:
                out.append(item)
        return out

    def expiring_items(
        self, warn_days: int, today: date | None = None
    ) -> list[dict[str, Any]]:
        """Items expired or expiring within ``warn_days`` (inclusive).

        Includes already-expired items — used by the daily notification, which
        splits them into "over datum" and "bijna over datum".
        """
        today = today or dt_util.now().date()
        out = []
        for item in self.items.values():
            dl = item_days_left(item, today)
            if dl is not None and dl <= warn_days:
                out.append(item)
        out.sort(key=lambda i: item_days_left(i, today) or 0)
        return out

    def soon_items(
        self, warn_days: int, today: date | None = None
    ) -> list[dict[str, Any]]:
        """Items expiring within ``warn_days`` but not yet expired (0..warn).

        Kept separate from :meth:`expiring_items` so the "expiring soon" sensor
        and the "expired" sensor partition cleanly instead of double-counting.
        """
        today = today or dt_util.now().date()
        out = [
            item
            for item in self.items.values()
            if (dl := item_days_left(item, today)) is not None
            and 0 <= dl <= warn_days
        ]
        out.sort(key=lambda i: item_days_left(i, today) or 0)
        return out


def _days(n: int):
    from datetime import timedelta

    return timedelta(days=n)
