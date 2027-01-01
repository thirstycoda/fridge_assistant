"""Services for Fridge Assistant."""

from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import persistent_notification
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from homeassistant.util import dt as dt_util
from homeassistant.util.json import json_loads

from .ai import AIEstimateError, async_estimate
from .codes import split_portion_code
from .const import (
    ACTION_EATEN,
    CONF_AI_ENABLED,
    CONF_PRINTER_ENABLED,
    DOMAIN,
    HISTORY_ACTIONS,
    DEFAULT_LOCATION,
    LEGACY_LOCATIONS,
    LOCATION_AUTO,
    LOCATIONS,
    MAX_PORTIONS,
    localized,
    resolve_language,
    shared_text,
)
from .coordinator import FridgeRuntime, get_runtime
from .dishes import counted_in_pieces, find_dishes
from .shopping import frozen_meals, last_unpacked, plan_lines, plan_records, split_need

_LOGGER = logging.getLogger(__name__)

# Follows resolve_language() — same nl-if-Dutch-else-English rule as everywhere else.
_STRINGS: dict[str, dict[str, str]] = {
    "nl": {
        "ai_disabled": "AI-schattingen staan uit in de instellingen.",
        "printer_disabled": "De printer staat uit in de instellingen van Fridge "
        "Assistant.",
        "printer_unreachable": "De Label Printer add-on is niet bereikbaar. Staat de "
        "add-on aan?",
        "printer_not_connected": "De printer is niet verbonden of staat uit. Zet hem "
        "aan en probeer opnieuw.",
        "print_failed": "Printen mislukte ({reason}).",
        "sticker_title": "🖨️ Sticker printen",
        "sticker_body": "{msg}\n\nSticker voor **{name}** (`{code}`).",
        "path_not_allowed": "Pad {path} is niet toegestaan; gebruik een pad onder "
        "{allowed} of voeg het toe aan allowlist_external_dirs.",
    },
    "en": {
        "ai_disabled": "AI estimates are turned off in the settings.",
        "printer_disabled": "The printer is turned off in Fridge Assistant's settings.",
        "printer_unreachable": "The Label Printer add-on is unreachable. Is the "
        "add-on running?",
        "printer_not_connected": "The printer is not connected or powered off. Turn "
        "it on and try again.",
        "print_failed": "Print failed ({reason}).",
        "sticker_title": "🖨️ Print sticker",
        "sticker_body": "{msg}\n\nSticker for **{name}** (`{code}`).",
        "path_not_allowed": "Path {path} is not allowed; use a path under {allowed} "
        "or add it to allowlist_external_dirs.",
    },
}

# export_label may write anywhere these trees allow — and nowhere else, so a
# service call can't overwrite e.g. /config/configuration.yaml with PNG bytes.
_EXPORT_BASES = (Path("/share/fridge-assistant"), Path("/tmp"))

SERVICE_ADD_ITEM = "add_item"
SERVICE_UPDATE_ITEM = "update_item"
SERVICE_REMOVE_ITEM = "remove_item"
SERVICE_COMPLETE_ITEM = "complete_item"
SERVICE_EAT_PORTION = "eat_portion"
SERVICE_REMOVE_EXPIRED = "remove_expired"
SERVICE_ESTIMATE = "estimate"
SERVICE_ADD_TEMPLATE = "add_template"
SERVICE_PRINT_STICKER = "print_sticker"
SERVICE_EXPORT_LABEL = "export_label"
SERVICE_RUN_CHECK = "run_check"
SERVICE_CONSUME_INGREDIENTS = "consume_ingredients"
SERVICE_FIND_DISH = "find_dish"
SERVICE_SHOPPING_NEED = "shopping_need"

_ALL_SERVICES = [
    SERVICE_ADD_ITEM,
    SERVICE_UPDATE_ITEM,
    SERVICE_REMOVE_ITEM,
    SERVICE_COMPLETE_ITEM,
    SERVICE_EAT_PORTION,
    SERVICE_REMOVE_EXPIRED,
    SERVICE_ESTIMATE,
    SERVICE_ADD_TEMPLATE,
    SERVICE_PRINT_STICKER,
    SERVICE_EXPORT_LABEL,
    SERVICE_RUN_CHECK,
    SERVICE_CONSUME_INGREDIENTS,
    SERVICE_FIND_DISH,
    SERVICE_SHOPPING_NEED,
]

_SAMPLE_ITEM = {
    "code": "MV12",
    "name": "Macaroni met gehakt",
    "contents": "restje van zondag, dubbele portie",
    "location": "freezer",
    "category": "dinner",
    "kind": "dish",
    "added_date": "2026-07-20",
    "expiry_date": "2026-09-20",
    "amount": 2,
    "amount_unit": "each",
}

EXPORT_LABEL_SCHEMA = vol.Schema(
    {
        vol.Optional("item_id"): cv.string,
        vol.Optional("item"): dict,
        vol.Optional("portion"): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Optional("path"): cv.string,
        vol.Optional("reload", default=False): cv.boolean,
        vol.Optional("printer"): cv.string,
    }
)

ADD_ITEM_SCHEMA = vol.Schema(
    {
        vol.Optional("name"): cv.string,
        vol.Optional("contents"): cv.string,
        # Legacy Dutch values stay accepted so old automations keep working;
        # store.build_item canonicalises them to the English ones.
        vol.Optional("location", default=DEFAULT_LOCATION): vol.In(
            [*LOCATIONS, *LEGACY_LOCATIONS, LOCATION_AUTO]
        ),
        vol.Optional("category"): cv.string,
        vol.Optional("kind"): cv.string,
        vol.Optional("template_id"): cv.string,
        vol.Optional("added_date"): cv.string,
        vol.Optional("expiry_date"): cv.string,
        # Old automations' typed quantity ("2", "500 g"): read once as the
        # starting amount, never stored. Prefer amount + amount_unit.
        vol.Optional("quantity"): cv.string,
        vol.Optional("portions"): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=MAX_PORTIONS)
        ),
        vol.Optional("emoji"): cv.string,
        vol.Optional("icon"): cv.string,
        vol.Optional("photo"): cv.string,
        vol.Optional("notes"): cv.string,
        vol.Optional("barcode"): cv.string,
        # How much is in it (the running total). In amount_unit when given,
        # else the food's unit; defaults to the food's usual pack size.
        vol.Optional("amount"): vol.Coerce(float),
        vol.Optional("amount_unit"): cv.string,
    }
)

UPDATE_ITEM_SCHEMA = vol.Schema(
    {vol.Required("id"): cv.string}, extra=vol.ALLOW_EXTRA
)

REMOVE_ITEM_SCHEMA = vol.Schema({vol.Required("id"): cv.string})

COMPLETE_ITEM_SCHEMA = vol.Schema(
    {
        vol.Required("id"): cv.string,
        vol.Required("action"): vol.In(HISTORY_ACTIONS),
    }
)

CONSUME_INGREDIENTS_SCHEMA = vol.Schema(
    {
        vol.Required("ingredients"): [
            vol.Schema(
                {
                    vol.Optional("food"): vol.Any(None, cv.string),
                    vol.Optional("name"): vol.Any(None, cv.string),
                    vol.Optional("quantity"): vol.Any(None, vol.Coerce(float)),
                    vol.Optional("unit"): vol.Any(None, cv.string),
                },
                extra=vol.ALLOW_EXTRA,
            )
        ],
        vol.Optional("factor", default=1.0): vol.All(vol.Coerce(float), vol.Range(min=0)),
        vol.Optional("dry_run", default=False): cv.boolean,
    }
)

EAT_PORTION_SCHEMA = vol.Schema(
    {
        # Either the internal id or the printed code — a portion sub-code
        # ("AB12-3") picks that specific portion.
        vol.Optional("id"): cv.string,
        vol.Optional("code"): cv.string,
        vol.Optional("portion"): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Optional("action", default=ACTION_EATEN): vol.In(HISTORY_ACTIONS),
    }
)

ESTIMATE_SCHEMA = vol.Schema({vol.Required("name"): cv.string})

FIND_DISH_SCHEMA = vol.Schema(
    {vol.Required("recipe"): cv.string, vol.Optional("evie", default=True): cv.boolean}
)

SHOPPING_NEED_SCHEMA = vol.Schema(
    {
        vol.Required("start_date"): cv.date,
        vol.Required("end_date"): cv.date,
        vol.Optional("mealie_entry"): cv.string,
        vol.Optional("todo_entity"): cv.entity_id,
        vol.Optional("unpack_todo"): cv.entity_id,
        vol.Optional("ignore", default=["water"]): vol.All(cv.ensure_list, [cv.string]),
    }
)


PRINT_STICKER_SCHEMA = vol.Schema(
    {
        vol.Required("id"): cv.string,
        vol.Optional("printer"): cv.string,
    }
)


def _get_runtime(hass: HomeAssistant) -> FridgeRuntime:
    runtime = get_runtime(hass)
    if runtime is None:
        raise HomeAssistantError(shared_text(hass, "not_configured"))
    return runtime


def async_setup_services(hass: HomeAssistant) -> None:
    """Register all services (idempotent).

    All mutations go through the FridgeRuntime methods, which persist and
    fire the public bus events — the websocket API uses the same ones, so
    the two surfaces cannot drift apart.
    """

    async def handle_add_item(call: ServiceCall) -> ServiceResponse:
        runtime = _get_runtime(hass)
        # Attribute the item to the HA user behind the service call, if any.
        by, by_name = await runtime.async_user_attrs(call.context.user_id)
        item = await runtime.async_add_item(dict(call.data), by=by, by_name=by_name)
        return {"item": item}

    async def handle_update_item(call: ServiceCall) -> ServiceResponse:
        runtime = _get_runtime(hass)
        data = dict(call.data)
        item_id = data.pop("id")
        item = runtime.store.update_item(item_id, data)
        if item is None:
            raise HomeAssistantError(shared_text(hass, "item_not_found", id=item_id))
        await runtime.async_changed()
        return {"item": item}

    async def handle_remove_item(call: ServiceCall) -> ServiceResponse:
        runtime = _get_runtime(hass)
        item = await runtime.async_remove_item(call.data["id"])
        if item is None:
            raise HomeAssistantError(shared_text(hass, "item_not_found", id=call.data["id"]))
        return {"item": item}

    async def handle_complete_item(call: ServiceCall) -> ServiceResponse:
        runtime = _get_runtime(hass)
        by, by_name = await runtime.async_user_attrs(call.context.user_id)
        event = await runtime.async_complete_item(
            call.data["id"], call.data["action"], by=by, by_name=by_name
        )
        if event is None:
            raise HomeAssistantError(shared_text(hass, "item_not_found", id=call.data["id"]))
        return {"event": event}

    async def handle_consume_ingredients(call: ServiceCall) -> ServiceResponse:
        runtime = _get_runtime(hass)
        by, by_name = await runtime.async_user_attrs(call.context.user_id)
        return await runtime.async_consume_ingredients(
            [dict(line) for line in call.data["ingredients"]],
            factor=call.data["factor"],
            dry_run=call.data["dry_run"],
            by=by,
            by_name=by_name,
        )

    async def handle_eat_portion(call: ServiceCall) -> ServiceResponse:
        runtime = _get_runtime(hass)
        item_id = call.data.get("id")
        portion = call.data.get("portion")
        if not item_id:
            base, code_portion = split_portion_code(call.data.get("code") or "")
            if portion is None:
                portion = code_portion
            item = next(
                (i for i in runtime.store.items.values()
                 if (i.get("code") or "").upper() == base),
                None,
            )
            if item is None:
                raise HomeAssistantError(
                    shared_text(hass, "item_not_found", id=call.data.get("code"))
                )
            item_id = item["id"]
        item = runtime.store.items.get(item_id)
        if portion is None and item and counted_in_pieces(item):
            # One box of several pieces (10 muffins): take one, not the box.
            updated = runtime.store.update_item(
                item_id, {"amount": float(item["amount"]) - 1}
            )
            await runtime.async_changed()
            return {"event": None, "portion": None, "remaining": updated["amount"],
                    "completed": False, "item": updated}
        by, by_name = await runtime.async_user_attrs(call.context.user_id)
        result = await runtime.async_consume_portion(
            item_id, portion=portion, action=call.data["action"], by=by, by_name=by_name
        )
        if isinstance(result, str):
            if result == "item_not_found":
                raise HomeAssistantError(shared_text(hass, "item_not_found", id=item_id))
            raise HomeAssistantError(shared_text(hass, result, n=portion))
        return result

    async def handle_find_dish(call: ServiceCall) -> ServiceResponse:
        runtime = _get_runtime(hass)
        dishes = find_dishes(list(runtime.store.items.values()), call.data["recipe"],
                             call.data["evie"])
        return {"dishes": dishes, "count": len(dishes)}

    async def handle_remove_expired(call: ServiceCall) -> ServiceResponse:
        # Same behaviour as the panel's clean-up mode: completing as "tossed"
        # keeps a history record of what was thrown out and by whom, instead
        # of deleting silently.
        runtime = _get_runtime(hass)
        by, by_name = await runtime.async_user_attrs(call.context.user_id)
        removed = await runtime.async_remove_expired(by=by, by_name=by_name)
        return {"removed": removed, "count": len(removed)}

    async def handle_estimate(call: ServiceCall) -> ServiceResponse:
        runtime = _get_runtime(hass)
        if not runtime.options.get(CONF_AI_ENABLED):
            raise HomeAssistantError(localized(_STRINGS, resolve_language(hass), "ai_disabled"))
        try:
            result = await async_estimate(hass, call.data["name"], runtime.options)
        except AIEstimateError as err:
            raise HomeAssistantError(str(err)) from err
        return {"estimate": result}

    async def handle_add_template(call: ServiceCall) -> ServiceResponse:
        runtime = _get_runtime(hass)
        tpl = runtime.store.upsert_user_template(dict(call.data))
        await runtime.async_changed()
        return {"template": tpl}

    async def handle_print_sticker(call: ServiceCall) -> ServiceResponse:
        from .printer import async_print_item

        runtime = _get_runtime(hass)
        item = runtime.store.items.get(call.data["id"])
        if item is None:
            raise HomeAssistantError(shared_text(hass, "item_not_found", id=call.data["id"]))
        result = await async_print_item(
            hass, item, runtime.options, printer=call.data.get("printer")
        )
        if not result.get("printed"):
            lang = resolve_language(hass)
            reasons = {
                "printer_disabled": localized(_STRINGS, lang, "printer_disabled"),
                "printer_unreachable": localized(_STRINGS, lang, "printer_unreachable"),
                "printer_not_connected": localized(
                    _STRINGS, lang, "printer_not_connected"
                ),
            }
            msg = reasons.get(
                result.get("reason"),
                localized(_STRINGS, lang, "print_failed", reason=result.get("reason")),
            )
            # The add-on's detail/hint says what to actually do (which queues
            # exist, plug in the printer, …) — losing it made failures vague.
            detail = result.get("detail")
            if detail:
                msg = f"{msg}\n{detail}"
            persistent_notification.async_create(
                hass,
                localized(
                    _STRINGS, lang, "sticker_body",
                    msg=msg, name=item["name"], code=item["code"],
                ),
                title=localized(_STRINGS, lang, "sticker_title"),
                notification_id="fridge_assistant_print",
            )
        return result

    async def handle_export_label(call: ServiceCall) -> ServiceResponse:
        from .printer import async_canvas_for_printer, async_render_png

        runtime = _get_runtime(hass)
        item_id = call.data.get("item_id")
        if call.data.get("item"):
            item = dict(call.data["item"])
        elif item_id:
            item = runtime.store.items.get(item_id)
            if item is None:
                raise HomeAssistantError(shared_text(hass, "item_not_found", id=item_id))
        else:
            item = dict(_SAMPLE_ITEM)
        path = call.data.get("path") or "/share/fridge-assistant/_preview/label.png"
        # Any authenticated user/automation can call this service, so the
        # target must stay inside known-safe trees — otherwise a stray path
        # overwrites arbitrary files (e.g. /config/configuration.yaml).
        resolved = Path(path).resolve()
        allowed = [*_EXPORT_BASES, Path(hass.config.path("www"))]
        if not (
            any(resolved.is_relative_to(base) for base in allowed)
            or hass.config.is_allowed_path(str(resolved))
        ):
            raise HomeAssistantError(
                localized(
                    _STRINGS, resolve_language(hass), "path_not_allowed",
                    path=path, allowed=", ".join(str(b) for b in allowed),
                )
            )
        path = str(resolved)
        # Same canvas rule as the live preview: size for the target printer
        # when one is named or printing is enabled, else the design canvas.
        canvas = None
        if call.data.get("printer") or runtime.options.get(CONF_PRINTER_ENABLED):
            canvas = await async_canvas_for_printer(
                hass, runtime.options, call.data.get("printer")
            )
        png = await async_render_png(
            hass, item,
            portion=call.data.get("portion"),
            reload=call.data.get("reload", False),
            canvas=canvas,
        )

        def _write() -> int:
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(png)
            return len(png)

        size = await hass.async_add_executor_job(_write)
        _LOGGER.info("Exported label for %s -> %s (%d bytes)",
                     item.get("code"), path, size)
        return {"path": path, "bytes": size, "code": item.get("code")}

    async def handle_shopping_need(call: ServiceCall) -> ServiceResponse:
        """The shopping list card's Need and Added for a range of the plan."""
        runtime = _get_runtime(hass)

        async def ask(domain: str, service: str, data: dict[str, Any]) -> Any:
            res = await hass.services.async_call(
                domain, service, data, blocking=True,
                context=call.context, return_response=True,
            )
            # Plain JSON (dates as text), as the card gets it.
            return json_loads(json_dumps(res))

        async def todo_items(entity_id: str | None) -> list[dict[str, Any]]:
            if not entity_id:
                return []
            res = await ask("todo", "get_items", {
                "entity_id": entity_id, "status": ["needs_action", "completed"],
            })
            return res[entity_id]["items"]

        entry_id = call.data.get("mealie_entry")
        if not entry_id:
            loaded = hass.config_entries.async_loaded_entries("mealie")
            if not loaded:
                raise HomeAssistantError("The Mealie integration isn't set up")
            entry_id = loaded[0].entry_id

        now = dt_util.now()
        today = now.date()
        start = max(call.data["start_date"], today)
        end = call.data["end_date"]
        if end < start:
            raise HomeAssistantError("end_date is before start_date or already past")
        plan: list[dict[str, Any]] = []
        # Meals still to come before the range get first claim on stock.
        ranges = [(start, end)]
        if start > today:
            ranges.insert(0, (today, start - timedelta(days=1)))
        for first, last in ranges:
            res = await ask("mealie", "get_mealplan", {
                "config_entry_id": entry_id,
                "start_date": first.isoformat(), "end_date": last.isoformat(),
            })
            plan += res["mealplan"]

        records = plan_records(await todo_items(call.data.get("todo_entity")))
        frozen = frozen_meals(plan, records, list(runtime.store.items.values()), today.isoformat())
        recipes: dict[str, dict[str, Any]] = {}
        for meal in plan:
            key = str(meal["mealplan_id"])
            if not meal.get("recipe") or key in frozen or (records.get(key) or {}).get("done"):
                continue
            slug = meal["recipe"]["slug"]
            if slug not in recipes:
                res = await ask("mealie", "get_recipe", {"config_entry_id": entry_id, "recipe_id": slug})
                recipes[slug] = res["recipe"]

        lines = plan_lines(plan, recipes, records, frozen, start.isoformat(),
                           {food.lower() for food in call.data["ignore"]})
        delivered = last_unpacked(await todo_items(call.data.get("unpack_todo")))
        return {
            "start_date": start.isoformat(), "end_date": end.isoformat(),
            **split_need(runtime.store.stock_check(lines), runtime.store.shopping_marks_now(), delivered),
        }

    async def handle_run_check(call: ServiceCall) -> None:
        runtime = _get_runtime(hass)
        await runtime.async_run_expiry_check()

    hass.services.async_register(
        DOMAIN, SERVICE_ADD_ITEM, handle_add_item,
        schema=ADD_ITEM_SCHEMA, supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_UPDATE_ITEM, handle_update_item,
        schema=UPDATE_ITEM_SCHEMA, supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REMOVE_ITEM, handle_remove_item,
        schema=REMOVE_ITEM_SCHEMA, supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_COMPLETE_ITEM, handle_complete_item,
        schema=COMPLETE_ITEM_SCHEMA, supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_CONSUME_INGREDIENTS, handle_consume_ingredients,
        schema=CONSUME_INGREDIENTS_SCHEMA, supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_EAT_PORTION, handle_eat_portion,
        schema=EAT_PORTION_SCHEMA, supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_FIND_DISH, handle_find_dish,
        schema=FIND_DISH_SCHEMA, supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SHOPPING_NEED, handle_shopping_need,
        schema=SHOPPING_NEED_SCHEMA, supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REMOVE_EXPIRED, handle_remove_expired,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ESTIMATE, handle_estimate,
        schema=ESTIMATE_SCHEMA, supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ADD_TEMPLATE, handle_add_template,
        schema=vol.Schema({vol.Required("name"): cv.string}, extra=vol.ALLOW_EXTRA),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_PRINT_STICKER, handle_print_sticker,
        schema=PRINT_STICKER_SCHEMA, supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_EXPORT_LABEL, handle_export_label,
        schema=EXPORT_LABEL_SCHEMA, supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(DOMAIN, SERVICE_RUN_CHECK, handle_run_check)


def async_unload_services(hass: HomeAssistant) -> None:
    for service in _ALL_SERVICES:
        if hass.services.has_service(DOMAIN, service):
            hass.services.async_remove(DOMAIN, service)
