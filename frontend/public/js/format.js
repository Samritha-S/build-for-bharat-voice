/**
 * Currency and date formatting helpers (design.md section 9).
 */

import { getLanguage, t } from "./i18n.js";

const rupeeFormatter = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 0,
});

/**
 * Format an integer amount in Indian rupee grouping with ₹ symbol (e.g. "₹1,00,000").
 */
export function formatRupees(amount) {
  const num = Number(amount) || 0;
  const absFormatted = rupeeFormatter.format(Math.abs(Math.trunc(num)));
  return num < 0 ? `-₹ ${absFormatted}` : `₹ ${absFormatted}`;
}

/**
 * Format an integer amount using Indian grouping without the currency symbol.
 */
export function formatNumber(amount) {
  const num = Number(amount) || 0;
  return rupeeFormatter.format(Math.abs(Math.trunc(num)));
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

  return new Intl.DateTimeFormat(getLanguage(), {
    timeZone: "Asia/Kolkata",
    day: "numeric",
    month: "short",
  }).format(date);
}
