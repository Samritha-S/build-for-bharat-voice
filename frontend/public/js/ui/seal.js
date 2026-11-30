/**
 * Brass seal (microphone button) UI component (js/ui/seal.js).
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
    const isDisabled = !st.speechSupported || st.micBlocked;

    let visualState = "idle";
    let labelText = t("seal_idle");

    if (isBusy) {
      visualState = "busy";
      labelText = t("seal_busy");
    } else if (isListening) {
      visualState = "listening";
      labelText = t("seal_listening");
    } else if (isDisabled) {
      visualState = "disabled";
      labelText = t("seal_idle");
    }

    sealBtn.dataset.state = visualState;
    sealBtn.disabled = isBusy || !st.speechSupported;
    sealBtn.setAttribute("aria-pressed", isListening ? "true" : "false");
    sealBtn.setAttribute("aria-label", labelText);
    sealLabel.textContent = labelText;
  });
}
