/**
 * Offline-First Connection Indicator, Sync Ledger Drawer, Local Device Lock Modal,
 * Shop Vocabulary & Language Expansion Manager, and Safe Logout Warning (js/ui/offline.js).
 *
 * Strictly CSP-clean: uses document.createElement, textContent, CSS classes (no innerHTML, no inline styles).
 */

import { formatNumber, formatRupees } from "../format.js";
import { t } from "../i18n.js";
import { LANGUAGE_REGISTRY } from "../language-registry.js";
import { getOfflineAudio } from "../offline-db.js";
import {
  addVocabularyTermAction,
  cancelLogoutAction,
  confirmLogoutAction,
  deleteVocabularyTermAction,
  discardQueueItemAction,
  lockLocalNowAction,
  removeLocalPinAction,
  resolveConflictApplyLocalAction,
  resolveConflictKeepServerAction,
  retryQueueItemAction,
  reviewQueuedItemAction,
  setLocalPinAction,
  subscribe,
  toggleSyncDrawer,
  triggerSyncNow,
  unlockLocalPinAction,
} from "../state.js";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function syncStatusKey(status) {
  switch (status) {
    case "saved_on_device":
      return "sync_status_saved_on_device";
    case "waiting_for_connection":
      return "sync_status_waiting";
    case "awaiting_transcription":
      return "sync_status_awaiting_transcription";
    case "awaiting_confirmation":
      return "sync_status_awaiting_confirmation";
    case "synchronising":
      return "sync_status_synchronising";
    case "synced":
      return "sync_status_synced";
    case "requires_attention":
      return "sync_status_requires_attention";
    case "sync_failed":
      return "sync_status_failed";
    default:
      return "sync_status_waiting";
  }
}

function renderConnectionBanner(bar, st) {
  const labelEl = bar.querySelector("#conn-status-text");
  const countEl = bar.querySelector("#conn-pending-count");
  const openBtn = bar.querySelector("#conn-sync-open-btn");

  const queue = st.syncQueue || [];
  const attentionItems = queue.filter((q) => q.status === "requires_attention");
  const pendingItems = queue.filter((q) => q.status !== "synced");

  bar.dataset.conn = !st.isOnline
    ? "offline"
    : st.syncInProgress
      ? "syncing"
      : attentionItems.length > 0
        ? "conflict"
        : pendingItems.length > 0
          ? "pending"
          : "online";

  let text = t("conn_online_synced");
  if (st.syncInProgress) {
    text = t("conn_syncing");
  } else if (attentionItems.length > 0) {
    text = t("conn_conflict", { count: formatNumber(attentionItems.length) });
  } else if (!st.isOnline) {
    text =
      pendingItems.length > 0
        ? `${t("conn_offline")} (${t("conn_pending", { count: formatNumber(pendingItems.length) })})`
        : t("conn_offline");
  } else if (pendingItems.length > 0) {
    text = t("conn_pending", { count: formatNumber(pendingItems.length) });
  }

  if (labelEl) labelEl.textContent = text;
  if (countEl) {
    countEl.textContent = pendingItems.length > 0 ? formatNumber(pendingItems.length) : "";
    countEl.classList.toggle("is-hidden", pendingItems.length === 0);
  }
  if (openBtn) {
    openBtn.textContent = t(pendingItems.length > 0 ? "sync_drawer_review_btn" : "sync_drawer_btn");
    openBtn.setAttribute("aria-expanded", st.showSyncDrawer ? "true" : "false");
  }
}

function renderConflictCard(item, st) {
  const card = el("div", "sync-item-card sync-item-card--conflict");
  const top = el("div", "sync-item-top");
  top.append(
    el("strong", "sync-item-title", item.summary || item.operation_type),
    el("span", "sync-status-pill sync-status-pill--conflict", t(syncStatusKey(item.status)))
  );
  card.appendChild(top);

  const cd = item.conflict_data;
  if (cd) {
    const desc = el("p", "sync-item-meta");
    if (cd.module === "khata") {
      desc.textContent = t("conflict_khata_desc", {
        customer: cd.customer_name || "",
        expected: formatRupees(cd.expected_balance || 0),
        server: formatRupees(cd.server_balance || 0),
      });
    } else if (cd.module === "promises") {
      desc.textContent = t("conflict_promise_desc", {
        party: cd.party_name || "",
      });
    } else {
      desc.textContent = item.last_error || t("err_sync_conflict");
    }
    card.appendChild(desc);
  } else if (item.last_error) {
    card.appendChild(el("p", "sync-item-meta", item.last_error));
  }

  const actions = el("div", "sync-item-actions");
  if (item.last_error_code === "sync_conflict") {
    const keepBtn = el("button", "biz-secondary-btn", t("conflict_keep_server_btn"));
    keepBtn.type = "button";
    keepBtn.addEventListener("click", () => resolveConflictKeepServerAction(item.client_request_id));

    const applyBtn = el("button", "biz-primary-btn", t("conflict_apply_local_btn"));
    applyBtn.type = "button";
    applyBtn.addEventListener("click", () => resolveConflictApplyLocalAction(item.client_request_id));
    actions.append(keepBtn, applyBtn);
  } else {
    const retryBtn = el("button", "biz-primary-btn", t("sync_retry_btn"));
    retryBtn.type = "button";
    retryBtn.addEventListener("click", () => retryQueueItemAction(item.client_request_id));

    const discardBtn = el("button", "biz-secondary-btn", t("discard_draft_btn"));
    discardBtn.type = "button";
    discardBtn.addEventListener("click", () => discardQueueItemAction(item.client_request_id));
    actions.append(retryBtn, discardBtn);
  }
  card.appendChild(actions);
  return card;
}

function renderQueueCard(item, st) {
  const card = el("div", "sync-item-card");
  const top = el("div", "sync-item-top");
  top.append(
    el("strong", "sync-item-title", item.summary || item.operation_type),
    el("span", "sync-status-pill", t(syncStatusKey(item.status)))
  );
  card.appendChild(top);

  const metaParts = [item.module, item.language];
  if (item.audio_size_bytes > 0) {
    const kb = Math.max(1, Math.round(item.audio_size_bytes / 1024));
    metaParts.push(t("size_kb_label", { kb: formatNumber(kb) }));
  }
  card.appendChild(el("p", "sync-item-meta", metaParts.filter(Boolean).join(" · ")));

  if (item.transcript) {
    card.appendChild(el("p", "sync-item-transcript", `"${item.transcript}"`));
  }
  if (item.last_error && item.status !== "synced") {
    card.appendChild(el("p", "sync-item-err", item.last_error));
  }

  const actions = el("div", "sync-item-actions");
  if (item.audio_id && item.status !== "synced") {
    const playBtn = el("button", "biz-secondary-btn", t("sync_listen_clip_btn"));
    playBtn.type = "button";
    playBtn.addEventListener("click", async () => {
      const rec = await getOfflineAudio(st.authShop?.id, item.audio_id).catch(() => null);
      if (rec?.blob) {
        const url = URL.createObjectURL(rec.blob);
        const audio = new Audio(url);
        audio.addEventListener("ended", () => URL.revokeObjectURL(url), { once: true });
        audio.play().catch(() => {});
      }
    });
    actions.appendChild(playBtn);
  }

  if (item.status === "awaiting_confirmation") {
    const reviewBtn = el("button", "biz-primary-btn", t("sync_review_parchi_btn"));
    reviewBtn.type = "button";
    reviewBtn.addEventListener("click", () => reviewQueuedItemAction(item.client_request_id));
    actions.appendChild(reviewBtn);
  } else if (item.status !== "synced" && item.status !== "synchronising") {
    const retryBtn = el("button", "biz-secondary-btn", t("sync_retry_btn"));
    retryBtn.type = "button";
    retryBtn.addEventListener("click", () => retryQueueItemAction(item.client_request_id));
    actions.appendChild(retryBtn);
  }

  if (item.status !== "synced") {
    const discardBtn = el("button", "biz-secondary-btn", t("discard_draft_btn"));
    discardBtn.type = "button";
    discardBtn.addEventListener("click", () => discardQueueItemAction(item.client_request_id));
    actions.appendChild(discardBtn);
  }

  if (actions.children.length > 0) {
    card.appendChild(actions);
  }
  return card;
}

function syncBodyModalScrollLock() {
  if (typeof document === "undefined" || !document.body) return;
  const ids = [
    "sync-drawer-backdrop",
    "local-lock-backdrop",
    "logout-confirm-backdrop",
    "stepup-backdrop",
  ];
  const anyOpen = ids.some((id) => {
    const node = document.getElementById(id);
    return Boolean(node && !node.classList.contains("is-hidden"));
  });
  document.body.classList.toggle("modal-open", anyOpen);
}

function renderSyncDrawer(backdrop, st) {
  if (!st.showSyncDrawer || !st.authUser) {
    backdrop.classList.add("is-hidden");
    backdrop.replaceChildren();
    syncBodyModalScrollLock();
    return;
  }

  backdrop.classList.remove("is-hidden");
  syncBodyModalScrollLock();

  const existingSheet = backdrop.querySelector(".sync-drawer-sheet");
  const prevScrollTop = existingSheet ? existingSheet.scrollTop : 0;
  const sheet = existingSheet || el("section", "parchi sync-drawer-sheet");
  if (!existingSheet) {
    sheet.setAttribute("role", "dialog");
    sheet.setAttribute("aria-modal", "true");
    sheet.setAttribute("aria-label", t("sync_drawer_title"));
    backdrop.replaceChildren(sheet);
  } else {
    sheet.replaceChildren();
  }

  const headerRow = el("div", "sync-drawer-header");
  headerRow.append(
    el("h2", "sync-drawer-title", t("sync_drawer_title")),
    (() => {
      const closeBtn = el("button", "biz-secondary-btn", t("sync_close_btn"));
      closeBtn.type = "button";
      closeBtn.id = "sync-drawer-close-btn";
      closeBtn.addEventListener("click", () => toggleSyncDrawer(false));
      return closeBtn;
    })()
  );
  sheet.appendChild(headerRow);

  // Storage & Sync summary bar
  const est = st.storageEstimate || {};
  const audioBytes = (st.offlineAudioItems || []).reduce((acc, a) => acc + (a.sizeBytes || 0), 0);
  const usedKb = Math.round((est.usageBytes || 0) / 1024);
  const audioKb = Math.round(audioBytes / 1024);

  const summaryBox = el("div", "sync-summary-box");
  const syncNowBtn = el("button", "biz-primary-btn", st.syncInProgress ? t("conn_syncing") : t("sync_now_btn"));
  syncNowBtn.type = "button";
  syncNowBtn.id = "sync-now-btn";
  syncNowBtn.disabled = Boolean(st.syncInProgress);
  syncNowBtn.addEventListener("click", () => triggerSyncNow({ manual: true, reason: "drawer_manual" }));

  summaryBox.append(
    el("p", "sync-item-meta", t("sync_storage_summary", {
      used_kb: formatNumber(usedKb),
      audio_kb: formatNumber(audioKb),
      persisted: t(est.persisted ? "storage_persisted_yes" : "storage_persisted_no"),
    })),
    syncNowBtn
  );
  sheet.appendChild(summaryBox);

  // Attention / Conflicts
  const queue = st.syncQueue || [];
  const attention = queue.filter((q) => q.status === "requires_attention");
  const pending = queue.filter((q) => q.status !== "synced" && q.status !== "requires_attention");
  const synced = queue.filter((q) => q.status === "synced").slice(0, 10);

  if (attention.length > 0) {
    const sec = el("div", "sync-drawer-section");
    sec.appendChild(el("h3", "sync-section-heading", t("sync_section_attention")));
    attention.forEach((it) => sec.appendChild(renderConflictCard(it, st)));
    sheet.appendChild(sec);
  }

  // Pending Queue
  const pendSec = el("div", "sync-drawer-section");
  pendSec.appendChild(el("h3", "sync-section-heading", t("sync_section_pending")));
  if (pending.length === 0) {
    pendSec.appendChild(el("p", "sync-empty-note", t("sync_no_pending")));
  } else {
    pending.forEach((it) => pendSec.appendChild(renderQueueCard(it, st)));
  }
  sheet.appendChild(pendSec);

  // Recently Synced
  if (synced.length > 0) {
    const synSec = el("div", "sync-drawer-section");
    synSec.appendChild(el("h3", "sync-section-heading", t("sync_section_synced")));
    synced.forEach((it) => synSec.appendChild(renderQueueCard(it, st)));
    sheet.appendChild(synSec);
  }

  // Shop Vocabulary & Language Expansion
  const vocabSec = el("div", "sync-drawer-section");
  vocabSec.appendChild(el("h3", "sync-section-heading", t("vocab_section_title")));
  vocabSec.appendChild(el("p", "sync-item-meta", t("vocab_section_hint")));

  const vocabForm = el("form", "sync-inline-form");
  const termInput = document.createElement("input");
  termInput.type = "text";
  termInput.className = "biz-input";
  termInput.maxLength = 80;
  termInput.placeholder = t("vocab_placeholder");
  const catSel = document.createElement("select");
  catSel.className = "biz-select";
  ["product", "brand", "supplier", "unit", "accounting"].forEach((cat) => {
    const opt = document.createElement("option");
    opt.value = cat;
    opt.textContent = t(`vocab_cat_${cat}`);
    catSel.appendChild(opt);
  });
  const addTermBtn = el("button", "biz-primary-btn", t("vocab_add_btn"));
  addTermBtn.type = "submit";
  vocabForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = termInput.value.trim();
    if (!val) return;
    await addVocabularyTermAction({ term: val, category: catSel.value });
    termInput.value = "";
  });
  vocabForm.append(termInput, catSel, addTermBtn);
  vocabSec.appendChild(vocabForm);

  const termsWrap = el("div", "vocab-chips-wrap");
  (st.shopVocabulary || []).forEach((v) => {
    const chip = el("span", "vocab-chip");
    chip.appendChild(el("span", "", `${v.term} (${t(`vocab_cat_${v.category || "product"}`)})`));
    if (typeof v.id === "number") {
      const del = el("button", "vocab-del-btn", "×");
      del.type = "button";
      del.setAttribute("aria-label", t("vocab_delete_aria"));
      del.addEventListener("click", () => deleteVocabularyTermAction(v.id));
      chip.appendChild(del);
    }
    termsWrap.appendChild(chip);
  });
  vocabSec.appendChild(termsWrap);

  const capabilityLabelKey = (status) => {
    switch (status) {
      case "verified":
        return "lang_support_verified";
      case "beta":
        return "lang_support_beta";
      case "requires_testing":
        return "lang_support_requires_testing";
      case "candidate":
        return "lang_support_candidate";
      case "unsupported":
        return "lang_support_unsupported";
      default:
        return "lang_support_planned";
    }
  };

  const langList = el("details", "biz-add-drawer");
  langList.appendChild(el("summary", "biz-add-summary", t("lang_expansion_title")));
  const langTable = el("div", "lang-matrix-list");
  const regs = st.languageExpansionList?.length
    ? st.languageExpansionList
    : LANGUAGE_REGISTRY.map((l) => ({
        code: l.code,
        native_name: l.nativeName,
        english_name: l.englishName,
        capabilities: l.capabilities,
        ui_ready: l.uiSupported,
        stt_ready: l.sttStatus,
        tts_ready: l.ttsStatus,
      }));
  regs.forEach((r) => {
    const caps = r.capabilities || {
      ui: r.ui_ready ? "verified" : "unsupported",
      stt: r.stt_ready || "candidate",
      tts: r.tts_ready || "unsupported",
      nlu: r.nlu_ready || "unsupported",
      offline_stt: r.offline_stt_ready || "unsupported",
    };
    const row = el("div", "lang-matrix-row");
    row.append(
      el("strong", "", `${r.native_name || r.code} · ${r.english_name || r.code} (${r.code})`),
      el(
        "span",
        "sync-item-meta",
        `${t("lang_col_ui")}: ${t(capabilityLabelKey(caps.ui))} · ${t("lang_col_stt")}: ${t(capabilityLabelKey(caps.stt))} · ${t("lang_col_tts")}: ${t(capabilityLabelKey(caps.tts))} · ${t("lang_col_nlu")}: ${t(capabilityLabelKey(caps.nlu))} · ${t("lang_col_offline")}: ${t(capabilityLabelKey(caps.offline_stt))}`
      )
    );
    langTable.appendChild(row);
  });
  langList.appendChild(langTable);
  vocabSec.appendChild(langList);
  sheet.appendChild(vocabSec);

  // Local Device PIN Lock & Encryption
  const pinSec = el("div", "sync-drawer-section");
  pinSec.appendChild(el("h3", "sync-section-heading", t("local_pin_section_title")));
  pinSec.appendChild(el("p", "sync-item-meta", t("local_pin_privacy_note")));

  const pinForm = el("form", "sync-inline-form");
  const pinInput = document.createElement("input");
  pinInput.type = "password";
  pinInput.inputMode = "numeric";
  pinInput.className = "biz-input";
  pinInput.maxLength = 8;
  pinInput.placeholder = t("local_pin_placeholder");
  const pinSaveBtn = el("button", "biz-primary-btn", t(st.localLockEnabled ? "local_pin_change_btn" : "local_pin_set_btn"));
  pinSaveBtn.type = "submit";
  pinForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await setLocalPinAction(pinInput.value);
    if (res?.ok) pinInput.value = "";
  });
  pinForm.append(pinInput, pinSaveBtn);
  pinSec.appendChild(pinForm);

  if (st.localLockEnabled) {
    const pinActions = el("div", "sync-item-actions");
    const lockNowBtn = el("button", "biz-secondary-btn", t("local_pin_lock_now_btn"));
    lockNowBtn.type = "button";
    lockNowBtn.addEventListener("click", () => lockLocalNowAction());

    const removePinBtn = el("button", "biz-secondary-btn sec-danger-btn", t("local_pin_remove_btn"));
    removePinBtn.type = "button";
    removePinBtn.addEventListener("click", () => removeLocalPinAction());
    pinActions.append(lockNowBtn, removePinBtn);
    pinSec.appendChild(pinActions);
  }
  if (st.localLockError) {
    pinSec.appendChild(el("p", "sync-item-err", st.localLockError));
  }
  sheet.appendChild(pinSec);
  if (!existingSheet) {
    backdrop.replaceChildren(sheet);
  } else {
    sheet.scrollTop = prevScrollTop;
  }
}

function renderLocalLockModal(backdrop, st) {
  if (!st.localLocked || !st.authUser) {
    backdrop.classList.add("is-hidden");
    backdrop.replaceChildren();
    syncBodyModalScrollLock();
    return;
  }
  backdrop.classList.remove("is-hidden");
  backdrop.replaceChildren();
  syncBodyModalScrollLock();

  const card = el("div", "parchi stepup-parchi");
  card.setAttribute("role", "dialog");
  card.setAttribute("aria-modal", "true");
  card.append(
    el("h2", "stepup-title", t("local_lock_unlock_title")),
    el("p", "sync-item-meta", t("local_lock_unlock_desc", { shop: st.authShop?.name || "" }))
  );

  const form = el("form", "stepup-form");
  const pinInput = document.createElement("input");
  pinInput.type = "password";
  pinInput.inputMode = "numeric";
  pinInput.className = "biz-input";
  pinInput.maxLength = 8;
  pinInput.required = true;
  pinInput.placeholder = t("local_pin_placeholder");

  if (st.localLockError) {
    form.appendChild(el("p", "sync-item-err", st.localLockError));
  }
  const unlockBtn = el("button", "biz-primary-btn", t("local_lock_unlock_btn"));
  unlockBtn.type = "submit";
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    await unlockLocalPinAction(pinInput.value);
  });
  form.append(pinInput, unlockBtn);
  card.appendChild(form);
  backdrop.appendChild(card);
}

function renderLogoutConfirmModal(backdrop, st) {
  if (!st.showLogoutConfirm) {
    backdrop.classList.add("is-hidden");
    backdrop.replaceChildren();
    syncBodyModalScrollLock();
    return;
  }
  backdrop.classList.remove("is-hidden");
  backdrop.replaceChildren();
  syncBodyModalScrollLock();

  const card = el("div", "parchi stepup-parchi");
  card.setAttribute("role", "dialog");
  card.setAttribute("aria-modal", "true");
  card.append(
    el("h2", "stepup-title", t("logout_pending_title")),
    el("p", "sync-item-meta", t("logout_pending_desc", { count: formatNumber(st.pendingLogoutSyncCount || 0) }))
  );

  const actions = el("div", "sync-modal-col-actions");
  const keepBtn = el("button", "biz-primary-btn", t("logout_keep_local_btn"));
  keepBtn.type = "button";
  keepBtn.addEventListener("click", () => confirmLogoutAction({ clearLocalData: false }));

  const wipeBtn = el("button", "biz-secondary-btn sec-danger-btn", t("logout_wipe_local_btn"));
  wipeBtn.type = "button";
  wipeBtn.addEventListener("click", () => confirmLogoutAction({ clearLocalData: true }));

  const cancelBtn = el("button", "biz-secondary-btn", t("cancel"));
  cancelBtn.type = "button";
  cancelBtn.addEventListener("click", () => cancelLogoutAction());

  actions.append(keepBtn, wipeBtn, cancelBtn);
  card.appendChild(actions);
  backdrop.appendChild(card);
}

export function initOfflineUI() {
  const bar = document.getElementById("connection-sync-bar");
  const openBtn = document.getElementById("conn-sync-open-btn");
  const drawerBackdrop = document.getElementById("sync-drawer-backdrop");
  const lockBackdrop = document.getElementById("local-lock-backdrop");
  const logoutBackdrop = document.getElementById("logout-confirm-backdrop");

  if (openBtn) {
    openBtn.addEventListener("click", () => {
      toggleSyncDrawer(true);
    });
  }

  if (drawerBackdrop) {
    drawerBackdrop.addEventListener("click", (ev) => {
      if (ev.target === drawerBackdrop) {
        toggleSyncDrawer(false);
      }
    });
  }

  if (typeof window !== "undefined") {
    window.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && drawerBackdrop && !drawerBackdrop.classList.contains("is-hidden")) {
        toggleSyncDrawer(false);
      }
    });
  }

  let lastDrawerSig = "";
  let lastLockSig = "";
  let lastLogoutSig = "";

  subscribe((st) => {
    if (bar) {
      renderConnectionBanner(bar, st);
    }

    if (drawerBackdrop) {
      const nextDrawerSig = st.showSyncDrawer
        ? JSON.stringify([
            st.language,
            st.showSyncDrawer,
            st.isOnline,
            st.syncInProgress,
            st.syncQueue,
            st.storageEstimate,
            st.shopVocabulary,
            st.localLockEnabled,
            st.localLockError,
          ])
        : "closed";
      if (nextDrawerSig !== lastDrawerSig) {
        lastDrawerSig = nextDrawerSig;
        renderSyncDrawer(drawerBackdrop, st);
      }
    }

    if (lockBackdrop) {
      const nextLockSig = `${st.language}|${st.localLocked}|${st.localLockError}|${Boolean(st.authUser)}`;
      if (nextLockSig !== lastLockSig) {
        lastLockSig = nextLockSig;
        renderLocalLockModal(lockBackdrop, st);
      }
    }

    if (logoutBackdrop) {
      const nextLogoutSig = `${st.language}|${st.showLogoutConfirm}|${st.pendingLogoutSyncCount}`;
      if (nextLogoutSig !== lastLogoutSig) {
        lastLogoutSig = nextLogoutSig;
        renderLogoutConfirmModal(logoutBackdrop, st);
      }
    }
  });
}
