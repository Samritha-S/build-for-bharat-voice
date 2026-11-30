/**
 * Stamp component for the "Saved" confirmation mark (js/ui/stamp.js).
 */

import { t } from "../i18n.js";
import { STATES, subscribe } from "../state.js";

export function initStamp() {
  const stampBox = document.getElementById("stamp-box");
  const stampText = document.getElementById("stamp-text");
  if (!stampBox || !stampText) {
    return;
  }

  subscribe((st) => {
    stampText.textContent = t("stamp");
    if (st.phase === STATES.SAVED) {
      stampBox.classList.remove("is-hidden");
    } else {
      stampBox.classList.add("is-hidden");
    }
  });
}
