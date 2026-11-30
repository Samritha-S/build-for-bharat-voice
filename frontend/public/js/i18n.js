/**
 * Internationalization module (i18n.js).
 *
 * - Loads /locales/en.json, /locales/hi.json, /locales/ta.json
 * - Remembers the active language in localStorage (guarded with try/catch)
 * - Updates html[lang] ("en", "hi", "ta") without reloading the page
 */

import { fetchLocaleJson } from "./api.js";

const STORAGE_KEY = "voice_khata_language";
export const SUPPORTED_LANGUAGES = ["en-IN", "hi-IN", "ta-IN"];

const HTML_LANG_MAP = {
  "en-IN": "en",
  "hi-IN": "hi",
  "ta-IN": "ta",
};

const LOCALE_FILE_MAP = {
  "en-IN": "/locales/en.json",
  "hi-IN": "/locales/hi.json",
  "ta-IN": "/locales/ta.json",
};

const catalogs = {
  "en-IN": {},
  "hi-IN": {},
  "ta-IN": {},
};

let currentLanguage = "en-IN";
const listeners = new Set();

function readSavedLanguage() {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved && SUPPORTED_LANGUAGES.includes(saved)) {
      return saved;
    }
  } catch {
    // localStorage may be blocked in strict privacy modes
  }
  return "en-IN";
}

function writeSavedLanguage(lang) {
  try {
    window.localStorage.setItem(STORAGE_KEY, lang);
  } catch {
    // Ignore storage errors
  }
}

function applyHtmlLang(lang) {
  const shortLang = HTML_LANG_MAP[lang] || "en";
  document.documentElement.lang = shortLang;
  document.documentElement.dataset.locale = lang;
}

export async function initI18n() {
  currentLanguage = readSavedLanguage();
  applyHtmlLang(currentLanguage);

  await Promise.all(
    SUPPORTED_LANGUAGES.map(async (lang) => {
      try {
        catalogs[lang] = await fetchLocaleJson(LOCALE_FILE_MAP[lang]);
      } catch (err) {
        console.error(`Failed to load locale ${lang}:`, err);
      }
    })
  );
}

export function getLanguage() {
  return currentLanguage;
}

export function setLanguage(lang) {
  if (!SUPPORTED_LANGUAGES.includes(lang) || lang === currentLanguage) {
    return;
  }
  currentLanguage = lang;
  writeSavedLanguage(lang);
  applyHtmlLang(lang);
  listeners.forEach((fn) => fn(currentLanguage));
}

export function onLanguageChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/**
 * Translate a key in the active locale and interpolate {param} placeholders.
 */
export function t(key, params = {}) {
  const activeCatalog = catalogs[currentLanguage] || {};
  const fallbackCatalog = catalogs["en-IN"] || {};
  let template = activeCatalog[key] ?? fallbackCatalog[key] ?? key;

  for (const [k, v] of Object.entries(params)) {
    template = template.replaceAll(`{${k}}`, String(v ?? ""));
  }
  return template;
}
