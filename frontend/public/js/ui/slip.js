/**
 * Parchi (confirmation slip), Clarifying slip, and Answer display component (js/ui/slip.js).
 *
 * Key guarantees:
 * - Never rebuilds the slip DOM on state ticks (listening, interim text, retry hints, field edits);
 *   only updates changed text and attributes in place so buttons never move while a finger is down.
 * - Keeps the slip on screen across LISTENING and INTERPRETING whenever `parchi` or `pending` is active.
 * - In CLARIFYING:
 *   - missing "type": large Udhaar and Jama buttons next to Cancel.
 *   - missing "amount": numeric keypad input + Done button + Cancel.
 *   - missing "name": text input + Done button + Cancel.
 *   - shows retry hint after silence/error/unknown, and example phrases after 2 failures.
 * - Strictly uses document.createElement and textContent (never innerHTML).
 */

import { formatNumber, formatRupees } from "../format.js";
import { getLanguage, t } from "../i18n.js";
import {
  STATES,
  beginParchiInlineEdit,
  cancelBusinessDraft,
  cancelCurrentParchi,
  confirmBusinessDraft,
  confirmCurrentParchi,
  openCustomerLedger,
  selectBalanceCandidate,
  selectParchiCandidate,
  submitClarifyingSlot,
  subscribe,
  updateBusinessDraft,
  updateParchiFields,
} from "../state.js";

function formatCandidateButtonLabel(cand) {
  if (typeof cand.balance === "number") {
    return `${cand.display_name}, ${formatRupees(cand.balance)}`;
  }
  return cand.display_name;
}

function createUndoParchiView() {
  const box = document.createElement("article");
  box.className = "parchi";

  const heading = document.createElement("p");
  heading.className = "parchi-status-note";
  box.appendChild(heading);

  const nameEl = document.createElement("p");
  nameEl.className = "parchi-name";
  box.appendChild(nameEl);

  const amountRow = document.createElement("div");
  amountRow.className = "parchi-amount-row";

  const amountEl = document.createElement("span");
  amountEl.className = "parchi-amount";

  const typeEl = document.createElement("span");
  typeEl.className = "parchi-type-label";

  amountRow.append(amountEl, typeEl);
  box.appendChild(amountRow);

  const retryEl = document.createElement("p");
  retryEl.className = "parchi-retry-hint is-hidden";
  box.appendChild(retryEl);

  const voiceAttrEl = document.createElement("p");
  voiceAttrEl.className = "parchi-voice-attr is-hidden";
  box.appendChild(voiceAttrEl);

  // H2: Plain shrinking line for guarded 3-second quick-save veto (transform: scaleX, no gradient)
  const vetoWrap = document.createElement("div");
  vetoWrap.className = "parchi-veto-track is-hidden";
  vetoWrap.setAttribute("aria-hidden", "true");
  const vetoBar = document.createElement("span");
  vetoBar.className = "parchi-veto-bar";
  vetoWrap.appendChild(vetoBar);
  box.appendChild(vetoWrap);

  const actions = document.createElement("div");
  actions.className = "parchi-actions";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn-save";
  saveBtn.addEventListener("click", () => {
    confirmCurrentParchi({ byVoice: false });
  });

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn-cancel";
  cancelBtn.addEventListener("click", () => {
    cancelCurrentParchi();
  });

  actions.append(saveBtn, cancelBtn);
  box.appendChild(actions);

  return {
    dom: box,
    update(st) {
      const parchi = st.parchi;
      if (!parchi) {
        return;
      }
      const isBusy = st.phase === STATES.SAVING || st.phase === STATES.INTERPRETING;
      heading.textContent = t("undo_heading");
      nameEl.textContent = parchi.name;
      amountRow.dataset.type = parchi.type;
      amountEl.textContent = formatRupees(parchi.amount);
      typeEl.textContent = t(parchi.type === "payment" ? "jama" : "udhaar");

      if (parchi.retryHint) {
        retryEl.textContent = parchi.retryHint;
        retryEl.classList.remove("is-hidden");
      } else {
        retryEl.textContent = "";
        retryEl.classList.add("is-hidden");
      }

      const attr = parchi.voice_attribution || "voice_id_unavailable";
      if (parchi.source === "voice" || attr !== "voice_id_unavailable") {
        voiceAttrEl.textContent = `${t("parchi_voice_attr_label")}: ${t(`voice_attr_${attr}`)}`;
        voiceAttrEl.classList.remove("is-hidden");
      } else {
        voiceAttrEl.classList.add("is-hidden");
      }

      if (parchi.vetoActive) {
        vetoWrap.classList.remove("is-hidden");
        vetoBar.classList.toggle(
          "is-counting-down",
          Boolean(parchi.vetoCountingDown)
        );
      } else {
        vetoWrap.classList.add("is-hidden");
        vetoBar.classList.remove("is-counting-down");
      }

      saveBtn.textContent = t("save");
      saveBtn.disabled = isBusy;
      cancelBtn.textContent = t("cancel");
      cancelBtn.disabled = isBusy;
    },
  };
}

function createEntryParchiView(initialParchi) {
  const box = document.createElement("article");
  box.className = "parchi";

  let activeNameInput = null;
  let activeAmountInput = null;
  let latestParchi = initialParchi;

  const header = document.createElement("div");
  header.className = "parchi-header";

  const nameBtn = document.createElement("button");
  nameBtn.type = "button";
  nameBtn.className = "parchi-name-btn parchi-name";

  const restoreNameBtn = (inputEl) => {
    if (inputEl.parentNode === header) {
      inputEl.replaceWith(nameBtn);
    }
    activeNameInput = null;
  };

  const restoreAmountBtn = (inputEl) => {
    if (inputEl.parentNode === amountRow) {
      inputEl.replaceWith(amountBtn);
    }
    activeAmountInput = null;
  };

  const flushInlineInputs = ({ silent = false } = {}) => {
    let ok = true;
    if (activeNameInput) {
      const inputEl = activeNameInput;
      const val = inputEl.value;
      restoreNameBtn(inputEl);
      ok = updateParchiFields({ name: val }, { silent }) && ok;
    }
    if (activeAmountInput) {
      const inputEl = activeAmountInput;
      const val = Number.parseInt(inputEl.value, 10);
      restoreAmountBtn(inputEl);
      ok =
        updateParchiFields(
          { amount: Number.isNaN(val) ? 0 : val },
          { silent }
        ) && ok;
    }
    return ok;
  };

  nameBtn.addEventListener("click", () => {
    if (activeNameInput) {
      return;
    }
    beginParchiInlineEdit();
    const input = document.createElement("input");
    input.type = "text";
    input.className = "inline-edit-input";
    input.maxLength = 60;
    input.value = latestParchi.name;
    input.setAttribute("aria-label", t("edit_name_label"));
    activeNameInput = input;

    input.addEventListener(
      "blur",
      () => {
        if (activeNameInput === input) {
          flushInlineInputs({ silent: false });
        }
      },
      { once: true }
    );
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        input.blur();
      } else if (e.key === "Escape") {
        e.preventDefault();
        restoreNameBtn(input);
        updateParchiFields({});
      }
    });
    nameBtn.replaceWith(input);
    input.focus();
    input.select();
  });
  header.appendChild(nameBtn);

  const statusNote = document.createElement("p");
  statusNote.className = "parchi-status-note";
  header.appendChild(statusNote);

  const candList = document.createElement("div");
  candList.className = "candidate-list is-hidden";
  header.appendChild(candList);

  // Build candidate buttons once for this parchi so they never re-render under a tap
  if (initialParchi.customer?.candidates?.length) {
    initialParchi.customer.candidates.forEach((cand) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "candidate-btn";
      btn.textContent = formatCandidateButtonLabel(cand);
      btn.addEventListener("click", () => {
        selectParchiCandidate(cand);
      });
      candList.appendChild(btn);
    });

    const keepNewBtn = document.createElement("button");
    keepNewBtn.type = "button";
    keepNewBtn.className = "candidate-btn";
    keepNewBtn.dataset.role = "keep-new";
    keepNewBtn.addEventListener("click", () => {
      selectParchiCandidate(null);
    });
    candList.appendChild(keepNewBtn);
  }

  box.appendChild(header);

  const amountRow = document.createElement("div");
  amountRow.className = "parchi-amount-row";

  const amountBtn = document.createElement("button");
  amountBtn.type = "button";
  amountBtn.className = "parchi-amount-btn parchi-amount";
  amountBtn.addEventListener("click", () => {
    if (activeAmountInput) {
      return;
    }
    beginParchiInlineEdit();
    const input = document.createElement("input");
    input.type = "number";
    input.inputMode = "numeric";
    input.min = "1";
    input.max = "10000000";
    input.className = "inline-edit-input";
    input.value = String(latestParchi.amount);
    input.setAttribute("aria-label", t("edit_amount_label"));
    activeAmountInput = input;

    input.addEventListener(
      "blur",
      () => {
        if (activeAmountInput === input) {
          flushInlineInputs({ silent: false });
        }
      },
      { once: true }
    );
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        input.blur();
      } else if (e.key === "Escape") {
        e.preventDefault();
        restoreAmountBtn(input);
        updateParchiFields({});
      }
    });
    amountBtn.replaceWith(input);
    input.focus();
    input.select();
  });

  const typeBtn = document.createElement("button");
  typeBtn.type = "button";
  typeBtn.className = "parchi-type-btn parchi-type-label";
  typeBtn.addEventListener("click", () => {
    beginParchiInlineEdit();
    const nextType = latestParchi.type === "payment" ? "credit" : "payment";
    updateParchiFields({ type: nextType });
  });

  amountRow.append(amountBtn, typeBtn);
  box.appendChild(amountRow);

  const warnEl = document.createElement("p");
  warnEl.className = "parchi-warning is-hidden";
  box.appendChild(warnEl);

  const lowConfEl = document.createElement("p");
  lowConfEl.className = "parchi-status-note is-hidden";
  box.appendChild(lowConfEl);

  const retryEl = document.createElement("p");
  retryEl.className = "parchi-retry-hint is-hidden";
  box.appendChild(retryEl);

  const voiceAttrEl = document.createElement("p");
  voiceAttrEl.className = "parchi-voice-attr is-hidden";
  box.appendChild(voiceAttrEl);

  // H2: Plain shrinking line for guarded 3-second quick-save veto (transform: scaleX, no gradient)
  const vetoWrap = document.createElement("div");
  vetoWrap.className = "parchi-veto-track is-hidden";
  vetoWrap.setAttribute("aria-hidden", "true");
  const vetoBar = document.createElement("span");
  vetoBar.className = "parchi-veto-bar";
  vetoWrap.appendChild(vetoBar);
  box.appendChild(vetoWrap);

  const actions = document.createElement("div");
  actions.className = "parchi-actions";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn-save";
  saveBtn.addEventListener("mousedown", (e) => {
    if (activeNameInput || activeAmountInput) {
      e.preventDefault();
    }
  });
  saveBtn.addEventListener("click", () => {
    if (!flushInlineInputs({ silent: true })) {
      updateParchiFields({});
      return;
    }
    confirmCurrentParchi({ byVoice: false });
  });

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn-cancel";
  cancelBtn.addEventListener("mousedown", (e) => {
    if (activeNameInput || activeAmountInput) {
      e.preventDefault();
    }
  });
  cancelBtn.addEventListener("click", () => {
    activeNameInput = null;
    activeAmountInput = null;
    cancelCurrentParchi();
  });

  actions.append(saveBtn, cancelBtn);
  box.appendChild(actions);

  return {
    dom: box,
    update(st) {
      const parchi = st.parchi;
      if (!parchi) {
        return;
      }
      latestParchi = parchi;
      const isBusy = st.phase === STATES.SAVING || st.phase === STATES.INTERPRETING;

      nameBtn.textContent = parchi.name;
      nameBtn.disabled = isBusy;

      const cStatus = parchi.customer?.status || "new";
      if (cStatus === "existing" && !parchi.needsCandidateChoice) {
        statusNote.textContent = t("existing_customer");
        candList.classList.add("is-hidden");
      } else if (cStatus === "near" && parchi.customer?.candidates?.length) {
        const candidateNames = parchi.customer.candidates
          .map((c) => c.display_name)
          .join(" / ");
        statusNote.textContent = t("did_you_mean", { name: candidateNames });
        const keepNewBtn = candList.querySelector('[data-role="keep-new"]');
        if (keepNewBtn) {
          keepNewBtn.textContent = t("keep_as_new", {
            name: parchi.spokenName || parchi.name,
          });
        }
        candList.classList.remove("is-hidden");
      } else {
        statusNote.textContent = t("new_customer");
        candList.classList.add("is-hidden");
      }

      amountRow.dataset.type = parchi.type;
      amountBtn.textContent = formatRupees(parchi.amount);
      amountBtn.disabled = isBusy;
      typeBtn.textContent = t(parchi.type === "payment" ? "jama" : "udhaar");
      typeBtn.disabled = isBusy;

      if (parchi.requiresButtonConfirm) {
        warnEl.textContent = t("large_amount_warning");
        warnEl.classList.remove("is-hidden");
        lowConfEl.classList.add("is-hidden");
      } else {
        warnEl.classList.add("is-hidden");
        if (parchi.confidence < 0.6) {
          lowConfEl.textContent = t("low_confidence_note");
          lowConfEl.classList.remove("is-hidden");
        } else {
          lowConfEl.classList.add("is-hidden");
        }
      }

      if (parchi.retryHint) {
        retryEl.textContent = parchi.retryHint;
        retryEl.classList.remove("is-hidden");
      } else {
        retryEl.textContent = "";
        retryEl.classList.add("is-hidden");
      }

      const attr = parchi.voice_attribution || "voice_id_unavailable";
      if (parchi.source === "voice" || attr !== "voice_id_unavailable") {
        voiceAttrEl.textContent = `${t("parchi_voice_attr_label")}: ${t(`voice_attr_${attr}`)}`;
        voiceAttrEl.classList.remove("is-hidden");
      } else {
        voiceAttrEl.classList.add("is-hidden");
      }

      if (parchi.vetoActive) {
        vetoWrap.classList.remove("is-hidden");
        vetoBar.classList.toggle(
          "is-counting-down",
          Boolean(parchi.vetoCountingDown)
        );
      } else {
        vetoWrap.classList.add("is-hidden");
        vetoBar.classList.remove("is-counting-down");
      }

      saveBtn.textContent = t("save");
      saveBtn.disabled = isBusy;
      cancelBtn.textContent = t("cancel");
      cancelBtn.disabled = isBusy;
    },
  };
}

function createClarifyingView(missingSlot) {
  const box = document.createElement("article");
  box.className = "parchi parchi--clarify";

  const contextEl = document.createElement("p");
  contextEl.className = "parchi-status-note is-hidden";
  box.appendChild(contextEl);

  const promptEl = document.createElement("p");
  promptEl.className = "parchi-name";
  box.appendChild(promptEl);

  const controlsBox = document.createElement("div");
  controlsBox.className = "clarify-controls";
  box.appendChild(controlsBox);

  let udhaarBtn = null;
  let jamaBtn = null;
  let slotInput = null;
  let doneBtn = null;

  if (missingSlot === "type") {
    const typeRow = document.createElement("div");
    typeRow.className = "parchi-actions";

    udhaarBtn = document.createElement("button");
    udhaarBtn.type = "button";
    udhaarBtn.className = "btn-type-udhaar";
    udhaarBtn.addEventListener("click", () => {
      submitClarifyingSlot({ type: "credit" });
    });

    jamaBtn = document.createElement("button");
    jamaBtn.type = "button";
    jamaBtn.className = "btn-type-jama";
    jamaBtn.addEventListener("click", () => {
      submitClarifyingSlot({ type: "payment" });
    });

    typeRow.append(udhaarBtn, jamaBtn);
    controlsBox.appendChild(typeRow);
  } else if (missingSlot === "amount") {
    const form = document.createElement("form");
    form.className = "clarify-input-row";
    form.noValidate = true;

    slotInput = document.createElement("input");
    slotInput.type = "number";
    slotInput.inputMode = "numeric";
    slotInput.pattern = "[0-9]*";
    slotInput.min = "1";
    slotInput.max = "10000000";
    slotInput.className = "inline-edit-input";

    doneBtn = document.createElement("button");
    doneBtn.type = "submit";
    doneBtn.className = "btn-save";

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const val = Number.parseInt(slotInput.value, 10);
      submitClarifyingSlot({ amount: Number.isNaN(val) ? 0 : val });
    });

    form.append(slotInput, doneBtn);
    controlsBox.appendChild(form);
  } else {
    // missingSlot === "name"
    const form = document.createElement("form");
    form.className = "clarify-input-row";
    form.noValidate = true;

    slotInput = document.createElement("input");
    slotInput.type = "text";
    slotInput.maxLength = 60;
    slotInput.className = "inline-edit-input";

    doneBtn = document.createElement("button");
    doneBtn.type = "submit";
    doneBtn.className = "btn-save";

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      submitClarifyingSlot({ name: slotInput.value });
    });

    form.append(slotInput, doneBtn);
    controlsBox.appendChild(form);
  }

  const retryEl = document.createElement("p");
  retryEl.className = "parchi-retry-hint is-hidden";
  box.appendChild(retryEl);

  const voiceAttrEl = document.createElement("p");
  voiceAttrEl.className = "parchi-voice-attr is-hidden";
  box.appendChild(voiceAttrEl);

  const examplesBox = document.createElement("div");
  examplesBox.className = "clarify-examples is-hidden";
  const exHeading = document.createElement("p");
  exHeading.className = "try-heading";
  const ex1 = document.createElement("p");
  const ex2 = document.createElement("p");
  const ex3 = document.createElement("p");
  examplesBox.append(exHeading, ex1, ex2, ex3);
  box.appendChild(examplesBox);

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn-cancel";
  cancelBtn.addEventListener("click", () => {
    cancelCurrentParchi();
  });
  box.appendChild(cancelBtn);

  return {
    dom: box,
    update(st) {
      const pending = st.pending;
      if (!pending) {
        return;
      }
      const isBusy = st.phase === STATES.INTERPRETING;

      // Show partial known slots without middle-dot meta strings (design.md 8.11)
      const parts = [];
      const displayCustomerName =
        pending.customer?.display_name || pending.name || "";
      if (displayCustomerName) {
        parts.push(displayCustomerName);
      }
      if (pending.amount) {
        parts.push(formatRupees(pending.amount));
      }
      if (pending.type) {
        parts.push(t(pending.type === "payment" ? "jama" : "udhaar"));
      }
      if (parts.length > 0) {
        contextEl.textContent = parts.join(", ");
        contextEl.classList.remove("is-hidden");
      } else {
        contextEl.textContent = "";
        contextEl.classList.add("is-hidden");
      }

      promptEl.textContent = pending.promptText || t("ask_type");

      if (udhaarBtn && jamaBtn) {
        udhaarBtn.textContent = t("udhaar");
        udhaarBtn.disabled = isBusy;
        jamaBtn.textContent = t("jama");
        jamaBtn.disabled = isBusy;
      }
      if (slotInput && doneBtn) {
        slotInput.setAttribute(
          "aria-label",
          missingSlot === "amount" ? t("edit_amount_label") : t("edit_name_label")
        );
        doneBtn.textContent = t("done");
        doneBtn.disabled = isBusy;
      }

      if (pending.retryHint) {
        retryEl.textContent = pending.retryHint;
        retryEl.classList.remove("is-hidden");
      } else {
        retryEl.textContent = "";
        retryEl.classList.add("is-hidden");
      }

      if ((pending.failCount || 0) >= 2) {
        exHeading.textContent = t("try_saying");
        ex1.textContent = t("example_1");
        ex2.textContent = t("example_2");
        ex3.textContent = t("example_3");
        examplesBox.classList.remove("is-hidden");
      } else {
        examplesBox.classList.add("is-hidden");
      }

      cancelBtn.textContent = t("cancel");
      cancelBtn.disabled = isBusy;
    },
  };
}

function createAnswerView(initialAnswer) {
  const box = document.createElement("article");
  box.className = "answer-slip";

  if (initialAnswer.kind === "balance") {
    const nameEl = document.createElement("p");
    nameEl.className = "answer-name";
    nameEl.textContent = initialAnswer.displayName;
    box.appendChild(nameEl);

    if (initialAnswer.found) {
      const figEl = document.createElement("p");
      figEl.className = "answer-figure";
      if (initialAnswer.balance > 0) {
        figEl.dataset.kind = "udhaar";
        figEl.textContent = formatRupees(initialAnswer.balance);
      } else if (initialAnswer.balance < 0) {
        figEl.dataset.kind = "jama";
        figEl.textContent = formatRupees(Math.abs(initialAnswer.balance));
      } else {
        figEl.dataset.kind = "clear";
        figEl.textContent = t("clear_word");
      }
      box.appendChild(figEl);

      const spokenEl = document.createElement("p");
      spokenEl.className = "parchi-status-note";
      spokenEl.textContent = initialAnswer.spoken;
      box.appendChild(spokenEl);

      const openLink = document.createElement("button");
      openLink.type = "button";
      openLink.className = "answer-link-btn";
      openLink.textContent = t("open_customer_ledger", {
        name: initialAnswer.displayName,
      });
      openLink.addEventListener("click", () => {
        openCustomerLedger(initialAnswer.customerId);
      });
      box.appendChild(openLink);
    } else {
      const promptEl = document.createElement("p");
      promptEl.className = "parchi-status-note";
      promptEl.textContent = initialAnswer.spoken;
      box.appendChild(promptEl);

      if (initialAnswer.candidates && initialAnswer.candidates.length > 0) {
        const candList = document.createElement("div");
        candList.className = "candidate-list";
        initialAnswer.candidates.forEach((cand) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "candidate-btn";
          btn.textContent = formatCandidateButtonLabel(cand);
          btn.addEventListener("click", () => {
            selectBalanceCandidate(cand);
          });
          candList.appendChild(btn);
        });
        box.appendChild(candList);
      }
    }
  } else if (initialAnswer.kind === "today") {
    const heading = document.createElement("p");
    heading.className = "answer-name";
    heading.textContent = t("today_heading");
    box.appendChild(heading);

    const grid = document.createElement("div");
    grid.className = "answer-summary-grid";

    const givenCol = document.createElement("div");
    const givenLabel = document.createElement("p");
    givenLabel.className = "answer-stat-label";
    givenLabel.textContent = t("today_given");
    const givenVal = document.createElement("p");
    givenVal.className = "answer-stat-val";
    givenVal.textContent = formatRupees(initialAnswer.creditTotal);
    givenCol.append(givenLabel, givenVal);

    const recCol = document.createElement("div");
    const recLabel = document.createElement("p");
    recLabel.className = "answer-stat-label";
    recLabel.textContent = t("today_received");
    const recVal = document.createElement("p");
    recVal.className = "answer-stat-val";
    recVal.textContent = formatRupees(initialAnswer.paymentTotal);
    recCol.append(recLabel, recVal);

    grid.append(givenCol, recCol);
    box.appendChild(grid);

    const countEl = document.createElement("p");
    countEl.className = "parchi-status-note";
    countEl.textContent = t("today_entries", { entries: initialAnswer.entries });
    box.appendChild(countEl);
  } else if (initialAnswer.kind === "top_owed") {
    const heading = document.createElement("p");
    heading.className = "answer-name";
    heading.textContent = t("top_owed_heading");
    box.appendChild(heading);

    const custs = initialAnswer.customers || [];
    if (custs.length === 0) {
      const emptyEl = document.createElement("p");
      emptyEl.className = "parchi-status-note";
      emptyEl.textContent = initialAnswer.spoken;
      box.appendChild(emptyEl);
    } else {
      const listEl = document.createElement("div");
      listEl.className = "candidate-list";
      custs.forEach((c) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "candidate-btn";
        btn.textContent = formatCandidateButtonLabel(c);
        btn.addEventListener("click", () => {
          openCustomerLedger(c.id);
        });
        listEl.appendChild(btn);
      });
      box.appendChild(listEl);
    }
  } else if (initialAnswer.kind === "total_owed") {
    const heading = document.createElement("p");
    heading.className = "answer-name";
    heading.textContent = t("total_baaki");
    box.appendChild(heading);

    const figEl = document.createElement("p");
    figEl.className = "answer-figure";
    figEl.dataset.kind = "udhaar";
    figEl.textContent = formatRupees(initialAnswer.totalBaaki);
    box.appendChild(figEl);

    const spokenEl = document.createElement("p");
    spokenEl.className = "parchi-status-note";
    spokenEl.textContent = initialAnswer.spoken;
    box.appendChild(spokenEl);
  } else {
    const msgEl = document.createElement("p");
    msgEl.className = "answer-name";
    msgEl.textContent = initialAnswer.spoken || "";
    box.appendChild(msgEl);
  }

  return {
    dom: box,
    update() {},
  };
}

function computeViewKey(st) {
  const lang = getLanguage();
  // Keep parchi mounted whenever st.parchi exists (CONFIRMING, LISTENING, INTERPRETING, SAVING)
  if (st.parchi) {
    return `parchi:${st.parchi.client_request_id}:${st.parchi.kind}`;
  }
  // Keep clarifying slip mounted whenever st.pending exists (CLARIFYING, LISTENING, INTERPRETING)
  if (st.pending) {
    const firstMissing = st.pending.missing?.[0] || "type";
    return `clarify:${st.pending.id}:${firstMissing}`;
  }
  if (st.businessDraft) {
    return `biz:${st.businessDraft.kind}:${st.businessDraft.clientRequestId || st.businessDraft.deliveryId || ""}:${st.businessDraft.item_id || ""}:${st.businessDraft.item_status || ""}:${lang}`;
  }
  if (st.phase === STATES.ANSWERING && st.answer) {
    return `answer:${st.answer.kind}:${st.answer.customerId ?? st.answer.displayName ?? ""}:${st.answer.found}:${lang}`;
  }
  return "empty";
}

function createBusinessDraftView(initialDraft) {
  const box = document.createElement("article");
  box.className = "parchi biz-parchi";

  const title = document.createElement("p");
  title.className = "parchi-status-note";
  box.appendChild(title);

  const body = document.createElement("div");
  body.className = "biz-parchi-body";
  box.appendChild(body);

  const actions = document.createElement("div");
  actions.className = "parchi-actions";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn-save";
  saveBtn.textContent =
    initialDraft.kind === "DELIVERY_PROMISE_OFFER" ? t("btn_add_to_promises") : t("save");
  saveBtn.addEventListener("click", () => {
    confirmBusinessDraft();
  });

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn-cancel";
  cancelBtn.textContent =
    initialDraft.kind === "DELIVERY_PROMISE_OFFER" ? t("btn_skip") : t("cancel");
  cancelBtn.addEventListener("click", () => {
    cancelBusinessDraft();
  });

  actions.append(saveBtn, cancelBtn);
  box.appendChild(actions);

  function addField(labelText, value, onInput, type = "text") {
    const wrap = document.createElement("label");
    wrap.className = "biz-field";
    const lbl = document.createElement("span");
    lbl.className = "biz-field-label";
    lbl.textContent = labelText;
    const input = document.createElement("input");
    input.type = type;
    input.className = "parchi-edit-input";
    input.value = value ?? "";
    input.addEventListener("input", () => onInput(input.value));
    wrap.append(lbl, input);
    body.appendChild(wrap);
  }

  function translatePromiseStatus(status) {
    const map = {
      pending: "status_pending",
      partially_fulfilled: "status_partially_fulfilled",
      fulfilled: "status_fulfilled",
      overdue: "status_overdue",
      cancelled: "status_cancelled",
      disputed: "status_disputed",
    };
    return map[status] ? t(map[status]) : status;
  }

  function renderBody(d) {
    body.replaceChildren();
    if (d.kind === "ADD_PROMISE") {
      title.textContent = t("parchi_confirm_promise");
      addField(t("field_party"), d.party_name, (v) =>
        updateBusinessDraft({ party_name: v })
      );
      addField(t("field_description"), d.description, (v) =>
        updateBusinessDraft({ description: v })
      );
      addField(t("field_item_optional"), d.item_name, (v) =>
        updateBusinessDraft({ item_name: v })
      );
      addField(
        t("field_quantity_optional"),
        d.quantity,
        (v) => updateBusinessDraft({ quantity: v }),
        "number"
      );
      addField(
        t("field_amount_optional"),
        d.amount,
        (v) => updateBusinessDraft({ amount: v }),
        "number"
      );
      addField(t("field_due_condition"), d.due_condition, (v) =>
        updateBusinessDraft({ due_condition: v })
      );
    } else if (d.kind === "UPDATE_PROMISE") {
      title.textContent = t("parchi_update_promise");
      const matches = d.matches || [];
      if (matches.length === 0) {
        const p = document.createElement("p");
        p.className = "biz-parchi-note";
        p.textContent = t("parchi_no_matching_promise");
        body.appendChild(p);
      } else {
        matches.forEach((m) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className =
            d.selectedId === m.id ? "biz-choice-btn is-selected" : "biz-choice-btn";
          btn.textContent = `${m.party_name}: ${m.description} (${translatePromiseStatus(m.status)})`;
          btn.addEventListener("click", () => {
            updateBusinessDraft({ selectedId: m.id });
            renderBody({ ...d, selectedId: m.id });
          });
          body.appendChild(btn);
        });
        addField(
          t("field_fulfilled_qty_delta"),
          d.fulfilled_quantity_delta,
          (v) => updateBusinessDraft({ fulfilled_quantity_delta: v }),
          "number"
        );
      }
    } else if (d.kind === "ADD_LOST_SALE") {
      title.textContent = t("parchi_confirm_lost_sale");
      addField(t("field_product"), d.product_name, (v) =>
        updateBusinessDraft({ product_name: v })
      );
      addField(
        t("field_customers_count"),
        d.customer_count,
        (v) => updateBusinessDraft({ customer_count: v }),
        "number"
      );
      addField(
        t("field_requested_qty_optional"),
        d.requested_quantity,
        (v) => updateBusinessDraft({ requested_quantity: v }),
        "number"
      );
      const wrap = document.createElement("label");
      wrap.className = "biz-field";
      const lbl = document.createElement("span");
      lbl.className = "biz-field-label";
      lbl.textContent = t("field_reason");
      const sel = document.createElement("select");
      sel.className = "parchi-edit-input";
      const reasons = [
        ["out_of_stock", t("reason_out_of_stock")],
        ["not_stocked", t("reason_not_stocked")],
        ["brand_unavailable", t("reason_brand_unavailable")],
        ["quantity_unavailable", t("reason_quantity_unavailable")],
        ["supplier_unavailable", t("reason_supplier_unavailable")],
        ["price_rejection", t("reason_price_rejection")],
        ["other", t("reason_other")],
      ];
      reasons.forEach(([val, label]) => {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = label;
        if (val === d.reason) opt.selected = true;
        sel.appendChild(opt);
      });
      sel.addEventListener("change", () =>
        updateBusinessDraft({ reason: sel.value })
      );
      wrap.append(lbl, sel);
      body.appendChild(wrap);
    } else if (d.kind === "AUDIT_DELIVERY") {
      title.textContent = t("parchi_confirm_delivery");
      addField(t("field_supplier_name"), d.supplier_name, (v) =>
        updateBusinessDraft({ supplier_name: v })
      );
      const list = document.createElement("div");
      list.className = "biz-audit-preview";
      (d.items || []).forEach((it) => {
        const row = document.createElement("p");
        row.className = "biz-audit-line";
        const issues = [];
        if (it.missing_quantity > 0) {
          issues.push(t("count_missing", { count: formatNumber(it.missing_quantity) }));
        }
        if (it.damaged_quantity > 0) {
          issues.push(t("count_damaged", { count: formatNumber(it.damaged_quantity) }));
        }
        if (it.excess_quantity > 0) {
          issues.push(t("count_excess", { count: formatNumber(it.excess_quantity) }));
        }
        row.textContent = issues.length
          ? t("parchi_audit_line_issues", {
              product: it.product_name,
              expected: it.expected_quantity,
              received: it.received_quantity,
              issues: issues.join(", "),
            })
          : t("parchi_audit_line_ok", {
              product: it.product_name,
              expected: it.expected_quantity,
              received: it.received_quantity,
            });
        list.appendChild(row);
      });
      body.appendChild(list);
    } else if (d.kind === "DELIVERY_PROMISE_OFFER") {
      title.textContent = t("parchi_offer_delivery_promises");
      const msg = document.createElement("p");
      msg.className = "biz-parchi-note";
      msg.textContent = t("parchi_offer_commitments_msg", {
        supplier: d.supplierName,
        missing: formatNumber(d.missingCount),
        damaged: formatNumber(d.damagedCount),
      });
      body.appendChild(msg);
    } else if (d.kind === "INVENTORY_CREATE") {
      title.textContent = t("parchi_inv_create");
      const summary = document.createElement("p");
      summary.className = "biz-parchi-note";
      summary.textContent =
        d.parchi_summary ||
        t("spoken_inv_create_confirm", {
          item: [d.brand, d.product_name, d.variant].filter(Boolean).join(" "),
          qty: formatNumber(d.initial_quantity || 0),
          unit: d.base_unit || "packet",
        });
      body.appendChild(summary);
    } else if (d.kind === "INVENTORY_RECEIVE" || d.kind === "INVENTORY_SELL") {
      title.textContent =
        d.kind === "INVENTORY_RECEIVE" ? t("parchi_inv_receive") : t("parchi_inv_sell");
      if (d.item_status === "ambiguous" && Array.isArray(d.candidates)) {
        const prompt = document.createElement("p");
        prompt.className = "biz-parchi-note";
        prompt.textContent = t("inv_disambiguate");
        body.appendChild(prompt);
        const list = document.createElement("div");
        list.className = "parchi-candidates";
        d.candidates.forEach((cand) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "candidate-btn";
          const lbl = [cand.brand, cand.product_name, cand.variant].filter(Boolean).join(" ");
          btn.textContent = `${lbl} (${formatNumber(cand.current_quantity)} ${cand.unit})`;
          btn.addEventListener("click", () => {
            updateBusinessDraft({
              item_status: "exact",
              item_id: cand.id,
              matched_item: cand,
            });
          });
          list.appendChild(btn);
        });
        body.appendChild(list);
      } else {
        const label = d.matched_item
          ? [d.matched_item.brand, d.matched_item.product_name, d.matched_item.variant]
              .filter(Boolean)
              .join(" ")
          : d.item_query;
        const msg = document.createElement("p");
        msg.className = "biz-parchi-note";
        const msgParams = {
          qty: formatNumber(d.quantity || 0),
          unit: d.unit || d.base_unit || "packet",
          item: label,
        };
        msg.textContent =
          d.kind === "INVENTORY_RECEIVE"
            ? t("spoken_inv_receive_confirm", msgParams)
            : t("spoken_inv_sell_confirm", msgParams);
        body.appendChild(msg);
        if (d.needs_conversion) {
          addField(
            t("inv_need_conversion", {
              base_unit: d.base_unit || "packet",
              unit: d.requested_unit || d.unit || "carton",
            }),
            d.conversion_factor,
            (v) => updateBusinessDraft({ conversion_factor: v }),
            "number"
          );
        }
      }
    }
  }

  renderBody(initialDraft);

  return {
    dom: box,
    update(st) {
      const isBusy = st.phase === STATES.SAVING;
      saveBtn.textContent =
        initialDraft.kind === "DELIVERY_PROMISE_OFFER" ? t("btn_add_to_promises") : t("save");
      cancelBtn.textContent =
        initialDraft.kind === "DELIVERY_PROMISE_OFFER" ? t("btn_skip") : t("cancel");
      saveBtn.disabled = isBusy;
      cancelBtn.disabled = isBusy;
    },
  };
}

export function initSlip() {
  const slot = document.getElementById("parchi-slot");
  if (!slot) {
    return;
  }

  let activeKey = "empty";
  let activeView = null;
  let slidingDom = null;
  let slideStartedAt = 0;
  let slideOutCleanupTimer = null;

  function isReducedMotion() {
    return Boolean(
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
    );
  }

  function clearSlideCleanupTimer() {
    if (slideOutCleanupTimer !== null) {
      window.clearTimeout(slideOutCleanupTimer);
      slideOutCleanupTimer = null;
    }
  }

  subscribe((st) => {
    const nextKey = computeViewKey(st);

    // Start 0–220 ms parchi slide toward ledger as soon as SAVING begins
    if (
      st.phase === STATES.SAVING &&
      st.parchi?.kind === "entry" &&
      activeView?.dom &&
      !slidingDom &&
      !isReducedMotion()
    ) {
      slidingDom = activeView.dom;
      slideStartedAt = performance.now();
      slidingDom.classList.add("is-sliding-to-ledger");
    }

    // If save failed and returned to CONFIRMING, restore the parchi immediately
    if (
      st.phase === STATES.CONFIRMING &&
      slidingDom &&
      activeView?.dom === slidingDom
    ) {
      clearSlideCleanupTimer();
      slidingDom.classList.remove("is-sliding-to-ledger");
      slidingDom = null;
    }

    if (nextKey !== activeKey) {
      activeKey = nextKey;
      if (nextKey === "empty") {
        activeView = null;
        if (st.phase === STATES.SAVED && slidingDom && !isReducedMotion()) {
          const outgoingDom = slidingDom;
          slidingDom = null;
          const remainingMs = Math.max(
            0,
            220 - (performance.now() - slideStartedAt)
          );
          clearSlideCleanupTimer();
          slideOutCleanupTimer = window.setTimeout(() => {
            slideOutCleanupTimer = null;
            if (activeKey === "empty" && outgoingDom.parentNode === slot) {
              slot.replaceChildren();
            }
          }, remainingMs);
        } else {
          clearSlideCleanupTimer();
          slidingDom = null;
          slot.replaceChildren();
        }
        return;
      }

      clearSlideCleanupTimer();
      slidingDom = null;

      if (st.parchi) {
        activeView =
          st.parchi.kind === "undo"
            ? createUndoParchiView()
            : createEntryParchiView(st.parchi);
      } else if (st.businessDraft) {
        activeView = createBusinessDraftView(st.businessDraft);
      } else if (st.pending) {
        const firstMissing = st.pending.missing?.[0] || "type";
        activeView = createClarifyingView(firstMissing);
      } else if (st.answer) {
        activeView = createAnswerView(st.answer);
      }

      if (activeView) {
        slot.replaceChildren(activeView.dom);
      }
    }

    activeView?.update(st);
  });
}
