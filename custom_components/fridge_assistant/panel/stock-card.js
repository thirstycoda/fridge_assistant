/* Fridge Assistant — stock card.
 *
 * Everything in stock in one place (the pantry, by default), grouped by
 * supermarket aisle like the shopping list and unpack cards. Tap a food to
 * set how many / how much there is, eat, toss, print its label, change its
 * name, date or place. Scan a shop barcode or a printed label to open the same popup;
 * a barcode that isn't in stock opens an add form filled in from the product.
 * Add finds a food from the templates (or makes a new one).
 *
 *   type: custom:fridge-assistant-stock-card
 *   location: pantry        # cupboard | fridge | freezer | pantry
 *   title: Pantry           # optional
 */

const VER = new URL(import.meta.url).search;
const { STOCK_GROUPS, aisleOf, stockGroupOf, foodEmoji } = await import(new URL(`./lib/food-look.js${VER}`, import.meta.url));
const { fmtAmount, esc } = await import(new URL(`./lib/format.js${VER}`, import.meta.url));

const WS = "fridge_assistant";
/* Where cooked meals are kept: the add form asks if it is one. */
const LEFTOVER_PLACES = ["freezer", "fridge"];
const LOCATIONS = [
  { key: "cupboard", label: "Cupboard", in: "in the cupboard", icon: "mdi:cupboard-outline" },
  { key: "fridge", label: "Fridge", in: "in the fridge", icon: "mdi:fridge-outline" },
  { key: "freezer", label: "Freezer", in: "in the freezer", icon: "mdi:snowflake" },
  { key: "pantry", label: "Pantry", in: "in the pantry", icon: "mdi:basket-outline" },
];
const LOC = Object.fromEntries(LOCATIONS.map((l) => [l.key, l]));
const OWN_CODE_RE = /^([A-Z]{2}\d{2}|\d{2}[A-Z]{2})(?:-(\d{1,2}))?$/;
/* Labels carry a QR of a Home Assistant tag link (…/tag/fa-AB12-3); take the
 * item code out of it so a QR reads the same as the typed code. */
const tagCode = (raw) => {
  const m = /\/tag\/fa-([A-Za-z0-9-]+)/i.exec(String(raw || ""));
  return m ? m[1] : String(raw || "");
};
const BASE_UNIT = { kg: ["g", 1000], l: ["ml", 1000], cl: ["ml", 10] };
const ANY_UNITS = ["each", "g", "kg", "ml", "l"];
const PRINT_REASONS = {
  printer_disabled: "Label printing is turned off in Fridge Assistant.",
  printer_not_connected: "The label printer isn't connected.",
  render_failed: "Couldn't draw the label.",
};

/* ---- helpers -------------------------------------------------------------- */

const UNIT_NAMES = { kg: "kg", g: "g", gram: "g", grams: "g", ml: "ml", cl: "cl", l: "l", litre: "l", litres: "l", liter: "l", liters: "l", ltr: "l" };

/* A pack size from product data or a name: "4 x 400g" -> 1600 g, "1L" -> 1 l,
 * "Pack of 6" -> 6 each. */
function parseSize(text) {
  const t = String(text || "").toLowerCase().replace(/(\d),(\d)/g, "$1.$2");
  let m = /(\d+)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(kg|g|ml|cl|l|litres?|liters?|ltr)\b/.exec(t);
  if (m) return { quantity: Number(m[1]) * Number(m[2]), unit: UNIT_NAMES[m[3]] };
  m = /(\d+(?:\.\d+)?)\s*(kg|g|grams?|ml|cl|l|litres?|liters?|ltr)\b/.exec(t);
  if (m) return { quantity: Number(m[1]), unit: UNIT_NAMES[m[2]] };
  m = /pack of (\d+)\b/.exec(t) || /(?:^|\s)(\d{1,2})\s+(?:pack\s+)?[a-z]/.exec(t);
  if (m && Number(m[1]) > 1 && Number(m[1]) <= 30) return { quantity: Number(m[1]), unit: "each" };
  return null;
}

/* Units an amount for this template can be typed in. */
function amountUnits(tpl) {
  if (!tpl || !tpl.amount_unit) return ANY_UNITS;
  const family = (u) => (u === "g" || u === "kg" ? ["g", "kg"] : u === "ml" || u === "l" ? ["ml", "l"] : [u]);
  const out = [...family(tpl.amount_unit)];
  for (const k of Object.keys(tpl.per || {})) {
    if (["g", "ml"].includes(k)) out.push(...family(k));
    else if (["each", "can", "tin", "pot", "block", "pack", "bottle", "jar"].includes(k)) out.push(k);
  }
  return [...new Set(out)];
}

/* kg/l typed in are stored as g/ml. */
function toBase(amount, unit) {
  const b = BASE_UNIT[unit];
  return b ? { amount: Math.round(amount * b[1] * 100) / 100, unit: b[0] } : { amount, unit };
}

function daysText(dl) {
  if (dl == null) return "";
  if (dl < 0) return "Expired";
  if (dl === 0) return "Today";
  if (dl === 1) return "Tomorrow";
  if (dl < 14) return `${dl} days`;
  if (dl < 60) return `${Math.round(dl / 7)} weeks`;
  if (dl < 730) return `${Math.round(dl / 30.4)} months`;
  return `${Math.round(dl / 365)} years`;
}

function fmtDay(iso) {
  if (!iso) return "";
  const d = new Date(`${iso}T12:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
}

const byExpiry = (a, b) => (a.days_left == null) - (b.days_left == null) || (a.days_left ?? 0) - (b.days_left ?? 0)
  || String(a.added_date || "").localeCompare(String(b.added_date || ""));
/* One row per food *and* name: two dishes linked to the same template
 * ("Evie's Lentil Ragu" and "Lentil Bolognese") stay apart, so tapping one
 * can't take out the other. */
const groupKey = (i) => `${i.template_id || ""}|${normName(i.name)}`;
const portionsOf = (i) => (Array.isArray(i.portions) && i.portions.length ? i.portions : [{ n: 1, status: "open" }]);
const openPortions = (i) => portionsOf(i).filter((p) => p.status === "open").map((p) => p.n);
const normName = (s) => String(s || "").trim().toLowerCase().replace(/\s+/g, " ");
/* What to change on an item to rename it. The contents follow when they only
 * repeat the name. A cooked dish keeps "From <old name>" in its notes, which is
 * how the meal plan still finds it as that recipe. */
function renameChanges(it, from, to) {
  const changes = { name: to };
  if (it.contents && normName(it.contents) === normName(from)) changes.contents = to;
  if (it.kind === "dish" && normName(from) !== normName(to) && !normName(it.notes).includes(`from ${normName(from)}`)) {
    changes.notes = [`From ${from}`, it.notes || ""].filter(Boolean).join(" — ");
  }
  return changes;
}
const realEmoji = (e) => (e && e !== "🍽️" ? e : null);

function makeDetector() {
  const wanted = ["ean_13", "ean_8", "upc_a", "upc_e", "code_39", "code_128", "qr_code"];
  return window.BarcodeDetector.getSupportedFormats()
    .then((sup) => wanted.filter((f) => sup.includes(f)))
    .catch(() => null)
    .then((formats) => (formats && formats.length ? new window.BarcodeDetector({ formats }) : new window.BarcodeDetector()));
}

let zxingPromise = null;
function loadZXing() {
  if (window.ZXing) return Promise.resolve(window.ZXing);
  if (!zxingPromise) {
    zxingPromise = new Promise((resolve) => {
      const s = document.createElement("script");
      s.src = "/fridge_assistant_static/zxing.min.js";
      s.onload = () => resolve(window.ZXing || null);
      s.onerror = () => resolve(null);
      document.head.appendChild(s);
    });
  }
  return zxingPromise;
}

/* ---- styles --------------------------------------------------------------- */

const STYLE = `
  :host { --r: 14px; }
  [hidden] { display: none !important; }
  /* No cards: the title, search and aisle sections sit on the page itself
   * (aisle headings and row dividers do the separating). Room at the bottom
   * so the floating buttons don't sit on the last row. */
  :host { display: block; padding: 4px 4px 76px; }
  .bar { padding: 4px 0 0; }
  .aisle { margin-top: 20px; }
  .aisle .row:last-child { border-bottom: none; }
  button { font: inherit; cursor: pointer; color: var(--primary-text-color); background: none; border: none; padding: 0; }
  button:disabled { opacity: .45; cursor: default; }
  .btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; border-radius: 12px;
    padding: 10px 14px; border: 1px solid var(--divider-color); background: var(--card-background-color); font-weight: 500; }
  .btn ha-icon { --mdc-icon-size: 20px; }
  .btn.primary { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: transparent; }
  .btn.danger { background: var(--error-color, #db4437); color: #fff; border-color: transparent; }
  .btn.soft { background: var(--secondary-background-color); border-color: transparent; }
  .btn.icon { width: 44px; height: 44px; padding: 0; flex: 0 0 auto; }

  .head { display: flex; align-items: center; gap: 8px; }
  .title { flex: 1 1 auto; font-size: 20px; font-weight: 600; line-height: 1.2; }
  .sub { font-size: 14px; font-weight: 400; color: var(--secondary-text-color); }
  .search { position: relative; margin-top: 0; }
  .search ha-icon { position: absolute; left: 12px; top: 50%; transform: translateY(-50%); --mdc-icon-size: 20px; color: var(--secondary-text-color); }
  input, select { font: inherit; color: var(--primary-text-color); background: var(--card-background-color);
    border: 1px solid var(--divider-color); border-radius: 12px; padding: 10px 12px; box-sizing: border-box; min-width: 0; }
  input:focus, select:focus { outline: 2px solid var(--primary-color); outline-offset: -1px; }
  .search input { width: 100%; padding-left: 40px; background: var(--secondary-background-color); border-color: transparent; }

  .aisle-h { display: flex; align-items: center; gap: 6px; margin-top: 0; padding: 0 2px 4px; font-size: 12px; font-weight: 600;
    text-transform: uppercase; letter-spacing: .05em; color: var(--secondary-text-color);
    border-bottom: 2px solid color-mix(in srgb, var(--tint) 45%, transparent); }
  .list { display: flex; flex-direction: column; }
  .row { display: flex; align-items: center; gap: 12px; width: 100%; text-align: left; padding: 9px 4px;
    border-bottom: 1px solid color-mix(in srgb, var(--divider-color) 60%, transparent); }
  .row:last-child { border-bottom: none; }
  .row:hover { background: color-mix(in srgb, var(--secondary-background-color) 70%, transparent); }
  .th { width: 40px; height: 40px; flex: 0 0 40px; border-radius: 12px; display: flex; align-items: center; justify-content: center;
    font-size: 22px; background: color-mix(in srgb, var(--tint) 20%, transparent); overflow: hidden; }
  .th img { width: 100%; height: 100%; object-fit: contain; background: #fff; }
  .th.big { width: 56px; height: 56px; flex-basis: 56px; font-size: 30px; border-radius: 16px; }
  .info { flex: 1 1 auto; min-width: 0; }
  .nm { font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .nm .x { margin-left: 6px; font-size: 12px; font-weight: 600; padding: 1px 7px; border-radius: 10px;
    background: var(--secondary-background-color); color: var(--secondary-text-color); }
  .amt { font-size: 13px; color: var(--secondary-text-color); margin-top: 1px; }
  .days { flex: 0 0 auto; font-size: 13px; color: var(--secondary-text-color); white-space: nowrap; }
  .days.soon { color: var(--warning-color, #f59f00); font-weight: 600; }
  .days.expired { color: var(--error-color, #db4437); font-weight: 600; }
  .empty { margin: 6px 4px 4px; padding: 0 12px; color: var(--secondary-text-color); }

  dialog { border: none; padding: 0; border-radius: 22px; width: min(440px, calc(100vw - 32px)); max-width: none;
    max-height: min(88vh, 760px); background: var(--card-background-color, #fff); color: var(--primary-text-color);
    box-shadow: 0 12px 40px rgba(0,0,0,.3); overflow: hidden; }
  dialog[open] { display: flex; flex-direction: column; }
  dialog::backdrop { background: rgba(0,0,0,.45); }
  @media (max-width: 600px) {
    dialog { width: 100vw; margin: auto 0 0 0; border-radius: 22px 22px 0 0; max-height: 90vh; }
  }
  .dbody { padding: 18px 18px 20px; overflow-y: auto; }
  .dhead { display: flex; align-items: center; gap: 12px; }
  .dhead .info .nm { font-size: 18px; font-weight: 600; white-space: normal; }
  .dhead .amt { font-size: 14px; }
  .dhead .info .nm.edit { display: flex; align-items: center; gap: 2px; }
  .dhead .info .nm.edit > span { min-width: 0; overflow-wrap: anywhere; }
  .ren { flex: 0 0 auto; width: 36px; height: 36px; border-radius: 50%; display: inline-flex; align-items: center;
    justify-content: center; color: var(--secondary-text-color); }
  .ren ha-icon { --mdc-icon-size: 18px; }
  .ren:hover { background: var(--secondary-background-color); }
  .close { flex: 0 0 auto; align-self: flex-start; width: 36px; height: 36px; border-radius: 50%; display: flex;
    align-items: center; justify-content: center; color: var(--secondary-text-color); }
  .close:hover { background: var(--secondary-background-color); }
  .pager { display: flex; align-items: center; justify-content: center; gap: 10px; margin-top: 12px;
    font-size: 13px; color: var(--secondary-text-color); }
  .pager button { width: 32px; height: 32px; border-radius: 50%; background: var(--secondary-background-color); display: flex;
    align-items: center; justify-content: center; }
  .acts { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 18px; }
  .acts .btn { padding: 14px 10px; flex-direction: column; gap: 4px; border-radius: 16px; }
  .acts .btn ha-icon { --mdc-icon-size: 24px; }
  .acts.one { grid-template-columns: 1fr; margin-top: 12px; }
  .acts.one .btn { flex-direction: row; gap: 8px; padding: 14px; font-size: 16px; }
  .minor { display: flex; justify-content: center; flex-wrap: wrap; gap: 2px; margin-top: 6px; }
  .minor button { display: inline-flex; align-items: center; gap: 4px; padding: 8px 10px; border-radius: 10px;
    background: none; border: none; color: var(--secondary-text-color); font: inherit; font-size: 13px; cursor: pointer; }
  .minor button ha-icon { --mdc-icon-size: 18px; }
  .minor button:disabled { opacity: .5; }
  .uses { margin-top: 10px; padding: 10px 2px 2px; border-top: 1px solid var(--divider-color); }
  .uses-h { font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .05em; color: var(--secondary-text-color); margin-bottom: 4px; }
  .uses-none { font-size: 14px; color: var(--secondary-text-color); padding: 2px 0 4px; }
  .use { display: grid; grid-template-columns: 1fr auto; column-gap: 12px; padding: 6px 0;
    border-bottom: 1px solid color-mix(in srgb, var(--divider-color) 60%, transparent); }
  .use:last-of-type { border-bottom: none; }
  .use-when { grid-column: 1 / -1; font-size: 12px; color: var(--secondary-text-color); }
  .use-meal { font-size: 15px; }
  .use-qty { font-size: 15px; font-weight: 600; white-space: nowrap; }
  .uses-sum { font-size: 13px; color: var(--secondary-text-color); padding: 4px 0 2px; }
  .uses-sum b { color: var(--error-color); font-weight: 600; }
  .hero { margin-top: 14px; padding: 12px 14px 14px; border-radius: 16px; background: var(--secondary-background-color); text-align: center; }
  .hero-lbl { font-size: 13px; color: var(--secondary-text-color); margin-bottom: 4px; }
  .hero .step.big { padding: 0; }
  .hero .step button { background: var(--card-background-color); }
  .total.big { justify-content: center; gap: 8px; }
  .total.big input { width: 130px; font-size: 28px; padding: 8px 10px; text-align: center; }
  .total.big select { font-size: 16px; padding: 10px; }
  .facts { margin-top: 18px; border-top: 1px solid var(--divider-color); }
  .fact { display: flex; align-items: center; gap: 10px; padding: 10px 0; border-bottom: 1px solid var(--divider-color); min-height: 40px; }
  .fact > span { flex: 1 1 auto; color: var(--secondary-text-color); }
  .fact input[type=date] { padding: 6px 10px; }
  .step { display: flex; align-items: center; gap: 4px; }
  .step button { width: 34px; height: 34px; border-radius: 50%; background: var(--secondary-background-color); display: flex;
    align-items: center; justify-content: center; }
  .step b { min-width: 28px; text-align: center; }
  .step.big { justify-content: center; gap: 18px; padding: 8px 0; }
  .step.big button { width: 52px; height: 52px; }
  .step.big button ha-icon { --mdc-icon-size: 26px; }
  .step.big b { font-size: 32px; min-width: 56px; }
  .step button:disabled { opacity: .4; }
  .total { display: flex; align-items: center; gap: 6px; }
  .total input { width: 84px; padding: 6px 10px; text-align: right; }
  .total select { padding: 6px 8px; }
  .chips { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
  .chip { display: inline-flex; align-items: center; gap: 4px; padding: 6px 10px; border-radius: 16px; font-size: 13px;
    background: var(--secondary-background-color); }
  .chip ha-icon { --mdc-icon-size: 16px; }
  .q { margin-top: 18px; font-weight: 600; }
  .field { display: flex; flex-direction: column; gap: 6px; margin-top: 14px; }
  .field label { font-size: 13px; color: var(--secondary-text-color); }
  .inrow { display: flex; gap: 8px; }
  .tick { display: flex; align-items: center; gap: 10px; min-height: 44px; margin-top: 10px; cursor: pointer; }
  .tick input { width: 20px; height: 20px; margin: 0; accent-color: var(--primary-color); }
  .inrow input { flex: 1 1 auto; }
  .big-in { font-size: 22px; text-align: center; }
  .hint { font-size: 13px; color: var(--secondary-text-color); margin-top: 6px; }
  .foot { display: flex; gap: 10px; margin-top: 20px; }
  .foot .btn { flex: 1 1 0; padding: 12px; }
  .checks { display: flex; flex-direction: column; margin-top: 10px; }
  .checks label { display: flex; align-items: center; gap: 10px; padding: 10px 2px; border-bottom: 1px solid var(--divider-color); }
  .checks input { width: 20px; height: 20px; accent-color: var(--primary-color); }
  .tlist { display: flex; flex-direction: column; margin-top: 8px; max-height: 50vh; overflow-y: auto; }
  .tlist .row { padding: 8px 4px; }
  .tlist .th { width: 34px; height: 34px; flex-basis: 34px; font-size: 19px; border-radius: 10px; }
  .cam { position: relative; margin-top: 14px; border-radius: 16px; overflow: hidden; background: #000; aspect-ratio: 4 / 3; }
  .cam video { width: 100%; height: 100%; display: block; object-fit: cover; }
  .cam .frame { position: absolute; left: 8%; right: 8%; top: 30%; bottom: 30%; border: 2px solid rgba(255,255,255,.9);
    border-radius: 12px; pointer-events: none; box-shadow: 0 0 0 999px rgba(0,0,0,.25); }
  .sst { margin-top: 10px; min-height: 1.3em; color: var(--secondary-text-color); font-size: 14px; }
  .sst.bad { color: var(--error-color, #db4437); }
  .linkbtn { color: var(--primary-color); font-weight: 500; padding: 6px 0; }

  .fabs { display: none; position: fixed; margin: 0; padding: 0; border: none; background: transparent; overflow: visible;
    inset: auto calc(16px + env(safe-area-inset-right, 0px)) calc(16px + env(safe-area-inset-bottom, 0px)) auto;
    align-items: center; gap: 12px; }
  .fabs:popover-open { display: flex; }
  @supports not selector(:popover-open) { .fabs { display: flex; z-index: 5; } }
  .fab { display: flex; align-items: center; justify-content: center; padding: 0; width: 56px; height: 56px;
    border-radius: 16px; border: none; box-shadow: 0 3px 10px rgba(0,0,0,.3); }
  .fab ha-icon { --mdc-icon-size: 26px; }
  .fab.primary { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .fab.mini { width: 48px; height: 48px; border-radius: 14px; background: var(--card-background-color); }
  .fab.mini ha-icon { --mdc-icon-size: 22px; }

  /* Above the floating buttons. */
  .toast { position: fixed; inset: auto 0 calc(88px + env(safe-area-inset-bottom, 0px)) 0; margin: 0 auto; width: max-content; max-width: calc(100vw - 32px);
    border: none; border-radius: 14px; padding: 12px 14px 12px 16px; background: #323232; color: #fff;
    box-shadow: 0 6px 20px rgba(0,0,0,.3); display: none; align-items: center; gap: 14px; font-size: 14px; }
  .toast:popover-open, .toast.inline { display: flex; }
  .toast.inline { position: static; margin: 12px 0 0; width: auto; }
  .toast.bad { background: var(--error-color, #b3261e); }
  .toast button { color: #8ab4f8; font-weight: 600; text-transform: uppercase; font-size: 13px; letter-spacing: .03em; }
  .toast.bad button { color: #fff; }
`;

/* ---- card ----------------------------------------------------------------- */

class FridgeAssistantStockCard extends HTMLElement {
  static getStubConfig() { return { location: "pantry" }; }

  setConfig(config) {
    const location = (config && config.location) || "pantry";
    if (!LOC[location]) throw new Error("location must be cupboard, fridge, freezer or pantry");
    this._config = { title: LOC[location].label, week_start: "saturday", todo_entity: "todo.planned_meals", ...config, location };
    this._q = this._q || "";
    if (this.shadowRoot) this._renderAll();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (!this.shadowRoot) { this._build(); this._showFabs(this.isConnected); }
    if (first || !this._unsub) this._subscribe();
  }

  getCardSize() { return 8; }

  connectedCallback() {
    if (this._hass && !this._unsub) this._subscribe();
    this._showFabs(true);
    if (!this._onNav) this._onNav = () => setTimeout(() => this._deepLink(), 0);
    window.addEventListener("location-changed", this._onNav);
    window.addEventListener("popstate", this._onNav);
  }

  disconnectedCallback() {
    if (this._onNav) {
      window.removeEventListener("location-changed", this._onNav);
      window.removeEventListener("popstate", this._onNav);
    }
    this._showFabs(false);
    this._stopCamera();
    if (this._unsub) { this._unsub.then((u) => u && u()).catch(() => {}); this._unsub = null; }
  }

  /* ---- data ---------------------------------------------------------------- */

  _subscribe() {
    if (!this._hass || !this._config || this._unsub || !this.isConnected) return;
    this._unsub = this._hass.connection.subscribeMessage((msg) => {
      this._state = msg;
      this._tplById = new Map((msg.templates || []).map((t) => [t.id, t]));
      this._renderList();
      this._deepLink();
      if (this._dlg && this._dlg.mode === "item") {
        // Don't redraw under a half-typed amount or a label choice.
        if (this._item(this._dlg.id)) { if (!this._dlg.sub || this._dlg.sub === "toss") this._renderDlg(); }
        else if (!this._busy) this._closeDlg();
      }
    }, { type: `${WS}/subscribe` }).catch((err) => {
      this._unsub = null;
      this._toast(`Couldn't load Fridge Assistant: ${err.message || err}`, { bad: true });
      return null;
    });
  }

  _ws(type, payload = {}) { return this._hass.callWS({ type: `${WS}/${type}`, ...payload }); }

  _items() { return (this._state && this._state.items) || []; }
  _item(id) { return this._items().find((i) => i.id === id) || null; }
  _tpl(id) { return (id && this._tplById && this._tplById.get(id)) || null; }

  /* Rows: same food in this place is one row with a count. */
  _groups() {
    const map = new Map();
    for (const it of this._items()) {
      if (it.location !== this._config.location) continue;
      const k = groupKey(it);
      if (!map.has(k)) map.set(k, []);
      map.get(k).push(it);
    }
    return [...map.entries()].map(([key, items]) => {
      items.sort(byExpiry);
      const first = items[0];
      const tpl = this._tpl(first.template_id);
      const name = first.name || (tpl && tpl.name) || "?";
      const aisle = stockGroupOf({ category: first.category || (tpl && tpl.category), name, kind: first.kind, location: first.location });
      const units = new Set(items.map((i) => (i.amount == null ? null : i.amount_unit || "each")));
      const openN = items.reduce((s, i) => s + openPortions(i).length, 0);
      const amount = units.size === 1 && !units.has(null)
        ? fmtAmount(items.reduce((s, i) => s + Number(i.amount || 0), 0), [...units][0])
        : items.some((i) => portionsOf(i).length > 1) ? `${openN} portion${openN === 1 ? "" : "s"}` : "";
      return {
        key, items, name, aisle, amount, first,
        photo: (items.find((i) => i.photo) || {}).photo || "",
        emoji: realEmoji(first.emoji) || realEmoji(tpl && tpl.emoji) || foodEmoji(name) || aisle.emoji,
        search: [name, ...items.map((i) => `${i.name} ${i.contents || ""}`), ...((tpl && tpl.aliases) || [])].join(" ").toLowerCase(),
      };
    });
  }

  _look(item) {
    const tpl = this._tpl(item.template_id);
    const name = item.name || (tpl && tpl.name) || "";
    const aisle = stockGroupOf({ category: item.category || (tpl && tpl.category), name, kind: item.kind, location: item.location });
    return { aisle, emoji: realEmoji(item.emoji) || realEmoji(tpl && tpl.emoji) || foodEmoji(name) || aisle.emoji };
  }

  _thumb(photo, emoji, tint, big) {
    return `<span class="th${big ? " big" : ""}" style="--tint:${tint}">${photo
      ? `<img src="${esc(photo)}" alt="" loading="lazy">` : esc(emoji)}</span>`;
  }

  /* ---- list ---------------------------------------------------------------- */

  _build() {
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `<style>${STYLE}</style>
      <div class="bar">
        <div class="search"><ha-icon icon="mdi:magnify"></ha-icon>
          <input id="q" type="search" placeholder="Search" autocomplete="off" enterkeyhint="search"></div>
      </div>
      <div id="list"></div>
      <div class="toast" id="toast" popover="manual"></div>
      <div class="fabs" id="fabs" popover="manual">
        <button class="fab mini" data-act="add" aria-label="Add" title="Add"><ha-icon icon="mdi:plus"></ha-icon></button>
        <button class="fab primary" data-act="scan" aria-label="Scan" title="Scan"><ha-icon icon="mdi:barcode-scan"></ha-icon></button>
      </div>
      <dialog id="dlg"></dialog>`;
    root.getElementById("q").value = this._q;
    root.getElementById("q").addEventListener("input", (e) => { this._q = e.target.value; this._renderList(); });
    root.addEventListener("click", (e) => this._onClick(e));
    root.addEventListener("change", (e) => this._onChange(e));
    root.addEventListener("input", (e) => { if (e.target.id === "tq") this._renderPick(); });
    root.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      if (e.target.id === "code") { e.preventDefault(); this._lookupTyped(); }
      else if (e.target.id === "total") { e.preventDefault(); e.target.blur(); }
      else if (e.target.id === "rname") { e.preventDefault(); this._rename(); }
      else if (e.target.id === "tq") { e.preventDefault(); const b = this.shadowRoot.querySelector("#tlist .row"); if (b) b.click(); }
    });
    const dlg = root.getElementById("dlg");
    dlg.addEventListener("close", () => { this._flushCount(); this._stopCamera(); this._dlg = null; this._placeToast(); dlg.innerHTML = ""; });
    dlg.addEventListener("click", (e) => { if (e.target === dlg) this._closeDlg(); });   // backdrop
    this._renderAll();
  }

  /* Floating Add / Scan buttons, in the top layer so nothing on the page
   * (HA's scrolling view, card containment) can clip or cover them. */
  _showFabs(on) {
    const f = this.shadowRoot && this.shadowRoot.getElementById("fabs");
    if (!f || !f.showPopover) return;
    try { if (on) f.showPopover(); else f.hidePopover(); } catch (e) { /* already in that state */ }
  }

  _renderAll() { this._renderHead(); this._renderList(); }

  /* The tab already says where this is, so no title: the count lives in
   * the search box ("Search 23 items"). */
  _renderHead() {
    const q = this.shadowRoot && this.shadowRoot.getElementById("q");
    if (!q || !this._config) return;
    const n = this._items().filter((i) => i.location === this._config.location).length;
    q.placeholder = this._state ? `Search ${n} item${n === 1 ? "" : "s"}` : "Loading…";
  }

  _renderList() {
    const box = this.shadowRoot && this.shadowRoot.getElementById("list");
    if (!box) return;
    this._renderHead();
    if (!this._state) { box.innerHTML = ""; return; }
    const q = this._q.trim().toLowerCase();
    const groups = this._groups().filter((g) => !q || q.split(/\s+/).every((w) => g.search.includes(w)));
    if (!groups.length) {
      box.innerHTML = `<div class="empty">${q ? `Nothing matches “${esc(this._q.trim())}”.`
        : `Nothing ${esc(LOC[this._config.location].in)} yet. Scan or add something.`}</div>`;
      return;
    }
    box.innerHTML = STOCK_GROUPS.map((a) => {
      const these = groups.filter((g) => g.aisle === a).sort((x, y) => x.name.localeCompare(y.name, undefined, { sensitivity: "base" }));
      if (!these.length) return "";
      return `<section class="aisle"><div class="aisle-h" style="--tint:${a.color}"><span>${a.emoji}</span>${esc(a.name)}</div>
        <div class="list">${these.map((g) => this._rowHtml(g)).join("")}</div></section>`;
    }).join("");
  }

  _rowHtml(g) {
    const f = g.first;
    return `<button class="row" data-act="open" data-id="${esc(f.id)}">
      ${this._thumb(g.photo, g.emoji, g.aisle.color)}
      <span class="info"><div class="nm">${esc(g.name)}${g.items.length > 1 ? `<span class="x">×${g.items.length}</span>` : ""}</div>
        ${g.amount ? `<div class="amt">${esc(g.amount)}</div>` : ""}</span>
      <span class="days ${esc(f.status || "")}">${esc(daysText(f.days_left))}</span>
    </button>`;
  }

  /* ---- events -------------------------------------------------------------- */

  _onClick(e) {
    const el = e.target.closest("[data-act]");
    if (!el || el.disabled) return;
    const a = el.dataset.act;
    const d = this._dlg;
    switch (a) {
      case "open": this._openItem(el.dataset.id); break;
      case "add": this._openDlg({ mode: "pick" }); break;
      case "scan": this._openDlg({ mode: "scan" }); break;
      case "close": this._closeDlg(); break;
      case "back": if (d) { d.sub = null; this._renderDlg(); } break;
      case "prev": case "next": this._page(a === "next" ? 1 : -1); break;
      // Eaten = finished (with Undo); how much is left is set on the item.
      case "eat": if (d) { clearTimeout(this._countTimer); d.count = null; this._complete("eaten"); } break;
      case "toss": if (d) { d.sub = "toss"; this._renderDlg(); } break;
      case "dotoss": this._complete("tossed"); break;
      case "rename": if (d) { this._flushCount(); d.sub = "rename"; d.newName = null; this._renderDlg(); this._focus("rname"); } break;
      case "dorename": this._rename(); break;
      case "print": this._print(); break;
      case "doprint": this._printChosen(); break;
      case "pminus": case "pplus": this._portions(a === "pplus" ? 1 : -1); break;
      case "cminus": case "cplus": this._stepCount(a === "cplus" ? 1 : -1); break;
      case "move": this._move(el.dataset.loc); break;
      case "type": if (d) { d.typing = !d.typing; this._renderScanExtras(); if (d.typing) this._focus("code"); } break;
      case "lookup": this._lookupTyped(); break;
      case "pick": this._pickTemplate(el.dataset.id); break;
      case "create": this._createTemplate(); break;
      case "doadd": this._addNew(); break;
      default: break;
    }
  }

  _onChange(e) {
    const t = e.target;
    // One or the other: Evie's food has its own group.
    if ((t.id === "nmeal" || t.id === "nevie") && t.checked) {
      this.shadowRoot.getElementById(t.id === "nmeal" ? "nevie" : "nmeal").checked = false;
    }
    if (t.id === "exp" && this._dlg && this._dlg.mode === "item") this._setExpiry(t.value);
    if (t.id === "total" && this._dlg && this._dlg.mode === "item") this._setTotal();
    if (t.id === "totalunit" && this._dlg && this._dlg.mode === "item") {
      // Switching g <-> kg or ml <-> l shows the same amount in the new unit;
      // only a unit for something not tracked yet saves straight away.
      const input = this.shadowRoot.getElementById("total");
      const from = t.dataset.unit;
      const to = t.value;
      const v = Number(input && input.value);
      t.dataset.unit = to;
      if (input && input.value !== "" && !Number.isNaN(v) && BASE_UNIT[from] && BASE_UNIT[from][0] === to) {
        input.value = String(Math.round(v * BASE_UNIT[from][1] * 100) / 100);
      } else if (input && input.value !== "" && !Number.isNaN(v) && BASE_UNIT[to] && BASE_UNIT[to][0] === from) {
        input.value = String(Math.round(v / BASE_UNIT[to][1] * 1000) / 1000);
      } else if (input && input.value !== "") this._setTotal();
    }
  }

  _focus(id) { setTimeout(() => { const el = this.shadowRoot.getElementById(id); if (el) { el.focus(); if (el.select) el.select(); } }, 60); }

  /* ---- dialog -------------------------------------------------------------- */

  _openDlg(state) {
    this._stopCamera();
    this._dlg = state;
    const dlg = this.shadowRoot.getElementById("dlg");
    this._renderDlg();
    if (!dlg.open) dlg.showModal();
    if (state.mode === "scan") this._startCamera();
    if (state.mode === "pick") this._focus("tq");
  }

  _closeDlg() {
    this._flushCount();
    this._stopCamera();
    this._dlg = null;
    const dlg = this.shadowRoot && this.shadowRoot.getElementById("dlg");
    if (dlg && dlg.open) dlg.close();
  }

  /* ?item=AB12 in the address (a scanned label QR sends the phone here)
   * opens that item. When the tab's path is this card's location and the
   * item lives elsewhere, hop to the sibling tab named after its location. */
  _deepLink() {
    if (!this._state || !this.isConnected) return;
    const params = new URLSearchParams(window.location.search);
    const raw = params.get("item");
    if (!raw) return;
    const val = tagCode(raw).trim().toUpperCase();
    const own = OWN_CODE_RE.exec(val);
    const base = own ? own[1] : val;
    const it = this._items().find((i) => (i.code || "").toUpperCase() === base);
    const segs = window.location.pathname.split("/");
    const here = segs[segs.length - 1];
    if (it && it.location && it.location !== this._config.location && here === this._config.location) {
      segs[segs.length - 1] = it.location;
      history.replaceState(history.state, "", `${segs.join("/")}?item=${encodeURIComponent(val)}`);
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: true } }));
      return;
    }
    params.delete("item");
    const rest = params.toString();
    history.replaceState(history.state, "", window.location.pathname + (rest ? `?${rest}` : "") + window.location.hash);
    if (it) this._openItem(it.id);
    else this._toast(`Nothing in stock has label ${val} — it may already be used up.`, { bad: true });
  }

  _openItem(id) {
    const it = this._item(id);
    if (!it) return;
    this._planUses();
    this._openDlg({ mode: "item", id, sub: null });
  }

  /* ---- this week's meals that use it -------------------------------------- */

  /* The rest of this week's Mealie plan (from today, meals not yet marked
   * made), as ingredient lines matched to foods by Fridge Assistant's own
   * stock check, kept a few minutes. Map template_id -> {uses, need, unit,
   * short}. */
  _planUses(force = false) {
    const fresh = this._uses && Date.now() - this._uses.at < 3 * 60 * 1000;
    if (this._uses && (fresh || this._uses.loading) && !force) return;
    this._uses = { at: Date.now(), loading: true, map: (this._uses && this._uses.map) || null, error: null };
    const done = (map, error) => {
      this._uses = { at: Date.now(), loading: false, map, error };
      if (this._dlg && this._dlg.mode === "item" && !this._dlg.sub) this._renderDlg();
    };
    this._loadPlanUses().then((map) => done(map, null), (err) => done(null, err.message || String(err)));
  }

  async _loadPlanUses() {
    const P = await import(new URL(`./lib/plan.js${VER}`, import.meta.url));
    const cfg = this._config;
    const week = P.shoppingWeek(cfg.week_start, cfg.week_start, 0);
    const plan = await P.fetchPlanRange(this._hass, cfg.mealie_entry, P.isoDate(week.today), P.isoDate(week.end));
    // Meals already marked made have taken their ingredients, and meals
    // coming from the freezer won't use any.
    let records = new Map();
    try {
      const res = await this._hass.callWS({ type: "todo/item/list", entity_id: cfg.todo_entity });
      records = P.planRecords((res && res.items) || []);
    } catch (e) { /* no to-do list: count every meal */ }
    const sources = P.mealSources(plan, records, (this._state && this._state.items) || [], P.isoDate(new Date()));
    const lines = [];
    const none = new Set();
    for (const e of plan) {
      const rec = records.get(String(e.mealplan_id));
      if (rec && rec.info.done) continue;
      const src = sources.get(String(e.mealplan_id));
      if (src && src.source === "freezer") continue;
      const tag = (name) => `${name}\u0001${e.entry_type || ""}`;
      if (e.recipe) {
        const recipe = await this._recipe(P, e.recipe.slug);
        lines.push(...P.recipeLines(recipe, tag(recipe.name), e.mealplan_date, none));
      } else {
        for (const a of P.noteItems(e).items) {
          lines.push({ food: a.food.toLowerCase(), quantity: a.quantity, unit: a.unit === "each" ? "" : a.unit,
            source: tag(e.title || "Note"), date: e.mealplan_date });
        }
      }
    }
    const map = new Map();
    if (!lines.length) return map;
    const res = await this._hass.callWS({ type: "fridge_assistant/stock_check", lines });
    for (const g of res.groups || []) {
      if (!g.template_id) continue;
      map.set(g.template_id, {
        need: g.need, unit: g.unit, short: g.short,
        uses: (g.sources || []).slice().sort((a, b) => String(a.date).localeCompare(String(b.date))),
      });
    }
    return map;
  }

  _recipe(P, slug) {
    this._recipes = this._recipes || new Map();
    if (!this._recipes.has(slug)) {
      const p = P.mealieEntryId(this._hass, this._config.mealie_entry).then((entry) => this._hass.callWS({
        type: "call_service", domain: "mealie", service: "get_recipe",
        service_data: { config_entry_id: entry, recipe_id: slug }, return_response: true,
      })).then((res) => res.response.recipe);
      p.catch(() => this._recipes.delete(slug));
      this._recipes.set(slug, p);
    }
    return this._recipes.get(slug);
  }

  _usesHtml(it) {
    const u = this._uses;
    let body;
    if (!u || (u.loading && !u.map)) body = `<div class="uses-none">Checking this week's meals…</div>`;
    else if (u.error && !u.map) body = `<div class="uses-none">Couldn't check the meal plan (${esc(u.error)}).</div>`;
    else {
      const g = it.template_id ? u.map.get(it.template_id) : null;
      if (!g || !g.uses.length) body = `<div class="uses-none">Not needed for this week's meal plan.</div>`;
      else {
        const today = new Date();
        const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
        const tomorrow = new Date(today); tomorrow.setDate(today.getDate() + 1);
        const when = (date, slot) => {
          const day = date === iso(today) ? "Today" : date === iso(tomorrow) ? "Tomorrow"
            : new Date(`${date}T12:00:00`).toLocaleDateString(undefined, { weekday: "long" });
          return ["breakfast", "lunch", "dinner"].includes(slot) ? `${day} · ${slot}` : day;
        };
        const qty = (s) => {
          if (!s.quantity) return "to taste";
          const n = Math.round(s.quantity * 100) / 100;
          return s.unit ? `${n} ${s.unit}` : `${n}`;
        };
        body = g.uses.map((s) => {
          const [meal, slot] = String(s.source || "").split("\u0001");
          return `<div class="use"><div class="use-when">${esc(when(s.date, slot))}</div>
            <div class="use-meal">${esc(meal)}</div><div class="use-qty">${esc(qty(s))}</div></div>`;
        }).join("");
        // Only worth saying when there isn't enough.
        if (g.unit && g.short > 0) {
          body += `<div class="uses-sum"><b>${esc(fmtAmount(g.short, g.unit))} short</b></div>`;
        }
      }
    }
    return `<div class="uses"><div class="uses-h">This week's meals</div>${body}</div>`;
  }

  /* The other items of the same food in the same place, earliest first. */
  _siblings(it) {
    const k = groupKey(it);
    return this._items().filter((i) => i.location === it.location && groupKey(i) === k).sort(byExpiry);
  }

  _page(step) {
    this._flushCount();
    const d = this._dlg;
    const it = d && this._item(d.id);
    if (!it) return;
    const sib = this._siblings(it);
    const i = sib.findIndex((x) => x.id === it.id);
    const next = sib[(i + step + sib.length) % sib.length];
    if (next) { d.id = next.id; d.sub = null; this._renderDlg(); }
  }

  _renderDlg() {
    const dlg = this.shadowRoot.getElementById("dlg");
    const d = this._dlg;
    if (!d) return;
    // Only the body is redrawn: the toast can be sitting in the dialog too.
    let body = dlg.querySelector(".dbody");
    if (!body) { body = document.createElement("div"); body.className = "dbody"; dlg.prepend(body); }
    const top = body.scrollTop;
    let html = "";
    if (d.mode === "item") html = this._itemHtml(d);
    else if (d.mode === "new") html = this._newHtml(d);
    else if (d.mode === "pick") html = this._pickHtml();
    else if (d.mode === "scan") html = this._scanHtml(d);
    body.innerHTML = html;
    body.scrollTop = d.keepScroll ? top : 0;
    d.keepScroll = true;
    if (d.mode === "pick") this._renderPick();
    if (d.mode === "scan") this._renderScanExtras();
  }

  _closeBtn() { return `<button class="close" data-act="close" aria-label="Close"><ha-icon icon="mdi:close"></ha-icon></button>`; }

  /* ---- item popup ---------------------------------------------------------- */

  _itemHtml(d) {
    const it = this._item(d.id);
    if (!it) return "";
    const look = this._look(it);
    const sib = this._siblings(it);
    const idx = sib.findIndex((x) => x.id === it.id);
    const ports = portionsOf(it);
    const open = openPortions(it);
    const multi = ports.length > 1;
    // The main view's How many / How much already says how much there is
    // (and what it started at doesn't matter), so only the Tossed/Print
    // steps repeat the current amount under the name.
    const amountLine = [
      d.sub && it.amount != null ? fmtAmount(it.amount, it.amount_unit) : "",
      multi ? `${open.length} of ${ports.length} portions` : "",
      it.location !== this._config.location ? `In the ${LOC[it.location] ? LOC[it.location].label.toLowerCase() : it.location}` : "",
    ].filter(Boolean).join(" · ");
    const head = `<div class="dhead">${this._thumb(it.photo, look.emoji, look.aisle.color, true)}
      <div class="info">${d.sub ? `<div class="nm">${esc(it.name)}</div>`
        : `<div class="nm edit"><span>${esc(it.name)}</span><button class="ren" data-act="rename" aria-label="Rename" title="Rename" ${this._busy ? "disabled" : ""}><ha-icon icon="mdi:pencil-outline"></ha-icon></button></div>`}${amountLine ? `<div class="amt">${esc(amountLine)}</div>` : ""}</div>
      ${this._closeBtn()}</div>
      ${sib.length > 1 ? `<div class="pager"><button data-act="prev" aria-label="Previous"><ha-icon icon="mdi:chevron-left"></ha-icon></button>
        <span>${idx + 1} of ${sib.length}${it.days_left != null ? ` · ${esc(daysText(it.days_left).toLowerCase())}` : ""}</span>
        <button data-act="next" aria-label="Next"><ha-icon icon="mdi:chevron-right"></ha-icon></button></div>` : ""}`;
    const busy = this._busy ? "disabled" : "";

    if (d.sub === "toss") {
      return `${head}
        <div class="q">Throw away ${esc(it.name)}?</div>
        ${multi && open.length > 1 ? `<div class="hint">All ${open.length} open portions go.</div>` : ""}
        <div class="foot"><button class="btn soft" data-act="back">Back</button>
          <button class="btn danger" data-act="dotoss" ${busy}>Throw away</button></div>`;
    }
    if (d.sub === "rename") {
      const hints = [
        sib.length > 1 ? `Renames all ${sib.length} of these.` : "",
        it.kind !== "dish" && !it.template_id ? "Keep the food's own name in it, so your meals can still find it." : "",
      ].filter(Boolean);
      return `${head}
        <div class="field"><label for="rname">Name</label>
          <input id="rname" value="${esc(d.newName != null ? d.newName : it.name)}" maxlength="120" autocomplete="off" enterkeyhint="done" ${busy}></div>
        ${hints.map((h) => `<div class="hint">${esc(h)}</div>`).join("")}
        <div class="foot"><button class="btn soft" data-act="back" ${busy}>Back</button>
          <button class="btn primary" data-act="dorename" ${busy}>Save</button></div>`;
    }
    if (d.sub === "print") {
      return `${head}
        <div class="q">Which labels?</div>
        <div class="checks">${ports.map((p) => `<label><input type="checkbox" name="pp" value="${p.n}"${p.status === "open" ? " checked" : ""}>
          Portion ${p.n} <span class="amt">${esc(it.code)}-${p.n}${p.status !== "open" ? ` · ${esc(p.status)}` : ""}</span></label>`).join("")}</div>
        <div class="foot"><button class="btn soft" data-act="back">Back</button>
          <button class="btn primary" data-act="doprint" ${busy}>Print</button></div>`;
    }
    const consumed = ports.length - open.length;
    // How many / how much leads: it's the control used most. Eaten stays a
    // big button; the rarer actions sit quietly underneath.
    const count = multi || (it.kind === "dish" && it.amount == null)
      ? `<div class="hero"><div class="hero-lbl">Portions</div><div class="step big">
          <button data-act="pminus" aria-label="Fewer portions" ${ports.length <= Math.max(1, consumed + (open.length ? 1 : 0)) || this._busy ? "disabled" : ""}><ha-icon icon="mdi:minus"></ha-icon></button>
          <b>${ports.length}</b>
          <button data-act="pplus" aria-label="More portions" ${ports.length >= 24 || this._busy ? "disabled" : ""}><ha-icon icon="mdi:plus"></ha-icon></button></div></div>`
      : this._totalHtml(it, busy);
    return `${head}
      ${count}
      <div class="acts one">
        <button class="btn primary" data-act="eat" ${busy}><ha-icon icon="mdi:silverware-fork-knife"></ha-icon>Eaten all</button>
      </div>
      <div class="minor">
        <button data-act="toss" ${busy}><ha-icon icon="mdi:delete-outline"></ha-icon>Tossed</button>
        <button data-act="print" ${busy}><ha-icon icon="mdi:printer-outline"></ha-icon>Print label</button>
      </div>
      ${this._usesHtml(it)}
      <div class="facts">
        <div class="fact"><span>Expires</span>${it.days_left != null && sib.length < 2
          ? `<small class="days ${esc(it.status || "")}">${esc(daysText(it.days_left))}</small>` : ""}
          <input id="exp" type="date" value="${esc(it.expiry_date || "")}" ${busy} aria-label="Expiry date"></div>
        <div class="fact"><span>Move to</span><div class="chips">${LOCATIONS.filter((l) => l.key !== it.location).map((l) =>
          `<button class="chip" data-act="move" data-loc="${l.key}" ${busy}><ha-icon icon="${l.icon}"></ha-icon>${l.label}</button>`).join("")}</div></div>
      </div>`;
  }

  /* Total: how much of it there is, in its own unit (g/kg, ml/l, or a count
   * for things bought loose, like oranges or potatoes). Editing it sets the
   * amount Fridge Assistant tracks. */
  _totalHtml(it, busy) {
    const unit = it.amount != null ? (it.amount_unit || "each") : null;
    if (unit === "each") {
      // Counted in pieces: + and − (saved a moment after the last tap).
      const d = this._dlg;
      const n = d && d.count != null && d.countId === it.id ? d.count : Math.round(it.amount * 100) / 100;
      return `<div class="hero"><div class="hero-lbl">How many</div><div class="step big">
        <button data-act="cminus" aria-label="One fewer" ${n <= 1 || this._busy ? "disabled" : ""}><ha-icon icon="mdi:minus"></ha-icon></button>
        <b id="countn">${esc(n)}</b>
        <button data-act="cplus" aria-label="One more" ${this._busy ? "disabled" : ""}><ha-icon icon="mdi:plus"></ha-icon></button></div></div>`;
    }
    const units = unit === "g" ? ["g", "kg"] : unit === "ml" ? ["ml", "l"] : unit ? [unit] : ANY_UNITS;
    // Big amounts read better in kg or l.
    let shown = unit;
    let value = it.amount != null ? it.amount : "";
    if ((unit === "g" || unit === "ml") && it.amount >= 1000) { shown = unit === "g" ? "kg" : "l"; value = it.amount / 1000; }
    if (value !== "") value = Math.round(value * 100) / 100;
    const label = (u) => (u === "each" ? "pieces" : u);
    return `<div class="hero"><div class="hero-lbl">How much</div><div class="total big">
      <input id="total" type="number" inputmode="decimal" min="0" step="any" value="${esc(value)}" ${busy} aria-label="Total">
      <select id="totalunit" aria-label="Unit" data-unit="${shown || "each"}" ${busy}>${units.map((u) =>
        `<option value="${u}"${u === (shown || "each") ? " selected" : ""}>${label(u)}</option>`).join("")}</select></div></div>`;
  }

  async _setTotal() {
    const d = this._dlg;
    const it = d && this._item(d.id);
    const input = this.shadowRoot.getElementById("total");
    const sel = this.shadowRoot.getElementById("totalunit");
    if (!it || !input || !sel) return;
    const raw = input.value.trim();
    const v = Number(raw);
    if (raw === "" || Number.isNaN(v) || v < 0) { this._toast("Type how much there is (0 if it's finished).", { bad: true }); return; }
    if (v === 0) { this._complete("eaten"); return; }
    const b = toBase(v, sel.value);
    if (b.amount === it.amount && b.unit === (it.amount_unit || b.unit)) return;
    const changes = { amount: b.amount };
    if (it.amount == null || b.unit !== it.amount_unit) changes.amount_unit = b.unit;
    const before = { amount: it.amount, amount_unit: it.amount_unit };
    await this._run(async () => {
      await this._ws("update_item", { item_id: it.id, changes });
      this._toast(`${it.name}: ${fmtAmount(b.amount, b.unit)}`, {
        action: "Undo", onAction: () => this._ws("update_item", { item_id: it.id, changes: before }).catch(() => {}),
      });
    });
  }

  /* + / − on a count: show it straight away, save once the tapping stops. */
  _stepCount(delta) {
    const d = this._dlg;
    const it = d && this._item(d.id);
    if (!it || it.amount == null) return;
    if (d.countId !== it.id || d.count == null) { d.countId = it.id; d.count = it.amount; d.countFrom = it.amount; }
    // Down to 1 at most: finishing it is "Eaten" or "Tossed".
    d.count = Math.max(Math.min(1, d.count), Math.round((d.count + delta) * 100) / 100);
    const b = this.shadowRoot.getElementById("countn");
    if (b) {
      b.textContent = d.count;
      const minus = b.previousElementSibling;
      if (minus) minus.disabled = d.count <= 1;
    }
    clearTimeout(this._countTimer);
    this._countTimer = setTimeout(() => this._flushCount(), 900);
  }

  _flushCount() {
    clearTimeout(this._countTimer);
    const d = this._dlg;
    if (!d || d.count == null) return;
    const id = d.countId, to = d.count, from = d.countFrom;
    d.count = null; d.countId = null;
    const it = this._item(id);
    if (!it || to === from) return;
    this._ws("update_item", { item_id: id, changes: { amount: to } })
      .then(() => this._toast(`${it.name}: ${fmtAmount(to, "each")}`, {
        action: "Undo", onAction: () => this._ws("update_item", { item_id: id, changes: { amount: from } }).catch(() => {}),
      }))
      .catch((err) => this._toast(err.message || String(err), { bad: true }));
  }

  async _run(fn) {
    if (this._busy) return null;
    this._busy = true;
    if (this._dlg) this._renderDlg();
    try { return await fn(); }
    catch (err) { this._toast(err.message || String(err), { bad: true }); return null; }
    finally { this._busy = false; if (this._dlg) this._renderDlg(); }
  }

  async _complete(action) {
    const d = this._dlg;
    const it = d && this._item(d.id);
    if (!it) return;
    await this._run(async () => {
      const res = await this._ws("complete_item", { item_id: it.id, action });
      this._closeDlg();
      const ev = res && res.event;
      this._toast(`${it.name} ${action === "tossed" ? "thrown away" : "finished"}`, ev && ev.id ? {
        action: "Undo", onAction: () => this._ws("restore_item", { event_id: ev.id }).catch((e) => this._toast(e.message || String(e), { bad: true })),
      } : {});
    });
  }

  _printMsg(res, what) {
    if (res && res.printed) return this._toast(`Printing ${what}`);
    const reason = res && res.reason;
    this._toast(PRINT_REASONS[reason] || (res && res.detail) || "Couldn't print the label.", { bad: true });
  }

  async _print() {
    const d = this._dlg;
    const it = d && this._item(d.id);
    if (!it) return;
    if (portionsOf(it).length > 1) { d.sub = "print"; this._renderDlg(); return; }
    await this._run(async () => this._printMsg(await this._ws("print_sticker", { item_id: it.id }), "the label"));
  }

  async _printChosen() {
    const d = this._dlg;
    const it = d && this._item(d.id);
    if (!it) return;
    const picked = [...this.shadowRoot.querySelectorAll('input[name="pp"]:checked')].map((c) => Number(c.value));
    if (!picked.length) { this._toast("Tick at least one label.", { bad: true }); return; }
    await this._run(async () => {
      let last = null;
      for (const n of picked) {
        last = await this._ws("print_sticker", { item_id: it.id, portion: n });
        if (!last || !last.printed) break;
      }
      d.sub = null;
      this._printMsg(last, picked.length === 1 ? "the label" : `${picked.length} labels`);
    });
  }

  async _portions(step) {
    const d = this._dlg;
    const it = d && this._item(d.id);
    if (!it) return;
    const total = portionsOf(it).length + step;
    await this._run(async () => {
      await this._ws("set_portions", { item_id: it.id, total });
      if (step > 0) {
        this._toast(`Portion ${total} added`, {
          action: "Print label",
          onAction: () => this._ws("print_sticker", { item_id: it.id, portion: total }).then((r) => this._printMsg(r, "the label")),
        });
      }
    });
  }

  /* A new name for this item and the others counted in the same row, so the
   * row stays together. */
  async _rename() {
    const d = this._dlg;
    const it = d && this._item(d.id);
    const input = this.shadowRoot.getElementById("rname");
    if (!it || !input || this._busy) return;
    const to = input.value.trim().replace(/\s+/g, " ");
    if (!to) { this._toast("Give it a name.", { bad: true }); input.focus(); return; }
    if (to === it.name) { d.sub = null; this._renderDlg(); return; }
    d.newName = to;   // kept in the box if saving fails
    const from = it.name;
    const edits = this._siblings(it).map((x) => {
      const changes = renameChanges(x, x.name, to);
      return { id: x.id, changes, before: Object.fromEntries(Object.keys(changes).map((k) => [k, x[k] ?? null])) };
    });
    const put = async (list, key) => {
      for (const e of list) await this._ws("update_item", { item_id: e.id, changes: e[key] });
    };
    await this._run(async () => {
      const done = [];
      try {
        for (const e of edits) { await put([e], "changes"); done.push(e); }
      } catch (err) {
        // All or nothing: a half-renamed row would split in two.
        await put(done, "before").catch(() => {});
        throw err;
      }
      d.sub = null;
      this._toast(`${from} is now ${to}`, {
        action: "Undo", onAction: () => put(edits, "before").catch((e) => this._toast(e.message || String(e), { bad: true })),
      });
    });
  }

  async _setExpiry(value) {
    const d = this._dlg;
    const it = d && this._item(d.id);
    if (!it || (value || "") === (it.expiry_date || "")) return;
    await this._run(() => this._ws("update_item", {
      item_id: it.id, changes: { expiry_date: value || null, expiry_source: value ? "manual" : "none" },
    }));
  }

  async _move(loc) {
    const d = this._dlg;
    const it = d && this._item(d.id);
    if (!it || !LOC[loc]) return;
    const from = it.location;
    await this._run(async () => {
      await this._ws("update_item", { item_id: it.id, changes: { location: loc } });
      if (loc !== this._config.location) this._closeDlg();
      this._toast(`${it.name} moved to the ${LOC[loc].label.toLowerCase()}`, {
        action: "Undo", onAction: () => this._ws("update_item", { item_id: it.id, changes: { location: from } }).catch(() => {}),
      });
    });
  }

  /* ---- add form ------------------------------------------------------------ */

  /* Fill in units and a best-by date for the food, then show the form. */
  async _openNew(seed) {
    const n = {
      name: seed.name || "", template_id: seed.template_id || null, barcode: seed.barcode || null,
      photo: seed.photo || "", emoji: seed.emoji || "", amount: "", unit: "each", units: ANY_UNITS, expiry: "", suggested: "",
      created: !!seed.created, meal: false, evie: false, ofEvie: false,
    };
    let tpl = this._tpl(n.template_id);
    if (n.name) {
      try {
        const res = await this._ws("match_template", { query: n.name, location: this._config.location });
        if (!tpl && res && res.template) { tpl = res.template; n.template_id = tpl.id; }
        if (res && res.suggestion && (!n.template_id || res.template && res.template.id === n.template_id)) n.suggested = res.suggestion.expiry_date || "";
      } catch (e) { /* no suggestion */ }
    }
    if (tpl) {
      n.evie = n.ofEvie = tpl.category === "evie";
      n.meal = tpl.kind === "dish" && !n.evie;
      n.units = amountUnits(tpl);
      n.emoji = n.emoji || realEmoji(tpl.emoji) || "";
    }
    const fits = (g) => (g && n.units.includes(g.unit) ? g : null);
    const size = fits(seed.size) || fits(parseSize(seed.sizeText)) || fits(parseSize(n.name))
      || (tpl && tpl.pack_amount && tpl.amount_unit ? { quantity: tpl.pack_amount, unit: tpl.amount_unit } : null);
    if (size) { n.amount = String(Math.round(size.quantity * 100) / 100); n.unit = size.unit; }
    else n.unit = tpl && tpl.amount_unit ? tpl.amount_unit : "each";
    if (!n.units.includes(n.unit)) n.units = [n.unit, ...n.units];
    n.expiry = n.suggested;
    if (!n.emoji) n.emoji = foodEmoji(n.name) || aisleOf({ category: tpl && tpl.category, name: n.name }).emoji;
    this._openDlg({ mode: "new", n });
    this._focus(n.name ? "namt" : "nname");
  }

  _newHtml(d) {
    const n = d.n;
    const tint = aisleOf({ category: (this._tpl(n.template_id) || {}).category, name: n.name }).color;
    return `<div class="dhead">${this._thumb(n.photo, n.emoji || "🛒", tint, true)}
        <div class="info"><div class="nm">Add to ${esc(LOC[this._config.location].label.toLowerCase())}</div></div>${this._closeBtn()}</div>
      <div class="field"><label for="nname">Name</label><input id="nname" value="${esc(n.name)}" autocomplete="off"></div>
      <div class="field"><label for="namt">Amount</label><div class="inrow">
        <input id="namt" type="number" inputmode="decimal" min="0" step="any" value="${esc(n.amount)}" placeholder="How much">
        <select id="nunit" aria-label="Unit">${n.units.map((u) => `<option${u === n.unit ? " selected" : ""}>${esc(u)}</option>`).join("")}</select>
      </div></div>
      <div class="field"><label for="nexp">Best before</label><input id="nexp" type="date" value="${esc(n.expiry)}"></div>
      ${LEFTOVER_PLACES.includes(this._config.location) ? `<label class="tick"><input id="nmeal" type="checkbox"${n.meal ? " checked" : ""}> Home-cooked meal</label>
      <label class="tick"><input id="nevie" type="checkbox"${n.evie ? " checked" : ""}> Evie's food</label>` : ""}
      <div class="foot"><button class="btn soft" data-act="close">Cancel</button>
        <button class="btn primary" data-act="doadd" ${this._busy ? "disabled" : ""}>Add</button></div>`;
  }

  async _addNew() {
    const d = this._dlg;
    if (!d || d.mode !== "new") return;
    const n = d.n;
    const $ = (id) => this.shadowRoot.getElementById(id);
    const name = $("nname").value.trim();
    if (!name) { this._toast("Give it a name.", { bad: true }); $("nname").focus(); return; }
    const amount = Number($("namt").value);
    const unit = $("nunit").value;
    const expiry = $("nexp").value;
    const item = { name, contents: name, location: this._config.location };
    // A renamed item is matched to a food again by the server.
    if (n.template_id && name === n.name) item.template_id = n.template_id;
    const tick = $("nmeal");
    if (tick) {
      n.meal = tick.checked;
      n.evie = $("nevie").checked;
      item.kind = n.meal || n.evie ? "dish" : "ingredient";
      if (n.evie) item.category = "evie";
      else if (n.ofEvie) item.category = n.meal ? "dinner" : "other";
    }
    if (n.barcode) item.barcode = n.barcode;
    if (n.photo) item.photo = n.photo;
    if ($("namt").value !== "" && amount > 0) { const b = toBase(amount, unit); item.amount = b.amount; item.amount_unit = b.unit; }
    if (expiry && expiry !== n.suggested) { item.expiry_date = expiry; item.expiry_source = "manual"; }
    await this._run(async () => {
      // A food made just now: remember it's a meal or Evie's, so the next batch is too.
      if (n.created && (n.meal || n.evie) && item.template_id) {
        await this._ws("add_template", { template: { id: item.template_id, name, kind: "dish", category: n.evie ? "evie" : "dinner" } });
      }
      const res = await this._ws("add_item", { item });
      const added = res && res.item;
      this._closeDlg();
      this._toast(`${added ? added.name : name} added`, added ? {
        action: "Print label",
        onAction: () => this._ws("print_sticker", { item_id: added.id }).then((r) => this._printMsg(r, "the label")),
      } : {});
    });
  }

  /* ---- template picker ----------------------------------------------------- */

  _pickHtml() {
    return `<div class="dhead"><div class="info"><div class="nm">Add to ${esc(LOC[this._config.location].label.toLowerCase())}</div></div>${this._closeBtn()}</div>
      <div class="search"><ha-icon icon="mdi:magnify"></ha-icon><input id="tq" type="search" placeholder="Find a food" autocomplete="off" enterkeyhint="go"></div>
      <div class="tlist" id="tlist"></div>`;
  }

  _renderPick() {
    const box = this.shadowRoot.getElementById("tlist");
    const input = this.shadowRoot.getElementById("tq");
    if (!box || !input) return;
    const q = input.value.trim().toLowerCase();
    if (!q) { box.innerHTML = `<div class="empty">Type to find a food.</div>`; return; }
    const hidden = new Set(((this._state && this._state.hidden) || []).map((h) => (h && h.id) || h));
    const words = q.split(/\s+/);
    const scored = [];
    for (const t of (this._state && this._state.templates) || []) {
      if (hidden.has(t.id)) continue;
      const names = [t.name, ...(t.aliases || [])].map((s) => String(s || "").toLowerCase());
      if (!words.every((w) => names.some((s) => s.includes(w)))) continue;
      const score = names[0] === q ? 0 : names.some((s) => s === q) ? 1 : names[0].startsWith(q) ? 2 : names.some((s) => s.startsWith(q)) ? 3 : 4;
      scored.push([score, t]);
    }
    scored.sort((a, b) => a[0] - b[0] || a[1].name.localeCompare(b[1].name));
    const exact = scored.some(([s]) => s <= 1);
    const typed = input.value.trim();
    box.innerHTML = scored.slice(0, 40).map(([, t]) => {
      const aisle = aisleOf({ category: t.category, name: t.name });
      return `<button class="row" data-act="pick" data-id="${esc(t.id)}">${this._thumb("", realEmoji(t.emoji) || foodEmoji(t.name) || aisle.emoji, aisle.color)}
        <span class="info"><div class="nm">${esc(t.name)}</div>${t.category === "evie" ? `<div class="amt">Evie's</div>` : ""}</span></button>`;
    }).join("") + (exact ? "" : `<button class="row" data-act="create">
        <span class="th" style="--tint:var(--primary-color)"><ha-icon icon="mdi:plus"></ha-icon></span>
        <span class="info"><div class="nm">Create “${esc(typed)}”</div><div class="amt">New food</div></span></button>`);
  }

  _pickTemplate(id) {
    const t = this._tpl(id);
    if (!t) return;
    this._openNew({ name: t.name, template_id: t.id, emoji: realEmoji(t.emoji) || "" });
  }

  async _createTemplate() {
    const input = this.shadowRoot.getElementById("tq");
    const name = input && input.value.trim();
    if (!name) return;
    const pretty = name.charAt(0).toUpperCase() + name.slice(1);
    const tpl = await this._run(async () => (await this._ws("add_template", { template: { name: pretty } })).template);
    if (tpl) this._openNew({ name: tpl.name, template_id: tpl.id, created: true });
  }

  /* ---- scanning ------------------------------------------------------------ */

  _scanHtml() {
    return `<div class="dhead"><div class="info"><div class="nm">Scan</div>
        <div class="amt">A shop barcode or one of your labels</div></div>${this._closeBtn()}</div>
      <div class="cam" id="cam"><video id="video" playsinline muted></video><div class="frame"></div></div>
      <div class="sst" id="sst"></div>
      <div id="scanx"></div>`;
  }

  _renderScanExtras() {
    const box = this.shadowRoot.getElementById("scanx");
    const d = this._dlg;
    if (!box || !d) return;
    box.innerHTML = d.typing
      ? `<div class="inrow" style="margin-top:8px"><input id="code" inputmode="text" autocapitalize="characters" placeholder="Barcode or label code" autocomplete="off" enterkeyhint="search">
          <button class="btn primary" data-act="lookup">Look up</button></div>`
      : `<button class="linkbtn" data-act="type">Type the number instead</button>`;
    this._camStatus(d.status || "", d.statusBad);
  }

  _camStatus(text, bad = false) {
    if (this._dlg) { this._dlg.status = text; this._dlg.statusBad = bad; }
    const s = this.shadowRoot.getElementById("sst");
    if (!s) return;
    s.textContent = text || "";
    s.classList.toggle("bad", !!bad);
  }

  async _startCamera() {
    if (this._cam) return;
    const video = this.shadowRoot.getElementById("video");
    if (!video) return;
    const bd = "BarcodeDetector" in window;
    const zxing = bd ? null : await loadZXing();
    if (!(bd || zxing) || !window.isSecureContext || !navigator.mediaDevices) {
      this.shadowRoot.getElementById("cam").hidden = true;
      if (this._dlg) this._dlg.typing = true;
      this._renderScanExtras();
      this._camStatus(window.isSecureContext ? "The camera can't read barcodes here — type the number." : "The camera needs the HTTPS address — type the number.", true);
      this._focus("code");
      return;
    }
    const cam = { stopped: false, stream: null, timer: null };
    this._cam = cam;
    try {
      cam.stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, aspectRatio: { ideal: 4 / 3 } },
      });
    } catch (e) {
      this._stopCamera();
      const box = this.shadowRoot.getElementById("cam");
      if (box) box.hidden = true;
      if (this._dlg) this._dlg.typing = true;
      this._renderScanExtras();
      this._camStatus("No camera access — type the number.", true);
      this._focus("code");
      return;
    }
    if (cam.stopped) { cam.stream.getTracks().forEach((t) => t.stop()); return; }
    video.srcObject = cam.stream;
    try { await video.play(); } catch (e) { /* autoplay quirks */ }
    this._camStatus("Point the camera at the barcode.");
    const found = (raw) => { if (!cam.stopped) this._onCode(raw); };
    if (bd) {
      const det = await makeDetector();
      const tick = async () => {
        if (cam.stopped) return;
        try {
          const codes = await det.detect(video);
          if (codes && codes.length) { found(codes[0].rawValue); return; }
        } catch (e) { /* transient */ }
        cam.timer = setTimeout(tick, 170);
      };
      cam.resume = tick;
      tick();
    } else {
      const hints = new Map();
      hints.set(zxing.DecodeHintType.TRY_HARDER, true);
      const reader = new zxing.BrowserMultiFormatReader(hints);
      const crop = document.createElement("canvas");
      const ctx = crop.getContext("2d", { willReadFrequently: true });
      const tick = () => {
        if (cam.stopped) return;
        const vw = video.videoWidth, vh = video.videoHeight;
        if (vw && vh) {
          const sx = Math.round(vw * 0.08), sy = Math.round(vh * 0.30);
          const sw = Math.round(vw * 0.84), sh = Math.round(vh * 0.40);
          if (crop.width !== sw) crop.width = sw;
          if (crop.height !== sh) crop.height = sh;
          ctx.drawImage(video, sx, sy, sw, sh, 0, 0, sw, sh);
          try {
            const src = new zxing.HTMLCanvasElementLuminanceSource(crop);
            const result = reader.decodeBitmap(new zxing.BinaryBitmap(new zxing.HybridBinarizer(src)));
            if (result) { found(result.getText()); return; }
          } catch (e) { /* nothing in this frame */ }
        }
        cam.timer = setTimeout(tick, 150);
      };
      cam.resume = tick;
      tick();
    }
  }

  _stopCamera() {
    const cam = this._cam;
    if (!cam) return;
    cam.stopped = true;
    if (cam.timer) clearTimeout(cam.timer);
    if (cam.stream) cam.stream.getTracks().forEach((t) => t.stop());
    this._cam = null;
    const video = this.shadowRoot && this.shadowRoot.getElementById("video");
    if (video) video.srcObject = null;
  }

  /* Keep looking after a code that leads nowhere. */
  _resumeCamera(text) {
    this._camStatus(text, true);
    const cam = this._cam;
    if (cam && cam.resume) cam.timer = setTimeout(cam.resume, 1500);
  }

  _lookupTyped() {
    const input = this.shadowRoot.getElementById("code");
    const v = input && input.value.trim();
    if (v) this._onCode(v, true);
  }

  async _onCode(raw, typed = false) {
    const val = tagCode(raw).trim().toUpperCase().replace(/^\*|\*$/g, "");
    if (this._looking) return;
    const own = OWN_CODE_RE.exec(val);
    if (own) {
      const it = this._items().find((i) => (i.code || "").toUpperCase() === own[1]);
      if (it) { this._openItem(it.id); return; }
      if (typed) this._camStatus(`Nothing in stock has label ${val}.`, true);
      else this._resumeCamera(`Nothing in stock has label ${val}.`);
      return;
    }
    const code = val.replace(/\D/g, "");
    if (!/^\d{8,14}$/.test(code) || code.length !== val.replace(/\s/g, "").length) {
      if (typed) this._camStatus("That isn't a barcode or label code.", true);
      else this._resumeCamera("That isn't a product barcode — try again.");
      return;
    }
    // In stock already: the one that runs out first, wherever it is
    // (this place first).
    const have = this._items().filter((i) => (i.barcode || "") === code)
      .sort((a, b) => (a.location !== this._config.location) - (b.location !== this._config.location) || byExpiry(a, b));
    if (have.length) { this._openItem(have[0].id); return; }
    this._looking = true;
    this._camStatus(`Looking up ${code}…`);
    let res = null;
    try { res = await this._ws("lookup_barcode", { barcode: code }); } catch (e) { res = null; }
    this._looking = false;
    if (!this._dlg || this._dlg.mode !== "scan") return;
    const known = res && res.known;
    const product = res && res.product;
    const src = known || product || {};
    this._stopCamera();
    await this._openNew({
      name: src.name || "",
      barcode: code,
      photo: src.photo || "",
      emoji: realEmoji(src.emoji) || "",
      sizeText: (product && product.size) || src.size || "",
    });
    if (!src.name) this._toast("Barcode not recognised — give it a name.");
  }

  /* ---- toast --------------------------------------------------------------- */

  /* Everything outside an open popup is inert, so the toast has to be inside it
   * for its button (Undo, Print label) to work. */
  _placeToast() {
    const t = this.shadowRoot && this.shadowRoot.getElementById("toast");
    if (!t) return;
    const dlg = this.shadowRoot.getElementById("dlg");
    const home = dlg.open ? dlg : this.shadowRoot;
    if (t.parentNode === home) return;
    let showing = false;
    try { showing = t.matches(":popover-open"); } catch (e) { /* no popovers here */ }
    home.appendChild(t);   // moving it hides it
    if (showing) t.showPopover();
  }

  _toast(text, opts = {}) {
    const t = this.shadowRoot && this.shadowRoot.getElementById("toast");
    if (!t) return;
    this._placeToast();
    clearTimeout(this._toastTimer);
    t.className = `toast${opts.bad ? " bad" : ""}`;
    t.innerHTML = `<span>${esc(text)}</span>${opts.action ? `<button type="button">${esc(opts.action)}</button>` : ""}`;
    const btn = t.querySelector("button");
    const hide = () => { try { t.hidePopover(); } catch (e) { t.classList.remove("inline"); } };
    if (btn) btn.addEventListener("click", () => { hide(); opts.onAction && opts.onAction(); });
    try { if (t.matches(":popover-open")) t.hidePopover(); t.showPopover(); }
    catch (e) { t.classList.add("inline"); }
    this._toastTimer = setTimeout(hide, opts.action ? 7000 : 3500);
  }
}

if (!customElements.get("fridge-assistant-stock-card")) {
  customElements.define("fridge-assistant-stock-card", FridgeAssistantStockCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "fridge-assistant-stock-card",
    name: "Fridge Assistant stock",
    description: "What's in one place (pantry, fridge, …), by aisle — tap to eat, toss, print, rename or move; scan or add.",
  });
}
