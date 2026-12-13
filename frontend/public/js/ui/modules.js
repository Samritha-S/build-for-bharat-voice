/**
 * Business Intelligence UI views (js/ui/modules.js):
 * - Home / Business Overview (Compact 2x2 Summary + "Needs Your Attention" Ledger List)
 * - Promise Ledger (Filters, Collapsible Add Drawer, Commitment Register, History + Fulfilment)
 * - Lost Sale Ledger (Period Filters, Insights, Collapsible Add Drawer, Stacked Product Register)
 * - Aaya Kya? (Collapsible Verify Drawer, Delivery Register, Stacked Item Comparison + Promise Link)
 *
 * Strictly uses document.createElement and textContent (no innerHTML, no inline styles).
 * Fully localised in English, Hindi, and Tamil via t() while preserving user-entered data & unsaved drafts.
 */

import {
  formatCommitmentSummary,
  formatIsoDate,
  formatNumber,
  formatQuantity,
  formatRupees,
  formatShortDate,
  localizeDueCondition,
  localizeUnit,
} from "../format.js";
import { t } from "../i18n.js";
import {
  approveDeliveryAction,
  createCommitmentsFromDeliveryAction,
  createManualDeliveryAction,
  createManualLostSaleAction,
  createManualPromiseAction,
  fulfilPromiseAction,
  loadSampleKhata,
  openDeliveryDetail,
  openPromiseDetail,
  setActiveSection,
  setInventoryFilter,
  setLostSalesPeriod,
  setPromiseFilter,
  subscribe,
  updateLostSaleReasonAction,
} from "../state.js";
import { renderSecuritySection } from "./security.js";

const manualDrafts = {
  promises: { open: false, party: "", description: "", due: "" },
  lost_sales: { open: false, product: "", customers: "1", reason: "out_of_stock" },
  deliveries: { open: false, supplier: "", product: "", expected: "", received: "", damaged: "0" },
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function makeCollapsibleForm(summaryLabel, formEl, draftBucket) {
  const details = el("details", "biz-add-drawer");
  if (draftBucket.open) {
    details.open = true;
  }
  details.addEventListener("toggle", () => {
    draftBucket.open = details.open;
  });
  const summary = el("summary", "biz-add-summary", summaryLabel);
  details.append(summary, formEl);
  return details;
}

function translateStatus(status) {
  const map = {
    pending: "status_pending",
    partially_fulfilled: "status_partially_fulfilled",
    fulfilled: "status_fulfilled",
    overdue: "status_overdue",
    cancelled: "status_cancelled",
    disputed: "status_disputed",
  };
  return map[status] ? t(map[status]) : String(status || "").replace(/_/g, " ");
}

function translateCategory(category) {
  const map = {
    product_delivery: "cat_product_delivery",
    damaged_replacement: "cat_damaged_replacement",
    missing_replacement: "cat_missing_replacement",
    monetary_adjustment: "cat_monetary_adjustment",
    refund: "cat_refund",
    outstanding_payment: "cat_outstanding_payment",
    customer_repayment: "cat_customer_repayment",
    product_return: "cat_product_return",
    other: "cat_other",
  };
  return map[category] ? t(map[category]) : String(category || "").replace(/_/g, " ");
}

function translateEventType(eventType) {
  const map = {
    created: "event_created",
    partial_fulfilment: "event_partial_fulfilment",
    fulfilled: "event_fulfilled",
    status_change: "event_status_change",
    disputed: "event_disputed",
    cancelled: "event_cancelled",
  };
  return map[eventType] ? t(map[eventType]) : String(eventType || "").replace(/_/g, " ");
}

function translateReason(reason) {
  const map = {
    out_of_stock: "reason_out_of_stock",
    not_stocked: "reason_not_stocked",
    brand_unavailable: "reason_brand_unavailable",
    quantity_unavailable: "reason_quantity_unavailable",
    supplier_unavailable: "reason_supplier_unavailable",
    price_rejection: "reason_price_rejection",
    other: "reason_other",
  };
  return map[reason] ? t(map[reason]) : String(reason || "").replace(/_/g, " ");
}

function formatAttentionItem(item) {
  if (item.kind === "overdue_promise") {
    return {
      title: item.party_name
        ? t("attention_overdue_title", { party: item.party_name })
        : item.title,
      subtitle: formatCommitmentSummary(item) || item.description || item.subtitle || "",
      badge: t("badge_overdue"),
    };
  }
  if (item.kind === "delivery_discrepancy") {
    const parts = [];
    if (item.missing_count > 0) {
      parts.push(t("count_missing", { count: formatNumber(item.missing_count) }));
    }
    if (item.damaged_count > 0) {
      parts.push(t("count_damaged", { count: formatNumber(item.damaged_count) }));
    }
    return {
      title: item.supplier_name
        ? t("attention_delivery_title", { supplier: item.supplier_name })
        : item.title,
      subtitle: item.delivery_date
        ? t("attention_delivery_sub", {
            date: formatIsoDate(item.delivery_date),
            issues: parts.join(", ") || t("attention_delivery_discrepancy"),
          })
        : item.subtitle,
      badge: t("badge_verify"),
    };
  }
  if (item.kind === "repeated_missed_demand") {
    return {
      title: item.product_name
        ? t("attention_demand_title", { product: item.product_name })
        : item.title,
      subtitle:
        item.customers != null
          ? t("attention_demand_sub", {
              customers: formatNumber(item.customers),
              reason: translateReason(item.main_reason || "other"),
            })
          : item.subtitle,
      badge: t("badge_stock"),
    };
  }
  return {
    title: item.title || "",
    subtitle: item.subtitle || "",
    badge: item.badge || "",
  };
}

function formatInsightMessage(ins) {
  if (ins.type === "consider_stocking" && ins.product_name && ins.customers != null) {
    return t("insight_consider_stocking", {
      customers: formatNumber(ins.customers),
      product: ins.product_name,
    });
  }
  if (ins.type === "restock_alert" && ins.product_name && ins.customers != null) {
    return t("insight_restock_alert", {
      product: ins.product_name,
      requests: formatNumber(ins.requests ?? ins.customers),
      customers: formatNumber(ins.customers),
    });
  }
  return ins.message || "";
}

function renderOverview(root, st) {
  const wrap = el("div", "biz-section");
  const header = el("div", "biz-header-row");
  header.appendChild(el("h2", "ledger-total-label", t("overview_title")));

  const seedBtn = el("button", "biz-action-btn", t("load_sample_data"));
  seedBtn.type = "button";
  seedBtn.addEventListener("click", () => loadSampleKhata());
  header.appendChild(seedBtn);
  wrap.appendChild(header);

  const ov = st.overviewData;
  if (!ov) {
    wrap.appendChild(el("p", "biz-empty", t("loading_overview")));
    root.replaceChildren(wrap);
    return;
  }

  const grid = el("div", "biz-cards-grid");

  const makeCard = (title, primary, secondary, targetSection) => {
    const card = el("button", "biz-summary-card");
    card.type = "button";
    card.addEventListener("click", () => setActiveSection(targetSection));
    card.appendChild(el("span", "biz-card-kicker", title));
    card.appendChild(el("strong", "biz-card-value", primary));
    card.appendChild(el("span", "biz-card-sub", secondary));
    return card;
  };

  grid.appendChild(
    makeCard(
      t("card_pending_promises"),
      t("metric_open", { count: formatNumber(ov.promises?.open_count ?? 0) }),
      t("metric_overdue", { count: formatNumber(ov.promises?.overdue_count ?? 0) }),
      "promises"
    )
  );
  grid.appendChild(
    makeCard(
      t("card_missed_demand"),
      t("metric_week_requests", { count: formatNumber(ov.lost_sales?.week_requests ?? 0) }),
      ov.lost_sales?.top_product
        ? t("metric_top_product", { product: ov.lost_sales.top_product })
        : t("metric_no_missed_sales"),
      "lost_sales"
    )
  );
  grid.appendChild(
    makeCard(
      t("card_delivery_issues"),
      t("metric_open", { count: formatNumber(ov.deliveries?.discrepancy_count ?? 0) }),
      t("metric_audits", { count: formatNumber(ov.deliveries?.recent_count ?? 0) }),
      "deliveries"
    )
  );
  grid.appendChild(
    makeCard(
      t("card_khata_baaki"),
      formatRupees(ov.khata?.total_baaki ?? 0),
      t("metric_customers", { count: formatNumber(ov.khata?.customer_count ?? 0) }),
      "khata"
    )
  );
  wrap.appendChild(grid);

  const attSection = el("div", "biz-block");
  attSection.appendChild(el("h3", "biz-subheading", t("needs_attention_heading")));

  const attItems = ov.attention || [];
  if (attItems.length === 0) {
    attSection.appendChild(el("p", "biz-empty", t("attention_all_clear")));
  } else {
    const list = el("div", "biz-list");
    attItems.forEach((item) => {
      const display = formatAttentionItem(item);
      const row = el("button", "biz-list-row");
      row.type = "button";
      row.addEventListener("click", () => {
        if (item.module === "promises") openPromiseDetail(item.id);
        else if (item.module === "deliveries") openDeliveryDetail(item.id);
        else setActiveSection(item.module);
      });
      const left = el("div", "biz-row-main");
      left.appendChild(el("strong", "biz-row-title", display.title));
      left.appendChild(el("span", "biz-row-sub", display.subtitle));
      const badge = el("span", "biz-badge biz-badge--overdue", display.badge);
      row.append(left, badge);
      list.appendChild(row);
    });
    attSection.appendChild(list);
  }

  wrap.appendChild(attSection);
  root.replaceChildren(wrap);
}

function renderPromises(root, st) {
  const wrap = el("div", "biz-section");

  if (st.activePromiseDetail) {
    const c = st.activePromiseDetail;
    const topBar = el("div", "biz-header-row");
    const backBtn = el("button", "back-customers-btn", t("all_promises_btn"));
    backBtn.type = "button";
    backBtn.addEventListener("click", () => openPromiseDetail(null));
    topBar.append(backBtn, el("h2", "ledger-total-label", c.party_name));
    wrap.appendChild(topBar);

    const card = el("div", "biz-detail-card");
    const localizedDesc = formatCommitmentSummary(c);
    card.appendChild(el("p", "biz-detail-desc", localizedDesc));
    if (c.approval_status === "pending_owner_approval") {
      card.appendChild(el("span", "biz-badge biz-badge--pending", t("badge_pending_approval")));
    }
    const metaParts = [
      t("detail_status", { status: translateStatus(c.status) }),
      t("detail_category", { category: translateCategory(c.commitment_type) }),
    ];
    if (c.quantity != null) {
      metaParts.push(
        t("detail_fulfilled_qty", {
          fulfilled: formatQuantity(c.fulfilled_quantity),
          total: formatQuantity(c.quantity),
          unit: localizeUnit(c.unit),
          remaining: formatQuantity(c.remaining_quantity),
        })
      );
    }
    if (c.amount != null) {
      metaParts.push(
        t("detail_amount", {
          fulfilled: formatRupees(c.fulfilled_amount),
          total: formatRupees(c.amount),
        })
      );
    }
    if (c.due_condition) {
      metaParts.push(t("detail_expected", { condition: localizeDueCondition(c.due_condition) }));
    }
    if (c.due_date) {
      metaParts.push(t("detail_due_date", { date: formatIsoDate(c.due_date) }));
    }
    if (c.original_transcript) {
      metaParts.push(t("detail_spoken", { transcript: c.original_transcript }));
    }
    metaParts.forEach((m) => card.appendChild(el("p", "biz-meta-line", m)));

    if (c.status !== "fulfilled" && c.status !== "cancelled") {
      const actions = el("div", "biz-inline-actions");
      const fulfilBtn = el("button", "biz-primary-btn", t("btn_mark_fulfilled"));
      fulfilBtn.type = "button";
      fulfilBtn.addEventListener("click", () =>
        fulfilPromiseAction(c.id, {
          mark_fulfilled: true,
          note: t("note_marked_fulfilled"),
        })
      );
      actions.appendChild(fulfilBtn);

      if (c.quantity != null && c.remaining_quantity > 1) {
        const partBtn = el("button", "biz-action-btn", t("btn_plus_one_received"));
        partBtn.type = "button";
        partBtn.addEventListener("click", () =>
          fulfilPromiseAction(c.id, {
            fulfilled_quantity_delta: 1,
            note: t("note_partial_plus_one"),
          })
        );
        actions.appendChild(partBtn);
      }

      const disputeBtn = el("button", "biz-action-btn", t("btn_dispute"));
      disputeBtn.type = "button";
      disputeBtn.addEventListener("click", () =>
        fulfilPromiseAction(c.id, {
          new_status: "disputed",
          note: t("note_marked_disputed"),
        })
      );
      actions.appendChild(disputeBtn);
      card.appendChild(actions);
    }
    wrap.appendChild(card);

    const histBlock = el("div", "biz-block");
    histBlock.appendChild(el("h3", "biz-subheading", t("fulfilment_history_heading")));
    (c.events || []).forEach((ev) => {
      const row = el("div", "biz-history-row");
      const evLabel = translateEventType(ev.event_type);
      const statusLabel = translateStatus(ev.new_status);
      const displayNote =
        ev.event_type === "created" && ev.note === c.description
          ? localizedDesc
          : ev.note;
      row.appendChild(
        el(
          "span",
          "biz-history-text",
          `${evLabel} → ${statusLabel}${displayNote ? `: ${displayNote}` : ""}`
        )
      );
      row.appendChild(el("span", "biz-history-date", formatShortDate(ev.created_at)));
      histBlock.appendChild(row);
    });
    wrap.appendChild(histBlock);
    root.replaceChildren(wrap);
    return;
  }

  const header = el("div", "biz-header-row");
  header.appendChild(el("h2", "ledger-total-label", t("promises_title")));
  wrap.appendChild(header);

  const filters = el("div", "biz-filter-bar");
  [
    ["open", t("filter_open")],
    ["overdue", t("filter_overdue")],
    ["partially_fulfilled", t("filter_partial")],
    ["fulfilled", t("filter_completed")],
    ["all", t("filter_all")],
  ].forEach(([val, label]) => {
    const btn = el(
      "button",
      st.promiseFilter === val ? "biz-filter-btn is-active" : "biz-filter-btn",
      label
    );
    btn.type = "button";
    btn.addEventListener("click", () => setPromiseFilter(val));
    filters.appendChild(btn);
  });
  wrap.appendChild(filters);

  const draft = manualDrafts.promises;
  const form = el("form", "biz-quick-form");
  const partyIn = el("input", "biz-input");
  partyIn.placeholder = t("placeholder_party");
  partyIn.setAttribute("aria-label", t("placeholder_party"));
  partyIn.required = true;
  partyIn.value = draft.party;
  partyIn.addEventListener("input", () => {
    draft.party = partyIn.value;
  });

  const descIn = el("input", "biz-input");
  descIn.placeholder = t("placeholder_what_promised");
  descIn.setAttribute("aria-label", t("placeholder_what_promised"));
  descIn.required = true;
  descIn.value = draft.description;
  descIn.addEventListener("input", () => {
    draft.description = descIn.value;
  });

  const dueIn = el("input", "biz-input");
  dueIn.placeholder = t("placeholder_when_due");
  dueIn.setAttribute("aria-label", t("placeholder_when_due"));
  dueIn.value = draft.due;
  dueIn.addEventListener("input", () => {
    draft.due = dueIn.value;
  });

  const addBtn = el("button", "biz-primary-btn", t("btn_save_promise"));
  addBtn.type = "submit";
  form.append(partyIn, descIn, dueIn, addBtn);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!partyIn.value.trim() || !descIn.value.trim()) return;
    await createManualPromiseAction({
      party_name: partyIn.value.trim(),
      description: descIn.value.trim(),
      due_condition: dueIn.value.trim() || null,
    });
    draft.party = "";
    draft.description = "";
    draft.due = "";
    form.reset();
  });
  wrap.appendChild(makeCollapsibleForm(t("manual_promise_toggle"), form, draft));

  const items = st.promisesData?.commitments || [];
  if (items.length === 0) {
    wrap.appendChild(el("p", "biz-empty", t("promises_empty")));
  } else {
    const list = el("div", "biz-list");
    items.forEach((c) => {
      const row = el("button", "biz-list-row");
      row.type = "button";
      row.addEventListener("click", () => openPromiseDetail(c.id));
      const left = el("div", "biz-row-main");
      left.appendChild(el("strong", "biz-row-title", c.party_name));
      left.appendChild(el("span", "biz-row-sub", formatCommitmentSummary(c)));

      const metaParts = [];
      if (c.quantity != null) {
        metaParts.push(
          `${formatQuantity(c.fulfilled_quantity)}/${formatQuantity(c.quantity)} ${localizeUnit(c.unit)}`.trim()
        );
      } else if (c.amount != null) {
        metaParts.push(`${formatRupees(c.fulfilled_amount)}/${formatRupees(c.amount)}`);
      }
      if (c.due_condition) metaParts.push(localizeDueCondition(c.due_condition));
      else if (c.due_date) metaParts.push(t("due_prefix", { date: formatIsoDate(c.due_date) }));
      if (metaParts.length > 0) {
        left.appendChild(el("span", "biz-row-meta", metaParts.join(" · ")));
      }

      const badge = el("span", `biz-badge biz-badge--${c.status}`, translateStatus(c.status));
      row.append(left, badge);
      list.appendChild(row);
    });
    wrap.appendChild(list);
  }

  root.replaceChildren(wrap);
}

function renderLostSales(root, st) {
  const wrap = el("div", "biz-section");
  const header = el("div", "biz-header-row");
  header.appendChild(el("h2", "ledger-total-label", t("lost_sales_title")));
  wrap.appendChild(header);

  const filters = el("div", "biz-filter-bar");
  [
    ["today", t("period_today")],
    ["7d", t("period_7d")],
    ["30d", t("period_30d")],
    ["all", t("period_all")],
  ].forEach(([val, label]) => {
    const btn = el(
      "button",
      st.lostSalesPeriod === val ? "biz-filter-btn is-active" : "biz-filter-btn",
      label
    );
    btn.type = "button";
    btn.addEventListener("click", () => setLostSalesPeriod(val));
    filters.appendChild(btn);
  });
  wrap.appendChild(filters);

  const data = st.lostSalesData || {};
  const summaryLine = el(
    "p",
    "biz-meta-line",
    t("lost_sales_summary", {
      customers: formatNumber(data.total_customers ?? 0),
      events: formatNumber(data.total_events ?? 0),
    })
  );
  wrap.appendChild(summaryLine);

  const draft = manualDrafts.lost_sales;
  const form = el("form", "biz-quick-form");
  const prodIn = el("input", "biz-input");
  prodIn.placeholder = t("placeholder_product");
  prodIn.setAttribute("aria-label", t("placeholder_product"));
  prodIn.required = true;
  prodIn.value = draft.product;
  prodIn.addEventListener("input", () => {
    draft.product = prodIn.value;
  });

  const custIn = el("input", "biz-input biz-input--sm");
  custIn.type = "number";
  custIn.min = "1";
  custIn.placeholder = t("placeholder_customers");
  custIn.setAttribute("aria-label", t("placeholder_customers"));
  custIn.value = draft.customers;
  custIn.addEventListener("input", () => {
    draft.customers = custIn.value;
  });

  const reasonSel = el("select", "biz-input");
  reasonSel.setAttribute("aria-label", t("field_reason"));
  [
    ["out_of_stock", t("reason_out_of_stock")],
    ["not_stocked", t("reason_not_stocked")],
    ["brand_unavailable", t("reason_brand_unavailable")],
    ["quantity_unavailable", t("reason_quantity_unavailable")],
    ["price_rejection", t("reason_price_rejection")],
  ].forEach(([val, label]) => {
    const opt = el("option", "", label);
    opt.value = val;
    if (val === draft.reason) opt.selected = true;
    reasonSel.appendChild(opt);
  });
  reasonSel.addEventListener("change", () => {
    draft.reason = reasonSel.value;
  });

  const addBtn = el("button", "biz-primary-btn", t("btn_log_missed_sale"));
  addBtn.type = "submit";
  form.append(prodIn, custIn, reasonSel, addBtn);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!prodIn.value.trim()) return;
    await createManualLostSaleAction({
      product_name: prodIn.value.trim(),
      customer_count: parseInt(custIn.value || "1", 10),
      reason: reasonSel.value,
    });
    draft.product = "";
    draft.customers = "1";
    draft.reason = "out_of_stock";
    form.reset();
    custIn.value = "1";
  });
  wrap.appendChild(makeCollapsibleForm(t("manual_lost_sale_toggle"), form, draft));

  const insights = data.insights || [];
  if (insights.length > 0) {
    const insBox = el("div", "biz-insights-box");
    insBox.appendChild(el("h3", "biz-subheading", t("insights_heading")));
    insights.forEach((ins) => {
      insBox.appendChild(el("p", "biz-insight-line", formatInsightMessage(ins)));
    });
    wrap.appendChild(insBox);
  }

  const prods = data.products || [];
  if (prods.length === 0) {
    wrap.appendChild(el("p", "biz-empty", t("lost_sales_empty")));
  } else {
    const regList = el("div", "biz-register-list");
    prods.forEach((p) => {
      const row = el("div", "biz-register-row");
      const left = el("div", "biz-row-main");
      left.appendChild(el("strong", "biz-row-title", p.product_name));
      left.appendChild(
        el(
          "span",
          "biz-row-sub",
          t("label_reason_prefix", { reason: translateReason(p.main_reason) })
        )
      );
      const right = el("div", "biz-row-metrics");
      right.appendChild(
        el("strong", "", t("count_customers", { count: formatNumber(p.customers) }))
      );
      right.appendChild(
        el("span", "biz-row-sub", t("count_requests", { count: formatNumber(p.requests) }))
      );
      row.append(left, right);
      regList.appendChild(row);
    });
    wrap.appendChild(regList);
  }

  const events = data.events || [];
  if (events.length > 0) {
    const evBlock = el("div", "biz-block");
    evBlock.appendChild(el("h3", "biz-subheading", t("recent_requests_heading")));
    events.slice(0, 6).forEach((ev) => {
      const row = el("div", "biz-event-row");
      row.appendChild(
        el(
          "span",
          "",
          t("recent_request_item", {
            product: ev.product_name,
            customers: formatNumber(ev.customer_count || 1),
          })
        )
      );
      const sel = el("select", "biz-inline-select");
      sel.setAttribute("aria-label", t("field_reason"));
      [
        ["out_of_stock", t("reason_out_of_stock")],
        ["not_stocked", t("reason_not_stocked")],
        ["brand_unavailable", t("reason_brand_unavailable")],
        ["quantity_unavailable", t("reason_quantity_unavailable")],
        ["supplier_unavailable", t("reason_supplier_unavailable")],
        ["price_rejection", t("reason_price_rejection")],
        ["other", t("reason_other")],
      ].forEach(([val, lbl]) => {
        const opt = el("option", "", lbl);
        opt.value = val;
        if (val === ev.reason) opt.selected = true;
        sel.appendChild(opt);
      });
      sel.addEventListener("change", () =>
        updateLostSaleReasonAction(ev.id, sel.value)
      );
      row.appendChild(sel);
      evBlock.appendChild(row);
    });
    wrap.appendChild(evBlock);
  }

  root.replaceChildren(wrap);
}

function renderDeliveries(root, st) {
  const wrap = el("div", "biz-section");

  if (st.activeDeliveryDetail) {
    const d = st.activeDeliveryDetail;
    const topBar = el("div", "biz-header-row");
    const backBtn = el("button", "back-customers-btn", t("all_deliveries_btn"));
    backBtn.type = "button";
    backBtn.addEventListener("click", () => openDeliveryDetail(null));
    topBar.append(
      backBtn,
      el("h2", "ledger-total-label", `${d.supplier_name} · ${formatIsoDate(d.delivery_date)}`)
    );
    wrap.appendChild(topBar);

    const itemsList = el("div", "biz-register-list");
    (d.items || []).forEach((it) => {
      const card = el("div", "biz-audit-item-card");
      card.appendChild(el("strong", "biz-row-title", it.product_name));
      const stats = el("div", "biz-audit-item-stats");
      stats.appendChild(el("span", "", t("stat_expected", { count: formatQuantity(it.expected_quantity) })));
      stats.appendChild(el("span", "", t("stat_received", { count: formatQuantity(it.received_quantity) })));
      if (it.missing_quantity > 0) {
        stats.appendChild(
          el("span", "biz-issue-tag", t("stat_missing", { count: formatQuantity(it.missing_quantity) }))
        );
      }
      if (it.damaged_quantity > 0) {
        stats.appendChild(
          el("span", "biz-issue-tag", t("stat_damaged", { count: formatQuantity(it.damaged_quantity) }))
        );
      }
      if (it.excess_quantity > 0) {
        stats.appendChild(
          el("span", "biz-issue-tag", t("stat_excess", { count: formatQuantity(it.excess_quantity) }))
        );
      }
      if (
        it.missing_quantity === 0 &&
        it.damaged_quantity === 0 &&
        it.excess_quantity === 0
      ) {
        stats.appendChild(el("span", "biz-ok-tag", t("stat_verified_ok")));
      }
      card.appendChild(stats);
      itemsList.appendChild(card);
    });
    wrap.appendChild(itemsList);

    if (d.approval_status === "pending_owner_approval") {
      const pendingBar = el("div", "biz-inline-actions");
      pendingBar.appendChild(el("span", "biz-badge biz-badge--pending", t("badge_pending_approval")));
      if (st.securitySummary?.is_owner) {
        const approveBtn = el("button", "biz-primary-btn", t("btn_approve_discrepancy"));
        approveBtn.type = "button";
        approveBtn.addEventListener("click", () => approveDeliveryAction(d.id));
        pendingBar.appendChild(approveBtn);
      }
      wrap.appendChild(pendingBar);
    }

    if (d.has_discrepancy && (!d.linked_commitments || d.linked_commitments.length === 0)) {
      const offerBtn = el(
        "button",
        "biz-primary-btn",
        t("btn_add_discrepancies_promises")
      );
      offerBtn.type = "button";
      offerBtn.addEventListener("click", async () => {
        await createCommitmentsFromDeliveryAction(d.id);
        await openDeliveryDetail(d.id);
      });
      wrap.appendChild(offerBtn);
    }

    if (d.linked_commitments && d.linked_commitments.length > 0) {
      const linkBox = el("div", "biz-block");
      linkBox.appendChild(el("h3", "biz-subheading", t("linked_promises_heading")));
      d.linked_commitments.forEach((c) => {
        const btn = el(
          "button",
          "biz-list-row",
          `${formatCommitmentSummary(c)} (${translateStatus(c.status)})`
        );
        btn.type = "button";
        btn.addEventListener("click", () => openPromiseDetail(c.id));
        linkBox.appendChild(btn);
      });
      wrap.appendChild(linkBox);
    }

    root.replaceChildren(wrap);
    return;
  }

  const header = el("div", "biz-header-row");
  header.appendChild(el("h2", "ledger-total-label", t("deliveries_title")));
  wrap.appendChild(header);

  const draft = manualDrafts.deliveries;
  const form = el("form", "biz-quick-form");
  const supIn = el("input", "biz-input");
  supIn.placeholder = t("placeholder_supplier");
  supIn.setAttribute("aria-label", t("placeholder_supplier"));
  supIn.required = true;
  supIn.value = draft.supplier;
  supIn.addEventListener("input", () => {
    draft.supplier = supIn.value;
  });

  const prodIn = el("input", "biz-input");
  prodIn.placeholder = t("placeholder_delivery_product");
  prodIn.setAttribute("aria-label", t("placeholder_delivery_product"));
  prodIn.required = true;
  prodIn.value = draft.product;
  prodIn.addEventListener("input", () => {
    draft.product = prodIn.value;
  });

  const expIn = el("input", "biz-input biz-input--sm");
  expIn.type = "number";
  expIn.min = "0";
  expIn.placeholder = t("placeholder_expected");
  expIn.setAttribute("aria-label", t("placeholder_expected"));
  expIn.required = true;
  expIn.value = draft.expected;
  expIn.addEventListener("input", () => {
    draft.expected = expIn.value;
  });

  const recIn = el("input", "biz-input biz-input--sm");
  recIn.type = "number";
  recIn.min = "0";
  recIn.placeholder = t("placeholder_received");
  recIn.setAttribute("aria-label", t("placeholder_received"));
  recIn.required = true;
  recIn.value = draft.received;
  recIn.addEventListener("input", () => {
    draft.received = recIn.value;
  });

  const dmgIn = el("input", "biz-input biz-input--sm");
  dmgIn.type = "number";
  dmgIn.min = "0";
  dmgIn.placeholder = t("placeholder_damaged");
  dmgIn.setAttribute("aria-label", t("placeholder_damaged"));
  dmgIn.value = draft.damaged;
  dmgIn.addEventListener("input", () => {
    draft.damaged = dmgIn.value;
  });

  const saveBtn = el("button", "biz-primary-btn", t("btn_verify_delivery"));
  saveBtn.type = "submit";
  form.append(supIn, prodIn, expIn, recIn, dmgIn, saveBtn);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!supIn.value.trim() || !prodIn.value.trim()) return;
    const saved = await createManualDeliveryAction({
      supplier_name: supIn.value.trim(),
      items: [
        {
          product_name: prodIn.value.trim(),
          expected_quantity: Number(expIn.value || 0),
          received_quantity: Number(recIn.value || 0),
          damaged_quantity: Number(dmgIn.value || 0),
        },
      ],
    });
    if (saved) openDeliveryDetail(saved.id);
    draft.supplier = "";
    draft.product = "";
    draft.expected = "";
    draft.received = "";
    draft.damaged = "0";
    form.reset();
    dmgIn.value = "0";
  });
  wrap.appendChild(makeCollapsibleForm(t("manual_delivery_toggle"), form, draft));

  const listData = st.deliveriesData?.deliveries || [];
  if (listData.length === 0) {
    wrap.appendChild(el("p", "biz-empty", t("deliveries_empty")));
  } else {
    const list = el("div", "biz-list");
    listData.forEach((d) => {
      const row = el("button", "biz-list-row");
      row.type = "button";
      row.addEventListener("click", () => openDeliveryDetail(d.id));
      const left = el("div", "biz-row-main");
      left.appendChild(
        el("strong", "biz-row-title", `${d.supplier_name} — ${formatIsoDate(d.delivery_date)}`)
      );
      const itemCount = formatNumber((d.items || []).length);
      left.appendChild(
        el(
          "span",
          "biz-row-sub",
          d.has_discrepancy
            ? t("delivery_items_issues", {
                count: itemCount,
                missing: formatNumber(d.missing_item_count),
                damaged: formatNumber(d.damaged_item_count),
              })
            : t("delivery_items_matched", { count: itemCount })
        )
      );
      const badge = el(
        "span",
        d.has_discrepancy ? "biz-badge biz-badge--overdue" : "biz-badge biz-badge--fulfilled",
        d.has_discrepancy ? t("badge_discrepancy") : t("badge_verified_ok")
      );
      row.append(left, badge);
      list.appendChild(row);
    });
    wrap.appendChild(list);
  }

  root.replaceChildren(wrap);
}

function renderInventory(root, st) {
  const wrap = el("section", "biz-section");
  const header = el("div", "biz-header-row");
  header.appendChild(el("h2", "ledger-total-label", t("inv_title")));
  wrap.appendChild(header);

  wrap.appendChild(el("p", "biz-meta-line", t("inv_voice_hint")));

  const filters = el("div", "biz-filter-bar");
  [
    [false, t("inv_filter_all")],
    [true, t("inv_filter_low")],
  ].forEach(([val, label]) => {
    const btn = el(
      "button",
      Boolean(st.inventoryLowStockOnly) === val ? "biz-filter-btn is-active" : "biz-filter-btn",
      label
    );
    btn.type = "button";
    btn.addEventListener("click", () => setInventoryFilter(val));
    filters.appendChild(btn);
  });
  wrap.appendChild(filters);

  const items = st.inventoryData?.items || [];
  if (items.length === 0) {
    wrap.appendChild(el("p", "biz-empty", t("inv_empty")));
  } else {
    const list = el("div", "biz-list");
    items.forEach((it) => {
      const row = el("article", "biz-detail-card");
      const topRow = el("div", "biz-header-row");
      const titleParts = [it.brand, it.product_name, it.variant].filter(Boolean).join(" ");
      topRow.appendChild(el("strong", "biz-row-title", titleParts || it.product_name));
      const qtyLabel = `${formatQuantity(it.current_quantity)} ${localizeUnit(it.unit || it.base_unit)}`;
      const badge = el(
        "span",
        it.is_low_stock ? "biz-badge biz-badge--overdue" : "biz-badge biz-badge--fulfilled",
        it.is_low_stock ? `${qtyLabel} · ${t("inv_low_badge")}` : qtyLabel
      );
      topRow.appendChild(badge);
      row.appendChild(topRow);

      if (it.expected_incoming && it.expected_incoming.count > 0) {
        row.appendChild(
          el(
            "p",
            "biz-meta-line",
            t("inv_expected_incoming", {
              qty: formatNumber(it.expected_incoming.quantity || 0),
              unit: localizeUnit(it.expected_incoming.unit || it.base_unit),
            })
          )
        );
      }
      if (it.restock_suggestion && it.restock_suggestion.suggested_restock) {
        row.appendChild(
          el(
            "p",
            "biz-meta-line",
            t("inv_restock_hint", {
              customers: formatNumber(it.restock_suggestion.missed_customers_30d || 1),
            })
          )
        );
      }
      list.appendChild(row);
    });
    wrap.appendChild(list);
  }

  const movs = st.inventoryData?.recent_movements || [];
  if (movs.length > 0) {
    const histBlock = el("div", "biz-block");
    histBlock.appendChild(el("h3", "biz-subheading", t("inv_recent_movements")));
    movs.slice(0, 8).forEach((m) => {
      const r = el("div", "biz-history-row");
      const sign = m.quantity_delta > 0 ? `+${formatQuantity(m.quantity_delta)}` : formatQuantity(m.quantity_delta);
      r.appendChild(
        el(
          "span",
          "biz-history-text",
          `${m.movement_type.replace(/_/g, " ")}: ${sign} ${localizeUnit(m.base_unit)}${m.note ? ` — ${m.note}` : ""}`
        )
      );
      r.appendChild(el("span", "biz-history-date", formatShortDate(m.created_at)));
      histBlock.appendChild(r);
    });
    wrap.appendChild(histBlock);
  }

  root.replaceChildren(wrap);
}

function computeModulesSignature(st) {
  if (st.activeSection === "khata") {
    return `khata:${st.language}`;
  }
  if (st.activeSection === "overview") {
    return JSON.stringify([
      "overview",
      st.language,
      st.overviewData,
    ]);
  }
  if (st.activeSection === "promises") {
    return JSON.stringify([
      "promises",
      st.language,
      st.promiseFilter,
      st.activePromiseDetail,
      st.promisesData,
    ]);
  }
  if (st.activeSection === "lost_sales") {
    return JSON.stringify([
      "lost_sales",
      st.language,
      st.lostSalesPeriod,
      st.lostSalesData,
    ]);
  }
  if (st.activeSection === "deliveries") {
    return JSON.stringify([
      "deliveries",
      st.language,
      st.activeDeliveryDetail,
      st.deliveriesData,
      Boolean(st.securitySummary?.is_owner),
    ]);
  }
  if (st.activeSection === "inventory") {
    return JSON.stringify([
      "inventory",
      st.language,
      st.inventoryLowStockOnly,
      st.inventoryData,
    ]);
  }
  if (st.activeSection === "security") {
    return JSON.stringify([
      "security",
      st.language,
      st.activeSecurityTab,
      st.securitySummary,
      st.staffAccounts,
      st.pendingApprovals,
      st.auditEvents,
      st.auditModuleFilter,
      st.auditVerification,
      st.securityNotifications,
      st.securityMessage,
      st.securityError,
    ]);
  }
  return `${st.activeSection}:${st.language}`;
}

export function initModulesUI() {
  const modRoot = document.getElementById("module-root");
  const ledgerRoot = document.getElementById("ledger-root");
  if (!modRoot || !ledgerRoot) return;

  let lastSig = "";

  subscribe((st) => {
    const isKhata = st.activeSection === "khata";
    ledgerRoot.classList.toggle("is-hidden", !isKhata);
    modRoot.classList.toggle("is-hidden", isKhata);

    const nextSig = computeModulesSignature(st);
    if (nextSig === lastSig) {
      return;
    }
    lastSig = nextSig;

    if (st.activeSection === "overview") {
      renderOverview(modRoot, st);
    } else if (st.activeSection === "promises") {
      renderPromises(modRoot, st);
    } else if (st.activeSection === "lost_sales") {
      renderLostSales(modRoot, st);
    } else if (st.activeSection === "deliveries") {
      renderDeliveries(modRoot, st);
    } else if (st.activeSection === "inventory") {
      renderInventory(modRoot, st);
    } else if (st.activeSection === "security") {
      renderSecuritySection(modRoot, st);
    }
  });
}
