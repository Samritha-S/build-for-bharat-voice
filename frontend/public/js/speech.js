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
let activeAudioUrl = "";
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

/**
 * Cancel speech ONLY for explicit barge-in or language switch (Item A).
 */
export function cancelSpeech(reason = "barge-in") {
  activeQueueToken += 1;
  clearSpeechWatchdog();
  if (activeAudioEl) {
    try {
      activeAudioEl.pause();
      activeAudioEl.removeAttribute("src");
    } catch {
      // Ignore cleanup errors
    }
    activeAudioEl = null;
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

function playAudioBlob(blob, myToken, { onEnd, onFallback }) {
  const url = URL.createObjectURL(blob);
  activeAudioUrl = url;
  const audio = new Audio(url);
  activeAudioEl = audio;
  const cleanup = () => {
    if (activeAudioEl === audio) activeAudioEl = null;
    if (activeAudioUrl === url) {
      URL.revokeObjectURL(url);
      activeAudioUrl = "";
    }
    if (myToken === activeQueueToken) {
      currentlySpeaking = false;
      onEnd?.();
    }
  };
  audio.addEventListener("ended", cleanup, { once: true });
  audio.addEventListener(
    "error",
    () => {
      if (activeAudioEl === audio) activeAudioEl = null;
      if (activeAudioUrl === url) {
        URL.revokeObjectURL(url);
        activeAudioUrl = "";
      }
      if (myToken !== activeQueueToken) return;
      currentlySpeaking = false;
      onFallback?.();
    },
    { once: true }
  );
  audio.play().catch(() => {
    if (activeAudioUrl === url) {
      URL.revokeObjectURL(url);
      activeAudioUrl = "";
    }
    activeAudioEl = null;
    if (myToken !== activeQueueToken) return;
    currentlySpeaking = false;
    onFallback?.();
  });
}

/**
 * Speak text via ElevenLabs streaming TTS (when enabled) with in-memory static phrase caching
 * and safe offline/fallback handling.
 */
export function speakText(
  text,
  language,
  {
    onStart,
    onEnd,
    onMissingVoice,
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
  if (activeAudioEl) {
    try {
      activeAudioEl.pause();
    } catch {
      // Ignore
    }
    activeAudioEl = null;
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
    const cachedBlob = ttsAudioCache.get(cacheKey);
    if (cachedBlob && cachedBlob.size > 0) {
      currentlySpeaking = true;
      onStart?.();
      playAudioBlob(cachedBlob, myToken, {
        onEnd,
        onFallback: () => {
          onProviderFallback?.();
          speakViaBrowserSynth(trimmed, language, myToken, { onStart, onEnd, onMissingVoice });
        },
      });
      return;
    }

    currentlySpeaking = true;
    onStart?.();
    fetchVoiceSpeechBlob({ text: trimmed, language, context, provider: ttsProvider })
      .then((blob) => {
        if (myToken !== activeQueueToken) return;
        if (!blob || blob.size === 0) {
          throw new Error("empty_tts_audio");
        }
        if (trimmed.length <= 60) {
          cacheTtsBlob(cacheKey, blob);
        }
        playAudioBlob(blob, myToken, {
          onEnd,
          onFallback: () => {
            onProviderFallback?.();
            speakViaBrowserSynth(trimmed, language, myToken, { onStart, onEnd, onMissingVoice });
          },
        });
      })
      .catch(() => {
        if (myToken !== activeQueueToken) return;
        currentlySpeaking = false;
        onProviderFallback?.();
        speakViaBrowserSynth(trimmed, language, myToken, { onStart, onEnd, onMissingVoice });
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

function buildSupportedAudioConstraints(profileName = "shop_balanced") {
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
  const snrDb = diagnostics.snrEstimateDb;

  if (peak < 0.003 && avgRms < 0.001) {
    return "silence";
  }
  if (!diagnostics.heardSpeech && silenceRatio >= 0.96 && peak < 0.012) {
    return "silence";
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

export async function startMediaRecording({
  maxDurationMs = 29_500,
  captureProfile = "shop_balanced",
  audioBitsPerSecond = null,
  collectVoiceId = false,
  silenceStopMs = 2_100,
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

  const { constraints: audioConstraints, profile } = buildSupportedAudioConstraints(captureProfile);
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
  let activeFrames = 0;
  let silentFrames = 0;
  let clippedSamples = 0;
  let totalSamples = 0;
  let noiseEst = 0.005;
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

  recorder.addEventListener("stop", () => {
    const hasAnalyserMetrics = Boolean(ctx);
    recObj.active = false;
    recObj.cleanup();
    const durationSeconds = Number(
      Math.max(0.1, (performance.now() - startedAt) / 1000).toFixed(2)
    );
    const outMime = recObj.mimeType || "audio/webm";
    const blob = new Blob(chunks, { type: outMime });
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
    const avgRms = totalFrames > 0 ? Number((rmsSum / totalFrames).toFixed(5)) : 0;
    const silenceRatio = totalFrames > 0 ? Number((silentFrames / totalFrames).toFixed(3)) : 0;
    const voiceActivityRatio = totalFrames > 0 ? Number((activeFrames / totalFrames).toFixed(3)) : 0;
    const clippingRatio = totalSamples > 0 ? Number((clippedSamples / totalSamples).toFixed(5)) : 0;
    const snrEstimateDb = hasAnalyserMetrics
      ? Number((20 * Math.log10(Math.max(peakRms, 0.0005) / Math.max(noiseEst, 0.0005))).toFixed(1))
      : null;

    const diagnostics = {
      durationSeconds,
      blobBytes: blob.size,
      mimeType: outMime,
      sampleRate: analyserSampleRate || null,
      hasAnalyserMetrics,
      avgRms,
      peakRms: Number(peakRms.toFixed(5)),
      peakAmplitude: Number(peakAmplitude.toFixed(5)),
      silenceRatio,
      clippingRatio,
      voiceActivityRatio,
      noiseFloorRms: Number(noiseEst.toFixed(5)),
      snrEstimateDb,
      heardSpeech,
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
      blob,
      mimeType: outMime,
      filename: mimeToFilename(outMime),
      durationSeconds,
      peakRms,
      voiceSample,
      diagnostics,
      quality,
    });
  });

  if (AudioCtxCtor) {
    try {
      ctx = new AudioCtxCtor();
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
        rmsSum += rms;
        if (rms > peakRms) peakRms = rms;
        if (framePeak > peakAmplitude) peakAmplitude = framePeak;
        if (now - startedAt < 400 && rms > 0) {
          noiseEst = noiseEst * 0.85 + rms * 0.15;
        }
        notifyAudioBand(quantizeRmsToBand(rms), true);

        const speechThresh = Math.max(0.015, noiseEst * 2.2);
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
        } else if (heardSpeech && now - lastSpeechAt >= silenceStopMs) {
          stopMediaRecording({ triggerAutoCallback: true, onAutoStop });
          return;
        } else if (!heardSpeech && now - startedAt >= initialSilenceTimeoutMs) {
          stopMediaRecording({ triggerAutoCallback: true, onAutoStop });
          return;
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
