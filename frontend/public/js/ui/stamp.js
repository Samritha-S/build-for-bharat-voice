/**
 * Rectangular double-bordered "Saved" stamp component on the khata paper page (js/ui/stamp.js).
 *
 * Implements design.md sections 8.4 & 8.6:
 * - Lands at 820 ms from save start: scale 1.35 -> 1, opacity 0 -> 1 over 140 ms,
 *   holds 700 ms, fades over 300 ms, rotated -6 degrees, mix-blend-mode: multiply.
 * - Under prefers-reduced-motion: shows immediately for 1000 ms with no transforms.
 * - Self-contained visual timer so it never blocks the session from listening 400 ms after speech ends.
 */

import { t } from "../i18n.js";
import { STATES, subscribe } from "../state.js";

const STAMP_LAND_DELAY_MS = 820;
const STAMP_SEQUENCE_MS = 1140; // 140ms land + 700ms hold + 300ms fade
const STAMP_REDUCED_HOLD_MS = 1000;

export function initStamp() {
  const stampBox = document.getElementById("stamp-box");
  const stampText = document.getElementById("stamp-text");
  if (!stampBox || !stampText) {
    return;
  }

  let lastPhase = null;
  let saveStartedAt = 0;
  let savingKind = "entry";
  let landTimerId = null;
  let hideTimerId = null;

  function clearTimers() {
    if (landTimerId !== null) {
      window.clearTimeout(landTimerId);
      landTimerId = null;
    }
    if (hideTimerId !== null) {
      window.clearTimeout(hideTimerId);
      hideTimerId = null;
    }
  }

  function hideStamp() {
    stampBox.classList.add("is-hidden");
    stampBox.classList.remove("is-stamping", "is-stamp-reduced");
  }

  subscribe((st) => {
    stampText.textContent = t("stamp");

    if (st.phase === STATES.SAVING && lastPhase !== STATES.SAVING) {
      saveStartedAt = performance.now();
      savingKind = st.parchi?.kind || "entry";
      clearTimers();
      hideStamp();
    }

    if (st.phase === STATES.SAVED && lastPhase !== STATES.SAVED) {
      clearTimers();
      hideStamp();

      const prefersReduced = Boolean(
        window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
      );

      if (prefersReduced) {
        stampBox.classList.remove("is-hidden");
        stampBox.classList.add("is-stamp-reduced");
        hideTimerId = window.setTimeout(() => {
          hideTimerId = null;
          hideStamp();
        }, STAMP_REDUCED_HOLD_MS);
      } else {
        const elapsed = saveStartedAt > 0 ? performance.now() - saveStartedAt : 0;
        const waitMs =
          savingKind === "undo"
            ? 0
            : Math.max(0, STAMP_LAND_DELAY_MS - elapsed);

        landTimerId = window.setTimeout(() => {
          landTimerId = null;
          stampBox.classList.remove("is-hidden", "is-stamp-reduced");
          stampBox.classList.add("is-stamping");

          hideTimerId = window.setTimeout(() => {
            hideTimerId = null;
            hideStamp();
          }, STAMP_SEQUENCE_MS);
        }, waitMs);
      }
    }

    lastPhase = st.phase;
  });
}
