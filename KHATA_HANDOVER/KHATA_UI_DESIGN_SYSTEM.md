# KHATA UI Design System & Visual Audit

The application presents a **traditional Indian Bahi-Khata ledger** experience (`Voice Khata`) deliberately styled around burgundy book-cloth plaid, warm cream paper surfaces, red horizontal ruling, and an embossed brass microphone seal.

---

## 1. Design Tokens (`frontend/public/css/tokens.css`)

### Color Palette
| Token | Value | Purpose |
|---|---|---|
| `--cloth` | `#4E1812` | Burgundy plaid book-cloth background and primary active tabs/buttons |
| `--paper` | `#EAE0B5` | Main cream ledger-paper surface |
| `--slip` | `#F7F1D8` | Elevated Parchi confirmation slip and highlighted customer row |
| `--ink` | `#14284B` | Primary dark indigo ink for text and ledger entries |
| `--rule` | `#B4372B` | Traditional red notebook vertical margin line and emphasis accent |
| `--udhaar` | `#A62F24` | Red credit / balance-owed figure color |
| `--jama` | `#2D6A4F` | Deep green payment / settled figure color |
| `--brass` | `#C9962B` | Golden microphone seal fill and focus outline on burgundy cloth |
| `--control-bg` | `#FCF9EE` | Warm paper-white fill for inputs and selectors |
| `--control-border` | `#C2B08F` | Muted warm beige/brown border for stationery controls |

### Shared Ledger-Paper Ruling System
All five primary modules (`Overview`, `Khata`, `Promises`, `Lost Sales`, `Aaya Kya?`) consume the same CSS ruling custom properties defined in `tokens.css`:
- `--ledger-rule-spacing: 56px`
- `--ledger-rule-thickness: 1px`
- `--ledger-rule-line: rgba(180, 55, 43, 0.28)`
- `--ledger-rule-strong: rgba(180, 55, 43, 0.55)`
- `--ledger-margin-left-desktop: var(--space-6)`
- `--ledger-margin-left-mobile: var(--space-3)`
- `--ledger-margin-width: 4px`

### Stationery Controls & Shapes (`tokens.css`, `slip.css`, `base.css`)
- **Inputs & Dropdowns:** `--radius-control: 9px`, `--control-height: 48px` (compact `46px`), `--control-bg: #FCF9EE`, `--control-border: #C2B08F`, burgundy focus border (`--control-focus-border`) + ring (`--control-focus-ring`).
- **Buttons:** `--radius-btn: 8px`, `--btn-parchi-height: 50px` (softly rounded stationery corners, not pills).
- **Parchi Slips:** `.parchi` and `.answer-slip` use `--radius-parchi: 6px`, `--shadow-stepped-paper`, and a restrained dashed tear-off perforation line along the bottom (`border-bottom: 1.5px dashed var(--parchi-perf-color)` in `slip.css` `.parchi::after`).
- **Golden Microphone Seal:** `--seal-size: 112px` on desktop, `--seal-size-mobile: 96px` on mobile, 4px rim, multi-band audio wave rings (`cover.css`).

### Typography
- **Editorial Serif (`--font-serif`):** `"Tiro Devanagari Hindi", "Tiro Tamil", Georgia, serif` (`"Tiro Tamil"` prioritized first when `html[lang="ta"]` is active). Used on wordmarks, totals, and ledger headings with `font-synthesis: none` to avoid fake bold distortion on Indic scripts.
- **UI & Record Sans-Serif (`--font-sans`):** `"Hind", "Hind Madurai", system-ui, -apple-system, sans-serif`.
- **Tabular Figures:** `.parchi-amount` and `.ledger-total-figure` use `font-variant-numeric: tabular-nums`.

---

## 2. Responsive Breakpoints (`frontend/public/css/base.css`)

| Breakpoint | Layout Behaviour |
|---|---|
| `>= 900px` (Desktop) | Two-column `.book-spread` grid (`minmax(360px, 430px) minmax(0, 1fr)`): left voice desk + right ledger page with `.section-tabs`. `.mobile-book-nav` and `.mobile-voice-fab` hidden. |
| `<= 899px` (Mobile / Tablet) | Single-pane mode toggled via `data-mobile-tab="bolo" \| "khata"`. `.section-tabs` hidden; anchored 5-chapter `.mobile-book-nav` bottom bar shown alongside persistent `62px × 62px` `.mobile-voice-fab` golden mic button outside the bar. Bottom padding accounts for `env(safe-area-inset-bottom)`. |
| `<= 599px` (Compact Phone) | `.spine-band` header compacts padding (`var(--space-2) var(--space-3)`), `.tagline` hides, `.lang-tab` sizes to `40px × 40px`. |
| `<= 359px` (320px Small Phone) | `.chapter-label` drops to `9.5px` with `-0.01em` tracking to prevent wrapping/truncation of Tamil & Hindi labels. |

---

## 3. Live UI Screenshots (`./screenshots/`)

Captured on **2026-12-13** against a running FastAPI server with synthetic seeded shop data:

| Screen | Screenshot | Notes |
|---|---|---|
| Login / Register Auth Screen | ![Login](./screenshots/login.png) | Compact stationery auth card over burgundy plaid |
| Voice Home ("What happened today?") | ![Voice Home](./screenshots/voice_home.png) | Prominent brass mic seal, typed entry fallback, example command chips |
| Parchi Confirmation Slip | ![Parchi](./screenshots/parchi.png) | Extracted entry slip with Udhaar/Jama indicators and perforated bottom rule |
| Business Overview | ![Overview](./screenshots/overview.png) | Cross-module summary cards, Needs Your Attention items, recent activity |
| Khata Customer Ledger | ![Khata](./screenshots/khata.png) | Customer balances aligned to ledger paper, Udhaar/Jama color coding |
| Promise Ledger | ![Promises](./screenshots/promises.png) | Filter tabs, commitment cards, overdue/pending badges |
| Lost Sale Ledger | ![Lost Sales](./screenshots/lost_sales.png) | Missed demand form, customer counts, aggregated insights |
| Aaya Kya? Delivery Verification | ![Deliveries](./screenshots/deliveries.png) | Delivery verification form, discrepancy breakdown, supplier linkage |

---

## 4. Known UI / Styling Observations
- The stationery form polish, shared ledger ruling, and mobile 5-chapter bar work cleanly across tested desktop and mobile widths.
- When `frontend/nginx.conf` CSP is enforced in Docker deployments, `blob:` audio playback (ElevenLabs TTS) and service worker registration require updating the nginx CSP header (see `KHATA_DEPLOYMENT_GUIDE.md` & `KHATA_BUGS_AND_TECH_DEBT.md`).
