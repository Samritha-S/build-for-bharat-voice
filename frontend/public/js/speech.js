/**
 * Browser speech recognition and speech synthesis wrapper (speech.js).
 *
 * - SpeechRecognition with interimResults=true, maxAlternatives=3, continuous=false
 * - 8-second silence timeout when no speech is detected
 * - Maps recognition error codes to locale message keys
 * - Voice selection for speechSynthesis (exact lang match, then primary subtag)
 * - Re-checks available voices on `voiceschanged`
 * - Calls `speechSynthesis.cancel()` before speaking any new utterance
 * - Emits a one-time notice per language if no matching TTS voice is installed
 */

const SILENCE_TIMEOUT_MS = 8_000;

const SpeechRecognitionCtor =
  window.SpeechRecognition || window.webkitSpeechRecognition || null;

let activeRecognition = null;
let silenceTimerId = null;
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

/**
 * Find the best installed speechSynthesis voice for a BCP-47 language tag.
 */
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

export function cancelSpeech() {
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
}

export function isSpeaking() {
  if (!("speechSynthesis" in window)) {
    return false;
  }
  return Boolean(window.speechSynthesis.speaking || window.speechSynthesis.pending);
}

/**
 * Speak text in the given language.
 *
 * - Cancels any current speech first.
 * - If no matching voice is installed for `language`, runs in text-only reply mode,
 *   calls `onMissingVoice(language)` once per language, and invokes `onEnd()` shortly after.
 */
export function speakText(text, language, { onEnd, onMissingVoice } = {}) {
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
    onEnd?.();
  };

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

/**
 * Start a single-utterance SpeechRecognition session.
 */
export function startListening({
  language,
  onStart,
  onInterim,
  onFinal,
  onError,
  onEnd,
}) {
  if (!SpeechRecognitionCtor) {
    onError?.("no_chrome");
    return false;
  }

  stopListening();
  cancelSpeech();

  const recognition = new SpeechRecognitionCtor();
  activeRecognition = recognition;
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
    if (activeRecognition === recognition) {
      activeRecognition = null;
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
    activeRecognition = null;
    onError?.("mic_blocked");
    return false;
  }
}
