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
  createEntry,
  fetchCustomerDetail,
  fetchCustomers,
  fetchTodaySummary,
  interpretVoice,
  seedDemoKhata,
  voidEntry,
} from "./api.js";
import { logDebug, setDebugNoiseState } from "./debug.js";
import {
  SUPPORTED_LANGUAGES,
  getLanguage,
  onLanguageChange,
  setLanguage,
  t,
} from "./i18n.js";
import {
  SPEECH_CONFIG,
  cancelSpeech,
  isSpeaking,
  isSpeechRecognitionSupported,
  speakText,
  startAudioMonitor,
  startListening,
  stopAudioMonitor,
  stopListening,
} from "./speech.js";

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
const QUICK_SAVE_STORAGE_KEY = "voice_khata_quick_save";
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
  const start = SUPPORTED_LANGUAGES.includes(primaryLang)
    ? primaryLang
    : state.language;
  return [start, ...getOrderedOtherLanguages(start)];
}

function localizedLanguageName(langCode) {
  if (langCode === "hi-IN") return t("lang_name_hi");
  if (langCode === "ta-IN") return t("lang_name_ta");
  return t("lang_name_en");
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
  speechSupported: isSpeechRecognitionSupported(),
  micBlocked: false,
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
  mobileTab: "bolo", // "bolo" | "khata"
  showTypedBox: false,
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
      onStart: () => notify(),
      onMissingVoice: () => {
        state.voiceNoticeKey = "no_voice_installed";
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
    onStart: () => notify(),
    onMissingVoice: () => {
      state.voiceNoticeKey = "no_voice_installed";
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
    state.micBlocked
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

/**
 * Speak a message (via sentence queue) and, when the entire queue ends,
 * start the 12 s / 30 s attention window countdown and open the microphone after 600 ms.
 */
function speakAndContinueSession(
  spokenPrompt,
  nextExpecting,
  { onAfterSpeech } = {}
) {
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  openAttentionWindow({ startCountdown: false });

  speakText(spokenPrompt, state.language, {
    onStart: () => {
      notify();
    },
    onMissingVoice: () => {
      state.voiceNoticeKey = "no_voice_installed";
      notify();
    },
    onEnd: () => {
      onAfterSpeech?.();
      if (state.session.active && !state.session.paused) {
        openAttentionWindow({ startCountdown: true });
      }
      notify();
      scheduleAutoListen(POST_SPEECH_LISTEN_DELAY_MS, nextExpecting);
    },
  });
}

export async function refreshLedgerData() {
  try {
    const [custData, todayData] = await Promise.all([
      fetchCustomers(),
      fetchTodaySummary(),
    ]);
    state.customers = custData.customers || [];
    state.totalBaaki = custData.total_baaki || 0;
    state.todaySummary = todayData || {
      credit_total: 0,
      payment_total: 0,
      entries: 0,
    };

    if (state.activeCustomerId !== null) {
      state.activeCustomerLedger = await fetchCustomerDetail(
        state.activeCustomerId
      );
    }
    notify();
  } catch (err) {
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
      onStart: () => {
        notify();
      },
      onMissingVoice: () => {
        state.voiceNoticeKey = "no_voice_installed";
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
  { fromTyped = false } = {}
) {
  const trimmed = String(text || "").trim();
  if (!trimmed) {
    return;
  }

  clearPostSpeechTimer();
  clearSessionIdleTimer();
  clearFaintTimer();
  stopListening("interpret");

  if (fromTyped) {
    openAttentionWindow({ startCountdown: true });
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
    state.errorMessage = t(key);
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

  const started = startListening({
    language: listenLanguage,
    expecting: state.expecting,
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
      state.session.lastHeardAt = Date.now();
      state.session.failures = 0;
      processTranscript(finalTranscript, alternatives);
    },
    onFilteredOut: () => {
      // Quietly resume listening after echo/loudness/duration/confidence rejection
      state.phase = restingPhaseForActiveSlip();
      notify();
      scheduleAutoListen(200, resolveCurrentExpectingMode());
    },
    onError: (errorKey) => {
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
export function handleSealTap() {
  clearPostSpeechTimer();
  clearSessionIdleTimer();

  if (state.phase === STATES.SAVING || state.phase === STATES.INTERPRETING) {
    return;
  }

  state.exampleHintText = "";
  disarmParchiVeto();

  // Barge-in while speaking: cancel speech and start listening immediately
  if (isSpeaking()) {
    cancelSpeech("barge-in");
    state.session.active = true;
    state.session.paused = false;
    state.session.failures = 0;
    state.session.lastHeardAt = Date.now();
    state.manualTapHelpEligible = true;
    startAudioMonitor();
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
      await voidEntry(parchi.undoEntryId);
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

    await createEntry({
      customer_id: parchi.resolvedCustomerId,
      customer_name: parchi.spokenName || parchi.name,
      type: parchi.type,
      amount: parchi.amount,
      language: state.language,
      spoken_text: parchi.spoken_text,
      client_request_id: parchi.client_request_id,
    });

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

export function switchLanguage(lang) {
  if (!SUPPORTED_LANGUAGES.includes(lang)) {
    return;
  }
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  disarmParchiVeto();
  stopListening("language-switch");
  cancelSpeech("language-switch");

  state.manualLockUntil = Date.now() + MANUAL_LANG_LOCK_MS;
  resetAutoLangProbe();
  state.exampleHintText = "";
  state.recognizerLanguage = lang;
  recordLanguageSuccess(lang);
  logDebug(`auto-lang: manual tab switch -> ${lang} (lock 120s)`);

  setLanguage(lang);
  notify();

  if (state.session.active && !state.session.paused) {
    const greeting = t("session_start");
    state.statusMessage = greeting;
    notify();
    speakAndContinueSession(greeting, resolveCurrentExpectingMode());
  }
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

export function initStore() {
  state.language = getLanguage();
  state.recognizerLanguage = state.language;
  mruLanguages = readSavedMruLanguages(state.language);
  state.lastLanguage = mruLanguages[0] || state.language;
  state.shopMode = readSavedShopMode();
  state.autoLanguage = readSavedAutoLanguage();
  state.quickSave = readSavedQuickSave();
  state.statusMessage = t("seal_idle");
  if (!state.speechSupported) {
    state.errorMessage = t("no_chrome");
    state.showTypedBox = true;
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden && !state.session.active) {
      stopAudioMonitor();
    }
  });

  onLanguageChange((newLang) => {
    state.language = newLang;
    state.recognizerLanguage = newLang;
    state.probingNotice = "";
    state.exampleHintText = "";
    state.voiceNoticeKey = null;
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
    notify();
  });

  notify();
}
