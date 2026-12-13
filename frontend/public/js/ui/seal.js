/**
 * Brass seal (microphone button), voice privacy mode badge, offline voice setup,
 * and unsaved draft recovery UI (js/ui/seal.js).
 *
 * Strictly CSP-clean: uses document.createElement, textContent, data attributes, and class toggles.
 */

import { SUPPORTED_LANGUAGES, t } from "../i18n.js";
import { getLanguageMeta } from "../language-registry.js";
import { onAudioBand } from "../speech.js";
import {
  STATES,
  discardUnsavedDraft,
  downloadOfflineLocaleAction,
  handleSealTap,
  installOfflinePackAction,
  retryUnsavedDraft,
  subscribe,
  toggleAutoLanguage,
  toggleAutoSpeakReplies,
  toggleDataSaverMode,
  toggleOfflineOnlyVoice,
  toggleQuickSave,
  toggleSettings,
  toggleShopMode,
  toggleSttMode,
  triggerPwaInstallAction,
  triggerSwUpdateAction,
} from "../state.js";

function getLanguageDisplayLabel(langCode) {
  const meta = getLanguageMeta(langCode);
  return meta?.nativeName || meta?.englishName || langCode;
}

function offlineStatusKey(status) {
  switch (status) {
    case "available":
      return "offline_status_available";
    case "downloadable":
      return "offline_status_downloadable";
    case "downloading":
      return "offline_status_downloading";
    case "unavailable":
      return "offline_status_unavailable";
    case "checking":
      return "offline_status_checking";
    default:
      return "offline_status_unsupported";
  }
}

function renderOfflineVoicePanel(panel, st) {
  panel.replaceChildren();

  const title = document.createElement("p");
  title.className = "offline-setup-title";
  title.textContent = t("offline_setup_heading");
  panel.appendChild(title);

  const note = document.createElement("p");
  note.className = "offline-setup-note";
  note.textContent = st.offlineCapabilities?.supportsOnDevice
    ? t("offline_pack_download_note")
    : t("voice_offline_unsupported");
  panel.appendChild(note);

  SUPPORTED_LANGUAGES.forEach((langCode) => {
    const status = st.offlineLangStatus?.[langCode] || "unsupported";
    const row = document.createElement("div");
    row.className = "offline-lang-row";

    const info = document.createElement("div");
    info.className = "offline-lang-info";

    const nameEl = document.createElement("strong");
    nameEl.textContent = `${getLanguageDisplayLabel(langCode)} (${langCode})`;

    const statusEl = document.createElement("span");
    statusEl.className = "offline-lang-status";
    statusEl.textContent = t(offlineStatusKey(status));

    info.append(nameEl, statusEl);
    row.appendChild(info);

    if (
      st.offlineCapabilities?.supportsOnDevice &&
      st.offlineCapabilities?.supportsInstall &&
      (status === "downloadable" || status === "downloading")
    ) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "offline-install-btn";
      btn.disabled = Boolean(st.offlineInstallingLang);
      btn.textContent =
        status === "downloading"
          ? t("offline_pack_installing")
          : t("offline_pack_install_btn");
      btn.addEventListener("click", () => {
        installOfflinePackAction(langCode);
      });
      row.appendChild(btn);
    }

    panel.appendChild(row);
  });

  if (st.offlineInstallMessage) {
    const msg = document.createElement("p");
    msg.className = "offline-setup-note";
    msg.textContent = st.offlineInstallMessage;
    panel.appendChild(msg);
  }

  const localeHeading = document.createElement("p");
  localeHeading.className = "offline-setup-title offline-locale-heading";
  localeHeading.textContent = t("offline_locale_section_title");
  panel.appendChild(localeHeading);

  const cachedSet = new Set(st.cachedLocaleCodes || []);
  SUPPORTED_LANGUAGES.forEach((langCode) => {
    const isCached = cachedSet.has(langCode);
    const isDownloading = st.offlineLocaleDownloadingLang === langCode;
    const row = document.createElement("div");
    row.className = "offline-lang-row";

    const info = document.createElement("div");
    info.className = "offline-lang-info";

    const nameEl = document.createElement("strong");
    nameEl.textContent = `${getLanguageDisplayLabel(langCode)} (${langCode})`;

    const statusEl = document.createElement("span");
    statusEl.className = "offline-lang-status";
    statusEl.textContent = isDownloading
      ? t("offline_locale_downloading")
      : isCached
      ? t("offline_locale_cached")
      : t("offline_locale_download_btn");

    info.append(nameEl, statusEl);
    row.appendChild(info);

    if (!isCached) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "offline-install-btn";
      btn.disabled = Boolean(st.offlineLocaleDownloadingLang);
      btn.textContent = isDownloading
        ? t("offline_locale_downloading")
        : t("offline_locale_download_btn");
      btn.addEventListener("click", () => {
        downloadOfflineLocaleAction(langCode);
      });
      row.appendChild(btn);
    }

    panel.appendChild(row);
  });

  if (st.offlineLocaleMessage) {
    const lMsg = document.createElement("p");
    lMsg.className = "offline-setup-note";
    lMsg.textContent = st.offlineLocaleMessage;
    panel.appendChild(lMsg);
  }
}

function renderUnsavedDraftBox(box, st) {
  const draft = st.unsavedTranscriptDraft;
  if (!draft) {
    box.replaceChildren();
    box.classList.add("is-hidden");
    return;
  }

  box.classList.remove("is-hidden");
  box.replaceChildren();

  const textEl = document.createElement("p");
  textEl.className = "unsaved-draft-text";
  textEl.textContent = `"${draft.text}"`;
  box.appendChild(textEl);

  const actions = document.createElement("div");
  actions.className = "unsaved-draft-actions";

  const retryBtn = document.createElement("button");
  retryBtn.type = "button";
  retryBtn.className = "unsaved-retry-btn";
  retryBtn.textContent = t("retry_save_btn");
  retryBtn.addEventListener("click", () => {
    retryUnsavedDraft();
  });

  const discardBtn = document.createElement("button");
  discardBtn.type = "button";
  discardBtn.className = "unsaved-discard-btn";
  discardBtn.textContent = t("discard_draft_btn");
  discardBtn.addEventListener("click", () => {
    discardUnsavedDraft();
  });

  actions.append(retryBtn, discardBtn);
  box.appendChild(actions);
}

export function initSeal() {
  const sealBtn = document.getElementById("seal-btn");
  const sealWell = document.getElementById("seal-well");
  const sealLabel = document.getElementById("seal-label");
  const voiceModeBadge = document.getElementById("voice-mode-badge");
  const shopModeHint = document.getElementById("shop-mode-hint");
  const settingsToggleBtn = document.getElementById("settings-toggle-btn");
  const settingsDrawer = document.getElementById("settings-drawer");
  const shopModeBtn = document.getElementById("shop-mode-btn");
  const autoLangBtn = document.getElementById("auto-lang-btn");
  const quickSaveBtn = document.getElementById("quick-save-btn");
  const sttModeBtn = document.getElementById("stt-mode-btn");
  const voiceDisclosureEl = document.getElementById("voice-privacy-disclosure");
  const offlineOnlyBtn = document.getElementById("offline-only-btn");
  const dataSaverBtn = document.getElementById("data-saver-btn");
  const autoSpeakBtn = document.getElementById("auto-speak-btn");
  const pwaInstallBtn = document.getElementById("pwa-install-btn");
  const swUpdateBtn = document.getElementById("sw-update-btn");
  const offlineVoicePanel = document.getElementById("offline-voice-panel");
  const unsavedDraftBox = document.getElementById("unsaved-draft-box");

  if (!sealBtn || !sealLabel) {
    return;
  }

  let latestVisualState = "idle";
  let lastOfflineKey = "";
  let lastDraftKey = "";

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

  if (settingsToggleBtn) {
    settingsToggleBtn.addEventListener("click", () => {
      toggleSettings();
    });
  }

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

  if (quickSaveBtn) {
    quickSaveBtn.addEventListener("click", () => {
      toggleQuickSave();
    });
  }

  if (sttModeBtn) {
    sttModeBtn.addEventListener("click", () => {
      toggleSttMode();
    });
  }

  if (offlineOnlyBtn) {
    offlineOnlyBtn.addEventListener("click", () => {
      toggleOfflineOnlyVoice();
    });
  }

  if (dataSaverBtn) {
    dataSaverBtn.addEventListener("click", () => {
      toggleDataSaverMode();
    });
  }

  if (autoSpeakBtn) {
    autoSpeakBtn.addEventListener("click", () => {
      toggleAutoSpeakReplies();
    });
  }

  if (pwaInstallBtn) {
    pwaInstallBtn.addEventListener("click", () => {
      triggerPwaInstallAction();
    });
  }

  if (swUpdateBtn) {
    swUpdateBtn.addEventListener("click", () => {
      triggerSwUpdateAction();
    });
  }

  subscribe((st) => {
    const isBusy =
      st.phase === STATES.INTERPRETING || st.phase === STATES.SAVING;
    const visualState = st.sealState || "idle";
    latestVisualState = visualState;

    let labelText = t("seal_idle");
    if (visualState === "thinking" || isBusy) {
      labelText = st.statusMessage || t("seal_busy");
    } else if (visualState === "speaking") {
      labelText = t("seal_speaking");
    } else if (visualState === "waiting") {
      labelText = t("seal_waiting");
    } else if (visualState === "listening") {
      labelText =
        st.activeRecognitionMode === "offline_audio"
          ? t("seal_recording_offline")
          : st.activeRecognitionMode === "sarvam"
            ? t("seal_recording_sarvam")
            : st.probingNotice || t("seal_listening");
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

    if (voiceModeBadge) {
      if (!st.speechSupported) {
        voiceModeBadge.textContent = "";
        voiceModeBadge.classList.add("is-hidden");
      } else if (st.activeRecognitionMode === "sarvam") {
        voiceModeBadge.textContent = t(
          st.sttMode === "codemix" ? "voice_mode_sarvam_codemix" : "voice_mode_sarvam"
        );
        voiceModeBadge.classList.remove("is-hidden");
      } else {
        const modeKey =
          st.activeRecognitionMode === "offline_audio"
            ? "voice_mode_offline_audio"
            : st.activeRecognitionMode === "local"
              ? "voice_mode_local"
              : st.activeRecognitionMode === "offline_typed" ||
                  st.activeRecognitionMode === "offline_only_missing"
                ? "voice_mode_offline_typed"
                : "voice_ready_online";
        voiceModeBadge.textContent = t(modeKey);
        voiceModeBadge.classList.remove("is-hidden");
      }
    }

    if (shopModeHint) {
      const showIdleShopHint = st.shopMode && !st.session.active;
      shopModeHint.textContent = showIdleShopHint
        ? t("shop_mode_idle_hint")
        : "";
      shopModeHint.classList.toggle("is-hidden", !showIdleShopHint);
    }

    if (settingsToggleBtn) {
      settingsToggleBtn.textContent = t("settings_label");
      settingsToggleBtn.setAttribute(
        "aria-expanded",
        st.showSettings ? "true" : "false"
      );
    }

    if (settingsDrawer) {
      settingsDrawer.classList.toggle("is-hidden", !st.showSettings);
    }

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

    if (quickSaveBtn) {
      quickSaveBtn.textContent = t(
        st.quickSave ? "quick_save_on" : "quick_save_off"
      );
      quickSaveBtn.setAttribute(
        "aria-pressed",
        st.quickSave ? "true" : "false"
      );
    }

    if (sttModeBtn) {
      sttModeBtn.textContent = t(
        st.sttMode === "codemix" ? "stt_mode_codemix" : "stt_mode_transcribe"
      );
      sttModeBtn.setAttribute(
        "aria-pressed",
        st.sttMode === "codemix" ? "true" : "false"
      );
    }

    if (voiceDisclosureEl) {
      voiceDisclosureEl.textContent = t("voice_privacy_external_notice");
    }

    if (offlineOnlyBtn) {
      offlineOnlyBtn.textContent = t(
        st.offlineOnlyVoice ? "offline_only_on" : "offline_only_off"
      );
      offlineOnlyBtn.setAttribute(
        "aria-pressed",
        st.offlineOnlyVoice ? "true" : "false"
      );
    }

    if (dataSaverBtn) {
      dataSaverBtn.textContent = t(
        st.dataSaverMode ? "data_saver_on" : "data_saver_off"
      );
      dataSaverBtn.setAttribute(
        "aria-pressed",
        st.dataSaverMode ? "true" : "false"
      );
    }

    if (autoSpeakBtn) {
      autoSpeakBtn.textContent = t(
        st.autoSpeakReplies ? "auto_speak_on" : "auto_speak_off"
      );
      autoSpeakBtn.setAttribute(
        "aria-pressed",
        st.autoSpeakReplies ? "true" : "false"
      );
    }

    if (pwaInstallBtn) {
      pwaInstallBtn.textContent = t("pwa_install_btn");
      pwaInstallBtn.classList.toggle("is-hidden", !st.pwaInstallPromptReady);
    }

    if (swUpdateBtn) {
      swUpdateBtn.textContent = t("sw_update_btn");
      swUpdateBtn.classList.toggle("is-hidden", !st.swUpdateAvailable);
    }

    if (offlineVoicePanel && st.showSettings) {
      const nextOfflineKey = JSON.stringify([
        st.language,
        st.offlineCapabilities?.supportsOnDevice,
        st.offlineLangStatus,
        st.offlineInstallingLang,
        st.offlineInstallMessage,
        st.cachedLocaleCodes,
        st.offlineLocaleDownloadingLang,
        st.offlineLocaleMessage,
      ]);
      if (nextOfflineKey !== lastOfflineKey) {
        lastOfflineKey = nextOfflineKey;
        renderOfflineVoicePanel(offlineVoicePanel, st);
      }
    }

    if (unsavedDraftBox) {
      const nextDraftKey = `${st.language}|${st.unsavedTranscriptDraft?.text || ""}`;
      if (nextDraftKey !== lastDraftKey) {
        lastDraftKey = nextDraftKey;
        renderUnsavedDraftBox(unsavedDraftBox, st);
      }
    }
  });
}
