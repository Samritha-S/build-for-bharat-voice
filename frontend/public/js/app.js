/**
 * Application entry point (js/app.js).
 *
 * - Initializes i18n, state store, and UI modules
 * - Wires language tabs, mobile Bolo/Khata tabs, Space key shortcut, and typed fallback form
 */

import { initDebugPanel } from "./debug.js";
import { initI18n, t } from "./i18n.js";
import {
  handleSealTap,
  initStore,
  processTranscript,
  refreshLedgerData,
  setMobileTab,
  subscribe,
  switchLanguage,
  toggleTypedBox,
} from "./state.js";
import { initLedger } from "./ui/ledger.js";
import { initSeal } from "./ui/seal.js";
import { initSlip } from "./ui/slip.js";
import { initStamp } from "./ui/stamp.js";
import { initWritingLine } from "./ui/writing-line.js";

function syncStaticCopy(st) {
  const titleEl = document.getElementById("app-title");
  const taglineEl = document.getElementById("app-tagline");
  const tryHeading = document.getElementById("try-heading");
  const ex1 = document.getElementById("try-ex-1");
  const ex2 = document.getElementById("try-ex-2");
  const ex3 = document.getElementById("try-ex-3");
  const typedInput = document.getElementById("typed-input");
  const typedSubmit = document.getElementById("typed-submit");
  const typedForm = document.getElementById("typed-form");
  const preferTypeBtn = document.getElementById("prefer-type-btn");
  const tabBolo = document.getElementById("tab-btn-bolo");
  const tabKhata = document.getElementById("tab-btn-khata");

  if (titleEl) titleEl.textContent = t("app_title");
  if (taglineEl) taglineEl.textContent = t("tagline");
  if (tryHeading) tryHeading.textContent = t("try_saying");
  if (ex1) ex1.textContent = t("example_1");
  if (ex2) ex2.textContent = t("example_2");
  if (ex3) ex3.textContent = t("example_3");
  if (typedInput) typedInput.placeholder = t("type_placeholder");
  if (typedSubmit) typedSubmit.textContent = t("type_submit");
  if (preferTypeBtn) {
    preferTypeBtn.textContent = t("prefer_to_type");
    preferTypeBtn.setAttribute(
      "aria-expanded",
      st.showTypedBox ? "true" : "false"
    );
  }
  if (typedForm) {
    typedForm.classList.toggle("is-hidden", !st.showTypedBox);
  }
  if (tabBolo) tabBolo.textContent = t("tab_bolo");
  if (tabKhata) tabKhata.textContent = t("tab_khata");

  // Language tabs active state
  document.querySelectorAll(".lang-tab").forEach((btn) => {
    const isActive = btn.dataset.lang === st.language;
    btn.classList.toggle("is-active", isActive);
    btn.setAttribute("aria-selected", isActive ? "true" : "false");
  });

  // Mobile tab bar state
  const book = document.getElementById("khata-book");
  if (book) {
    book.dataset.mobileTab = st.mobileTab;
  }
  document.querySelectorAll(".mobile-tab").forEach((btn) => {
    const isActive = btn.dataset.tab === st.mobileTab;
    btn.classList.toggle("is-active", isActive);
    btn.setAttribute("aria-selected", isActive ? "true" : "false");
  });

  // Voice notice and error banners
  const noticeEl = document.getElementById("voice-notice");
  if (noticeEl) {
    const noticeText = st.exampleHintText
      ? st.exampleHintText
      : st.voiceNoticeKey
        ? t(st.voiceNoticeKey)
        : "";
    if (noticeText) {
      noticeEl.textContent = noticeText;
      noticeEl.classList.remove("is-hidden");
    } else {
      noticeEl.textContent = "";
      noticeEl.classList.add("is-hidden");
    }
  }

  const errorEl = document.getElementById("voice-error");
  if (errorEl) {
    if (st.errorMessage) {
      errorEl.textContent = st.errorMessage;
      errorEl.classList.remove("is-hidden");
    } else {
      errorEl.textContent = "";
      errorEl.classList.add("is-hidden");
    }
  }

  // aria-live polite announcer mirrors heard text, prompts, results, and errors (design.md 8.9)
  const announcer = document.getElementById("live-announcer");
  if (announcer) {
    const liveParts = [];
    if (st.finalText) {
      liveParts.push(st.finalText);
    }
    const primaryMsg =
      st.errorMessage || st.answer?.spoken || st.statusMessage || "";
    if (primaryMsg && primaryMsg !== st.finalText) {
      liveParts.push(primaryMsg);
    }
    const announcement = liveParts.join(". ");
    if (announcer.textContent !== announcement) {
      announcer.textContent = announcement;
    }
  }
}

function wireInteractions() {
  // Language tabs
  document.querySelectorAll(".lang-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const lang = btn.dataset.lang;
      if (lang) {
        switchLanguage(lang);
      }
    });
  });

  // Mobile Bolo / Khata tabs
  document.querySelectorAll(".mobile-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.tab;
      if (tab) {
        setMobileTab(tab);
      }
    });
  });

  // Secondary "Prefer to type?" toggle and typed fallback form
  const preferTypeBtn = document.getElementById("prefer-type-btn");
  const typedForm = document.getElementById("typed-form");
  const typedInput = document.getElementById("typed-input");
  if (preferTypeBtn) {
    preferTypeBtn.addEventListener("click", () => {
      toggleTypedBox();
      if (!typedForm?.classList.contains("is-hidden")) {
        typedInput?.focus();
      }
    });
  }
  if (typedForm && typedInput) {
    typedForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const val = typedInput.value.trim();
      if (val) {
        typedInput.value = "";
        processTranscript(val, [], { fromTyped: true });
      }
    });
  }

  // Space key toggles seal anywhere outside text inputs and buttons
  window.addEventListener("keydown", (e) => {
    if (e.code !== "Space") {
      return;
    }
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "BUTTON") {
      return;
    }
    e.preventDefault();
    handleSealTap();
  });
}

async function bootstrap() {
  initDebugPanel();
  await initI18n();
  initStore();
  initSeal();
  initWritingLine();
  initSlip();
  initStamp();
  initLedger();
  wireInteractions();
  subscribe(syncStaticCopy);
  await refreshLedgerData();
}

bootstrap();
