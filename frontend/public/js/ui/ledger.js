/**
 * Ledger page UI module (js/ui/ledger.js).
 * Renders customer list, total baaki, customer detail table, and sample khata button
 * using textContent only.
 */

import { formatRupees, formatShortDate } from "../format.js";
import { t } from "../i18n.js";
import {
  loadSampleKhata,
  openCustomerLedger,
  subscribe,
} from "../state.js";

function renderCustomerDetail(root, detail) {
  const topBar = document.createElement("div");
  topBar.className = "ledger-top-bar";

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

  const balEl = document.createElement("span");
  balEl.className = "ledger-total-figure";
  balEl.textContent = `${t("baaki")} ${formatRupees(detail.balance)}`;

  topBar.append(backBtn, titleEl, balEl);
  root.appendChild(topBar);

  const table = document.createElement("table");
  table.className = "ledger-table";

  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const [key, isNum] of [
    ["col_date", false],
    ["col_details", false],
    ["col_udhaar", true],
    ["col_jama", true],
    ["col_baaki", true],
  ]) {
    const th = document.createElement("th");
    if (isNum) {
      th.className = "num-col";
    }
    th.textContent = t(key);
    headRow.appendChild(th);
  }
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  let totalUdhaar = 0;
  let totalJama = 0;

  (detail.entries || []).forEach((entry) => {
    const tr = document.createElement("tr");

    const tdDate = document.createElement("td");
    tdDate.textContent = formatShortDate(entry.created_at);

    const tdDetails = document.createElement("td");
    tdDetails.textContent = entry.spoken_text || "";

    const tdUdhaar = document.createElement("td");
    tdUdhaar.className = "num-col col-udhaar";
    if (entry.type === "credit") {
      totalUdhaar += entry.amount;
      tdUdhaar.textContent = formatRupees(entry.amount);
    }

    const tdJama = document.createElement("td");
    tdJama.className = "num-col col-jama";
    if (entry.type === "payment") {
      totalJama += entry.amount;
      tdJama.textContent = formatRupees(entry.amount);
    }

    const tdBaaki = document.createElement("td");
    tdBaaki.className = "num-col";
    tdBaaki.textContent = formatRupees(entry.running_balance);

    tr.append(tdDate, tdDetails, tdUdhaar, tdJama, tdBaaki);
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);

  const tfoot = document.createElement("tfoot");
  const footRow = document.createElement("tr");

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
  tdTotalBaaki.textContent = formatRupees(detail.balance);

  footRow.append(
    tdEmpty,
    tdTotalLabel,
    tdTotalUdhaar,
    tdTotalJama,
    tdTotalBaaki
  );
  tfoot.appendChild(footRow);
  table.appendChild(tfoot);

  root.appendChild(table);
}

function renderCustomerList(root, st) {
  const topBar = document.createElement("div");
  topBar.className = "ledger-top-bar";

  const labelEl = document.createElement("h2");
  labelEl.className = "ledger-total-label";
  labelEl.textContent = t("total_baaki");

  const totalEl = document.createElement("span");
  totalEl.className = "ledger-total-figure";
  totalEl.textContent = formatRupees(st.totalBaaki);

  topBar.append(labelEl, totalEl);
  root.appendChild(topBar);

  if (!st.customers || st.customers.length === 0) {
    const emptyBox = document.createElement("div");
    emptyBox.className = "ledger-empty-box";

    const emptyMsg = document.createElement("p");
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
  list.className = "customer-list";

  st.customers.forEach((cust) => {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "customer-row-btn";
    btn.addEventListener("click", () => {
      openCustomerLedger(cust.id);
    });

    const nameSpan = document.createElement("span");
    nameSpan.className = "customer-row-name";
    nameSpan.textContent = cust.display_name;

    const balSpan = document.createElement("span");
    balSpan.className = "customer-row-balance";
    if (cust.balance > 0) {
      balSpan.dataset.sign = "positive";
      balSpan.textContent = formatRupees(cust.balance);
    } else if (cust.balance < 0) {
      balSpan.dataset.sign = "negative";
      balSpan.textContent = `${formatRupees(Math.abs(cust.balance))} (${t("jama")})`;
    } else {
      balSpan.dataset.sign = "zero";
      balSpan.textContent = `${formatRupees(0)} (${t("clear_word")})`;
    }

    btn.append(nameSpan, balSpan);
    li.appendChild(btn);
    list.appendChild(li);
  });

  root.appendChild(list);
}

export function initLedger() {
  const root = document.getElementById("ledger-root");
  if (!root) {
    return;
  }

  subscribe((st) => {
    root.replaceChildren();
    if (st.activeCustomerId !== null && st.activeCustomerLedger) {
      renderCustomerDetail(root, st.activeCustomerLedger);
    } else {
      renderCustomerList(root, st);
    }
  });
}
