/**
 * Central extensible Indian language & capability registry (js/language-registry.js).
 *
 * Mirrors backend/app/languages.py and merges live secret-free capability
 * updates from GET /api/languages so UI, STT, TTS, NLU, and offline speech
 * support remain explicitly decoupled per language.
 */

function makePhase1Entry({
  code,
  nativeName,
  englishName,
  htmlLang,
  browserLang,
  script,
  localeStem,
  ttsSpeaker,
  capabilities,
  verificationStatus,
  notes,
  aliases = [],
}) {
  return {
    code,
    nativeName,
    englishName,
    htmlLang,
    browserLang: browserLang || code,
    script,
    direction: "ltr",
    phase: 1,
    localeFile: `/locales/${localeStem}.json?v=19`,
    stt: {
      provider: "sarvam",
      model: "saaras:v4",
      defaultMode: "transcribe",
      restCode: code,
      realtimeCode: code === "od-IN" ? "or-IN" : code,
      configured: false,
    },
    tts: {
      provider: "sarvam",
      model: "bulbul:v4-flash",
      speaker: ttsSpeaker,
      configured: false,
      elevenlabsConfigured: false,
    },
    capabilities: { ...capabilities },
    verificationStatus,
    notes,
    aliases,
    uiSupported: capabilities.ui === "verified" || capabilities.ui === "beta",
    sttStatus: capabilities.stt,
    ttsStatus: capabilities.tts,
  };
}

function makePhase2Entry({
  code,
  nativeName,
  englishName,
  htmlLang,
  script,
  direction = "ltr",
  notes,
  aliases = [],
}) {
  return {
    code,
    nativeName,
    englishName,
    htmlLang,
    browserLang: code,
    script,
    direction,
    phase: 2,
    localeFile: null,
    stt: {
      provider: "sarvam",
      model: "saaras:v4",
      defaultMode: "transcribe",
      restCode: code,
      realtimeCode: code,
      configured: false,
    },
    tts: {
      provider: null,
      model: null,
      speaker: null,
      configured: false,
      elevenlabsConfigured: false,
    },
    capabilities: {
      ui: "unsupported",
      stt: "candidate",
      tts: "unsupported",
      nlu: "unsupported",
      offline_stt: "unsupported",
    },
    verificationStatus: "candidate",
    notes,
    aliases,
    uiSupported: false,
    sttStatus: "candidate",
    ttsStatus: "unsupported",
  };
}

export const LANGUAGE_REGISTRY = [
  // ---- Phase 1: 11 Localised KHATA Languages ----
  makePhase1Entry({
    code: "en-IN",
    nativeName: "English",
    englishName: "English (India)",
    htmlLang: "en",
    browserLang: "en-IN",
    script: "Latin",
    localeStem: "en",
    ttsSpeaker: "simran_en_customer",
    capabilities: {
      ui: "verified",
      stt: "verified",
      tts: "verified",
      nlu: "verified",
      offline_stt: "requires_testing",
    },
    verificationStatus: "verified",
    notes: "Reference catalogue; supports English & Indian retail code-mixing.",
    aliases: ["en"],
  }),
  makePhase1Entry({
    code: "hi-IN",
    nativeName: "हिन्दी",
    englishName: "Hindi",
    htmlLang: "hi",
    browserLang: "hi-IN",
    script: "Devanagari",
    localeStem: "hi",
    ttsSpeaker: "kavya_hi_conversational",
    capabilities: {
      ui: "verified",
      stt: "verified",
      tts: "verified",
      nlu: "verified",
      offline_stt: "requires_testing",
    },
    verificationStatus: "verified",
    notes: "Devanagari & Hinglish NLU verified.",
    aliases: ["hi"],
  }),
  makePhase1Entry({
    code: "bn-IN",
    nativeName: "বাংলা",
    englishName: "Bengali",
    htmlLang: "bn",
    browserLang: "bn-IN",
    script: "Bengali",
    localeStem: "bn",
    ttsSpeaker: "roopa_bn_conversational",
    capabilities: {
      ui: "beta",
      stt: "verified",
      tts: "verified",
      nlu: "beta",
      offline_stt: "unsupported",
    },
    verificationStatus: "beta",
    notes: "UI & NLU lexicon complete; awaits native reviewer sign-off.",
    aliases: ["bn"],
  }),
  makePhase1Entry({
    code: "gu-IN",
    nativeName: "ગુજરાતી",
    englishName: "Gujarati",
    htmlLang: "gu",
    browserLang: "gu-IN",
    script: "Gujarati",
    localeStem: "gu",
    ttsSpeaker: "pooja_gu_conversational",
    capabilities: {
      ui: "beta",
      stt: "verified",
      tts: "verified",
      nlu: "beta",
      offline_stt: "unsupported",
    },
    verificationStatus: "beta",
    notes: "UI & NLU lexicon complete; awaits native reviewer sign-off.",
    aliases: ["gu"],
  }),
  makePhase1Entry({
    code: "kn-IN",
    nativeName: "ಕನ್ನಡ",
    englishName: "Kannada",
    htmlLang: "kn",
    browserLang: "kn-IN",
    script: "Kannada",
    localeStem: "kn",
    ttsSpeaker: "chaitra_kn_conversation",
    capabilities: {
      ui: "beta",
      stt: "verified",
      tts: "verified",
      nlu: "beta",
      offline_stt: "unsupported",
    },
    verificationStatus: "beta",
    notes: "UI & NLU lexicon complete; awaits native reviewer sign-off.",
    aliases: ["kn"],
  }),
  makePhase1Entry({
    code: "ml-IN",
    nativeName: "മലയാളം",
    englishName: "Malayalam",
    htmlLang: "ml",
    browserLang: "ml-IN",
    script: "Malayalam",
    localeStem: "ml",
    ttsSpeaker: "kavya_hi_conversational",
    capabilities: {
      ui: "beta",
      stt: "verified",
      tts: "beta",
      nlu: "beta",
      offline_stt: "unsupported",
    },
    verificationStatus: "beta",
    notes: "UI & NLU lexicon complete; uses verified cross-lingual bulbul:v4-flash compatible persona kavya_hi_conversational.",
    aliases: ["ml"],
  }),
  makePhase1Entry({
    code: "mr-IN",
    nativeName: "मराठी",
    englishName: "Marathi",
    htmlLang: "mr",
    browserLang: "mr-IN",
    script: "Devanagari",
    localeStem: "mr",
    ttsSpeaker: "ishita_mr_conversational",
    capabilities: {
      ui: "beta",
      stt: "verified",
      tts: "verified",
      nlu: "beta",
      offline_stt: "unsupported",
    },
    verificationStatus: "beta",
    notes: "Shares self-hosted Devanagari fonts; awaits native reviewer sign-off.",
    aliases: ["mr"],
  }),
  makePhase1Entry({
    code: "od-IN",
    nativeName: "ଓଡ଼ିଆ",
    englishName: "Odia",
    htmlLang: "or",
    browserLang: "or-IN",
    script: "Odia",
    localeStem: "od",
    ttsSpeaker: "roopa_bn_conversational",
    capabilities: {
      ui: "beta",
      stt: "verified",
      tts: "beta",
      nlu: "beta",
      offline_stt: "unsupported",
    },
    verificationStatus: "beta",
    notes: "Canonical Sarvam REST code od-IN; browser Intl/Speech & realtime map to or-IN; uses verified compatible persona roopa_bn_conversational.",
    aliases: ["or-IN", "or", "od"],
  }),
  makePhase1Entry({
    code: "pa-IN",
    nativeName: "ਪੰਜਾਬੀ",
    englishName: "Punjabi",
    htmlLang: "pa",
    browserLang: "pa-IN",
    script: "Gurmukhi",
    localeStem: "pa",
    ttsSpeaker: "anand_pa_customer",
    capabilities: {
      ui: "beta",
      stt: "verified",
      tts: "verified",
      nlu: "beta",
      offline_stt: "unsupported",
    },
    verificationStatus: "beta",
    notes: "Gurmukhi script UI & NLU lexicon complete; awaits native reviewer sign-off.",
    aliases: ["pa"],
  }),
  makePhase1Entry({
    code: "ta-IN",
    nativeName: "தமிழ்",
    englishName: "Tamil",
    htmlLang: "ta",
    browserLang: "ta-IN",
    script: "Tamil",
    localeStem: "ta",
    ttsSpeaker: "gokul_ta_narration",
    capabilities: {
      ui: "verified",
      stt: "verified",
      tts: "verified",
      nlu: "verified",
      offline_stt: "requires_testing",
    },
    verificationStatus: "verified",
    notes: "Tamil & Tanglish NLU with case-suffix stripping verified.",
    aliases: ["ta"],
  }),
  makePhase1Entry({
    code: "te-IN",
    nativeName: "తెలుగు",
    englishName: "Telugu",
    htmlLang: "te",
    browserLang: "te-IN",
    script: "Telugu",
    localeStem: "te",
    ttsSpeaker: "kavitha_te_conversation",
    capabilities: {
      ui: "beta",
      stt: "verified",
      tts: "verified",
      nlu: "beta",
      offline_stt: "unsupported",
    },
    verificationStatus: "beta",
    notes: "UI & NLU lexicon complete; awaits native reviewer sign-off.",
    aliases: ["te"],
  }),

  // ---- Phase 2: 12 Extensible Saaras v4 Candidate Languages ----
  makePhase2Entry({
    code: "as-IN",
    nativeName: "অসমীয়া",
    englishName: "Assamese",
    htmlLang: "as",
    script: "Bengali-Assamese",
    notes: "Needs Assamese UI locale, NLU lexicon, and TTS support verification.",
    aliases: ["as"],
  }),
  makePhase2Entry({
    code: "ur-IN",
    nativeName: "اردو",
    englishName: "Urdu",
    htmlLang: "ur",
    script: "Perso-Arabic",
    direction: "rtl",
    notes: "Requires RTL layout audit, Nastaliq/Naskh font support, UI locale, NLU lexicon, and TTS verification.",
    aliases: ["ur"],
  }),
  makePhase2Entry({
    code: "ne-IN",
    nativeName: "नेपाली",
    englishName: "Nepali",
    htmlLang: "ne",
    script: "Devanagari",
    notes: "Devanagari fonts already present; needs Nepali UI locale, NLU lexicon, and TTS.",
    aliases: ["ne"],
  }),
  makePhase2Entry({
    code: "kok-IN",
    nativeName: "कोंकणी",
    englishName: "Konkani",
    htmlLang: "kok",
    script: "Devanagari",
    notes: "Devanagari fonts already present; needs Konkani UI locale, NLU lexicon, and TTS.",
    aliases: ["kok"],
  }),
  makePhase2Entry({
    code: "ks-IN",
    nativeName: "کٲشُر",
    englishName: "Kashmiri",
    htmlLang: "ks",
    script: "Perso-Arabic",
    direction: "rtl",
    notes: "Requires RTL layout, Perso-Arabic font shaping, UI locale, NLU lexicon, and TTS.",
    aliases: ["ks"],
  }),
  makePhase2Entry({
    code: "sd-IN",
    nativeName: "سنڌي",
    englishName: "Sindhi",
    htmlLang: "sd",
    script: "Perso-Arabic",
    direction: "rtl",
    notes: "Requires RTL layout, Arabic-Sindhi font support, UI locale, NLU lexicon, and TTS.",
    aliases: ["sd"],
  }),
  makePhase2Entry({
    code: "sa-IN",
    nativeName: "संस्कृतम्",
    englishName: "Sanskrit",
    htmlLang: "sa",
    script: "Devanagari",
    notes: "Devanagari fonts already present; needs Sanskrit UI locale, NLU lexicon, and TTS.",
    aliases: ["sa"],
  }),
  makePhase2Entry({
    code: "sat-IN",
    nativeName: "ᱥᱟᱱᱛᱟᱲᱤ",
    englishName: "Santali",
    htmlLang: "sat",
    script: "Ol Chiki",
    notes: "Requires Ol Chiki font support, UI locale, NLU lexicon, and TTS.",
    aliases: ["sat"],
  }),
  makePhase2Entry({
    code: "mni-IN",
    nativeName: "ꯃꯩꯇꯩꯂꯣꯟ",
    englishName: "Manipuri",
    htmlLang: "mni",
    script: "Meetei Mayek",
    notes: "Requires Meetei Mayek font support, UI locale, NLU lexicon, and TTS.",
    aliases: ["mni"],
  }),
  makePhase2Entry({
    code: "brx-IN",
    nativeName: "बड़ो",
    englishName: "Bodo",
    htmlLang: "brx",
    script: "Devanagari",
    notes: "Devanagari fonts already present; needs Bodo UI locale, NLU lexicon, and TTS.",
    aliases: ["brx"],
  }),
  makePhase2Entry({
    code: "mai-IN",
    nativeName: "मैथिली",
    englishName: "Maithili",
    htmlLang: "mai",
    script: "Devanagari",
    notes: "Devanagari fonts already present; needs Maithili UI locale, NLU lexicon, and TTS.",
    aliases: ["mai"],
  }),
  makePhase2Entry({
    code: "doi-IN",
    nativeName: "डोगरी",
    englishName: "Dogri",
    htmlLang: "doi",
    script: "Devanagari",
    notes: "Devanagari fonts already present; needs Dogri UI locale, NLU lexicon, and TTS.",
    aliases: ["doi"],
  }),
];

const _ALIAS_INDEX = new Map();
function rebuildAliasIndex() {
  _ALIAS_INDEX.clear();
  for (const entry of LANGUAGE_REGISTRY) {
    _ALIAS_INDEX.set(entry.code.toLowerCase(), entry);
    for (const alias of entry.aliases || []) {
      _ALIAS_INDEX.set(String(alias).toLowerCase(), entry);
    }
  }
}
rebuildAliasIndex();

export const ACTIVE_LANGUAGES = LANGUAGE_REGISTRY.filter((l) => l.uiSupported).map(
  (l) => l.code
);

export function getLanguageRegistry() {
  return LANGUAGE_REGISTRY;
}

export function getPhase1Languages() {
  return LANGUAGE_REGISTRY.filter((l) => l.phase === 1);
}

export function getPhase2Languages() {
  return LANGUAGE_REGISTRY.filter((l) => l.phase === 2);
}

export function getUiEnabledLanguages() {
  return LANGUAGE_REGISTRY.filter((l) => l.uiSupported && Boolean(l.localeFile));
}

export function normalizeLanguageCode(code) {
  if (!code || typeof code !== "string") return null;
  const cleaned = code.trim().replace("_", "-").toLowerCase();
  const hit = _ALIAS_INDEX.get(cleaned);
  return hit ? hit.code : null;
}

export function getLanguageMeta(code) {
  const canonical = normalizeLanguageCode(code);
  if (canonical) {
    const found = LANGUAGE_REGISTRY.find((l) => l.code === canonical);
    if (found) return found;
  }
  return LANGUAGE_REGISTRY[0];
}

export function isUiSupported(code) {
  const canonical = normalizeLanguageCode(code);
  if (!canonical) return false;
  const meta = getLanguageMeta(canonical);
  return Boolean(meta.uiSupported && meta.localeFile);
}

export function getBrowserLocale(code) {
  const meta = getLanguageMeta(code);
  return meta.browserLang || meta.code || "en-IN";
}

export function getSpeechRecognitionLocale(code) {
  return getBrowserLocale(code);
}

export function hasWorkingStt(code) {
  const meta = getLanguageMeta(code);
  const st = meta.capabilities?.stt;
  return st === "verified" || st === "beta";
}

export function hasWorkingTts(code) {
  const meta = getLanguageMeta(code);
  const st = meta.capabilities?.tts;
  if (st !== "verified" && st !== "beta" && st !== "requires_testing") {
    return false;
  }
  return Boolean(meta.tts?.provider);
}

export function getLanguageStatusKey(entryOrCode) {
  const meta =
    typeof entryOrCode === "string" ? getLanguageMeta(entryOrCode) : entryOrCode;
  if (!meta) return "lang_status_coming_soon";
  const caps = meta.capabilities || {};
  if (meta.phase === 2 || caps.ui === "unsupported" || caps.ui === "candidate") {
    return "lang_status_coming_soon";
  }
  if (
    caps.ui === "verified" &&
    caps.stt === "verified" &&
    caps.tts === "verified" &&
    caps.nlu === "verified"
  ) {
    return "lang_status_fully_supported";
  }
  if (caps.ui === "verified" && caps.stt === "unsupported") {
    return "lang_status_ui_only";
  }
  return "lang_status_beta";
}

/**
 * Merge authoritative capability metadata returned by GET /api/languages.
 */
export function mergeRemoteLanguageCatalogue(remoteList) {
  if (!Array.isArray(remoteList) || remoteList.length === 0) {
    return LANGUAGE_REGISTRY;
  }

  for (const remote of remoteList) {
    if (!remote || typeof remote.code !== "string") continue;
    const local = LANGUAGE_REGISTRY.find((item) => item.code === remote.code);
    if (!local) continue;

    if (remote.native_name) local.nativeName = remote.native_name;
    if (remote.english_name) local.englishName = remote.english_name;
    if (remote.html_lang) local.htmlLang = remote.html_lang;
    if (remote.browser_lang) local.browserLang = remote.browser_lang;
    if (remote.locale_file !== undefined) local.localeFile = remote.locale_file;
    if (remote.verification_status) {
      local.verificationStatus = remote.verification_status;
    }
    if (remote.notes !== undefined) local.notes = remote.notes;

    if (remote.capabilities && typeof remote.capabilities === "object") {
      local.capabilities = { ...local.capabilities, ...remote.capabilities };
      local.uiSupported =
        (local.capabilities.ui === "verified" || local.capabilities.ui === "beta") &&
        Boolean(local.localeFile);
      local.sttStatus = local.capabilities.stt;
      local.ttsStatus = local.capabilities.tts;
    }

    if (remote.stt && typeof remote.stt === "object") {
      local.stt = {
        provider: remote.stt.provider || local.stt.provider,
        model: remote.stt.model || local.stt.model,
        defaultMode: remote.stt.default_mode || local.stt.defaultMode,
        restCode: remote.stt.rest_code || local.stt.restCode,
        realtimeCode: remote.stt.realtime_code || local.stt.realtimeCode,
        configured: Boolean(remote.stt.configured),
      };
    }

    if (remote.tts && typeof remote.tts === "object") {
      local.tts = {
        provider: remote.tts.provider ?? local.tts.provider,
        model: remote.tts.model ?? local.tts.model,
        speaker: remote.tts.speaker ?? local.tts.speaker,
        configured: Boolean(remote.tts.configured),
        elevenlabsConfigured: Boolean(remote.tts.elevenlabs_configured),
      };
    }
  }

  const nextActive = LANGUAGE_REGISTRY.filter((l) => l.uiSupported).map((l) => l.code);
  ACTIVE_LANGUAGES.splice(0, ACTIVE_LANGUAGES.length, ...nextActive);
  rebuildAliasIndex();
  return LANGUAGE_REGISTRY;
}
