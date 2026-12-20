/**
 * Conversation state machine, hands-free session layer, and Shop mode attention window (js/state.js).
 *
 * Implements:
 * - Hands-free session loop with 600 ms post-speech delay before opening the mic (Items B, F4).
 * - Shop mode (default ON, persisted in localStorage):
 *     - Attention window opens on seal tap, Space, or "Khata" wake word.
 *     - Stays open 12 s after accepted command / answer / save / spoken reply ends,
 *       or 30 s while a question (confirm, clarify, choose, large_confirm) is pending.
 *     - When closed, keeps listening in "waiting" state ("Say Khata, or tap") and sends
 *       gate: "wake_required" to /api/voice/interpret, ignoring non-wake chatter silently.
 * - Noise-immune UNKNOWN handling in Shop mode (F4):
 *     - Faintly shows heard text on writing line for 1.5 s then clears; no speech, no state change.
 *     - Spoken help plays only once if the very first utterance after an explicit seal tap is unknown.
 *     - Pending slip failures increment only when at least one recognised word was heard.
 * - speechSynthesis.cancel() called strictly for barge-in and language switch (Item A).
 */

import {
  ApiError,
  addShopVocabularyTerm,
  approveDeliveryDiscrepancy,
  correctEntry,
  createAuditCheckpoint,
  createCommitmentsFromDelivery,
  createDelivery,
  createEntry,
  createInventoryItem,
  createLostSale,
  createPasskeyChallenge,
  createPromise,
  createStaffAccount,
  createStockMovement,
  decidePendingApproval,
  deleteOwnerPasskey,
  deleteShopVocabularyTerm,
  deleteVoiceId,
  enrolVoiceId,
  enterDemoUser,
  fetchAuditEvents,
  fetchCustomerDetail,
  fetchCustomers,
  fetchDeliveries,
  fetchDeliveryDetail,
  fetchInventory,
  fetchLanguageCatalogue,
  fetchLostSales,
  fetchMe,
  fetchOverview,
  fetchPendingApprovals,
  fetchPromiseDetail,
  fetchPromises,
  fetchSecurityNotifications,
  fetchSecurityStatus,
  fetchShopVocabulary,
  fetchStaffAccounts,
  fetchTodaySummary,
  fetchVoiceProviders,
  fulfilPromise,
  hasCsrfToken,
  interpretVoice,
  lockOwnerSession,
  loginUser,
  logoutUser,
  markSecurityNotificationRead,
  matchVoiceId,
  onUnauthorized,
  registerOwnerPasskey,
  registerUser,
  seedDemoKhata,
  transcribeVoiceAudio,
  updateLostSaleReason,
  updateSecuritySettings,
  updateStaffAccount,
  verifyAuditChain,
  verifyOwnerStepUp,
  voidEntry,
} from "./api.js";
import { formatIsoDate, formatNumber } from "./format.js";
import { logDebug, setDebugNoiseState } from "./debug.js";
import {
  SUPPORTED_LANGUAGES,
  getCachedLocaleCodes,
  getLanguage,
  onLanguageChange,
  prefetchLocale,
  setLanguage,
  t,
} from "./i18n.js";
import {
  getLanguageMeta,
  hasWorkingTts,
  isUiSupported,
  mergeRemoteLanguageCatalogue,
  normalizeLanguageCode,
} from "./language-registry.js";
import { clearAllUnlockedShopKeys } from "./local-crypto.js";
import {
  configureLocalLockPin,
  deleteOfflineAudio,
  deleteSyncItem,
  enqueueSyncItem,
  getLocalLockStatus,
  getStorageEstimate,
  initOfflineStorage,
  listOfflineAudio,
  listSyncItems,
  loadAllReferenceSlices,
  loadLocalAccountContext,
  purgeExpiredAudio,
  putOfflineAudio,
  putOfflineDraft,
  removeLocalLockPin,
  saveLocalAccountContext,
  saveReferenceSlice,
  updateSyncItem,
  verifyLocalLockPin,
  wipeShopLocalData,
} from "./offline-db.js";
import {
  applySwUpdate,
  configurePwaCallbacks,
  initPwa,
  promptPwaInstall,
  requestBackgroundSync,
} from "./pwa.js";
import {
  SPEECH_CONFIG,
  abortMediaRecording,
  cancelSpeech,
  checkOfflineLanguageAvailability,
  consumeLastUtteranceVoiceSample,
  getOnDeviceCapabilities,
  getLastTtsPlaybackDiagnostics,
  installOfflineLanguagePack,
  isMediaRecorderSupported,
  isMediaRecordingActive,
  isSpeaking,
  isSpeechRecognitionSupported,
  replayLastSpeech,
  speakText,
  startAudioMonitor,
  startListening,
  startMediaRecording,
  startUtteranceVoiceCapture,
  stopAudioMonitor,
  stopListening,
  stopMediaRecording,
  stopUtteranceVoiceCapture,
  unlockAudioPlayback,
} from "./speech.js";
import {
  clearSyncBackoffTimer,
  completeQueuedConfirmation,
  runSyncCycle,
} from "./sync-engine.js";

export const STATES = {
  IDLE: "IDLE",
  LISTENING: "LISTENING",
  INTERPRETING: "INTERPRETING",
  CLARIFYING: "CLARIFYING",
  CONFIRMING: "CONFIRMING",
  ANSWERING: "ANSWERING",
  UNKNOWN: "UNKNOWN",
  SAVING: "SAVING",
  SAVED: "SAVED",
};

export const QUICK_SAVE_CONFIG = {
  QUICK_SAVE_MAX: 5000,
  VETO_WINDOW_MS: 3000,
  MIN_CONFIDENCE: 0.85,
};

const POST_SPEECH_LISTEN_DELAY_MS = SPEECH_CONFIG.POST_SPEECH_LISTEN_DELAY_MS; // 600 ms
const SESSION_SILENCE_PAUSE_MS = 20_000;
const MAX_CONSECUTIVE_FAILURES = 3;
const LARGE_AMOUNT_THRESHOLD = 100_000;
const ATTENTION_COMMAND_MS = 12_000;
const ATTENTION_QUESTION_MS = 30_000;
const FAINT_UNKNOWN_CLEAR_MS = 1_500;
const SHOP_MODE_STORAGE_KEY = "voice_khata_shop_mode";
const AUTO_LANG_STORAGE_KEY = "voice_khata_auto_language";
const AUDIO_PROFILE_STORAGE_KEY = "voice_khata_audio_profile";
const QUICK_SAVE_STORAGE_KEY = "voice_khata_quick_save";
const OFFLINE_ONLY_STORAGE_KEY = "voice_khata_offline_only";
const DATA_SAVER_STORAGE_KEY = "voice_khata_data_saver";
const AUTO_SPEAK_STORAGE_KEY = "voice_khata_auto_speak";
const LAST_LANG_STORAGE_KEY = "lastLanguage";
const MRU_LANGS_STORAGE_KEY = "voice_khata_mru_langs";
const AUTO_LANG_FAILURE_THRESHOLD = 2;
const AUTO_LANG_MAX_PROBES = 3;
const MANUAL_LANG_LOCK_MS = 120_000;
const AUTO_LANG_COOLDOWN_MS = 20_000;
const AUTO_LANG_LOW_CONFIDENCE = 0.3;

let mruLanguages = [...SUPPORTED_LANGUAGES];

function generateClientRequestId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function readSavedShopMode() {
  try {
    const saved = window.localStorage.getItem(SHOP_MODE_STORAGE_KEY);
    if (saved === "off") {
      return false;
    }
    return true;
  } catch {
    return true;
  }
}

function writeSavedShopMode(enabled) {
  try {
    window.localStorage.setItem(SHOP_MODE_STORAGE_KEY, enabled ? "on" : "off");
  } catch {
    // Ignore storage failures
  }
}

function readSavedAudioCaptureProfile() {
  try {
    const saved = window.localStorage.getItem(AUDIO_PROFILE_STORAGE_KEY);
    return saved === "raw_quiet" ? "raw_quiet" : "shop_balanced";
  } catch {
    return "shop_balanced";
  }
}

function writeSavedAudioCaptureProfile(profile) {
  try {
    window.localStorage.setItem(AUDIO_PROFILE_STORAGE_KEY, profile);
  } catch {
    // Ignore storage failures
  }
}

function readSavedAutoLanguage() {
  try {
    const saved = window.localStorage.getItem(AUTO_LANG_STORAGE_KEY);
    if (saved === "off") {
      return false;
    }
    return true;
  } catch {
    return true;
  }
}

function writeSavedAutoLanguage(enabled) {
  try {
    window.localStorage.setItem(AUTO_LANG_STORAGE_KEY, enabled ? "on" : "off");
  } catch {
    // Ignore storage failures
  }
}

function readSavedQuickSave() {
  try {
    const saved = window.localStorage.getItem(QUICK_SAVE_STORAGE_KEY);
    if (saved === "off") {
      return false;
    }
    return true;
  } catch {
    return true;
  }
}

function writeSavedQuickSave(enabled) {
  try {
    window.localStorage.setItem(QUICK_SAVE_STORAGE_KEY, enabled ? "on" : "off");
  } catch {
    // Ignore storage failures
  }
}

function readSavedOfflineOnly() {
  try {
    return window.localStorage.getItem(OFFLINE_ONLY_STORAGE_KEY) === "on";
  } catch {
    return false;
  }
}

function writeSavedOfflineOnly(enabled) {
  try {
    window.localStorage.setItem(OFFLINE_ONLY_STORAGE_KEY, enabled ? "on" : "off");
  } catch {
    // Ignore storage failures
  }
}

function readSavedDataSaver() {
  try {
    return window.localStorage.getItem(DATA_SAVER_STORAGE_KEY) === "on";
  } catch {
    return false;
  }
}

function writeSavedDataSaver(enabled) {
  try {
    window.localStorage.setItem(DATA_SAVER_STORAGE_KEY, enabled ? "on" : "off");
    if (document?.documentElement) {
      document.documentElement.dataset.dataSaver = enabled ? "on" : "off";
    }
  } catch {
    // Ignore storage failures
  }
}

function readSavedAutoSpeak() {
  try {
    const val = window.localStorage.getItem(AUTO_SPEAK_STORAGE_KEY);
    return val !== "off";
  } catch {
    return true;
  }
}

function writeSavedAutoSpeak(enabled) {
  try {
    window.localStorage.setItem(AUTO_SPEAK_STORAGE_KEY, enabled ? "on" : "off");
  } catch {
    // Ignore storage failures
  }
}

function readSavedMruLanguages(initialActiveLang) {
  const ordered = [];
  const pushValid = (lang) => {
    if (SUPPORTED_LANGUAGES.includes(lang) && !ordered.includes(lang)) {
      ordered.push(lang);
    }
  };

  pushValid(initialActiveLang);

  try {
    const lastSaved = window.localStorage.getItem(LAST_LANG_STORAGE_KEY);
    pushValid(lastSaved);
  } catch {
    // Ignore storage failures
  }

  try {
    const rawMru = window.localStorage.getItem(MRU_LANGS_STORAGE_KEY);
    if (rawMru) {
      const parsed = JSON.parse(rawMru);
      if (Array.isArray(parsed)) {
        parsed.forEach(pushValid);
      }
    }
  } catch {
    // Ignore storage failures
  }

  SUPPORTED_LANGUAGES.forEach(pushValid);
  return ordered;
}

function recordLanguageSuccess(lang) {
  if (!SUPPORTED_LANGUAGES.includes(lang)) {
    return;
  }
  mruLanguages = [lang, ...mruLanguages.filter((item) => item !== lang)];
  state.lastLanguage = lang;
  try {
    window.localStorage.setItem(LAST_LANG_STORAGE_KEY, lang);
    window.localStorage.setItem(
      MRU_LANGS_STORAGE_KEY,
      JSON.stringify(mruLanguages)
    );
  } catch {
    // Ignore storage failures
  }
}

function getOrderedOtherLanguages(baseLang) {
  return mruLanguages.filter((item) => item !== baseLang);
}

function buildLanguagesToTry(primaryLang) {
  const start = isUiSupported(primaryLang) ? primaryLang : state.language;
  return [start, ...getOrderedOtherLanguages(start).slice(0, 3)];
}

function localizedLanguageName(langCode) {
  const meta = getLanguageMeta(langCode);
  return meta?.nativeName || meta?.englishName || langCode;
}

function formatTryingLanguage(langCode) {
  return t("trying_language", { language: localizedLanguageName(langCode) });
}

function buildExamplePhrasesHint() {
  return `${t("try_saying")}: ${t("example_1")} · ${t("example_2")} · ${t("example_3")}`;
}

const state = {
  phase: STATES.IDLE,
  sealState: "idle", // "idle" | "listening" | "waiting" | "speaking" | "thinking" | "paused" | "disabled"
  shopMode: true,
  autoLanguage: true,
  quickSave: true,
  showSettings: false,
  attentionOpen: false,
  manualTapHelpEligible: false,
  session: {
    active: false,
    paused: false,
    failures: 0,
    lastHeardAt: 0,
  },
  language: "en-IN",
  recognizerLanguage: "en-IN",
  lastLanguage: "en-IN",
  probingNotice: "",
  exampleHintText: "",
  autoLangFailures: 0,
  probeEpisode: null, // { originalLang, candidates, probeCount }
  manualLockUntil: 0,
  lastAutoSwitchAt: 0,
  speechSupported: isSpeechRecognitionSupported() || isMediaRecorderSupported(),
  micBlocked: false,
  isOnline: typeof navigator !== "undefined" ? navigator.onLine !== false : true,
  voiceProviders: {
    stt_provider: "sarvam",
    stt_configured: false,
    tts_provider: "sarvam",
    tts_configured: false,
  },
  sttMode: "transcribe", // "transcribe" | "codemix"
  audioCaptureProfile: "shop_balanced", // "shop_balanced" | "raw_quiet"
  offlineCapabilities: getOnDeviceCapabilities(),
  offlineLangStatus: Object.fromEntries(
    SUPPORTED_LANGUAGES.map((code) => [code, "checking"])
  ),
  offlineInstallingLang: null,
  offlineInstallMessage: "",
  cachedLocaleCodes: ["en-IN"],
  offlineLocaleDownloadingLang: null,
  offlineLocaleMessage: "",
  offlineOnlyVoice: false,
  activeRecognitionMode: "sarvam", // "sarvam" | "local" | "online" | "offline_typed"
  unsavedTranscriptDraft: null,
  voiceNoticeKey: null,
  statusMessage: "",
  errorMessage: "",
  interimText: "",
  finalText: "",
  faintText: "",
  lastRawTranscript: "",
  lastAlternatives: [],
  expecting: "command", // "command"|"confirm"|"slot_type"|"slot_amount"|"slot_name"|"choose"|"large_confirm"
  pending: null,
  parchi: null,
  answer: null,
  chooseContext: null, // { kind: "parchi" | "balance" | "show_customer", candidates: [], queriedName: "" }
  unknownStreak: 0,
  customers: [],
  totalBaaki: 0,
  todaySummary: { credit_total: 0, payment_total: 0, entries: 0 },
  activeCustomerId: null,
  activeCustomerLedger: null,
  activeSection: "overview", // "overview" | "khata" | "promises" | "lost_sales" | "deliveries" | "security"
  activeSecurityTab: "lock", // "lock" | "voice_id" | "staff" | "approvals" | "history"
  securitySummary: null,
  staffAccounts: [],
  pendingApprovals: [],
  auditEvents: [],
  auditModuleFilter: "all",
  auditVerification: null,
  securityNotifications: [],
  stepUpPrompt: null,
  securityMessage: "",
  securityError: "",
  lastInputSource: "voice",
  lastVoiceAttribution: "voice_id_unavailable",
  overviewData: null,
  promisesData: { commitments: [], counts: {}, party_groups: [] },
  promiseFilter: "open",
  activePromiseDetail: null,
  lostSalesData: { total_events: 0, total_customers: 0, products: [], insights: [], events: [] },
  lostSalesPeriod: "30d",
  deliveriesData: { deliveries: [], total: 0, discrepancy_count: 0 },
  activeDeliveryDetail: null,
  inventoryData: { items: [], counts: { total_items: 0, low_stock: 0, restock_suggested: 0 }, recent_movements: [] },
  inventoryLowStockOnly: false,
  businessDraft: null,
  authReady: false,
  authUser: null,
  authShop: null,
  authMode: "login", // "login" | "register"
  authError: "",
  authErrorKey: "",
  authSubmitting: false,
  mobileTab: "bolo", // "bolo" | "khata"
  showTypedBox: false,
  offlineSessionMode: false,
  localLocked: false,
  localLockEnabled: false,
  localLockError: "",
  dataSaverMode: false,
  autoSpeakReplies: true,
  syncQueue: [],
  offlineAudioItems: [],
  syncInProgress: false,
  lastSyncedAt: null,
  storageEstimate: { persisted: false, usageBytes: 0, quotaBytes: 0 },
  showSyncDrawer: false,
  showLogoutConfirm: false,
  pendingLogoutSyncCount: 0,
  pwaInstallPromptReady: false,
  swUpdateAvailable: false,
  shopVocabulary: [],
  languageExpansionList: [],
  activeReviewQueueId: null,
};

const subscribers = new Set();
let postSpeechTimerId = null;
let sessionIdleTimerId = null;
let attentionTimerId = null;
let faintClearTimerId = null;
let vetoTimerId = null;
let lastLoggedStateKey = "";

function clearVetoTimer() {
  if (vetoTimerId !== null) {
    window.clearTimeout(vetoTimerId);
    vetoTimerId = null;
  }
}

function disarmParchiVeto() {
  clearVetoTimer();
  if (state.parchi && state.parchi.vetoActive) {
    state.parchi.vetoActive = false;
    state.parchi.vetoCountingDown = false;
  }
}

function clearPostSpeechTimer() {
  if (postSpeechTimerId !== null) {
    window.clearTimeout(postSpeechTimerId);
    postSpeechTimerId = null;
  }
}

function clearSessionIdleTimer() {
  if (sessionIdleTimerId !== null) {
    window.clearTimeout(sessionIdleTimerId);
    sessionIdleTimerId = null;
  }
}

function clearAttentionTimer() {
  if (attentionTimerId !== null) {
    window.clearTimeout(attentionTimerId);
    attentionTimerId = null;
  }
}

function clearFaintTimer() {
  if (faintClearTimerId !== null) {
    window.clearTimeout(faintClearTimerId);
    faintClearTimerId = null;
  }
}

function hasPendingQuestion() {
  return Boolean(
    state.parchi ||
      state.pending ||
      (state.chooseContext && state.chooseContext.candidates?.length > 0)
  );
}

function isEffectiveWindowOpen() {
  if (!state.session.active || state.session.paused) {
    return false;
  }
  if (!state.shopMode) {
    return true;
  }
  return state.attentionOpen;
}

function syncSealState() {
  if (!state.speechSupported || state.micBlocked) {
    state.sealState = "disabled";
    return;
  }
  if (state.phase === STATES.INTERPRETING || state.phase === STATES.SAVING) {
    state.sealState = "thinking";
    return;
  }
  if (isSpeaking()) {
    state.sealState = "speaking";
    return;
  }
  if (state.session.active && state.session.paused) {
    state.sealState = "paused";
    return;
  }
  if (state.session.active && state.shopMode && !state.attentionOpen) {
    state.sealState = "waiting";
    return;
  }
  if (state.phase === STATES.LISTENING) {
    state.sealState = "listening";
    return;
  }
  state.sealState = "idle";
}

function notify() {
  syncSealState();
  const winOpen = isEffectiveWindowOpen();
  setDebugNoiseState({ windowOpen: winOpen });

  const stateKey = `${state.phase}|${state.sealState}|${winOpen ? "open" : "closed"}`;
  if (stateKey !== lastLoggedStateKey) {
    lastLoggedStateKey = stateKey;
    logDebug(
      `state: ${state.phase} (seal=${state.sealState}, win=${winOpen ? "open" : "closed"})`
    );
  }

  subscribers.forEach((fn) => fn(state));
}

export function getState() {
  return state;
}

export function subscribe(fn) {
  subscribers.add(fn);
  fn(state);
  return () => subscribers.delete(fn);
}

/**
 * Open (or refresh) the Shop mode attention window:
 * - 30 s when a question is pending (confirm, clarify, choose, large_confirm)
 * - 12 s otherwise (command mode)
 */
function openAttentionWindow({ startCountdown = true } = {}) {
  clearAttentionTimer();
  state.attentionOpen = true;
  setDebugNoiseState({ windowOpen: true }, { force: true });

  if (!startCountdown || !state.shopMode) {
    return;
  }

  const budgetMs = hasPendingQuestion()
    ? ATTENTION_QUESTION_MS
    : ATTENTION_COMMAND_MS;

  attentionTimerId = window.setTimeout(() => {
    attentionTimerId = null;
    if (!state.session.active || state.session.paused || !state.shopMode) {
      return;
    }
    if (
      isSpeaking() ||
      state.phase === STATES.INTERPRETING ||
      state.phase === STATES.SAVING
    ) {
      openAttentionWindow({ startCountdown: true });
      return;
    }
    state.attentionOpen = false;
    state.manualTapHelpEligible = false;
    state.interimText = "";
    resetAutoLangProbe({ reason: "attention window closed" });
    state.statusMessage = t("seal_waiting");
    logDebug(`attention window closed (${budgetMs / 1000}s elapsed)`);
    notify();
  }, budgetMs);
}

function resetAutoLangProbe({ reason = "" } = {}) {
  if (state.probeEpisode || state.recognizerLanguage !== state.language) {
    state.recognizerLanguage = state.language;
    state.probeEpisode = null;
    state.probingNotice = "";
    if (reason) {
      logDebug(`auto-lang: probe reset (${reason}) -> ${state.language}`);
    }
  }
  state.autoLangFailures = 0;
}

function handleAutoLanguageSuccess(res, activeParseLang) {
  state.autoLangFailures = 0;
  state.exampleHintText = "";

  const detected = SUPPORTED_LANGUAGES.includes(res.detected_language)
    ? res.detected_language
    : activeParseLang;
  const hadActiveProbe = Boolean(state.probeEpisode);
  state.probeEpisode = null;
  state.probingNotice = "";
  recordLanguageSuccess(detected);

  if (detected !== state.language) {
    const now = Date.now();
    if (!state.autoLanguage) {
      state.recognizerLanguage = state.language;
      logDebug(`auto-lang: switch to ${detected} skipped (auto language off)`);
      return;
    }
    if (now < state.manualLockUntil) {
      state.recognizerLanguage = state.language;
      const secs = Math.ceil((state.manualLockUntil - now) / 1000);
      logDebug(
        `auto-lang: switch to ${detected} blocked by lock (${secs}s left)`
      );
      return;
    }
    if (
      state.lastAutoSwitchAt > 0 &&
      now - state.lastAutoSwitchAt < AUTO_LANG_COOLDOWN_MS
    ) {
      state.recognizerLanguage = state.language;
      logDebug(`auto-lang: switch to ${detected} blocked by 20s cooldown`);
      return;
    }

    const prevLang = state.language;
    state.lastAutoSwitchAt = now;
    state.recognizerLanguage = detected;
    logDebug(
      `auto-lang: switch ${prevLang} -> ${detected} (detected=${res.detected_language || "-"}, probe=${hadActiveProbe})`
    );
    setLanguage(detected);
    return;
  }

  state.recognizerLanguage = state.language;
}

function handleAutoLanguageFailure({ fromTyped = false } = {}) {
  if (fromTyped) {
    return "none";
  }

  state.autoLangFailures += 1;

  if (!state.autoLanguage) {
    logDebug(
      `auto-lang: failure #${state.autoLangFailures} (auto language off)`
    );
    return "none";
  }

  const now = Date.now();
  if (now < state.manualLockUntil) {
    const secs = Math.ceil((state.manualLockUntil - now) / 1000);
    logDebug(
      `auto-lang: failure #${state.autoLangFailures} (locked ${secs}s left)`
    );
    return "none";
  }

  if (
    !state.probeEpisode &&
    state.lastAutoSwitchAt > 0 &&
    now - state.lastAutoSwitchAt < AUTO_LANG_COOLDOWN_MS
  ) {
    logDebug(
      `auto-lang: failure #${state.autoLangFailures} (20s cooldown active)`
    );
    return "none";
  }

  if (!state.probeEpisode) {
    if (state.autoLangFailures < AUTO_LANG_FAILURE_THRESHOLD) {
      logDebug(
        `auto-lang: failure ${state.autoLangFailures}/${AUTO_LANG_FAILURE_THRESHOLD} in ${state.recognizerLanguage}`
      );
      return "none";
    }

    const candidates = getOrderedOtherLanguages(state.language);
    const nextLang = candidates[0];
    state.probeEpisode = {
      originalLang: state.language,
      candidates,
      probeCount: 1,
    };
    state.recognizerLanguage = nextLang;
    state.probingNotice = formatTryingLanguage(nextLang);
    state.exampleHintText = "";
    logDebug(
      `auto-lang: probe 1/${AUTO_LANG_MAX_PROBES} -> ${nextLang} (order=${candidates.join(",")})`
    );
    return "probing";
  }

  if (state.probeEpisode.probeCount < AUTO_LANG_MAX_PROBES) {
    state.probeEpisode.probeCount += 1;
    const idx =
      (state.probeEpisode.probeCount - 1) %
      state.probeEpisode.candidates.length;
    const nextLang = state.probeEpisode.candidates[idx];
    state.recognizerLanguage = nextLang;
    state.probingNotice = formatTryingLanguage(nextLang);
    logDebug(
      `auto-lang: probe ${state.probeEpisode.probeCount}/${AUTO_LANG_MAX_PROBES} -> ${nextLang}`
    );
    return "probing";
  }

  const origLang = state.probeEpisode.originalLang;
  state.recognizerLanguage = origLang;
  state.probeEpisode = null;
  state.probingNotice = "";
  state.autoLangFailures = 0;
  state.lastAutoSwitchAt = now;
  state.exampleHintText = buildExamplePhrasesHint();
  logDebug(
    `auto-lang: max ${AUTO_LANG_MAX_PROBES} probes exhausted -> restored ${origLang}, showing examples`
  );
  return "exhausted";
}

function showFaintUnknownOnWritingLine(heardText) {
  clearFaintTimer();
  state.finalText = "";
  state.interimText = "";
  state.faintText = String(heardText || "").trim();
  notify();

  faintClearTimerId = window.setTimeout(() => {
    faintClearTimerId = null;
    state.faintText = "";
    notify();
  }, FAINT_UNKNOWN_CLEAR_MS);
}

export function spokenTypeLabel(type) {
  return t(type === "payment" ? "spoken_payment" : "spoken_credit");
}

function restingPhaseForActiveSlip() {
  if (state.parchi) {
    return STATES.CONFIRMING;
  }
  if (state.pending) {
    return STATES.CLARIFYING;
  }
  if (state.answer) {
    return STATES.ANSWERING;
  }
  return STATES.IDLE;
}

function resolveCurrentExpectingMode() {
  if (state.shopMode && !state.attentionOpen) {
    return "command";
  }
  if (state.chooseContext && state.chooseContext.candidates?.length > 0) {
    return "choose";
  }
  if (state.parchi) {
    if (state.parchi.needsCandidateChoice) {
      return "choose";
    }
    if (state.parchi.requiresButtonConfirm) {
      return "large_confirm";
    }
    return "confirm";
  }
  if (state.pending) {
    const firstMissing = state.pending.missing?.[0] || "type";
    if (firstMissing === "type") return "slot_type";
    if (firstMissing === "amount") return "slot_amount";
    return "slot_name";
  }
  return "command";
}

function armSessionSilenceTimer() {
  clearSessionIdleTimer();
  // In Shop mode, the app stays listening in background waiting for "Khata" instead of pausing
  if (state.shopMode || !state.session.active || state.session.paused) {
    return;
  }
  const elapsed = Date.now() - state.session.lastHeardAt;
  const remaining = Math.max(1000, SESSION_SILENCE_PAUSE_MS - elapsed);
  sessionIdleTimerId = window.setTimeout(() => {
    sessionIdleTimerId = null;
    if (
      !state.shopMode &&
      state.session.active &&
      !state.session.paused &&
      Date.now() - state.session.lastHeardAt >= SESSION_SILENCE_PAUSE_MS
    ) {
      pauseSession({ speak: false });
    }
  }, remaining);
}

export function pauseSession({ speak = false } = {}) {
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  clearAttentionTimer();
  disarmParchiVeto();
  stopListening("pause");
  abortMediaRecording();
  stopAudioMonitor();

  state.session.paused = true;
  state.attentionOpen = false;
  state.manualTapHelpEligible = false;
  resetAutoLangProbe({ reason: "session paused" });
  state.phase = restingPhaseForActiveSlip();
  const msg = t("paused_spoken");
  state.statusMessage = t("seal_paused");
  if (state.parchi) {
    state.parchi.retryHint = t("slip_retry_hint");
  }
  if (state.pending) {
    state.pending.retryHint = t("slip_retry_hint");
  }
  notify();

  if (speak) {
    speakText(msg, state.language, {
      useCloudTts: shouldUseCloudTts(),
      skipCloudTts: Boolean(state.dataSaverMode || !state.isOnline),
      muteAutoSpeech: !state.autoSpeakReplies,
      onStart: () => notify(),
      onMissingVoice: () => {
        state.voiceNoticeKey = "no_voice_installed";
        notify();
      },
      onProviderFallback: () => {
        state.voiceNoticeKey = "err_tts_unavailable";
        notify();
      },
      onPlaybackBlocked: () => {
        state.voiceNoticeKey = "err_tts_unavailable";
        notify();
      },
      onEnd: () => notify(),
    });
  }
}

export function stopSessionByVoice() {
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  clearAttentionTimer();
  disarmParchiVeto();
  stopListening("stop-command");
  stopAudioMonitor();

  state.session.active = false;
  state.session.paused = false;
  state.session.failures = 0;
  state.attentionOpen = false;
  state.manualTapHelpEligible = false;
  resetAutoLangProbe({ reason: "session stopped" });
  state.exampleHintText = "";
  state.phase = STATES.IDLE;
  state.parchi = null;
  state.pending = null;
  state.chooseContext = null;
  state.expecting = "command";
  const goodbye = t("goodbye_spoken");
  state.statusMessage = goodbye;
  notify();

  speakText(goodbye, state.language, {
    useCloudTts: shouldUseCloudTts(),
    skipCloudTts: Boolean(state.dataSaverMode || !state.isOnline),
    muteAutoSpeech: !state.autoSpeakReplies,
    onStart: () => notify(),
    onMissingVoice: () => {
      state.voiceNoticeKey = "no_voice_installed";
      notify();
    },
    onProviderFallback: () => {
      state.voiceNoticeKey = "err_tts_unavailable";
      notify();
    },
    onPlaybackBlocked: () => {
      state.voiceNoticeKey = "err_tts_unavailable";
      notify();
    },
    onEnd: () => {
      state.statusMessage = t("seal_idle");
      notify();
    },
  });
}

function scheduleAutoListen(delayMs, nextExpecting) {
  clearPostSpeechTimer();
  if (
    !state.session.active ||
    state.session.paused ||
    !state.speechSupported ||
    state.micBlocked ||
    state.activeRecognitionMode === "sarvam"
  ) {
    return;
  }
  postSpeechTimerId = window.setTimeout(() => {
    postSpeechTimerId = null;
    if (state.session.active && !state.session.paused && !isSpeaking()) {
      state.session.lastHeardAt = Date.now();
      beginListening(nextExpecting || resolveCurrentExpectingMode());
    }
  }, delayMs);
}

export function shouldUseCloudTts() {
  return Boolean(
    state.voiceProviders?.tts_configured &&
      state.isOnline &&
      hasWorkingTts(state.language)
  );
}

/**
 * Speak a message (via sentence queue) and, when the entire queue ends,
 * start the 12 s / 30 s attention window countdown and open the microphone after 600 ms.
 */
function speakAndContinueSession(
  spokenPrompt,
  nextExpecting,
  { onAfterSpeech, context = "confirmation" } = {}
) {
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  openAttentionWindow({ startCountdown: false });

  const useCloudTts = shouldUseCloudTts();

  speakText(spokenPrompt, state.language, {
    context,
    useCloudTts,
    skipCloudTts: Boolean(state.dataSaverMode || !state.isOnline),
    muteAutoSpeech: !state.autoSpeakReplies,
    onStart: () => {
      notify();
    },
    onMissingVoice: () => {
      state.voiceNoticeKey = "no_voice_installed";
      notify();
    },
    onProviderFallback: () => {
      state.voiceNoticeKey = "err_tts_unavailable";
      notify();
    },
    onPlaybackBlocked: () => {
      state.voiceNoticeKey = "err_tts_unavailable";
      notify();
    },
    onEnd: () => {
      const ttsDiag = getLastTtsPlaybackDiagnostics();
      if (ttsDiag.played && state.voiceNoticeKey === "err_tts_unavailable") {
        state.voiceNoticeKey = null;
      }
      onAfterSpeech?.();
      if (state.session.active && !state.session.paused) {
        openAttentionWindow({ startCountdown: true });
      }
      notify();
      if (state.activeRecognitionMode !== "sarvam" && state.activeRecognitionMode !== "offline_audio") {
        scheduleAutoListen(POST_SPEECH_LISTEN_DELAY_MS, nextExpecting);
      }
    },
  });
}

function isOfflineNetworkErr(err) {
  if (!state.isOnline) return true;
  if (!err) return true;
  if (err.status === 0) return true;
  return err.code === "server_unreachable" || err.code === "stt_unavailable" || err.code === "stt_timeout";
}

function applyCachedReferenceSlices(cached) {
  if (!cached) return;
  if (cached.customers) {
    state.customers = cached.customers.customers || [];
    state.totalBaaki = cached.customers.total_baaki || 0;
  }
  if (cached.todaySummary) {
    state.todaySummary = cached.todaySummary;
  }
  if (cached.overviewData) state.overviewData = cached.overviewData;
  if (cached.promisesData) state.promisesData = cached.promisesData;
  if (cached.lostSalesData) state.lostSalesData = cached.lostSalesData;
  if (cached.deliveriesData) state.deliveriesData = cached.deliveriesData;
  if (cached.shopVocabulary) state.shopVocabulary = cached.shopVocabulary;
  if (cached.languageExpansionList) state.languageExpansionList = cached.languageExpansionList;
  if (cached.lastSyncedAt) state.lastSyncedAt = cached.lastSyncedAt;
}

export async function refreshLocalSyncView() {
  const shopId = state.authShop?.id;
  if (!shopId) {
    state.syncQueue = [];
    state.offlineAudioItems = [];
    notify();
    return;
  }
  const lockStatus = await getLocalLockStatus(shopId);
  state.localLockEnabled = lockStatus.enabled;
  state.localLocked = lockStatus.enabled && !lockStatus.unlocked;
  state.storageEstimate = await getStorageEstimate();
  if (state.localLocked) {
    state.syncQueue = [];
    state.offlineAudioItems = [];
    notify();
    return;
  }
  try {
    state.syncQueue = await listSyncItems(shopId);
    state.offlineAudioItems = await listOfflineAudio(shopId);
  } catch (err) {
    if (err?.message === "local_lock_locked") {
      state.localLocked = true;
    }
  }
  notify();
}

async function enqueueOfflineOp({
  operation_type,
  module,
  payload = null,
  summary = "",
  client_request_id = generateClientRequestId(),
  audio_id = null,
  audio_size_bytes = 0,
  status = "waiting_for_connection",
  depends_on = null,
}) {
  const shopId = state.authShop?.id;
  if (!shopId) return { ok: false, code: "no_shop" };
  const res = await enqueueSyncItem(shopId, {
    client_request_id,
    operation_type,
    module,
    payload,
    summary,
    audio_id,
    audio_size_bytes,
    language: state.language,
    status,
    depends_on,
    created_at: new Date().toISOString(),
  });
  if (!res.ok) {
    state.errorMessage = t(
      res.code === "storage_quota_exceeded" ? "err_storage_quota" : "err_local_save_failed"
    );
    notify();
    return res;
  }
  await putOfflineDraft(shopId, {
    id: client_request_id,
    module,
    status,
    data: payload,
  });
  requestBackgroundSync("khata-sync-queue");
  await refreshLocalSyncView();
  return { ok: true, client_request_id };
}

export async function refreshLedgerData({ forceAll = false } = {}) {
  const shopId = state.authShop?.id;
  if (!state.isOnline) {
    if (shopId) {
      try {
        const cached = await loadAllReferenceSlices(shopId);
        applyCachedReferenceSlices(cached);
      } catch (err) {
        if (err?.message === "local_lock_locked") state.localLocked = true;
      }
      await refreshLocalSyncView();
    }
    notify();
    return;
  }

  try {
    const fetchAllSections = !state.dataSaverMode || forceAll;
    const [custData, todayData, overviewData, promisesData, lostSalesData, deliveriesData, inventoryData, secData, provData, vocabData] =
      await Promise.all([
        fetchCustomers(),
        fetchTodaySummary(),
        fetchOverview().catch(() => null),
        fetchAllSections || state.activeSection === "promises"
          ? fetchPromises({ status: state.promiseFilter }).catch(() => null)
          : Promise.resolve(null),
        fetchAllSections || state.activeSection === "lost_sales"
          ? fetchLostSales({ period: state.lostSalesPeriod }).catch(() => null)
          : Promise.resolve(null),
        fetchAllSections || state.activeSection === "deliveries"
          ? fetchDeliveries().catch(() => null)
          : Promise.resolve(null),
        fetchAllSections || state.activeSection === "inventory"
          ? fetchInventory({ lowStockOnly: state.inventoryLowStockOnly }).catch(() => null)
          : Promise.resolve(null),
        fetchSecurityStatus().catch(() => null),
        fetchVoiceProviders().catch(() => null),
        fetchAllSections || state.showSyncDrawer
          ? fetchShopVocabulary().catch(() => null)
          : Promise.resolve(null),
      ]);
    state.customers = custData.customers || [];
    state.totalBaaki = custData.total_baaki || 0;
    state.todaySummary = todayData || {
      credit_total: 0,
      payment_total: 0,
      entries: 0,
    };
    if (overviewData) state.overviewData = overviewData;
    if (promisesData) state.promisesData = promisesData;
    if (lostSalesData) state.lostSalesData = lostSalesData;
    if (deliveriesData) state.deliveriesData = deliveriesData;
    if (inventoryData) state.inventoryData = inventoryData;
    if (secData?.security) state.securitySummary = secData.security;
    if (provData?.providers) {
      state.voiceProviders = provData.providers;
      updateRecognitionStatusBanner();
    }
    if (provData?.languages) {
      hydrateLanguageCatalogue(provData.languages);
    }
    if (vocabData?.terms) {
      state.shopVocabulary = vocabData.terms;
    }
    if (vocabData?.languages) {
      hydrateLanguageCatalogue(vocabData.languages);
    }

    if (shopId) {
      await Promise.all([
        saveReferenceSlice(shopId, "customers", custData),
        saveReferenceSlice(shopId, "todaySummary", state.todaySummary),
        overviewData ? saveReferenceSlice(shopId, "overviewData", overviewData) : Promise.resolve(),
        promisesData ? saveReferenceSlice(shopId, "promisesData", promisesData) : Promise.resolve(),
        lostSalesData ? saveReferenceSlice(shopId, "lostSalesData", lostSalesData) : Promise.resolve(),
        deliveriesData ? saveReferenceSlice(shopId, "deliveriesData", deliveriesData) : Promise.resolve(),
        vocabData?.terms ? saveReferenceSlice(shopId, "shopVocabulary", vocabData.terms) : Promise.resolve(),
        state.languageExpansionList.length
          ? saveReferenceSlice(shopId, "languageExpansionList", state.languageExpansionList)
          : Promise.resolve(),
      ]).catch(() => {});
      state.lastSyncedAt = new Date().toISOString();
    }

    if (state.activeCustomerId !== null) {
      state.activeCustomerLedger = await fetchCustomerDetail(
        state.activeCustomerId
      );
    }
    if (state.activePromiseDetail?.id) {
      const pRes = await fetchPromiseDetail(state.activePromiseDetail.id).catch(() => null);
      if (pRes?.commitment) state.activePromiseDetail = pRes.commitment;
    }
    if (state.activeDeliveryDetail?.id) {
      const dRes = await fetchDeliveryDetail(state.activeDeliveryDetail.id).catch(() => null);
      if (dRes?.delivery) state.activeDeliveryDetail = dRes.delivery;
    }
    notify();
  } catch (err) {
    if (err?.status === 0 && shopId) {
      const cached = await loadAllReferenceSlices(shopId).catch(() => null);
      applyCachedReferenceSlices(cached);
    }
    console.error("Failed to refresh ledger:", err);
  }
}

function promptForMissingSlot(missingSlots) {
  const first = missingSlots[0];
  if (first === "amount") {
    return t("ask_amount");
  }
  if (first === "name") {
    return t("ask_name");
  }
  return t("ask_type");
}

function retryPromptForMissingSlot(missingSlots) {
  const first = missingSlots[0];
  if (first === "amount") {
    return t("clarify_retry_amount");
  }
  if (first === "name") {
    return t("clarify_retry_name");
  }
  return t("clarify_retry_type");
}

function formatNumberedCandidatesPrompt(queriedName, candidates) {
  if (candidates.length === 1) {
    const only = candidates[0];
    return t("did_you_mean_spoken", {
      name: only.display_name,
      amount: Math.abs(Number(only.balance) || 0),
    });
  }
  const head = t("which_customer", { name: queriedName });
  const items = candidates.slice(0, 3).map((c, idx) =>
    t("choose_candidate_item", {
      index: idx + 1,
      name: c.display_name,
      amount: Math.abs(Number(c.balance) || 0),
    })
  );
  return `${head} ${items.join(" ")}`;
}

function buildEntryParchi({
  name,
  amount,
  type,
  customer,
  spokenText,
  confidence,
}) {
  const custStatus = customer?.status || "new";
  const isExisting = custStatus === "existing" && customer?.id != null;
  const isNear =
    custStatus === "near" && (customer?.candidates?.length || 0) > 0;
  const resolvedName = isExisting ? customer.display_name || name : name;

  return {
    kind: "entry",
    client_request_id: generateClientRequestId(),
    name: resolvedName,
    spokenName: name,
    amount: Number(amount),
    type,
    spoken_text: spokenText,
    source: state.lastInputSource || "voice",
    voice_attribution:
      state.lastInputSource === "voice"
        ? state.lastVoiceAttribution || "voice_id_unavailable"
        : "voice_id_unavailable",
    confidence: confidence ?? 1.0,
    customer: {
      status: custStatus,
      id: customer?.id ?? null,
      display_name: customer?.display_name ?? resolvedName,
      candidates: customer?.candidates || [],
    },
    resolvedCustomerId: isExisting ? customer.id : null,
    needsCandidateChoice: isNear,
    requiresButtonConfirm: Number(amount) > LARGE_AMOUNT_THRESHOLD,
    undoEntryId: null,
    retryHint: "",
    wasCorrected: false,
    vetoActive: false,
    vetoCountingDown: false,
  };
}

function canQuickSaveWithVeto(
  parchiObj,
  { isCorrection = false, fromClarification = false } = {}
) {
  if (!state.quickSave || isCorrection || fromClarification) {
    return false;
  }
  if (!parchiObj || parchiObj.kind !== "entry" || parchiObj.wasCorrected) {
    return false;
  }
  if (
    parchiObj.customer?.status !== "existing" ||
    parchiObj.needsCandidateChoice ||
    parchiObj.resolvedCustomerId == null
  ) {
    return false;
  }
  if (parchiObj.type !== "credit" && parchiObj.type !== "payment") {
    return false;
  }
  if (
    !Number.isInteger(parchiObj.amount) ||
    parchiObj.amount < 1 ||
    parchiObj.amount > QUICK_SAVE_CONFIG.QUICK_SAVE_MAX ||
    parchiObj.requiresButtonConfirm
  ) {
    return false;
  }
  return (
    typeof parchiObj.confidence === "number" &&
    parchiObj.confidence >= QUICK_SAVE_CONFIG.MIN_CONFIDENCE
  );
}

function buildParchiReadbackPrompt(
  parchiObj,
  { isCorrection = false, isQuickSaveVeto = false } = {}
) {
  const typeWord = spokenTypeLabel(parchiObj.type);
  if (parchiObj.kind === "undo") {
    return t("undo_confirm_spoken", {
      name: parchiObj.name,
      amount: parchiObj.amount,
      type: typeWord,
    });
  }

  if (parchiObj.needsCandidateChoice && parchiObj.customer?.candidates?.length) {
    return formatNumberedCandidatesPrompt(
      parchiObj.spokenName || parchiObj.name,
      parchiObj.customer.candidates
    );
  }

  if (isQuickSaveVeto) {
    return t("quick_save_spoken", {
      name: parchiObj.name,
      amount: parchiObj.amount,
      type: typeWord,
    });
  }

  const baseKey = isCorrection ? "corrected_spoken" : "confirm_spoken";
  const basePrompt = t(baseKey, {
    name: parchiObj.name,
    amount: parchiObj.amount,
    type: typeWord,
  });

  if (parchiObj.requiresButtonConfirm) {
    const largePrompt = t("large_amount_spoken", { amount: parchiObj.amount });
    return `${basePrompt} ${largePrompt}`;
  }
  return basePrompt;
}

function armQuickSaveVetoCountdown(parchiObj, durationMs) {
  clearVetoTimer();
  vetoTimerId = window.setTimeout(() => {
    vetoTimerId = null;
    if (
      state.parchi !== parchiObj ||
      !parchiObj.vetoActive ||
      state.phase === STATES.SAVING
    ) {
      return;
    }
    // If the user is actively speaking a veto/correction right at the 3 s boundary, let it finish
    if (
      state.phase === STATES.INTERPRETING ||
      Boolean(state.interimText && state.interimText.trim())
    ) {
      armQuickSaveVetoCountdown(parchiObj, 400);
      return;
    }
    parchiObj.vetoActive = false;
    parchiObj.vetoCountingDown = false;
    logDebug("quick-save: 3s veto elapsed -> auto-saving");
    confirmCurrentParchi({ byVoice: true, confirmedLarge: false });
  }, durationMs);
}

function enterConfirmingWithParchi(
  parchiObj,
  { isCorrection = false, fromClarification = false } = {}
) {
  clearVetoTimer();
  if (isCorrection) {
    parchiObj.wasCorrected = true;
  }

  const useQuickSaveVeto = canQuickSaveWithVeto(parchiObj, {
    isCorrection,
    fromClarification,
  });
  parchiObj.vetoActive = useQuickSaveVeto;
  parchiObj.vetoCountingDown = false;

  state.phase = STATES.CONFIRMING;
  state.pending = null;
  state.parchi = parchiObj;
  state.answer = null;
  state.errorMessage = "";

  if (parchiObj.needsCandidateChoice && parchiObj.customer?.candidates?.length) {
    state.chooseContext = {
      kind: "parchi",
      candidates: parchiObj.customer.candidates,
      queriedName: parchiObj.spokenName || parchiObj.name,
    };
    state.expecting = "choose";
  } else {
    state.chooseContext = null;
    state.expecting = parchiObj.requiresButtonConfirm
      ? "large_confirm"
      : "confirm";
  }

  const prompt = buildParchiReadbackPrompt(parchiObj, {
    isCorrection,
    isQuickSaveVeto: useQuickSaveVeto,
  });
  state.statusMessage = prompt;
  notify();

  if (useQuickSaveVeto) {
    clearPostSpeechTimer();
    clearSessionIdleTimer();
    openAttentionWindow({ startCountdown: false });
    logDebug(
      `quick-save: guarded veto armed (${parchiObj.name}, ₹${parchiObj.amount}, conf=${parchiObj.confidence})`
    );

    speakText(prompt, state.language, {
      useCloudTts: shouldUseCloudTts(),
      skipCloudTts: Boolean(state.dataSaverMode || !state.isOnline),
      muteAutoSpeech: !state.autoSpeakReplies,
      onStart: () => {
        notify();
      },
      onMissingVoice: () => {
        state.voiceNoticeKey = "no_voice_installed";
        notify();
      },
      onProviderFallback: () => {
        state.voiceNoticeKey = "err_tts_unavailable";
        notify();
      },
      onPlaybackBlocked: () => {
        state.voiceNoticeKey = "err_tts_unavailable";
        notify();
      },
      onEnd: () => {
        if (state.parchi !== parchiObj || !parchiObj.vetoActive) {
          return;
        }
        if (state.session.active && !state.session.paused) {
          openAttentionWindow({ startCountdown: true });
          scheduleAutoListen(250, "confirm");
        }
        parchiObj.vetoCountingDown = true;
        notify();
        armQuickSaveVetoCountdown(parchiObj, QUICK_SAVE_CONFIG.VETO_WINDOW_MS);
      },
    });
    return;
  }

  speakAndContinueSession(prompt, state.expecting);
}

function enterClarifying(pendingObj, missingSlots) {
  const firstMissing = missingSlots[0] || "type";
  const nextExpecting =
    firstMissing === "type"
      ? "slot_type"
      : firstMissing === "amount"
        ? "slot_amount"
        : "slot_name";
  const prompt = promptForMissingSlot(missingSlots);

  state.phase = STATES.CLARIFYING;
  state.expecting = nextExpecting;
  state.chooseContext = null;
  state.pending = {
    id: pendingObj.id || generateClientRequestId(),
    intent: pendingObj.intent || "ADD_CREDIT",
    type: pendingObj.type || null,
    amount: pendingObj.amount || null,
    name: pendingObj.name || null,
    customer: pendingObj.customer || null,
    spoken_text: pendingObj.spoken_text || "",
    missing: missingSlots,
    promptText: prompt,
    failCount: pendingObj.failCount || 0,
    retryHint: "",
  };
  state.parchi = null;
  state.answer = null;
  state.errorMessage = "";
  state.statusMessage = prompt;
  notify();
  speakAndContinueSession(prompt, nextExpecting);
}

function computeMissingEntrySlots(slots) {
  const missing = [];
  if (!slots.name) {
    missing.push("name");
  }
  if (!slots.type) {
    missing.push("type");
  }
  if (!slots.amount) {
    missing.push("amount");
  }
  return missing;
}

function formatBalanceSentence(displayName, balance) {
  if (balance > 0) {
    return t("balance_answer", { name: displayName, amount: balance });
  }
  if (balance === 0) {
    return t("account_clear", { name: displayName });
  }
  return t("balance_advance", { name: displayName, amount: Math.abs(balance) });
}

function handleBalanceAnswer(res, fallbackName) {
  state.phase = STATES.ANSWERING;
  state.pending = null;
  state.parchi = null;
  state.errorMessage = "";

  if (res.result && res.customer?.status === "existing") {
    const { customer_id, display_name, balance } = res.result;
    const spoken = formatBalanceSentence(display_name, balance);

    state.chooseContext = null;
    state.expecting = "command";
    state.answer = {
      kind: "balance",
      found: true,
      customerId: customer_id,
      displayName: display_name,
      balance,
      spoken,
      candidates: [],
    };
    state.statusMessage = spoken;
    notify();
    speakAndContinueSession(spoken, "command");
    return;
  }

  const candidates = res.result?.candidates || res.customer?.candidates || [];
  const queriedName =
    res.slots?.name || fallbackName || candidates[0]?.display_name || "";

  if (candidates.length > 0) {
    const spoken = formatNumberedCandidatesPrompt(queriedName, candidates);
    state.chooseContext = {
      kind: "balance",
      candidates,
      queriedName,
    };
    state.expecting = "choose";
    state.answer = {
      kind: "balance",
      found: false,
      customerId: null,
      displayName: queriedName,
      balance: null,
      spoken,
      candidates,
    };
    state.statusMessage = spoken;
    notify();
    speakAndContinueSession(spoken, "choose");
    return;
  }

  const spoken = t("customer_not_found", { name: queriedName });
  state.chooseContext = null;
  state.expecting = "command";
  state.answer = {
    kind: "balance",
    found: false,
    customerId: null,
    displayName: queriedName,
    balance: null,
    spoken,
    candidates: [],
  };
  state.statusMessage = spoken;
  notify();
  speakAndContinueSession(spoken, "command");
}

export function selectBalanceCandidate(cand) {
  if (!cand) {
    return;
  }
  const displayName = cand.display_name;
  const balance = Number(cand.balance) || 0;
  const spoken = formatBalanceSentence(displayName, balance);

  state.phase = STATES.ANSWERING;
  state.chooseContext = null;
  state.expecting = "command";
  state.errorMessage = "";
  state.answer = {
    kind: "balance",
    found: true,
    customerId: cand.id,
    displayName,
    balance,
    spoken,
    candidates: [],
  };
  state.statusMessage = spoken;
  notify();
  speakAndContinueSession(spoken, "command");
}

function handleShowCustomer(res, fallbackName) {
  state.pending = null;
  state.parchi = null;
  state.errorMessage = "";

  if (res.result?.customer_id != null) {
    const detail = res.result;
    state.activeCustomerId = detail.customer_id;
    state.activeCustomerLedger = {
      id: detail.customer_id,
      display_name: detail.display_name,
      balance: detail.balance,
      entries: detail.entries || [],
    };
    state.mobileTab = "khata";
    state.chooseContext = null;
    state.expecting = "command";

    const balPart = formatBalanceSentence(detail.display_name, detail.balance);
    const lastThree = detail.last_entries || [];
    let spoken = balPart;
    if (lastThree.length > 0) {
      const itemsText = lastThree
        .map((e) =>
          t("show_customer_entry_item", {
            amount: e.amount,
            type: spokenTypeLabel(e.type),
          })
        )
        .join(", ");
      spoken = `${balPart} ${t("show_customer_last_entries", { items: itemsText })}`;
    }

    state.phase = STATES.ANSWERING;
    state.answer = {
      kind: "balance",
      found: true,
      customerId: detail.customer_id,
      displayName: detail.display_name,
      balance: detail.balance,
      spoken,
      candidates: [],
    };
    state.statusMessage = spoken;
    notify();
    speakAndContinueSession(spoken, "command");
    return;
  }

  const candidates = res.result?.candidates || res.customer?.candidates || [];
  const queriedName =
    res.slots?.name || fallbackName || candidates[0]?.display_name || "";

  if (candidates.length > 0) {
    const spoken = formatNumberedCandidatesPrompt(queriedName, candidates);
    state.phase = STATES.ANSWERING;
    state.chooseContext = {
      kind: "show_customer",
      candidates,
      queriedName,
    };
    state.expecting = "choose";
    state.answer = {
      kind: "balance",
      found: false,
      customerId: null,
      displayName: queriedName,
      balance: null,
      spoken,
      candidates,
    };
    state.statusMessage = spoken;
    notify();
    speakAndContinueSession(spoken, "choose");
    return;
  }

  const spoken = t("customer_not_found", { name: queriedName });
  state.phase = STATES.ANSWERING;
  state.chooseContext = null;
  state.expecting = "command";
  state.answer = {
    kind: "balance",
    found: false,
    customerId: null,
    displayName: queriedName,
    balance: null,
    spoken,
    candidates: [],
  };
  state.statusMessage = spoken;
  notify();
  speakAndContinueSession(spoken, "command");
}

function handleTopOwedAnswer(res) {
  const customers = res.result?.customers || [];
  let spoken = "";
  if (customers.length === 0) {
    spoken = t("top_owed_empty");
  } else {
    spoken = customers
      .slice(0, 3)
      .map((c, idx) =>
        t("top_owed_item", {
          index: idx + 1,
          name: c.display_name,
          amount: c.balance,
        })
      )
      .join(" ");
  }

  state.phase = STATES.ANSWERING;
  state.chooseContext = null;
  state.expecting = "command";
  state.pending = null;
  state.parchi = null;
  state.errorMessage = "";
  state.answer = {
    kind: "top_owed",
    customers,
    spoken,
  };
  state.statusMessage = spoken;
  notify();
  speakAndContinueSession(spoken, "command");
}

function handleTotalOwedAnswer(res) {
  const totalBaaki = res.result?.total_baaki ?? state.totalBaaki ?? 0;
  const custCount = res.result?.customers ?? state.customers.length ?? 0;
  const spoken = t("total_owed_spoken", {
    amount: totalBaaki,
    customers: custCount,
  });

  state.phase = STATES.ANSWERING;
  state.chooseContext = null;
  state.expecting = "command";
  state.pending = null;
  state.parchi = null;
  state.errorMessage = "";
  state.answer = {
    kind: "total_owed",
    totalBaaki,
    customers: custCount,
    spoken,
  };
  state.statusMessage = spoken;
  notify();
  speakAndContinueSession(spoken, "command");
}

function handleTodayAnswer(res) {
  const result = res.result || {
    credit_total: 0,
    payment_total: 0,
    entries: 0,
  };
  const spoken = t("today_summary_spoken", {
    credit: result.credit_total,
    payment: result.payment_total,
    entries: result.entries,
  });

  state.phase = STATES.ANSWERING;
  state.chooseContext = null;
  state.expecting = "command";
  state.pending = null;
  state.parchi = null;
  state.errorMessage = "";
  state.todaySummary = result;
  state.answer = {
    kind: "today",
    creditTotal: result.credit_total,
    paymentTotal: result.payment_total,
    entries: result.entries,
    spoken,
  };
  state.statusMessage = spoken;
  notify();
  speakAndContinueSession(spoken, "command");
}

function handleUndoResponse(res) {
  const entry = res.result?.entry;
  if (!entry) {
    const spoken = t("undo_none");
    state.phase = STATES.ANSWERING;
    state.chooseContext = null;
    state.expecting = "command";
    state.pending = null;
    state.parchi = null;
    state.answer = {
      kind: "undo_empty",
      spoken,
    };
    state.statusMessage = spoken;
    notify();
    speakAndContinueSession(spoken, "command");
    return;
  }

  const undoParchi = {
    kind: "undo",
    client_request_id: generateClientRequestId(),
    name: entry.customer,
    spokenName: entry.customer,
    amount: Number(entry.amount),
    type: entry.type,
    spoken_text: "",
    confidence: 1.0,
    customer: {
      status: "existing",
      id: entry.customer_id,
      display_name: entry.customer,
      candidates: [],
    },
    resolvedCustomerId: entry.customer_id,
    needsCandidateChoice: false,
    requiresButtonConfirm: false,
    undoEntryId: entry.id,
    retryHint: "",
  };
  enterConfirmingWithParchi(undoParchi);
}

function resolveCandidateFromVoiceChoice(candidates, res) {
  if (!candidates || candidates.length === 0) {
    return null;
  }
  if (candidates.length === 1 && res.intent === "YES") {
    return candidates[0];
  }
  const idx = res.slots?.index;
  if (idx != null && idx >= 1 && idx <= candidates.length) {
    return candidates[idx - 1];
  }
  const amt = res.slots?.amount;
  if (amt != null) {
    const byBalance = candidates.find(
      (c) => Math.abs(Number(c.balance) || 0) === amt
    );
    if (byBalance) {
      return byBalance;
    }
    if (amt >= 1 && amt <= candidates.length) {
      return candidates[amt - 1];
    }
  }
  return null;
}

function isNewCommandIntent(res) {
  if (
    res.intent === "QUERY_TODAY" ||
    res.intent === "QUERY_TOP_OWED" ||
    res.intent === "QUERY_TOTAL_OWED" ||
    res.intent === "UNDO" ||
    res.intent === "BACK" ||
    (res.intent === "SHOW_CUSTOMER" && Boolean(res.slots?.name)) ||
    (res.intent === "QUERY_BALANCE" && Boolean(res.slots?.name))
  ) {
    return true;
  }
  if (
    (res.intent === "ADD_CREDIT" || res.intent === "ADD_PAYMENT") &&
    res.slots?.name &&
    res.slots?.amount
  ) {
    return true;
  }
  return false;
}

export async function processTranscript(
  text,
  alternatives = [],
  { fromTyped = false, precomputedVoiceSample = null } = {}
) {
  const trimmed = String(text || "").trim();
  if (!trimmed) {
    return;
  }

  clearPostSpeechTimer();
  clearSessionIdleTimer();
  clearFaintTimer();
  stopListening("interpret");
  abortMediaRecording();

  if (fromTyped) {
    openAttentionWindow({ startCountdown: true });
    state.lastInputSource = "typed";
    state.lastVoiceAttribution = "voice_id_unavailable";
  } else {
    state.lastInputSource = "voice";
    if (state.securitySummary?.voice_id_enabled && state.securitySummary?.voice_enrolled) {
      const featurePayload = precomputedVoiceSample || consumeLastUtteranceVoiceSample();
      if (featurePayload && featurePayload.sample) {
        try {
          const matchRes = await matchVoiceId(featurePayload);
          state.lastVoiceAttribution = matchRes?.attribution || "unable_to_determine";
        } catch {
          state.lastVoiceAttribution = "unable_to_determine";
        }
      } else {
        state.lastVoiceAttribution = "unable_to_determine";
      }
    } else {
      consumeLastUtteranceVoiceSample();
      state.lastVoiceAttribution = "voice_id_unavailable";
    }
  }

  const needWake = !fromTyped && state.shopMode && !state.attentionOpen;
  const allowOneTimeUnknownHelp = fromTyped || state.manualTapHelpEligible;
  state.manualTapHelpEligible = false;

  state.session.failures = 0;
  state.session.lastHeardAt = Date.now();

  let activeExpecting = needWake ? "command" : state.expecting;
  const previousParchi = state.parchi;
  const previousPending = state.pending;
  const previousChoose = state.chooseContext;

  if (!needWake) {
    state.phase = STATES.INTERPRETING;
    state.finalText = trimmed;
    state.interimText = "";
    state.faintText = "";
    state.exampleHintText = "";
    state.lastRawTranscript = trimmed;
    state.lastAlternatives = Array.isArray(alternatives)
      ? alternatives.slice(0, 3)
      : [];
    state.errorMessage = "";
    state.statusMessage = t("seal_busy");
    notify();
  }

  try {
    const isSlotExpecting =
      !needWake &&
      (activeExpecting === "slot" ||
        activeExpecting === "slot_type" ||
        activeExpecting === "slot_amount" ||
        activeExpecting === "slot_name");

    const pendingPayload =
      isSlotExpecting && previousPending
        ? {
            type: previousPending.type || null,
            amount: previousPending.amount || null,
            name: previousPending.name || null,
          }
        : null;

    const gateParam = needWake ? "wake_required" : null;
    const activeParseLang =
      fromTyped || needWake
        ? state.language
        : state.recognizerLanguage || state.language;
    const languagesToTry = buildLanguagesToTry(activeParseLang);

    const altsList = Array.isArray(alternatives)
      ? alternatives.map((a) => `"${a}"`).join(", ")
      : "";
    logDebug(
      `interpret req: lang=${activeParseLang} try=[${languagesToTry.join(",")}] gate=${gateParam || "none"} exp=${activeExpecting} text="${trimmed}" alts=[${altsList}]`
    );

    const res = await interpretVoice({
      text: trimmed,
      alternatives,
      language: activeParseLang,
      languages_to_try: languagesToTry,
      expecting: activeExpecting,
      pending: pendingPayload,
      gate: gateParam,
    });
    state.unsavedTranscriptDraft = null;

    logDebug(
      `interpret res: lang=${res.detected_language || activeParseLang} intent=${res.intent} name=${res.slots?.name ?? "-"} amount=${res.slots?.amount ?? "-"} custStatus=${res.customer?.status || "none"} matched=${res.customer?.display_name ?? "-"} wake=${res.wake ?? "-"} conf=${res.confidence} recWord=${Boolean(res.has_recognised_word)}`
    );

    // F1 & H3: Closed attention window wake-word gate + debug wake logging
    if (needWake) {
      const altsInfo =
        Array.isArray(alternatives) && alternatives.length > 0
          ? ` alts=[${alternatives.map((a) => `"${a}"`).join(", ")}]`
          : "";
      logDebug(
        `wake attempt: heard="${trimmed}"${altsInfo} -> ${res.wake ? "MATCHED" : "NO MATCH"}${res.remaining_text ? ` (cmd="${res.remaining_text}")` : ""}`
      );

      if (!res.wake) {
        // Ignore background speech without the wake word completely
        scheduleAutoListen(150, "command");
        return;
      }

      // Wake word heard! Open the attention window.
      openAttentionWindow({ startCountdown: true });

      if (!res.remaining_text) {
        // Bare "Khata" / "Hey Khata" -> acknowledge with short cue ("Listening." / "बोलिए।" / "சொல்லுங்கள்.")
        state.finalText = trimmed;
        state.interimText = "";
        state.faintText = "";
        const cue = t("wake_ack");
        state.statusMessage = cue;
        notify();
        speakAndContinueSession(cue, resolveCurrentExpectingMode());
        return;
      }

      // "Khata, Ramesh 200 credit" -> parsed in one go
      state.finalText = res.remaining_text;
      state.interimText = "";
      state.faintText = "";
      activeExpecting = "command";
    } else {
      openAttentionWindow({ startCountdown: true });
    }

    // 0A. Global voice command: STOP session (R16.3) — or veto an active quick-save (H2)
    if (res.intent === "STOP") {
      if (previousParchi?.vetoActive) {
        logDebug("quick-save: vetoed by STOP word");
        cancelCurrentParchi({ byVoice: true });
        return;
      }
      stopSessionByVoice();
      return;
    }

    // 0B. Global voice command: SWITCH_LANGUAGE (R22.1 & G2 120 s lock)
    if (res.intent === "SWITCH_LANGUAGE" && res.slots?.language) {
      disarmParchiVeto();
      const targetLang = res.slots.language;
      state.manualLockUntil = Date.now() + MANUAL_LANG_LOCK_MS;
      resetAutoLangProbe();
      state.exampleHintText = "";
      state.recognizerLanguage = targetLang;
      recordLanguageSuccess(targetLang);
      logDebug(`auto-lang: voice switch -> ${targetLang} (lock 120s)`);

      cancelSpeech("language-switch");
      setLanguage(targetLang);
      const greeting = t("session_start");
      state.statusMessage = greeting;
      state.phase = restingPhaseForActiveSlip();
      notify();
      speakAndContinueSession(greeting, resolveCurrentExpectingMode());
      return;
    }

    // 0C. G2 Auto-language evaluation inside an open attention window
    const isAutoLangFailure =
      res.intent === "UNKNOWN" ||
      (typeof res.confidence === "number" &&
        res.confidence < AUTO_LANG_LOW_CONFIDENCE);

    if (isAutoLangFailure) {
      const probeAction = handleAutoLanguageFailure({ fromTyped });
      if (probeAction === "probing" || probeAction === "exhausted") {
        // Switch ONLY recognizer language (or restore after 3 probes). Do NOT speak.
        state.parchi = previousParchi;
        state.pending = previousPending;
        state.chooseContext = previousChoose;
        state.phase = restingPhaseForActiveSlip();
        state.expecting = resolveCurrentExpectingMode();
        state.errorMessage = "";
        state.statusMessage =
          state.probingNotice ||
          (state.attentionOpen ? t("seal_listening") : t("seal_waiting"));
        showFaintUnknownOnWritingLine(trimmed);
        scheduleAutoListen(200, state.expecting);
        return;
      }
      if (typeof res.confidence === "number" && res.confidence < AUTO_LANG_LOW_CONFIDENCE) {
        // Treat sub-0.3 confidence parses as unrecognised rather than executing low-confidence intents
        res.intent = "UNKNOWN";
      }
    } else {
      handleAutoLanguageSuccess(res, activeParseLang);
    }

    // 1. Handling CHOOSE between candidates (R19)
    if (activeExpecting === "choose" && previousChoose) {
      const candidates = previousChoose.candidates || [];
      if (candidates.length === 1 && res.intent === "NO") {
        state.chooseContext = null;
        if (previousChoose.kind === "parchi" && previousParchi) {
          state.parchi = previousParchi;
          selectParchiCandidate(null, { speakReadback: true });
          return;
        }
        const notFoundMsg = t("customer_not_found", {
          name: previousChoose.queriedName,
        });
        state.phase = STATES.ANSWERING;
        state.expecting = "command";
        state.answer = {
          kind: "balance",
          found: false,
          customerId: null,
          displayName: previousChoose.queriedName,
          balance: null,
          spoken: notFoundMsg,
          candidates: [],
        };
        state.statusMessage = notFoundMsg;
        notify();
        speakAndContinueSession(notFoundMsg, "command");
        return;
      }

      const chosen = resolveCandidateFromVoiceChoice(candidates, res);
      if (chosen) {
        state.chooseContext = null;
        if (previousChoose.kind === "parchi" && previousParchi) {
          state.parchi = previousParchi;
          selectParchiCandidate(chosen, { speakReadback: true });
          return;
        }
        if (previousChoose.kind === "show_customer") {
          await openCustomerLedger(chosen.id, { speakSummary: true });
          return;
        }
        selectBalanceCandidate(chosen);
        return;
      }

      if (!isNewCommandIntent(res) && state.shopMode && !fromTyped && !res.has_recognised_word) {
        state.phase = restingPhaseForActiveSlip();
        showFaintUnknownOnWritingLine(trimmed);
        scheduleAutoListen(200, resolveCurrentExpectingMode());
        return;
      }
    }

    // 1b. Confirming/cancelling an active businessDraft (Promise / Lost Sale / Aaya Kya?)
    if (activeExpecting === "confirm" && state.businessDraft) {
      if (res.intent === "YES") {
        await confirmBusinessDraft();
        return;
      }
      if (res.intent === "NO") {
        cancelBusinessDraft();
        return;
      }
    }

    // 2. Handling confirmation / correction / large-confirm on active parchi (R18, R20, H2)
    if (
      (activeExpecting === "confirm" || activeExpecting === "large_confirm") &&
      previousParchi
    ) {
      if (res.intent === "CORRECT") {
        disarmParchiVeto();
        state.parchi = previousParchi;
        state.parchi.vetoActive = false;
        state.parchi.vetoCountingDown = false;
        state.parchi.wasCorrected = true;
        if (res.slots?.amount != null) {
          state.parchi.amount = Number(res.slots.amount);
          state.parchi.requiresButtonConfirm =
            state.parchi.amount > LARGE_AMOUNT_THRESHOLD;
        }
        if (res.slots?.type === "credit" || res.slots?.type === "payment") {
          state.parchi.type = res.slots.type;
        }
        if (res.slots?.name) {
          state.parchi.name =
            res.customer?.status === "existing"
              ? res.customer.display_name || res.slots.name
              : res.slots.name;
          state.parchi.spokenName = res.slots.name;
          state.parchi.customer = {
            status: res.customer?.status || "new",
            id: res.customer?.id ?? null,
            display_name: res.customer?.display_name ?? res.slots.name,
            candidates: res.customer?.candidates || [],
          };
          state.parchi.resolvedCustomerId =
            res.customer?.status === "existing" ? res.customer.id : null;
          state.parchi.needsCandidateChoice =
            res.customer?.status === "near" &&
            (res.customer?.candidates?.length || 0) > 0;
        }
        enterConfirmingWithParchi(state.parchi, { isCorrection: true });
        return;
      }

      if (res.intent === "CONFIRM_LARGE") {
        disarmParchiVeto();
        state.parchi = previousParchi;
        await confirmCurrentParchi({ byVoice: true, confirmedLarge: true });
        return;
      }

      if (res.intent === "YES") {
        disarmParchiVeto();
        state.parchi = previousParchi;
        await confirmCurrentParchi({ byVoice: true, confirmedLarge: false });
        return;
      }

      if (res.intent === "NO") {
        disarmParchiVeto();
        cancelCurrentParchi({ byVoice: true });
        return;
      }

      if (!isNewCommandIntent(res)) {
        // F4: Only count/speak a retry on a pending slip if at least one recognised word was heard
        if (state.shopMode && !fromTyped && !res.has_recognised_word) {
          state.phase = STATES.CONFIRMING;
          state.parchi = previousParchi;
          showFaintUnknownOnWritingLine(trimmed);
          scheduleAutoListen(200, resolveCurrentExpectingMode());
          return;
        }

        disarmParchiVeto();
        previousParchi.vetoActive = false;
        previousParchi.vetoCountingDown = false;
        state.phase = STATES.CONFIRMING;
        state.parchi = previousParchi;
        state.parchi.retryHint = t("slip_retry_hint");
        state.expecting = previousParchi.requiresButtonConfirm
          ? "large_confirm"
          : "confirm";
        const prompt = buildParchiReadbackPrompt(previousParchi);
        state.statusMessage = prompt;
        notify();
        speakAndContinueSession(prompt, state.expecting);
        return;
      }
    }

    // 3. Handling slot filling in CLARIFYING (R17)
    if (isSlotExpecting && previousPending) {
      if (res.intent === "NO") {
        cancelCurrentParchi({ byVoice: true });
        return;
      }

      if (previousPending.intent === "QUERY_BALANCE" && res.slots?.name) {
        state.expecting = "command";
        state.pending = null;
        await processTranscript(`${res.slots.name} baaki`, [], { fromTyped });
        return;
      }

      const providedType = res.slots?.type || null;
      const providedAmount = res.slots?.amount || null;
      const providedName = res.slots?.name || null;

      const filledNewSlot =
        (!previousPending.type && providedType) ||
        (!previousPending.amount && providedAmount) ||
        (!previousPending.name && providedName);

      if (!filledNewSlot && !isNewCommandIntent(res)) {
        // F4: Ignore background chatter with zero recognised vocabulary without increasing failCount
        if (state.shopMode && !fromTyped && !res.has_recognised_word) {
          state.phase = STATES.CLARIFYING;
          state.pending = previousPending;
          showFaintUnknownOnWritingLine(trimmed);
          scheduleAutoListen(200, resolveCurrentExpectingMode());
          return;
        }

        state.phase = STATES.CLARIFYING;
        previousPending.failCount = (previousPending.failCount || 0) + 1;
        previousPending.retryHint = t("slip_retry_hint");
        state.pending = previousPending;

        // R17.5: After two genuine failures, show the buttons/examples and pause the session.
        if (previousPending.failCount >= 2) {
          pauseSession({ speak: true });
          return;
        }

        const retryPrompt = retryPromptForMissingSlot(previousPending.missing);
        previousPending.promptText = retryPrompt;
        state.statusMessage = retryPrompt;
        state.expecting = resolveCurrentExpectingMode();
        notify();
        speakAndContinueSession(retryPrompt, state.expecting);
        return;
      }

      if (filledNewSlot) {
        const mergedSlots = {
          type: providedType || previousPending.type || null,
          amount: providedAmount || previousPending.amount || null,
          name: providedName || previousPending.name || null,
        };
        const mergedCustomer =
          providedName &&
          providedName !== previousPending.name &&
          res.customer &&
          res.customer.status !== "none"
            ? res.customer
            : previousPending.customer;
        const combinedSpoken = `${previousPending.spoken_text || ""} ${trimmed}`.trim();

        const stillMissing = computeMissingEntrySlots(mergedSlots);
        if (stillMissing.length > 0) {
          enterClarifying(
            {
              ...previousPending,
              ...mergedSlots,
              customer: mergedCustomer,
              spoken_text: combinedSpoken,
              failCount: 0,
            },
            stillMissing
          );
          return;
        }

        state.unknownStreak = 0;
        const parchi = buildEntryParchi({
          name: mergedSlots.name,
          amount: mergedSlots.amount,
          type: mergedSlots.type,
          customer: mergedCustomer,
          spokenText: combinedSpoken,
          confidence: res.confidence,
        });
        enterConfirmingWithParchi(parchi, { fromClarification: true });
        return;
      }
    }

    // 4. Standard command interpretation
    if (
      res.intent === "ADD_CREDIT" ||
      res.intent === "ADD_PAYMENT" ||
      res.intent === "ADD_PENDING"
    ) {
      disarmParchiVeto();
      state.unknownStreak = 0;
      const slots = {
        type: res.slots?.type || null,
        amount: res.slots?.amount || null,
        name: res.slots?.name || null,
      };
      const missing = computeMissingEntrySlots(slots);

      if (missing.length > 0 || (res.missing && res.missing.length > 0)) {
        const effectiveMissing = missing.length > 0 ? missing : res.missing;
        enterClarifying(
          {
            intent: res.intent,
            ...slots,
            customer: res.customer,
            spoken_text: state.finalText || trimmed,
            failCount: 0,
          },
          effectiveMissing
        );
        return;
      }

      const parchi = buildEntryParchi({
        name: slots.name,
        amount: slots.amount,
        type: slots.type,
        customer: res.customer,
        spokenText: state.finalText || trimmed,
        confidence: res.confidence,
      });

      // H2 Trailing confirm: immediate save when complete and ending in confirm word
      // (amounts > 1,00,000 still require a large_confirm word like "confirm"/"pakka"/"உறுதி")
      if (
        state.quickSave &&
        res.trailing_confirm &&
        !parchi.needsCandidateChoice &&
        (!parchi.requiresButtonConfirm || res.trailing_large_confirm)
      ) {
        logDebug(
          `quick-save: trailing confirm matched -> saving immediately (${parchi.name}, ₹${parchi.amount})`
        );
        state.parchi = parchi;
        state.pending = null;
        state.answer = null;
        state.chooseContext = null;
        notify();
        await confirmCurrentParchi({
          byVoice: true,
          confirmedLarge: Boolean(res.trailing_large_confirm),
        });
        return;
      }

      enterConfirmingWithParchi(parchi);
      return;
    }

    if (res.intent === "QUERY_BALANCE") {
      state.unknownStreak = 0;
      if (!res.slots?.name || (res.missing && res.missing.includes("name"))) {
        enterClarifying({ intent: "QUERY_BALANCE", name: null, failCount: 0 }, [
          "name",
        ]);
        return;
      }
      handleBalanceAnswer(res, res.slots.name);
      return;
    }

    if (res.intent === "SHOW_CUSTOMER") {
      state.unknownStreak = 0;
      handleShowCustomer(res, res.slots?.name);
      return;
    }

    if (res.intent === "QUERY_TOP_OWED") {
      state.unknownStreak = 0;
      handleTopOwedAnswer(res);
      return;
    }

    if (res.intent === "QUERY_TOTAL_OWED") {
      state.unknownStreak = 0;
      handleTotalOwedAnswer(res);
      return;
    }

    if (res.intent === "QUERY_TODAY") {
      state.unknownStreak = 0;
      handleTodayAnswer(res);
      return;
    }

    if (res.intent === "UNDO") {
      state.unknownStreak = 0;
      handleUndoResponse(res);
      return;
    }

    if (res.intent === "BACK") {
      state.unknownStreak = 0;
      state.activeCustomerId = null;
      state.activeCustomerLedger = null;
      state.chooseContext = null;
      state.expecting = "command";
      const spoken = t("back_spoken");
      state.statusMessage = spoken;
      notify();
      speakAndContinueSession(spoken, "command");
      return;
    }

    // 4b. Promise Ledger, Lost Sale Ledger, Aaya Kya?, and Unified Business Intelligence
    if (
      res.intent === "ADD_PROMISE" ||
      res.intent === "UPDATE_PROMISE" ||
      res.intent === "ADD_LOST_SALE" ||
      res.intent === "AUDIT_DELIVERY" ||
      res.intent === "INVENTORY_CREATE" ||
      res.intent === "INVENTORY_RECEIVE" ||
      res.intent === "INVENTORY_SELL"
    ) {
      state.unknownStreak = 0;
      enterBusinessDraft(res);
      return;
    }

    if (
      res.intent === "QUERY_PROMISES" ||
      res.intent === "QUERY_LOST_SALES" ||
      res.intent === "QUERY_DELIVERIES" ||
      res.intent === "QUERY_ATTENTION" ||
      res.intent === "INVENTORY_QUERY" ||
      res.intent === "INVENTORY_LOW_STOCK"
    ) {
      state.unknownStreak = 0;
      handleBusinessQueryAnswer(res);
      return;
    }

    // 5. Nothing understood in command mode -> F4 Shop mode quiet rule
    if (state.shopMode && !allowOneTimeUnknownHelp) {
      state.phase = restingPhaseForActiveSlip();
      state.expecting = resolveCurrentExpectingMode();
      state.errorMessage = "";
      state.statusMessage = state.attentionOpen
        ? t("seal_listening")
        : t("seal_waiting");
      showFaintUnknownOnWritingLine(trimmed);
      scheduleAutoListen(200, state.expecting);
      return;
    }

    // Spoken help once after an explicit seal tap (or when Shop mode is off)
    state.unknownStreak += 1;
    state.phase = STATES.UNKNOWN;
    state.expecting = "command";
    state.pending = null;
    state.parchi = null;
    state.answer = null;
    state.chooseContext = null;
    const msg = t("not_understood");
    state.statusMessage = msg;
    state.errorMessage = msg;
    notify();
    speakAndContinueSession(msg, "command", {
      onAfterSpeech: () => {
        if (state.phase === STATES.UNKNOWN) {
          state.phase = STATES.IDLE;
        }
      },
    });
  } catch (err) {
    const key =
      err instanceof ApiError ? err.messageKey : "server_unreachable";
    if (key === "server_unreachable") {
      if (!state.isOnline && state.authShop?.id && fromTyped) {
        const queued = await enqueueOfflineOp({
          operation_type: "offline_typed_text",
          module: "khata",
          payload: { text: trimmed },
          summary: trimmed,
          status: "waiting_for_connection",
        });
        if (queued.ok) {
          state.unsavedTranscriptDraft = null;
          state.errorMessage = "";
          state.statusMessage = t("offline_saved_on_device");
          state.phase = restingPhaseForActiveSlip();
          state.expecting = resolveCurrentExpectingMode();
          notify();
          return;
        }
      }
      state.unsavedTranscriptDraft = {
        text: trimmed,
        alternatives: Array.isArray(alternatives) ? alternatives.slice(0, 3) : [],
        language: state.language,
      };
      state.errorMessage = t("unsaved_draft_notice");
    } else {
      state.errorMessage = t(key);
    }
    state.statusMessage = state.errorMessage;
    state.phase = restingPhaseForActiveSlip();
    state.expecting = resolveCurrentExpectingMode();
    notify();
  }
}

export async function submitClarifyingSlot({ type, amount, name }) {
  const pending = state.pending;
  if (!pending) {
    return;
  }

  clearPostSpeechTimer();
  clearSessionIdleTimer();
  stopListening("slot-submit");
  openAttentionWindow({ startCountdown: true });

  if (typeof name === "string") {
    const trimmedName = name.trim();
    if (!trimmedName || trimmedName.length > 60) {
      state.errorMessage = t("invalid_name");
      notify();
      return;
    }
    state.expecting = "slot_name";
    await processTranscript(trimmedName, [], { fromTyped: true });
    return;
  }

  if (amount !== undefined) {
    const parsedAmt = Number(amount);
    if (!Number.isInteger(parsedAmt) || parsedAmt < 1 || parsedAmt > 10_000_000) {
      state.errorMessage = t("invalid_amount");
      notify();
      return;
    }
    pending.amount = parsedAmt;
  }

  if (type === "credit" || type === "payment") {
    pending.type = type;
  }

  state.errorMessage = "";
  const mergedSlots = {
    type: pending.type || null,
    amount: pending.amount || null,
    name: pending.name || null,
  };
  const stillMissing = computeMissingEntrySlots(mergedSlots);

  if (stillMissing.length > 0) {
    enterClarifying(
      {
        ...pending,
        ...mergedSlots,
        failCount: 0,
      },
      stillMissing
    );
    return;
  }

  const parchi = buildEntryParchi({
    name: mergedSlots.name,
    amount: mergedSlots.amount,
    type: mergedSlots.type,
    customer: pending.customer,
    spokenText: pending.spoken_text,
    confidence: 0.9,
  });
  enterConfirmingWithParchi(parchi, { fromClarification: true });
}

async function saveOfflineVoiceRecording(recResult) {
  const shopId = state.authShop?.id;
  if (!shopId) {
    state.phase = restingPhaseForActiveSlip();
    state.errorMessage = t("auth_session_expired");
    notify();
    return false;
  }
  const cid = generateClientRequestId();
  const audioId = `aud-${cid}`;
  const stored = await putOfflineAudio(shopId, {
    id: audioId,
    blob: recResult.blob,
    filename: recResult.filename || "recording.webm",
    mimeType: recResult.mimeType || "audio/webm",
    sizeBytes: recResult.blob.size,
    durationSeconds: recResult.durationSeconds,
    language: state.language,
    sttMode: state.sttMode || "transcribe",
    status: "awaiting_transcription",
    created_at: new Date().toISOString(),
  });
  if (!stored.ok) {
    state.phase = restingPhaseForActiveSlip();
    state.errorMessage = t(
      stored.code === "storage_quota_exceeded" ? "err_storage_quota" : "err_local_save_failed"
    );
    state.statusMessage = state.errorMessage;
    notify();
    return false;
  }
  const kb = Math.max(1, Math.round(recResult.blob.size / 1024));
  const summaryLabel = t("offline_voice_summary", {
    seconds: recResult.durationSeconds || 0,
    kb: formatNumber(kb),
  });
  await enqueueOfflineOp({
    operation_type: "offline_voice_note",
    module: "voice",
    audio_id: audioId,
    audio_size_bytes: recResult.blob.size,
    payload: {
      durationSeconds: recResult.durationSeconds,
      sttMode: state.sttMode || "transcribe",
    },
    summary: summaryLabel,
    client_request_id: cid,
    status: "awaiting_transcription",
  });
  state.phase = restingPhaseForActiveSlip();
  state.finalText = "";
  state.errorMessage = "";
  state.voiceNoticeKey = "offline_voice_saved_notice";
  state.statusMessage = t("offline_voice_saved_notice");
  notify();
  return true;
}

async function finishSarvamRecording(recResult) {
  if (!recResult || recResult.cancelled) {
    state.phase = restingPhaseForActiveSlip();
    state.statusMessage = t("seal_idle");
    notify();
    return;
  }
  const diag = recResult.diagnostics || {};
  const quality = recResult.quality || "ok";
  logDebug(
    `stt: capture quality=${quality} bytes=${recResult.blob?.size || 0} mime=${recResult.mimeType || "-"} dur=${recResult.durationSeconds}s rms=${diag.avgRms ?? "-"} peak=${diag.peakAmplitude ?? "-"} sil=${diag.silenceRatio ?? "-"} snr=${diag.snrEstimateDb ?? "-"}`
  );

  if (!recResult.blob || recResult.blob.size < 128 || quality === "empty") {
    state.phase = restingPhaseForActiveSlip();
    state.statusMessage = t("err_empty_audio");
    state.errorMessage = t("err_empty_audio");
    state.showTypedBox = true;
    notify();
    return;
  }

  if (quality === "silence") {
    state.phase = restingPhaseForActiveSlip();
    state.statusMessage = t("err_audio_silence");
    state.errorMessage = t("err_audio_silence");
    state.showTypedBox = true;
    notify();
    return;
  }

  // Offline voice capture: retain audio locally in IndexedDB, never invent a transcript or mutate Khata
  if (!state.isOnline) {
    await saveOfflineVoiceRecording(recResult);
    return;
  }

  state.phase = STATES.INTERPRETING;
  state.errorMessage = "";
  state.statusMessage = t("seal_processing_sarvam");
  notify();

  const reqId = generateClientRequestId();
  const requestedLanguage = state.autoLanguage ? "unknown" : state.language;
  logDebug(
    `stt: upload bytes=${recResult.blob?.size || 0} mime=${recResult.mimeType || "-"} wav=${Boolean(diag.normalizedWav)} dur=${recResult.durationSeconds}s lang=${requestedLanguage} mode=${state.sttMode || "transcribe"}`
  );
  try {
    const sttRes = await transcribeVoiceAudio({
      blob: recResult.blob,
      filename: recResult.filename,
      language: requestedLanguage,
      mode: state.sttMode || "transcribe",
      durationSeconds: recResult.durationSeconds,
      clientRequestId: reqId,
      audioDiagnostics: diag,
    });
    const transcript = String(sttRes?.transcript || "").trim();
    logDebug(
      `stt: provider=${sttRes?.provider || "sarvam"} model=${sttRes?.model || "-"} fb=${Boolean(sttRes?.fallback_used)} reason=${sttRes?.fallback_reason || "-"} status=${sttRes?.provider_status || "ok"} detected=${sttRes?.detected_language || "-"} latency=${sttRes?.latency_ms ?? 0}ms len=${transcript.length}`
    );
    if (!transcript) {
      let emptyMsg = t("err_stt_empty_transcript");
      if (quality === "noisy") {
        emptyMsg = t("err_audio_too_noisy");
      } else if (quality === "faint_or_noisy") {
        emptyMsg = t("err_audio_too_faint");
      }
      state.phase = restingPhaseForActiveSlip();
      state.statusMessage = emptyMsg;
      state.errorMessage = emptyMsg;
      state.showTypedBox = true;
      notify();
      return;
    }
    const detectedLang = sttRes?.detected_language;
    if (
      state.autoLanguage &&
      detectedLang &&
      detectedLang !== "unknown" &&
      isUiSupported(detectedLang)
    ) {
      state.recognizerLanguage = normalizeLanguageCode(detectedLang);
    }
    state.attentionOpen = true;
    state.session.active = true;
    state.session.paused = false;
    state.finalText = transcript;
    notify();
    await processTranscript(transcript, [], {
      fromTyped: false,
      precomputedVoiceSample: recResult.voiceSample || null,
    });
  } catch (err) {
    if (isOfflineNetworkErr(err) && state.authShop?.id) {
      await saveOfflineVoiceRecording(recResult);
      return;
    }
    const key =
      err instanceof ApiError ? err.messageKey : "err_stt_unavailable";
    state.phase = restingPhaseForActiveSlip();
    state.showTypedBox = true;
    state.errorMessage = t(key);
    state.statusMessage = state.errorMessage;
    notify();
  }
}

function beginListening(expectingMode) {
  clearPostSpeechTimer();

  if (!state.speechSupported || state.micBlocked || isSpeaking()) {
    return;
  }

  state.expecting = expectingMode || resolveCurrentExpectingMode();
  state.errorMessage = "";
  state.interimText = "";

  armSessionSilenceTimer();

  const listenLanguage =
    state.shopMode && !state.attentionOpen
      ? state.language
      : state.recognizerLanguage || state.language;

  const strategy = resolveRecognitionStrategy(listenLanguage);
  state.activeRecognitionMode = strategy.mode;
  if (!strategy.canListen) {
    state.session.paused = true;
    state.attentionOpen = false;
    state.showTypedBox = true;
    if (strategy.mode === "offline_only_missing") {
      state.showSettings = true;
    }
    state.voiceNoticeKey = strategy.reasonKey;
    state.statusMessage = t(strategy.reasonKey);
    state.phase = restingPhaseForActiveSlip();
    notify();
    return;
  }

  if (state.voiceNoticeKey && state.voiceNoticeKey !== "no_voice_installed") {
    state.voiceNoticeKey = null;
  }

  if (strategy.mode === "sarvam" || strategy.mode === "offline_audio") {
    stopAudioMonitor();
    const collectVoice = Boolean(
      state.securitySummary?.voice_id_enabled && state.securitySummary?.voice_enrolled
    );
    const maxDurationMs = state.dataSaverMode ? 15_000 : 29_500;
    const audioBitsPerSecond = state.dataSaverMode ? 24_000 : 48_000;
    startMediaRecording({
      maxDurationMs,
      captureProfile: state.audioCaptureProfile || "shop_balanced",
      audioBitsPerSecond,
      collectVoiceId: collectVoice,
      onStart: () => {
        state.phase = STATES.LISTENING;
        state.micBlocked = false;
        state.attentionOpen = true;
        state.statusMessage =
          strategy.mode === "offline_audio"
            ? t("seal_recording_offline")
            : t("seal_recording_sarvam");
        notify();
      },
      onAutoStop: (recResult) => {
        finishSarvamRecording(recResult);
      },
      onError: (errKey) => {
        if (errKey === "mic_blocked") {
          state.micBlocked = true;
          state.session.paused = true;
          state.showTypedBox = true;
        }
        state.phase = restingPhaseForActiveSlip();
        state.errorMessage = t(errKey);
        state.statusMessage = state.errorMessage;
        notify();
      },
    });
    return;
  }

  if (state.securitySummary?.voice_id_enabled && state.securitySummary?.voice_enrolled) {
    startUtteranceVoiceCapture();
  }

  const started = startListening({
    language: listenLanguage,
    expecting: state.expecting,
    processLocally: strategy.processLocally,
    onStart: () => {
      state.phase = STATES.LISTENING;
      state.micBlocked = false;
      state.statusMessage =
        state.shopMode && !state.attentionOpen
          ? t("seal_waiting")
          : state.probingNotice || t("seal_listening");
      notify();
    },
    onInterim: (interim, finalSoFar) => {
      state.session.lastHeardAt = Date.now();
      armSessionSilenceTimer();
      // Keep the writing line quiet while the Shop mode window is closed
      if (state.shopMode && !state.attentionOpen) {
        return;
      }
      clearFaintTimer();
      state.faintText = "";
      state.interimText = interim;
      if (finalSoFar) {
        state.finalText = finalSoFar;
      }
      notify();
    },
    onFinal: (finalTranscript, alternatives) => {
      stopUtteranceVoiceCapture();
      state.session.lastHeardAt = Date.now();
      state.session.failures = 0;
      processTranscript(finalTranscript, alternatives);
    },
    onFilteredOut: () => {
      stopUtteranceVoiceCapture();
      // Quietly resume listening after echo/loudness/duration/confidence rejection
      state.phase = restingPhaseForActiveSlip();
      notify();
      scheduleAutoListen(200, resolveCurrentExpectingMode());
    },
    onError: (errorKey) => {
      stopUtteranceVoiceCapture();
      clearSessionIdleTimer();

      if (errorKey === "mic_blocked") {
        state.micBlocked = true;
        state.session.paused = true;
        state.attentionOpen = false;
        state.showTypedBox = true;
        state.errorMessage = t(errorKey);
        state.statusMessage = state.errorMessage;
        state.phase = restingPhaseForActiveSlip();
        stopAudioMonitor();
        notify();
        return;
      }
      if (errorKey === "no_chrome") {
        state.speechSupported = false;
        state.session.paused = true;
        state.attentionOpen = false;
        state.showTypedBox = true;
        state.errorMessage = t(errorKey);
        state.statusMessage = state.errorMessage;
        state.phase = restingPhaseForActiveSlip();
        stopAudioMonitor();
        notify();
        return;
      }

      if (
        errorKey === "no_speech" &&
        state.session.active &&
        !state.session.paused
      ) {
        // In Shop mode, stay continuously listening for "Khata" without pausing or complaining
        if (state.shopMode) {
          state.phase = restingPhaseForActiveSlip();
          notify();
          scheduleAutoListen(250, resolveCurrentExpectingMode());
          return;
        }

        const silentMs = Date.now() - state.session.lastHeardAt;
        if (silentMs >= SESSION_SILENCE_PAUSE_MS) {
          pauseSession({ speak: false });
          return;
        }

        state.session.failures += 1;
        if (state.session.failures >= MAX_CONSECUTIVE_FAILURES) {
          pauseSession({ speak: true });
          return;
        }

        state.phase = restingPhaseForActiveSlip();
        notify();
        scheduleAutoListen(300, resolveCurrentExpectingMode());
        return;
      }

      if (errorKey === "network_error" || errorKey === "service_unavailable") {
        state.session.paused = true;
        state.attentionOpen = false;
        state.showTypedBox = true;
        state.phase = restingPhaseForActiveSlip();
        const isDeviceOffline =
          typeof navigator !== "undefined" && navigator.onLine === false;
        if (isDeviceOffline || !state.isOnline) {
          state.isOnline = false;
          const localReady =
            state.offlineCapabilities.supportsOnDevice &&
            state.offlineLangStatus[listenLanguage] === "available";
          const contextualKey = localReady
            ? "voice_offline_ready"
            : state.offlineCapabilities.supportsOnDevice
              ? "voice_offline_pack_missing"
              : "voice_offline_unsupported";
          state.activeRecognitionMode = localReady ? "local" : "offline_typed";
          state.voiceNoticeKey = contextualKey;
          state.errorMessage = "";
          state.statusMessage = t(contextualKey);
        } else {
          state.activeRecognitionMode = "online";
          state.voiceNoticeKey = null;
          state.errorMessage = t("speech_service_unavailable");
          state.statusMessage = state.errorMessage;
        }
        notify();
        return;
      }

      if (errorKey === "language_not_supported") {
        state.session.paused = true;
        state.attentionOpen = false;
        state.showTypedBox = true;
        state.phase = restingPhaseForActiveSlip();
        state.errorMessage = t("language_not_supported");
        state.statusMessage = state.errorMessage;
        notify();
        return;
      }

      state.phase = restingPhaseForActiveSlip();
      state.errorMessage = t(errorKey);
      state.statusMessage = state.errorMessage;
      notify();
    },
    onEnd: () => {
      if (state.phase === STATES.LISTENING) {
        state.phase = restingPhaseForActiveSlip();
        notify();
      }
    },
  });

  if (!started) {
    state.phase = restingPhaseForActiveSlip();
    notify();
  }
}

/**
 * Handle a tap on the brass seal (or Space key):
 * - If speaking: barge-in (cancelSpeech("barge-in")), open attention window, and start listening.
 * - If session not started: start session + audio monitor, open attention window, speak greeting, then listen.
 * - If Shop mode attention window is closed ("Say Khata, or tap"): open attention window and listen actively.
 * - If actively listening with open window: pause the session.
 * - If paused: resume session + audio monitor, open attention window, and start listening.
 */
export async function handleSealTap() {
  unlockAudioPlayback();
  clearPostSpeechTimer();
  clearSessionIdleTimer();

  if (state.phase === STATES.SAVING || state.phase === STATES.INTERPRETING) {
    return;
  }

  state.exampleHintText = "";
  disarmParchiVeto();

  // If Sarvam MediaRecorder is actively recording, second tap stops & uploads immediately
  if (isMediaRecordingActive()) {
    const recResult = await stopMediaRecording();
    await finishSarvamRecording(recResult);
    return;
  }

  // Barge-in while speaking: cancel speech and start listening immediately
  if (isSpeaking()) {
    cancelSpeech("barge-in");
    state.session.active = true;
    state.session.paused = false;
    state.session.failures = 0;
    state.session.lastHeardAt = Date.now();
    state.manualTapHelpEligible = true;
    openAttentionWindow({ startCountdown: true });
    beginListening(resolveCurrentExpectingMode());
    return;
  }

  const strategy = resolveRecognitionStrategy(state.language);
  if (strategy.mode === "sarvam" || strategy.mode === "offline_audio") {
    state.session.active = true;
    state.session.paused = false;
    state.session.failures = 0;
    state.session.lastHeardAt = Date.now();
    state.manualTapHelpEligible = true;
    openAttentionWindow({ startCountdown: true });
    beginListening(resolveCurrentExpectingMode());
    return;
  }

  // First tap: start a new hands-free session with the spoken greeting (R16.1)
  if (!state.session.active) {
    state.session.active = true;
    state.session.paused = false;
    state.session.failures = 0;
    state.session.lastHeardAt = Date.now();
    state.manualTapHelpEligible = true;
    startAudioMonitor();
    openAttentionWindow({ startCountdown: false });
    const greeting = t("session_start");
    state.statusMessage = greeting;
    notify();
    speakAndContinueSession(greeting, resolveCurrentExpectingMode());
    return;
  }

  // Resume from paused state
  if (state.session.paused) {
    state.session.paused = false;
    state.session.failures = 0;
    state.session.lastHeardAt = Date.now();
    state.manualTapHelpEligible = true;
    if (state.parchi) {
      state.parchi.retryHint = "";
    }
    if (state.pending) {
      state.pending.retryHint = "";
    }
    startAudioMonitor();
    openAttentionWindow({ startCountdown: true });
    beginListening(resolveCurrentExpectingMode());
    return;
  }

  // Tap while Shop mode window is closed ("Say Khata, or tap"): open attention window immediately
  if (state.shopMode && !state.attentionOpen) {
    state.manualTapHelpEligible = true;
    state.session.failures = 0;
    state.session.lastHeardAt = Date.now();
    openAttentionWindow({ startCountdown: true });
    state.statusMessage = t("seal_listening");
    notify();
    if (state.phase !== STATES.LISTENING) {
      beginListening(resolveCurrentExpectingMode());
    }
    return;
  }

  // Tap while actively listening with open window: pause the session
  if (state.phase === STATES.LISTENING) {
    pauseSession({ speak: false });
    return;
  }

  // Otherwise (e.g., between speech end and 600ms auto-listen timer): open window & listen now
  state.manualTapHelpEligible = true;
  openAttentionWindow({ startCountdown: true });
  beginListening(resolveCurrentExpectingMode());
}

export function toggleShopMode() {
  state.shopMode = !state.shopMode;
  writeSavedShopMode(state.shopMode);
  logDebug(`shop mode toggled -> ${state.shopMode ? "ON" : "OFF"}`);

  if (state.session.active && !state.session.paused) {
    if (state.shopMode) {
      openAttentionWindow({ startCountdown: true });
    } else {
      clearAttentionTimer();
      state.attentionOpen = true;
      armSessionSilenceTimer();
    }
  }
  notify();
}

export function toggleAutoLanguage() {
  state.autoLanguage = !state.autoLanguage;
  writeSavedAutoLanguage(state.autoLanguage);
  logDebug(`auto-lang: toggled -> ${state.autoLanguage ? "ON" : "OFF"}`);

  if (!state.autoLanguage) {
    const wasProbing = state.recognizerLanguage !== state.language;
    resetAutoLangProbe({ reason: "toggled off" });
    state.exampleHintText = "";
    if (wasProbing && state.phase === STATES.LISTENING) {
      stopListening("auto-lang-off");
      scheduleAutoListen(150, resolveCurrentExpectingMode());
    }
  }
  notify();
}

export function toggleQuickSave() {
  state.quickSave = !state.quickSave;
  writeSavedQuickSave(state.quickSave);
  logDebug(`quick-save: toggled -> ${state.quickSave ? "ON" : "OFF"}`);
  if (!state.quickSave) {
    disarmParchiVeto();
  }
  notify();
}

export function toggleSettings() {
  state.showSettings = !state.showSettings;
  notify();
  if (state.showSettings) {
    refreshOfflineCapabilities();
  }
}

function resolveRecognitionStrategy(lang) {
  const localReady =
    state.offlineCapabilities.supportsOnDevice &&
    state.offlineLangStatus[lang] === "available";

  // 1. Explicit offline-only mode uses on-device recognition when installed, otherwise requests install/fallback
  if (state.offlineOnlyVoice) {
    if (localReady) {
      return { canListen: true, processLocally: true, mode: "local" };
    }
    if (state.offlineCapabilities.supportsOnDevice) {
      return {
        canListen: false,
        processLocally: false,
        mode: "offline_only_missing",
        reasonKey: "voice_offline_only_not_installed",
      };
    }
    return {
      canListen: false,
      processLocally: false,
      mode: "offline_typed",
      reasonKey: "voice_offline_unsupported",
    };
  }

  // 2. When device reports offline, use on-device recognition if installed,
  //    or capture an offline voice note locally in IndexedDB when MediaRecorder is available.
  if (!state.isOnline) {
    if (localReady) {
      return { canListen: true, processLocally: true, mode: "local" };
    }
    if (!state.offlineOnlyVoice && isMediaRecorderSupported()) {
      return { canListen: true, processLocally: false, mode: "offline_audio" };
    }
    return {
      canListen: false,
      processLocally: false,
      mode: "offline_typed",
      reasonKey: state.offlineCapabilities.supportsOnDevice
        ? "voice_offline_pack_missing"
        : "voice_offline_unsupported",
    };
  }

  // 3. Default when online: prefer Sarvam AI Saaras v4 MediaRecorder capture when configured/supported,
  //    or fall back to online SpeechRecognition if Sarvam key is not configured.
  if (state.voiceProviders?.stt_configured && isMediaRecorderSupported()) {
    return { canListen: true, processLocally: false, mode: "sarvam" };
  }
  if (isSpeechRecognitionSupported()) {
    return { canListen: true, processLocally: false, mode: "online" };
  }
  if (isMediaRecorderSupported()) {
    return { canListen: true, processLocally: false, mode: "sarvam" };
  }
  return {
    canListen: false,
    processLocally: false,
    mode: "offline_typed",
    reasonKey: "no_chrome",
  };
}

export function toggleSttMode() {
  state.sttMode = state.sttMode === "codemix" ? "transcribe" : "codemix";
  notify();
}

export function toggleAudioCaptureProfile() {
  state.audioCaptureProfile =
    state.audioCaptureProfile === "raw_quiet" ? "shop_balanced" : "raw_quiet";
  writeSavedAudioCaptureProfile(state.audioCaptureProfile);
  notify();
}

function updateRecognitionStatusBanner() {
  const strategy = resolveRecognitionStrategy(state.language);
  state.activeRecognitionMode = strategy.mode;
  const staleOfflineNotices = new Set([
    "voice_offline_ready",
    "voice_offline_pack_missing",
    "voice_offline_only_not_installed",
    "voice_offline_unsupported",
    "voice_ready_online",
    "voice_offline_record_ready",
  ]);

  if (strategy.mode === "online" || strategy.mode === "sarvam") {
    if (staleOfflineNotices.has(state.voiceNoticeKey)) {
      state.voiceNoticeKey = null;
    }
    return;
  }

  if (strategy.mode === "offline_audio") {
    state.voiceNoticeKey = "voice_offline_record_ready";
    return;
  }

  if (strategy.mode === "local") {
    if (!state.isOnline) {
      state.voiceNoticeKey = "voice_offline_ready";
    } else if (staleOfflineNotices.has(state.voiceNoticeKey)) {
      state.voiceNoticeKey = null;
    }
    return;
  }

  if (strategy.mode === "offline_only_missing") {
    state.voiceNoticeKey = "voice_offline_only_not_installed";
    state.showSettings = true;
    return;
  }

  state.voiceNoticeKey = strategy.reasonKey;
  state.showTypedBox = true;
}

export async function refreshOfflineCapabilities() {
  const caps = getOnDeviceCapabilities();
  state.offlineCapabilities = caps;
  refreshCachedLocaleCodes();
  if (!caps.supportsOnDevice) {
    state.offlineLangStatus = Object.fromEntries(
      SUPPORTED_LANGUAGES.map((lang) => [lang, "unsupported"])
    );
    updateRecognitionStatusBanner();
    notify();
    return;
  }
  state.offlineLangStatus = Object.fromEntries(
    SUPPORTED_LANGUAGES.map((lang) => [lang, "checking"])
  );
  notify();
  const results = await Promise.all(
    SUPPORTED_LANGUAGES.map(async (lang) => [
      lang,
      await checkOfflineLanguageAvailability(lang),
    ])
  );
  state.offlineLangStatus = Object.fromEntries(results);
  updateRecognitionStatusBanner();
  notify();
}

export async function refreshCachedLocaleCodes() {
  try {
    state.cachedLocaleCodes = await getCachedLocaleCodes();
    notify();
  } catch {
    // Ignore storage check errors
  }
}

export function hydrateLanguageCatalogue(catalogue) {
  if (!Array.isArray(catalogue) || catalogue.length === 0) return;
  mergeRemoteLanguageCatalogue(catalogue);
  state.languageExpansionList = catalogue;
  const nextStatus = { ...state.offlineLangStatus };
  for (const code of SUPPORTED_LANGUAGES) {
    if (!nextStatus[code]) {
      nextStatus[code] = state.offlineCapabilities?.supportsOnDevice
        ? "checking"
        : "unsupported";
    }
  }
  state.offlineLangStatus = nextStatus;
}

export async function loadPublicLanguageCatalogue() {
  try {
    const catalogue = await fetchLanguageCatalogue();
    if (Array.isArray(catalogue) && catalogue.length > 0) {
      hydrateLanguageCatalogue(catalogue);
      notify();
    }
  } catch {
    // Offline or server unreachable; local registry remains authoritative fallback
  }
}

export async function downloadOfflineLocaleAction(lang) {
  const canonical = normalizeLanguageCode(lang);
  if (!canonical || !isUiSupported(canonical) || state.offlineLocaleDownloadingLang) {
    return false;
  }
  state.offlineLocaleDownloadingLang = canonical;
  state.offlineLocaleMessage = "";
  notify();

  const ok = await prefetchLocale(canonical);
  state.offlineLocaleDownloadingLang = null;
  await refreshCachedLocaleCodes();
  state.offlineLocaleMessage = t(
    ok ? "offline_locale_downloaded_msg" : "offline_install_failed",
    { language: localizedLanguageName(canonical) }
  );
  notify();
  return ok;
}

export function toggleOfflineOnlyVoice() {
  state.offlineOnlyVoice = !state.offlineOnlyVoice;
  writeSavedOfflineOnly(state.offlineOnlyVoice);
  updateRecognitionStatusBanner();
  notify();
  if (state.offlineOnlyVoice) {
    refreshOfflineCapabilities();
  }
}

export async function installOfflinePackAction(lang) {
  const canonical = normalizeLanguageCode(lang);
  if (!canonical || !isUiSupported(canonical) || state.offlineInstallingLang) {
    return;
  }
  state.offlineInstallingLang = canonical;
  state.offlineInstallMessage = "";
  state.offlineLangStatus = {
    ...state.offlineLangStatus,
    [canonical]: "downloading",
  };
  notify();

  const res = await installOfflineLanguagePack(canonical);
  state.offlineInstallingLang = null;
  state.offlineLangStatus = {
    ...state.offlineLangStatus,
    [canonical]: res.status,
  };
  state.offlineInstallMessage = t(
    res.installed ? "offline_install_success" : "offline_install_failed",
    { language: localizedLanguageName(canonical) }
  );
  updateRecognitionStatusBanner();
  notify();
}

export async function retryUnsavedDraft() {
  const draft = state.unsavedTranscriptDraft;
  if (!draft) return;
  state.unsavedTranscriptDraft = null;
  state.errorMessage = "";
  notify();
  await processTranscript(draft.text, draft.alternatives || [], {
    fromTyped: true,
  });
}

export function discardUnsavedDraft() {
  state.unsavedTranscriptDraft = null;
  state.errorMessage = "";
  notify();
}

export function selectParchiCandidate(
  candidate,
  { speakReadback = false } = {}
) {
  if (!state.parchi) {
    return;
  }
  openAttentionWindow({ startCountdown: true });
  state.chooseContext = null;
  if (candidate === null) {
    state.parchi.resolvedCustomerId = null;
    state.parchi.name = state.parchi.spokenName || state.parchi.name;
    state.parchi.customer.status = "new";
    state.parchi.needsCandidateChoice = false;
  } else {
    state.parchi.resolvedCustomerId = candidate.id;
    state.parchi.name = candidate.display_name;
    state.parchi.customer.status = "existing";
    state.parchi.customer.id = candidate.id;
    state.parchi.customer.display_name = candidate.display_name;
    state.parchi.needsCandidateChoice = false;
  }
  state.errorMessage = "";
  state.expecting = state.parchi.requiresButtonConfirm
    ? "large_confirm"
    : "confirm";
  notify();

  if (speakReadback) {
    const prompt = buildParchiReadbackPrompt(state.parchi);
    state.statusMessage = prompt;
    notify();
    speakAndContinueSession(prompt, state.expecting);
  }
}

export function beginParchiInlineEdit() {
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  disarmParchiVeto();
  if (state.parchi) {
    state.parchi.wasCorrected = true;
  }
  stopListening("inline-edit");
  if (isSpeaking()) {
    cancelSpeech("barge-in");
  }
  openAttentionWindow({ startCountdown: true });
  if (state.phase === STATES.LISTENING) {
    state.phase = restingPhaseForActiveSlip();
  }
  notify();
}

export function updateParchiFields(
  { name, amount, type },
  { silent = false } = {}
) {
  if (!state.parchi) {
    return false;
  }
  let valid = true;

  if (typeof name === "string") {
    const trimmedName = name.trim();
    if (!trimmedName || trimmedName.length > 60) {
      state.errorMessage = t("invalid_name");
      valid = false;
    } else if (trimmedName !== state.parchi.name) {
      state.parchi.name = trimmedName;
      state.parchi.spokenName = trimmedName;
      const existingMatch = (state.customers || []).find(
        (c) => c.display_name.toLowerCase() === trimmedName.toLowerCase()
      );
      if (existingMatch) {
        state.parchi.resolvedCustomerId = existingMatch.id;
        state.parchi.name = existingMatch.display_name;
        state.parchi.customer.status = "existing";
        state.parchi.customer.id = existingMatch.id;
        state.parchi.customer.display_name = existingMatch.display_name;
      } else {
        state.parchi.resolvedCustomerId = null;
        state.parchi.customer.status = "new";
        state.parchi.customer.id = null;
        state.parchi.customer.display_name = trimmedName;
      }
      state.parchi.needsCandidateChoice = false;
      state.errorMessage = "";
    }
  }

  if (amount !== undefined) {
    const parsedAmt = Number(amount);
    if (
      Number.isInteger(parsedAmt) &&
      parsedAmt >= 1 &&
      parsedAmt <= 10_000_000
    ) {
      state.parchi.amount = parsedAmt;
      state.parchi.requiresButtonConfirm = parsedAmt > LARGE_AMOUNT_THRESHOLD;
      if (valid) {
        state.errorMessage = "";
      }
    } else {
      state.errorMessage = t("invalid_amount");
      valid = false;
    }
  }

  if (type === "credit" || type === "payment") {
    state.parchi.type = type;
  }

  if (!silent) {
    notify();
  }
  return valid;
}

export async function confirmCurrentParchi({
  byVoice = false,
  confirmedLarge = false,
} = {}) {
  unlockAudioPlayback();
  const parchi = state.parchi;
  if (!parchi || state.phase === STATES.SAVING) {
    return;
  }

  clearPostSpeechTimer();
  clearSessionIdleTimer();
  disarmParchiVeto();
  stopListening("confirm-save");
  if (!byVoice && isSpeaking()) {
    cancelSpeech("barge-in");
  }
  openAttentionWindow({ startCountdown: false });

  if (parchi.needsCandidateChoice) {
    state.phase = STATES.CONFIRMING;
    const prompt = formatNumberedCandidatesPrompt(
      parchi.spokenName || parchi.name,
      parchi.customer.candidates
    );
    state.statusMessage = prompt;
    state.expecting = "choose";
    notify();
    speakAndContinueSession(prompt, "choose");
    return;
  }

  if (byVoice && parchi.requiresButtonConfirm && !confirmedLarge) {
    state.phase = STATES.CONFIRMING;
    const largePrompt = t("large_amount_spoken", { amount: parchi.amount });
    state.errorMessage = largePrompt;
    state.statusMessage = largePrompt;
    state.expecting = "large_confirm";
    notify();
    speakAndContinueSession(largePrompt, "large_confirm");
    return;
  }

  const saveStartedAt = Date.now();
  if (parchi.kind !== "undo" && navigator.vibrate) {
    try {
      navigator.vibrate(30);
    } catch {
      // Ignore vibration errors
    }
  }

  state.phase = STATES.SAVING;
  state.errorMessage = "";
  state.statusMessage = t("seal_busy");
  notify();

  try {
    if (parchi.kind === "undo" && parchi.undoEntryId != null) {
      await runWithOwnerStepUp("void_entry", () => voidEntry(parchi.undoEntryId, "Voice undo"));
      const spoken = t("undo_done");
      state.phase = STATES.SAVED;
      state.parchi = null;
      state.pending = null;
      state.chooseContext = null;
      state.expecting = "command";
      state.statusMessage = spoken;
      state.answer = { kind: "undo_done", spoken };
      await refreshLedgerData();
      notify();
      speakAndContinueSession(spoken, "command", {
        onAfterSpeech: () => {
          if (state.phase === STATES.SAVED) {
            state.phase = STATES.IDLE;
          }
        },
      });
      return;
    }

    const existingCust = parchi.resolvedCustomerId
      ? state.customers.find((c) => Number(c.id) === Number(parchi.resolvedCustomerId))
      : null;
    const expectedBalance =
      existingCust && typeof existingCust.balance === "number" ? existingCust.balance : null;
    const entryPayload = {
      customer_id: parchi.resolvedCustomerId,
      customer_name: parchi.spokenName || parchi.name,
      type: parchi.type,
      amount: parchi.amount,
      language: state.language,
      spoken_text: parchi.spoken_text,
      item_note: parchi.item_note || null,
      client_request_id: parchi.client_request_id,
      source: parchi.source || "voice",
      voice_attribution: parchi.voice_attribution || "voice_id_unavailable",
      expected_customer_balance: expectedBalance,
    };

    try {
      await createEntry(entryPayload);
    } catch (entryErr) {
      if (isOfflineNetworkErr(entryErr) && state.authShop?.id) {
        const queued = await enqueueOfflineOp({
          operation_type: "create_entry",
          module: "khata",
          payload: entryPayload,
          summary: `${entryPayload.customer_name || ""} · ₹${entryPayload.amount} (${entryPayload.type})`,
          client_request_id: entryPayload.client_request_id,
        });
        if (!queued.ok) return;
        if (state.activeReviewQueueId) {
          await completeQueuedConfirmation(state.authShop.id, state.activeReviewQueueId);
          state.activeReviewQueueId = null;
          await refreshLocalSyncView();
        }
        state.phase = STATES.IDLE;
        state.parchi = null;
        state.pending = null;
        state.chooseContext = null;
        state.expecting = "command";
        state.voiceNoticeKey = "offline_saved_on_device";
        state.statusMessage = t("offline_saved_on_device");
        notify();
        return;
      }
      throw entryErr;
    }

    if (state.activeReviewQueueId && state.authShop?.id) {
      await completeQueuedConfirmation(state.authShop.id, state.activeReviewQueueId);
      state.activeReviewQueueId = null;
      await refreshLocalSyncView();
    }

    const spokenSaved = t("saved_spoken");
    state.phase = STATES.SAVED;
    state.parchi = null;
    state.pending = null;
    state.chooseContext = null;
    state.expecting = "command";
    state.statusMessage = spokenSaved;
    await refreshLedgerData();
    notify();

    // Speak "Saved. Next?" at 820 ms as the stamp lands (0 ms under reduced motion),
    // then start listening 600 ms after speech ends.
    const prefersReduced = Boolean(
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
    );
    const stampLandDelayMs = prefersReduced
      ? 0
      : Math.max(0, 820 - (Date.now() - saveStartedAt));

    const triggerSavedSpeech = () => {
      speakAndContinueSession(spokenSaved, "command", {
        onAfterSpeech: () => {
          if (state.phase === STATES.SAVED) {
            state.phase = STATES.IDLE;
          }
        },
      });
    };

    if (stampLandDelayMs === 0) {
      triggerSavedSpeech();
    } else {
      clearPostSpeechTimer();
      postSpeechTimerId = window.setTimeout(() => {
        postSpeechTimerId = null;
        triggerSavedSpeech();
      }, stampLandDelayMs);
    }
  } catch (err) {
    const key =
      err instanceof ApiError ? err.messageKey : "server_unreachable";
    state.phase = STATES.CONFIRMING;
    state.parchi = parchi;
    state.expecting = parchi.requiresButtonConfirm
      ? "large_confirm"
      : "confirm";
    state.errorMessage = t(key);
    state.statusMessage = state.errorMessage;
    openAttentionWindow({ startCountdown: true });
    notify();
  }
}

export function cancelCurrentParchi({ byVoice = false } = {}) {
  unlockAudioPlayback();
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  disarmParchiVeto();
  stopListening("cancel-parchi");
  if (!byVoice && isSpeaking()) {
    cancelSpeech("barge-in");
  }

  state.phase = STATES.IDLE;
  state.parchi = null;
  state.pending = null;
  state.answer = null;
  state.chooseContext = null;
  state.expecting = "command";
  state.errorMessage = "";

  if (byVoice && state.session.active && !state.session.paused) {
    const msg = t("cancelled_spoken");
    state.statusMessage = msg;
    notify();
    speakAndContinueSession(msg, "command");
  } else {
    if (state.session.active && !state.session.paused) {
      openAttentionWindow({ startCountdown: true });
      state.statusMessage = t("seal_listening");
      notify();
      scheduleAutoListen(POST_SPEECH_LISTEN_DELAY_MS, "command");
    } else {
      state.statusMessage = t("seal_idle");
      notify();
    }
  }
}

export async function openCustomerLedger(
  customerId,
  { speakSummary = false } = {}
) {
  if (customerId == null) {
    state.activeCustomerId = null;
    state.activeCustomerLedger = null;
    notify();
    return;
  }

  try {
    const detail = await fetchCustomerDetail(customerId);
    state.activeCustomerId = customerId;
    state.activeCustomerLedger = detail;
    state.mobileTab = "khata";
    notify();

    if (speakSummary && detail) {
      const balPart = formatBalanceSentence(detail.display_name, detail.balance);
      const entries = detail.entries || [];
      const lastThree = entries.slice(-3).reverse();
      let spoken = balPart;
      if (lastThree.length > 0) {
        const itemsText = lastThree
          .map((e) =>
            t("show_customer_entry_item", {
              amount: e.amount,
              type: spokenTypeLabel(e.type),
            })
          )
          .join(", ");
        spoken = `${balPart} ${t("show_customer_last_entries", { items: itemsText })}`;
      }
      state.statusMessage = spoken;
      notify();
      speakAndContinueSession(spoken, "command");
    }
  } catch (err) {
    const key =
      err instanceof ApiError ? err.messageKey : "server_unreachable";
    state.errorMessage = t(key);
    notify();
  }
}

export async function loadSampleKhata() {
  try {
    await seedDemoKhata(false);
    await refreshLedgerData();
  } catch (err) {
    const key =
      err instanceof ApiError ? err.messageKey : "server_unreachable";
    state.errorMessage = t(key);
    notify();
  }
}

export async function switchLanguage(lang) {
  const canonical = normalizeLanguageCode(lang);
  if (!canonical || !isUiSupported(canonical)) {
    return false;
  }
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  disarmParchiVeto();
  stopListening("language-switch");
  cancelSpeech("language-switch");

  const switched = await setLanguage(canonical);
  if (!switched) {
    return false;
  }

  state.manualLockUntil = Date.now() + MANUAL_LANG_LOCK_MS;
  resetAutoLangProbe();
  state.exampleHintText = "";
  state.recognizerLanguage = canonical;
  recordLanguageSuccess(canonical);
  logDebug(`auto-lang: manual switch -> ${canonical} (lock 120s)`);
  await refreshCachedLocaleCodes();
  notify();

  if (state.session.active && !state.session.paused) {
    const greeting = t("session_start");
    state.statusMessage = greeting;
    notify();
    speakAndContinueSession(greeting, resolveCurrentExpectingMode());
  }
  return true;
}

export function toggleTypedBox() {
  state.showTypedBox = !state.showTypedBox;
  notify();
}

export function setMobileTab(tab) {
  if (tab === "bolo" || tab === "khata") {
    state.mobileTab = tab;
    notify();
  }
}

export function setActiveSection(section) {
  const valid = ["overview", "khata", "promises", "lost_sales", "deliveries", "inventory", "security"];
  if (!valid.includes(section)) {
    return;
  }
  state.activeSection = section;
  state.mobileTab = "khata";
  notify();
  if (section === "security") {
    loadSecurityWorkspace();
  }
}

export function setSecurityTab(tab) {
  const valid = ["lock", "voice_id", "staff", "approvals", "history"];
  if (!valid.includes(tab)) return;
  state.activeSecurityTab = tab;
  state.securityMessage = "";
  state.securityError = "";
  notify();
  if (tab === "history" || tab === "approvals" || tab === "staff") {
    loadSecurityWorkspace();
  }
}

export async function runWithOwnerStepUp(actionLabel, fn) {
  try {
    return await fn();
  } catch (err) {
    if (err instanceof ApiError && err.code === "owner_step_up_required") {
      await requestOwnerStepUp(actionLabel, err.details?.methods || ["password"]);
      return fn();
    }
    throw err;
  }
}

export function requestOwnerStepUp(actionLabel, methods = ["password"]) {
  return new Promise((resolve, reject) => {
    state.stepUpPrompt = {
      actionLabel,
      methods: Array.isArray(methods) && methods.length > 0 ? methods : ["password"],
      error: "",
      submitting: false,
      resolve,
      reject,
    };
    notify();
  });
}

export async function submitStepUp(payload) {
  const prompt = state.stepUpPrompt;
  if (!prompt) return false;
  prompt.submitting = true;
  prompt.error = "";
  notify();
  try {
    const res = await verifyOwnerStepUp(payload);
    if (res?.security) state.securitySummary = res.security;
    state.stepUpPrompt = null;
    notify();
    prompt.resolve(true);
    return true;
  } catch (err) {
    prompt.submitting = false;
    prompt.error =
      err instanceof ApiError ? t(err.messageKey) : t("err_step_up_failed");
    notify();
    return false;
  }
}

export function cancelStepUp() {
  const prompt = state.stepUpPrompt;
  if (!prompt) return;
  state.stepUpPrompt = null;
  notify();
  prompt.reject(new ApiError("err_step_up_cancelled", 403, "step_up_cancelled"));
}

export async function beginPasskeyStepUpAssertion() {
  const challengeData = await createPasskeyChallenge("authenticate");
  if (!window.PublicKeyCredential || !navigator.credentials?.get) {
    throw new Error("Passkeys not supported on this browser.");
  }
  const b64ToBytes = (str) => {
    const pad = "=".repeat((4 - (str.length % 4)) % 4);
    const bin = window.atob(str.replace(/-/g, "+").replace(/_/g, "/") + pad);
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) arr[i] = bin.charCodeAt(i);
    return arr;
  };
  const bytesToB64 = (buf) => {
    const bytes = new Uint8Array(buf);
    let bin = "";
    for (let i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i]);
    return window.btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  };
  const cred = await navigator.credentials.get({
    publicKey: {
      challenge: b64ToBytes(challengeData.challenge),
      allowCredentials: (challengeData.allow_credentials || []).map((id) => ({
        id: b64ToBytes(id),
        type: "public-key",
      })),
      userVerification: "preferred",
      timeout: 60000,
    },
  });
  return {
    method: "passkey",
    credential_id: cred.id,
    client_data_b64: bytesToB64(cred.response.clientDataJSON),
    authenticator_data_b64: bytesToB64(cred.response.authenticatorData),
    signature_b64: bytesToB64(cred.response.signature),
  };
}

export async function loadSecurityWorkspace() {
  try {
    const statusRes = await fetchSecurityStatus();
    if (statusRes?.security) state.securitySummary = statusRes.security;
    if (state.securitySummary?.is_owner) {
      const [staffRes, appRes, auditRes, notifRes] = await Promise.all([
        fetchStaffAccounts().catch(() => null),
        fetchPendingApprovals().catch(() => null),
        fetchAuditEvents(state.auditModuleFilter || "all", 50).catch(() => null),
        fetchSecurityNotifications(30).catch(() => null),
      ]);
      if (staffRes?.accounts) state.staffAccounts = staffRes.accounts;
      if (appRes?.approvals) state.pendingApprovals = appRes.approvals;
      if (auditRes?.events) state.auditEvents = auditRes.events;
      if (notifRes?.notifications) state.securityNotifications = notifRes.notifications;
    }
    notify();
  } catch (err) {
    console.error("Failed to load security workspace:", err);
  }
}

export async function lockOwnerAction() {
  try {
    const res = await lockOwnerSession();
    if (res?.security) state.securitySummary = res.security;
    state.securityMessage = t("sec_locked_now_msg");
    state.securityError = "";
    notify();
  } catch (err) {
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
  }
}

export async function updateSecuritySettingsAction(patch) {
  state.securityError = "";
  state.securityMessage = "";
  try {
    const res = await runWithOwnerStepUp("update_security_settings", () =>
      updateSecuritySettings(patch)
    );
    if (res?.security) state.securitySummary = res.security;
    state.securityMessage = t("sec_settings_saved");
    await loadSecurityWorkspace();
    return true;
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return false;
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
    return false;
  }
}

export async function registerPasskeyAction(label) {
  state.securityError = "";
  state.securityMessage = "";
  try {
    await runWithOwnerStepUp("register_passkey", async () => {
      if (!window.PublicKeyCredential || !navigator.credentials?.create) {
        throw new Error("Passkeys not supported on this browser.");
      }
      const b64ToBytes = (str) => {
        const pad = "=".repeat((4 - (str.length % 4)) % 4);
        const bin = window.atob(str.replace(/-/g, "+").replace(/_/g, "/") + pad);
        const arr = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i += 1) arr[i] = bin.charCodeAt(i);
        return arr;
      };
      const bytesToB64 = (buf) => {
        const bytes = new Uint8Array(buf);
        let bin = "";
        for (let i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i]);
        return window.btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
      };
      const chal = await createPasskeyChallenge("register");
      const cred = await navigator.credentials.create({
        publicKey: {
          challenge: b64ToBytes(chal.challenge),
          rp: { name: state.authShop?.name || "KHATA", id: window.location.hostname },
          user: {
            id: b64ToBytes(chal.user.id),
            name: chal.user.name,
            displayName: chal.user.displayName,
          },
          pubKeyCredParams: [{ type: "public-key", alg: -7 }],
          authenticatorSelection: { userVerification: "preferred", residentKey: "preferred" },
          timeout: 60000,
        },
      });
      const spki = cred.response.getPublicKey?.();
      if (!spki) {
        throw new Error("Browser did not expose SPKI public key for passkey.");
      }
      await registerOwnerPasskey({
        credential_id: cred.id,
        client_data_b64: bytesToB64(cred.response.clientDataJSON),
        public_key_spki_b64: bytesToB64(spki),
        label: label || "Owner Device",
      });
    });
    state.securityMessage = t("sec_passkey_saved");
    await loadSecurityWorkspace();
    return true;
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return false;
    state.securityError =
      err instanceof ApiError ? t(err.messageKey) : err?.message || t("server_unreachable");
    notify();
    return false;
  }
}

export async function deletePasskeyAction(passkeyId) {
  state.securityError = "";
  try {
    await runWithOwnerStepUp("delete_passkey", () => deleteOwnerPasskey(passkeyId));
    await loadSecurityWorkspace();
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return;
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
  }
}

export async function createStaffAction(payload) {
  state.securityError = "";
  state.securityMessage = "";
  try {
    await runWithOwnerStepUp("create_staff", () => createStaffAccount(payload));
    state.securityMessage = t("sec_staff_created");
    await loadSecurityWorkspace();
    return true;
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return false;
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
    return false;
  }
}

export async function updateStaffAction(userId, patch) {
  state.securityError = "";
  try {
    await runWithOwnerStepUp("update_staff", () => updateStaffAccount(userId, patch));
    await loadSecurityWorkspace();
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return;
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
  }
}

export async function decideApprovalAction(module, recordId, decision, reason = null) {
  state.securityError = "";
  try {
    await runWithOwnerStepUp("decide_approval", () =>
      decidePendingApproval(module, recordId, decision, reason)
    );
    await Promise.all([refreshLedgerData(), loadSecurityWorkspace()]);
    return true;
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return false;
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
    return false;
  }
}

export async function enrolVoiceIdAction(samples, consentAccepted) {
  state.securityError = "";
  state.securityMessage = "";
  try {
    const res = await runWithOwnerStepUp("enrol_voice_id", () =>
      enrolVoiceId(samples, consentAccepted)
    );
    if (res?.security) state.securitySummary = res.security;
    state.securityMessage = t("sec_voice_enrolled_ok");
    await loadSecurityWorkspace();
    return true;
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return false;
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
    return false;
  }
}

export async function deleteVoiceIdAction() {
  state.securityError = "";
  try {
    const res = await runWithOwnerStepUp("delete_voice_id", () => deleteVoiceId());
    if (res?.security) state.securitySummary = res.security;
    state.securityMessage = t("sec_voice_deleted_ok");
    await loadSecurityWorkspace();
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return;
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
  }
}

export async function setAuditModuleFilterAction(module) {
  state.auditModuleFilter = module || "all";
  await loadSecurityWorkspace();
}

export async function verifyAuditChainAction() {
  state.securityError = "";
  try {
    state.auditVerification = await verifyAuditChain();
    notify();
  } catch (err) {
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
  }
}

export async function createAuditCheckpointAction() {
  state.securityError = "";
  try {
    await runWithOwnerStepUp("create_checkpoint", () => createAuditCheckpoint());
    state.auditVerification = await verifyAuditChain();
    state.securityMessage = t("sec_checkpoint_saved");
    await loadSecurityWorkspace();
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return;
    state.securityError = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
  }
}

export async function markNotificationReadAction(notificationId) {
  try {
    await runWithOwnerStepUp("mark_notification_read", () =>
      markSecurityNotificationRead(notificationId)
    );
    await loadSecurityWorkspace();
  } catch {
    // Ignore
  }
}

export async function correctEntryAction(entryId, { amount, type = null, item_note = null, reason }) {
  try {
    const reqId = generateClientRequestId();
    const res = await runWithOwnerStepUp("correct_entry", () =>
      correctEntry(entryId, {
        amount: Number(amount),
        type,
        item_note,
        reason,
        client_request_id: reqId,
        source: "manual",
      })
    );
    await refreshLedgerData();
    return res;
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return null;
    state.errorMessage = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
    return null;
  }
}

export async function voidEntryWithReasonAction(entryId, reason = null) {
  try {
    const res = await runWithOwnerStepUp("void_entry", () => voidEntry(entryId, reason));
    await refreshLedgerData();
    return res;
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return null;
    state.errorMessage = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
    return null;
  }
}

export async function approveDeliveryAction(deliveryId, notes = null) {
  try {
    const res = await runWithOwnerStepUp("approve_delivery", () =>
      approveDeliveryDiscrepancy(deliveryId, notes)
    );
    if (res?.delivery) state.activeDeliveryDetail = res.delivery;
    await refreshLedgerData();
    return res?.delivery || null;
  } catch (err) {
    if (err instanceof ApiError && err.code === "step_up_cancelled") return null;
    state.errorMessage = err instanceof ApiError ? t(err.messageKey) : t("server_unreachable");
    notify();
    return null;
  }
}

export async function setPromiseFilter(statusFilter) {
  state.promiseFilter = statusFilter;
  notify();
  try {
    state.promisesData = await fetchPromises({ status: statusFilter });
    notify();
  } catch (err) {
    console.error("Failed to filter promises:", err);
  }
}

export async function setInventoryFilter(lowStockOnly) {
  state.inventoryLowStockOnly = Boolean(lowStockOnly);
  notify();
  try {
    state.inventoryData = await fetchInventory({ lowStockOnly: state.inventoryLowStockOnly });
    notify();
  } catch (err) {
    console.error("Failed to filter inventory:", err);
  }
}

export async function openPromiseDetail(commitmentId) {
  if (commitmentId == null) {
    state.activePromiseDetail = null;
    notify();
    return;
  }
  try {
    const res = await fetchPromiseDetail(commitmentId);
    state.activePromiseDetail = res?.commitment || null;
    state.activeSection = "promises";
    state.mobileTab = "khata";
    notify();
  } catch (err) {
    console.error("Failed to load promise detail:", err);
  }
}

export async function createManualEntryAction({ customer_id = null, customer_name, type, amount, item_note = null }) {
  const cleanName = String(customer_name || "").trim();
  const parsedAmt = parseInt(amount, 10);
  if (!cleanName && !customer_id) {
    state.errorMessage = t("invalid_name");
    notify();
    return false;
  }
  if (!Number.isFinite(parsedAmt) || parsedAmt < 1 || parsedAmt > 10_000_000) {
    state.errorMessage = t("invalid_amount");
    notify();
    return false;
  }
  const cleanType = type === "payment" ? "payment" : "credit";
  const matchedCust =
    customer_id != null
      ? state.customers.find((c) => Number(c.id) === Number(customer_id))
      : state.customers.find(
          (c) => String(c.display_name || "").trim().toLowerCase() === cleanName.toLowerCase()
        );
  const reqId = generateClientRequestId();
  const payload = {
    customer_id: matchedCust ? matchedCust.id : customer_id,
    customer_name: matchedCust ? matchedCust.display_name : cleanName,
    type: cleanType,
    amount: parsedAmt,
    language: state.language,
    item_note: item_note ? String(item_note).trim() : null,
    client_request_id: reqId,
    source: "manual",
    voice_attribution: "voice_id_unavailable",
    expected_customer_balance:
      matchedCust && typeof matchedCust.balance === "number" ? matchedCust.balance : null,
  };
  if (!state.isOnline && state.authShop?.id) {
    const queued = await enqueueOfflineOp({
      operation_type: "create_entry",
      module: "khata",
      payload,
      summary: `${payload.customer_name} · ₹${parsedAmt} (${cleanType})`,
      client_request_id: reqId,
    });
    if (queued.ok) {
      state.voiceNoticeKey = "offline_saved_on_device";
      state.statusMessage = t("offline_saved_on_device");
      notify();
    }
    return queued.ok;
  }
  try {
    await createEntry(payload);
    await refreshLedgerData();
    return true;
  } catch (err) {
    if (isOfflineNetworkErr(err) && state.authShop?.id) {
      const queued = await enqueueOfflineOp({
        operation_type: "create_entry",
        module: "khata",
        payload,
        summary: `${payload.customer_name} · ₹${parsedAmt} (${cleanType})`,
        client_request_id: reqId,
      });
      if (queued.ok) {
        state.voiceNoticeKey = "offline_saved_on_device";
        state.statusMessage = t("offline_saved_on_device");
        notify();
      }
      return queued.ok;
    }
    state.errorMessage =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? t(err.messageKey)
        : t("err_save_failed");
    notify();
    return false;
  }
}

export async function fulfilPromiseAction(commitmentId, payload) {
  const reqId = generateClientRequestId();
  const existingItem =
    (state.promisesData?.commitments || []).find((c) => Number(c.id) === Number(commitmentId)) ||
    (state.activePromiseDetail?.id === commitmentId ? state.activePromiseDetail : null);
  const fullPayload = {
    ...payload,
    client_request_id: reqId,
    expected_updated_at: existingItem?.updated_at || null,
  };
  const queueOfflineFulfil = async () => {
    const queued = await enqueueOfflineOp({
      operation_type: "fulfil_promise",
      module: "promises",
      payload: { commitment_id: commitmentId, body: fullPayload },
      summary: `${existingItem?.party_name || `#${commitmentId}`} · ${payload.mark_fulfilled ? t("status_fulfilled") : t("status_partially_fulfilled")}`,
      client_request_id: reqId,
    });
    if (queued.ok) {
      state.voiceNoticeKey = "offline_saved_on_device";
      state.statusMessage = t("offline_saved_on_device");
      notify();
    }
  };
  if (!state.isOnline && state.authShop?.id) {
    await queueOfflineFulfil();
    return;
  }
  try {
    const res = await fulfilPromise(commitmentId, fullPayload);
    if (res?.commitment) {
      state.activePromiseDetail = res.commitment;
    }
    await refreshLedgerData();
  } catch (err) {
    if (isOfflineNetworkErr(err) && state.authShop?.id) {
      await queueOfflineFulfil();
      return;
    }
    state.errorMessage =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? t(err.messageKey)
        : t("err_update_commitment");
    notify();
  }
}

export async function createManualPromiseAction(payload) {
  if (!payload?.party_name || !String(payload.party_name).trim() || !payload?.description || !String(payload.description).trim()) {
    state.errorMessage = t("err_enter_party");
    notify();
    return;
  }
  const reqId = generateClientRequestId();
  const fullPayload = {
    ...payload,
    client_request_id: reqId,
  };
  const queueOfflinePromise = async () => {
    const queued = await enqueueOfflineOp({
      operation_type: "create_promise",
      module: "promises",
      payload: fullPayload,
      summary: `${fullPayload.party_name} · ${fullPayload.description}`,
      client_request_id: reqId,
    });
    if (queued.ok) {
      state.voiceNoticeKey = "offline_saved_on_device";
      state.statusMessage = t("offline_saved_on_device");
      notify();
    }
  };
  if (!state.isOnline && state.authShop?.id) {
    await queueOfflinePromise();
    return;
  }
  try {
    await createPromise(fullPayload);
    await refreshLedgerData();
  } catch (err) {
    if (isOfflineNetworkErr(err) && state.authShop?.id) {
      await queueOfflinePromise();
      return;
    }
    state.errorMessage =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? t(err.messageKey)
        : t("err_save_commitment");
    notify();
  }
}

export async function setLostSalesPeriod(period, startDate = "", endDate = "") {
  state.lostSalesPeriod = period;
  notify();
  try {
    state.lostSalesData = await fetchLostSales({
      period,
      start_date: startDate,
      end_date: endDate,
    });
    notify();
  } catch (err) {
    console.error("Failed to load lost sales:", err);
  }
}

export async function createManualLostSaleAction(payload) {
  if (!payload?.product_name || !String(payload.product_name).trim()) {
    state.errorMessage = t("err_enter_product");
    notify();
    return;
  }
  const reqId = generateClientRequestId();
  const fullPayload = {
    ...payload,
    client_request_id: reqId,
  };
  const queueOfflineLost = async () => {
    const queued = await enqueueOfflineOp({
      operation_type: "create_lost_sale",
      module: "lost_sales",
      payload: fullPayload,
      summary: `${fullPayload.product_name} (${fullPayload.customer_count || 1})`,
      client_request_id: reqId,
    });
    if (queued.ok) {
      state.voiceNoticeKey = "offline_saved_on_device";
      state.statusMessage = t("offline_saved_on_device");
      notify();
    }
  };
  if (!state.isOnline && state.authShop?.id) {
    await queueOfflineLost();
    return;
  }
  try {
    await createLostSale(fullPayload);
    await refreshLedgerData();
  } catch (err) {
    if (isOfflineNetworkErr(err) && state.authShop?.id) {
      await queueOfflineLost();
      return;
    }
    state.errorMessage =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? t(err.messageKey)
        : t("err_record_lost_sale");
    notify();
  }
}

export async function updateLostSaleReasonAction(eventId, reason) {
  try {
    await updateLostSaleReason(eventId, reason);
    await refreshLedgerData();
  } catch (err) {
    state.errorMessage =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? t(err.messageKey)
        : t("err_update_reason");
    notify();
  }
}

export async function openDeliveryDetail(deliveryId) {
  if (deliveryId == null) {
    state.activeDeliveryDetail = null;
    notify();
    return;
  }
  try {
    const res = await fetchDeliveryDetail(deliveryId);
    state.activeDeliveryDetail = res?.delivery || null;
    state.activeSection = "deliveries";
    state.mobileTab = "khata";
    notify();
  } catch (err) {
    console.error("Failed to load delivery detail:", err);
  }
}

export async function createManualDeliveryAction(payload) {
  if (!payload?.supplier_name || !String(payload.supplier_name).trim() || !Array.isArray(payload.items) || payload.items.length === 0) {
    state.errorMessage = t("err_enter_supplier");
    notify();
    return null;
  }
  const reqId = generateClientRequestId();
  const fullPayload = {
    ...payload,
    client_request_id: reqId,
  };
  const queueOfflineDelivery = async () => {
    const queued = await enqueueOfflineOp({
      operation_type: "create_delivery",
      module: "deliveries",
      payload: fullPayload,
      summary: `${fullPayload.supplier_name} · ${fullPayload.items[0]?.product_name || ""}`,
      client_request_id: reqId,
    });
    if (queued.ok) {
      state.voiceNoticeKey = "offline_saved_on_device";
      state.statusMessage = t("offline_saved_on_device");
      notify();
    }
    return null;
  };
  if (!state.isOnline && state.authShop?.id) {
    return queueOfflineDelivery();
  }
  try {
    const res = await createDelivery(fullPayload);
    if (res?.delivery) {
      state.activeDeliveryDetail = res.delivery;
    }
    await refreshLedgerData();
    return res?.delivery || null;
  } catch (err) {
    if (isOfflineNetworkErr(err) && state.authShop?.id) {
      return queueOfflineDelivery();
    }
    state.errorMessage =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? t(err.messageKey)
        : t("err_save_delivery");
    notify();
    return null;
  }
}

export async function createCommitmentsFromDeliveryAction(deliveryId, itemIds = null) {
  try {
    const res = await createCommitmentsFromDelivery(deliveryId, {
      item_ids: itemIds,
      due_condition: "next delivery",
    });
    await refreshLedgerData();
    return res?.commitments || [];
  } catch (err) {
    state.errorMessage =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? t(err.messageKey)
        : t("err_create_commitments");
    notify();
    return [];
  }
}

function enterBusinessDraft(res) {
  const data = res.module_data || {};
  state.parchi = null;
  state.pending = null;
  state.answer = null;
  state.chooseContext = null;
  state.errorMessage = "";
  state.phase = STATES.CONFIRMING;
  state.expecting = "confirm";

  let spoken = "";
  if (res.intent === "ADD_PROMISE") {
    state.businessDraft = {
      kind: "ADD_PROMISE",
      clientRequestId: generateClientRequestId(),
      party_name: data.party_name || "",
      party_kind: data.party_kind || "supplier",
      commitment_type: data.commitment_type || "product_delivery",
      description: data.description || state.finalText || "",
      item_name: data.item_name || "",
      quantity: data.quantity ?? "",
      unit: data.unit || "",
      amount: data.amount ?? "",
      due_date: data.due_date || "",
      due_condition: data.due_condition || "",
      original_transcript: data.original_transcript || state.finalText || "",
    };
    spoken = data.party_name
      ? t("spoken_promise_confirm", {
          party: data.party_name,
          description: data.description,
        })
      : t("spoken_promise_need_party");
  } else if (res.intent === "UPDATE_PROMISE") {
    const matches = res.result?.matches || [];
    state.businessDraft = {
      kind: "UPDATE_PROMISE",
      matches,
      selectedId: matches.length === 1 ? matches[0].id : null,
      fulfilled_quantity_delta: data.fulfilled_quantity_delta ?? "",
      mark_fulfilled: Boolean(data.mark_fulfilled),
      transcript: data.original_transcript || state.finalText || "",
    };
    if (matches.length === 0) {
      spoken = t("spoken_promise_update_none");
    } else if (matches.length > 1) {
      spoken = t("spoken_promise_update_multi", {
        count: formatNumber(matches.length),
      });
    } else {
      spoken = t("spoken_promise_update_one", {
        party: matches[0].party_name,
        description: matches[0].description,
      });
    }
  } else if (res.intent === "ADD_LOST_SALE") {
    state.businessDraft = {
      kind: "ADD_LOST_SALE",
      clientRequestId: generateClientRequestId(),
      product_name: data.product_name || "",
      customer_count: data.customer_count ?? 1,
      requested_quantity: data.requested_quantity ?? "",
      unit: data.unit || "",
      reason: data.reason || "out_of_stock",
      notes: "",
      original_transcript: data.original_transcript || state.finalText || "",
    };
    const countLabel = formatNumber(state.businessDraft.customer_count || 1);
    spoken = data.product_name
      ? t("spoken_lost_sale_confirm", {
          customers: countLabel,
          product: data.product_name,
        })
      : t("spoken_lost_sale_need_product");
  } else if (res.intent === "AUDIT_DELIVERY") {
    state.businessDraft = {
      kind: "AUDIT_DELIVERY",
      clientRequestId: generateClientRequestId(),
      supplier_name: data.supplier_name || "",
      delivery_reference: "",
      items: (data.items || []).map((it) => ({ ...it })),
      original_transcript: data.original_transcript || state.finalText || "",
    };
    const missingTotal = (data.items || []).filter((i) => i.missing_quantity > 0).length;
    const dmgTotal = (data.items || []).filter((i) => i.damaged_quantity > 0).length;
    spoken = data.supplier_name
      ? t("spoken_delivery_confirm", {
          supplier: data.supplier_name,
          missing: formatNumber(missingTotal),
          damaged: formatNumber(dmgTotal),
        })
      : t("spoken_delivery_need_supplier");
  } else if (res.intent === "INVENTORY_CREATE") {
    const label = [data.brand, data.product_name, data.variant].filter(Boolean).join(" ").trim();
    const qtyNum = Number(data.initial_quantity || 0);
    const unit = data.base_unit || "packet";
    state.businessDraft = {
      kind: "INVENTORY_CREATE",
      clientRequestId: generateClientRequestId(),
      product_name: data.product_name || "",
      brand: data.brand || null,
      variant: data.variant || null,
      package_size: data.package_size || null,
      base_unit: unit,
      initial_quantity: qtyNum,
      parchi_summary: data.parchi_summary || "",
      original_transcript: data.original_transcript || state.finalText || "",
    };
    spoken = t("spoken_inv_create_confirm", {
      item: label || data.product_name,
      qty: formatNumber(qtyNum),
      unit,
    });
  } else if (res.intent === "INVENTORY_RECEIVE" || res.intent === "INVENTORY_SELL") {
    if (data.item_status === "none") {
      state.businessDraft = null;
      state.phase = STATES.UNKNOWN;
      state.expecting = "command";
      const missingMsg = t("err_inv_not_found");
      state.statusMessage = missingMsg;
      state.errorMessage = missingMsg;
      notify();
      speakAndContinueSession(missingMsg, "command");
      return;
    }
    const matchedLabel = data.matched_item
      ? [data.matched_item.brand, data.matched_item.product_name, data.matched_item.variant]
          .filter(Boolean)
          .join(" ")
      : data.item_query || "";
    const qtyNum = Number(data.quantity || 0);
    const unit = data.unit || data.base_unit || "packet";
    state.businessDraft = {
      kind: res.intent,
      clientRequestId: generateClientRequestId(),
      item_query: data.item_query || "",
      item_status: data.item_status || "exact",
      item_id: data.item_id ?? null,
      matched_item: data.matched_item || null,
      candidates: Array.isArray(data.candidates) ? data.candidates : [],
      quantity: qtyNum,
      unit,
      conversion_factor: data.conversion_factor ?? "",
      needs_conversion: Boolean(data.needs_conversion),
      requested_unit: data.requested_unit || unit,
      base_unit: data.base_unit || data.matched_item?.base_unit || unit,
      projected_quantity: data.projected_quantity ?? null,
      original_transcript: data.original_transcript || state.finalText || "",
    };
    if (state.businessDraft.item_status === "ambiguous") {
      spoken = t("inv_disambiguate");
    } else if (state.businessDraft.needs_conversion) {
      spoken = t("inv_need_conversion", {
        base_unit: state.businessDraft.base_unit,
        unit: state.businessDraft.requested_unit,
      });
    } else {
      spoken = t(
        res.intent === "INVENTORY_RECEIVE"
          ? "spoken_inv_receive_confirm"
          : "spoken_inv_sell_confirm",
        {
          qty: formatNumber(qtyNum),
          unit,
          item: matchedLabel,
        }
      );
    }
  }

  state.statusMessage = spoken;
  notify();
  openAttentionWindow({ startCountdown: true, questionPending: true });
  speakAndContinueSession(spoken, "confirm");
}

export function updateBusinessDraft(patch) {
  if (!state.businessDraft) return;
  state.businessDraft = { ...state.businessDraft, ...patch };
  notify();
}

export function cancelBusinessDraft() {
  unlockAudioPlayback();
  state.businessDraft = null;
  state.phase = STATES.IDLE;
  state.expecting = "command";
  const spoken = t("cancelled_spoken");
  state.statusMessage = spoken;
  state.errorMessage = "";
  notify();
  speakAndContinueSession(spoken, "command");
}

export async function confirmBusinessDraft() {
  unlockAudioPlayback();
  const draft = state.businessDraft;
  if (!draft || state.phase === STATES.SAVING) return;

  state.phase = STATES.SAVING;
  state.errorMessage = "";
  state.statusMessage = t("seal_busy");
  notify();

  try {
    let spoken = t("saved_spoken");
    if (draft.kind === "ADD_PROMISE") {
      if (!draft.party_name || !draft.party_name.trim()) {
        state.phase = STATES.CONFIRMING;
        state.errorMessage = t("err_enter_party");
        notify();
        return;
      }
      await createPromise({
        party_name: draft.party_name.trim(),
        party_kind: draft.party_kind || "supplier",
        commitment_type: draft.commitment_type || "product_delivery",
        description: (draft.description || draft.original_transcript || t("parchi_confirm_promise")).trim(),
        item_name: draft.item_name ? draft.item_name.trim() : null,
        quantity: draft.quantity !== "" && draft.quantity != null ? Number(draft.quantity) : null,
        unit: draft.unit ? draft.unit.trim() : null,
        amount: draft.amount !== "" && draft.amount != null ? parseInt(draft.amount, 10) : null,
        due_date: draft.due_date || null,
        due_condition: draft.due_condition || null,
        original_transcript: draft.original_transcript || null,
        client_request_id: draft.clientRequestId,
        source: draft.source || state.lastInputSource || "voice",
        voice_attribution: draft.voice_attribution || state.lastVoiceAttribution || "voice_id_unavailable",
      });
      state.activeSection = "promises";
      spoken = t("spoken_promise_saved", { party: draft.party_name });
    } else if (draft.kind === "UPDATE_PROMISE") {
      if (!draft.selectedId) {
        state.phase = STATES.CONFIRMING;
        state.errorMessage = t("err_select_commitment");
        notify();
        return;
      }
      await fulfilPromise(draft.selectedId, {
        fulfilled_quantity_delta:
          draft.fulfilled_quantity_delta !== "" && draft.fulfilled_quantity_delta != null
            ? Number(draft.fulfilled_quantity_delta)
            : null,
        mark_fulfilled: Boolean(draft.mark_fulfilled),
        transcript: draft.transcript || null,
        source: draft.source || state.lastInputSource || "voice",
        voice_attribution: draft.voice_attribution || state.lastVoiceAttribution || "voice_id_unavailable",
      });
      state.activeSection = "promises";
      spoken = t("spoken_promise_updated");
    } else if (draft.kind === "ADD_LOST_SALE") {
      if (!draft.product_name || !draft.product_name.trim()) {
        state.phase = STATES.CONFIRMING;
        state.errorMessage = t("err_enter_product");
        notify();
        return;
      }
      await createLostSale({
        product_name: draft.product_name.trim(),
        customer_count:
          draft.customer_count !== "" && draft.customer_count != null
            ? parseInt(draft.customer_count, 10)
            : null,
        requested_quantity:
          draft.requested_quantity !== "" && draft.requested_quantity != null
            ? Number(draft.requested_quantity)
            : null,
        unit: draft.unit ? draft.unit.trim() : null,
        reason: draft.reason || "out_of_stock",
        notes: draft.notes || null,
        original_transcript: draft.original_transcript || null,
        client_request_id: draft.clientRequestId,
        source: draft.source || state.lastInputSource || "voice",
        voice_attribution: draft.voice_attribution || state.lastVoiceAttribution || "voice_id_unavailable",
      });
      state.activeSection = "lost_sales";
      spoken = t("spoken_lost_sale_saved", { product: draft.product_name });
    } else if (draft.kind === "AUDIT_DELIVERY") {
      if (!draft.supplier_name || !draft.supplier_name.trim()) {
        state.phase = STATES.CONFIRMING;
        state.errorMessage = t("err_enter_supplier");
        notify();
        return;
      }
      const res = await createDelivery({
        supplier_name: draft.supplier_name.trim(),
        delivery_reference: draft.delivery_reference || null,
        items: draft.items,
        original_transcript: draft.original_transcript || null,
        client_request_id: draft.clientRequestId,
        source: draft.source || state.lastInputSource || "voice",
        voice_attribution: draft.voice_attribution || state.lastVoiceAttribution || "voice_id_unavailable",
      });
      const savedDelivery = res?.delivery;
      state.activeSection = "deliveries";
      if (savedDelivery && savedDelivery.has_discrepancy) {
        state.activeDeliveryDetail = savedDelivery;
        await refreshLedgerData();
        state.businessDraft = {
          kind: "DELIVERY_PROMISE_OFFER",
          deliveryId: savedDelivery.id,
          supplierName: savedDelivery.supplier_name,
          missingCount: savedDelivery.missing_item_count,
          damagedCount: savedDelivery.damaged_item_count,
        };
        state.phase = STATES.CONFIRMING;
        state.expecting = "confirm";
        const offerSpoken = t("spoken_delivery_offer", {
          supplier: savedDelivery.supplier_name,
        });
        state.statusMessage = offerSpoken;
        notify();
        speakAndContinueSession(offerSpoken, "confirm");
        return;
      }
      spoken = t("spoken_delivery_saved");
    } else if (draft.kind === "DELIVERY_PROMISE_OFFER") {
      const created = await createCommitmentsFromDeliveryAction(draft.deliveryId);
      state.activeSection = "promises";
      spoken = t("spoken_delivery_commitments_added", {
        count: formatNumber(created.length),
        supplier: draft.supplierName,
      });
    } else if (draft.kind === "INVENTORY_CREATE") {
      await createInventoryItem({
        product_name: draft.product_name,
        brand: draft.brand || null,
        variant: draft.variant || null,
        package_size: draft.package_size || null,
        base_unit: draft.base_unit || "packet",
        initial_quantity: Number(draft.initial_quantity || 0),
        original_transcript: draft.original_transcript || null,
        client_request_id: draft.clientRequestId,
        source: draft.source || state.lastInputSource || "voice",
      });
      state.activeSection = "inventory";
      const label = [draft.brand, draft.product_name].filter(Boolean).join(" ").trim();
      spoken = t("spoken_inv_saved", { item: label || draft.product_name });
    } else if (draft.kind === "INVENTORY_RECEIVE" || draft.kind === "INVENTORY_SELL") {
      if (!draft.item_id) {
        state.phase = STATES.CONFIRMING;
        state.errorMessage = t("inv_disambiguate");
        notify();
        return;
      }
      if (draft.needs_conversion && (!draft.conversion_factor || Number(draft.conversion_factor) <= 0)) {
        state.phase = STATES.CONFIRMING;
        state.errorMessage = t("err_inv_conversion");
        notify();
        return;
      }
      await createStockMovement({
        item_id: Number(draft.item_id),
        movement_type: draft.kind === "INVENTORY_RECEIVE" ? "stock_received" : "stock_sold",
        quantity: Number(draft.quantity || 0),
        unit: draft.unit || draft.base_unit,
        conversion_factor:
          draft.conversion_factor !== "" && draft.conversion_factor != null
            ? Number(draft.conversion_factor)
            : null,
        original_transcript: draft.original_transcript || null,
        client_request_id: draft.clientRequestId,
        source: draft.source || state.lastInputSource || "voice",
      });
      state.activeSection = "inventory";
      const label = draft.matched_item
        ? [draft.matched_item.brand, draft.matched_item.product_name].filter(Boolean).join(" ")
        : draft.item_query;
      spoken = t("spoken_inv_saved", { item: label });
    }

    state.businessDraft = null;
    if (state.activeReviewQueueId && state.authShop?.id) {
      await completeQueuedConfirmation(state.authShop.id, state.activeReviewQueueId);
      state.activeReviewQueueId = null;
      await refreshLocalSyncView();
    }
    state.phase = STATES.SAVED;
    state.expecting = "command";
    state.statusMessage = spoken;
    state.answer = { kind: "business_saved", spoken };
    await refreshLedgerData();
    notify();
    speakAndContinueSession(spoken, "command", {
      onAfterSpeech: () => {
        if (state.phase === STATES.SAVED) {
          state.phase = STATES.IDLE;
        }
      },
    });
  } catch (err) {
    if (isOfflineNetworkErr(err) && state.authShop?.id && draft.kind !== "DELIVERY_PROMISE_OFFER") {
      let opType = "";
      let opMod = "promises";
      let opPayload = null;
      let opSummary = "";
      const cid = draft.clientRequestId || generateClientRequestId();
      if (draft.kind === "ADD_PROMISE") {
        opType = "create_promise";
        opMod = "promises";
        opSummary = `${draft.party_name} · ${draft.description || ""}`;
        opPayload = {
          party_name: draft.party_name.trim(),
          party_kind: draft.party_kind || "supplier",
          commitment_type: draft.commitment_type || "product_delivery",
          description: (draft.description || draft.original_transcript || t("parchi_confirm_promise")).trim(),
          item_name: draft.item_name ? draft.item_name.trim() : null,
          quantity: draft.quantity !== "" && draft.quantity != null ? Number(draft.quantity) : null,
          unit: draft.unit ? draft.unit.trim() : null,
          amount: draft.amount !== "" && draft.amount != null ? parseInt(draft.amount, 10) : null,
          due_date: draft.due_date || null,
          due_condition: draft.due_condition || null,
          original_transcript: draft.original_transcript || null,
          source: draft.source || state.lastInputSource || "voice",
          voice_attribution: draft.voice_attribution || state.lastVoiceAttribution || "voice_id_unavailable",
        };
      } else if (draft.kind === "UPDATE_PROMISE") {
        const matched = (draft.matches || []).find((m) => Number(m.id) === Number(draft.selectedId));
        opType = "fulfil_promise";
        opMod = "promises";
        opSummary = matched ? `${matched.party_name} · ${matched.description}` : `#${draft.selectedId}`;
        opPayload = {
          commitment_id: draft.selectedId,
          body: {
            fulfilled_quantity_delta:
              draft.fulfilled_quantity_delta !== "" && draft.fulfilled_quantity_delta != null
                ? Number(draft.fulfilled_quantity_delta)
                : null,
            mark_fulfilled: Boolean(draft.mark_fulfilled),
            transcript: draft.transcript || null,
            expected_updated_at: matched?.updated_at || null,
            source: draft.source || state.lastInputSource || "voice",
            voice_attribution: draft.voice_attribution || state.lastVoiceAttribution || "voice_id_unavailable",
          },
        };
      } else if (draft.kind === "ADD_LOST_SALE") {
        opType = "create_lost_sale";
        opMod = "lost_sales";
        opSummary = `${draft.product_name} (${draft.customer_count || 1})`;
        opPayload = {
          product_name: draft.product_name.trim(),
          customer_count:
            draft.customer_count !== "" && draft.customer_count != null
              ? parseInt(draft.customer_count, 10)
              : null,
          requested_quantity:
            draft.requested_quantity !== "" && draft.requested_quantity != null
              ? Number(draft.requested_quantity)
              : null,
          unit: draft.unit ? draft.unit.trim() : null,
          reason: draft.reason || "out_of_stock",
          notes: draft.notes || null,
          original_transcript: draft.original_transcript || null,
          source: draft.source || state.lastInputSource || "voice",
          voice_attribution: draft.voice_attribution || state.lastVoiceAttribution || "voice_id_unavailable",
        };
      } else if (draft.kind === "AUDIT_DELIVERY") {
        opType = "create_delivery";
        opMod = "deliveries";
        opSummary = `${draft.supplier_name} (${(draft.items || []).length})`;
        opPayload = {
          supplier_name: draft.supplier_name.trim(),
          delivery_reference: draft.delivery_reference || null,
          items: draft.items,
          original_transcript: draft.original_transcript || null,
          source: draft.source || state.lastInputSource || "voice",
          voice_attribution: draft.voice_attribution || state.lastVoiceAttribution || "voice_id_unavailable",
        };
      }
      if (opType) {
        const queued = await enqueueOfflineOp({
          operation_type: opType,
          module: opMod,
          payload: opPayload,
          summary: opSummary,
          client_request_id: cid,
        });
        if (queued.ok) {
          if (state.activeReviewQueueId) {
            await completeQueuedConfirmation(state.authShop.id, state.activeReviewQueueId);
            state.activeReviewQueueId = null;
            await refreshLocalSyncView();
          }
          state.businessDraft = null;
          state.phase = STATES.IDLE;
          state.expecting = "command";
          state.voiceNoticeKey = "offline_saved_on_device";
          state.statusMessage = t("offline_saved_on_device");
          notify();
          return;
        }
      }
    }
    state.phase = STATES.CONFIRMING;
    state.errorMessage =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? t(err.messageKey)
        : t("err_save_failed");
    notify();
  }
}

function handleBusinessQueryAnswer(res) {
  state.parchi = null;
  state.pending = null;
  state.businessDraft = null;
  state.chooseContext = null;
  state.phase = STATES.ANSWERING;
  state.expecting = "command";

  let spoken = "";
  const data = res.result || {};

  if (res.intent === "QUERY_PROMISES") {
    const items = data.commitments || [];
    const party = data.party_name;
    if (items.length === 0) {
      spoken = party
        ? t("spoken_query_promises_none_party", { party })
        : t("spoken_query_promises_none");
    } else {
      const top = items.slice(0, 3).map((c) => `${c.party_name}: ${c.description}`).join(". ");
      spoken = party
        ? t("spoken_query_promises_found_party", {
            party,
            count: formatNumber(items.length),
            items: top,
          })
        : t("spoken_query_promises_found", {
            count: formatNumber(items.length),
            items: top,
          });
    }
    state.activeSection = "promises";
  } else if (res.intent === "QUERY_LOST_SALES") {
    const prods = data.products || [];
    if (prods.length === 0) {
      spoken = t("spoken_query_lost_sales_none");
    } else {
      const top = prods
        .slice(0, 3)
        .map((p) => `${p.product_name} (${t("count_customers", { count: formatNumber(p.customers) })})`)
        .join(", ");
      spoken = t("spoken_query_lost_sales_found", { items: top });
    }
    state.activeSection = "lost_sales";
  } else if (res.intent === "QUERY_DELIVERIES") {
    const dels = data.deliveries || [];
    if (dels.length === 0) {
      spoken = t("spoken_query_deliveries_none");
    } else {
      const last = dels[0];
      const issues = (last.items || []).filter(
        (i) => i.missing_quantity > 0 || i.damaged_quantity > 0
      );
      if (issues.length === 0) {
        spoken = t("spoken_query_deliveries_ok", {
          supplier: last.supplier_name,
          date: formatIsoDate(last.delivery_date),
        });
      } else {
        const desc = issues
          .map((i) => {
            const parts = [];
            if (i.missing_quantity > 0) {
              parts.push(t("count_missing", { count: formatNumber(i.missing_quantity) }));
            }
            if (i.damaged_quantity > 0) {
              parts.push(t("count_damaged", { count: formatNumber(i.damaged_quantity) }));
            }
            return `${i.product_name}: ${parts.join(", ")}`;
          })
          .join("; ");
        spoken = t("spoken_query_deliveries_issues", {
          supplier: last.supplier_name,
          issues: desc,
        });
      }
    }
    state.activeSection = "deliveries";
  } else if (res.intent === "QUERY_ATTENTION") {
    const att = data.attention || [];
    if (att.length === 0) {
      spoken = t("spoken_query_attention_none");
    } else {
      const top = att.slice(0, 3).map((a) => `${a.title} (${a.subtitle})`).join(". ");
      spoken = t("spoken_query_attention_found", { items: top });
    }
    state.activeSection = "overview";
  } else if (res.intent === "INVENTORY_QUERY") {
    if (data.status === "exact" && data.item) {
      const label = [data.item.brand, data.item.product_name, data.item.variant]
        .filter(Boolean)
        .join(" ");
      spoken = t("spoken_inv_query_found", {
        item: label,
        qty: formatNumber(data.item.current_quantity),
        unit: data.item.unit,
      });
      state.activeSection = "inventory";
    } else if (data.status === "ambiguous") {
      spoken = t("inv_disambiguate");
      state.activeSection = "inventory";
    } else {
      spoken = t("spoken_inv_query_none", { item: data.item_query || "" });
    }
  } else if (res.intent === "INVENTORY_LOW_STOCK") {
    const lowItems = data.items || [];
    state.inventoryLowStockOnly = true;
    state.inventoryData = data;
    if (lowItems.length === 0) {
      spoken = t("spoken_inv_low_none");
    } else {
      const names = lowItems
        .slice(0, 3)
        .map((it) => `${[it.brand, it.product_name].filter(Boolean).join(" ")} (${formatNumber(it.current_quantity)} ${it.unit})`)
        .join(", ");
      spoken = t("spoken_inv_low_found", { items: names });
    }
    state.activeSection = "inventory";
  }

  state.answer = { kind: res.intent, spoken, data };
  state.statusMessage = spoken;
  notify();
  openAttentionWindow({ startCountdown: true });
  speakAndContinueSession(spoken, "command");
}

function clearAuthAndBusinessState(authErrorKey = "") {
  stopListening("auth-reset");
  cancelSpeech("auth-reset");
  state.authUser = null;
  state.authShop = null;
  state.securitySummary = null;
  state.staffAccounts = [];
  state.pendingApprovals = [];
  state.auditEvents = [];
  state.auditVerification = null;
  state.securityNotifications = [];
  state.stepUpPrompt = null;
  state.authErrorKey = authErrorKey;
  state.authError = authErrorKey ? t(authErrorKey) : "";
  state.authSubmitting = false;
  state.customers = [];
  state.totalBaaki = 0;
  state.todaySummary = { credit_total: 0, payment_total: 0, entries: 0 };
  state.activeCustomerId = null;
  state.activeCustomerLedger = null;
  state.overviewData = null;
  state.promisesData = { commitments: [], counts: {}, party_groups: [] };
  state.activePromiseDetail = null;
  state.lostSalesData = {
    total_events: 0,
    total_customers: 0,
    products: [],
    insights: [],
    events: [],
  };
  state.deliveriesData = { deliveries: [], total: 0, discrepancy_count: 0 };
  state.activeDeliveryDetail = null;
  state.businessDraft = null;
  state.parchi = null;
  state.pending = null;
  state.answer = null;
  state.phase = STATES.IDLE;
  state.expecting = "command";
  notify();
}

export function setAuthMode(mode) {
  if (mode !== "login" && mode !== "register") return;
  state.authMode = mode;
  state.authErrorKey = "";
  state.authError = "";
  notify();
}

export async function initAuth() {
  state.storageEstimate = await initOfflineStorage();
  try {
    const me = await fetchMe();
    state.authUser = me?.user || null;
    state.authShop = me?.shop || null;
    state.securitySummary = me?.security || null;
    state.offlineSessionMode = false;
    state.authErrorKey = "";
    state.authError = "";
    state.authReady = true;
    if (state.authUser && state.authShop) {
      await saveLocalAccountContext(state.authUser, state.authShop, state.securitySummary);
      await purgeExpiredAudio(state.authShop.id);
      await refreshLocalSyncView();
      triggerSyncNow({ reason: "startup" });
    }
    notify();
    return Boolean(state.authUser);
  } catch (err) {
    if (isOfflineNetworkErr(err)) {
      const cachedCtx = await loadLocalAccountContext();
      if (cachedCtx?.user && cachedCtx?.shop) {
        state.authUser = cachedCtx.user;
        state.authShop = cachedCtx.shop;
        state.securitySummary = cachedCtx.security || null;
        state.offlineSessionMode = true;
        state.authErrorKey = "";
        state.authError = "";
        state.authReady = true;
        const lockStatus = await getLocalLockStatus(cachedCtx.shop.id);
        state.localLockEnabled = lockStatus.enabled;
        state.localLocked = lockStatus.enabled && !lockStatus.unlocked;
        if (!state.localLocked) {
          const cached = await loadAllReferenceSlices(cachedCtx.shop.id).catch(() => null);
          applyCachedReferenceSlices(cached);
        }
        await refreshLocalSyncView();
        notify();
        return true;
      }
    }
    state.authUser = null;
    state.authShop = null;
    state.securitySummary = null;
    state.offlineSessionMode = false;
    state.authReady = true;
    notify();
    return false;
  }
}

export async function loginShopUser({ username, password }) {
  state.authSubmitting = true;
  state.authErrorKey = "";
  state.authError = "";
  notify();
  try {
    const res = await loginUser({ username, password });
    state.authUser = res.user;
    state.authShop = res.shop;
    state.offlineSessionMode = false;
    state.authReady = true;
    state.authSubmitting = false;
    await saveLocalAccountContext(res.user, res.shop, res.security || null);
    await refreshLocalSyncView();
    notify();
    await refreshLedgerData();
    triggerSyncNow({ reason: "login" });
    return true;
  } catch (err) {
    state.authSubmitting = false;
    const key =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? err.messageKey
        : "auth_invalid_credentials";
    state.authErrorKey = key;
    state.authError = t(key);
    notify();
    return false;
  }
}

export async function enterDemoShopUser() {
  unlockAudioPlayback();
  state.authSubmitting = true;
  state.authErrorKey = "";
  state.authError = "";
  notify();
  try {
    const res = await enterDemoUser();
    state.authUser = res.user;
    state.authShop = res.shop;
    state.offlineSessionMode = false;
    state.authReady = true;
    state.authSubmitting = false;
    await saveLocalAccountContext(res.user, res.shop, res.security || null);
    await refreshLocalSyncView();
    notify();
    await refreshLedgerData();
    triggerSyncNow({ reason: "login" });
    return true;
  } catch (err) {
    state.authSubmitting = false;
    const key =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? err.messageKey
        : "server_unreachable";
    state.authErrorKey = key;
    state.authError = t(key);
    notify();
    return false;
  }
}

export async function registerShopUser({ shop_name, username, password }) {
  state.authSubmitting = true;
  state.authErrorKey = "";
  state.authError = "";
  notify();
  try {
    const res = await registerUser({ shop_name, username, password });
    state.authUser = res.user;
    state.authShop = res.shop;
    state.offlineSessionMode = false;
    state.authReady = true;
    state.authSubmitting = false;
    await saveLocalAccountContext(res.user, res.shop, null);
    await refreshLocalSyncView();
    notify();
    await refreshLedgerData();
    return true;
  } catch (err) {
    state.authSubmitting = false;
    const key =
      err instanceof ApiError && err.messageKey !== "server_unreachable"
        ? err.messageKey
        : "auth_register_failed";
    state.authErrorKey = key;
    state.authError = t(key);
    notify();
    return false;
  }
}

export async function logoutShopUser() {
  const pendingCount = (state.syncQueue || []).filter((q) => q.status !== "synced").length;
  if (pendingCount > 0) {
    state.pendingLogoutSyncCount = pendingCount;
    state.showLogoutConfirm = true;
    notify();
    return;
  }
  await confirmLogoutAction({ clearLocalData: false });
}

export function cancelLogoutAction() {
  state.showLogoutConfirm = false;
  state.pendingLogoutSyncCount = 0;
  notify();
}

export async function confirmLogoutAction({ clearLocalData = false } = {}) {
  const shopId = state.authShop?.id;
  state.showLogoutConfirm = false;
  state.pendingLogoutSyncCount = 0;
  clearSyncBackoffTimer();
  try {
    await logoutUser();
  } catch {
    // Clear active session state regardless of network result
  }
  if (clearLocalData && shopId != null) {
    await wipeShopLocalData(shopId);
  }
  clearAllUnlockedShopKeys();
  state.syncQueue = [];
  state.offlineAudioItems = [];
  state.localLocked = false;
  state.showSyncDrawer = false;
  state.offlineSessionMode = false;
  clearAuthAndBusinessState("");
}

export function toggleSyncDrawer(open) {
  state.showSyncDrawer = typeof open === "boolean" ? open : !state.showSyncDrawer;
  notify();
  if (state.showSyncDrawer) {
    refreshLocalSyncView();
  }
}

export async function triggerSyncNow({ manual = false, reason = "manual" } = {}) {
  const shopId = state.authShop?.id;
  if (!shopId || state.localLocked) return null;
  if (!state.isOnline && !manual) return null;

  state.syncInProgress = true;
  notify();
  try {
    if (state.offlineSessionMode || !hasCsrfToken()) {
      try {
        const me = await fetchMe();
        if (me?.user && me?.shop) {
          state.authUser = me.user;
          state.authShop = me.shop;
          state.securitySummary = me.security || state.securitySummary;
          state.offlineSessionMode = false;
          await saveLocalAccountContext(me.user, me.shop, state.securitySummary);
        } else {
          state.errorMessage = t("auth_session_expired");
          notify();
          return null;
        }
      } catch (meErr) {
        if (meErr instanceof ApiError && meErr.status === 401) {
          state.errorMessage = t("auth_session_expired");
          notify();
        }
        return null;
      }
    }

    const summary = await runSyncCycle({
      shopId,
      manual,
      reason,
      dataSaverMode: state.dataSaverMode,
      isOnline: state.isOnline,
      onProgress: () => {
        refreshLocalSyncView();
      },
      onAuthExpired: () => {
        state.errorMessage = t("auth_session_expired");
        notify();
      },
    });
    await refreshLocalSyncView();
    if (summary?.syncedCount > 0) {
      state.lastSyncedAt = new Date().toISOString();
      await refreshLedgerData();
    }
    return summary;
  } finally {
    state.syncInProgress = false;
    notify();
  }
}

export async function retryQueueItemAction(clientRequestId) {
  const shopId = state.authShop?.id;
  if (!shopId || !clientRequestId) return;
  await updateSyncItem(shopId, clientRequestId, {
    status: "waiting_for_connection",
    next_retry_at: 0,
    last_error: "",
  });
  await refreshLocalSyncView();
  await triggerSyncNow({ manual: true, reason: "retry_item" });
}

export async function discardQueueItemAction(clientRequestId) {
  const shopId = state.authShop?.id;
  if (!shopId || !clientRequestId) return;
  await deleteSyncItem(shopId, clientRequestId);
  await refreshLocalSyncView();
}

export async function reviewQueuedItemAction(clientRequestId) {
  const item = (state.syncQueue || []).find((q) => q.client_request_id === clientRequestId);
  if (!item || !item.interpret_result) return;
  state.activeReviewQueueId = clientRequestId;
  state.showSyncDrawer = false;
  state.mobileTab = "bolo";
  const res = item.interpret_result;
  state.finalText = item.transcript || res.normalized_text || "";
  if (res.intent === "ADD_PROMISE" || res.intent === "UPDATE_PROMISE" || res.intent === "ADD_LOST_SALE" || res.intent === "AUDIT_DELIVERY") {
    enterBusinessDraft(res);
  } else if (res.intent === "ADD_CREDIT" || res.intent === "ADD_PAYMENT") {
    const parchi = buildEntryParchi({
      name: res.slots?.name,
      amount: res.slots?.amount,
      type: res.slots?.type,
      customer: res.customer,
      spokenText: item.transcript || res.normalized_text,
      confidence: res.confidence || 0.9,
      clientRequestId,
    });
    enterConfirmingWithParchi(parchi);
  } else {
    await processTranscript(item.transcript || "", [], { fromTyped: true });
    await completeQueuedConfirmation(state.authShop?.id, clientRequestId);
    state.activeReviewQueueId = null;
    await refreshLocalSyncView();
  }
}

export async function resolveConflictKeepServerAction(clientRequestId) {
  const shopId = state.authShop?.id;
  if (!shopId || !clientRequestId) return;
  await deleteSyncItem(shopId, clientRequestId);
  await refreshLedgerData({ forceAll: true });
  await refreshLocalSyncView();
}

export async function resolveConflictApplyLocalAction(clientRequestId) {
  const shopId = state.authShop?.id;
  const item = (state.syncQueue || []).find((q) => q.client_request_id === clientRequestId);
  if (!shopId || !item) return;

  let nextPayload = { ...(item.payload || {}) };
  if (item.operation_type === "create_entry") {
    nextPayload.force_resolve_conflict = true;
  } else if (item.operation_type === "fulfil_promise") {
    nextPayload = {
      ...nextPayload,
      body: {
        ...(nextPayload.body || {}),
        force_resolve_conflict: true,
      },
    };
  }
  await updateSyncItem(shopId, clientRequestId, {
    payload: nextPayload,
    status: "waiting_for_connection",
    next_retry_at: 0,
    last_error: "",
    last_error_code: "",
    conflict_data: null,
  });
  await refreshLocalSyncView();
  await triggerSyncNow({ manual: true, reason: "conflict_resolve" });
}

export function toggleDataSaverMode() {
  state.dataSaverMode = !state.dataSaverMode;
  writeSavedDataSaver(state.dataSaverMode);
  notify();
}

export function toggleAutoSpeakReplies() {
  state.autoSpeakReplies = !state.autoSpeakReplies;
  writeSavedAutoSpeak(state.autoSpeakReplies);
  notify();
}

export async function setLocalPinAction(pin) {
  const shopId = state.authShop?.id;
  if (!shopId) return { ok: false };
  state.localLockError = "";
  const res = await configureLocalLockPin(shopId, pin);
  if (!res.ok) {
    state.localLockError = t(res.code === "invalid_pin" ? "err_invalid_pin" : "err_local_save_failed");
    notify();
    return res;
  }
  await refreshLocalSyncView();
  return res;
}

export async function unlockLocalPinAction(pin) {
  const shopId = state.authShop?.id;
  if (!shopId) return { ok: false };
  state.localLockError = "";
  const res = await verifyLocalLockPin(shopId, pin);
  if (!res.ok) {
    state.localLockError = t("err_invalid_pin");
    notify();
    return res;
  }
  state.localLocked = false;
  const cached = await loadAllReferenceSlices(shopId).catch(() => null);
  applyCachedReferenceSlices(cached);
  await refreshLocalSyncView();
  return { ok: true };
}

export function lockLocalNowAction() {
  clearAllUnlockedShopKeys();
  state.localLocked = state.localLockEnabled;
  state.showSyncDrawer = false;
  notify();
}

export async function removeLocalPinAction() {
  const shopId = state.authShop?.id;
  if (!shopId) return;
  await removeLocalLockPin(shopId);
  await refreshLocalSyncView();
}

export async function addVocabularyTermAction({ term, category = "product" }) {
  const clean = String(term || "").trim();
  if (!clean) return false;
  const payload = { term: clean, category, language: state.language };
  if (!state.isOnline && state.authShop?.id) {
    await enqueueOfflineOp({
      operation_type: "add_vocabulary",
      module: "voice",
      payload,
      summary: `${clean} (${category})`,
    });
    state.shopVocabulary = [
      { id: `local-${Date.now()}`, ...payload, pending: true },
      ...(state.shopVocabulary || []),
    ];
    notify();
    return true;
  }
  try {
    await addShopVocabularyTerm(payload);
    await refreshLedgerData();
    return true;
  } catch (err) {
    if (isOfflineNetworkErr(err) && state.authShop?.id) {
      await enqueueOfflineOp({
        operation_type: "add_vocabulary",
        module: "voice",
        payload,
        summary: `${clean} (${category})`,
      });
      return true;
    }
    return false;
  }
}

export async function deleteVocabularyTermAction(termId) {
  try {
    await deleteShopVocabularyTerm(termId);
    await refreshLedgerData();
  } catch (err) {
    console.error("Failed to delete vocabulary term:", err);
  }
}

export async function triggerPwaInstallAction() {
  return promptPwaInstall();
}

export function triggerSwUpdateAction() {
  applySwUpdate();
}

export function replayLastSpokenReply() {
  return replayLastSpeech({
    onStart: () => notify(),
    onProviderFallback: () => {
      state.voiceNoticeKey = "err_tts_unavailable";
      notify();
    },
    onPlaybackBlocked: () => {
      state.voiceNoticeKey = "err_tts_unavailable";
      notify();
    },
    onEnd: () => notify(),
  });
}

export function initStore() {
  onUnauthorized(() => {
    clearAllUnlockedShopKeys();
    clearAuthAndBusinessState("auth_session_expired");
  });
  state.language = getLanguage();
  state.recognizerLanguage = state.language;
  mruLanguages = readSavedMruLanguages(state.language);
  state.lastLanguage = mruLanguages[0] || state.language;
  state.shopMode = readSavedShopMode();
  state.autoLanguage = readSavedAutoLanguage();
  state.audioCaptureProfile = readSavedAudioCaptureProfile();
  state.quickSave = readSavedQuickSave();
  state.offlineOnlyVoice = readSavedOfflineOnly();
  state.dataSaverMode = readSavedDataSaver();
  writeSavedDataSaver(state.dataSaverMode);
  state.autoSpeakReplies = readSavedAutoSpeak();
  state.isOnline =
    typeof navigator !== "undefined" ? navigator.onLine !== false : true;
  state.statusMessage = t("seal_idle");
  if (!state.speechSupported) {
    state.errorMessage = t("no_chrome");
    state.showTypedBox = true;
  }

  state.offlineCapabilities = getOnDeviceCapabilities();
  updateRecognitionStatusBanner();

  configurePwaCallbacks({
    onInstallReady: (ready) => {
      state.pwaInstallPromptReady = Boolean(ready);
      notify();
    },
    onUpdateReady: (ready) => {
      state.swUpdateAvailable = Boolean(ready);
      notify();
    },
    onBackgroundSyncMessage: (reason) => {
      triggerSyncNow({ manual: false, reason });
    },
  });
  initPwa();

  window.addEventListener("online", () => {
    state.isOnline = true;
    updateRecognitionStatusBanner();
    notify();
    triggerSyncNow({ manual: false, reason: "online_event" });
  });
  window.addEventListener("offline", () => {
    state.isOnline = false;
    updateRecognitionStatusBanner();
    notify();
    refreshOfflineCapabilities();
  });
  if (state.offlineOnlyVoice || !state.isOnline) {
    refreshOfflineCapabilities();
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden && !state.session.active) {
      stopAudioMonitor();
    } else if (!document.hidden && state.isOnline && state.authShop?.id) {
      triggerSyncNow({ manual: false, reason: "foreground" });
    }
  });

  onLanguageChange((newLang) => {
    state.language = newLang;
    state.recognizerLanguage = newLang;
    state.probingNotice = "";
    state.exampleHintText = "";
    state.voiceNoticeKey = null;
    if (state.authErrorKey) {
      state.authError = t(state.authErrorKey);
    }
    if (state.pending) {
      state.pending.promptText = promptForMissingSlot(state.pending.missing);
      if (state.pending.retryHint) {
        state.pending.retryHint = t("slip_retry_hint");
      }
    }
    if (state.parchi && state.parchi.retryHint) {
      state.parchi.retryHint = t("slip_retry_hint");
    }
    state.statusMessage = t("seal_idle");
    if (!state.speechSupported) {
      state.errorMessage = t("no_chrome");
    } else {
      state.errorMessage = "";
    }
    updateRecognitionStatusBanner();
    if (
      (state.offlineOnlyVoice || !state.isOnline || state.showSettings) &&
      state.offlineCapabilities.supportsOnDevice &&
      state.offlineLangStatus[newLang] === "checking"
    ) {
      refreshOfflineCapabilities();
    }
    notify();
  });

  notify();
}
