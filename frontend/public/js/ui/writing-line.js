/**
 * Ruled writing line component under the brass seal (js/ui/writing-line.js).
 * - Renders spoken words with a 120ms left-to-right fountain-pen ink reveal per new word.
 * - Interim words render at 55% ink opacity and transition to full ink when final.
 * - Updates words incrementally so unchanged words never re-animate on unrelated state ticks.
 * - Uses document.createElement and textContent only (strictly CSP-safe, no innerHTML, no inline style).
 */

import { subscribe } from "../state.js";

function isDebugEnabled() {
  try {
    return new URLSearchParams(window.location.search).get("debug") === "1";
  } catch {
    return false;
  }
}

function splitWords(text) {
  if (!text) {
    return [];
  }
  return String(text).trim().split(/\s+/).filter(Boolean);
}

export function initWritingLine() {
  const lineEl = document.getElementById("writing-line");
  const debugEl = document.getElementById("debug-transcripts");
  if (!lineEl) {
    return;
  }

  const showDebug = isDebugEnabled();
  let lastFinal = null;
  let lastInterim = null;
  let lastDebugKey = null;
  let rendered = [];

  subscribe((st) => {
    const finalStr = st.finalText || "";
    const interimStr = st.interimText || "";

    if (finalStr !== lastFinal || interimStr !== lastInterim) {
      lastFinal = finalStr;
      lastInterim = interimStr;

      const finalWords = splitWords(finalStr);
      const interimWords = splitWords(interimStr);
      const nextTokens = [
        ...finalWords.map((word) => ({ word, isFinal: true })),
        ...interimWords.map((word) => ({ word, isFinal: false })),
      ];

      if (nextTokens.length === 0) {
        lineEl.replaceChildren();
        rendered = [];
      } else {
        const sharedCount = Math.min(rendered.length, nextTokens.length);

        for (let i = 0; i < sharedCount; i += 1) {
          const item = rendered[i];
          const target = nextTokens[i];
          if (item.word !== target.word) {
            item.el.textContent = target.word;
            item.word = target.word;
          }
          if (item.isFinal !== target.isFinal) {
            item.isFinal = target.isFinal;
            item.el.classList.toggle("writing-word--final", target.isFinal);
            item.el.classList.toggle("writing-word--interim", !target.isFinal);
          }
        }

        // Remove any trailing words that disappeared on interim revision
        while (rendered.length > nextTokens.length) {
          const removed = rendered.pop();
          if (removed.spaceNode?.parentNode === lineEl) {
            lineEl.removeChild(removed.spaceNode);
          }
          if (removed.el.parentNode === lineEl) {
            lineEl.removeChild(removed.el);
          }
        }

        // Append newly spoken words with 120ms left-to-right ink reveal
        let newWordIdx = 0;
        for (let i = rendered.length; i < nextTokens.length; i += 1) {
          const target = nextTokens[i];
          let spaceNode = null;
          if (i > 0) {
            spaceNode = document.createTextNode(" ");
            lineEl.appendChild(spaceNode);
          }

          const span = document.createElement("span");
          span.className = target.isFinal
            ? "writing-word writing-word--final writing-word--reveal"
            : "writing-word writing-word--interim writing-word--reveal";

          if (newWordIdx > 0 && newWordIdx <= 3) {
            span.classList.add(`writing-word--step-${newWordIdx}`);
          }
          newWordIdx += 1;

          span.textContent = target.word;
          lineEl.appendChild(span);

          rendered.push({
            el: span,
            spaceNode,
            word: target.word,
            isFinal: target.isFinal,
          });
        }
      }
    }

    if (debugEl) {
      const debugKey = showDebug
        ? `${st.lastRawTranscript || ""}|${(st.lastAlternatives || []).join("|")}`
        : "";
      if (debugKey !== lastDebugKey) {
        lastDebugKey = debugKey;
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
    }
  });
}
