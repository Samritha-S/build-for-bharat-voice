/**
 * Conversation state machine and store (state.js).
 *
 * Implements the state machine from design.md section 7.1:
 * IDLE -> LISTENING -> INTERPRETING -> (CLARIFYING | CONFIRMING | ANSWERING | UNKNOWN)
 * CONFIRMING -> SAVING -> SAVED -> IDLE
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
  expecting: "command", // "command" | "confirm" | "slot"
  pending: null, // { type, amount, name, customer, spoken_text, intent }
  parchi: null,
  /*
   * parchi shape when phase === CONFIRMING:
   * {
   *   kind: "entry" | "undo",
   *   client_request_id: string,
   *   name: string,
   *   amount: number,
   *   type: "credit" | "payment",
   *   spoken_text: string,
   *   confidence: number,
   *   customer: { status: "existing"|"near"|"new", id: number|null, display_name: string|null, candidates: [] },
   *   resolvedCustomerId: number|null,
   *   needsCandidateChoice: boolean,
   *   requiresButtonConfirm: boolean,
   *   undoEntryId: number|null,
   * }
   */
  answer: null,
  /*
   * answer shape when phase === ANSWERING:
   * {
   *   kind: "balance" | "today" | "undo_empty" | "undo_done",
   *   data: object
   * }
   */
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

function speakAndThenListen(spokenPrompt, nextExpecting) {
  clearPostSpeechTimer();
  speakText(spokenPrompt, state.language, {
    onMissingVoice: () => {
      state.voiceNoticeKey = "no_voice_installed";
      notify();
    },
    onEnd: () => {
      // Only open the mic automatically if we are still in CONFIRMING or CLARIFYING
      // and speech recognition is available and not blocked.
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
    // Never auto-select when status === "near" (R5.2)
    resolvedCustomerId: isExisting ? customer.id : null,
    needsCandidateChoice: isNear,
    requiresButtonConfirm: Number(amount) > LARGE_AMOUNT_THRESHOLD,
    undoEntryId: null,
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
  speakAndThenListen(prompt, "confirm");
}

function enterClarifying(pendingObj, missingSlots) {
  state.phase = STATES.CLARIFYING;
  state.expecting = "slot";
  state.pending = pendingObj;
  state.parchi = null;
  state.answer = null;
  state.errorMessage = "";

  const prompt = promptForMissingSlot(missingSlots);
  state.statusMessage = prompt;
  notify();
  speakAndThenListen(prompt, "slot");
}

function computeMissingEntrySlots(slots) {
  const missing = [];
  if (!slots.name) {
    missing.push("name");
  }
  if (!slots.amount) {
    missing.push("amount");
  }
  if (!slots.type) {
    missing.push("type");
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

  // Candidate matches exist (exact-key collision or near matches) -> "Which X?"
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

  // Zero candidates -> "No account found"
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

/**
 * Show and speak the balance for a candidate customer selected from "Which X?".
 */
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
  };
  enterConfirmingWithParchi(undoParchi);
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

    // 1. Handling confirmation responses ("yes" / "no")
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
      // If user said something else while confirming, restore parchi and keep confirming
      state.phase = STATES.CONFIRMING;
      state.parchi = previousParchi;
      state.expecting = "confirm";
      state.errorMessage = t("not_understood");
      notify();
      return;
    }

    // 2. Handling slot filling in CLARIFYING
    if (activeExpecting === "slot" && previousPending) {
      if (previousPending.intent === "QUERY_BALANCE" && res.slots?.name) {
        // Re-interpret as a full balance query now that we have the name
        state.expecting = "command";
        state.pending = null;
        await processTranscript(`${res.slots.name} baaki`, []);
        return;
      }

      const mergedSlots = {
        type: res.slots?.type || previousPending.type || null,
        amount: res.slots?.amount || previousPending.amount || null,
        name: res.slots?.name || previousPending.name || null,
      };
      const mergedCustomer =
        res.slots?.name && res.customer && res.customer.status !== "none"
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

    // 3. Standard command interpretation
    if (res.intent === "ADD_CREDIT" || res.intent === "ADD_PAYMENT") {
      state.unknownStreak = 0;
      const slots = {
        type: res.slots?.type || null,
        amount: res.slots?.amount || null,
        name: res.slots?.name || null,
      };
      const missing = computeMissingEntrySlots(slots);

      // Never treat an entry with missing slots as complete: go to CLARIFYING
      if (missing.length > 0 || (res.missing && res.missing.length > 0)) {
        const effectiveMissing = missing.length > 0 ? missing : res.missing;
        enterClarifying(
          {
            intent: res.intent,
            ...slots,
            customer: res.customer,
            spoken_text: trimmed,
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
        enterClarifying({ intent: "QUERY_BALANCE", name: null }, ["name"]);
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

    // 4. Nothing understood -> UNKNOWN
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
    } else {
      state.phase = STATES.IDLE;
      state.expecting = "command";
    }
    notify();
  }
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
      state.errorMessage = t(errorKey);
      state.statusMessage = state.errorMessage;
      state.phase = state.parchi ? STATES.CONFIRMING : STATES.IDLE;
      notify();
    },
    onEnd: () => {
      if (state.phase === STATES.LISTENING) {
        state.phase = state.parchi ? STATES.CONFIRMING : STATES.IDLE;
        notify();
      }
    },
  });

  if (!started) {
    state.phase = state.parchi ? STATES.CONFIRMING : STATES.IDLE;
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

  // If already listening, stop listening and return to previous resting state
  if (state.phase === STATES.LISTENING) {
    stopListening();
    state.phase = state.parchi ? STATES.CONFIRMING : STATES.IDLE;
    state.statusMessage = t("seal_idle");
    notify();
    return;
  }

  // Barge-in: cancel ongoing speech and immediately open the microphone
  if (isSpeaking()) {
    cancelSpeech();
  }

  if (state.phase === STATES.CONFIRMING && state.parchi) {
    beginListening("confirm");
  } else if (state.phase === STATES.CLARIFYING && state.pending) {
    beginListening("slot");
  } else {
    state.parchi = null;
    state.pending = null;
    state.answer = null;
    beginListening("command");
  }
}

/**
 * Select a candidate customer on a "near" match parchi (or choose "keep as new").
 */
export function selectParchiCandidate(candidate) {
  if (!state.parchi) {
    return;
  }
  if (candidate === null) {
    // Keep as a brand-new customer with the spoken name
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

/**
 * Pause any active listening/speaking when the user begins editing parchi fields in place.
 */
export function beginParchiInlineEdit() {
  clearPostSpeechTimer();
  stopListening();
  cancelSpeech();
  if (state.phase === STATES.LISTENING) {
    state.phase = STATES.CONFIRMING;
    notify();
  }
}

/**
 * Edit name, amount, or type in place on the parchi before saving.
 */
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

/**
 * Confirm and save the active parchi (entry or undo).
 */
export async function confirmCurrentParchi({ byVoice = false } = {}) {
  const parchi = state.parchi;
  if (!parchi || state.phase === STATES.SAVING) {
    return;
  }

  clearPostSpeechTimer();
  stopListening();
  cancelSpeech();

  // R5.2: never auto-save a "near" match if the user hasn't picked a candidate
  if (parchi.needsCandidateChoice) {
    state.phase = STATES.CONFIRMING;
    state.errorMessage = t("choose_customer_first");
    state.statusMessage = state.errorMessage;
    notify();
    speakOnly(state.errorMessage);
    return;
  }

  // R3.5: amounts above ₹1,00,000 require a button press (voice "yes" alone is not enough)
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
