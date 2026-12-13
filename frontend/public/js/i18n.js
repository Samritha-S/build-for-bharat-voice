/**
 * Dynamic Internationalization module (i18n.js).
 *
 * - Derives enabled UI languages dynamically from language-registry.js
 * - Loads and caches locale dictionaries on demand (memory + IndexedDB + SW Cache)
 * - Preserves saved language preference across reloads & offline launches
 * - Updates html[lang] and dir dynamically without requiring a page refresh
 * - Never exposes raw translation keys or silently falls back to English
 */

import { fetchLocaleJson } from "./api.js";
import {
  ACTIVE_LANGUAGES,
  getLanguageMeta,
  getUiEnabledLanguages,
  isUiSupported,
  normalizeLanguageCode,
} from "./language-registry.js";
import {
  listCachedLocaleCodes,
  loadCachedLocaleDictionary,
  saveCachedLocaleDictionary,
} from "./offline-db.js";
import { cacheLocaleInServiceWorker } from "./pwa.js";

const STORAGE_KEY = "voice_khata_language";
export const SUPPORTED_LANGUAGES = ACTIVE_LANGUAGES;

const catalogs = new Map();
const inFlightLoads = new Map();

let currentLanguage = "en-IN";
const listeners = new Set();
const warnedMissingKeys = new Set();

function readSavedLanguage() {
  if (typeof window === "undefined") return "en-IN";
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    const canonical = normalizeLanguageCode(saved);
    if (canonical && isUiSupported(canonical)) {
      return canonical;
    }
  } catch {
    // localStorage may be blocked in strict privacy modes
  }
  return "en-IN";
}

function writeSavedLanguage(lang) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_KEY, lang);
  } catch {
    // Ignore storage errors
  }
}

function applyHtmlLang(lang) {
  if (typeof document === "undefined" || !document.documentElement) return;
  const meta = getLanguageMeta(lang);
  document.documentElement.lang = meta.htmlLang || "en";
  document.documentElement.dir = meta.direction || "ltr";
  document.documentElement.dataset.locale = meta.code;
}

function isDevHost() {
  try {
    if (typeof window === "undefined") return false;
    const h = window.location?.hostname || "";
    return h === "localhost" || h === "127.0.0.1";
  } catch {
    return false;
  }
}

export function isLocaleLoaded(lang) {
  const canonical = normalizeLanguageCode(lang) || lang;
  const dict = catalogs.get(canonical);
  return Boolean(dict && Object.keys(dict).length > 0);
}

export function clearLocaleCacheForTests() {
  catalogs.clear();
  inFlightLoads.clear();
  warnedMissingKeys.clear();
}

export function seedLocaleCatalogForTests(lang, dict) {
  const canonical = normalizeLanguageCode(lang) || lang;
  if (dict && typeof dict === "object") {
    catalogs.set(canonical, { ...dict });
  }
}

/**
 * Dynamically load and cache a locale dictionary.
 * Order: in-memory cache -> network (/locales/<code>.json) -> IndexedDB fallback.
 */
export async function loadLocale(lang, { forceRefresh = false } = {}) {
  const canonical = normalizeLanguageCode(lang);
  if (!canonical || !isUiSupported(canonical)) {
    throw new Error(`UI localization is not enabled for ${lang}`);
  }

  if (!forceRefresh && isLocaleLoaded(canonical)) {
    return catalogs.get(canonical);
  }

  if (inFlightLoads.has(canonical)) {
    return inFlightLoads.get(canonical);
  }

  const meta = getLanguageMeta(canonical);
  const task = (async () => {
    try {
      const data = await fetchLocaleJson(meta.localeFile);
      if (data && typeof data === "object" && Object.keys(data).length > 0) {
        catalogs.set(canonical, data);
        await saveCachedLocaleDictionary(canonical, data).catch(() => {});
        cacheLocaleInServiceWorker(meta.localeFile);
        return data;
      }
    } catch (networkErr) {
      const offlineCached = await loadCachedLocaleDictionary(canonical).catch(
        () => null
      );
      if (offlineCached && Object.keys(offlineCached).length > 0) {
        catalogs.set(canonical, offlineCached);
        return offlineCached;
      }
      throw networkErr;
    }

    const offlineFallback = await loadCachedLocaleDictionary(canonical).catch(
      () => null
    );
    if (offlineFallback && Object.keys(offlineFallback).length > 0) {
      catalogs.set(canonical, offlineFallback);
      return offlineFallback;
    }
    throw new Error(`Empty locale dictionary for ${canonical}`);
  })().finally(() => {
    inFlightLoads.delete(canonical);
  });

  inFlightLoads.set(canonical, task);
  return task;
}

export async function prefetchLocale(lang) {
  try {
    await loadLocale(lang);
    return true;
  } catch {
    return false;
  }
}

export async function getCachedLocaleCodes() {
  const cached = new Set(await listCachedLocaleCodes().catch(() => []));
  for (const [code, dict] of catalogs.entries()) {
    if (dict && Object.keys(dict).length > 0) {
      cached.add(code);
    }
  }
  return getUiEnabledLanguages()
    .map((e) => e.code)
    .filter((code) => cached.has(code));
}

export async function initI18n() {
  currentLanguage = readSavedLanguage();
  applyHtmlLang(currentLanguage);

  try {
    await loadLocale(currentLanguage);
  } catch (err) {
    console.error(`Failed to load active locale ${currentLanguage}:`, err);
  }
}

export function getLanguage() {
  return currentLanguage;
}

/**
 * Switch the active UI language immediately without requiring a page reload.
 * Loads the target locale dictionary dynamically before notifying UI listeners.
 */
export async function setLanguage(lang) {
  const canonical = normalizeLanguageCode(lang);
  if (!canonical || !isUiSupported(canonical)) {
    return false;
  }

  try {
    await loadLocale(canonical);
  } catch (err) {
    console.error(`Failed to switch locale to ${canonical}:`, err);
    return false;
  }

  if (canonical === currentLanguage) {
    applyHtmlLang(canonical);
    return true;
  }

  currentLanguage = canonical;
  writeSavedLanguage(canonical);
  applyHtmlLang(canonical);
  listeners.forEach((fn) => fn(currentLanguage));
  return true;
}

export function onLanguageChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function getCatalog(lang = currentLanguage) {
  const canonical = normalizeLanguageCode(lang) || lang;
  return catalogs.get(canonical) || {};
}

/**
 * Translate a key in the active locale and interpolate {param} placeholders.
 * Never returns raw translation keys (e.g. "auth_sign_out") in the UI and
 * never silently falls back to English when another locale is active.
 */
export function t(key, params = {}) {
  const activeCatalog = catalogs.get(currentLanguage) || {};
  const hasActiveLoaded = Object.keys(activeCatalog).length > 0;
  let template = activeCatalog[key];

  if (template === undefined) {
    if (isDevHost() && hasActiveLoaded) {
      const warnKey = `${currentLanguage}:${key}`;
      if (!warnedMissingKeys.has(warnKey)) {
        warnedMissingKeys.add(warnKey);
        console.warn(`[i18n] Missing translation key "${key}" for ${currentLanguage}`);
      }
    }
    if (currentLanguage === "en-IN") {
      template = catalogs.get("en-IN")?.[key] ?? "";
    } else {
      template = "";
    }
  }

  let output = String(template);
  for (const [k, v] of Object.entries(params)) {
    output = output.replaceAll(`{${k}}`, String(v ?? ""));
  }
  return output;
}
