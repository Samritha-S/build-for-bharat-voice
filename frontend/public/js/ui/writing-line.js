/**
 * Ruled writing line component under the brass seal (js/ui/writing-line.js).
 * Renders final words in full ink and interim words at 55% ink opacity using textContent.
 */

import { subscribe } from "../state.js";

export function initWritingLine() {
  const lineEl = document.getElementById("writing-line");
  if (!lineEl) {
    return;
  }

  subscribe((st) => {
    lineEl.replaceChildren();

    if (st.finalText) {
      const finalSpan = document.createElement("span");
      finalSpan.className = "writing-word-final";
      finalSpan.textContent = st.interimText ? `${st.finalText} ` : st.finalText;
      lineEl.appendChild(finalSpan);
    }

    if (st.interimText) {
      const interimSpan = document.createElement("span");
      interimSpan.className = "writing-word-interim";
      interimSpan.textContent = st.interimText;
      lineEl.appendChild(interimSpan);
    }
  });
}
