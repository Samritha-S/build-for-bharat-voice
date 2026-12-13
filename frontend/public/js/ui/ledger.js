/**
 * Ledger page UI module (js/ui/ledger.js).
 *
 * Implements design.md sections 8.3, 8.4, and 8.6:
 * - Customer list sorted by balance, 56px tall rows, red horizontal rules, tabular numerals
 * - Balance colour + explicit words ("Baaki", "Jama", "Clear") so colour is never the only signal
 * - Closing total with accountant's double underline (two 1px rules, 2px apart)
 * - Customer detail 5-column khata table (Date, Details, Udhaar, Jama, Baaki) with double red
 *   vertical margins inside its own scroll container, latest row highlighted
 * - "The write" choreography on save (220–620 ms ink amount reveal, 620–820 ms old balance
 *   strike line + new balance reveal + double underline draw)
 * - Memoized rendering so voice/interim state ticks never rebuild or interrupt the ledger DOM
 * - Strictly uses document.createElement and textContent (no innerHTML, no inline style).
 */

import { formatNumber, formatRupees, formatShortDate } from "../format.js";
import { t } from "../i18n.js";
import {
  STATES,
  correctEntryAction,
  createManualEntryAction,
  loadSampleKhata,
  openCustomerLedger,
  subscribe,
  voidEntryWithReasonAction,
} from "../state.js";

let activeCorrectionEntry = null;
const manualKhataDraft = { open: false, name: "", type: "credit", amount: "" };

function isReducedMotion() {
  return Boolean(
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
  );
}

function getBalanceMeta(balance) {
  if (balance > 0) {
    return {
      sign: "positive",
      amountText: formatRupees(balance),
      wordText: t("baaki"),
    };
  }
  if (balance < 0) {
    return {
      sign: "negative",
      amountText: formatRupees(Math.abs(balance)),
      wordText: t("jama"),
    };
  }
  return {
    sign: "zero",
    amountText: formatRupees(0),
    wordText: t("clear_word"),
  };
}

function renderCustomerDetail(root, detail, writeAnim, animateTurn, st) {
  const wrapper = document.createElement("div");
  wrapper.className = animateTurn ? "ledger-view-turn" : "";

  const isWritingThisDetail =
    Boolean(writeAnim) &&
    writeAnim.customerId === detail.id &&
    !isReducedMotion();

  // Header bar with Back button, Customer Name, Baaki + double underline
  const headerBlock = document.createElement("div");
  headerBlock.className = "ledger-header-block";

  const topBar = document.createElement("div");
  topBar.className = "ledger-top-bar";

  const titleGroup = document.createElement("div");
  titleGroup.className = "ledger-title-group";

  const backBtn = document.createElement("button");
  backBtn.type = "button";
  backBtn.className = "back-customers-btn";
  backBtn.textContent = t("all_customers");
  backBtn.addEventListener("click", () => {
    openCustomerLedger(null);
  });

  const titleEl = document.createElement("h2");
  titleEl.className = "ledger-total-label";
  titleEl.textContent = detail.display_name;

  titleGroup.append(backBtn, titleEl);

  const rightBox = document.createElement("div");
  rightBox.className = "ledger-total-right";

  if (isWritingThisDetail && writeAnim.hadPrevCustomer) {
    const oldBalEl = document.createElement("span");
    oldBalEl.className = "write-old-balance is-striking";
    oldBalEl.textContent = formatRupees(Math.abs(writeAnim.prevBalance));
    rightBox.appendChild(oldBalEl);
  }

  const meta = getBalanceMeta(detail.balance);
  const balEl = document.createElement("span");
  balEl.className = isWritingThisDetail
    ? "ledger-total-figure is-writing-balance"
    : "ledger-total-figure";
  balEl.dataset.sign = meta.sign;
  balEl.textContent = meta.amountText;

  const wordEl = document.createElement("span");
  wordEl.className = isWritingThisDetail
    ? "ledger-balance-word is-writing-balance"
    : "ledger-balance-word";
  wordEl.textContent = meta.wordText;

  rightBox.append(balEl, wordEl);
  topBar.append(titleGroup, rightBox);

  const doubleRule = document.createElement("span");
  doubleRule.className = isWritingThisDetail
    ? "double-underline is-drawing-rule"
    : "double-underline";
  doubleRule.setAttribute("aria-hidden", "true");

  headerBlock.append(topBar, doubleRule);
  wrapper.appendChild(headerBlock);

  // Scrollable 5-column khata table container (prevents page horizontal scroll at 360px)
  const tableWrap = document.createElement("div");
  tableWrap.className = "ledger-table-wrap";

  const table = document.createElement("table");
  table.className = "ledger-table";

  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  const isOwner = Boolean(st?.securitySummary?.is_owner);
  for (const [key, colClass] of [
    ["col_date", "col-date"],
    ["col_details", "col-details"],
    ["col_udhaar", "num-col"],
    ["col_jama", "num-col"],
    ["col_baaki", "num-col"],
  ]) {
    const th = document.createElement("th");
    th.scope = "col";
    th.className = colClass;
    th.textContent = t(key);
    headRow.appendChild(th);
  }
  if (isOwner) {
    const thAct = document.createElement("th");
    thAct.scope = "col";
    thAct.className = "col-actions";
    thAct.textContent = t("col_actions");
    headRow.appendChild(thAct);
  }
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  let totalUdhaar = 0;
  let totalJama = 0;
  const entries = detail.entries || [];

  entries.forEach((entry, idx) => {
    const isLatest = idx === entries.length - 1;
    const isWritingRow = isLatest && isWritingThisDetail;

    const tr = document.createElement("tr");
    if (isLatest) {
      tr.className = "is-latest-row";
    }

    const tdDate = document.createElement("td");
    tdDate.className = "col-date";
    tdDate.textContent = formatShortDate(entry.created_at);

    const tdDetails = document.createElement("td");
    tdDetails.className = "col-details";
    tdDetails.textContent = entry.spoken_text || "";

    const tdUdhaar = document.createElement("td");
    tdUdhaar.className = "num-col col-udhaar";
    if (entry.type === "credit") {
      totalUdhaar += entry.amount;
      const amtSpan = document.createElement("span");
      if (isWritingRow) {
        amtSpan.className = "is-writing-amount";
      }
      amtSpan.textContent = formatRupees(entry.amount);
      tdUdhaar.appendChild(amtSpan);
    }

    const tdJama = document.createElement("td");
    tdJama.className = "num-col col-jama";
    if (entry.type === "payment") {
      totalJama += entry.amount;
      const amtSpan = document.createElement("span");
      if (isWritingRow) {
        amtSpan.className = "is-writing-amount";
      }
      amtSpan.textContent = formatRupees(entry.amount);
      tdJama.appendChild(amtSpan);
    }

    const tdBaaki = document.createElement("td");
    tdBaaki.className = "num-col";
    const runMeta = getBalanceMeta(entry.running_balance);
    const runSpan = document.createElement("span");
    if (isWritingRow) {
      runSpan.className = "is-writing-balance";
    }
    runSpan.textContent =
      entry.running_balance === 0
        ? `${runMeta.amountText} (${runMeta.wordText})`
        : entry.running_balance < 0
          ? `${runMeta.amountText} (${runMeta.wordText})`
          : runMeta.amountText;
    tdBaaki.appendChild(runSpan);

    tr.append(tdDate, tdDetails, tdUdhaar, tdJama, tdBaaki);
    if (isOwner) {
      const tdAct = document.createElement("td");
      tdAct.className = "col-actions";
      const corrBtn = document.createElement("button");
      corrBtn.type = "button";
      corrBtn.className = "biz-action-btn ledger-mini-btn";
      corrBtn.textContent = t("btn_correct_entry");
      corrBtn.addEventListener("click", () => {
        activeCorrectionEntry = entry;
        renderCustomerDetail(root, detail, writeAnim, false, st);
      });
      tdAct.appendChild(corrBtn);
      tr.appendChild(tdAct);
    }
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);

  const tfoot = document.createElement("tfoot");
  const footRow = document.createElement("tr");
  if (isWritingThisDetail) {
    footRow.className = "is-writing-total";
  }

  const tdEmpty = document.createElement("td");
  const tdTotalLabel = document.createElement("td");
  tdTotalLabel.textContent = t("row_total");

  const tdTotalUdhaar = document.createElement("td");
  tdTotalUdhaar.className = "num-col col-udhaar";
  tdTotalUdhaar.textContent = formatRupees(totalUdhaar);

  const tdTotalJama = document.createElement("td");
  tdTotalJama.className = "num-col col-jama";
  tdTotalJama.textContent = formatRupees(totalJama);

  const tdTotalBaaki = document.createElement("td");
  tdTotalBaaki.className = "num-col";
  const footMeta = getBalanceMeta(detail.balance);
  const footBalSpan = document.createElement("span");
  if (isWritingThisDetail) {
    footBalSpan.className = "is-writing-balance";
  }
  footBalSpan.textContent =
    detail.balance <= 0
      ? `${footMeta.amountText} (${footMeta.wordText})`
      : footMeta.amountText;
  tdTotalBaaki.appendChild(footBalSpan);

  footRow.append(
    tdEmpty,
    tdTotalLabel,
    tdTotalUdhaar,
    tdTotalJama,
    tdTotalBaaki
  );
  tfoot.appendChild(footRow);
  table.appendChild(tfoot);

  tableWrap.appendChild(table);
  wrapper.appendChild(tableWrap);

  if (isOwner && activeCorrectionEntry && activeCorrectionEntry.customer_id === detail.id) {
    const corrBox = document.createElement("form");
    corrBox.className = "sec-card ledger-correction-box";
    const cTitle = document.createElement("h3");
    cTitle.className = "biz-subheading";
    cTitle.textContent = t("corr_form_heading", {
      amount: formatRupees(activeCorrectionEntry.amount),
    });
    const amtIn = document.createElement("input");
    amtIn.type = "number";
    amtIn.min = "1";
    amtIn.max = "10000000";
    amtIn.className = "biz-input";
    amtIn.value = String(activeCorrectionEntry.amount);
    amtIn.placeholder = t("corr_new_amount_ph");
    amtIn.setAttribute("aria-label", t("corr_new_amount_ph"));
    amtIn.required = true;

    const reasonIn = document.createElement("input");
    reasonIn.type = "text";
    reasonIn.className = "biz-input";
    reasonIn.minLength = 3;
    reasonIn.placeholder = t("corr_reason_ph");
    reasonIn.setAttribute("aria-label", t("corr_reason_ph"));
    reasonIn.required = true;

    const actRow = document.createElement("div");
    actRow.className = "biz-inline-actions";

    const saveCorrBtn = document.createElement("button");
    saveCorrBtn.type = "submit";
    saveCorrBtn.className = "biz-primary-btn";
    saveCorrBtn.textContent = t("btn_save_correction");

    const revBtn = document.createElement("button");
    revBtn.type = "button";
    revBtn.className = "biz-action-btn sec-danger-btn";
    revBtn.textContent = t("btn_reverse_entry");
    revBtn.addEventListener("click", async () => {
      const targetId = activeCorrectionEntry.id;
      const reason = reasonIn.value.trim() || t("corr_default_reversal_reason");
      const res = await voidEntryWithReasonAction(targetId, reason);
      if (res) activeCorrectionEntry = null;
    });

    const cancelCorrBtn = document.createElement("button");
    cancelCorrBtn.type = "button";
    cancelCorrBtn.className = "biz-action-btn";
    cancelCorrBtn.textContent = t("cancel_btn");
    cancelCorrBtn.addEventListener("click", () => {
      activeCorrectionEntry = null;
      renderCustomerDetail(root, detail, writeAnim, false, st);
    });

    actRow.append(saveCorrBtn, revBtn, cancelCorrBtn);
    corrBox.append(cTitle, amtIn, reasonIn, actRow);
    corrBox.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!reasonIn.value.trim() || !amtIn.value) return;
      const targetId = activeCorrectionEntry.id;
      const res = await correctEntryAction(targetId, {
        amount: Number(amtIn.value),
        reason: reasonIn.value.trim(),
      });
      if (res) activeCorrectionEntry = null;
    });
    wrapper.appendChild(corrBox);
  }

  const historyList = detail.history_entries || [];
  const hasArchived = historyList.some(
    (h) => h.voided_at || h.corrected_from_entry_id || h.approval_status === "pending_owner_approval"
  );
  if (hasArchived || historyList.length > 0) {
    const histDetails = document.createElement("details");
    histDetails.className = "biz-add-drawer ledger-history-drawer";
    const sum = document.createElement("summary");
    sum.className = "biz-add-summary";
    sum.textContent = t("ledger_audit_history_toggle", {
      count: formatNumber(historyList.length),
    });
    histDetails.appendChild(sum);
    const list = document.createElement("div");
    list.className = "biz-list";
    historyList.forEach((h) => {
      const row = document.createElement("div");
      row.className = "biz-history-row";
      const typeLbl = t(h.type === "payment" ? "jama" : "udhaar");
      const statusTag = h.voided_at
        ? t("entry_status_superseded")
        : h.approval_status === "pending_owner_approval"
          ? t("badge_pending_approval")
          : t("entry_status_active");
      const lineParts = [
        `${formatShortDate(h.created_at)} · ${typeLbl} ${formatRupees(h.amount)} (${statusTag})`,
      ];
      if (h.correction_reason) {
        lineParts.push(`${t("corr_reason_prefix")}: ${h.correction_reason}`);
      }
      if (h.approved_by_username) {
        lineParts.push(`${t("corr_approved_by")}: ${h.approved_by_username}`);
      }
      const txt = document.createElement("span");
      txt.className = "biz-history-text";
      txt.textContent = lineParts.join(" · ");
      row.appendChild(txt);
      list.appendChild(row);
    });
    histDetails.appendChild(list);
    wrapper.appendChild(histDetails);
  }

  root.appendChild(wrapper);
}

function renderCustomerList(root, st, writeAnim, animateTurn) {
  const hasActiveWrite = Boolean(writeAnim) && !isReducedMotion();

  // Closing Total Baaki header + double underline
  const headerBlock = document.createElement("div");
  headerBlock.className = animateTurn
    ? "ledger-header-block ledger-view-turn"
    : "ledger-header-block";

  const topBar = document.createElement("div");
  topBar.className = "ledger-top-bar";

  const labelEl = document.createElement("h2");
  labelEl.className = "ledger-total-label";
  labelEl.textContent = t("total_baaki");

  const totalRight = document.createElement("div");
  totalRight.className = "ledger-total-right";

  if (hasActiveWrite && writeAnim.prevTotalBaaki !== st.totalBaaki) {
    const oldTotal = document.createElement("span");
    oldTotal.className = "write-old-balance is-striking";
    oldTotal.textContent = formatRupees(Math.abs(writeAnim.prevTotalBaaki));
    totalRight.appendChild(oldTotal);
  }

  const totalMeta = getBalanceMeta(st.totalBaaki);
  const totalEl = document.createElement("span");
  totalEl.className = hasActiveWrite
    ? "ledger-total-figure is-writing-balance"
    : "ledger-total-figure";
  totalEl.dataset.sign = totalMeta.sign;
  totalEl.textContent = totalMeta.amountText;

  totalRight.appendChild(totalEl);
  topBar.append(labelEl, totalRight);

  const doubleRule = document.createElement("span");
  doubleRule.className = hasActiveWrite
    ? "double-underline is-drawing-rule"
    : "double-underline";
  doubleRule.setAttribute("aria-hidden", "true");

  headerBlock.append(topBar, doubleRule);
  root.appendChild(headerBlock);

  const manualDetails = document.createElement("details");
  manualDetails.className = "biz-add-drawer";
  if (manualKhataDraft.open) manualDetails.open = true;
  manualDetails.addEventListener("toggle", () => {
    manualKhataDraft.open = manualDetails.open;
  });
  const manualSummary = document.createElement("summary");
  manualSummary.className = "biz-add-summary";
  manualSummary.textContent = t("khata_record_manually");
  const manualForm = document.createElement("form");
  manualForm.className = "biz-inline-form";

  const custDataList = document.createElement("datalist");
  custDataList.id = "khata-cached-customers";
  (st.customers || []).forEach((c) => {
    const opt = document.createElement("option");
    opt.value = c.display_name;
    custDataList.appendChild(opt);
  });

  const nameInput = document.createElement("input");
  nameInput.type = "text";
  nameInput.className = "biz-input";
  nameInput.maxLength = 60;
  nameInput.required = true;
  nameInput.setAttribute("list", "khata-cached-customers");
  nameInput.placeholder = t("khata_manual_customer_ph");
  nameInput.value = manualKhataDraft.name;
  nameInput.addEventListener("input", () => {
    manualKhataDraft.name = nameInput.value;
  });

  const typeSel = document.createElement("select");
  typeSel.className = "biz-select";
  [
    ["credit", t("udhaar")],
    ["payment", t("jama")],
  ].forEach(([val, lbl]) => {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = lbl;
    typeSel.appendChild(opt);
  });
  typeSel.value = manualKhataDraft.type;
  typeSel.addEventListener("change", () => {
    manualKhataDraft.type = typeSel.value;
  });

  const amtInput = document.createElement("input");
  amtInput.type = "number";
  amtInput.className = "biz-input";
  amtInput.min = "1";
  amtInput.max = "10000000";
  amtInput.required = true;
  amtInput.placeholder = t("khata_manual_amount_ph");
  amtInput.value = manualKhataDraft.amount;
  amtInput.addEventListener("input", () => {
    manualKhataDraft.amount = amtInput.value;
  });

  const saveBtn = document.createElement("button");
  saveBtn.type = "submit";
  saveBtn.className = "biz-primary-btn";
  saveBtn.textContent = t("save");

  manualForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const ok = await createManualEntryAction({
      customer_name: nameInput.value.trim(),
      type: typeSel.value,
      amount: amtInput.value,
    });
    if (ok) {
      manualKhataDraft.name = "";
      manualKhataDraft.amount = "";
      manualKhataDraft.open = false;
      nameInput.value = "";
      amtInput.value = "";
      manualDetails.open = false;
    }
  });
  manualForm.append(custDataList, nameInput, typeSel, amtInput, saveBtn);
  manualDetails.append(manualSummary, manualForm);
  root.appendChild(manualDetails);

  if (!st.customers || st.customers.length === 0) {
    const emptyBox = document.createElement("div");
    emptyBox.className = "ledger-empty-box";

    const emptyMsg = document.createElement("p");
    emptyMsg.className = "ledger-empty-text";
    emptyMsg.textContent = t("empty_ledger");

    const seedBtn = document.createElement("button");
    seedBtn.type = "button";
    seedBtn.className = "sample-khata-btn";
    seedBtn.textContent = t("load_sample_khata");
    seedBtn.addEventListener("click", () => {
      loadSampleKhata();
    });

    emptyBox.append(emptyMsg, seedBtn);
    root.appendChild(emptyBox);
    return;
  }

  const list = document.createElement("ul");
  list.className = animateTurn
    ? "customer-list ledger-view-turn"
    : "customer-list";

  st.customers.forEach((cust) => {
    const isWrittenRow =
      Boolean(writeAnim) && writeAnim.customerId === cust.id;
    const animateRowWrite = isWrittenRow && !isReducedMotion();

    const li = document.createElement("li");
    li.className = isWrittenRow
      ? "customer-row-item is-written-customer"
      : "customer-row-item";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "customer-row-btn";
    btn.addEventListener("click", () => {
      openCustomerLedger(cust.id);
    });

    const nameSpan = document.createElement("span");
    nameSpan.className = "customer-row-name";
    nameSpan.textContent = cust.display_name;

    const rightBox = document.createElement("span");
    rightBox.className = "customer-row-right";

    // Step B (220–620 ms): newly saved amount reveals left-to-right in ink
    if (animateRowWrite) {
      const entryDelta = document.createElement("span");
      entryDelta.className = "write-entry-amount is-writing-amount";
      entryDelta.dataset.type = writeAnim.type;
      const signPrefix = writeAnim.type === "payment" ? "−" : "+";
      const typeWord = t(writeAnim.type === "payment" ? "jama" : "udhaar");
      entryDelta.textContent = `${signPrefix} ${formatRupees(writeAnim.amount)} ${typeWord}`;
      rightBox.appendChild(entryDelta);

      // Step C (620–820 ms): old balance struck with a single thin line
      if (writeAnim.hadPrevCustomer) {
        const oldBal = document.createElement("span");
        oldBal.className = "write-old-balance is-striking";
        oldBal.textContent = formatRupees(Math.abs(writeAnim.prevBalance));
        rightBox.appendChild(oldBal);
      }
    }

    const rowMeta = getBalanceMeta(cust.balance);
    const balSpan = document.createElement("span");
    balSpan.className = animateRowWrite
      ? "customer-row-balance is-writing-balance"
      : "customer-row-balance";
    balSpan.dataset.sign = rowMeta.sign;
    balSpan.textContent = rowMeta.amountText;

    const wordSpan = document.createElement("span");
    wordSpan.className = animateRowWrite
      ? "ledger-balance-word is-writing-balance"
      : "ledger-balance-word";
    wordSpan.textContent = rowMeta.wordText;

    rightBox.append(balSpan, wordSpan);
    btn.append(nameSpan, rightBox);
    li.appendChild(btn);

    if (isWrittenRow) {
      const rowDoubleRule = document.createElement("span");
      rowDoubleRule.className = animateRowWrite
        ? "double-underline is-drawing-rule"
        : "double-underline";
      rowDoubleRule.setAttribute("aria-hidden", "true");
      li.appendChild(rowDoubleRule);
    }

    list.appendChild(li);
  });

  root.appendChild(list);
}

function computeLedgerSignature(st, writeId) {
  const custSig = (st.customers || [])
    .map((c) => `${c.id}:${c.display_name}:${c.balance}`)
    .join("|");
  const detail = st.activeCustomerLedger;
  const detailSig =
    st.activeCustomerId !== null && detail
      ? `${detail.id}:${detail.balance}:${(detail.entries || []).length}:${(detail.history_entries || []).length}:${detail.entries?.at(-1)?.id ?? 0}`
      : "list";
  return `${st.language}::${Boolean(st.securitySummary?.is_owner)}::${st.totalBaaki}::${custSig}::${detailSig}::${writeId || ""}`;
}

export function initLedger() {
  const root = document.getElementById("ledger-root");
  if (!root) {
    return;
  }

  let balanceSnapshot = new Map();
  let snapshotTotalBaaki = 0;
  let pendingWrite = null;
  let activeWrite = null;
  let lastSig = "";
  let lastViewMode = "list";

  subscribe((st) => {
    // Capture pre-save snapshot right as SAVING starts for an entry parchi
    if (st.phase === STATES.SAVING && st.parchi?.kind === "entry") {
      if (
        !pendingWrite ||
        pendingWrite.clientRequestId !== st.parchi.client_request_id
      ) {
        pendingWrite = {
          clientRequestId: st.parchi.client_request_id,
          resolvedCustomerId: st.parchi.resolvedCustomerId,
          name: st.parchi.name || "",
          spokenName: st.parchi.spokenName || "",
          type: st.parchi.type,
          amount: st.parchi.amount,
          prevBalances: new Map(balanceSnapshot),
          prevTotalBaaki: snapshotTotalBaaki,
          startedAt: performance.now(),
        };
      }
    }

    // Consume pendingWrite when SAVED arrives with refreshed customer balances
    if (st.phase === STATES.SAVED && pendingWrite) {
      const pw = pendingWrite;
      pendingWrite = null;

      let targetId = pw.resolvedCustomerId;
      if (targetId == null) {
        const lowerName = pw.name.toLowerCase();
        const lowerSpoken = pw.spokenName.toLowerCase();
        const newlyAdded =
          (st.customers || []).find((c) => !pw.prevBalances.has(c.id)) ||
          (st.customers || []).find(
            (c) =>
              c.display_name.toLowerCase() === lowerName ||
              c.display_name.toLowerCase() === lowerSpoken
          );
        targetId = newlyAdded?.id ?? null;
      }

      if (targetId != null) {
        activeWrite = {
          writeId: pw.clientRequestId,
          customerId: targetId,
          type: pw.type,
          amount: pw.amount,
          hadPrevCustomer: pw.prevBalances.has(targetId),
          prevBalance: pw.prevBalances.get(targetId) ?? 0,
          prevTotalBaaki: pw.prevTotalBaaki,
          startedAt: pw.startedAt,
        };
      }
    }

    // Expire activeWrite once its choreography window has passed so later tab/lang changes render cleanly
    if (activeWrite && performance.now() - activeWrite.startedAt > 1800) {
      activeWrite = null;
    }

    // Keep baseline balance snapshot updated outside SAVING
    if (st.phase !== STATES.SAVING) {
      balanceSnapshot = new Map(
        (st.customers || []).map((c) => [c.id, c.balance])
      );
      snapshotTotalBaaki = st.totalBaaki || 0;
    }

    const nextViewMode =
      st.activeCustomerId !== null && st.activeCustomerLedger
        ? `detail:${st.activeCustomerId}`
        : "list";
    const nextSig = computeLedgerSignature(st, activeWrite?.writeId);
    if (nextSig === lastSig) {
      return;
    }

    const animateTurn = lastSig !== "" && nextViewMode !== lastViewMode;
    lastSig = nextSig;
    lastViewMode = nextViewMode;

    root.replaceChildren();
    if (st.activeCustomerId !== null && st.activeCustomerLedger) {
      renderCustomerDetail(
        root,
        st.activeCustomerLedger,
        activeWrite,
        animateTurn,
        st
      );
    } else {
      renderCustomerList(root, st, activeWrite, animateTurn);
    }
  });
}
