/**
 * Browser speech recognition and speech synthesis wrapper (speech.js).
 *
 * Implements the session guards in specs/voice-first-addendum.md section 3.1:
 * - Never calls `recognition.start()` while an instance is already running;
 *   waits for the previous instance's `end` event first.
 * - Never listens while speaking (`speakText` stops listening before speaking).
 * - Speech watchdog timer (80 ms per char, max 8 s) for the Chrome utterance
 *   `end`-event bug.
 * - 8-second per-turn silence timeout.
 * - Voice selection for speechSynthesis with primary-subtag fallback and
 *   one-time missing-voice notice per language.
 */

const SILENCE_TIMEOUT_MS = 8_000;
const WATCHDOG_MS_PER_CHAR = 80;
const WATCHDOG_MIN_MS = 1_200;
const WATCHDOG_MAX_MS = 8_000;

const SpeechRecognitionCtor =
  window.SpeechRecognition || window.webkitSpeechRecognition || null;

let activeRecognition = null;
let recognitionRunning = false;
let pendingStartOptions = null;
let silenceTimerId = null;
let speechWatchdogId = null;
let currentlySpeaking = false;
let availableVoices = [];
const warnedMissingVoiceLangs = new Set();

function refreshVoices() {
  if (!("speechSynthesis" in window)) {
    availableVoices = [];
    return;
  }
  availableVoices = window.speechSynthesis.getVoices() || [];
}

if ("speechSynthesis" in window) {
  refreshVoices();
  window.speechSynthesis.addEventListener("voiceschanged", refreshVoices);
}

export function isSpeechRecognitionSupported() {
  return Boolean(SpeechRecognitionCtor);
}

function normalizeLangTag(tag) {
  return String(tag || "")
    .trim()
    .replaceAll("_", "-")
    .toLowerCase();
}

export function selectVoiceForLanguage(language) {
  refreshVoices();
  if (!availableVoices.length) {
    return null;
  }

  const target = normalizeLangTag(language);
  const primary = target.split("-")[0];

  const exact = availableVoices.find((v) => normalizeLangTag(v.lang) === target);
  if (exact) {
    return exact;
  }

  const subtag = availableVoices.find((v) => {
    const vLang = normalizeLangTag(v.lang);
    return vLang === primary || vLang.startsWith(`${primary}-`);
  });
  return subtag || null;
}

function clearSpeechWatchdog() {
  if (speechWatchdogId !== null) {
    window.clearTimeout(speechWatchdogId);
    speechWatchdogId = null;
  }
}

export function cancelSpeech() {
  clearSpeechWatchdog();
  currentlySpeaking = false;
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
}

export function isSpeaking() {
  if (currentlySpeaking) {
    return true;
  }
  if (!("speechSynthesis" in window)) {
    return false;
  }
  return Boolean(window.speechSynthesis.speaking || window.speechSynthesis.pending);
}

/**
 * Speak text in the given language with a watchdog timer.
 *
 * - Stops any open microphone first so the app never listens while speaking.
 * - Starts a watchdog timer (80 ms/char, max 8 s) in case Chrome drops the `end` event.
 */
export function speakText(text, language, { onStart, onEnd, onMissingVoice } = {}) {
  stopListening();
  cancelSpeech();

  if (!text || !("speechSynthesis" in window)) {
    if (!warnedMissingVoiceLangs.has(language)) {
      warnedMissingVoiceLangs.add(language);
      onMissingVoice?.(language);
    }
    window.setTimeout(() => onEnd?.(), 50);
    return;
  }

  const voice = selectVoiceForLanguage(language);
  if (!voice) {
    if (!warnedMissingVoiceLangs.has(language)) {
      warnedMissingVoiceLangs.add(language);
      onMissingVoice?.(language);
    }
    window.setTimeout(() => onEnd?.(), 50);
    return;
  }

  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = language;
  utterance.voice = voice;

  let finished = false;
  const finishOnce = () => {
    if (finished) {
      return;
    }
    finished = true;
    currentlySpeaking = false;
    clearSpeechWatchdog();
    onEnd?.();
  };

  const watchdogMs = Math.min(
    WATCHDOG_MAX_MS,
    Math.max(WATCHDOG_MIN_MS, String(text).length * WATCHDOG_MS_PER_CHAR)
  );
  speechWatchdogId = window.setTimeout(() => {
    speechWatchdogId = null;
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    finishOnce();
  }, watchdogMs);

  currentlySpeaking = true;
  onStart?.();

  utterance.addEventListener("end", finishOnce);
  utterance.addEventListener("error", finishOnce);

  window.speechSynthesis.speak(utterance);
}

function clearSilenceTimer() {
  if (silenceTimerId !== null) {
    window.clearTimeout(silenceTimerId);
    silenceTimerId = null;
  }
}

function mapRecognitionError(errorCode) {
  switch (errorCode) {
    case "not-allowed":
    case "service-not-allowed":
    case "audio-capture":
      return "mic_blocked";
    case "no-speech":
      return "no_speech";
    case "network":
      return "network_error";
    case "language-not-supported":
      return "no_chrome";
    default:
      return "no_speech";
  }
}

export function stopListening() {
  pendingStartOptions = null;
  clearSilenceTimer();
  if (activeRecognition) {
    const rec = activeRecognition;
    activeRecognition = null;
    try {
      rec.stop();
    } catch {
      // Ignore if already stopped
    }
  }
}

function launchRecognitionInstance(options) {
  const { language, onStart, onInterim, onFinal, onError, onEnd } = options;

  const recognition = new SpeechRecognitionCtor();
  activeRecognition = recognition;
  recognitionRunning = true;
  recognition.lang = language;
  recognition.interimResults = true;
  recognition.maxAlternatives = 3;
  recognition.continuous = false;

  let heardAnySpeech = false;
  let finalDelivered = false;
  let errorDelivered = false;
  let latestFinalText = "";
  let latestAlternatives = [];

  const triggerSilenceTimeout = () => {
    silenceTimerId = null;
    if (!heardAnySpeech && activeRecognition === recognition) {
      errorDelivered = true;
      activeRecognition = null;
      try {
        recognition.abort();
      } catch {
        // Ignore abort errors
      }
      onError?.("no_speech");
    }
  };

  recognition.addEventListener("start", () => {
    clearSilenceTimer();
    silenceTimerId = window.setTimeout(triggerSilenceTimeout, SILENCE_TIMEOUT_MS);
    onStart?.();
  });

  recognition.addEventListener("result", (event) => {
    heardAnySpeech = true;
    clearSilenceTimer();

    let interimTranscript = "";
    let finalTranscript = "";
    const alternatives = [];

    for (let i = 0; i < event.results.length; i += 1) {
      const result = event.results[i];
      const topTranscript = result[0]?.transcript || "";
      if (result.isFinal) {
        finalTranscript += topTranscript;
        for (let a = 1; a < result.length; a += 1) {
          const altText = result[a]?.transcript?.trim();
          if (altText) {
            alternatives.push(altText);
          }
        }
      } else {
        interimTranscript += topTranscript;
      }
    }

    if (interimTranscript.trim()) {
      onInterim?.(interimTranscript.trim(), finalTranscript.trim());
    }

    if (finalTranscript.trim()) {
      latestFinalText = finalTranscript.trim();
      latestAlternatives = alternatives;
      onInterim?.("", latestFinalText);
    }
  });

  recognition.addEventListener("error", (event) => {
    clearSilenceTimer();
    if (errorDelivered) {
      return;
    }
    if (event.error === "aborted") {
      return;
    }
    errorDelivered = true;
    const key = mapRecognitionError(event.error);
    onError?.(key);
  });

  recognition.addEventListener("end", () => {
    clearSilenceTimer();
    recognitionRunning = false;
    if (activeRecognition === recognition) {
      activeRecognition = null;
    }

    // If a new startListening was queued while the old instance was shutting down,
    // launch it now after `end` has fired.
    if (pendingStartOptions) {
      const nextOpts = pendingStartOptions;
      pendingStartOptions = null;
      launchRecognitionInstance(nextOpts);
      return;
    }

    if (!errorDelivered && !finalDelivered) {
      if (latestFinalText) {
        finalDelivered = true;
        onFinal?.(latestFinalText, latestAlternatives);
      } else {
        onError?.("no_speech");
      }
    }
    onEnd?.();
  });

  try {
    recognition.start();
    return true;
  } catch {
    clearSilenceTimer();
    recognitionRunning = false;
    activeRecognition = null;
    onError?.("mic_blocked");
    return false;
  }
}

/**
 * Start a single-utterance SpeechRecognition session.
 * Never calls `recognition.start()` while another instance is still running.
 */
export function startListening(options) {
  if (!SpeechRecognitionCtor) {
    options?.onError?.("no_chrome");
    return false;
  }

  cancelSpeech();

  if (recognitionRunning) {
    pendingStartOptions = options;
    if (activeRecognition) {
      const rec = activeRecognition;
      activeRecognition = null;
      try {
        rec.stop();
      } catch {
        // Wait for end event
      }
    }
    return true;
  }

  return launchRecognitionInstance(options);
}
