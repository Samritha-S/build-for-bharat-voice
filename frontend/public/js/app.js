/**
 * Application entry point (js/app.js).
 *
 * - Initializes i18n, state store, and UI modules
 * - Wires language tabs, mobile Bolo/Khata tabs, Space key shortcut, and typed fallback form
 */

import { initDebugPanel } from "./debug.js";
import { initI18n, t } from "./i18n.js";
import {
  getLanguageMeta,
  getLanguageStatusKey,
  getPhase1Languages,
  getPhase2Languages,
} from "./language-registry.js";
import { unlockAudioPlayback } from "./speech.js";
import {
  enterDemoShopUser,
  handleSealTap,
  initAuth,
  initStore,
  loadPublicLanguageCatalogue,
  loginShopUser,
  logoutShopUser,
  processTranscript,
  refreshLedgerData,
  registerShopUser,
  setActiveSection,
  setAuthMode,
  setMobileTab,
  subscribe,
  switchLanguage,
  toggleTypedBox,
} from "./state.js";
import { initLedger } from "./ui/ledger.js";
import { initModulesUI } from "./ui/modules.js";
import { initOfflineUI } from "./ui/offline.js";
import { initSeal } from "./ui/seal.js";
import { initSecurityUI } from "./ui/security.js";
import { initSlip } from "./ui/slip.js";
import { initStamp } from "./ui/stamp.js";
import { initWritingLine } from "./ui/writing-line.js";

let lastLangSelectorRenderKey = "";

function closeAllLangMenus() {
  document.querySelectorAll("[data-lang-selector]").forEach((root) => {
    const trigger = root.querySelector(".lang-selector-trigger");
    const menu = root.querySelector(".lang-menu");
    trigger?.setAttribute("aria-expanded", "false");
    menu?.classList.add("is-hidden");
  });
}

function renderLanguageSelectors(st) {
  const phase1 = getPhase1Languages();
  const phase2 = getPhase2Languages();
  const activeMeta = getLanguageMeta(st.language);
  const renderKey = JSON.stringify([
    st.language,
    activeMeta.verificationStatus,
    phase1.map((e) => [e.code, e.capabilities, e.verificationStatus]),
    phase2.map((e) => e.code),
    t("lang_selector_aria"),
    t("lang_group_available"),
    t("lang_group_coming_soon"),
  ]);
  if (renderKey === lastLangSelectorRenderKey) {
    return;
  }
  lastLangSelectorRenderKey = renderKey;

  document.querySelectorAll("[data-lang-selector]").forEach((root) => {
    const wasOpen = root
      .querySelector(".lang-selector-trigger")
      ?.getAttribute("aria-expanded") === "true";
    root.replaceChildren();

    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "lang-selector-trigger";
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", wasOpen ? "true" : "false");
    trigger.setAttribute(
      "aria-label",
      `${t("lang_selector_aria")}: ${activeMeta.nativeName}`
    );

    const trigName = document.createElement("span");
    trigName.className = "lang-trigger-name";
    trigName.lang = activeMeta.htmlLang;
    trigName.textContent = activeMeta.nativeName;

    const trigBadge = document.createElement("span");
    const activeStatusKey = getLanguageStatusKey(activeMeta);
    trigBadge.className = `lang-status-tag lang-status-${activeMeta.verificationStatus}`;
    trigBadge.textContent = t(activeStatusKey);

    const caret = document.createElement("span");
    caret.className = "lang-trigger-caret";
    caret.setAttribute("aria-hidden", "true");
    caret.textContent = "▾";

    trigger.append(trigName, trigBadge, caret);

    const menu = document.createElement("div");
    menu.className = wasOpen ? "lang-menu" : "lang-menu is-hidden";
    menu.setAttribute("role", "listbox");
    menu.setAttribute("aria-label", t("lang_selector_aria"));

    const availHeading = document.createElement("div");
    availHeading.className = "lang-menu-heading";
    availHeading.textContent = t("lang_group_available");
    menu.appendChild(availHeading);

    phase1.forEach((entry) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("role", "option");
      const isActive = entry.code === st.language;
      btn.className = isActive ? "lang-option is-active" : "lang-option";
      btn.dataset.lang = entry.code;
      btn.lang = entry.htmlLang;
      btn.dir = entry.direction || "ltr";
      btn.setAttribute("aria-selected", isActive ? "true" : "false");

      const left = document.createElement("span");
      left.className = "lang-option-labels";
      const nativeEl = document.createElement("span");
      nativeEl.className = "lang-option-native";
      nativeEl.textContent = entry.nativeName;
      const enEl = document.createElement("span");
      enEl.className = "lang-option-en";
      enEl.textContent = entry.englishName;
      left.append(nativeEl, enEl);

      const badge = document.createElement("span");
      const stKey = getLanguageStatusKey(entry);
      badge.className = `lang-status-tag lang-status-${entry.verificationStatus}`;
      badge.textContent = t(stKey);

      btn.append(left, badge);
      btn.addEventListener("click", async () => {
        closeAllLangMenus();
        await switchLanguage(entry.code);
      });
      menu.appendChild(btn);
    });

    const soonHeading = document.createElement("div");
    soonHeading.className = "lang-menu-heading";
    soonHeading.textContent = t("lang_group_coming_soon");
    menu.appendChild(soonHeading);

    phase2.forEach((entry) => {
      const item = document.createElement("button");
      item.type = "button";
      item.setAttribute("role", "option");
      item.className = "lang-option is-disabled";
      item.disabled = true;
      item.setAttribute("aria-disabled", "true");
      item.dataset.lang = entry.code;
      item.lang = entry.htmlLang;
      item.dir = entry.direction || "ltr";

      const left = document.createElement("span");
      left.className = "lang-option-labels";
      const nativeEl = document.createElement("span");
      nativeEl.className = "lang-option-native";
      nativeEl.textContent = entry.nativeName;
      const enEl = document.createElement("span");
      enEl.className = "lang-option-en";
      enEl.textContent = entry.englishName;
      left.append(nativeEl, enEl);

      const badge = document.createElement("span");
      badge.className = "lang-status-tag lang-status-candidate";
      badge.textContent = t("lang_status_coming_soon");

      item.append(left, badge);
      menu.appendChild(item);
    });

    trigger.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const isExpanded = trigger.getAttribute("aria-expanded") === "true";
      closeAllLangMenus();
      if (!isExpanded) {
        trigger.setAttribute("aria-expanded", "true");
        menu.classList.remove("is-hidden");
      }
    });

    root.append(trigger, menu);
  });
}

function syncStaticCopy(st) {
  const titleEl = document.getElementById("app-title");
  const taglineEl = document.getElementById("app-tagline");
  const voicePromptEl = document.getElementById("voice-prompt-heading");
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
  document.title = t("app_title");
  if (taglineEl) taglineEl.textContent = t("tagline");
  if (voicePromptEl) voicePromptEl.textContent = t("voice_prompt_heading");
  if (tryHeading) tryHeading.textContent = t("try_saying");
  if (ex1) ex1.textContent = t("example_1");
  if (ex2) ex2.textContent = t("example_2");
  if (ex3) ex3.textContent = t("example_3");
  if (typedInput) {
    typedInput.placeholder = t("type_placeholder");
    typedInput.setAttribute("aria-label", t("type_placeholder"));
  }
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

  renderLanguageSelectors(st);

  // Mobile tab bar state & Auth Gate visibility
  const authGate = document.getElementById("auth-gate");
  const book = document.getElementById("khata-book");
  const isAuthed = Boolean(st.authUser);
  if (authGate) {
    authGate.classList.toggle("is-hidden", !st.authReady || isAuthed);
    authGate.setAttribute("aria-label", t("auth_gate_aria"));
  }
  if (book) {
    book.classList.toggle("is-hidden", !st.authReady || !isAuthed);
    book.dataset.mobileTab = st.mobileTab;
  }

  const secBtnEl = document.getElementById("security-nav-btn");
  const secDotEl = document.getElementById("security-alert-dot");
  if (secBtnEl) {
    const lblSpan = secBtnEl.querySelector(".security-nav-label");
    if (lblSpan) lblSpan.textContent = t("nav_security");
    secBtnEl.classList.toggle("is-hidden", !isAuthed);
    secBtnEl.classList.toggle("is-active", st.activeSection === "security");
    secBtnEl.setAttribute("aria-label", t("nav_security"));
    secBtnEl.setAttribute("title", t("nav_security"));
  }
  if (secDotEl) {
    const sec = st.securitySummary || {};
    const totalAlerts =
      (sec.pending_approvals_count || 0) + (sec.unread_notifications_count || 0);
    secDotEl.textContent = String(totalAlerts);
    secDotEl.classList.toggle("is-hidden", !isAuthed || totalAlerts <= 0);
  }
  const logoutBtnEl = document.getElementById("logout-btn");
  const authShopLabel = document.getElementById("auth-shop-label");
  if (logoutBtnEl) {
    logoutBtnEl.textContent = t("auth_sign_out");
    logoutBtnEl.classList.toggle("is-hidden", !isAuthed);
  }
  if (authShopLabel) {
    authShopLabel.textContent = st.authShop?.name || "";
    authShopLabel.classList.toggle("is-hidden", !isAuthed || !st.authShop?.name);
  }

  const authTitleEl = document.getElementById("auth-title");
  const authSubtitleEl = document.getElementById("auth-subtitle");
  const authTabsEl = document.getElementById("auth-tabs");
  const authTabLogin = document.getElementById("auth-tab-login");
  const authTabReg = document.getElementById("auth-tab-register");
  const authShopLabelText = document.getElementById("auth-shop-label-text");
  const authShopInput = document.getElementById("auth-shop-input");
  const authUserLabelText = document.getElementById("auth-user-label-text");
  const authUserInput = document.getElementById("auth-user-input");
  const authPassLabelText = document.getElementById("auth-pass-label-text");
  const authPassToggle = document.getElementById("auth-pass-toggle");

  if (authTitleEl) authTitleEl.textContent = t("app_title");
  if (authSubtitleEl) authSubtitleEl.textContent = t("auth_subtitle");
  if (authTabsEl) authTabsEl.setAttribute("aria-label", t("auth_mode_aria"));
  if (authTabLogin) authTabLogin.textContent = t("auth_tab_signin");
  if (authTabReg) authTabReg.textContent = t("auth_tab_register");
  if (authShopLabelText) authShopLabelText.textContent = t("auth_shop_name");
  if (authShopInput) authShopInput.placeholder = t("auth_shop_placeholder");
  if (authUserLabelText) authUserLabelText.textContent = t("auth_username");
  if (authUserInput) authUserInput.placeholder = t("auth_username_placeholder");
  if (authPassLabelText) authPassLabelText.textContent = t("auth_password");

  const isRegister = st.authMode === "register";
  const authShopWrap = document.getElementById("auth-shop-wrap");
  const authSubmitBtn = document.getElementById("auth-submit-btn");
  const authErrorEl = document.getElementById("auth-error");
  const authPassInput = document.getElementById("auth-pass-input");
  if (authShopWrap) authShopWrap.classList.toggle("is-hidden", !isRegister);
  if (authSubmitBtn) {
    authSubmitBtn.disabled = Boolean(st.authSubmitting);
    authSubmitBtn.textContent = isRegister
      ? t("auth_submit_register")
      : t("auth_submit_signin");
  }
  const authDemoDivider = document.getElementById("auth-demo-divider-text");
  const authDemoBtn = document.getElementById("auth-demo-btn");
  const authDemoHint = document.getElementById("auth-demo-hint");
  if (authDemoDivider) authDemoDivider.textContent = t("auth_or_divider");
  if (authDemoBtn) {
    authDemoBtn.disabled = Boolean(st.authSubmitting);
    authDemoBtn.textContent = st.authSubmitting
      ? t("auth_demo_loading")
      : t("auth_demo_btn");
  }
  if (authDemoHint) authDemoHint.textContent = t("auth_demo_hint");
  if (authPassInput) {
    authPassInput.autocomplete = isRegister ? "new-password" : "current-password";
    authPassInput.placeholder = t("auth_password_placeholder");
  }
  if (authPassToggle && authPassInput) {
    const showing = authPassInput.type === "text";
    authPassToggle.textContent = t(showing ? "auth_hide_password" : "auth_show_password");
    authPassToggle.setAttribute(
      "aria-label",
      t(showing ? "auth_hide_password_aria" : "auth_show_password_aria")
    );
  }
  if (authErrorEl) {
    const errText = st.authErrorKey ? t(st.authErrorKey) : st.authError;
    if (errText) {
      authErrorEl.textContent = errText;
      authErrorEl.classList.remove("is-hidden");
    } else {
      authErrorEl.textContent = "";
      authErrorEl.classList.add("is-hidden");
    }
  }
  document.querySelectorAll(".auth-tab").forEach((btn) => {
    const active = btn.dataset.authMode === st.authMode;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  const panelKhata = document.getElementById("panel-khata");
  if (panelKhata) {
    panelKhata.dataset.section = st.activeSection;
    panelKhata.setAttribute("aria-label", t("khata_ledger_aria"));
  }

  const desktopNav = document.getElementById("desktop-section-tabs");
  if (desktopNav) {
    desktopNav.setAttribute("aria-label", t("nav_sections_aria"));
  }
  const mobileNav = document.getElementById("mobile-book-nav");
  if (mobileNav) {
    mobileNav.setAttribute("aria-label", t("nav_chapters_aria"));
  }

  const voiceFab = document.getElementById("mobile-voice-fab");
  if (voiceFab) {
    const voiceLabel = t("nav_voice");
    const fabSpan = voiceFab.querySelector(".fab-label");
    if (fabSpan) fabSpan.textContent = voiceLabel;
    voiceFab.setAttribute("aria-label", voiceLabel);
    voiceFab.setAttribute("title", voiceLabel);
  }

  document.querySelectorAll(".mobile-chapter-btn").forEach((btn) => {
    const dest = btn.dataset.mobileDest;
    const navKey = btn.dataset.navKey;
    if (navKey) {
      const translated = t(navKey);
      const labelSpan = btn.querySelector(".chapter-label");
      if (labelSpan) labelSpan.textContent = translated;
      btn.setAttribute("aria-label", translated);
      btn.setAttribute("title", translated);
    }
    const isActive =
      st.mobileTab === "khata" && st.activeSection === dest;
    btn.classList.toggle("is-active", isActive);
    btn.setAttribute("aria-selected", isActive ? "true" : "false");
  });

  document.querySelectorAll(".section-tab").forEach((btn) => {
    const navKey = btn.dataset.navKey;
    if (navKey) {
      const translated = t(navKey);
      btn.textContent = translated;
      btn.setAttribute("aria-label", translated);
      btn.setAttribute("title", translated);
    }
    const isActive = btn.dataset.section === st.activeSection;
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
  // Close language dropdown on outside click or Escape
  document.addEventListener("click", (ev) => {
    if (!ev.target?.closest?.("[data-lang-selector]")) {
      closeAllLangMenus();
    }
  });
  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      closeAllLangMenus();
    }
  });

  // Mobile book-index chapter tabs (Overview, Khata, Promises, Lost Sales, Aaya Kya?)
  document.querySelectorAll(".mobile-chapter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dest = btn.dataset.mobileDest;
      if (dest) {
        setActiveSection(dest);
      }
    });
  });

  // Persistent golden Voice button on mobile chapter screens
  const voiceFab = document.getElementById("mobile-voice-fab");
  if (voiceFab) {
    voiceFab.addEventListener("click", () => {
      setMobileTab("bolo");
    });
  }

  // Password visibility toggle on auth card
  const passToggle = document.getElementById("auth-pass-toggle");
  const passField = document.getElementById("auth-pass-input");
  if (passToggle && passField) {
    passToggle.addEventListener("click", () => {
      const showing = passField.type === "text";
      passField.type = showing ? "password" : "text";
      passToggle.textContent = t(
        showing ? "auth_show_password" : "auth_hide_password"
      );
      passToggle.setAttribute("aria-pressed", showing ? "false" : "true");
      passToggle.setAttribute(
        "aria-label",
        t(showing ? "auth_show_password_aria" : "auth_hide_password_aria")
      );
    });
  }

  // Paper section tabs (Overview, Khata, Promises, Lost Sales, Aaya Kya?)
  document.querySelectorAll(".section-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sec = btn.dataset.section;
      if (sec) {
        setActiveSection(sec);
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
      unlockAudioPlayback();
      const val = typedInput.value.trim();
      if (val) {
        typedInput.value = "";
        processTranscript(val, [], { fromTyped: true });
      }
    });
  }

  // Auth tabs, login/register form, and Sign Out button
  document.querySelectorAll(".auth-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.authMode;
      if (mode) setAuthMode(mode);
    });
  });

  const authForm = document.getElementById("auth-form");
  const authShopInput = document.getElementById("auth-shop-input");
  const authUserInput = document.getElementById("auth-user-input");
  const authPassInput = document.getElementById("auth-pass-input");
  if (authForm && authUserInput && authPassInput) {
    authForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const username = authUserInput.value.trim();
      const isReg = document
        .getElementById("auth-tab-register")
        ?.classList.contains("is-active");
      const ok = isReg
        ? await registerShopUser({
            shop_name: authShopInput?.value.trim() || "",
            username,
            password: authPassInput.value,
          })
        : await loginShopUser({ username, password: authPassInput.value });
      if (ok) {
        authPassInput.value = "";
      }
    });
  }

  const authDemoBtn = document.getElementById("auth-demo-btn");
  if (authDemoBtn) {
    authDemoBtn.addEventListener("click", () => {
      enterDemoShopUser();
    });
  }

  const secNavBtn = document.getElementById("security-nav-btn");
  if (secNavBtn) {
    secNavBtn.addEventListener("click", () => {
      setActiveSection("security");
    });
  }

  const logoutBtn = document.getElementById("logout-btn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", () => {
      logoutShopUser();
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
  initModulesUI();
  initSecurityUI();
  initOfflineUI();
  wireInteractions();
  subscribe(syncStaticCopy);
  loadPublicLanguageCatalogue();
  const authenticated = await initAuth();
  if (authenticated) {
    await refreshLedgerData();
  }
}

bootstrap();
