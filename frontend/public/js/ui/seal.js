/**
 * Brass seal (microphone button) and Shop mode toggle UI component (js/ui/seal.js).
 *
 * Session states:
 * - idle (not started)
 * - listening (open attention window; driven by shared Web Audio stream or CSS pulse fallback)
 * - waiting (Shop mode attention window closed: "Say Khata, or tap")
 * - speaking
 * - thinking (interpreting / saving)
 * - paused
 * - disabled
 *
 * Strictly CSP-clean: uses data attributes and class toggles only (no inline style attributes).
 */

import { t } from "../i18n.js";
import { onAudioBand } from "../speech.js";
import {
  STATES,
  handleSealTap,
  subscribe,
  toggleAutoLanguage,
  toggleShopMode,
} from "../state.js";

export function initSeal() {
  const sealBtn = document.getElementById("seal-btn");
  const sealWell = document.getElementById("seal-well");
  const sealLabel = document.getElementById("seal-label");
  const shopModeBtn = document.getElementById("shop-mode-btn");
  const autoLangBtn = document.getElementById("auto-lang-btn");
  if (!sealBtn || !sealLabel) {
    return;
  }

  let latestVisualState = "idle";

  onAudioBand((band, isLive) => {
    if (!sealWell) {
      return;
    }
    if (isLive && latestVisualState === "listening") {
      sealWell.dataset.audioMode = "live";
      sealWell.dataset.audioBand = band;
    } else {
      delete sealWell.dataset.audioMode;
      delete sealWell.dataset.audioBand;
    }
  });

  sealBtn.addEventListener("click", () => {
    handleSealTap();
  });

  if (shopModeBtn) {
    shopModeBtn.addEventListener("click", () => {
      toggleShopMode();
    });
  }

  if (autoLangBtn) {
    autoLangBtn.addEventListener("click", () => {
      toggleAutoLanguage();
    });
  }

  subscribe((st) => {
    const isBusy =
      st.phase === STATES.INTERPRETING || st.phase === STATES.SAVING;
    const visualState = st.sealState || "idle";
    latestVisualState = visualState;

    let labelText = t("seal_idle");
    if (visualState === "thinking" || isBusy) {
      labelText = t("seal_busy");
    } else if (visualState === "speaking") {
      labelText = t("seal_speaking");
    } else if (visualState === "waiting") {
      labelText = t("seal_waiting");
    } else if (visualState === "listening") {
      labelText = st.probingNotice || t("seal_listening");
    } else if (visualState === "paused") {
      labelText = t("seal_paused");
    } else if (st.probingNotice) {
      labelText = st.probingNotice;
    }

    sealBtn.dataset.state = visualState;
    if (sealWell) {
      sealWell.dataset.state = visualState;
      if (visualState !== "listening") {
        delete sealWell.dataset.audioMode;
        delete sealWell.dataset.audioBand;
      }
    }
    sealBtn.disabled = isBusy || !st.speechSupported;
    sealBtn.setAttribute(
      "aria-pressed",
      visualState === "listening" ? "true" : "false"
    );
    sealBtn.setAttribute("aria-label", labelText);
    sealLabel.textContent = labelText;

    if (shopModeBtn) {
      shopModeBtn.textContent = t(st.shopMode ? "shop_mode_on" : "shop_mode_off");
      shopModeBtn.setAttribute("aria-pressed", st.shopMode ? "true" : "false");
    }

    if (autoLangBtn) {
      autoLangBtn.textContent = t(
        st.autoLanguage ? "auto_lang_on" : "auto_lang_off"
      );
      autoLangBtn.setAttribute(
        "aria-pressed",
        st.autoLanguage ? "true" : "false"
      );
    }
  });
}
