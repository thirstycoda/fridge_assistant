<p align="center">
  <img src="brands/custom_integrations/fridge_assistant/logo.png" alt="Fridge Assistant" height="72">
</p>

<p align="center">
  <b>Know what's in your fridge, freezer and pantry — since when, and what to eat first.</b>
</p>

<p align="center">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg">
  <img alt="HACS Custom Repository" src="https://img.shields.io/badge/HACS-custom%20repository-41BDF5.svg">
  <img alt="Home Assistant" src="https://img.shields.io/badge/Home%20Assistant-2024.4%2B-41BDF5.svg">
</p>

---

**Fridge Assistant** is a Home Assistant custom integration that turns your fridge, freezer and pantry
into a searchable inventory. Every item gets a short code and a printable sticker, expiry dates are
estimated automatically from a 99-recipe database (or an LLM), and a mobile-first panel lets you add,
scan, and finish items right from your phone — standing in front of the open door.

It's built to be genuinely useful for a household with more than one person: every item remembers
*who* put it in, finishing an item (eaten / tossed) is logged with *who* and *when*, and there's a
full undo. It works completely offline; AI estimates and the printer add-on are both optional.

## Table of contents

- [Features](#features)
- [Screenshots](#screenshots)
- [How it works](#how-it-works)
  - [Inventory model](#inventory-model)
  - [Item codes & stickers](#item-codes--stickers)
  - [Automatic expiry estimation](#automatic-expiry-estimation)
  - [AI estimates](#ai-estimates)
  - [Barcode scanning](#barcode-scanning)
  - [Multi-user tracking & history](#multi-user-tracking--history)
  - [Notifications](#notifications)
  - [Mobile-first design](#mobile-first-design)
- [Language](#language)
- [Installation](#installation)
- [Configuration](#configuration)
- [Services](#services)
- [Sensors](#sensors)
- [Optional: Label Printer add-on](#optional-label-printer-add-on)
- [Data & privacy](#data--privacy)
- [Known limitations](#known-limitations)
- [Architecture (for contributors)](#architecture-for-contributors)
- [License](#license)

## Features

- 📋 **Inventory** across fridge, freezer and pantry, with search and per-location filters.
- 🗓️ **Automatic expiry dates** from a built-in database of 99 common products & dishes (Dutch, i18n-ready),
  matched conservatively — it will ask rather than guess wrong.
- ✨ **AI estimates** for anything not in the database, via your existing Home Assistant conversation
  agent or a direct OpenAI key.
- 📚 **Templates manager** — view, edit, hide/restore built-ins, or add your own (with or without AI).
- 🏷️ **Unique item codes** (`AB12`-style) with an optional printed sticker (barcode included) via the
  companion label printer add-on.
- 🍱 **Portions** — split a batch (say, a big pan of lasagne) into up to 24 portions on one item.
  Each portion gets its own sub-code and sticker (`AB12-1`, `AB12-2`, …); scanning one marks exactly
  that portion eaten, and the last portion completes the item automatically.
- 🗂️ **Inspector drawer** — on desktop an item opens in a side drawer (the list stays visible and
  clickable); on mobile everything remains a bottom sheet. History and the templates manager use the
  same drawer.
- 📷 **Barcode scanning** — scan your own sticker to instantly find an item, or scan a retail barcode
  to add a new grocery product with its name/photo/size pre-filled.
- 👤 **Who added what** — items remember who put them in, shown with their Home Assistant person avatar.
- ✅ **Finish items** as *eaten* or *tossed*, logged in a paginated history with who/when — with undo.
- 🔔 **Expiry notifications** — a persistent notification + event fires daily (time configurable) for
  anything expired or expiring soon.
- 🧹 **Clean-up mode** — clear out everything past its date in one tap.
- 📱 **Mobile-first panel** — built for using with your phone in hand, standing at the open fridge door.
- 🌐 **Fully local** — works with zero internet access; AI estimates, barcode lookups and the printer
  add-on are all optional.

## Screenshots

<table>
<tr>
<td width="50%">
<img src="screenshots/inventory-list.jpg" alt="Inventory list with location filters and expiry status">
<p align="center"><sub>The inventory panel — filter by location, see what's expiring at a glance.</sub></p>
</td>
<td width="50%">
<img src="screenshots/item-detail.jpg" alt="Item detail view with Eaten and Tossed actions">
<p align="center"><sub>Item detail — print a sticker, edit, or finish it as eaten/tossed.</sub></p>
</td>
</tr>
<tr>
<td width="50%">
<img src="screenshots/barcode-scanner.jpg" alt="Scanning a printed fridge label with the phone camera">
<p align="center"><sub>Scanning a Fridge Assistant label to instantly pull up that item.</sub></p>
</td>
<td width="50%">
<img src="screenshots/printed-labels.jpg" alt="Two printed stickers on food containers in the freezer">
<p align="center"><sub>Printed stickers (DYMO 99014) on containers in the freezer.</sub></p>
</td>
</tr>
</table>

## How it works

### Inventory model

Every item lives in one of four **locations** — `cupboard`, `fridge`, `freezer`, or `pantry` — and
belongs to one of two **kinds**. The cupboard is the everyday room-temperature spot and the pantry is
overflow or emergency stock; both use a template's room-temperature shelf life, so templates keep
three figures (fridge, freezer, room temperature). `location: auto` picks the cupboard, never the
pantry. The two kinds:

- 🥕 **ingredient** — a single product (milk, lettuce, cheese, ...)
- 🍲 **dish** — something prepared (leftovers, a home-cooked meal, ...)

Kind is derived from a set of 15 finer categories (vegetables, fruit, dairy, meat, fish, breakfast,
lunch, dinner, snack, bakery, sauces & spices, drinks, eggs, leftovers, other) but can always be
overridden per item. Prepared meals are categorised by the meal-time they're usually eaten at, so
the inventory can be filtered on e.g. "what dinners are in the freezer?".

### Item codes & stickers

Every item gets a unique 4-character code — two letters + two digits (e.g. `AB12`), with visually
ambiguous letters (I/O/Q) excluded so it always reads cleanly off a small sticker. The code format
(letters-first or digits-first) is configurable.

If the optional [Label Printer add-on](#optional-label-printer-add-on) is installed, a tap on 🏷️ prints
a sticker sized for a **DYMO 99014** label (54 × 101 mm) with the item name, a scannable Code 39 barcode
of the item code, the storage date, a bold "eat before" date, contents, and how much is in it ("500 g", "11").

### Portions

Cooked a big batch? Set a portion count when adding the item (or later, in the inspector) and the
batch stays **one item** in the list instead of three duplicates. Each portion gets its own sub-code
(`AB12-1`, `AB12-2`, …) with its own sticker and barcode, plus a `PORTION 1/3` line on the label.
Scanning a portion sticker in eat-mode marks exactly that portion as eaten (with per-portion undo);
eating or tossing the last open portion completes the whole item — as *tossed* only when every portion
was tossed, otherwise *eaten*. The inspector shows every portion's state (open / eaten by whom, when),
lets you eat, toss or reprint per portion, and resize the batch without disturbing consumed portions.

### Automatic expiry estimation

A seed database of 99 Dutch recipes/products (84 ingredients, 15 dishes) maps product names to
shelf-life in days, per location. Typing a name matches conservatively — an exact or near-exact
match is auto-suggested, but a loose one-word overlap is not (so "pizza" won't silently become
"cheese"), and negations like *"macaroni zonder vlees"* ("without meat") correctly exclude templates
that mention the excluded word. Every suggestion can be dismissed in favour of a manual date, a
different template, or an AI estimate.

Shop product titles are matched too: when a template's name or alias appears whole inside a
longer title, brand and marketing words are ignored and simple English plurals are folded, so
"M&S Organic Red Onions" finds *Red onion* and "Clearspring Silken & Smooth Tofu" finds
*Silken tofu* (the most specific name wins).

The full database is editable from the **📚 Templates** manager: built-in templates can be tweaked
(creating a personal override, restorable with one tap) or hidden entirely; you can also add your
own from scratch, with or without AI.

### AI estimates

For anything the database doesn't know, Fridge Assistant can ask an LLM for a conservative,
food-safety-minded shelf-life estimate (days in fridge / freezer / pantry), a category, an emoji, and
a short storage tip — all editable before you save. Two ways to run it:

1. **Your existing Home Assistant conversation agent** (e.g. an OpenAI/Anthropic/Gemini/Ollama
   integration) — auto-selected, skipping the intent-only default Assist agent.
2. **A direct OpenAI API key** in the integration's options, calling the API directly
   (default model `gpt-4o-mini`).

You can save any AI estimate as a reusable template with one tap.

### Barcode scanning

Tap the 📷 button next to add (➕) to open the scanner. It has two modes:

- **🔎 Search** — scan one of your own printed stickers and its item opens immediately.
- **🍽️ Eat** — scan your own stickers to mark each one *eaten* on the spot, without leaving the
  camera view (handy right after cooking, to clear out what you used).

Scanning a barcode that *isn't* one of your own labels is treated as a **retail barcode** (EAN/UPC):
Fridge Assistant looks it up first against products you've scanned before (works offline, for repeat
purchases), then against [Open Food Facts](https://world.openfoodfacts.org/) (free, no API key) to
pre-fill the name, category, size and photo of a new item — you just confirm the location and date.

Three detection tiers keep it working across devices:

1. The native `BarcodeDetector` API (Android / Chromium) for live camera scanning.
2. A bundled [ZXing](https://github.com/zxing-js/library) decoder, lazy-loaded only on devices without
   a native detector (notably iOS) — live camera and photo-capture both work.
3. A photo-capture button and manual code entry as an always-available fallback.

> **Note:** live camera scanning requires a secure context (HTTPS) — it works over Nabu Casa or your
> own TLS, but falls back to photo/manual entry over plain `http://`.

### Multi-user tracking & history

Every item remembers who added it (resolved from the Home Assistant user behind the action) and shows
their avatar — pulled from a linked `person` entity's photo, or coloured initials if there isn't one.

Finishing an item — 🍽️ **Eaten** or 🗑️ **Tossed** — moves it into a **paginated history** log (who,
what, when), reachable via 📜 in the top bar. Every finish action can be **undone**, restoring the item
with its original id and code so a physical sticker still matches. History is capped at the most recent
500 events (a rolling window) so storage stays bounded — but your *active* inventory is never purged
automatically; an item only leaves the fridge when you finish it yourself.

### Notifications

A daily check (time configurable, default 09:00) fires an event and a persistent notification listing
anything expired or expiring within your configured warning window (default 3 days) — split into
"past date" and "expiring soon". You can also trigger the check on demand.

### Mobile-first design

The panel is built to be used one-handed with your phone in hand, standing at the open fridge:

- A native Home Assistant hamburger menu is injected into the panel header (a full-page custom panel
  otherwise has no sidebar access on mobile).
- Safe-area insets (`env(safe-area-inset-*)`) keep controls clear of the notch and home indicator.
- 44px+ tap targets and 16px inputs (avoids iOS auto-zoom on focus).
- A thumb-reachable floating add (➕) and scan (📷) button, bottom-right.

## Unpack card

The integration also ships a dashboard card for putting a delivery away. It
lists the open lines of a to-do list (for example one filled from an online
grocery order), and for each product you either scan its barcode or tap its
line, then press **Cupboard**, **Fridge**, **Freezer** or **Pantry**. The
product's usual place is highlighted. The item is added with its barcode (so
it's recognised next time) and the line is counted down; finished lines are
ticked off and stay listed with where everything went, each with an undo.
With a `delivery_entity` (a timestamp sensor of the delivery window's start,
with a `delivery_window` attribute such as `20:00 - 21:00`) the card shows a
countdown to the delivery.

```yaml
type: custom:fridge-assistant-unpack-card
todo_entity: todo.ocado_delivery
delivery_entity: sensor.ocado_uk_deliveries_next_delivery   # optional
title: Unpack        # optional
notes: Ocado         # optional, saved on items that came from a line
```

For foods whose amount is tracked, a **How much** box is filled in before you
pick a place: the scanned product's size from Open Food Facts, a size in the
product's or line's name (`400g`, `4 x 400g`, `4 Jacket Potatoes`) or the
food's usual pack size. Change it (in the food's unit or a sensible other one —
`4` each potatoes are kept as grams) when it's wrong.

Open lines are grouped into the same supermarket aisles as the shopping list
(from the matched food's category, else its name), each with the food's
emoji; the Put away section folds away.

A line's description may hold JSON — `{"name": "<product title>", "qty": 2,
"location": "auto", "ordered": "<original, for a substitute>"}`; otherwise
the summary (`2 × Product`) is used. Live scanning needs HTTPS.

## Stock card

What's in one place — the pantry by default — grouped by supermarket aisle
like the shopping list, with home-cooked **Meals** and **Evie**'s food first. Tick
**Home-cooked meal** or **Evie's food** when adding to the fridge or freezer to
file it there. Evie's food is only used for recipes tagged Evie in Mealie, and
its labels say "Evie". One row per food (with a count when there's more than
one), showing how much is left and how long it keeps, plus a search box.

```yaml
type: custom:fridge-assistant-stock-card
location: pantry   # cupboard | fridge | freezer | pantry
title: Pantry      # optional
```

- **Tap a food** for **How many** / **How much** there is first (+ and − for
  things counted in pieces like oranges or sausage rolls, a number in g/kg or
  ml/l otherwise; a dish split into labelled tubs shows its portions), then
  **Eaten all** (finishes it, with Undo), **Tossed** and **Print label** (pick
  which portions), then **This week's meals**: the meals left in this week's
  Mealie plan that use it (when, and how much; "not needed" otherwise), its
  date and where to move it. The plan week starts on `week_start` (default
  `saturday`); meals marked made on `todo_entity` are left out.
- **Rename** with the pencil next to the name (with Undo). Items counted in the
  same row are renamed together. A cooked dish keeps "From <old name>" in its
  notes, so the meal plan still finds it as that recipe. Labels already printed
  still scan; print a new one to show the new name.
- **Scan** (barcode icon) a shop barcode or one of your labels: something in stock opens its
  popup (the one that runs out first); a new product opens an add form filled
  in from the barcode. The number can be typed if the camera can't read it.
- **Add** (plus icon) finds a food among the templates, or creates a new one.

Scan and Add float at the bottom right of the screen, so they stay in reach
however far down the list you are.

Everything added here goes to the card's location.

## Meal plan card

A card for one day of a [Mealie](https://mealie.io) meal plan (read through
Home Assistant's Mealie integration). It shows Breakfast, Lunch and Dinner,
each only when something is planned, with every recipe's picture and name;
plain notes are listed without a picture. Tap a meal for **Open in Mealie**
(the recipe in a new tab or the browser), **Made it**, which calls a script
with `{mealplan_id, slug, name, entry_type, date}` — for example one that
passes the recipe's ingredients to `fridge_assistant.consume_ingredients` —
and **Print label**, where you pick how many portions (containers) and
Freezer or Fridge; the cooked meal is added as a dish with that many portions
and a sticker is printed for each. A **What's going in** box names the
container — change it when only part of the meal is frozen ("Carbonara
sauce"); it's remembered per recipe for next time. Notes on the plan get an
**Eaten** button, which takes them out of stock with `consume_ingredients`.
A note with text is a small meal: the title names it ("Evie's breakfast") and
the text lists its ingredients one per line, written like recipe lines:

```
30 g oats
½ banana
1 tbsp peanut butter
100 ml oat milk
```

A note with only a title (in a breakfast, lunch or dinner slot) is one loose
ingredient ("Avocado", "40 g cannellini beans", "1 tin chickpeas"). Without an
amount it's one "each" (converted through the template's `per`), and only a
name of a word or two counts that way; a longer line or one that reads like a
dish ("Pumpkin, walnut and flaxseed porridge") is flagged on the shopping list
rather than guessed at.
A meal counts as made once `todo_entity` holds a line whose JSON description
has its `mealplan_id` and a `done` record; it then shows a tick.

```yaml
type: custom:fridge-assistant-meal-plan-card
day: 0                            # 0 = today, 1 = tomorrow, ...
mealie_url: http://mealie.local:9000
group: home                       # optional, Mealie group in recipe links
todo_entity: todo.planned_meals   # optional
script: script.cook_planned_meal  # optional
mealie_entry: 01ABC...            # optional, the Mealie config entry
label_location: freezer           # optional, Print label's default (or fridge)
```

Pictures load straight from Mealie, so the browser has to reach `mealie_url`.

## Shopping list card

A week of the Mealie meal plan as a shopping list in four sections: **Need**
(what the recipes use that stock doesn't cover, in the recipe's measures),
**Check** (covered by stock, but worth a look first: opened, an amount that
was only the usual pack size, used day to day — templates with `everyday:
true` — only just enough, going off before it's used, or not checked for a
month), **Have** and **Added** (in the basket). **Still there** on a Check row
confirms the amount (or corrects it) through `fridge_assistant/confirm_stock`;
a look in the last week settles it (going off before the meal included), so it
moves to Have.
When shopping ahead (a week that hasn't started), the meals still to come
before it get first claim on stock: their lines go to `stock_check` with
`reserved: true`, so a pepper Friday's dinner needs doesn't count as one
Saturday's can use.
Recipes that need tidying in Mealie (lines it couldn't read) are listed at
the top. Within each section ingredients are grouped into supermarket aisles
(from Mealie's food labels, else Fridge Assistant's category) with a
thumbnail: the product photo from the last pack scanned, else the food's
emoji. A bar shows how much of the shop is in the basket. Each section heading folds its section away (remembered on the device). Ingredients are summed per ingredient template in its unit, so two
recipes needing a pepper each with one in stock show 1 under Need and 1
under Have. Tap an ingredient for the meals it's for and **Added** / **Have**
buttons. Meals already made are left out, and notes on the plan count too:
each ingredient line of a note, or a loose ingredient in a note's title. Note
lines it can't read are listed with the recipes to tidy, linking to Mealie's
planner.

Fridge Assistant is the source of truth for what's in stock, so **Have** asks
how much you have and where it is, and adds it (`fridge_assistant/stock_have`)
— setting the food up first when it isn't tracked yet, e.g. 30 g of smoked
paprika, whose teaspoons then count as about 2.5 g each. When some is already
in stock, **Have** asks for the total instead (starting from what's recorded)
and sets the stock to it, as **Still there** does, rather than adding another
pack. On something in Have,
**Need** takes it back out (it was eaten after all). On something in Need,
**Skip** crosses it out for this shop (**Put back** undoes it): it stays in its
place but isn't counted, and lapses like an "Added" mark. The list follows stock
changes as they happen, and past days drop off after midnight. "Added"
marks are shared and lapse after a week.

```yaml
type: custom:fridge-assistant-shopping-card
mealie_entry: 01ABC...            # optional, the Mealie config entry
todo_entity: todo.planned_meals   # optional, where made meals are recorded
ignore: [water]                   # optional, foods never listed
week_start: saturday              # optional, the plan's weeks start on this day
plan_day: thursday                # optional, from this day the coming week shows
deadline_entity: sensor.ocado_uk_deliveries_next_edit_deadline   # optional countdown
delivery_entity: sensor.ocado_uk_deliveries_next_delivery        # optional, its window
```

The list covers one plan week (from today, for the week in progress), with
arrows to look at the week before or after.

With `deadline_entity` (a timestamp sensor: when the order stops taking
changes, e.g. the Ocado integration's next edit deadline) a box under the
title counts down to it, like the unpack card's delivery countdown:
"Finalise in 5 h 12 min — Order closes Thu 5 Nov, 23:12". It turns urgent in
the last two hours, says "Order finalised" once the deadline has passed, and
adds the delivery window when `delivery_entity` is set. It shows on the week
the order is for: the first plan week starting on or after the delivery day
(or the closing day without a delivery entity), so an order closing Thu 12
Nov for delivery Fri 13 Nov shows on the week from Sat 14 Nov.

`fridge_assistant/stock_check` (websocket) does the sums for any list of
recipe lines.

Automations can ask for the same **Need** and **Added** with
`fridge_assistant.shopping_need`, e.g. to warn before an order closes:

```yaml
action: fridge_assistant.shopping_need
data:
  start_date: "2026-11-14"
  end_date: "2026-11-20"
  todo_entity: todo.planned_meals    # optional
  unpack_todo: todo.ocado_delivery   # optional
response_variable: shop   # shop.need / shop.added: [{name, amount, meals}]
```

## Use it up card

For planning: what in Fridge Assistant should be used soon (going off within
`days`, opened, cooked leftovers) and the Mealie recipes that use it, best
matches first. Recipes are read from Mealie once a day and kept in the browser.

```yaml
type: custom:fridge-assistant-use-up-card
mealie_url: https://mealie.example
mealie_entry: 01ABC...   # optional
days: 10                 # optional
```

## Week plan card

The plan tab in one card: the week's Mealie plan with a day card for each day
(past days dimmed) and the same week arrows as the shopping list. Weeks are
named from the calendar week you're in (Last week, This week, Next week). A week
with nothing planned shows the Use it up suggestions instead; a planned week has
them a tap away at the bottom. Plan in Mealie opens Mealie's planner on the same
week, for adding and moving meals.

```yaml
type: custom:fridge-assistant-week-plan-card
mealie_url: https://mealie.example
mealie_entry: 01ABC...   # optional
week_start: saturday     # optional
todo_entity: todo.planned_meals
script: script.cook_planned_meal
days: 10                 # optional, for Use it up
```

## Amounts and recipe ingredients

An ingredient template can say how its stock is counted, so items know how
much is left: `amount_unit` (`g`, `ml`, `each`, or a count word like
`clove`), `pack_amount` (one pack, in that unit) and `per`, how recipe units
convert (`{"tbsp": 18, "can": 400}`), and optionally `density` (g per ml) so
spoons of something kept in grams convert; seasonings (category
`sauces_spices`) without one use a ground spice's (a teaspoon ≈ 2.5 g, salt
6 g). New items then start with their pack
size (or the amount given; a scanned `1.5 kg` converts directly), the item
details show what's left, and it can be corrected in the edit form.

Every item has one running total, its **amount** (`amount` + `amount_unit`):
that's what recipes take from and the shopping list checks. There's no
separate quantity: an older automation's `quantity` (`"500 g"`, `"11"`) is
read once as the starting amount and not stored. A food without a unit
counts in pieces (an ingredient starts at one); a dish without one is counted
by its **portions** — separately labelled tubs, each with its own sticker
code — rather than an amount. Giving a food a unit later recounts its items
in it.

`fridge_assistant.consume_ingredients` takes a recipe's lines out of stock:

```yaml
action: fridge_assistant.consume_ingredients
data:
  ingredients:
    - {food: plain flour, quantity: 300, unit: gram}
    - {food: white miso, quantity: 1.5, unit: tablespoon}
  factor: 1        # 0.5 when you made half
  dry_run: false   # true to see what would be taken
response_variable: used
```

Each line is matched to a template, converted, and taken from its items:
opened packs first, then fridge, cupboard, pantry, freezer, soonest expiry
first. Items that run out are completed as eaten. The response lists every
line with a status (`taken`, `short`, `untracked`, `not_in_stock`,
`no_quantity`, `negligible`, `no_conversion`, `no_amount_tracked`) and what
was taken from which item. Metric units convert on their own; a kitchen
measure needs a `per` entry, so nothing is guessed.

## Language

Fridge Assistant follows a simple rule everywhere — panel, printed labels, AI prompts, and the daily
expiry notification: **Dutch if Home Assistant's language is Dutch, English for anything else.**
There's no third language and no silent fallback to Dutch for an unconfigured or unrecognized
language — only nl/en text ships, and everything else resolves to English.

The panel reads the current user's Home Assistant frontend language (so two people in the same
household can each see their own language); server-rendered text (printed labels, the daily
notification, AI prompts) reads Home Assistant's system-configured language, since those aren't tied
to a specific browser session.

> The 99-recipe shelf-life database itself (product names, storage tips) is Dutch content — a
> different kind of project than UI translation — and isn't translated by this rule.

## Installation

### Via HACS (custom repository)

Fridge Assistant isn't in the default HACS store, so add it as a custom repository:

1. HACS → **Integrations** → ⋮ → **Custom repositories**.
2. Add `https://github.com/MaxGramser/fridge_assistant`, category **Integration**.
3. Install **Fridge Assistant**, then restart Home Assistant.
4. **Settings → Devices & Services → Add Integration → Fridge Assistant**.
5. Open **Koelkast** in the sidebar.

### Manual

Copy `custom_components/fridge_assistant` into your Home Assistant `config/custom_components/`
directory, restart Home Assistant, and follow steps 4–5 above.

## Configuration

All options live under **Settings → Devices & Services → Fridge Assistant → Configure**:

| Option | Default | Description |
|---|---|---|
| Warn this many days before expiry | `3` | How many days ahead "expiring soon" starts. |
| Enable AI estimates | on | Turn AI shelf-life estimation on/off. |
| AI conversation agent | *(auto)* | Which `conversation.*` agent to use. Leave empty to auto-pick an LLM agent. |
| OpenAI API key | *(none)* | If set, estimates call OpenAI directly instead of a conversation agent. |
| OpenAI model | `gpt-4o-mini` | Model used for direct API calls. |
| Item code format | letters-first (`AB12`) | Or digits-first (`12AB`). |
| Enable notifications | on | Toggle the daily expiry notification. |
| Daily check time | `09:00` | When the daily expiry check runs. |
| Enable label printer | off | Turn on once the [add-on](#optional-label-printer-add-on) is installed. |
| Label Printer add-on URL | `http://local-label-printer:8000` | Only change if you renamed/moved the add-on. |
| Copies per print | `1` | How many stickers to print per tap. |

## Services

All services live under the `fridge_assistant` domain and can be called from automations, scripts, or
Developer Tools → Actions.

| Service | Description | Key fields |
|---|---|---|
| `fridge_assistant.add_item` | Add an item. Expiry is estimated automatically from contents + location if not given. `location: auto` puts it where its template keeps longest (cupboard, fridge or freezer). | `name`, `contents`, `location`, `added_date`, `expiry_date`, `amount`, `amount_unit`, `portions` |
| `fridge_assistant.update_item` | Update fields on an existing item. | `id`, *(any item field)* |
| `fridge_assistant.remove_item` | Delete an item outright (no history entry). | `id` |
| `fridge_assistant.complete_item` | Finish an item as eaten or tossed — logged to history with who/when. | `id`, `action` (`eaten` / `tossed`) |
| `fridge_assistant.eat_portion` | Mark one portion eaten/tossed; the last portion completes the item. | `id` or `code` (`AB12-2` picks that portion), `portion`, `action` |
| `fridge_assistant.remove_expired` | Clear out everything past its date in one call. | — |
| `fridge_assistant.estimate` | Ask AI to estimate shelf life for a product name. | `name` |
| `fridge_assistant.add_template` | Add or update a template in the shelf-life database. | `name`, *(template fields)* |
| `fridge_assistant.print_sticker` | Render and print a label via the add-on. | `id` |
| `fridge_assistant.run_check` | Run the expiry check immediately (event + notification). | — |

## Sensors

Three sensors are created per config entry:

- **Total items** — count of everything currently in the inventory.
- **Expiring soon** — count of items within the warning window (not yet past date).
- **Expired** — count of items already past their date.

Both expiry sensors expose the matching item list (code, name, days left, ...) as attributes.

## Optional: Label Printer add-on

The integration works completely without a printer — stickers are cosmetic. If you want physical
labels, install the companion **Label Printer** add-on alongside it. It now lives in its own
repository: **[MaxGramser/label-printer-addon](https://github.com/MaxGramser/label-printer-addon)**.
Add that URL under *Settings → Add-ons → Add-on store → ⋮ → Repositories*, install *Label Printer*,
and pick which label roll is loaded (by DYMO part number or Zebra size).

- Generic by design: it accepts any PNG/PDF over HTTP and prints it via CUPS — the integration does
  all the rendering, so the add-on itself has no Fridge Assistant-specific logic.
- Auto-detects **DYMO LabelWriter** and **Zebra** printers over USB, side by side.
- Tested hardware: **DYMO LabelWriter 400/450/550** with **99014** labels (54 × 101 mm) and a
  **Zebra ZD220D** with 104 × 159 mm shipping labels.

After installing, set **Enable label printer** in this integration's options (and adjust the add-on
URL if yours differs — an add-on installed from the repository gets a hostname like
`http://xxxxxxxx-label-printer:8000`, shown on the add-on's page).

## Data & privacy

- All inventory data, templates, and history are stored **locally** in Home Assistant's own storage —
  nothing leaves your network for normal use.
- **AI estimates** send only the product name to your chosen conversation agent or directly to OpenAI
  (if you've configured an API key) — whichever provider you already use for that agent.
- **Retail barcode scanning** sends the scanned barcode number to the free
  [Open Food Facts](https://world.openfoodfacts.org/) API (server-side, from Home Assistant Core, not
  your browser) to resolve a product name/photo. This only happens when you scan a barcode that isn't
  one of your own labels. Nothing else about your inventory is sent.
- The printer add-on communicates only on your local network.

## Known limitations

- Only Dutch and English exist (see [Language](#language)) — the 99-recipe database's product names
  and notes stay Dutch regardless of the UI language.
- Live camera barcode scanning requires a secure context (HTTPS); it degrades gracefully to
  photo-capture or manual entry otherwise.
- The label printer add-on has been tested against DYMO LabelWriter 400/450/550 (99014 labels) and a
  Zebra ZD220D (104 × 159 mm); other CUPS-supported label printers may work but are unverified.

## Architecture (for contributors)

```
custom_components/fridge_assistant/
├── __init__.py          # setup, static paths, panel registration, daily check scheduling
├── config_flow.py        # config + options flow
├── const.py               # locations, categories, kinds, option keys & defaults
├── store.py                # persisted data layer: items, templates, history, matching logic
├── coordinator.py          # runtime object: options, notifications, expiry checks
├── services.py              # fridge_assistant.* services
├── websocket_api.py          # WebSocket API backing the panel (live state, mutations)
├── ai.py                       # AI shelf-life estimation (conversation agent / OpenAI)
├── products.py                  # retail barcode lookup (Open Food Facts)
├── codes.py                       # item code generation
├── label_render.py                  # Pillow-based DYMO label rendering (no HA imports)
├── brand_render.py                    # generates the icon/logo artwork in brands/
├── printer.py                          # renders + posts labels to the add-on
├── panel/                    # the mobile-first custom panel — native ES modules, no build step
│   ├── fridge-assistant-panel.js  # entry: custom element, shell, list, filters
│   ├── strings.js                 # all nl/en UI strings + label maps
│   ├── styles.js                  # all CSS (injected into the shadow root)
│   ├── lib/                       # format helpers + modal/drawer/toast surfaces
│   ├── views/                     # one module per view (inspector, add, scanner, …)
│   └── vendor/zxing.min.js        # bundled barcode decoder for iOS/Safari
└── data/
    ├── seed_templates.json                   # the 99-template shelf-life database
    └── fonts/                                  # bundled fonts for label rendering

brands/                       # icon/logo assets (Home Assistant brands format)
```

The optional, generic CUPS-based print add-on lives in its own repository:
[MaxGramser/label-printer-addon](https://github.com/MaxGramser/label-printer-addon).

Backend changes require a full Home Assistant restart (`ha core restart`) — a config entry reload does
not re-import Python modules. Frontend (`panel.js`) and label design changes only need a browser/app
hard-refresh.

## License

MIT
