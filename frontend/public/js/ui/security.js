/**
 * Security & Tamper-Evident History UI (js/ui/security.js):
 * - Owner Lock controls (PIN, Passkey, Lock Now, Require Staff Approval)
 * - KHATA Voice ID opt-in consent, 3-sample enrolment, delete/disable
 * - Staff & Read-Only account management (shop-scoped)
 * - Pending Approval Queue & Owner Security Alerts
 * - Tamper-Evident Hash-Chained Audit Log, Checkpoint Signing & Chain Verification
 * - Owner Step-Up Parchi modal
 *
 * Strictly uses document.createElement and textContent (no innerHTML, no inline styles).
 */

import { formatNumber, formatShortDate } from "../format.js";
import { t } from "../i18n.js";
import { captureVoiceFeatureSample } from "../speech.js";
import {
  beginPasskeyStepUpAssertion,
  cancelStepUp,
  createAuditCheckpointAction,
  createStaffAction,
  decideApprovalAction,
  deletePasskeyAction,
  deleteVoiceIdAction,
  enrolVoiceIdAction,
  lockOwnerAction,
  markNotificationReadAction,
  registerPasskeyAction,
  setActiveSection,
  setAuditModuleFilterAction,
  setSecurityTab,
  submitStepUp,
  subscribe,
  updateSecuritySettingsAction,
  updateStaffAction,
  verifyAuditChainAction,
} from "../state.js";

const draftState = {
  pin: "",
  passkeyLabel: "",
  staffUser: "",
  staffPass: "",
  staffRole: "staff",
  voiceConsent: false,
  voiceSamples: [],
  voiceBusy: false,
  voiceLocalError: "",
  stepUpMethod: "pin",
  stepUpSecret: "",
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function roleLabel(role) {
  const map = {
    owner: "role_owner",
    admin: "role_admin",
    staff: "role_staff",
    readonly: "role_readonly",
  };
  return map[role] ? t(map[role]) : String(role || "");
}

function notificationTitle(notif) {
  const params = notif?.params || {};
  if (notif?.title_key) {
    return t(notif.title_key, params);
  }
  return String(notif?.category || "");
}

function auditActionLabel(actionType) {
  const known = [
    "entry_created",
    "entry_reversed",
    "entry_corrected",
    "commitment_created",
    "commitment_updated",
    "lost_sale_created",
    "lost_sale_reason_updated",
    "delivery_recorded",
    "delivery_discrepancy_approved",
    "draft_approved",
    "draft_rejected",
    "owner_step_up_verified",
    "passkey_registered",
    "passkey_deleted",
    "security_settings_updated",
    "staff_created",
    "staff_updated",
    "voice_id_enrolled",
    "voice_id_deleted",
  ];
  if (known.includes(actionType)) {
    return t(`audit_action_${actionType}`);
  }
  return String(actionType || "").replace(/_/g, " ");
}

function auditModuleLabel(mod) {
  const map = {
    khata: "nav_khata",
    promises: "nav_promises",
    lost_sales: "nav_lost_sales",
    deliveries: "nav_deliveries",
    staff: "sec_tab_staff",
    security: "sec_tab_lock",
    voice_id: "sec_tab_voice_id",
  };
  return map[mod] ? t(map[mod]) : String(mod || "");
}

function renderLockTab(container, st) {
  const sec = st.securitySummary || {};

  const statusCard = el("div", "sec-card");
  statusCard.appendChild(el("h3", "biz-subheading", t("sec_account_status_heading")));
  statusCard.appendChild(
    el("p", "biz-meta-line", t("sec_signed_in_as", {
      user: st.authUser?.username || "",
      role: roleLabel(st.authUser?.role || sec.role || "owner"),
    }))
  );

  if (!sec.is_owner) {
    statusCard.appendChild(el("p", "biz-note-muted", t("sec_non_owner_info")));
    container.appendChild(statusCard);
    return;
  }

  const stepLine = el(
    "p",
    "biz-meta-line",
    sec.step_up_active
      ? t("sec_stepup_unlocked", { seconds: formatNumber(sec.step_up_remaining_seconds || 0) })
      : t("sec_stepup_locked")
  );
  statusCard.appendChild(stepLine);

  const lockActions = el("div", "biz-inline-actions");
  const lockNowBtn = el("button", "biz-action-btn", t("sec_lock_now_btn"));
  lockNowBtn.type = "button";
  lockNowBtn.addEventListener("click", () => lockOwnerAction());
  lockActions.appendChild(lockNowBtn);

  const toggleLockBtn = el(
    "button",
    "biz-action-btn",
    sec.owner_lock_enabled ? t("sec_disable_lock_btn") : t("sec_enable_lock_btn")
  );
  toggleLockBtn.type = "button";
  toggleLockBtn.addEventListener("click", () =>
    updateSecuritySettingsAction({ owner_lock_enabled: !sec.owner_lock_enabled })
  );
  lockActions.appendChild(toggleLockBtn);

  const toggleApprovalBtn = el(
    "button",
    "biz-action-btn",
    sec.require_staff_approval ? t("sec_staff_approval_on") : t("sec_staff_approval_off")
  );
  toggleApprovalBtn.type = "button";
  toggleApprovalBtn.addEventListener("click", () =>
    updateSecuritySettingsAction({ require_staff_approval: !sec.require_staff_approval })
  );
  lockActions.appendChild(toggleApprovalBtn);

  statusCard.appendChild(lockActions);
  container.appendChild(statusCard);

  // Owner PIN card
  const pinCard = el("div", "sec-card");
  pinCard.appendChild(el("h3", "biz-subheading", t("sec_pin_heading")));
  pinCard.appendChild(
    el("p", "biz-note-muted", sec.has_owner_pin ? t("sec_pin_configured") : t("sec_pin_not_set"))
  );
  const pinForm = el("form", "biz-quick-form");
  const pinInput = el("input", "biz-input");
  pinInput.type = "password";
  pinInput.inputMode = "numeric";
  pinInput.maxLength = 12;
  pinInput.placeholder = t("sec_pin_placeholder");
  pinInput.setAttribute("aria-label", t("sec_pin_placeholder"));
  pinInput.value = draftState.pin;
  pinInput.addEventListener("input", () => {
    draftState.pin = pinInput.value;
  });
  const savePinBtn = el("button", "biz-primary-btn", t("sec_save_pin_btn"));
  savePinBtn.type = "submit";
  pinForm.append(pinInput, savePinBtn);
  if (sec.has_owner_pin) {
    const clearPinBtn = el("button", "biz-action-btn", t("sec_remove_pin_btn"));
    clearPinBtn.type = "button";
    clearPinBtn.addEventListener("click", () => updateSecuritySettingsAction({ clear_owner_pin: true }));
    pinForm.appendChild(clearPinBtn);
  }
  pinForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!draftState.pin.trim()) return;
    const ok = await updateSecuritySettingsAction({ owner_pin: draftState.pin.trim() });
    if (ok) {
      draftState.pin = "";
      pinInput.value = "";
    }
  });
  pinCard.appendChild(pinForm);
  container.appendChild(pinCard);

  // Device Passkeys card
  const pkCard = el("div", "sec-card");
  pkCard.appendChild(el("h3", "biz-subheading", t("sec_passkeys_heading")));
  pkCard.appendChild(el("p", "biz-note-muted", t("sec_passkeys_desc")));

  const pkForm = el("form", "biz-quick-form");
  const pkLabelIn = el("input", "biz-input");
  pkLabelIn.placeholder = t("sec_passkey_label_ph");
  pkLabelIn.setAttribute("aria-label", t("sec_passkey_label_ph"));
  pkLabelIn.value = draftState.passkeyLabel;
  pkLabelIn.addEventListener("input", () => {
    draftState.passkeyLabel = pkLabelIn.value;
  });
  const pkAddBtn = el("button", "biz-primary-btn", t("sec_add_passkey_btn"));
  pkAddBtn.type = "submit";
  pkAddBtn.disabled = !window.PublicKeyCredential;
  pkForm.append(pkLabelIn, pkAddBtn);
  pkForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const ok = await registerPasskeyAction(draftState.passkeyLabel.trim() || t("sec_default_device"));
    if (ok) {
      draftState.passkeyLabel = "";
      pkLabelIn.value = "";
    }
  });
  pkCard.appendChild(pkForm);

  const passkeys = sec.passkeys || [];
  if (passkeys.length > 0) {
    const list = el("div", "biz-list");
    passkeys.forEach((pk) => {
      const row = el("div", "sec-item-row");
      const info = el("div", "biz-row-main");
      info.appendChild(el("strong", "biz-row-title", pk.label));
      info.appendChild(el("span", "biz-row-sub", formatShortDate(pk.created_at)));
      const rmBtn = el("button", "biz-action-btn", t("sec_remove_btn"));
      rmBtn.type = "button";
      rmBtn.addEventListener("click", () => deletePasskeyAction(pk.id));
      row.append(info, rmBtn);
      list.appendChild(row);
    });
    pkCard.appendChild(list);
  }
  container.appendChild(pkCard);
}

function renderVoiceIdTab(container, st, rerender) {
  const sec = st.securitySummary || {};
  const card = el("div", "sec-card");
  card.appendChild(el("h3", "biz-subheading", t("sec_voice_id_heading")));
  card.appendChild(el("p", "biz-note-muted", t("sec_voice_id_privacy_desc")));
  card.appendChild(el("p", "sec_honest_note", t("sec_voice_id_replay_note")));

  if (!sec.is_owner) {
    container.appendChild(card);
    return;
  }

  const statusText = sec.voice_enrolled
    ? t("sec_voice_enrolled_status", { count: formatNumber(sec.voice_sample_count || 3) })
    : t("sec_voice_not_enrolled");
  card.appendChild(el("p", "biz-meta-line", statusText));

  if (draftState.voiceLocalError) {
    card.appendChild(el("p", "sec-inline-error", draftState.voiceLocalError));
  }

  const consentRow = el("label", "sec-checkbox-row");
  const consentBox = document.createElement("input");
  consentBox.type = "checkbox";
  consentBox.checked = draftState.voiceConsent;
  consentBox.addEventListener("change", () => {
    draftState.voiceConsent = consentBox.checked;
    rerender();
  });
  consentRow.append(consentBox, el("span", "", t("sec_voice_consent_label")));
  card.appendChild(consentRow);

  const dotsRow = el("div", "sec-sample-progress");
  for (let i = 0; i < 3; i += 1) {
    const filled = i < draftState.voiceSamples.length;
    const chip = el(
      "span",
      filled ? "sec-sample-chip is-done" : "sec-sample-chip",
      t("sec_voice_sample_n", { num: formatNumber(i + 1) })
    );
    dotsRow.appendChild(chip);
  }
  card.appendChild(dotsRow);

  const actions = el("div", "biz-inline-actions");
  if (draftState.voiceSamples.length < 3) {
    const recBtn = el(
      "button",
      "biz-primary-btn",
      draftState.voiceBusy ? t("sec_voice_capturing") : t("sec_voice_record_sample_btn")
    );
    recBtn.type = "button";
    recBtn.disabled = !draftState.voiceConsent || draftState.voiceBusy;
    recBtn.addEventListener("click", async () => {
      draftState.voiceBusy = true;
      draftState.voiceLocalError = "";
      rerender();
      try {
        const res = await captureVoiceFeatureSample(2200);
        draftState.voiceSamples.push(res.sample);
      } catch (err) {
        draftState.voiceLocalError = err?.message || t("mic_blocked");
      } finally {
        draftState.voiceBusy = false;
        rerender();
      }
    });
    actions.appendChild(recBtn);
  } else {
    const saveVoiceBtn = el("button", "biz-primary-btn", t("sec_voice_save_profile_btn"));
    saveVoiceBtn.type = "button";
    saveVoiceBtn.addEventListener("click", async () => {
      const ok = await enrolVoiceIdAction(draftState.voiceSamples, draftState.voiceConsent);
      if (ok) {
        draftState.voiceSamples = [];
      }
    });
    const resetSamplesBtn = el("button", "biz-action-btn", t("sec_voice_reset_samples_btn"));
    resetSamplesBtn.type = "button";
    resetSamplesBtn.addEventListener("click", () => {
      draftState.voiceSamples = [];
      draftState.voiceLocalError = "";
      rerender();
    });
    actions.append(saveVoiceBtn, resetSamplesBtn);
  }

  if (sec.voice_enrolled) {
    const deleteBtn = el("button", "biz-action-btn sec-danger-btn", t("sec_voice_delete_btn"));
    deleteBtn.type = "button";
    deleteBtn.addEventListener("click", async () => {
      await deleteVoiceIdAction();
      draftState.voiceSamples = [];
    });
    actions.appendChild(deleteBtn);
  }

  card.appendChild(actions);
  container.appendChild(card);
}

function renderStaffTab(container, st) {
  const sec = st.securitySummary || {};
  if (!sec.is_owner) {
    container.appendChild(el("p", "biz-note-muted", t("sec_non_owner_info")));
    return;
  }

  const formCard = el("div", "sec-card");
  formCard.appendChild(el("h3", "biz-subheading", t("sec_add_staff_heading")));
  const form = el("form", "biz-quick-form");

  const userIn = el("input", "biz-input");
  userIn.placeholder = t("auth_username_placeholder");
  userIn.setAttribute("aria-label", t("auth_username"));
  userIn.value = draftState.staffUser;
  userIn.addEventListener("input", () => {
    draftState.staffUser = userIn.value;
  });

  const passIn = el("input", "biz-input");
  passIn.type = "password";
  passIn.placeholder = t("auth_password_placeholder");
  passIn.setAttribute("aria-label", t("auth_password"));
  passIn.value = draftState.staffPass;
  passIn.addEventListener("input", () => {
    draftState.staffPass = passIn.value;
  });

  const roleSel = el("select", "biz-input");
  roleSel.setAttribute("aria-label", t("sec_role_label"));
  [
    ["staff", t("role_staff")],
    ["readonly", t("role_readonly")],
  ].forEach(([val, lbl]) => {
    const opt = el("option", "", lbl);
    opt.value = val;
    if (draftState.staffRole === val) opt.selected = true;
    roleSel.appendChild(opt);
  });
  roleSel.addEventListener("change", () => {
    draftState.staffRole = roleSel.value;
  });

  const addBtn = el("button", "biz-primary-btn", t("sec_create_staff_btn"));
  addBtn.type = "submit";
  form.append(userIn, passIn, roleSel, addBtn);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!draftState.staffUser.trim() || !draftState.staffPass) return;
    const ok = await createStaffAction({
      username: draftState.staffUser.trim(),
      password: draftState.staffPass,
      role: draftState.staffRole,
    });
    if (ok) {
      draftState.staffUser = "";
      draftState.staffPass = "";
      form.reset();
    }
  });
  formCard.appendChild(form);
  container.appendChild(formCard);

  const listCard = el("div", "sec-card");
  listCard.appendChild(el("h3", "biz-subheading", t("sec_accounts_heading")));
  const accounts = st.staffAccounts || [];
  if (accounts.length === 0) {
    listCard.appendChild(el("p", "biz-empty", t("sec_no_staff")));
  } else {
    const list = el("div", "biz-list");
    accounts.forEach((acc) => {
      const row = el("div", "sec-item-row");
      const info = el("div", "biz-row-main");
      info.appendChild(el("strong", "biz-row-title", acc.username));
      info.appendChild(
        el(
          "span",
          "biz-row-sub",
          `${roleLabel(acc.role)} · ${acc.is_active ? t("sec_account_active") : t("sec_account_disabled")}`
        )
      );
      row.appendChild(info);
      if (acc.role !== "owner" && acc.role !== "admin") {
        const actions = el("div", "biz-inline-actions");
        const nextRole = acc.role === "staff" ? "readonly" : "staff";
        const switchBtn = el(
          "button",
          "biz-action-btn",
          t("sec_switch_role_btn", { role: roleLabel(nextRole) })
        );
        switchBtn.type = "button";
        switchBtn.addEventListener("click", () => updateStaffAction(acc.id, { role: nextRole }));

        const toggleActiveBtn = el(
          "button",
          "biz-action-btn",
          acc.is_active ? t("sec_disable_btn") : t("sec_enable_btn")
        );
        toggleActiveBtn.type = "button";
        toggleActiveBtn.addEventListener("click", () =>
          updateStaffAction(acc.id, { is_active: !acc.is_active })
        );
        actions.append(switchBtn, toggleActiveBtn);
        row.appendChild(actions);
      }
      list.appendChild(row);
    });
    listCard.appendChild(list);
  }
  container.appendChild(listCard);
}

function renderApprovalsTab(container, st) {
  const sec = st.securitySummary || {};
  if (!sec.is_owner) {
    container.appendChild(el("p", "biz-note-muted", t("sec_non_owner_info")));
    return;
  }

  const appCard = el("div", "sec-card");
  appCard.appendChild(el("h3", "biz-subheading", t("sec_pending_approvals_heading")));
  const approvals = st.pendingApprovals || [];
  if (approvals.length === 0) {
    appCard.appendChild(el("p", "biz-empty", t("sec_no_pending_approvals")));
  } else {
    const list = el("div", "biz-list");
    approvals.forEach((item) => {
      const row = el("div", "sec-item-row");
      const info = el("div", "biz-row-main");
      info.appendChild(
        el("strong", "biz-row-title", `${auditModuleLabel(item.module)} · ${item.title}`)
      );
      info.appendChild(
        el(
          "span",
          "biz-row-sub",
          `${item.summary_value} · ${item.created_by_username || ""} · ${t(`voice_attr_${item.voice_attribution}`)}`
        )
      );
      const actions = el("div", "biz-inline-actions");
      const appBtn = el("button", "biz-primary-btn", t("sec_approve_btn"));
      appBtn.type = "button";
      appBtn.addEventListener("click", () =>
        decideApprovalAction(item.module, item.record_id, "approve")
      );
      const rejBtn = el("button", "biz-action-btn", t("sec_reject_btn"));
      rejBtn.type = "button";
      rejBtn.addEventListener("click", () =>
        decideApprovalAction(item.module, item.record_id, "reject")
      );
      actions.append(appBtn, rejBtn);
      row.append(info, actions);
      list.appendChild(row);
    });
    appCard.appendChild(list);
  }
  container.appendChild(appCard);

  const notifCard = el("div", "sec-card");
  notifCard.appendChild(el("h3", "biz-subheading", t("sec_notifications_heading")));
  const notifs = st.securityNotifications || [];
  if (notifs.length === 0) {
    notifCard.appendChild(el("p", "biz-empty", t("sec_no_notifications")));
  } else {
    const list = el("div", "biz-list");
    notifs.forEach((n) => {
      const row = el("div", "sec-item-row");
      const info = el("div", "biz-row-main");
      info.appendChild(el("strong", "biz-row-title", notificationTitle(n)));
      info.appendChild(
        el("span", "biz-row-sub", `${n.actor_username || ""} · ${formatShortDate(n.created_at)}`)
      );
      row.appendChild(info);
      if (!n.is_read) {
        const readBtn = el("button", "biz-action-btn", t("sec_mark_read_btn"));
        readBtn.type = "button";
        readBtn.addEventListener("click", () => markNotificationReadAction(n.id));
        row.appendChild(readBtn);
      }
      list.appendChild(row);
    });
    notifCard.appendChild(list);
  }
  container.appendChild(notifCard);
}

function renderHistoryTab(container, st) {
  const sec = st.securitySummary || {};
  if (!sec.is_owner) {
    container.appendChild(el("p", "biz-note-muted", t("sec_non_owner_info")));
    return;
  }

  const verifyCard = el("div", "sec-card");
  verifyCard.appendChild(el("h3", "biz-subheading", t("sec_audit_heading")));
  verifyCard.appendChild(el("p", "sec_honest_note", t("sec_audit_scope_note")));

  const bar = el("div", "biz-inline-actions");
  const modSel = el("select", "biz-inline-select");
  modSel.setAttribute("aria-label", t("sec_audit_filter_aria"));
  [
    ["all", t("filter_all")],
    ["khata", t("nav_khata")],
    ["promises", t("nav_promises")],
    ["lost_sales", t("nav_lost_sales")],
    ["deliveries", t("nav_deliveries")],
    ["staff", t("sec_tab_staff")],
    ["security", t("sec_tab_lock")],
    ["voice_id", t("sec_tab_voice_id")],
  ].forEach(([val, lbl]) => {
    const opt = el("option", "", lbl);
    opt.value = val;
    if ((st.auditModuleFilter || "all") === val) opt.selected = true;
    modSel.appendChild(opt);
  });
  modSel.addEventListener("change", () => setAuditModuleFilterAction(modSel.value));

  const verifyBtn = el("button", "biz-action-btn", t("sec_verify_chain_btn"));
  verifyBtn.type = "button";
  verifyBtn.addEventListener("click", () => verifyAuditChainAction());

  const ckptBtn = el("button", "biz-primary-btn", t("sec_checkpoint_btn"));
  ckptBtn.type = "button";
  ckptBtn.addEventListener("click", () => createAuditCheckpointAction());

  bar.append(modSel, verifyBtn, ckptBtn);
  verifyCard.appendChild(bar);

  if (st.auditVerification) {
    const v = st.auditVerification;
    const statusCls = v.valid ? "sec-verify-ok" : "sec-verify-bad";
    verifyCard.appendChild(
      el(
        "p",
        statusCls,
        v.valid
          ? t("sec_chain_valid_msg", {
              count: formatNumber(v.verified_through_seq || v.total_events || 0),
            })
          : t("sec_chain_broken_msg", { seq: formatNumber(v.broken_at_seq || 0) })
      )
    );
  }
  container.appendChild(verifyCard);

  const events = st.auditEvents || [];
  if (events.length === 0) {
    container.appendChild(el("p", "biz-empty", t("sec_audit_empty")));
  } else {
    const list = el("div", "biz-list");
    events.forEach((ev) => {
      const row = el("div", "sec-audit-row");
      const top = el("div", "sec-audit-top");
      top.appendChild(
        el(
          "strong",
          "biz-row-title",
          `#${formatNumber(ev.seq)} · ${auditActionLabel(ev.action_type)}`
        )
      );
      top.appendChild(el("span", "biz-row-sub", formatShortDate(ev.created_at)));
      row.appendChild(top);

      row.appendChild(
        el(
          "p",
          "biz-row-sub",
          t("sec_audit_actor_line", {
            actor: ev.actor_username || "-",
            role: roleLabel(ev.actor_role),
            module: auditModuleLabel(ev.module),
            source: ev.source,
          })
        )
      );

      if (ev.previous_value || ev.new_value || ev.reason) {
        const diffParts = [];
        if (ev.previous_value?.amount != null && ev.new_value?.amount != null) {
          diffParts.push(`₹${formatNumber(ev.previous_value.amount)} → ₹${formatNumber(ev.new_value.amount)}`);
        }
        if (ev.reason) {
          diffParts.push(ev.reason);
        }
        if (diffParts.length > 0) {
          row.appendChild(el("p", "biz-row-meta", diffParts.join(" · ")));
        }
      }

      row.appendChild(
        el("span", "sec-hash-code", `${String(ev.event_hash || "").slice(0, 14)}…`)
      );
      list.appendChild(row);
    });
    container.appendChild(list);
  }
}

export function renderSecuritySection(modRoot, st) {
  const wrap = el("div", "biz-section");
  const header = el("div", "biz-header-row");
  header.appendChild(el("h2", "ledger-total-label", t("sec_title")));
  const backBtn = el("button", "back-customers-btn", t("nav_overview"));
  backBtn.type = "button";
  backBtn.addEventListener("click", () => setActiveSection("overview"));
  header.appendChild(backBtn);
  wrap.appendChild(header);

  const subTabs = el("div", "biz-filter-bar");
  const activeTab = st.activeSecurityTab || "lock";
  [
    ["lock", t("sec_tab_lock")],
    ["voice_id", t("sec_tab_voice_id")],
    ["staff", t("sec_tab_staff")],
    ["approvals", t("sec_tab_approvals")],
    ["history", t("sec_tab_history")],
  ].forEach(([key, label]) => {
    const btn = el(
      "button",
      activeTab === key ? "biz-filter-btn is-active" : "biz-filter-btn",
      label
    );
    btn.type = "button";
    btn.addEventListener("click", () => setSecurityTab(key));
    subTabs.appendChild(btn);
  });
  wrap.appendChild(subTabs);

  if (st.securityMessage) {
    wrap.appendChild(el("p", "sec-verify-ok", st.securityMessage));
  }
  if (st.securityError) {
    wrap.appendChild(el("p", "sec-inline-error", st.securityError));
  }

  const body = el("div", "sec-body");
  const rerender = () => renderSecuritySection(modRoot, st);
  if (activeTab === "lock") renderLockTab(body, st);
  else if (activeTab === "voice_id") renderVoiceIdTab(body, st, rerender);
  else if (activeTab === "staff") renderStaffTab(body, st);
  else if (activeTab === "approvals") renderApprovalsTab(body, st);
  else if (activeTab === "history") renderHistoryTab(body, st);

  wrap.appendChild(body);
  modRoot.replaceChildren(wrap);
}

function renderStepUpModal(backdrop, st) {
  const prompt = st.stepUpPrompt;
  if (!prompt) {
    backdrop.classList.add("is-hidden");
    backdrop.replaceChildren();
    return;
  }

  backdrop.classList.remove("is-hidden");
  const methods = prompt.methods || ["password"];
  if (!methods.includes(draftState.stepUpMethod)) {
    draftState.stepUpMethod = methods[0];
  }

  const card = el("div", "parchi stepup-parchi");
  card.setAttribute("role", "dialog");
  card.setAttribute("aria-modal", "true");
  card.setAttribute("aria-label", t("stepup_title"));

  card.appendChild(el("h3", "stepup-title", t("stepup_title")));
  card.appendChild(el("p", "biz-note-muted", t("stepup_subtitle")));

  if (methods.length > 1) {
    const mTabs = el("div", "biz-filter-bar");
    methods.forEach((m) => {
      const btn = el(
        "button",
        draftState.stepUpMethod === m ? "biz-filter-btn is-active" : "biz-filter-btn",
        t(`stepup_method_${m}`)
      );
      btn.type = "button";
      btn.addEventListener("click", () => {
        draftState.stepUpMethod = m;
        draftState.stepUpSecret = "";
        renderStepUpModal(backdrop, st);
      });
      mTabs.appendChild(btn);
    });
    card.appendChild(mTabs);
  }

  if (prompt.error) {
    card.appendChild(el("p", "sec-inline-error", prompt.error));
  }

  const form = el("form", "stepup-form");
  if (draftState.stepUpMethod === "passkey") {
    const pkBtn = el("button", "biz-primary-btn", t("stepup_use_passkey_btn"));
    pkBtn.type = "button";
    pkBtn.disabled = prompt.submitting;
    pkBtn.addEventListener("click", async () => {
      try {
        const assertion = await beginPasskeyStepUpAssertion();
        await submitStepUp(assertion);
      } catch (err) {
        prompt.error = err?.message || t("err_step_up_failed");
        renderStepUpModal(backdrop, st);
      }
    });
    form.appendChild(pkBtn);
  } else {
    const isPin = draftState.stepUpMethod === "pin";
    const secretIn = el("input", "biz-input");
    secretIn.type = "password";
    if (isPin) secretIn.inputMode = "numeric";
    secretIn.placeholder = isPin ? t("sec_pin_placeholder") : t("auth_password_placeholder");
    secretIn.setAttribute("aria-label", secretIn.placeholder);
    secretIn.value = draftState.stepUpSecret;
    secretIn.required = true;
    secretIn.addEventListener("input", () => {
      draftState.stepUpSecret = secretIn.value;
    });
    const confirmBtn = el("button", "biz-primary-btn", t("confirm_btn"));
    confirmBtn.type = "submit";
    confirmBtn.disabled = prompt.submitting;
    form.append(secretIn, confirmBtn);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!draftState.stepUpSecret) return;
      const ok = await submitStepUp({
        method: draftState.stepUpMethod,
        secret: draftState.stepUpSecret,
      });
      if (ok) {
        draftState.stepUpSecret = "";
      }
    });
  }

  const cancelBtn = el("button", "biz-action-btn", t("cancel_btn"));
  cancelBtn.type = "button";
  cancelBtn.disabled = prompt.submitting;
  cancelBtn.addEventListener("click", () => {
    draftState.stepUpSecret = "";
    cancelStepUp();
  });
  form.appendChild(cancelBtn);
  card.appendChild(form);
  backdrop.replaceChildren(card);
}

export function initSecurityUI() {
  const backdrop = document.getElementById("stepup-backdrop");
  if (!backdrop) return;
  let lastPromptSig = "";

  subscribe((st) => {
    const nextSig = st.stepUpPrompt
      ? `${st.language}:${st.stepUpPrompt.actionLabel}:${st.stepUpPrompt.submitting}:${st.stepUpPrompt.error}`
      : `none:${st.language}`;
    if (nextSig === lastPromptSig) return;
    lastPromptSig = nextSig;
    renderStepUpModal(backdrop, st);
  });
}
