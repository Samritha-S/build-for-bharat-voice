/**
 * Brass seal (microphone button) UI component (js/ui/seal.js).
 *
 * Seal states (Addendum 3.1 & 3.4):
 * - idle (not started)
 * - listening
 * - speaking
 * - thinking (busy)
 * - paused
 * - disabled
 */

import { t } from "../i18n.js";
import { STATES, handleSealTap, subscribe } from "../state.js";

export function initSeal() {
  const sealBtn = document.getElementById("seal-btn");
  const sealLabel = document.getElementById("seal-label");
  if (!sealBtn || !sealLabel) {
    return;
  }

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
    sealBtn.disabled = isBusy || !st.speechSupported;
    sealBtn.setAttribute("aria-pressed", isListening ? "true" : "false");
    sealBtn.setAttribute("aria-label", labelText);
    sealLabel.textContent = labelText;
  });
}
