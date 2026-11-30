/**
 * Conversation state machine and hands-free session layer (state.js).
 *
 * Implements specs/voice-first-addendum.md sections 2 and 3.1:
 * - Session object: { active, paused, failures, lastHeardAt }
 * - One tap on the seal starts the session: speaks greeting, then listens.
 * - After SAVED, ANSWERING, cancel, or language switch -> waits until speech ends + 400 ms -> LISTENING.
 * - Pauses after 3 consecutive empty/no-speech results (speaks "Tap the seal to continue")
 *   or after 20 s of silence (pauses silently).
 * - Every flow works by voice alone: clarify (with 1/2 shortcuts), correct ("no, 300"),
 *   choose customer ("one"/"two"/balance/yes/no), large-amount confirm ("confirm"/"pakka"/"உறுதி"),
 *   show customer ledger, top owed, total baaki, back, language switch, and stop.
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
import { getLanguage, onLanguageChange, setLanguage, t } from "./i18n.js";
import {
  cancelSpeech,
  isSpeaking,
  isSpeechRecognitionSupported,
  speakText,
  startListening,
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

const POST_SPEECH_LISTEN_DELAY_MS = 400;
const SESSION_SILENCE_PAUSE_MS = 20_000;
const MAX_CONSECUTIVE_FAILURES = 3;
const LARGE_AMOUNT_THRESHOLD = 100_000;

function generateClientRequestId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

const state = {
  phase: STATES.IDLE,
  sealState: "idle", // "idle" | "listening" | "speaking" | "thinking" | "paused"
  session: {
    active: false,
    paused: false,
    failures: 0,
    lastHeardAt: 0,
  },
  language: "en-IN",
  speechSupported: isSpeechRecognitionSupported(),
  micBlocked: false,
  voiceNoticeKey: null,
  statusMessage: "",
  errorMessage: "",
  interimText: "",
  finalText: "",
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
  if (state.phase === STATES.LISTENING) {
    state.sealState = "listening";
    return;
  }
  if (state.session.active && state.session.paused) {
    state.sealState = "paused";
    return;
  }
  state.sealState = "idle";
}

function notify() {
  syncSealState();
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
 * Spoken word for entry type ("credit" / "payment" in en, "उधार" / "पेमेंट" in hi, "கடன்" / "வரவு" in ta).
 * Never uses "jama" in spoken prompts (Addendum rule).
 */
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
  if (!state.session.active || state.session.paused) {
    return;
  }
  const elapsed = Date.now() - state.session.lastHeardAt;
  const remaining = Math.max(1000, SESSION_SILENCE_PAUSE_MS - elapsed);
  sessionIdleTimerId = window.setTimeout(() => {
    sessionIdleTimerId = null;
    if (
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
  stopListening();
  cancelSpeech();

  state.session.paused = true;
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
  stopListening();
  cancelSpeech();

  state.session.active = false;
  state.session.paused = false;
  state.session.failures = 0;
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

/**
 * Speak a message and, if the session is active and not paused, automatically
 * open the microphone 400 ms after speech ends.
 */
function speakAndContinueSession(spokenPrompt, nextExpecting, { onAfterSpeech } = {}) {
  clearPostSpeechTimer();
  clearSessionIdleTimer();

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
      notify();

      if (
        state.session.active &&
        !state.session.paused &&
        state.speechSupported &&
        !state.micBlocked
      ) {
        postSpeechTimerId = window.setTimeout(() => {
          postSpeechTimerId = null;
          if (state.session.active && !state.session.paused) {
            // Reset 20s silence window from the moment the app finishes speaking
            state.session.lastHeardAt = Date.now();
            beginListening(nextExpecting || resolveCurrentExpectingMode());
          }
        }, POST_SPEECH_LISTEN_DELAY_MS);
      }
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
    state.todaySummary = todayData || { credit_total: 0, payment_total: 0, entries: 0 };

    if (state.activeCustomerId !== null) {
      state.activeCustomerLedger = await fetchCustomerDetail(state.activeCustomerId);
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

function buildEntryParchi({ name, amount, type, customer, spokenText, confidence }) {
  const custStatus = customer?.status || "new";
  const isExisting = custStatus === "existing" && customer?.id != null;
  const isNear = custStatus === "near" && (customer?.candidates?.length || 0) > 0;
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
  };
}

function buildParchiReadbackPrompt(parchiObj, { isCorrection = false } = {}) {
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

function enterConfirmingWithParchi(parchiObj, { isCorrection = false } = {}) {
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
    state.expecting = parchiObj.requiresButtonConfirm ? "large_confirm" : "confirm";
  }

  const prompt = buildParchiReadbackPrompt(parchiObj, { isCorrection });
  state.statusMessage = prompt;
  notify();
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
  const result = res.result || { credit_total: 0, payment_total: 0, entries: 0 };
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

export async function processTranscript(text, alternatives = []) {
  const trimmed = String(text || "").trim();
  if (!trimmed) {
    return;
  }

  clearPostSpeechTimer();
  clearSessionIdleTimer();
  stopListening();
  cancelSpeech();

  state.session.failures = 0;
  state.session.lastHeardAt = Date.now();

  const activeExpecting = state.expecting;
  const previousParchi = state.parchi;
  const previousPending = state.pending;
  const previousChoose = state.chooseContext;

  state.phase = STATES.INTERPRETING;
  state.finalText = trimmed;
  state.interimText = "";
  state.lastRawTranscript = trimmed;
  state.lastAlternatives = Array.isArray(alternatives)
    ? alternatives.slice(0, 3)
    : [];
  state.errorMessage = "";
  state.statusMessage = t("seal_busy");
  notify();

  try {
    const isSlotExpecting =
      activeExpecting === "slot" ||
      activeExpecting === "slot_type" ||
      activeExpecting === "slot_amount" ||
      activeExpecting === "slot_name";

    const pendingPayload =
      isSlotExpecting && previousPending
        ? {
            type: previousPending.type || null,
            amount: previousPending.amount || null,
            name: previousPending.name || null,
          }
        : null;

    const res = await interpretVoice({
      text: trimmed,
      alternatives,
      language: state.language,
      expecting: activeExpecting,
      pending: pendingPayload,
    });

    // 0A. Global voice command: STOP session (R16.3)
    if (res.intent === "STOP") {
      stopSessionByVoice();
      return;
    }

    // 0B. Global voice command: SWITCH_LANGUAGE (R22.1)
    if (res.intent === "SWITCH_LANGUAGE" && res.slots?.language) {
      setLanguage(res.slots.language);
      const greeting = t("session_start");
      state.statusMessage = greeting;
      state.phase = restingPhaseForActiveSlip();
      notify();
      speakAndContinueSession(greeting, resolveCurrentExpectingMode());
      return;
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
    }

    // 2. Handling confirmation / correction / large-confirm on active parchi (R18, R20)
    if (
      (activeExpecting === "confirm" || activeExpecting === "large_confirm") &&
      previousParchi
    ) {
      if (res.intent === "CORRECT") {
        state.parchi = previousParchi;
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
        state.parchi = previousParchi;
        await confirmCurrentParchi({ byVoice: true, confirmedLarge: true });
        return;
      }

      if (res.intent === "YES") {
        state.parchi = previousParchi;
        await confirmCurrentParchi({ byVoice: true, confirmedLarge: false });
        return;
      }

      if (res.intent === "NO") {
        cancelCurrentParchi({ byVoice: true });
        return;
      }

      if (!isNewCommandIntent(res)) {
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
        await processTranscript(`${res.slots.name} baaki`, []);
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
        state.phase = STATES.CLARIFYING;
        previousPending.failCount = (previousPending.failCount || 0) + 1;
        previousPending.retryHint = t("slip_retry_hint");
        state.pending = previousPending;

        // R17.5: After two failures, show the buttons/examples and pause the session.
        if (previousPending.failCount >= 2) {
          pauseSession({ speak: true });
          return;
        }

        // First failure: say what it expects once more with an example, keep pending entry, and listen again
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
        enterConfirmingWithParchi(parchi);
        return;
      }
    }

    // 4. Standard command interpretation
    if (
      res.intent === "ADD_CREDIT" ||
      res.intent === "ADD_PAYMENT" ||
      res.intent === "ADD_PENDING"
    ) {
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
            spoken_text: trimmed,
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
        spokenText: trimmed,
        confidence: res.confidence,
      });
      enterConfirmingWithParchi(parchi);
      return;
    }

    if (res.intent === "QUERY_BALANCE") {
      state.unknownStreak = 0;
      if (!res.slots?.name || (res.missing && res.missing.includes("name"))) {
        enterClarifying({ intent: "QUERY_BALANCE", name: null, failCount: 0 }, ["name"]);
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

    // 5. Nothing understood in command mode -> UNKNOWN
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
    const key = err instanceof ApiError ? err.messageKey : "server_unreachable";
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
  stopListening();
  cancelSpeech();

  if (typeof name === "string") {
    const trimmedName = name.trim();
    if (!trimmedName || trimmedName.length > 60) {
      state.errorMessage = t("invalid_name");
      notify();
      return;
    }
    state.expecting = "slot_name";
    await processTranscript(trimmedName, []);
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
  enterConfirmingWithParchi(parchi);
}

function beginListening(expectingMode) {
  clearPostSpeechTimer();
  cancelSpeech();

  if (!state.speechSupported || state.micBlocked) {
    return;
  }

  state.expecting = expectingMode || resolveCurrentExpectingMode();
  state.errorMessage = "";
  state.interimText = "";

  armSessionSilenceTimer();

  const started = startListening({
    language: state.language,
    onStart: () => {
      state.phase = STATES.LISTENING;
      state.micBlocked = false;
      state.statusMessage = t("seal_listening");
      notify();
    },
    onInterim: (interim, finalSoFar) => {
      state.session.lastHeardAt = Date.now();
      armSessionSilenceTimer();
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
    onError: (errorKey) => {
      clearSessionIdleTimer();

      if (errorKey === "mic_blocked") {
        state.micBlocked = true;
        state.session.paused = true;
        state.showTypedBox = true;
        state.errorMessage = t(errorKey);
        state.statusMessage = state.errorMessage;
        state.phase = restingPhaseForActiveSlip();
        notify();
        return;
      }
      if (errorKey === "no_chrome") {
        state.speechSupported = false;
        state.session.paused = true;
        state.showTypedBox = true;
        state.errorMessage = t(errorKey);
        state.statusMessage = state.errorMessage;
        state.phase = restingPhaseForActiveSlip();
        notify();
        return;
      }

      // Silence / empty result handling in hands-free session (Addendum 3.1)
      if (errorKey === "no_speech" && state.session.active && !state.session.paused) {
        const silentMs = Date.now() - state.session.lastHeardAt;
        if (silentMs >= SESSION_SILENCE_PAUSE_MS) {
          // 20 s of silence -> pause silently
          pauseSession({ speak: false });
          return;
        }

        state.session.failures += 1;
        if (state.session.failures >= MAX_CONSECUTIVE_FAILURES) {
          // 3 empty results in a row -> pause and say "Tap the seal to continue"
          pauseSession({ speak: true });
          return;
        }

        // Restart listening if failures < 3
        state.phase = restingPhaseForActiveSlip();
        notify();
        postSpeechTimerId = window.setTimeout(() => {
          postSpeechTimerId = null;
          if (state.session.active && !state.session.paused) {
            beginListening(resolveCurrentExpectingMode());
          }
        }, 300);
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
 * - If session not started: start session, speak greeting, then listen.
 * - If speaking: cancel speech and start listening immediately (barge-in).
 * - If listening: pause the session.
 * - If paused: resume the session and start listening.
 */
export function handleSealTap() {
  clearPostSpeechTimer();
  clearSessionIdleTimer();

  if (state.phase === STATES.SAVING || state.phase === STATES.INTERPRETING) {
    return;
  }

  // Barge-in while speaking: cancel speech and start listening
  if (isSpeaking()) {
    cancelSpeech();
    state.session.active = true;
    state.session.paused = false;
    state.session.failures = 0;
    state.session.lastHeardAt = Date.now();
    beginListening(resolveCurrentExpectingMode());
    return;
  }

  // Tap while listening: pause the session (Addendum 3.1)
  if (state.phase === STATES.LISTENING) {
    pauseSession({ speak: false });
    return;
  }

  // First tap: start a new hands-free session with the spoken greeting (R16.1)
  if (!state.session.active) {
    state.session.active = true;
    state.session.paused = false;
    state.session.failures = 0;
    state.session.lastHeardAt = Date.now();
    const greeting = t("session_start");
    state.statusMessage = greeting;
    notify();
    speakAndContinueSession(greeting, resolveCurrentExpectingMode());
    return;
  }

  // Resume from paused state
  state.session.paused = false;
  state.session.failures = 0;
  state.session.lastHeardAt = Date.now();
  if (state.parchi) {
    state.parchi.retryHint = "";
  }
  if (state.pending) {
    state.pending.retryHint = "";
  }
  beginListening(resolveCurrentExpectingMode());
}

export function selectParchiCandidate(candidate, { speakReadback = false } = {}) {
  if (!state.parchi) {
    return;
  }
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
  stopListening();
  cancelSpeech();
  if (state.phase === STATES.LISTENING) {
    state.phase = restingPhaseForActiveSlip();
    notify();
  }
}

export function updateParchiFields({ name, amount, type }, { silent = false } = {}) {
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
    if (Number.isInteger(parsedAmt) && parsedAmt >= 1 && parsedAmt <= 10_000_000) {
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
  stopListening();
  cancelSpeech();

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

  // R20.1: amounts above ₹1,00,000 require saying "confirm" ("pakka" / "உறுதி") or pressing Save.
  // A plain "yes" by voice asks the user to say "confirm".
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

    // Speak "Saved. Next?" at 820 ms as the stamp lands (0 ms under reduced motion).
    // Uses postSpeechTimerId so any seal tap/barge-in cancels it cleanly, and
    // speakAndContinueSession still starts LISTENING 400 ms after speech ends.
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
    const key = err instanceof ApiError ? err.messageKey : "server_unreachable";
    state.phase = STATES.CONFIRMING;
    state.parchi = parchi;
    state.expecting = parchi.requiresButtonConfirm ? "large_confirm" : "confirm";
    state.errorMessage = t(key);
    state.statusMessage = state.errorMessage;
    notify();
  }
}

export function cancelCurrentParchi({ byVoice = false } = {}) {
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  stopListening();
  cancelSpeech();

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
    state.statusMessage = t("seal_idle");
    notify();
  }
}

export async function openCustomerLedger(customerId, { speakSummary = false } = {}) {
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
    const key = err instanceof ApiError ? err.messageKey : "server_unreachable";
    state.errorMessage = t(key);
    notify();
  }
}

export async function loadSampleKhata() {
  try {
    await seedDemoKhata(false);
    await refreshLedgerData();
  } catch (err) {
    const key = err instanceof ApiError ? err.messageKey : "server_unreachable";
    state.errorMessage = t(key);
    notify();
  }
}

export function switchLanguage(lang) {
  clearPostSpeechTimer();
  clearSessionIdleTimer();
  stopListening();
  cancelSpeech();
  setLanguage(lang);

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
  state.statusMessage = t("seal_idle");
  if (!state.speechSupported) {
    state.errorMessage = t("no_chrome");
    state.showTypedBox = true;
  }

  onLanguageChange((newLang) => {
    state.language = newLang;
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
