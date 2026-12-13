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

import { fetchVoiceSpeechBlob } from "./api.js";
import { logDebug, setDebugNoiseState } from "./debug.js";
import { getBrowserLocale, getSpeechRecognitionLocale } from "./language-registry.js";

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
  typeof window !== "undefined"
    ? window.SpeechRecognition || window.webkitSpeechRecognition || null
    : null;
const AudioCtxCtor =
  typeof window !== "undefined"
    ? window.AudioContext || window.webkitAudioContext || null
    : null;

// Short-answer vocabulary exempted from the F3 low-confidence (<3 tokens) filter
const SHORT_ANSWER_VOCAB = new Set([
  "1", "2", "3", "one", "two", "three", "first", "second", "third",
  "ek", "do", "teen", "pehla", "pehli", "doosra", "dusra", "teesra",
  "एक", "दो", "तीन", "पहला", "दूसरा", "तीसरा",
  "हो", "नाही", "नको", "पक्के", "एक", "दोन", "तीन",
  "ஒன்று", "ஒரு", "ஒண்ணு", "இரண்டு", "ரெண்டு", "மூன்று", "முதல்", "இரண்டாவது",
  "হ্যাঁ", "না", "ঠিক", "এক", "দুই", "তিন", "নিশ্চিত", "বাতিল", "বাকি", "জমা",
  "હા", "ના", "પાક્કું", "એક", "બે", "ત્રણ", "ઉધાર", "જમા", "રદ",
  "ಹೌದು", "ಇಲ್ಲ", "ಸರಿ", "ಒಂದು", "ಎರಡು", "ಮೂರು", "ಸಾಲ", "ಜಮಾ", "ರದ್ದು",
  "അതെ", "ശരി", "വേണ്ട", "ഒന്ന്", "രണ്ട്", "മൂന്ന്", "കടം", "ജമാ", "റദ്ദാക്കുക",
  "ହଁ", "ନା", "ଠିକ୍", "ଏକ", "ଦୁଇ", "ତିନି", "ଉଧାର", "ଜମା", "ବାତିଲ୍",
  "ਹਾਂ", "ਨਹੀਂ", "ਠੀਕ", "ਇੱਕ", "ਦੋ", "ਤਿੰਨ", "ਉਧਾਰ", "ਜਮ੍ਹਾ", "ਰੱਦ",
  "అవును", "కాదు", "సరే", "ఒకటి", "రెండు", "మూడు", "అప్పు", "జమ", "రద్దు",
  "yes", "yeah", "yep", "yup", "ok", "okay", "sure", "save", "haan", "ji", "यस", "எஸ்",
  "हाँ", "हां", "हा", "जी", "ठीक", "सही", "ஆம்", "ஆமா", "சரி", "aam", "seri",
  "no", "nope", "nah", "cancel", "nahi", "nhi", "नहीं", "नही", "नहि", "नो",
  "இல்லை", "வேண்டாம்", "நோ", "illai",
  "confirm", "confirmed", "pakka", "पक्का", "कन्फर्म", "कन्फ़र्म", "உறுதி", "urudhi", "கன்ஃபர்ம்",
  "credit", "udhaar", "udhar", "उधार", "क्रेडिट", "கடன்", "கிரெடிட்", "kadan",
  "payment", "jama", "paid", "पेमेंट", "जमा", "पेड", "வரவு", "பேமெண்ட்", "பெய்ட்", "பணம்",
]);

const NATIVE_DIGITS_MAP = {
  // Devanagari (hi, mr)
  "०": "0", "१": "1", "२": "2", "३": "3", "४": "4",
  "५": "5", "६": "6", "७": "7", "८": "8", "९": "9",
  // Bengali (bn)
  "০": "0", "১": "1", "২": "2", "৩": "3", "৪": "4",
  "৫": "5", "৬": "6", "৭": "7", "৮": "8", "৯": "9",
  // Gurmukhi (pa)
  "੦": "0", "੧": "1", "੨": "2", "੩": "3", "੪": "4",
  "੫": "5", "੬": "6", "੭": "7", "੮": "8", "੯": "9",
  // Gujarati (gu)
  "૦": "0", "૧": "1", "૨": "2", "૩": "3", "૪": "4",
  "૫": "5", "૬": "6", "૭": "7", "૮": "8", "૯": "9",
  // Odia (od)
  "୦": "0", "୧": "1", "୨": "2", "୩": "3", "୪": "4",
  "୫": "5", "୬": "6", "୭": "7", "୮": "8", "୯": "9",
  // Tamil (ta)
  "௦": "0", "௧": "1", "௨": "2", "௩": "3", "௪": "4",
  "௫": "5", "௬": "6", "௭": "7", "௮": "8", "௯": "9",
  // Telugu (te)
  "౦": "0", "౧": "1", "౨": "2", "౩": "3", "౪": "4",
  "౫": "5", "౬": "6", "౭": "7", "౮": "8", "౯": "9",
  // Kannada (kn)
  "೦": "0", "೧": "1", "೨": "2", "೩": "3", "೪": "4",
  "೫": "5", "೬": "6", "೭": "7", "೮": "8", "೯": "9",
  // Malayalam (ml)
  "൦": "0", "൧": "1", "൨": "2", "൩": "3", "൪": "4",
  "൫": "5", "൬": "6", "൭": "7", "൮": "8", "൯": "9",
};

let activeRecognition = null;
let recognitionRunning = false;
let pendingStartOptions = null;
let utteranceEndTimerId = null;
let speechWatchdogId = null;
let activeQueueToken = 0;
let currentlySpeaking = false;
let activeAudioEl = null;
let sharedTtsAudioEl = null;
let audioPlaybackUnlocked = false;
let activeAudioUrl = "";
let playbackStallTimerId = null;
let lastTtsBlobRecord = null;
let lastTtsDiagnostics = {
  provider: null,
  status: "idle",
  bytes: 0,
  played: false,
  autoplayBlocked: false,
  error: null,
  updatedAt: null,
};
const ttsAudioCache = new Map();
const MAX_TTS_CACHE_ITEMS = 12;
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

export function getOnDeviceCapabilities() {
  const speechSupported = Boolean(SpeechRecognitionCtor);
  const proto = speechSupported ? SpeechRecognitionCtor.prototype : null;
  const supportsProcessLocally = Boolean(proto && "processLocally" in proto);
  const supportsAvailable = Boolean(
    speechSupported && typeof SpeechRecognitionCtor.available === "function"
  );
  const supportsInstall = Boolean(
    speechSupported && typeof SpeechRecognitionCtor.install === "function"
  );
  return {
    speechSupported,
    supportsProcessLocally,
    supportsAvailable,
    supportsInstall,
    supportsOnDevice: supportsProcessLocally && supportsAvailable,
  };
}

function normalizeAvailabilityResult(raw) {
  const val = String(raw || "").trim().toLowerCase();
  if (val === "available" || val === "readily") {
    return "available";
  }
  if (val === "downloadable" || val === "after-download") {
    return "downloadable";
  }
  if (val === "downloading") {
    return "downloading";
  }
  return "unavailable";
}

const OFFLINE_AVAILABILITY_TIMEOUT_MS = 2_000;

export async function checkOfflineLanguageAvailability(lang) {
  const caps = getOnDeviceCapabilities();
  if (!caps.supportsOnDevice) {
    return "unsupported";
  }
  const speechLang = getSpeechRecognitionLocale(lang);
  let timerId = null;
  try {
    const res = await Promise.race([
      SpeechRecognitionCtor.available({
        langs: [speechLang],
        processLocally: true,
      }),
      new Promise((resolve) => {
        timerId = window.setTimeout(
          () => resolve("unavailable"),
          OFFLINE_AVAILABILITY_TIMEOUT_MS
        );
      }),
    ]);
    return normalizeAvailabilityResult(res);
  } catch {
    return "unavailable";
  } finally {
    if (timerId !== null) {
      window.clearTimeout(timerId);
    }
  }
}

export async function installOfflineLanguagePack(lang) {
  const caps = getOnDeviceCapabilities();
  if (!caps.supportsOnDevice || !caps.supportsInstall) {
    return { installed: false, status: "unsupported" };
  }
  const speechLang = getSpeechRecognitionLocale(lang);
  try {
    const ok = await SpeechRecognitionCtor.install({
      langs: [speechLang],
      processLocally: true,
    });
    const verifiedStatus = await checkOfflineLanguageAvailability(lang);
    return {
      installed: Boolean(ok) && verifiedStatus === "available",
      status: verifiedStatus,
    };
  } catch {
    const verifiedStatus = await checkOfflineLanguageAvailability(lang);
    return { installed: false, status: verifiedStatus };
  }
}

export function normalizeSpeechForComparison(text) {
  if (!text) {
    return "";
  }
  let s = String(text).normalize("NFC").toLowerCase();
  s = s.replace(/[०-९০-৯੦-੯૦-૯୦-୯௦-௯౦-౯೦-೯൦-൯]/g, (ch) => NATIVE_DIGITS_MAP[ch] || ch);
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

  const target = normalizeLangTag(getBrowserLocale(language));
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

function clearPlaybackStallTimer() {
  if (playbackStallTimerId !== null) {
    window.clearTimeout(playbackStallTimerId);
    playbackStallTimerId = null;
  }
}

function getOrCreateSharedAudioEl() {
  if (sharedTtsAudioEl) return sharedTtsAudioEl;
  if (typeof Audio === "undefined") return null;
  const el = new Audio();
  el.preload = "auto";
  try {
    el.playsInline = true;
  } catch {
    // Ignore in environments without playsInline property
  }
  sharedTtsAudioEl = el;
  return el;
}

let silentUnlockBlobUrl = "";

function getSilentUnlockBlobUrl() {
  if (silentUnlockBlobUrl) return silentUnlockBlobUrl;
  if (typeof Blob === "undefined" || typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
    return "";
  }
  // Minimal 46-byte 1-sample silent PCM WAV blob URL (allowed by CSP media-src 'self' blob:)
  const wavBytes = new Uint8Array([
    0x52, 0x49, 0x46, 0x46, 0x26, 0x00, 0x00, 0x00,
    0x57, 0x41, 0x56, 0x45, 0x66, 0x6d, 0x74, 0x20,
    0x10, 0x00, 0x00, 0x00, 0x01, 0x00, 0x01, 0x00,
    0x40, 0x1f, 0x00, 0x00, 0x80, 0x3e, 0x00, 0x00,
    0x02, 0x00, 0x10, 0x00, 0x64, 0x61, 0x74, 0x61,
    0x02, 0x00, 0x00, 0x00, 0x00, 0x00,
  ]);
  silentUnlockBlobUrl = URL.createObjectURL(new Blob([wavBytes], { type: "audio/wav" }));
  return silentUnlockBlobUrl;
}

/**
 * Prime the persistent <audio> element synchronously inside a user gesture so
 * async Cloud TTS playback (.play() after fetch) is not blocked by autoplay policy.
 */
export function unlockAudioPlayback() {
  if (typeof window === "undefined") return false;
  const el = getOrCreateSharedAudioEl();
  if (!el || audioPlaybackUnlocked) {
    return Boolean(el);
  }
  if (currentlySpeaking && !el.paused) {
    audioPlaybackUnlocked = true;
    return true;
  }
  const unlockUrl = getSilentUnlockBlobUrl();
  if (!unlockUrl) {
    return Boolean(el);
  }
  const gestureToken = activeQueueToken;
  try {
    el.muted = true;
    el.src = unlockUrl;
    const p = el.play();
    if (p && typeof p.then === "function") {
      p.then(() => {
        audioPlaybackUnlocked = true;
        if (activeQueueToken === gestureToken && el.src === unlockUrl) {
          try {
            el.pause();
            el.currentTime = 0;
            el.muted = false;
          } catch {
            el.muted = false;
          }
        } else {
          el.muted = false;
        }
      }).catch(() => {
        el.muted = false;
      });
    } else {
      el.muted = false;
      audioPlaybackUnlocked = true;
    }
  } catch {
    el.muted = false;
  }
  if (AudioCtxCtor) {
    try {
      const ctx = new AudioCtxCtor();
      if (ctx.state === "suspended") {
        ctx.resume().finally(() => ctx.close().catch(() => {}));
      } else {
        ctx.close().catch(() => {});
      }
    } catch {
      // Ignore AudioContext unlock errors
    }
  }
  return true;
}

export function getLastTtsPlaybackDiagnostics() {
  return { ...lastTtsDiagnostics };
}

export function replayLastSpeech({ onStart, onEnd, onPlaybackBlocked, onProviderFallback } = {}) {
  if (!lastTtsBlobRecord || !lastTtsBlobRecord.blob) {
    return false;
  }
  unlockAudioPlayback();
  const myToken = ++activeQueueToken;
  currentlySpeaking = true;
  onStart?.();
  playAudioBlob(lastTtsBlobRecord.blob, myToken, {
    meta: lastTtsBlobRecord.meta,
    onEnd,
    onPlaybackBlocked,
    onProviderFallback,
  });
  return true;
}

/**
 * Cancel speech ONLY for explicit barge-in or language switch (Item A).
 */
export function cancelSpeech(reason = "barge-in") {
  activeQueueToken += 1;
  clearSpeechWatchdog();
  clearPlaybackStallTimer();
  if (activeAudioEl) {
    try {
      activeAudioEl.pause();
      if (activeAudioEl !== sharedTtsAudioEl) {
        activeAudioEl.removeAttribute("src");
      } else {
        activeAudioEl.currentTime = 0;
      }
    } catch {
      // Ignore cleanup errors
    }
    if (activeAudioEl !== sharedTtsAudioEl) {
      activeAudioEl = null;
    }
  }
  if (activeAudioUrl) {
    try {
      URL.revokeObjectURL(activeAudioUrl);
    } catch {
      // Ignore
    }
    activeAudioUrl = "";
  }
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
  if (currentlySpeaking || (activeAudioEl && !activeAudioEl.paused)) {
    return true;
  }
  if (!("speechSynthesis" in window)) {
    return false;
  }
  return Boolean(window.speechSynthesis.speaking || window.speechSynthesis.pending);
}

function speakViaBrowserSynth(trimmed, language, myToken, { onStart, onEnd, onMissingVoice } = {}) {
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
    utterance.lang = getBrowserLocale(language);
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

function cacheTtsBlob(key, blob) {
  if (!blob || blob.size === 0) return;
  if (ttsAudioCache.has(key)) {
    ttsAudioCache.delete(key);
  }
  ttsAudioCache.set(key, blob);
  while (ttsAudioCache.size > MAX_TTS_CACHE_ITEMS) {
    const oldestKey = ttsAudioCache.keys().next().value;
    ttsAudioCache.delete(oldestKey);
  }
}

function playAudioBlob(
  blob,
  myToken,
  { meta = {}, onEnd, onFallback, onPlaybackBlocked, onProviderFallback } = {}
) {
  clearPlaybackStallTimer();
  const url = URL.createObjectURL(blob);
  if (activeAudioUrl && activeAudioUrl !== url) {
    try {
      URL.revokeObjectURL(activeAudioUrl);
    } catch {
      // Ignore revoke error
    }
  }
  activeAudioUrl = url;
  const audio = getOrCreateSharedAudioEl() || new Audio();
  audio.muted = false;
  audio.volume = 1.0;
  try {
    audio.pause();
  } catch {
    // Ignore pause error
  }
  audio.src = url;
  activeAudioEl = audio;
  let settled = false;

  const diagBase = {
    provider: meta?.provider || "cloud",
    speaker: meta?.speaker || null,
    model: meta?.model || null,
    bytes: blob.size,
    mediaType: meta?.mediaType || blob.type || "audio/mpeg",
    updatedAt: new Date().toISOString(),
  };

  const releaseUrl = () => {
    clearPlaybackStallTimer();
    if (activeAudioUrl === url) {
      try {
        URL.revokeObjectURL(url);
      } catch {
        // Ignore
      }
      activeAudioUrl = "";
    }
  };

  const onEnded = () => {
    if (settled) return;
    settled = true;
    cleanupListeners();
    releaseUrl();
    if (myToken === activeQueueToken) {
      currentlySpeaking = false;
      lastTtsDiagnostics = {
        ...diagBase,
        status: "played",
        played: true,
        autoplayBlocked: false,
        error: null,
      };
      onEnd?.();
    }
  };

  const onError = () => {
    if (settled) return;
    settled = true;
    cleanupListeners();
    releaseUrl();
    const mediaErrCode = audio.error?.code ?? "unknown";
    logDebug(`tts: audio decode/playback error code=${mediaErrCode}`);
    if (myToken !== activeQueueToken) return;
    currentlySpeaking = false;
    lastTtsDiagnostics = {
      ...diagBase,
      status: "decode_error",
      played: false,
      autoplayBlocked: false,
      error: `media_error_${mediaErrCode}`,
    };
    onProviderFallback?.({ reason: "decode_error", code: mediaErrCode });
    onFallback?.({ reason: "decode_error" });
  };

  function cleanupListeners() {
    audio.removeEventListener("ended", onEnded);
    audio.removeEventListener("error", onError);
  }

  audio.addEventListener("ended", onEnded, { once: true });
  audio.addEventListener("error", onError, { once: true });

  const stallMs = Math.min(35_000, Math.max(12_000, Math.round(blob.size / 2)));
  playbackStallTimerId = window.setTimeout(() => {
    if (settled || myToken !== activeQueueToken) return;
    logDebug("tts: playback stall watchdog triggered");
    onEnded();
  }, stallMs);

  let playPromise = null;
  try {
    playPromise = audio.play();
  } catch (err) {
    playPromise = Promise.reject(err);
  }

  Promise.resolve(playPromise)
    .then(() => {
      if (myToken !== activeQueueToken || settled) return;
      audioPlaybackUnlocked = true;
      lastTtsDiagnostics = {
        ...diagBase,
        status: "playing",
        played: true,
        autoplayBlocked: false,
        error: null,
      };
      logDebug(
        `tts: playing provider=${diagBase.provider} bytes=${diagBase.bytes} mime=${diagBase.mediaType}`
      );
    })
    .catch((err) => {
      if (settled) return;
      settled = true;
      cleanupListeners();
      releaseUrl();
      if (myToken !== activeQueueToken) return;
      currentlySpeaking = false;
      const errName = err?.name || "PlaybackError";
      const isAutoplayBlocked = errName === "NotAllowedError";
      logDebug(`tts: playback rejected (${errName}): ${err?.message || ""}`);
      lastTtsDiagnostics = {
        ...diagBase,
        status: isAutoplayBlocked ? "autoplay_blocked" : "play_error",
        played: false,
        autoplayBlocked: isAutoplayBlocked,
        error: errName,
      };
      if (isAutoplayBlocked) {
        onPlaybackBlocked?.({ reason: "autoplay_blocked", error: err });
        onEnd?.();
      } else {
        onProviderFallback?.({ reason: errName, error: err });
        onFallback?.({ reason: errName });
      }
    });
}

/**
 * Speak text via Cloud TTS (Sarvam Bulbul v4 Flash primary / ElevenLabs alternative)
 * with explicit error/autoplay handling and visible text fallback (never silently
 * substituting browser speechSynthesis for a failing/blocked Cloud TTS response).
 */
export function speakText(
  text,
  language,
  {
    onStart,
    onEnd,
    onMissingVoice,
    onPlaybackBlocked,
    onProviderFallback,
    context = "confirmation",
    useCloudTts,
    useElevenLabs = false,
    ttsProvider = null,
    skipCloudTts = false,
    muteAutoSpeech = false,
  } = {}
) {
  stopListening("before-speak");
  clearSpeechWatchdog();
  clearPlaybackStallTimer();
  if (activeAudioEl) {
    try {
      activeAudioEl.pause();
    } catch {
      // Ignore
    }
    if (activeAudioEl !== sharedTtsAudioEl) {
      activeAudioEl = null;
    }
  }
  if (activeAudioUrl) {
    try {
      URL.revokeObjectURL(activeAudioUrl);
    } catch {
      // Ignore
    }
    activeAudioUrl = "";
  }

  const myToken = ++activeQueueToken;
  const trimmed = String(text || "").trim();

  if (!trimmed || muteAutoSpeech) {
    currentlySpeaking = false;
    window.setTimeout(() => {
      if (myToken === activeQueueToken) {
        onEnd?.();
      }
    }, 20);
    return;
  }

  lastFullSpokenNormalized = normalizeSpeechForComparison(trimmed);
  splitIntoSentences(trimmed).forEach(recordSpokenSentence);

  const shouldUseCloudTts = useCloudTts !== undefined ? Boolean(useCloudTts) : Boolean(useElevenLabs);
  const cacheKey = `${ttsProvider || "default"}:${language || "en-IN"}:${trimmed}`;
  if (shouldUseCloudTts && !skipCloudTts && typeof window !== "undefined") {
    const finishCloudTextFallback = (reason, err = null) => {
      if (myToken !== activeQueueToken) return;
      currentlySpeaking = false;
      lastTtsDiagnostics = {
        provider: ttsProvider || "sarvam",
        status: "fallback_text",
        bytes: 0,
        played: false,
        autoplayBlocked: false,
        error: reason || err?.code || err?.message || "tts_unavailable",
        updatedAt: new Date().toISOString(),
      };
      onProviderFallback?.({ reason, error: err });
      onEnd?.();
    };

    const cachedEntry = ttsAudioCache.get(cacheKey);
    const cachedBlob = cachedEntry instanceof Blob ? cachedEntry : cachedEntry?.blob;
    const cachedMeta = cachedEntry instanceof Blob ? { provider: ttsProvider || "sarvam" } : cachedEntry?.meta;
    if (cachedBlob && cachedBlob.size > 0) {
      currentlySpeaking = true;
      lastTtsBlobRecord = { blob: cachedBlob, meta: cachedMeta };
      onStart?.();
      playAudioBlob(cachedBlob, myToken, {
        meta: cachedMeta,
        onEnd,
        onPlaybackBlocked,
        onProviderFallback,
        onFallback: ({ reason }) => finishCloudTextFallback(reason),
      });
      return;
    }

    currentlySpeaking = true;
    onStart?.();
    fetchVoiceSpeechBlob({ text: trimmed, language, context, provider: ttsProvider })
      .then((res) => {
        if (myToken !== activeQueueToken) return;
        const blob = res instanceof Blob ? res : res?.blob;
        const meta = res instanceof Blob ? { provider: ttsProvider || "sarvam" } : (res?.meta || {});
        if (!blob || blob.size === 0) {
          throw new Error("empty_tts_audio");
        }
        lastTtsBlobRecord = { blob, meta };
        if (trimmed.length <= 60) {
          cacheTtsBlob(cacheKey, { blob, meta });
        }
        playAudioBlob(blob, myToken, {
          meta,
          onEnd,
          onPlaybackBlocked,
          onProviderFallback,
          onFallback: ({ reason }) => finishCloudTextFallback(reason),
        });
      })
      .catch((err) => {
        logDebug(`tts: fetch failed (${err?.code || err?.message || "unknown"})`);
        finishCloudTextFallback(err?.code || "fetch_failed", err);
      });
    return;
  }

  speakViaBrowserSynth(trimmed, language, myToken, { onStart, onEnd, onMissingVoice });
}

// ---- MediaRecorder Audio Capture for Sarvam Saaras v4 STT ----

let mediaRecorderState = null;

export function isMediaRecorderSupported() {
  return Boolean(
    typeof window !== "undefined" &&
      window.MediaRecorder &&
      navigator.mediaDevices?.getUserMedia
  );
}

export function isMediaRecordingActive() {
  return Boolean(mediaRecorderState && mediaRecorderState.active);
}

function chooseSupportedRecorderMime() {
  if (!window.MediaRecorder || typeof window.MediaRecorder.isTypeSupported !== "function") {
    return "";
  }
  const candidates = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/ogg;codecs=opus",
    "audio/mp4",
  ];
  return candidates.find((m) => window.MediaRecorder.isTypeSupported(m)) || "";
}

function mimeToFilename(mime) {
  const base = String(mime || "").split(";")[0].trim().toLowerCase();
  if (base === "audio/ogg") return "recording.ogg";
  if (base === "audio/mp4") return "recording.mp4";
  if (base === "audio/wav" || base === "audio/x-wav") return "recording.wav";
  return "recording.webm";
}

export const AUDIO_CAPTURE_PROFILES = {
  shop_balanced: {
    echoCancellation: true,
    noiseSuppression: true,
    autoGainControl: true,
    audioBitsPerSecond: 48_000,
  },
  raw_quiet: {
    echoCancellation: true,
    noiseSuppression: false,
    autoGainControl: false,
    audioBitsPerSecond: 48_000,
  },
};

export async function listAudioInputDevices() {
  if (
    typeof navigator === "undefined" ||
    !navigator.mediaDevices ||
    typeof navigator.mediaDevices.enumerateDevices !== "function"
  ) {
    return [];
  }
  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    return devices
      .filter((d) => d.kind === "audioinput")
      .map((d, idx) => ({
        deviceId: d.deviceId || "default",
        label: d.label || `Microphone ${idx + 1}`,
      }));
  } catch {
    return [];
  }
}

function buildSupportedAudioConstraints(profileName = "shop_balanced", deviceId = null) {
  const profile = AUDIO_CAPTURE_PROFILES[profileName] || AUDIO_CAPTURE_PROFILES.shop_balanced;
  const supported =
    typeof navigator !== "undefined" &&
    navigator.mediaDevices &&
    typeof navigator.mediaDevices.getSupportedConstraints === "function"
      ? navigator.mediaDevices.getSupportedConstraints()
      : null;

  const constraints = {};
  for (const key of ["echoCancellation", "noiseSuppression", "autoGainControl"]) {
    if (!supported || supported[key] !== false) {
      constraints[key] = profile[key];
    }
  }
  if (!supported || supported.channelCount !== false) {
    constraints.channelCount = 1;
  }
  if (deviceId && typeof deviceId === "string") {
    constraints.deviceId = { ideal: deviceId };
  }
  return { constraints, profile };
}

export function classifyAudioQuality(diagnostics) {
  if (!diagnostics || (diagnostics.blobBytes ?? 0) < 128) {
    return "empty";
  }
  if (!diagnostics.hasAnalyserMetrics) {
    return "ok";
  }
  const peak = Number(diagnostics.peakAmplitude ?? 0);
  const avgRms = Number(diagnostics.avgRms ?? 0);
  const silenceRatio = Number(diagnostics.silenceRatio ?? 0);
  const voiceRatio = Number(diagnostics.voiceActivityRatio ?? 0);
  const floorRms = Number(diagnostics.rawNoiseFloorRms ?? diagnostics.noiseFloorRms ?? 0);
  const snrDb = diagnostics.snrEstimateDb;

  if (peak <= 0.001 && avgRms <= 0.0005) {
    return "silence";
  }
  if (!diagnostics.heardSpeech && silenceRatio >= 0.99 && peak <= 0.003) {
    return "silence";
  }
  if (
    snrDb !== null &&
    snrDb !== undefined &&
    ((floorRms >= 0.035 && Number(snrDb) < 8) ||
      (silenceRatio < 0.08 && Number(snrDb) < 6))
  ) {
    return "noisy";
  }
  if (
    peak < 0.02 ||
    voiceRatio < 0.05 ||
    (snrDb !== null && snrDb !== undefined && Number(snrDb) < 4)
  ) {
    return "faint_or_noisy";
  }
  return "ok";
}

function writeAsciiToView(view, offset, str) {
  for (let i = 0; i < str.length; i += 1) {
    view.setUint8(offset + i, str.charCodeAt(i));
  }
}

export async function encodeMonoWav16k(blob) {
  if (!blob || blob.size < 64 || !AudioCtxCtor || typeof blob.arrayBuffer !== "function") {
    return null;
  }
  let decodeCtx = null;
  try {
    const rawBuf = await blob.arrayBuffer();
    decodeCtx = new AudioCtxCtor();
    const audioBuf = await decodeCtx.decodeAudioData(rawBuf.slice(0));
    if (!audioBuf || !audioBuf.length || !audioBuf.sampleRate) {
      return null;
    }

    const numChannels = Math.max(1, audioBuf.numberOfChannels || 1);
    const srcLen = audioBuf.length;
    const monoSrc = new Float32Array(srcLen);
    for (let ch = 0; ch < numChannels; ch += 1) {
      const chData = audioBuf.getChannelData(ch);
      for (let i = 0; i < srcLen; i += 1) {
        monoSrc[i] += chData[i] / numChannels;
      }
    }

    const srcRate = audioBuf.sampleRate;
    const dstRate = 16_000;
    let rawSamples = monoSrc;
    if (srcRate !== dstRate) {
      const dstLen = Math.max(1, Math.round((srcLen * dstRate) / srcRate));
      rawSamples = new Float32Array(dstLen);
      const ratio = srcLen / dstLen;
      for (let i = 0; i < dstLen; i += 1) {
        const pos = i * ratio;
        const idx = Math.floor(pos);
        const frac = pos - idx;
        const s0 = monoSrc[Math.min(idx, srcLen - 1)];
        const s1 = monoSrc[Math.min(idx + 1, srcLen - 1)];
        rawSamples[i] = s0 + (s1 - s0) * frac;
      }
    }

    const rawN = rawSamples.length;
    const frameSize = 320; // 20 ms at 16 kHz

    // Raw waveform diagnostics before preprocessing
    let rawSumSq = 0;
    let rawPeakAmp = 0;
    let rawSilentCount = 0;
    const rawFrameRms = [];
    let rfSumSq = 0;
    let rfCount = 0;
    for (let i = 0; i < rawN; i += 1) {
      const clamped = Math.max(-1, Math.min(1, rawSamples[i]));
      const absS = Math.abs(clamped);
      if (absS > rawPeakAmp) rawPeakAmp = absS;
      if (absS < 0.005) rawSilentCount += 1;
      rawSumSq += clamped * clamped;
      rfSumSq += clamped * clamped;
      rfCount += 1;
      if (rfCount === frameSize || i === rawN - 1) {
        rawFrameRms.push(Math.sqrt(rfSumSq / rfCount));
        rfSumSq = 0;
        rfCount = 0;
      }
    }
    const rawSortedRms = [...rawFrameRms].sort((a, b) => a - b);
    const rawFloorIdx = Math.min(
      rawSortedRms.length - 1,
      Math.max(0, Math.floor(rawSortedRms.length * 0.15))
    );
    const rawNoiseFloorRms = rawSortedRms.length
      ? Math.max(0.0005, rawSortedRms[rawFloorIdx])
      : 0.002;
    const rawPeakRms = rawSortedRms.length ? rawSortedRms[rawSortedRms.length - 1] : 0;

    // 1. Gentle 85 Hz 1st-order high-pass filter to attenuate AC/fan hum and mic thump
    const rc = 1.0 / (2.0 * Math.PI * 85.0);
    const dt = 1.0 / dstRate;
    const alpha = rc / (rc + dt);
    const hp = new Float32Array(rawN);
    let prevX = rawSamples[0] || 0;
    let prevY = 0;
    for (let i = 0; i < rawN; i += 1) {
      const x = rawSamples[i];
      const y = alpha * (prevY + x - prevX);
      hp[i] = y;
      prevX = x;
      prevY = y;
    }

    // 2. Trim long leading/trailing silence (keep 300ms padding on active region)
    const hpFrameRms = [];
    let hfSumSq = 0;
    let hfCount = 0;
    for (let i = 0; i < rawN; i += 1) {
      hfSumSq += hp[i] * hp[i];
      hfCount += 1;
      if (hfCount === frameSize || i === rawN - 1) {
        hpFrameRms.push(Math.sqrt(hfSumSq / hfCount));
        hfSumSq = 0;
        hfCount = 0;
      }
    }
    const sortedHpRms = [...hpFrameRms].sort((a, b) => a - b);
    const hpFloorIdx = Math.min(
      sortedHpRms.length - 1,
      Math.max(0, Math.floor(sortedHpRms.length * 0.15))
    );
    const noiseFloorRms = sortedHpRms.length
      ? Math.max(0.0005, sortedHpRms[hpFloorIdx])
      : rawNoiseFloorRms;
    let sliceStart = 0;
    let sliceEnd = rawN;
    if (rawN > dstRate * 1.5 && noiseFloorRms < 0.025 && hpFrameRms.length >= 2) {
      const trimThresh = Math.min(0.035, Math.max(0.012, noiseFloorRms * 1.8));
      const activeRuns = [];
      for (let i = 0; i < hpFrameRms.length - 1; i += 1) {
        if (hpFrameRms[i] >= trimThresh && hpFrameRms[i + 1] >= trimThresh) {
          activeRuns.push(i);
        }
      }
      if (activeRuns.length > 0) {
        const padFrames = 30; // 600 ms
        const fStart = Math.max(0, activeRuns[0] - padFrames);
        const fEnd = Math.min(hpFrameRms.length, activeRuns[activeRuns.length - 1] + 2 + padFrames);
        const candStart = fStart * frameSize;
        const candEnd = Math.min(rawN, fEnd * frameSize);
        const minKeep = Math.min(rawN, Math.round(dstRate * 1.5));
        let fullEnergy = 0;
        let candEnergy = 0;
        for (let i = 0; i < rawN; i += 1) fullEnergy += hp[i] * hp[i];
        for (let i = candStart; i < candEnd; i += 1) candEnergy += hp[i] * hp[i];
        if (candEnd - candStart >= minKeep && (fullEnergy === 0 || candEnergy >= 0.60 * fullEnergy)) {
          sliceStart = candStart;
          sliceEnd = candEnd;
        }
      }
    }

    const trimmed = hp.subarray(sliceStart, sliceEnd);
    const n = trimmed.length;
    if (n < 64) {
      return null;
    }

    // 3. Peak-safe gentle RMS gain boost (target 0.12 RMS, max 4x gain, peak <= 0.90)
    let trimSumSq = 0;
    let trimMaxAbs = 0;
    for (let i = 0; i < n; i += 1) {
      const v = trimmed[i];
      trimSumSq += v * v;
      const a = Math.abs(v);
      if (a > trimMaxAbs) trimMaxAbs = a;
    }
    const trimRms = Math.sqrt(trimSumSq / n);
    let gain = trimRms > 0.002 ? Math.min(4.0, Math.max(1.0, 0.12 / trimRms)) : 1.0;
    if (trimMaxAbs * gain > 0.90 && trimMaxAbs > 0) {
      gain = Math.max(1.0, Math.min(gain, 0.90 / trimMaxAbs));
    }

    const wavBuf = new ArrayBuffer(44 + n * 2);
    const view = new DataView(wavBuf);
    writeAsciiToView(view, 0, "RIFF");
    view.setUint32(4, 36 + n * 2, true);
    writeAsciiToView(view, 8, "WAVE");
    writeAsciiToView(view, 12, "fmt ");
    view.setUint32(16, 16, true); // PCM subchunk size
    view.setUint16(20, 1, true); // linear PCM
    view.setUint16(22, 1, true); // mono
    view.setUint32(24, dstRate, true);
    view.setUint32(28, dstRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeAsciiToView(view, 36, "data");
    view.setUint32(40, n * 2, true);

    let sumSq = 0;
    let peakAmp = 0;
    let silentCount = 0;
    let clippedCount = 0;
    const frameRmsList = [];
    let frameSumSq = 0;
    let frameCount = 0;

    for (let i = 0; i < n; i += 1) {
      const clamped = Math.max(-0.98, Math.min(0.98, trimmed[i] * gain));
      const absS = Math.abs(clamped);
      if (absS > peakAmp) peakAmp = absS;
      if (absS < 0.005) silentCount += 1;
      if (absS >= 0.98) clippedCount += 1;
      sumSq += clamped * clamped;
      frameSumSq += clamped * clamped;
      frameCount += 1;
      if (frameCount === frameSize || i === n - 1) {
        frameRmsList.push(Math.sqrt(frameSumSq / frameCount));
        frameSumSq = 0;
        frameCount = 0;
      }
      const int16 = clamped < 0 ? Math.round(clamped * 32768) : Math.round(clamped * 32767);
      view.setInt16(44 + i * 2, Math.max(-32768, Math.min(32767, int16)), true);
    }

    const sortedRms = [...frameRmsList].sort((a, b) => a - b);
    const outFloorIdx = Math.min(
      sortedRms.length - 1,
      Math.max(0, Math.floor(sortedRms.length * 0.15))
    );
    const outFloorRms = sortedRms.length ? Math.max(0.0005, sortedRms[outFloorIdx]) : 0.002;
    const peakRms = sortedRms.length ? sortedRms[sortedRms.length - 1] : 0;
    const avgRms = Math.sqrt(sumSq / n);
    const activeThresh = Math.max(0.012, outFloorRms * 2.2);
    const activeFrames = frameRmsList.filter((r) => r >= activeThresh).length;
    const voiceActivityRatio = frameRmsList.length
      ? Number((activeFrames / frameRmsList.length).toFixed(3))
      : 0;
    const rawActiveThresh = Math.max(0.012, rawNoiseFloorRms * 2.2);
    const rawActiveFrames = rawFrameRms.filter((r) => r >= rawActiveThresh).length;
    const rawVoiceRatio = rawFrameRms.length
      ? Number((rawActiveFrames / rawFrameRms.length).toFixed(3))
      : 0;

    return {
      wavBlob: new Blob([wavBuf], { type: "audio/wav" }),
      pcmMetrics: {
        durationSeconds: Number(Math.max(0.1, n / dstRate).toFixed(2)),
        rawDurationSeconds: Number(Math.max(0.1, rawN / dstRate).toFixed(2)),
        sampleRate: dstRate,
        avgRms: Number(avgRms.toFixed(5)),
        rawAvgRms: Number(Math.sqrt(rawSumSq / rawN).toFixed(5)),
        peakRms: Number(peakRms.toFixed(5)),
        peakAmplitude: Number(peakAmp.toFixed(5)),
        rawPeakAmplitude: Number(rawPeakAmp.toFixed(5)),
        silenceRatio: Number((silentCount / n).toFixed(3)),
        rawSilenceRatio: Number((rawSilentCount / rawN).toFixed(3)),
        clippingRatio: Number((clippedCount / n).toFixed(5)),
        voiceActivityRatio: Math.max(voiceActivityRatio, rawVoiceRatio),
        noiseFloorRms: Number(outFloorRms.toFixed(5)),
        rawNoiseFloorRms: Number(rawNoiseFloorRms.toFixed(5)),
        snrEstimateDb: Number(
          (20 * Math.log10(Math.max(rawPeakRms, 0.0005) / rawNoiseFloorRms)).toFixed(1)
        ),
        heardSpeech: (rawPeakAmp >= 0.015 || peakAmp >= 0.02) && Math.max(voiceActivityRatio, rawVoiceRatio) > 0.02,
      },
    };
  } catch {
    return null;
  } finally {
    if (decodeCtx) {
      decodeCtx.close().catch(() => {});
    }
  }
}

export async function startMediaRecording({
  maxDurationMs = 29_500,
  captureProfile = "shop_balanced",
  deviceId = null,
  audioBitsPerSecond = null,
  collectVoiceId = false,
  silenceStopMs = 2_400,
  initialSilenceTimeoutMs = 9_000,
  onStart,
  onAutoStop,
  onError,
} = {}) {
  if (!isMediaRecorderSupported()) {
    onError?.("no_chrome");
    return false;
  }
  if (mediaRecorderState?.active) {
    return true;
  }

  const { constraints: audioConstraints, profile } = buildSupportedAudioConstraints(captureProfile, deviceId);
  const targetBitrate = audioBitsPerSecond > 0 ? audioBitsPerSecond : profile.audioBitsPerSecond;

  let stream = null;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: audioConstraints,
    });
  } catch {
    onError?.("mic_blocked");
    return false;
  }

  const audioTrack = stream.getAudioTracks?.()[0] || null;
  const trackSettings = typeof audioTrack?.getSettings === "function" ? audioTrack.getSettings() : {};

  const mimeType = chooseSupportedRecorderMime();
  let recorder = null;
  try {
    const recOpts = {};
    if (mimeType) recOpts.mimeType = mimeType;
    if (targetBitrate > 0) recOpts.audioBitsPerSecond = targetBitrate;
    recorder = Object.keys(recOpts).length
      ? new MediaRecorder(stream, recOpts)
      : new MediaRecorder(stream);
  } catch {
    try {
      recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);
    } catch {
      stream.getTracks().forEach((tr) => tr.stop());
      onError?.("mic_blocked");
      return false;
    }
  }

  const chunks = [];
  const startedAt = performance.now();
  let ctx = null;
  let rafId = null;
  let maxTimerId = null;
  let lastSpeechAt = 0;
  let heardSpeech = false;
  let peakRms = 0;
  let peakAmplitude = 0;
  let rmsSum = 0;
  let totalFrames = 0;
  let nonSuspendedFrames = 0;
  let activeFrames = 0;
  let silentFrames = 0;
  let clippedSamples = 0;
  let totalSamples = 0;
  let noiseEst = 0.005;
  let noiseInitMin = Infinity;
  let analyserSampleRate = trackSettings?.sampleRate || null;
  const bandSums = new Float64Array(VOICE_FEATURE_DIM);
  let bandFrames = 0;
  let resolveStop = null;
  const stopPromise = new Promise((resolve) => {
    resolveStop = resolve;
  });

  if (collectVoiceId) {
    startUtteranceVoiceCapture();
  }

  const recObj = {
    active: true,
    cancelled: false,
    recorder,
    stream,
    mimeType: recorder.mimeType || mimeType || "audio/webm",
    stopPromise,
    cleanup() {
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      if (maxTimerId !== null) window.clearTimeout(maxTimerId);
      rafId = null;
      maxTimerId = null;
      notifyAudioBand("0", false);
      stream.getTracks().forEach((tr) => {
        try {
          tr.stop();
        } catch {
          // Ignore
        }
      });
      if (ctx) {
        ctx.close().catch(() => {});
        ctx = null;
      }
    },
  };
  mediaRecorderState = recObj;

  recorder.addEventListener("dataavailable", (ev) => {
    if (ev.data && ev.data.size > 0) {
      chunks.push(ev.data);
    }
  });

  recorder.addEventListener("stop", async () => {
    const liveHasAnalyser = Boolean(ctx) && nonSuspendedFrames > 0;
    recObj.active = false;
    recObj.cleanup();
    const fallbackDuration = Number(
      Math.max(0.1, (performance.now() - startedAt) / 1000).toFixed(2)
    );
    const rawMime = recObj.mimeType || "audio/webm";
    const rawBlob = new Blob(chunks, { type: rawMime });

    // Normalize WebM/Opus chunks into 16kHz mono PCM WAV with exact waveform metrics when decodable
    const wavResult = !recObj.cancelled ? await encodeMonoWav16k(rawBlob) : null;
    const outBlob = wavResult ? wavResult.wavBlob : rawBlob;
    const outMime = wavResult ? "audio/wav" : rawMime;
    const pcm = wavResult?.pcmMetrics || null;
    const durationSeconds = pcm ? pcm.durationSeconds : fallbackDuration;

    let voiceSample = null;
    if (collectVoiceId && bandFrames >= 4) {
      const snrDb = 20 * Math.log10(Math.max(peakRms, 0.001) / Math.max(noiseEst, 0.001));
      voiceSample = finalizeNormalizedVector(
        bandSums,
        bandFrames,
        durationSeconds * 1000,
        snrDb
      );
    }

    const avgRms = pcm
      ? pcm.avgRms
      : totalFrames > 0
      ? Number((rmsSum / totalFrames).toFixed(5))
      : 0;
    const effectivePeakRms = pcm ? pcm.peakRms : Number(peakRms.toFixed(5));
    const effectivePeakAmp = pcm ? pcm.peakAmplitude : Number(peakAmplitude.toFixed(5));
    const silenceRatio = pcm
      ? pcm.silenceRatio
      : totalFrames > 0
      ? Number((silentFrames / totalFrames).toFixed(3))
      : 0;
    const voiceActivityRatio = pcm
      ? pcm.voiceActivityRatio
      : totalFrames > 0
      ? Number((activeFrames / totalFrames).toFixed(3))
      : 0;
    const clippingRatio = pcm
      ? pcm.clippingRatio
      : totalSamples > 0
      ? Number((clippedSamples / totalSamples).toFixed(5))
      : 0;
    const noiseFloorRms = pcm ? pcm.noiseFloorRms : Number(noiseEst.toFixed(5));
    const hasAnalyserMetrics = Boolean(pcm) || liveHasAnalyser;
    const snrEstimateDb = pcm
      ? pcm.snrEstimateDb
      : liveHasAnalyser
      ? Number((20 * Math.log10(Math.max(peakRms, 0.0005) / Math.max(noiseEst, 0.0005))).toFixed(1))
      : null;
    const effectiveHeardSpeech = pcm ? pcm.heardSpeech : heardSpeech;

    const diagnostics = {
      durationSeconds,
      blobBytes: outBlob.size,
      mimeType: outMime,
      originalMimeType: rawMime,
      originalBlobBytes: rawBlob.size,
      normalizedWav: Boolean(wavResult),
      sampleRate: pcm ? pcm.sampleRate : analyserSampleRate || null,
      hasAnalyserMetrics,
      avgRms,
      peakRms: effectivePeakRms,
      peakAmplitude: effectivePeakAmp,
      silenceRatio,
      clippingRatio,
      voiceActivityRatio,
      noiseFloorRms,
      snrEstimateDb,
      heardSpeech: effectiveHeardSpeech,
      captureProfile,
      appliedConstraints: {
        echoCancellation: trackSettings?.echoCancellation ?? null,
        noiseSuppression: trackSettings?.noiseSuppression ?? null,
        autoGainControl: trackSettings?.autoGainControl ?? null,
        channelCount: trackSettings?.channelCount ?? null,
      },
    };
    const quality = classifyAudioQuality(diagnostics);

    if (mediaRecorderState === recObj) {
      mediaRecorderState = null;
    }
    resolveStop?.({
      cancelled: recObj.cancelled,
      blob: outBlob,
      mimeType: outMime,
      filename: mimeToFilename(outMime),
      durationSeconds,
      peakRms: effectivePeakRms,
      voiceSample,
      diagnostics,
      quality,
    });
  });

  if (AudioCtxCtor) {
    try {
      ctx = new AudioCtxCtor();
      if (ctx.state === "suspended") {
        ctx.resume().catch(() => {});
      }
      analyserSampleRate = ctx.sampleRate || analyserSampleRate;
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      analyser.smoothingTimeConstant = 0.6;
      src.connect(analyser);
      const timeBins = new Uint8Array(analyser.fftSize);
      const freqBins = new Uint8Array(analyser.frequencyBinCount);

      const sampleFrame = () => {
        if (!recObj.active) return;
        const now = performance.now();
        if (ctx.state === "suspended") {
          ctx.resume().catch(() => {});
          rafId = window.requestAnimationFrame(sampleFrame);
          return;
        }
        analyser.getByteTimeDomainData(timeBins);
        let sumSq = 0;
        let framePeak = 0;
        for (let i = 0; i < timeBins.length; i += 1) {
          const n = (timeBins[i] - 128) / 128;
          const absN = Math.abs(n);
          if (absN > framePeak) framePeak = absN;
          if (absN >= 0.98) clippedSamples += 1;
          sumSq += n * n;
        }
        totalSamples += timeBins.length;
        const rms = Math.sqrt(sumSq / timeBins.length);
        totalFrames += 1;
        nonSuspendedFrames += 1;
        rmsSum += rms;
        if (rms > peakRms) peakRms = rms;
        if (framePeak > peakAmplitude) peakAmplitude = framePeak;
        // Track ambient noise floor without letting immediate speech in the first 400ms inflate it
        if (!heardSpeech && rms > 0 && rms < 0.025) {
          if (rms < noiseInitMin) {
            noiseInitMin = rms;
          }
          if (now - startedAt < 400) {
            noiseEst = Math.min(noiseEst, Math.max(0.002, noiseInitMin));
          } else {
            noiseEst = noiseEst * 0.92 + rms * 0.08;
          }
        }
        notifyAudioBand(quantizeRmsToBand(rms), true);

        const speechThresh = Math.max(0.009, noiseEst * 2.0);
        if (rms < 0.005) {
          silentFrames += 1;
        }
        if (rms >= speechThresh) {
          activeFrames += 1;
          heardSpeech = true;
          lastSpeechAt = now;
          if (collectVoiceId) {
            analyser.getByteFrequencyData(freqBins);
            accumulateSpectrumIntoBands(freqBins, ctx.sampleRate, bandSums);
            bandFrames += 1;
          }
        } else {
          if (rms > 0 && rms < speechThresh * 0.8) {
            noiseEst = noiseEst * 0.96 + rms * 0.04;
          }
          if (heardSpeech && now - startedAt >= 800 && now - lastSpeechAt >= silenceStopMs) {
            stopMediaRecording({ triggerAutoCallback: true, onAutoStop });
            return;
          }
          if (!heardSpeech && now - startedAt >= initialSilenceTimeoutMs) {
            stopMediaRecording({ triggerAutoCallback: true, onAutoStop });
            return;
          }
        }

        rafId = window.requestAnimationFrame(sampleFrame);
      };
      rafId = window.requestAnimationFrame(sampleFrame);
    } catch {
      ctx = null;
    }
  }

  maxTimerId = window.setTimeout(() => {
    stopMediaRecording({ triggerAutoCallback: true, onAutoStop });
  }, maxDurationMs);

  try {
    recorder.start(250);
    onStart?.();
    return true;
  } catch {
    recObj.active = false;
    recObj.cleanup();
    if (mediaRecorderState === recObj) mediaRecorderState = null;
    onError?.("mic_blocked");
    return false;
  }
}

export async function stopMediaRecording({
  cancelled = false,
  triggerAutoCallback = false,
  onAutoStop = null,
} = {}) {
  const recObj = mediaRecorderState;
  if (!recObj) return null;
  recObj.cancelled = cancelled;
  if (recObj.active && recObj.recorder.state !== "inactive") {
    recObj.active = false;
    try {
      recObj.recorder.stop();
    } catch {
      recObj.cleanup();
    }
  }
  const result = await recObj.stopPromise;
  if (triggerAutoCallback && !cancelled && onAutoStop) {
    onAutoStop(result);
  }
  return result;
}

export function abortMediaRecording() {
  if (mediaRecorderState) {
    stopMediaRecording({ cancelled: true });
  }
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

const VOICE_FEATURE_DIM = 24;
let voiceBandMap = null;
let utteranceVoiceCaptureEnabled = false;
let utteranceBandSums = new Float64Array(VOICE_FEATURE_DIM);
let utteranceBandFrames = 0;
let utteranceSpeechStartMs = 0;
let lastCapturedVoiceFeature = null;

function buildVoiceBandMap(sampleRate, binCount) {
  const nyquist = (sampleRate || 48000) / 2;
  const fMin = 85;
  const fMax = Math.min(4000, nyquist * 0.9);
  const edges = [];
  for (let b = 0; b <= VOICE_FEATURE_DIM; b += 1) {
    edges.push(fMin * Math.pow(fMax / fMin, b / VOICE_FEATURE_DIM));
  }
  const ranges = [];
  for (let b = 0; b < VOICE_FEATURE_DIM; b += 1) {
    const startBin = Math.max(1, Math.floor((edges[b] / nyquist) * binCount));
    const endBin = Math.min(binCount - 1, Math.max(startBin, Math.ceil((edges[b + 1] / nyquist) * binCount)));
    ranges.push([startBin, endBin]);
  }
  return ranges;
}

function accumulateSpectrumIntoBands(freqBins, sampleRate, targetSums) {
  if (!voiceBandMap || voiceBandMap.length !== VOICE_FEATURE_DIM) {
    voiceBandMap = buildVoiceBandMap(sampleRate, freqBins.length);
  }
  let frameEnergy = 0;
  for (let b = 0; b < VOICE_FEATURE_DIM; b += 1) {
    const [lo, hi] = voiceBandMap[b];
    let sum = 0;
    for (let k = lo; k <= hi; k += 1) {
      const mag = freqBins[k] / 255;
      sum += mag * mag;
    }
    const meanPow = sum / Math.max(1, hi - lo + 1);
    const logEnergy = Math.log1p(meanPow * 12);
    targetSums[b] += logEnergy;
    frameEnergy += logEnergy;
  }
  return frameEnergy;
}

function finalizeNormalizedVector(sums, frameCount, durationMs, snrDb) {
  if (!frameCount || frameCount < 4) return null;
  const vec = new Array(VOICE_FEATURE_DIM);
  let normSq = 0;
  for (let i = 0; i < VOICE_FEATURE_DIM; i += 1) {
    const val = sums[i] / frameCount;
    vec[i] = val;
    normSq += val * val;
  }
  const norm = Math.sqrt(normSq);
  if (norm < 1e-6) return null;
  for (let i = 0; i < VOICE_FEATURE_DIM; i += 1) {
    vec[i] = Number((vec[i] / norm).toFixed(6));
  }
  return {
    sample: vec,
    duration_ms: Math.round(durationMs),
    snr_db: Number(snrDb.toFixed(2)),
  };
}

export function startUtteranceVoiceCapture() {
  utteranceVoiceCaptureEnabled = true;
  utteranceBandSums = new Float64Array(VOICE_FEATURE_DIM);
  utteranceBandFrames = 0;
  utteranceSpeechStartMs = performance.now();
  lastCapturedVoiceFeature = null;
}

export function stopUtteranceVoiceCapture() {
  if (utteranceBandFrames > 0) {
    const elapsed = Math.max(0, performance.now() - (utteranceSpeechStartMs || performance.now()));
    const floor = Math.max(0.002, noiseFloor || 0.004);
    const peak = Math.max(floor, utterancePeakRms || currentRms || floor);
    const snrDb = 20 * Math.log10(peak / floor);
    lastCapturedVoiceFeature = finalizeNormalizedVector(
      utteranceBandSums,
      utteranceBandFrames,
      elapsed,
      snrDb
    );
  }
  utteranceVoiceCaptureEnabled = false;
  utteranceBandSums = new Float64Array(VOICE_FEATURE_DIM);
  utteranceBandFrames = 0;
}

export function consumeLastUtteranceVoiceSample() {
  if (utteranceVoiceCaptureEnabled && utteranceBandFrames > 0) {
    stopUtteranceVoiceCapture();
  }
  const out = lastCapturedVoiceFeature;
  lastCapturedVoiceFeature = null;
  return out;
}

export async function captureVoiceFeatureSample(durationMs = 2200) {
  if (!AudioCtxCtor || !navigator.mediaDevices?.getUserMedia) {
    throw new Error("Audio capture is unavailable in this browser.");
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: false,
    },
  });
  let ctx = null;
  let rafId = null;
  try {
    ctx = new AudioCtxCtor();
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    analyser.smoothingTimeConstant = 0.55;
    src.connect(analyser);

    const timeBins = new Uint8Array(analyser.fftSize);
    const freqBins = new Uint8Array(analyser.frequencyBinCount);
    const bandSums = new Float64Array(VOICE_FEATURE_DIM);
    let activeFrames = 0;
    let noiseEstimate = 0.004;
    let peakRms = 0;
    const startMs = performance.now();

    await new Promise((resolve) => {
      const tick = () => {
        const elapsed = performance.now() - startMs;
        analyser.getByteTimeDomainData(timeBins);
        let sumSq = 0;
        for (let i = 0; i < timeBins.length; i += 1) {
          const n = (timeBins[i] - 128) / 128;
          sumSq += n * n;
        }
        const rms = Math.sqrt(sumSq / timeBins.length);
        if (rms > peakRms) peakRms = rms;
        if (elapsed < 350 && rms > 0) {
          noiseEstimate = noiseEstimate * 0.8 + rms * 0.2;
        }
        if (rms >= Math.max(0.012, noiseEstimate * 1.4)) {
          analyser.getByteFrequencyData(freqBins);
          accumulateSpectrumIntoBands(freqBins, ctx.sampleRate, bandSums);
          activeFrames += 1;
        }
        if (elapsed >= durationMs) {
          resolve();
          return;
        }
        rafId = window.requestAnimationFrame(tick);
      };
      rafId = window.requestAnimationFrame(tick);
    });

    const snrDb = 20 * Math.log10(Math.max(peakRms, 0.001) / Math.max(noiseEstimate, 0.001));
    const result = finalizeNormalizedVector(bandSums, activeFrames, durationMs, snrDb);
    if (!result) {
      throw new Error("Voice sample was too quiet or short. Please speak clearly.");
    }
    return result;
  } finally {
    if (rafId !== null) window.cancelAnimationFrame(rafId);
    stream.getTracks().forEach((tr) => {
      try {
        tr.stop();
      } catch {
        // Ignore
      }
    });
    if (ctx) {
      ctx.close().catch(() => {});
    }
  }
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
    analyser.fftSize = 1024;
    analyser.smoothingTimeConstant = 0.65;
    source.connect(analyser);

    const samples = new Uint8Array(analyser.fftSize);
    const freqSamples = new Uint8Array(analyser.frequencyBinCount);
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
      if (utteranceVoiceCaptureEnabled && inCountedSpeech && !currentlySpeaking && rms > 0.012) {
        analyser.getByteFrequencyData(freqSamples);
        accumulateSpectrumIntoBands(freqSamples, ctx.sampleRate, utteranceBandSums);
        utteranceBandFrames += 1;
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
  if (language && language !== "en-IN") {
    return SPEECH_CONFIG.UTTERANCE_END_INDIC_MS;
  }
  return SPEECH_CONFIG.UTTERANCE_END_EN_MS;
}

function mapRecognitionError(errorCode) {
  switch (errorCode) {
    case "not-allowed":
    case "audio-capture":
      return "mic_blocked";
    case "service-not-allowed":
      return "service_unavailable";
    case "no-speech":
      return "no_speech";
    case "network":
      return "network_error";
    case "language-not-supported":
      return "language_not_supported";
    default:
      return "voice_recognition_failed";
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
    processLocally = false,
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
  recognition.lang = getSpeechRecognitionLocale(language);
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.maxAlternatives = 3;
  if ("processLocally" in recognition) {
    recognition.processLocally = Boolean(processLocally);
  }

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

if (typeof window !== "undefined") {
  window.__khataVoiceDiagnostics = {
    getTts: getLastTtsPlaybackDiagnostics,
    replayTts: replayLastSpeech,
    unlockAudio: unlockAudioPlayback,
  };
}
