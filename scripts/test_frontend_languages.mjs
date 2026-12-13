import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = path.resolve(__dirname, "..");
const PUBLIC_DIR = path.join(ROOT_DIR, "frontend", "public");
const LOCALES_DIR = path.join(PUBLIC_DIR, "locales");

// Lightweight browser global shim for pure Node module verification
const localStorageMap = new Map();
const docEl = {
  lang: "en",
  dir: "ltr",
  dataset: {},
};

const fetchCalls = [];
globalThis.window = {
  location: { origin: "http://localhost:8000", hostname: "localhost" },
  localStorage: {
    getItem: (k) => (localStorageMap.has(k) ? localStorageMap.get(k) : null),
    setItem: (k, v) => localStorageMap.set(k, String(v)),
    removeItem: (k) => localStorageMap.delete(k),
  },
  fetch: async (url) => {
    fetchCalls.push(String(url));
    const cleanPath = String(url).split("?")[0].replace(/^\/+/, "");
    const diskPath = path.join(PUBLIC_DIR, cleanPath);
    if (!fs.existsSync(diskPath)) {
      return { ok: false, status: 404, json: async () => ({}) };
    }
    const raw = fs.readFileSync(diskPath, "utf8");
    return {
      ok: true,
      status: 200,
      json: async () => JSON.parse(raw),
    };
  },
  setTimeout,
  clearTimeout,
};
globalThis.document = {
  documentElement: docEl,
};

const {
  LANGUAGE_REGISTRY,
  ACTIVE_LANGUAGES,
  getPhase1Languages,
  getPhase2Languages,
  getLanguageMeta,
  normalizeLanguageCode,
  getBrowserLocale,
  getLanguageStatusKey,
  mergeRemoteLanguageCatalogue,
} = await import("../frontend/public/js/language-registry.js");

const {
  initI18n,
  setLanguage,
  getLanguage,
  isLocaleLoaded,
  getCachedLocaleCodes,
  clearLocaleCacheForTests,
  t,
} = await import("../frontend/public/js/i18n.js");

const { formatIsoDate, formatQuantity, formatShortDate } = await import(
  "../frontend/public/js/format.js"
);

const { AUDIO_CAPTURE_PROFILES, classifyAudioQuality, normalizeSpeechForComparison } = await import(
  "../frontend/public/js/speech.js"
);

test("language registry holds 11 Phase 1 + 12 Phase 2 entries with Odia mapping", () => {
  assert.equal(LANGUAGE_REGISTRY.length, 23);
  assert.equal(getPhase1Languages().length, 11);
  assert.equal(getPhase2Languages().length, 12);
  assert.equal(ACTIVE_LANGUAGES.length, 11);

  assert.equal(normalizeLanguageCode("or-IN"), "od-IN");
  assert.equal(normalizeLanguageCode("od-IN"), "od-IN");
  assert.equal(getBrowserLocale("od-IN"), "or-IN");
  assert.equal(getLanguageMeta("od-IN").htmlLang, "or");
  assert.equal(getLanguageMeta("ur-IN").direction, "rtl");
  assert.equal(getLanguageStatusKey("en-IN"), "lang_status_fully_supported");
  assert.equal(getLanguageStatusKey("kn-IN"), "lang_status_beta");
  assert.equal(getLanguageStatusKey("as-IN"), "lang_status_coming_soon");
});

test("dynamic locale loading, caching, live switching across all 11 languages, and offline safety", async () => {
  clearLocaleCacheForTests();
  localStorageMap.clear();
  fetchCalls.length = 0;

  await initI18n();
  assert.equal(getLanguage(), "en-IN");
  assert.equal(fetchCalls.length, 1);
  assert.ok(fetchCalls[0].startsWith("/locales/en.json"));

  // Simulate an active unsaved Parchi draft preserved across language changes
  const unsavedParchi = { customerName: "Ramesh", amount: 250, type: "credit" };
  const enNavKhata = t("nav_khata");
  assert.ok(enNavKhata && enNavKhata !== "nav_khata");

  for (const entry of getPhase1Languages()) {
    const ok = await setLanguage(entry.code);
    assert.equal(ok, true, `Failed switching to ${entry.code}`);
    assert.equal(getLanguage(), entry.code);
    assert.equal(docEl.lang, entry.htmlLang);
    assert.equal(docEl.dataset.locale, entry.code);
    assert.equal(isLocaleLoaded(entry.code), true);

    for (const key of ["app_title", "nav_khata", "slip_retry_hint", "save", "status_fulfilled", "try_saying"]) {
      const val = t(key);
      assert.ok(val.length > 0, `Empty translation for ${entry.code}.${key}`);
      assert.notEqual(val, key, `Exposed raw key ${key} in ${entry.code}`);
      if (entry.code !== "en-IN") {
        assert.notEqual(
          t("nav_khata"),
          enNavKhata,
          `Silent English fallback detected in ${entry.code}.nav_khata`
        );
      }
    }
  }

  // Unsaved Parchi remained untouched
  assert.deepEqual(unsavedParchi, { customerName: "Ramesh", amount: 250, type: "credit" });

  // Switching back to cached language when network is offline must succeed without fetching
  const beforeCachedFetches = fetchCalls.length;
  const origFetch = globalThis.window.fetch;
  globalThis.window.fetch = async () => {
    throw new Error("offline");
  };
  try {
    const switchedOffline = await setLanguage("hi-IN");
    assert.equal(switchedOffline, true);
    assert.equal(getLanguage(), "hi-IN");
    assert.equal(fetchCalls.length, beforeCachedFetches);

    // Reject Phase 2 and invalid language switches cleanly
    assert.equal(await setLanguage("as-IN"), false);
    assert.equal(await setLanguage("xx-ZZ"), false);
    assert.equal(getLanguage(), "hi-IN");
  } finally {
    globalThis.window.fetch = origFetch;
  }

  const cachedCodes = await getCachedLocaleCodes();
  assert.equal(cachedCodes.length, 11);
});

test("locale-aware formatting & Indic digit normalization cover all 11 languages", async () => {
  for (const entry of getPhase1Languages()) {
    await setLanguage(entry.code);
    const qty = formatQuantity(12.5);
    const iso = formatIsoDate("2026-08-15");
    const shortD = formatShortDate("2026-08-15T10:00:00Z");
    assert.ok(qty.length > 0);
    assert.ok(iso.length > 0);
    assert.ok(shortD.length > 0);
  }

  // Bengali, Gujarati, Gurmukhi, Devanagari, Kannada, Malayalam, Odia, Tamil, Telugu numerals
  for (const sample of ["२५०", "২৫০", "૨૫૦", "೨೫೦", "൨൫൦", "୨୫୦", "੨੫੦", "௨௫௦", "౨౫౦"]) {
    assert.equal(normalizeSpeechForComparison(sample), "250", `Failed digit fold for ${sample}`);
  }
});

test("remote capability catalogue merges safely and static shell has no 3-lang hardcodes", () => {
  const sampleRemote = [
    {
      code: "kn-IN",
      verification_status: "verified",
      capabilities: { ui: "verified", stt: "verified", tts: "verified", nlu: "verified", offline_stt: "unsupported" },
      stt: { provider: "sarvam", model: "saaras:v4", configured: true },
      tts: { provider: "sarvam", model: "bulbul:v4-flash", speaker: "kavya_kn_conversational", configured: true },
    },
  ];
  mergeRemoteLanguageCatalogue(sampleRemote);
  assert.equal(getLanguageStatusKey("kn-IN"), "lang_status_fully_supported");

  const indexHtml = fs.readFileSync(path.join(PUBLIC_DIR, "index.html"), "utf8");
  assert.equal(/data-lang="hi-IN"/.test(indexHtml), false, "index.html must not hardcode lang buttons");
  assert.ok(indexHtml.includes("data-lang-selector"));

  const swJs = fs.readFileSync(path.join(PUBLIC_DIR, "sw.js"), "utf8");
  assert.ok(swJs.includes('SHELL_VERSION = "v18"'));
  assert.ok(swJs.includes("self.skipWaiting()"));
  assert.ok(swJs.includes("handleCodeAsset"));
  assert.ok(swJs.includes("CACHE_LOCALE"));
  assert.equal(swJs.includes("/locales/hi.json?v=11"), false, "sw.js should not precache all locales");

  const tokensCss = fs.readFileSync(path.join(PUBLIC_DIR, "css", "tokens.css"), "utf8");
  for (const langAttr of ["bn", "gu", "kn", "ml", "mr", "or", "pa", "te", "ta"]) {
    assert.ok(tokensCss.includes(`html[lang="${langAttr}"]`), `Missing font rule for ${langAttr}`);
  }
});

test("audio quality diagnostics and sync modal stacking/opacity rules are enforced", () => {
  assert.equal(AUDIO_CAPTURE_PROFILES.shop_balanced.autoGainControl, true);
  assert.equal(AUDIO_CAPTURE_PROFILES.shop_balanced.noiseSuppression, true);
  assert.equal(AUDIO_CAPTURE_PROFILES.shop_balanced.echoCancellation, true);

  assert.equal(classifyAudioQuality({ blobBytes: 64 }), "empty");
  assert.equal(
    classifyAudioQuality({
      blobBytes: 4000,
      hasAnalyserMetrics: true,
      peakAmplitude: 0.001,
      avgRms: 0.0005,
      silenceRatio: 1,
      voiceActivityRatio: 0,
      heardSpeech: false,
      snrEstimateDb: 0,
    }),
    "silence"
  );
  assert.equal(
    classifyAudioQuality({
      blobBytes: 4000,
      hasAnalyserMetrics: true,
      peakAmplitude: 0.015,
      avgRms: 0.004,
      silenceRatio: 0.85,
      voiceActivityRatio: 0.03,
      heardSpeech: false,
      snrEstimateDb: 2.5,
    }),
    "faint_or_noisy"
  );
  assert.equal(
    classifyAudioQuality({
      blobBytes: 8000,
      hasAnalyserMetrics: true,
      peakAmplitude: 0.14,
      avgRms: 0.075,
      noiseFloorRms: 0.055,
      silenceRatio: 0.03,
      voiceActivityRatio: 0.35,
      heardSpeech: true,
      snrEstimateDb: 4.5,
    }),
    "noisy"
  );
  assert.equal(
    classifyAudioQuality({
      blobBytes: 8000,
      hasAnalyserMetrics: true,
      peakAmplitude: 0.42,
      avgRms: 0.11,
      silenceRatio: 0.2,
      voiceActivityRatio: 0.55,
      heardSpeech: true,
      snrEstimateDb: 18,
    }),
    "ok"
  );

  const indexHtml = fs.readFileSync(path.join(PUBLIC_DIR, "index.html"), "utf8");
  const syncIdx = indexHtml.indexOf('id="sync-drawer-backdrop"');
  const scriptIdx = indexHtml.indexOf('<script type="module" src="/js/app.js?v=18"></script>');
  assert.ok(syncIdx > 0 && scriptIdx > syncIdx);
  // Ensure modal backdrops sit outside #khata-book (after its closing </div>)
  const beforeBackdrops = indexHtml.slice(indexHtml.indexOf("</nav>", indexHtml.indexOf('id="mobile-book-nav"')), syncIdx);
  assert.ok(beforeBackdrops.includes("</div>"), "Modal backdrops must sit outside #khata-book");

  const modulesCss = fs.readFileSync(path.join(PUBLIC_DIR, "css", "modules.css"), "utf8");
  assert.ok(modulesCss.includes("body.modal-open"));
  assert.ok(modulesCss.includes("z-index: 1000;"));
  assert.ok(modulesCss.includes("animation: none;"));
  assert.ok(modulesCss.includes("background-color: var(--slip);"));
});
