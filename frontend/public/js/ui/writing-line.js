/**
 * Ruled writing line component under the brass seal (js/ui/writing-line.js).
 * - Renders final words in full ink and interim words at 55% ink opacity using textContent.
 * - When the page URL has ?debug=1, displays the raw transcript and up to 3 recognition
 *   alternatives in small text under the writing line.
 */

import { subscribe } from "../state.js";

function isDebugEnabled() {
  try {
    return new URLSearchParams(window.location.search).get("debug") === "1";
  } catch {
    return false;
  }
}

export function initWritingLine() {
  const lineEl = document.getElementById("writing-line");
  const debugEl = document.getElementById("debug-transcripts");
  if (!lineEl) {
    return;
  }

  const showDebug = isDebugEnabled();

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

    if (debugEl) {
      debugEl.replaceChildren();
      if (showDebug && st.lastRawTranscript) {
        const rawLine = document.createElement("p");
        rawLine.textContent = `raw: ${st.lastRawTranscript}`;
        debugEl.appendChild(rawLine);

        const alts = st.lastAlternatives || [];
        for (let i = 0; i < 3; i += 1) {
          const altLine = document.createElement("p");
          altLine.textContent = `alt ${i + 1}: ${alts[i] ?? "-"}`;
          debugEl.appendChild(altLine);
        }
        debugEl.classList.remove("is-hidden");
      } else {
        debugEl.classList.add("is-hidden");
      }
    }
  });
}
