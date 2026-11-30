/**
 * Brass seal (microphone button) UI component (js/ui/seal.js).
 *
 * Five session states (design.md 8.4 & voice-first-addendum.md 3.1, 3.4):
 * - idle (not started)
 * - listening (with optional getUserMedia + AnalyserNode rings, CSS pulse fallback)
 * - speaking
 * - thinking (interpreting / saving)
 * - paused
 * Plus `disabled` when browser lacks SpeechRecognition or mic permission is blocked.
 *
 * Strictly CSP-clean: uses data attributes and class toggles only (no inline style attributes).
 */

import { t } from "../i18n.js";
import { STATES, handleSealTap, subscribe } from "../state.js";

const AudioCtx = window.AudioContext || window.webkitAudioContext || null;

export function initSeal() {
  const sealBtn = document.getElementById("seal-btn");
  const sealWell = document.getElementById("seal-well");
  const sealLabel = document.getElementById("seal-label");
  if (!sealBtn || !sealLabel) {
    return;
  }

  let meterStream = null;
  let meterCtx = null;
  let meterRafId = null;
  let meterDelayTimer = null;
  let meterWanted = false;
  let meterFailed = false;
  let currentBand = "";

  function clearAudioAttributes() {
    currentBand = "";
    if (sealWell) {
      delete sealWell.dataset.audioMode;
      delete sealWell.dataset.audioBand;
    }
  }

  function stopAudioMeter() {
    meterWanted = false;
    if (meterDelayTimer !== null) {
      window.clearTimeout(meterDelayTimer);
      meterDelayTimer = null;
    }
    if (meterRafId !== null) {
      window.cancelAnimationFrame(meterRafId);
      meterRafId = null;
    }
    if (meterStream) {
      meterStream.getTracks().forEach((track) => {
        try {
          track.stop();
        } catch {
          // Ignore track stop errors
        }
      });
      meterStream = null;
    }
    if (meterCtx) {
      const ctx = meterCtx;
      meterCtx = null;
      ctx.close().catch(() => {});
    }
    clearAudioAttributes();
  }

  function canUseAudioMeter() {
    if (meterFailed || !AudioCtx || !navigator.mediaDevices?.getUserMedia) {
      return false;
    }
    // Avoid dual mic stream contention with SpeechRecognition on Android
    if (/Android/i.test(navigator.userAgent || "")) {
      return false;
    }
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      return false;
    }
    return true;
  }

  function quantizeLevelToBand(rms) {
    if (rms < 0.015) return "0";
    if (rms < 0.04) return "1";
    if (rms < 0.085) return "2";
    if (rms < 0.15) return "3";
    return "4";
  }

  function startAudioMeter() {
    if (meterWanted || !sealWell || !canUseAudioMeter()) {
      return;
    }
    meterWanted = true;

    // Wait briefly so SpeechRecognition acquires the microphone first
    meterDelayTimer = window.setTimeout(async () => {
      meterDelayTimer = null;
      if (!meterWanted) {
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
        if (!meterWanted) {
          stream.getTracks().forEach((tr) => tr.stop());
          return;
        }

        const ctx = new AudioCtx();
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.72;
        source.connect(analyser);

        const samples = new Uint8Array(analyser.fftSize);
        meterStream = stream;
        meterCtx = ctx;
        sealWell.dataset.audioMode = "live";
        sealWell.dataset.audioBand = "0";
        currentBand = "0";

        const tick = () => {
          if (!meterWanted || !meterCtx) {
            return;
          }
          analyser.getByteTimeDomainData(samples);
          let sumSq = 0;
          for (let i = 0; i < samples.length; i += 1) {
            const norm = (samples[i] - 128) / 128;
            sumSq += norm * norm;
          }
          const rms = Math.sqrt(sumSq / samples.length);
          const band = quantizeLevelToBand(rms);
          if (band !== currentBand) {
            currentBand = band;
            sealWell.dataset.audioBand = band;
          }
          meterRafId = window.requestAnimationFrame(tick);
        };
        meterRafId = window.requestAnimationFrame(tick);
      } catch {
        // Progressive enhancement: fall back cleanly to CSS pulse
        meterFailed = true;
        stopAudioMeter();
      }
    }, 160);
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopAudioMeter();
    }
  });

  sealBtn.addEventListener("click", () => {
    handleSealTap();
  });

  subscribe((st) => {
    const isBusy =
      st.phase === STATES.INTERPRETING || st.phase === STATES.SAVING;
    const isListening = st.phase === STATES.LISTENING;
    const visualState = st.sealState || "idle";

    let labelText = t("seal_idle");
    if (visualState === "thinking" || isBusy) {
      labelText = t("seal_busy");
    } else if (visualState === "speaking") {
      labelText = t("seal_speaking");
    } else if (visualState === "listening" || isListening) {
      labelText = t("seal_listening");
    } else if (visualState === "paused") {
      labelText = t("seal_paused");
    }

    sealBtn.dataset.state = visualState;
    if (sealWell) {
      sealWell.dataset.state = visualState;
    }
    sealBtn.disabled = isBusy || !st.speechSupported;
    sealBtn.setAttribute("aria-pressed", isListening ? "true" : "false");
    sealBtn.setAttribute("aria-label", labelText);
    sealLabel.textContent = labelText;

    if (visualState === "listening" || isListening) {
      startAudioMeter();
    } else {
      stopAudioMeter();
    }
  });
}
