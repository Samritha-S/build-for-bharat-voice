/**
 * Parchi (confirmation slip) and Answer display component (js/ui/slip.js).
 *
 * Covers:
 * - Entry confirmation parchi with editable name/amount, Save/Cancel buttons,
 *   existing/new/near customer status, candidate buttons ("Did you mean ...?"),
 *   and large-amount warning (> ₹1,00,000).
 * - Clarifying prompt card when a slot (name, amount, type) is missing.
 * - Answer display for QUERY_BALANCE, QUERY_TODAY, and UNDO confirmation (task 3.7).
 * - Strictly uses document.createElement and textContent (never innerHTML).
 */

import { formatRupees } from "../format.js";
import { t } from "../i18n.js";
import {
  STATES,
  beginParchiInlineEdit,
  cancelCurrentParchi,
  confirmCurrentParchi,
  openCustomerLedger,
  processTranscript,
  selectParchiCandidate,
  subscribe,
  updateParchiFields,
} from "../state.js";

function buildUndoParchiDom(parchi, isSaving) {
  const box = document.createElement("article");
  box.className = "parchi";

  const heading = document.createElement("p");
  heading.className = "parchi-status-note";
  heading.textContent = t("undo_heading");
  box.appendChild(heading);

  const nameEl = document.createElement("p");
  nameEl.className = "parchi-name";
  nameEl.textContent = parchi.name;
  box.appendChild(nameEl);

  const amountRow = document.createElement("div");
  amountRow.className = "parchi-amount-row";
  amountRow.dataset.type = parchi.type;

  const amountEl = document.createElement("span");
  amountEl.className = "parchi-amount";
  amountEl.textContent = formatRupees(parchi.amount);

  const typeEl = document.createElement("span");
  typeEl.className = "parchi-type-label";
  typeEl.textContent = t(parchi.type === "payment" ? "jama" : "udhaar");

  amountRow.append(amountEl, typeEl);
  box.appendChild(amountRow);

  const actions = document.createElement("div");
  actions.className = "parchi-actions";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn-save";
  saveBtn.disabled = isSaving;
  saveBtn.textContent = t("save");
  saveBtn.addEventListener("click", () => {
    confirmCurrentParchi({ byVoice: false });
  });

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn-cancel";
  cancelBtn.disabled = isSaving;
  cancelBtn.textContent = t("cancel");
  cancelBtn.addEventListener("click", () => {
    cancelCurrentParchi();
  });

  actions.append(saveBtn, cancelBtn);
  box.appendChild(actions);
  return box;
}

function buildEntryParchiDom(parchi, isSaving) {
  const box = document.createElement("article");
  box.className = "parchi";

  let activeNameInput = null;
  let activeAmountInput = null;

  const flushInlineInputs = ({ silent = false } = {}) => {
    let ok = true;
    if (activeNameInput) {
      ok = updateParchiFields({ name: activeNameInput.value }, { silent }) && ok;
      activeNameInput = null;
    }
    if (activeAmountInput) {
      const val = Number.parseInt(activeAmountInput.value, 10);
      ok =
        updateParchiFields(
          { amount: Number.isNaN(val) ? 0 : val },
          { silent }
        ) && ok;
      activeAmountInput = null;
    }
    return ok;
  };

  const header = document.createElement("div");
  header.className = "parchi-header";

  // Editable customer name
  const nameBtn = document.createElement("button");
  nameBtn.type = "button";
  nameBtn.className = "parchi-name-btn parchi-name";
  nameBtn.disabled = isSaving;
  nameBtn.textContent = parchi.name;
  nameBtn.addEventListener("click", () => {
    beginParchiInlineEdit();
    const input = document.createElement("input");
    input.type = "text";
    input.className = "inline-edit-input";
    input.maxLength = 60;
    input.value = parchi.name;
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
        activeNameInput = null;
        updateParchiFields({});
      }
    });
    nameBtn.replaceWith(input);
    input.focus();
    input.select();
  });
  header.appendChild(nameBtn);

  // Customer status note: Existing, New, or Did you mean X?
  const statusNote = document.createElement("p");
  statusNote.className = "parchi-status-note";
  const cStatus = parchi.customer?.status || "new";

  if (cStatus === "existing" && !parchi.needsCandidateChoice) {
    statusNote.textContent = t("existing_customer");
    header.appendChild(statusNote);
  } else if (cStatus === "near" && parchi.customer?.candidates?.length) {
    const candidateNames = parchi.customer.candidates
      .map((c) => c.display_name)
      .join(" / ");
    statusNote.textContent = t("did_you_mean", { name: candidateNames });
    header.appendChild(statusNote);

    const candList = document.createElement("div");
    candList.className = "candidate-list";

    parchi.customer.candidates.forEach((cand) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "candidate-btn";
      btn.textContent = cand.display_name;
      btn.addEventListener("click", () => {
        selectParchiCandidate(cand);
      });
      candList.appendChild(btn);
    });

    const keepNewBtn = document.createElement("button");
    keepNewBtn.type = "button";
    keepNewBtn.className = "candidate-btn";
    keepNewBtn.textContent = t("keep_as_new", {
      name: parchi.spokenName || parchi.name,
    });
    keepNewBtn.addEventListener("click", () => {
      selectParchiCandidate(null);
    });
    candList.appendChild(keepNewBtn);
    header.appendChild(candList);
  } else {
    statusNote.textContent = t("new_customer");
    header.appendChild(statusNote);
  }

  box.appendChild(header);

  // Editable amount and tappable type row
  const amountRow = document.createElement("div");
  amountRow.className = "parchi-amount-row";
  amountRow.dataset.type = parchi.type;

  const amountBtn = document.createElement("button");
  amountBtn.type = "button";
  amountBtn.className = "parchi-amount-btn parchi-amount";
  amountBtn.disabled = isSaving;
  amountBtn.textContent = formatRupees(parchi.amount);
  amountBtn.addEventListener("click", () => {
    beginParchiInlineEdit();
    const input = document.createElement("input");
    input.type = "number";
    input.min = "1";
    input.max = "10000000";
    input.className = "inline-edit-input";
    input.value = String(parchi.amount);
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
        activeAmountInput = null;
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
  typeBtn.disabled = isSaving;
  typeBtn.textContent = t(parchi.type === "payment" ? "jama" : "udhaar");
  typeBtn.addEventListener("click", () => {
    beginParchiInlineEdit();
    const nextType = parchi.type === "payment" ? "credit" : "payment";
    updateParchiFields({ type: nextType });
  });

  amountRow.append(amountBtn, typeBtn);
  box.appendChild(amountRow);

  // Large amount warning above ₹1,00,000 (R3.5)
  if (parchi.requiresButtonConfirm) {
    const warnEl = document.createElement("p");
    warnEl.className = "parchi-warning";
    warnEl.textContent = t("large_amount_warning");
    box.appendChild(warnEl);
  } else if (parchi.confidence < 0.6) {
    const lowConfEl = document.createElement("p");
    lowConfEl.className = "parchi-status-note";
    lowConfEl.textContent = t("low_confidence_note");
    box.appendChild(lowConfEl);
  }

  // Save and Cancel buttons
  const actions = document.createElement("div");
  actions.className = "parchi-actions";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn-save";
  saveBtn.disabled = isSaving;
  saveBtn.textContent = t("save");
  saveBtn.addEventListener("mousedown", (e) => {
    // Prevent input blur from tearing down the DOM before click fires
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
  cancelBtn.disabled = isSaving;
  cancelBtn.textContent = t("cancel");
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

  return box;
}

function buildAnswerDom(answer) {
  const box = document.createElement("article");
  box.className = "answer-slip";

  if (answer.kind === "balance") {
    const nameEl = document.createElement("p");
    nameEl.className = "answer-name";
    nameEl.textContent = answer.displayName;
    box.appendChild(nameEl);

    if (answer.found) {
      const figEl = document.createElement("p");
      figEl.className = "answer-figure";
      if (answer.balance > 0) {
        figEl.dataset.kind = "udhaar";
        figEl.textContent = formatRupees(answer.balance);
      } else if (answer.balance < 0) {
        figEl.dataset.kind = "jama";
        figEl.textContent = formatRupees(Math.abs(answer.balance));
      } else {
        figEl.dataset.kind = "clear";
        figEl.textContent = t("clear_word");
      }
      box.appendChild(figEl);

      const spokenEl = document.createElement("p");
      spokenEl.className = "parchi-status-note";
      spokenEl.textContent = answer.spoken;
      box.appendChild(spokenEl);

      const openLink = document.createElement("button");
      openLink.type = "button";
      openLink.className = "answer-link-btn";
      openLink.textContent = t("open_customer_ledger", {
        name: answer.displayName,
      });
      openLink.addEventListener("click", () => {
        openCustomerLedger(answer.customerId);
      });
      box.appendChild(openLink);
    } else {
      const notFoundEl = document.createElement("p");
      notFoundEl.className = "parchi-status-note";
      notFoundEl.textContent = answer.spoken;
      box.appendChild(notFoundEl);

      if (answer.candidates && answer.candidates.length > 0) {
        const promptEl = document.createElement("p");
        promptEl.className = "parchi-status-note";
        promptEl.textContent = t("did_you_mean", {
          name: answer.candidates.map((c) => c.display_name).join(" / "),
        });
        box.appendChild(promptEl);

        const candList = document.createElement("div");
        candList.className = "candidate-list";
        answer.candidates.forEach((cand) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "candidate-btn";
          btn.textContent = cand.display_name;
          btn.addEventListener("click", () => {
            processTranscript(`${cand.display_name} baaki`, []);
          });
          candList.appendChild(btn);
        });
        box.appendChild(candList);
      }
    }
    return box;
  }

  if (answer.kind === "today") {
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
    givenVal.textContent = formatRupees(answer.creditTotal);
    givenCol.append(givenLabel, givenVal);

    const recCol = document.createElement("div");
    const recLabel = document.createElement("p");
    recLabel.className = "answer-stat-label";
    recLabel.textContent = t("today_received");
    const recVal = document.createElement("p");
    recVal.className = "answer-stat-val";
    recVal.textContent = formatRupees(answer.paymentTotal);
    recCol.append(recLabel, recVal);

    grid.append(givenCol, recCol);
    box.appendChild(grid);

    const countEl = document.createElement("p");
    countEl.className = "parchi-status-note";
    countEl.textContent = t("today_entries", { entries: answer.entries });
    box.appendChild(countEl);
    return box;
  }

  // undo_empty or undo_done
  const msgEl = document.createElement("p");
  msgEl.className = "answer-name";
  msgEl.textContent = answer.spoken || "";
  box.appendChild(msgEl);
  return box;
}

function buildClarifyingDom(statusMessage) {
  const box = document.createElement("article");
  box.className = "parchi";

  const promptEl = document.createElement("p");
  promptEl.className = "parchi-name";
  promptEl.textContent = statusMessage;
  box.appendChild(promptEl);

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn-cancel";
  cancelBtn.textContent = t("cancel");
  cancelBtn.addEventListener("click", () => {
    cancelCurrentParchi();
  });
  box.appendChild(cancelBtn);

  return box;
}

export function initSlip() {
  const slot = document.getElementById("parchi-slot");
  if (!slot) {
    return;
  }

  subscribe((st) => {
    slot.replaceChildren();

    const isSaving = st.phase === STATES.SAVING;
    if ((st.phase === STATES.CONFIRMING || isSaving) && st.parchi) {
      const dom =
        st.parchi.kind === "undo"
          ? buildUndoParchiDom(st.parchi, isSaving)
          : buildEntryParchiDom(st.parchi, isSaving);
      slot.appendChild(dom);
      return;
    }

    if (st.phase === STATES.CLARIFYING) {
      slot.appendChild(buildClarifyingDom(st.statusMessage));
      return;
    }

    if (st.phase === STATES.ANSWERING && st.answer) {
      slot.appendChild(buildAnswerDom(st.answer));
    }
  });
}
