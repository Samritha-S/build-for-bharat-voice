/**
 * Currency and date formatting helpers (design.md section 9).
 */

import { getLanguage, t } from "./i18n.js";
import { getBrowserLocale } from "./language-registry.js";

const rupeeFormatter = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 0,
});

/**
 * Format an integer amount in Indian rupee grouping with ₹ symbol (e.g. "₹1,00,000").
 */
export function formatRupees(amount) {
  const num = Number(amount) || 0;
  const absFormatted = rupeeFormatter.format(Math.abs(Math.trunc(num)));
  return num < 0 ? `-₹${absFormatted}` : `₹${absFormatted}`;
}

/**
 * Format an integer amount using Indian grouping without the currency symbol.
 */
export function formatNumber(amount) {
  const num = Number(amount) || 0;
  return rupeeFormatter.format(Math.abs(Math.trunc(num)));
}

export function formatQuantity(value) {
  const num = Number(value) || 0;
  if (Math.abs(num - Math.trunc(num)) < 0.001) {
    return formatNumber(num);
  }
  return new Intl.NumberFormat(getBrowserLocale(getLanguage()), {
    maximumFractionDigits: 2,
  }).format(num);
}

const DUE_CONDITION_KEY_MAP = {
  "next delivery": "due_cond_next_delivery",
  "next invoice": "due_cond_next_invoice",
  tomorrow: "due_cond_tomorrow",
  today: "due_cond_today",
  "next week": "due_cond_next_week",
  "this friday": "due_cond_this_friday",
};

export function localizeDueCondition(raw) {
  if (!raw) return "";
  const cleaned = String(raw).trim();
  const key = DUE_CONDITION_KEY_MAP[cleaned.toLowerCase()];
  return key ? t(key) : cleaned;
}

const UNIT_KEY_MAP = {
  bottle: "unit_bottles",
  bottles: "unit_bottles",
  carton: "unit_cartons",
  cartons: "unit_cartons",
  bag: "unit_bags",
  bags: "unit_bags",
  packet: "unit_packets",
  packets: "unit_packets",
  box: "unit_boxes",
  boxes: "unit_boxes",
  loaf: "unit_loaves",
  loaves: "unit_loaves",
  kg: "unit_kg",
  kilogram: "unit_kg",
  kilograms: "unit_kg",
  litre: "unit_litres",
  litres: "unit_litres",
  liter: "unit_litres",
  liters: "unit_litres",
  piece: "unit_pieces",
  pieces: "unit_pieces",
  pcs: "unit_pieces",
};

export function localizeUnit(unit) {
  if (!unit) return "";
  const cleaned = String(unit).trim();
  const key = UNIT_KEY_MAP[cleaned.toLowerCase()];
  return key ? t(key) : cleaned;
}

/**
 * Localise structured or system-generated commitment descriptions while
 * preserving custom user-entered text, party names, products, and amounts.
 */
export function formatCommitmentSummary(c) {
  if (!c) return "";
  const rawDesc = String(c.description || "").trim();
  const ctype = c.commitment_type || "";

  if (ctype === "customer_repayment" && c.amount != null && (!rawDesc || /^(repay|pay)\b/i.test(rawDesc))) {
    return t("desc_customer_repayment", { amount: formatRupees(c.amount) });
  }
  if (ctype === "monetary_adjustment" && c.amount != null && (!rawDesc || /^adjust\b/i.test(rawDesc))) {
    const cond = localizeDueCondition(c.due_condition) || t("due_cond_next_invoice");
    return t("desc_monetary_adjustment", { amount: formatRupees(c.amount), condition: cond });
  }
  if (ctype === "damaged_replacement" && c.quantity != null && c.item_name && (!rawDesc || /^replace\b/i.test(rawDesc))) {
    return t("desc_damaged_replacement", {
      qty: formatQuantity(c.quantity),
      unit: localizeUnit(c.unit),
      item: c.item_name,
    }).replace(/\s+/g, " ").trim();
  }
  if (ctype === "missing_replacement" && c.quantity != null && c.item_name && (!rawDesc || /^deliver\b/i.test(rawDesc))) {
    return t("desc_missing_replacement", {
      qty: formatQuantity(c.quantity),
      unit: localizeUnit(c.unit),
      item: c.item_name,
    }).replace(/\s+/g, " ").trim();
  }
  return rawDesc;
}

/**
 * Format an ISO-8601 UTC timestamp for ledger rows in the active locale.
 */
export function formatShortDate(isoString) {
  if (!isoString) {
    return "";
  }
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    return "";
  }

  const now = new Date();
  const istOptions = { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit" };
  const dateFmt = new Intl.DateTimeFormat("en-CA", istOptions);
  const entryDay = dateFmt.format(date);
  const todayDay = dateFmt.format(now);

  const yesterday = new Date(now.getTime() - 86400000);
  const yesterdayDay = dateFmt.format(yesterday);

  if (entryDay === todayDay) {
    return t("today_word");
  }
  if (entryDay === yesterdayDay) {
    return t("yesterday_word");
  }

  return new Intl.DateTimeFormat(getBrowserLocale(getLanguage()), {
    timeZone: "Asia/Kolkata",
    day: "numeric",
    month: "short",
  }).format(date);
}

/**
 * Format a YYYY-MM-DD date string using the active locale (fallback to raw string).
 */
export function formatIsoDate(isoDate) {
  if (!isoDate) {
    return "";
  }
  const str = String(isoDate).trim();
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(str);
  if (!match) {
    return formatShortDate(str) || str;
  }
  const date = new Date(
    Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  );
  if (Number.isNaN(date.getTime())) {
    return str;
  }
  return new Intl.DateTimeFormat(getBrowserLocale(getLanguage()), {
    timeZone: "UTC",
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(date);
}
