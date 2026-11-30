/**
 * Browser speech synthesis, continuous speech recognition, proximity loudness gate,
 * and client-side noise filters (js/speech.js).
 *
 * Implements Items A, B, E, F2, F3:
 * - Sentence-split TTS queue (<15 s per chunk) with non-cancelling re-arming watchdog
 *   (150 ms/char + 3 s, max 40 s, reset on start & boundary).
 * - speechSynthesis.cancel() called ONLY for barge-in and language switch.
 * - Continuous SpeechRecognition reading strictly from event.resultIndex (no duplicates),
 *   custom silence end timers (1500 ms en / 2000 ms hi & ta / 2500 ms answering a question),
 *   and interim-as-final fallback if recognition closes early.
 * - Shared getUserMedia (echoCancellation, noiseSuppression, autoGainControl: false) +
 *   AnalyserNode RMS stream powering both the seal rings and the +8 dB proximity loudness gate.
 * - Client-side echo, length, duration (<400 ms), and low-confidence filters + alternative promotion.
 */

import { logDebug, setDebugNoiseState } from "./debug.js";

export const SPEECH_CONFIG = {
  // A. Speech output watchdog & sentence queue
  WATCHDOG_MS_PER_CHAR: 150,
  WATCHDOG_BASE_MS: 3_000,
  WATCHDOG_MAX_MS: 40_000,
  RECENT_SPOKEN_LIMIT: 3,

  // B. Continuous recognition utterance-end silence timers
  UTTERANCE_END_EN_MS: 1_500,
  UTTERANCE_END_INDIC_MS: 2_000,
  UTTERANCE_END_QUESTION_MS: 2_500,
  POST_SPEECH_LISTEN_DELAY_MS: 600,

  // F2. Proximity loudness gate & ambient noise floor
  CALIBRATION_MS: 1_500,
  NOISE_WINDOW_MS: 10_000,
  NOISE_UPDATE_INTERVAL_MS: 250,
  NOISE_PERCENTILE: 0.20,
  NOISE_SMOOTHING: 0.15,
  SPEECH_PAD_MS: 300,
  LOUDNESS_MIN_ABS: 0.008,
  LOUDNESS_MULTIPLIER: 2.5,
  SILENT_ANALYSER_THRESHOLD: 0.0001,

  // F3. Result filters
  MIN_TEXT_CHARS: 2,
  MIN_SPEECH_DURATION_MS: 400,
  LOW_CONF_MIN: 0.01,
  LOW_CONF_MAX: 0.45,
  LOW_CONF_MIN_TOKENS: 3,
};

const SpeechRecognitionCtor =
  window.SpeechRecognition || window.webkitSpeechRecognition || null;
const AudioCtxCtor = window.AudioContext || window.webkitAudioContext || null;

// Short-answer vocabulary exempted from the F3 low-confidence (<3 tokens) filter
const SHORT_ANSWER_VOCAB = new Set([
  "1", "2", "3", "one", "two", "three", "first", "second", "third",
  "ek", "do", "teen", "pehla", "pehli", "doosra", "dusra", "teesra",
  "एक", "दो", "तीन", "पहला", "दूसरा", "तीसरा",
  "ஒன்று", "ஒரு", "ஒண்ணு", "இரண்டு", "ரெண்டு", "மூன்று", "முதல்", "இரண்டாவது",
  "yes", "yeah", "yep", "yup", "ok", "okay", "sure", "save", "haan", "ji", "यस", "எஸ்",
  "हाँ", "हां", "हा", "जी", "ठीक", "सही", "ஆம்", "ஆமா", "சரி", "aam", "seri",
  "no", "nope", "nah", "cancel", "nahi", "nhi", "नहीं", "नही", "नहि", "नो",
  "இல்லை", "வேண்டாம்", "நோ", "illai",
  "confirm", "confirmed", "pakka", "पक्का", "कन्फर्म", "कन्फ़र्म", "உறுதி", "urudhi", "கன்ஃபர்ம்",
  "credit", "udhaar", "udhar", "उधार", "क्रेडिट", "கடன்", "கிரெடிட்", "kadan",
  "payment", "jama", "paid", "पेमेंट", "जमा", "पेड", "வரவு", "பேமெண்ட்", "பெய்ட்", "பணம்",
]);

const NATIVE_DIGITS_MAP = {
  "०": "0", "१": "1", "२": "2", "३": "3", "४": "4",
  "५": "5", "६": "6", "७": "7", "८": "8", "९": "9",
  "௦": "0", "௧": "1", "௨": "2", "௩": "3", "௪": "4",
  "௫": "5", "௬": "6", "௭": "7", "௮": "8", "௯": "9",
};

let activeRecognition = null;
let recognitionRunning = false;
let pendingStartOptions = null;
let utteranceEndTimerId = null;
let speechWatchdogId = null;
let activeQueueToken = 0;
let currentlySpeaking = false;
let availableVoices = [];
const warnedMissingVoiceLangs = new Set();

// Echo history: normalized forms of the last 3 spoken sentences + last full reply
const recentSpokenSentences = [];
let lastFullSpokenNormalized = "";

// Shared Web Audio analyser state (F2 + seal rings)
let analyserStream = null;
let analyserCtx = null;
let analyserRafId = null;
let analyserStartTime = 0;
let loudnessGateEnabled = true;
let loudnessDisableLogged = false;
let maxRmsObserved = 0;
let noiseFloor = 0.005;
let currentRms = 0;
let lastFloorCalcAt = 0;
let inSpeechSegment = false;
let speechPadUntil = 0;
let utterancePeakRms = 0;
const rmsHistory = []; // { t, rms, nonSpeech }
const audioBandListeners = new Set();
let currentBand = "0";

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

export function normalizeSpeechForComparison(text) {
  if (!text) {
    return "";
  }
  let s = String(text).normalize("NFC").toLowerCase();
  s = s.replace(/[०-९௦-௯]/g, (ch) => NATIVE_DIGITS_MAP[ch] || ch);
  s = s.replace(/(?<=\d),(?=\d)/g, "");
  s = s.replace(/[\p{P}\p{S}]+/gu, " ");
  return s.trim().replace(/\s+/g, " ");
}

function recordSpokenSentence(sentence) {
  const norm = normalizeSpeechForComparison(sentence);
  if (!norm) {
    return;
  }
  recentSpokenSentences.push(norm);
  while (recentSpokenSentences.length > SPEECH_CONFIG.RECENT_SPOKEN_LIMIT) {
    recentSpokenSentences.shift();
  }
}

function isEchoOfRecentSpeech(text) {
  const norm = normalizeSpeechForComparison(text);
  if (!norm) {
    return false;
  }
  if (lastFullSpokenNormalized && norm === lastFullSpokenNormalized) {
    return true;
  }
  return recentSpokenSentences.includes(norm);
}

export function splitIntoSentences(text) {
  const raw = String(text || "").trim();
  if (!raw) {
    return [];
  }
  const parts = raw
    .split(/(?<=[.?!।])\s+|\n+/u)
    .map((chunk) => chunk.trim())
    .filter(Boolean);
  return parts.length > 0 ? parts : [raw];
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

function computeWatchdogBudgetMs(chunkText) {
  return Math.min(
    SPEECH_CONFIG.WATCHDOG_MAX_MS,
    SPEECH_CONFIG.WATCHDOG_BASE_MS +
      String(chunkText || "").length * SPEECH_CONFIG.WATCHDOG_MS_PER_CHAR
  );
}

/**
 * Cancel speech ONLY for explicit barge-in or language switch (Item A).
 */
export function cancelSpeech(reason = "barge-in") {
  activeQueueToken += 1;
  clearSpeechWatchdog();
  const wasSpeaking =
    currentlySpeaking ||
    ("speechSynthesis" in window &&
      (window.speechSynthesis.speaking || window.speechSynthesis.pending));
  currentlySpeaking = false;

  if ("speechSynthesis" in window && wasSpeaking) {
    logDebug(`speak cancel (${reason})`);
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
 * Speak text as a sequential sentence queue without cutting off active speech (Item A):
 * - Splits text on . ? ! । and newlines so Chrome never hits its ~15 s utterance cutoff.
 * - Resets watchdog (150 ms/char + 3 s, max 40 s) on every start and boundary event.
 * - If watchdog fires while speaking or pending is true, re-arms instead of cancelling.
 * - Calls onEnd only after the entire queue has finished.
 */
export function speakText(text, language, { onStart, onEnd, onMissingVoice } = {}) {
  stopListening("before-speak");
  clearSpeechWatchdog();

  const myToken = ++activeQueueToken;
  const trimmed = String(text || "").trim();

  if (!trimmed) {
    currentlySpeaking = false;
    window.setTimeout(() => {
      if (myToken === activeQueueToken) {
        onEnd?.();
      }
    }, 20);
    return;
  }

  lastFullSpokenNormalized = normalizeSpeechForComparison(trimmed);
  const sentences = splitIntoSentences(trimmed);
  sentences.forEach(recordSpokenSentence);

  if (!("speechSynthesis" in window)) {
    if (!warnedMissingVoiceLangs.has(language)) {
      warnedMissingVoiceLangs.add(language);
      onMissingVoice?.(language);
    }
    logDebug(`speak skipped (no speechSynthesis): "${trimmed}"`);
    window.setTimeout(() => {
      if (myToken === activeQueueToken) {
        onEnd?.();
      }
    }, 50);
    return;
  }

  const voice = selectVoiceForLanguage(language);
  if (!voice) {
    if (!warnedMissingVoiceLangs.has(language)) {
      warnedMissingVoiceLangs.add(language);
      onMissingVoice?.(language);
    }
    logDebug(`speak skipped (no voice for ${language}): "${trimmed}"`);
    window.setTimeout(() => {
      if (myToken === activeQueueToken) {
        onEnd?.();
      }
    }, 50);
    return;
  }

  currentlySpeaking = true;
  onStart?.();

  let index = 0;

  const finishQueue = (why) => {
    if (myToken !== activeQueueToken) {
      return;
    }
    clearSpeechWatchdog();
    currentlySpeaking = false;
    logDebug(`speak end (${why})`);
    onEnd?.();
  };

  const speakNextSentence = () => {
    if (myToken !== activeQueueToken) {
      return;
    }
    if (index >= sentences.length) {
      finishQueue("queue complete");
      return;
    }

    const chunk = sentences[index];
    index += 1;

    const utterance = new SpeechSynthesisUtterance(chunk);
    utterance.lang = language;
    utterance.voice = voice;

    let chunkDone = false;
    const budgetMs = computeWatchdogBudgetMs(chunk);

    const completeChunk = (why) => {
      if (chunkDone || myToken !== activeQueueToken) {
        return;
      }
      chunkDone = true;
      clearSpeechWatchdog();
      if (index < sentences.length) {
        logDebug(`speak chunk end (${why}), ${sentences.length - index} left`);
        speakNextSentence();
      } else {
        finishQueue(why);
      }
    };

    const armWatchdog = () => {
      clearSpeechWatchdog();
      speechWatchdogId = window.setTimeout(() => {
        speechWatchdogId = null;
        if (chunkDone || myToken !== activeQueueToken) {
          return;
        }
        const synthSpeaking = Boolean(window.speechSynthesis.speaking);
        const synthPending = Boolean(window.speechSynthesis.pending);
        logDebug(
          `watchdog fired (speaking=${synthSpeaking}, pending=${synthPending})`
        );
        if (synthSpeaking || synthPending) {
          // Never cut off active speech — re-arm watchdog while Chrome is still speaking
          armWatchdog();
          return;
        }
        completeChunk("watchdog idle");
      }, budgetMs);
    };

    utterance.addEventListener("start", () => {
      if (myToken !== activeQueueToken) {
        return;
      }
      logDebug(`speak start: "${chunk}"`);
      armWatchdog();
    });

    utterance.addEventListener("boundary", () => {
      if (!chunkDone && myToken === activeQueueToken) {
        armWatchdog();
      }
    });

    utterance.addEventListener("end", () => {
      completeChunk("utterance end");
    });

    utterance.addEventListener("error", (ev) => {
      completeChunk(`utterance error: ${ev?.error || "unknown"}`);
    });

    armWatchdog();
    window.speechSynthesis.speak(utterance);
  };

  speakNextSentence();
}

// ---- Shared Web Audio Analyser for Seal Rings & Proximity Loudness Gate (Item F2) ----

function quantizeRmsToBand(rms) {
  if (rms < 0.015) return "0";
  if (rms < 0.04) return "1";
  if (rms < 0.085) return "2";
  if (rms < 0.15) return "3";
  return "4";
}

function notifyAudioBand(band, live) {
  if (band === currentBand && live) {
    return;
  }
  currentBand = band;
  audioBandListeners.forEach((fn) => fn(band, live));
}

export function onAudioBand(listener) {
  audioBandListeners.add(listener);
  return () => audioBandListeners.delete(listener);
}

function computePercentile(sortedValues, p) {
  if (sortedValues.length === 0) {
    return 0.005;
  }
  const idx = Math.min(
    sortedValues.length - 1,
    Math.max(0, Math.floor(sortedValues.length * p))
  );
  return sortedValues[idx];
}

function disableLoudnessGate(reason) {
  if (!loudnessGateEnabled && loudnessDisableLogged) {
    return;
  }
  loudnessGateEnabled = false;
  loudnessDisableLogged = true;
  logDebug(`loudness gate disabled: ${reason}`);
  setDebugNoiseState({ gateEnabled: false, calibrating: false }, { force: true });
}

export async function startAudioMonitor() {
  if (analyserCtx && analyserStream) {
    return true;
  }
  if (!AudioCtxCtor || !navigator.mediaDevices?.getUserMedia) {
    disableLoudnessGate("analyser unavailable");
    return false;
  }
  // Avoid dual-stream hardware contention with webkitSpeechRecognition on Android
  if (/Android/i.test(navigator.userAgent || "")) {
    disableLoudnessGate("disabled on Android mic share");
    return false;
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: false,
      },
    });
    const ctx = new AudioCtxCtor();
    const source = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    analyser.smoothingTimeConstant = 0.65;
    source.connect(analyser);

    const samples = new Uint8Array(analyser.fftSize);
    analyserStream = stream;
    analyserCtx = ctx;
    analyserStartTime = performance.now();
    maxRmsObserved = 0;
    rmsHistory.length = 0;
    loudnessGateEnabled = true;
    loudnessDisableLogged = false;

    const sampleFrame = () => {
      if (!analyserCtx) {
        return;
      }
      analyser.getByteTimeDomainData(samples);
      let sumSq = 0;
      for (let i = 0; i < samples.length; i += 1) {
        const norm = (samples[i] - 128) / 128;
        sumSq += norm * norm;
      }
      const rms = Math.sqrt(sumSq / samples.length);
      currentRms = rms;
      if (rms > maxRmsObserved) {
        maxRmsObserved = rms;
      }

      const now = performance.now();
      const elapsedSinceStart = now - analyserStartTime;

      // If analyser reads digital silence for the session, disable loudness gate (F2)
      if (
        loudnessGateEnabled &&
        elapsedSinceStart > SPEECH_CONFIG.CALIBRATION_MS &&
        maxRmsObserved < SPEECH_CONFIG.SILENT_ANALYSER_THRESHOLD
      ) {
        disableLoudnessGate("analyser reading silence");
      }

      const inCountedSpeech = inSpeechSegment || now <= speechPadUntil;
      if (inCountedSpeech && rms > utterancePeakRms) {
        utterancePeakRms = rms;
      }

      const nonSpeech = !inCountedSpeech && !currentlySpeaking;
      rmsHistory.push({ t: now, rms, nonSpeech });

      const cutoff = now - SPEECH_CONFIG.NOISE_WINDOW_MS;
      while (rmsHistory.length > 0 && rmsHistory[0].t < cutoff) {
        rmsHistory.shift();
      }

      const isCalibrating = elapsedSinceStart < SPEECH_CONFIG.CALIBRATION_MS;
      if (
        isCalibrating ||
        now - lastFloorCalcAt >= SPEECH_CONFIG.NOISE_UPDATE_INTERVAL_MS
      ) {
        lastFloorCalcAt = now;
        const quietVals = rmsHistory
          .filter((item) => item.nonSpeech)
          .map((item) => item.rms)
          .sort((a, b) => a - b);

        if (quietVals.length >= 4) {
          const pVal = computePercentile(
            quietVals,
            SPEECH_CONFIG.NOISE_PERCENTILE
          );
          if (isCalibrating) {
            noiseFloor = pVal;
          } else {
            noiseFloor =
              noiseFloor * (1 - SPEECH_CONFIG.NOISE_SMOOTHING) +
              pVal * SPEECH_CONFIG.NOISE_SMOOTHING;
          }
        }
      }

      const band = quantizeRmsToBand(rms);
      notifyAudioBand(band, true);
      setDebugNoiseState({
        floor: noiseFloor,
        level: rms,
        gateEnabled: loudnessGateEnabled,
        calibrating: isCalibrating,
      });

      analyserRafId = window.requestAnimationFrame(sampleFrame);
    };

    analyserRafId = window.requestAnimationFrame(sampleFrame);
    return true;
  } catch (err) {
    disableLoudnessGate(`getUserMedia failed (${err?.name || "error"})`);
    return false;
  }
}

export function stopAudioMonitor() {
  if (analyserRafId !== null) {
    window.cancelAnimationFrame(analyserRafId);
    analyserRafId = null;
  }
  if (analyserStream) {
    analyserStream.getTracks().forEach((tr) => {
      try {
        tr.stop();
      } catch {
        // Ignore stop error
      }
    });
    analyserStream = null;
  }
  if (analyserCtx) {
    const ctx = analyserCtx;
    analyserCtx = null;
    ctx.close().catch(() => {});
  }
  currentRms = 0;
  notifyAudioBand("0", false);
}

export function getNoiseTelemetry() {
  return {
    floor: noiseFloor,
    level: currentRms,
    gateEnabled: loudnessGateEnabled,
  };
}

// ---- Continuous SpeechRecognition & Result Filters (Items B, F2, F3) ----

function clearUtteranceEndTimer() {
  if (utteranceEndTimerId !== null) {
    window.clearTimeout(utteranceEndTimerId);
    utteranceEndTimerId = null;
  }
}

function getUtteranceEndTimeoutMs(language, expecting) {
  if (expecting && expecting !== "command") {
    return SPEECH_CONFIG.UTTERANCE_END_QUESTION_MS;
  }
  if (language === "hi-IN" || language === "ta-IN") {
    return SPEECH_CONFIG.UTTERANCE_END_INDIC_MS;
  }
  return SPEECH_CONFIG.UTTERANCE_END_EN_MS;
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

function isShortVocabAllowed(normText, expecting) {
  const isWaitingShort =
    expecting === "confirm" ||
    expecting === "large_confirm" ||
    expecting === "slot_type" ||
    expecting === "slot_amount" ||
    expecting === "choose" ||
    expecting === "slot";
  if (!isWaitingShort) {
    return false;
  }
  if (/^\d+$/.test(normText)) {
    return true;
  }
  const tokens = normText.split(/\s+/).filter(Boolean);
  return tokens.length > 0 && tokens.every((t) => SHORT_ANSWER_VOCAB.has(t));
}

function peakRmsInRecentWindow(sinceTime, untilTime) {
  let peak = 0;
  for (let i = 0; i < rmsHistory.length; i += 1) {
    const item = rmsHistory[i];
    if (item.t >= sinceTime && item.t <= untilTime && item.rms > peak) {
      peak = item.rms;
    }
  }
  return peak;
}

export function stopListening(reason = "manual") {
  pendingStartOptions = null;
  clearUtteranceEndTimer();
  inSpeechSegment = false;
  if (activeRecognition) {
    const rec = activeRecognition;
    activeRecognition = null;
    logDebug(`rec stop (${reason})`);
    try {
      rec.stop();
    } catch {
      // Ignore if already stopped
    }
  }
}

function launchRecognitionInstance(options) {
  const {
    language,
    expecting = "command",
    onStart,
    onInterim,
    onFinal,
    onFilteredOut,
    onError,
    onEnd,
  } = options;

  const recognition = new SpeechRecognitionCtor();
  activeRecognition = recognition;
  recognitionRunning = true;
  recognition.lang = language;
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.maxAlternatives = 3;

  const finalSegments = [];
  const alt1Segments = [];
  const alt2Segments = [];
  const confSegments = [];
  let currentInterim = "";

  let speechStartAt = 0;
  let speechEndAt = 0;
  let firstResultAt = 0;
  let lastResultAt = 0;
  let deliveredOutcome = false;

  utterancePeakRms = 0;
  inSpeechSegment = false;
  speechPadUntil = 0;

  const silenceBudgetMs = getUtteranceEndTimeoutMs(language, expecting);

  const armUtteranceEndTimer = () => {
    clearUtteranceEndTimer();
    utteranceEndTimerId = window.setTimeout(() => {
      utteranceEndTimerId = null;
      if (activeRecognition === recognition) {
        logDebug(`rec silence timer (${silenceBudgetMs}ms) -> stop()`);
        try {
          recognition.stop();
        } catch {
          // Ignore stop errors
        }
      }
    }, silenceBudgetMs);
  };

  recognition.addEventListener("start", () => {
    logDebug(`rec start (${language}, exp=${expecting})`);
    onStart?.();
  });

  recognition.addEventListener("speechstart", () => {
    const now = performance.now();
    if (speechStartAt === 0) {
      speechStartAt = now;
      const prePadPeak = peakRmsInRecentWindow(
        now - SPEECH_CONFIG.SPEECH_PAD_MS,
        now
      );
      if (prePadPeak > utterancePeakRms) {
        utterancePeakRms = prePadPeak;
      }
    }
    inSpeechSegment = true;
  });

  recognition.addEventListener("speechend", () => {
    const now = performance.now();
    speechEndAt = now;
    inSpeechSegment = false;
    speechPadUntil = now + SPEECH_CONFIG.SPEECH_PAD_MS;
  });

  recognition.addEventListener("result", (event) => {
    const now = performance.now();
    if (firstResultAt === 0) {
      firstResultAt = now;
      if (speechStartAt === 0) {
        const prePeak = peakRmsInRecentWindow(
          now - 800,
          now
        );
        if (prePeak > utterancePeakRms) {
          utterancePeakRms = prePeak;
        }
      }
    }
    lastResultAt = now;
    inSpeechSegment = true;
    speechPadUntil = now + SPEECH_CONFIG.SPEECH_PAD_MS;

    // Strictly process from event.resultIndex only (Item B — no re-appending, no duplicates)
    currentInterim = "";
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const res = event.results[i];
      const topText = (res[0]?.transcript || "").trim();
      if (res.isFinal) {
        finalSegments[i] = topText;
        confSegments[i] =
          typeof res[0]?.confidence === "number" ? res[0].confidence : 0;
        alt1Segments[i] = (res[1]?.transcript || topText).trim();
        alt2Segments[i] = (res[2]?.transcript || topText).trim();
        logDebug(
          `rec final[${i}]: "${topText}" (conf=${confSegments[i].toFixed(2)})`
        );
      } else if (topText) {
        currentInterim += (currentInterim ? " " : "") + topText;
      }
    }

    const accumulatedFinal = finalSegments.filter(Boolean).join(" ").trim();
    if (currentInterim) {
      logDebug(`rec interim: "${currentInterim}"`);
    }
    onInterim?.(currentInterim, accumulatedFinal);

    armUtteranceEndTimer();
  });

  recognition.addEventListener("error", (event) => {
    clearUtteranceEndTimer();
    inSpeechSegment = false;
    if (deliveredOutcome) {
      return;
    }
    if (event.error === "aborted") {
      logDebug("rec error (aborted)");
      return;
    }
    logDebug(`rec error (${event.error})`);

    // If Chrome reports no-speech or ends after capturing interim/final words, salvage them on `end`
    const hasAnyWords =
      finalSegments.some(Boolean) || Boolean(currentInterim.trim());
    if (event.error === "no-speech" && hasAnyWords) {
      return;
    }

    deliveredOutcome = true;
    const key = mapRecognitionError(event.error);
    onError?.(key);
  });

  recognition.addEventListener("end", () => {
    clearUtteranceEndTimer();
    inSpeechSegment = false;
    recognitionRunning = false;
    if (activeRecognition === recognition) {
      activeRecognition = null;
    }
    logDebug("rec end");

    if (pendingStartOptions) {
      const nextOpts = pendingStartOptions;
      pendingStartOptions = null;
      launchRecognitionInstance(nextOpts);
      return;
    }

    if (deliveredOutcome) {
      onEnd?.();
      return;
    }

    // Item B: combine accumulated final segments + any trailing interim text
    const fullPrimary = [
      finalSegments.filter(Boolean).join(" ").trim(),
      currentInterim.trim(),
    ]
      .filter(Boolean)
      .join(" ")
      .trim();

    if (!fullPrimary) {
      deliveredOutcome = true;
      onError?.("no_speech");
      onEnd?.();
      return;
    }

    const alt1Full = [
      alt1Segments.filter(Boolean).join(" ").trim(),
      currentInterim.trim(),
    ]
      .filter(Boolean)
      .join(" ")
      .trim();
    const alt2Full = [
      alt2Segments.filter(Boolean).join(" ").trim(),
      currentInterim.trim(),
    ]
      .filter(Boolean)
      .join(" ")
      .trim();

    const rawAlts = [];
    for (const candidateAlt of [alt1Full, alt2Full]) {
      if (
        candidateAlt &&
        candidateAlt !== fullPrimary &&
        !rawAlts.includes(candidateAlt)
      ) {
        rawAlts.push(candidateAlt);
      }
    }

    const validConfs = confSegments.filter((c) => typeof c === "number" && c > 0);
    const primaryConf =
      validConfs.length > 0
        ? validConfs.reduce((a, b) => a + b, 0) / validConfs.length
        : 0;

    // ---- Apply F2 & F3 noise/echo/duration/confidence filters before calling API ----
    const now = performance.now();
    const endRef = speechEndAt > 0 ? speechEndAt : lastResultAt || now;
    if (analyserCtx && (speechStartAt > 0 || firstResultAt > 0)) {
      const startRef = speechStartAt > 0 ? speechStartAt : firstResultAt;
      const windowPeak = peakRmsInRecentWindow(
        startRef - SPEECH_CONFIG.SPEECH_PAD_MS,
        endRef + SPEECH_CONFIG.SPEECH_PAD_MS
      );
      if (windowPeak > utterancePeakRms) {
        utterancePeakRms = windowPeak;
      }
    }

    // 1. Speech duration check (< 400 ms when speechStartAt was observed)
    const durationMs =
      speechStartAt > 0 && endRef >= speechStartAt ? endRef - speechStartAt : 0;
    if (
      speechStartAt > 0 &&
      durationMs > 0 &&
      durationMs < SPEECH_CONFIG.MIN_SPEECH_DURATION_MS
    ) {
      deliveredOutcome = true;
      logDebug(
        `rejected: speech duration ${Math.round(durationMs)}ms < ${SPEECH_CONFIG.MIN_SPEECH_DURATION_MS}ms`
      );
      onFilteredOut?.("short_duration");
      onEnd?.();
      return;
    }

    // 2. Proximity loudness gate (F2)
    if (analyserCtx && loudnessGateEnabled) {
      const minRequired = Math.max(
        SPEECH_CONFIG.LOUDNESS_MIN_ABS,
        noiseFloor * SPEECH_CONFIG.LOUDNESS_MULTIPLIER
      );
      if (utterancePeakRms < minRequired) {
        deliveredOutcome = true;
        logDebug(
          `rejected: too quiet, peak ${utterancePeakRms.toFixed(3)} vs floor ${noiseFloor.toFixed(3)}`
        );
        onFilteredOut?.("too_quiet");
        onEnd?.();
        return;
      }
    }

    // 3. Candidate-level echo, length (<2 chars), and low-confidence filters (with alternative promotion)
    const allCandidates = [
      { text: fullPrimary, conf: primaryConf },
      ...rawAlts.map((tStr) => ({ text: tStr, conf: 0 })),
    ];

    const passingCandidates = [];
    let lastRejectReason = "filtered";

    for (const cand of allCandidates) {
      const norm = normalizeSpeechForComparison(cand.text);
      const compactLen = norm.replace(/\s+/g, "").length;
      const singleDigitAllowed =
        compactLen === 1 && isShortVocabAllowed(norm, expecting);

      if (compactLen < SPEECH_CONFIG.MIN_TEXT_CHARS && !singleDigitAllowed) {
        lastRejectReason = `too short ("${cand.text}")`;
        continue;
      }

      if (isEchoOfRecentSpeech(cand.text)) {
        lastRejectReason = `echo of app speech ("${cand.text}")`;
        continue;
      }

      const tokenCount = norm.split(/\s+/).filter(Boolean).length;
      if (
        cand.conf >= SPEECH_CONFIG.LOW_CONF_MIN &&
        cand.conf <= SPEECH_CONFIG.LOW_CONF_MAX &&
        tokenCount < SPEECH_CONFIG.LOW_CONF_MIN_TOKENS &&
        !isShortVocabAllowed(norm, expecting)
      ) {
        lastRejectReason = `low confidence (${cand.conf.toFixed(2)}, ${tokenCount} tokens)`;
        continue;
      }

      passingCandidates.push(cand.text);
    }

    if (passingCandidates.length === 0) {
      deliveredOutcome = true;
      logDebug(`rejected: ${lastRejectReason}`);
      onFilteredOut?.(lastRejectReason);
      onEnd?.();
      return;
    }

    deliveredOutcome = true;
    const chosenPrimary = passingCandidates[0];
    const chosenAlts = passingCandidates.slice(1);
    onInterim?.("", chosenPrimary);
    onFinal?.(chosenPrimary, chosenAlts);
    onEnd?.();
  });

  try {
    recognition.start();
    return true;
  } catch (err) {
    clearUtteranceEndTimer();
    recognitionRunning = false;
    activeRecognition = null;
    logDebug(`rec start threw (${err?.message || "error"})`);
    onError?.("mic_blocked");
    return false;
  }
}

/**
 * Start a continuous SpeechRecognition session.
 * Never calls recognition.start() while another instance is still running.
 */
export function startListening(options) {
  if (!SpeechRecognitionCtor) {
    options?.onError?.("no_chrome");
    return false;
  }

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
