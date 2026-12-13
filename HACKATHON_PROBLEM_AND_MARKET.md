> [!NOTE]
> **Historical Document:** Archived problem/market brief from the earlier *Voice Katha* hackathon phase (before rebranding to **KHATA**, expanding to 11 Phase 1 languages, adding the **Inventory** module, and routing voice through Sarvam AI). For current system documentation, see [README.md](README.md).

# Voice Katha — Problem, Market Opportunity & Competitive Differentiation

> **Scope Note:** This document distinguishes verified product capabilities implemented in Voice Katha from field hypotheses and market assumptions. No fabricated market-size figures, user counts, or fictional customer interviews are included.

---

## 1. Target User Profile

- **Primary User:** Owner-operated small independent Indian retailers (e.g., local *kirana* shops, provision stores, neighbourhood dairy/staple counters).
- **Operating Environment:**
  - Owner serves walk-in customers while simultaneously receiving distributor deliveries and settling small credit (*udhaar* / *baaki*) accounts.
  - High physical multitasking (handling goods, cash, weighing items) in noisy, bright storefronts.
  - Comfortable with natural speech in English, Hindi, Tamil, Hinglish, or Tanglish; reluctant to type multi-field forms on a phone.
  - Currently relies on a mix of paper *bahi-khata* notebooks, WhatsApp messages, mental memory, or basic digital ledger apps.

---

## 2. Three Overlooked Operational Problems

Traditional digital bookkeeping records **completed financial transactions** (cash in, credit given). It omits three daily operational realities:

1. **Unrecorded Verbal Commitments (*Promise Ledger*)**
   - Suppliers promise to replace damaged bottles on the next delivery or adjust ₹300 on the next invoice; customers promise to clear balances by Friday.
   - *Operational gap:* Relied on memory or loose paper slips, commitments are forgotten or only partially fulfilled without an audit trail.
2. **Invisible Unfulfilled Demand (*Lost Sale Ledger*)**
   - Customers ask for out-of-stock items (*Aavin butter*) or unstocked staples (*Ponni rice*) and leave empty-handed.
   - *Operational gap:* POS and khata logs only show what was sold, so recurring unmet demand never informs purchasing decisions.
3. **Unverified Supplier Deliveries (*Aaya Kya?*)**
   - Invoices list 10 oil cartons, 8 arrive, or 1 sugar bag arrives damaged while the shopkeeper is busy with customers.
   - *Operational gap:* Shortages and damaged goods go unrecorded or are confused with each other, turning into silent margin leakage.

---

## 3. Why Voice + Confirmation Slip (*Parchi*) Fits This Context

- **Hands-busy capture:** Speaking one natural sentence takes ~3 seconds compared to navigating nested forms.
- **No rigid syntax:** Shopkeepers describe events naturally (*"Mohan delivered one carton today"*, *"Two customers asked for three packets of Aavin butter"*).
- **Trust via Parchi review:** Financial and supplier records are never mutated silently; Voice Katha extracts structured fields onto a cream paper *Parchi* slip for one-tap or spoken confirmation/correction.
- **Typed fallback:** Always available when the storefront is too loud or the microphone is unavailable.

---

## 4. Competitor & Differentiation Matrix (Honest Assessment)

| Capability | Paper Bahi-Khata | Traditional Khata Apps (e.g., Khatabook / OkCredit) | Generic Billing / POS Apps | **Voice Katha** |
|---|---|---|---|---|
| **Digital Udhaar / Jama Ledger** | Manual | Strong (form-based, reminders) | Strong (itemized billing) | **Voice-first + manual fallback** |
| **Multilingual Voice Input (EN/HI/TA)** | N/A | Limited / secondary | Rare | **Core interaction (speech + TTS + typed fallback)** |
| **Verbal Commitment Tracking (Promises)** | Unstructured margins | Not structured | Not structured | **Dedicated Promise Ledger with partial fulfilment & history** |
| **Unfulfilled Customer Demand (Lost Sales)** | Forgotten | Not captured | Only tracks sold SKUs | **Dedicated Lost Sale Ledger separating customers vs. qty** |
| **Delivery Verification (Aaya Kya?)** | Tick-marks on paper bills | Not included | Heavy GRN/inventory forms | **Conversational invoice-vs-received & damaged audit** |
| **Cross-Module Business Memory** | Manual cross-checking | Disconnected | Disconnected | **Delivery discrepancy → Linked Promise → Voice Query** |

---

## 5. Standalone Adoption Path & Barriers

- **Zero-dependency onboarding:** A shop can sign up and start using Voice Katha immediately without requiring suppliers, customers, neighbourhood networks, or external POS systems to join.
- **Gradual adoption:** Shops can begin with Khata or any single module (e.g., Aaya Kya?) and adopt the connected memory loop over time.
- **Hypothesised Adoption Barriers (to validate in field trials):**
  1. *Noisy storefronts:* Mitigated via typed fallback (`Prefer to type?`), proximity loudness gating, and editable Parchi previews.
  2. *Trust in AI accuracy:* Mitigated by deterministic arithmetic and confirmation-before-save on every write.
  3. *Habit inertia:* Mitigated by retaining the familiar *Bahi-Khata* visual metaphor and short voice interactions.
