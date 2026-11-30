/**
 * Conversation state machine and store (state.js).
 *
 * Implements the state machine from design.md section 7.1:
 * IDLE -> LISTENING -> INTERPRETING -> (CLARIFYING | CONFIRMING | ANSWERING | UNKNOWN)
 * CONFIRMING -> SAVING -> SAVED -> IDLE
 *
 * Sticky-slip rules:
 * - A pending entry in CLARIFYING or CONFIRMING is never discarded automatically.
 * - Silence timeout, recognition error, or UNKNOWN reply stops the mic, keeps the slip
 *   on screen, shows `slip_retry_hint`, and returns to CLARIFYING or CONFIRMING (not IDLE).
 * - Auto-listen after a spoken prompt starts once and never loops.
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

const POST_SPEECH_LISTEN_DELAY_MS = 250;
const LARGE_AMOUNT_THRESHOLD = 100_000;

function generateClientRequestId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

const state = {
  phase: STATES.IDLE,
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
  expecting: "command", // "command" | "confirm" | "slot"
  pending: null,
  /*
   * pending shape when CLARIFYING:
   * {
   *   id: string,
   *   intent: string,
   *   type: "credit" | "payment" | null,
   *   amount: number | null,
   *   name: string | null,
   *   customer: object | null,
   *   spoken_text: string,
   *   missing: string[],
   *   promptText: string,
   *   failCount: number,
   *   retryHint: string,
   * }
   */
  parchi: null,
  /*
   * parchi shape when CONFIRMING:
   * {
   *   kind: "entry" | "undo",
   *   client_request_id: string,
   *   name: string,
   *   spokenName: string,
   *   amount: number,
   *   type: "credit" | "payment",
   *   spoken_text: string,
   *   confidence: number,
   *   customer: { status: "existing"|"near"|"new", id: number|null, display_name: string|null, candidates: [] },
   *   resolvedCustomerId: number|null,
   *   needsCandidateChoice: boolean,
   *   requiresButtonConfirm: boolean,
   *   undoEntryId: number|null,
   *   retryHint: string,
   * }
   */
  answer: null,
  unknownStreak: 0,
  customers: [],
  totalBaaki: 0,
  todaySummary: { credit_total: 0, payment_total: 0, entries: 0 },
  activeCustomerId: null,
  activeCustomerLedger: null,
  mobileTab: "bolo", // "bolo" | "khata"
};

const subscribers = new Set();
let postSpeechTimerId = null;

function clearPostSpeechTimer() {
  if (postSpeechTimerId !== null) {
    window.clearTimeout(postSpeechTimerId);
    postSpeechTimerId = null;
  }
}

function notify() {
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
 * Determine which resting state to return to when the microphone stops.
 * Never returns IDLE if a parchi or clarifying slip is active.
 */
function restingPhaseForActiveSlip() {
  if (state.parchi) {
    return STATES.CONFIRMING;
  }
  if (state.pending) {
    return STATES.CLARIFYING;
  }
  return STATES.IDLE;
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

/**
 * Speak a prompt and auto-open the microphone ONCE after the utterance ends (+250 ms).
 */
function speakAndThenListenOnce(spokenPrompt, nextExpecting) {
  clearPostSpeechTimer();
  speakText(spokenPrompt, state.language, {
    onMissingVoice: () => {
      state.voiceNoticeKey = "no_voice_installed";
      notify();
    },
    onEnd: () => {
      if (
        (state.phase === STATES.CONFIRMING || state.phase === STATES.CLARIFYING) &&
        state.speechSupported &&
        !state.micBlocked
      ) {
        postSpeechTimerId = window.setTimeout(() => {
          postSpeechTimerId = null;
          if (state.phase === STATES.CONFIRMING || state.phase === STATES.CLARIFYING) {
            beginListening(nextExpecting);
          }
        }, POST_SPEECH_LISTEN_DELAY_MS);
      }
    },
  });
}

function speakOnly(spokenPrompt, { onDone } = {}) {
  clearPostSpeechTimer();
  speakText(spokenPrompt, state.language, {
    onMissingVoice: () => {
      state.voiceNoticeKey = "no_voice_installed";
      notify();
    },
    onEnd: () => {
      onDone?.();
    },
  });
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

function buildEntryParchi({ name, amount, type, customer, spokenText, confidence }) {
  const custStatus = customer?.status || "new";
  const isExisting = custStatus === "existing" && customer?.id != null;
  const isNear = custStatus === "near";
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

function enterConfirmingWithParchi(parchiObj) {
  state.phase = STATES.CONFIRMING;
  state.expecting = "confirm";
  state.pending = null;
  state.parchi = parchiObj;
  state.answer = null;
  state.errorMessage = "";

  const typeLabel = t(parchiObj.type === "payment" ? "jama" : "udhaar");
  const prompt =
    parchiObj.kind === "undo"
      ? t("undo_confirm_spoken", {
          name: parchiObj.name,
          amount: parchiObj.amount,
          type: typeLabel,
        })
      : t("confirm_spoken", {
          name: parchiObj.name,
          amount: parchiObj.amount,
          type: typeLabel,
        });

  state.statusMessage = prompt;
  notify();
  speakAndThenListenOnce(prompt, "confirm");
}

function enterClarifying(pendingObj, missingSlots) {
  const prompt = promptForMissingSlot(missingSlots);
  state.phase = STATES.CLARIFYING;
  state.expecting = "slot";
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
  speakAndThenListenOnce(prompt, "slot");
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

function handleBalanceAnswer(res, fallbackName) {
  state.phase = STATES.ANSWERING;
  state.expecting = "command";
  state.pending = null;
  state.parchi = null;
  state.errorMessage = "";

  if (res.result && res.customer?.status === "existing") {
    const { customer_id, display_name, balance } = res.result;
    let spoken = "";
    if (balance > 0) {
      spoken = t("balance_answer", { name: display_name, amount: balance });
    } else if (balance === 0) {
      spoken = t("account_clear", { name: display_name });
    } else {
      spoken = t("balance_advance", { name: display_name, amount: Math.abs(balance) });
    }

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
    speakOnly(spoken);
    return;
  }

  const candidates = res.result?.candidates || res.customer?.candidates || [];
  const queriedName =
    res.slots?.name || fallbackName || candidates[0]?.display_name || "";

  if (candidates.length > 0) {
    const spoken = t("which_customer", { name: queriedName });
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
    speakOnly(spoken);
    return;
  }

  const spoken = t("customer_not_found", { name: queriedName });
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
  speakOnly(spoken);
}

export function selectBalanceCandidate(cand) {
  if (!cand) {
    return;
  }
  const displayName = cand.display_name;
  const balance = Number(cand.balance) || 0;
  let spoken = "";
  if (balance > 0) {
    spoken = t("balance_answer", { name: displayName, amount: balance });
  } else if (balance === 0) {
    spoken = t("account_clear", { name: displayName });
  } else {
    spoken = t("balance_advance", {
      name: displayName,
      amount: Math.abs(balance),
    });
  }

  state.phase = STATES.ANSWERING;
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
  speakOnly(spoken);
}

function handleTodayAnswer(res) {
  const result = res.result || { credit_total: 0, payment_total: 0, entries: 0 };
  const spoken = t("today_summary_spoken", {
    credit: result.credit_total,
    payment: result.payment_total,
    entries: result.entries,
  });

  state.phase = STATES.ANSWERING;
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
  speakOnly(spoken);
}

function handleUndoResponse(res) {
  const entry = res.result?.entry;
  if (!entry) {
    const spoken = t("undo_none");
    state.phase = STATES.ANSWERING;
    state.expecting = "command";
    state.pending = null;
    state.parchi = null;
    state.answer = {
      kind: "undo_empty",
      spoken,
    };
    state.statusMessage = spoken;
    notify();
    speakOnly(spoken);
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

function isNewCommandIntent(res) {
  if (
    res.intent === "QUERY_TODAY" ||
    res.intent === "UNDO" ||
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
  stopListening();
  cancelSpeech();

  const activeExpecting = state.expecting;
  const previousParchi = state.parchi;
  const previousPending = state.pending;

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
    const pendingPayload =
      activeExpecting === "slot" && previousPending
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

    // 1. Handling confirmation responses ("yes" / "no") when parchi is on screen
    if (activeExpecting === "confirm" && previousParchi) {
      if (res.intent === "YES") {
        state.parchi = previousParchi;
        await confirmCurrentParchi({ byVoice: true });
        return;
      }
      if (res.intent === "NO") {
        cancelCurrentParchi();
        return;
      }
      // If the user started a different command by voice, fall through to command handling
      if (!isNewCommandIntent(res)) {
        // Keep the parchi on screen, show retry hint, return to CONFIRMING (do not auto-listen)
        state.phase = STATES.CONFIRMING;
        state.parchi = previousParchi;
        state.parchi.retryHint = t("slip_retry_hint");
        state.expecting = "confirm";
        state.statusMessage = state.parchi.retryHint;
        notify();
        return;
      }
    }

    // 2. Handling slot filling in CLARIFYING
    if (activeExpecting === "slot" && previousPending) {
      if (res.intent === "NO") {
        cancelCurrentParchi();
        return;
      }

      if (previousPending.intent === "QUERY_BALANCE" && res.slots?.name) {
        state.expecting = "command";
        state.pending = null;
        await processTranscript(`${res.slots.name} baaki`, []);
        return;
      }

      // Check whether the user's reply filled at least one missing slot
      const providedType = res.slots?.type || null;
      const providedAmount = res.slots?.amount || null;
      const providedName = res.slots?.name || null;

      const filledNewSlot =
        (!previousPending.type && providedType) ||
        (!previousPending.amount && providedAmount) ||
        (!previousPending.name && providedName);

      if (!filledNewSlot && !isNewCommandIntent(res)) {
        // Keep the clarifying slip on screen, increment failure count, do not loop mic
        state.phase = STATES.CLARIFYING;
        state.expecting = "slot";
        previousPending.failCount = (previousPending.failCount || 0) + 1;
        previousPending.retryHint = t("slip_retry_hint");
        state.pending = previousPending;
        state.statusMessage = previousPending.retryHint;
        notify();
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

    // 3. Standard command interpretation (or a new command started by voice)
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

    // 4. Nothing understood in IDLE/command mode -> UNKNOWN
    state.unknownStreak += 1;
    state.phase = STATES.UNKNOWN;
    state.expecting = "command";
    state.pending = null;
    state.parchi = null;
    state.answer = null;
    const msg = t("not_understood");
    state.statusMessage = msg;
    state.errorMessage = msg;
    notify();
    speakOnly(msg, {
      onDone: () => {
        if (state.phase === STATES.UNKNOWN) {
          state.phase = STATES.IDLE;
          notify();
        }
      },
    });
  } catch (err) {
    const key = err instanceof ApiError ? err.messageKey : "server_unreachable";
    state.errorMessage = t(key);
    state.statusMessage = state.errorMessage;
    if (previousParchi) {
      state.phase = STATES.CONFIRMING;
      state.parchi = previousParchi;
      state.expecting = "confirm";
    } else if (previousPending) {
      state.phase = STATES.CLARIFYING;
      state.pending = previousPending;
      state.expecting = "slot";
    } else {
      state.phase = STATES.IDLE;
      state.expecting = "command";
    }
    notify();
  }
}

/**
 * Fill a missing slot directly from the CLARIFYING slip's buttons or inputs.
 */
export async function submitClarifyingSlot({ type, amount, name }) {
  const pending = state.pending;
  if (!pending) {
    return;
  }

  clearPostSpeechTimer();
  stopListening();
  cancelSpeech();

  // If the user submitted a name, run it through processTranscript so backend phonetic matching runs
  if (typeof name === "string") {
    const trimmedName = name.trim();
    if (!trimmedName || trimmedName.length > 60) {
      state.errorMessage = t("invalid_name");
      notify();
      return;
    }
    state.expecting = "slot";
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

  state.expecting = expectingMode;
  state.errorMessage = "";
  state.interimText = "";

  const started = startListening({
    language: state.language,
    onStart: () => {
      state.phase = STATES.LISTENING;
      state.micBlocked = false;
      state.statusMessage = t("seal_listening");
      notify();
    },
    onInterim: (interim, finalSoFar) => {
      state.interimText = interim;
      if (finalSoFar) {
        state.finalText = finalSoFar;
      }
      notify();
    },
    onFinal: (finalTranscript, alternatives) => {
      processTranscript(finalTranscript, alternatives);
    },
    onError: (errorKey) => {
      if (errorKey === "mic_blocked") {
        state.micBlocked = true;
      }
      if (errorKey === "no_chrome") {
        state.speechSupported = false;
      }

      const nextPhase = restingPhaseForActiveSlip();
      state.phase = nextPhase;

      if (nextPhase === STATES.CONFIRMING && state.parchi) {
        state.parchi.retryHint = t("slip_retry_hint");
        state.statusMessage = state.parchi.retryHint;
        if (errorKey !== "no_speech") {
          state.errorMessage = t(errorKey);
        }
      } else if (nextPhase === STATES.CLARIFYING && state.pending) {
        state.pending.retryHint = t("slip_retry_hint");
        state.statusMessage = state.pending.retryHint;
        if (errorKey !== "no_speech") {
          state.errorMessage = t(errorKey);
        }
      } else {
        state.errorMessage = t(errorKey);
        state.statusMessage = state.errorMessage;
      }
      notify();
    },
    onEnd: () => {
      if (state.phase === STATES.LISTENING) {
        const nextPhase = restingPhaseForActiveSlip();
        state.phase = nextPhase;
        if (nextPhase === STATES.CONFIRMING && state.parchi) {
          state.parchi.retryHint = state.parchi.retryHint || t("slip_retry_hint");
          state.statusMessage = state.parchi.retryHint;
        } else if (nextPhase === STATES.CLARIFYING && state.pending) {
          state.pending.retryHint = state.pending.retryHint || t("slip_retry_hint");
          state.statusMessage = state.pending.retryHint;
        }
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
 * Toggle microphone listening or barge-in if currently speaking.
 */
export function handleSealTap() {
  clearPostSpeechTimer();

  if (state.phase === STATES.SAVING || state.phase === STATES.INTERPRETING) {
    return;
  }

  if (state.phase === STATES.LISTENING) {
    stopListening();
    const nextPhase = restingPhaseForActiveSlip();
    state.phase = nextPhase;
    if (nextPhase === STATES.CONFIRMING && state.parchi) {
      state.parchi.retryHint = t("slip_retry_hint");
      state.statusMessage = state.parchi.retryHint;
    } else if (nextPhase === STATES.CLARIFYING && state.pending) {
      state.pending.retryHint = t("slip_retry_hint");
      state.statusMessage = state.pending.retryHint;
    } else {
      state.statusMessage = t("seal_idle");
    }
    notify();
    return;
  }

  if (isSpeaking()) {
    cancelSpeech();
  }

  if (state.parchi) {
    state.parchi.retryHint = "";
    beginListening("confirm");
  } else if (state.pending) {
    state.pending.retryHint = "";
    beginListening("slot");
  } else {
    state.answer = null;
    beginListening("command");
  }
}

export function selectParchiCandidate(candidate) {
  if (!state.parchi) {
    return;
  }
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
  notify();
}

export function beginParchiInlineEdit() {
  clearPostSpeechTimer();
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

export async function confirmCurrentParchi({ byVoice = false } = {}) {
  const parchi = state.parchi;
  if (!parchi || state.phase === STATES.SAVING) {
    return;
  }

  clearPostSpeechTimer();
  stopListening();
  cancelSpeech();

  if (parchi.needsCandidateChoice) {
    state.phase = STATES.CONFIRMING;
    state.errorMessage = t("choose_customer_first");
    state.statusMessage = state.errorMessage;
    notify();
    speakOnly(state.errorMessage);
    return;
  }

  if (byVoice && parchi.requiresButtonConfirm) {
    state.phase = STATES.CONFIRMING;
    state.errorMessage = t("large_amount_warning");
    state.statusMessage = state.errorMessage;
    notify();
    speakOnly(state.errorMessage);
    return;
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
      state.expecting = "command";
      state.statusMessage = spoken;
      state.answer = { kind: "undo_done", spoken };
      await refreshLedgerData();
      notify();
      speakOnly(spoken, {
        onDone: () => {
          window.setTimeout(() => {
            if (state.phase === STATES.SAVED) {
              state.phase = STATES.IDLE;
              state.statusMessage = t("seal_idle");
              notify();
            }
          }, 700);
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

    if (navigator.vibrate) {
      try {
        navigator.vibrate(30);
      } catch {
        // Ignore vibration errors
      }
    }

    const spokenSaved = t("stamp");
    state.phase = STATES.SAVED;
    state.parchi = null;
    state.pending = null;
    state.expecting = "command";
    state.statusMessage = spokenSaved;
    await refreshLedgerData();
    notify();

    speakOnly(spokenSaved, {
      onDone: () => {
        window.setTimeout(() => {
          if (state.phase === STATES.SAVED) {
            state.phase = STATES.IDLE;
            state.statusMessage = t("seal_idle");
            notify();
          }
        }, 700);
      },
    });
  } catch (err) {
    const key = err instanceof ApiError ? err.messageKey : "server_unreachable";
    state.phase = STATES.CONFIRMING;
    state.parchi = parchi;
    state.expecting = "confirm";
    state.errorMessage = t(key);
    state.statusMessage = state.errorMessage;
    notify();
  }
}

export function cancelCurrentParchi() {
  clearPostSpeechTimer();
  stopListening();
  cancelSpeech();

  state.phase = STATES.IDLE;
  state.parchi = null;
  state.pending = null;
  state.answer = null;
  state.expecting = "command";
  state.errorMessage = "";
  state.statusMessage = t("seal_idle");
  notify();
}

export async function openCustomerLedger(customerId) {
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
  stopListening();
  cancelSpeech();
  setLanguage(lang);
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
